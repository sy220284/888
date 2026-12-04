"""Versioned bounded SQLite cache for reconstructible F1 segment checkpoints."""
import json
import logging
import sqlite3
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from inspect import getfile
from pathlib import Path
from threading import Lock
from time import monotonic, sleep, time_ns

import chan as _chan_lun
from app.indicators import chan_compiled, chan_f1, chan_strokes
from chan.xd import XD
from app.services.theory_cache_budget import ensure_cache_budget, trim_cache

logger = logging.getLogger(__name__)
_MAX_ENTRY = 4 * 1024 * 1024
_MAX_BYTES = 64 * 1024 * 1024
_MAX_COUNT = 1024
_CACHE_RETRY = OrderedDict()
_RETRY_LOCK = Lock()
_SCHEMA_VERSION = 2
_INIT_LOCKS = tuple(Lock() for _ in range(32))


@lru_cache(maxsize=1)
def _version():
    # Vendored chan-lun-core (backend/chan/, see chan/VENDORED.md): the
    # version string is identical to the former distribution's, so existing
    # checkpoint identities stay valid.
    digest = sha256(_chan_lun.__version__.encode())
    for module in (chan_f1, chan_compiled, chan_strokes, XD):
        digest.update(Path(getfile(module)).read_bytes())
    return digest.hexdigest()


def _schema_version(connection):
    return connection.execute("PRAGMA user_version").fetchone()[0]


def _busy(error):
    return (getattr(error, "sqlite_errorcode", 0) & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _initialize(connection):
    # Changing journal mode may return SQLITE_BUSY immediately, even with a
    # configured busy timeout. Recheck after a bounded wait for other processes.
    deadline = monotonic() + 1.0
    delay = 0.005
    while True:
        try:
            installed = _schema_version(connection)
            if installed == _SCHEMA_VERSION:
                return
            if installed not in (0, 1):
                raise ValueError("unsupported theory checkpoint schema")
            if connection.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                    raise ValueError("theory checkpoint WAL unavailable")
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("CREATE TABLE IF NOT EXISTS checkpoints (key TEXT PRIMARY KEY, data TEXT NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS theory_cache_budget (name TEXT PRIMARY KEY, entries INTEGER NOT NULL CHECK(entries>=0), bytes INTEGER NOT NULL CHECK(bytes>=0))")
                connection.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
            return
        except sqlite3.OperationalError as exc:
            remaining = deadline - monotonic()
            if not _busy(exc) or remaining <= 0:
                raise
            sleep(min(delay, remaining))
            delay = min(delay * 2, 0.05)


def _open(root):
    path = (Path(root) / "research" / "theory-checkpoints.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=0.5)
    try:
        try:
            ready = _schema_version(connection) == _SCHEMA_VERSION
        except sqlite3.OperationalError as exc:
            if not _busy(exc):
                raise
            ready = False
        if not ready:
            # Serialize only first-time setup per file in this process; hot
            # reads and independent transactions never wait for this lock.
            with _INIT_LOCKS[hash(path) % len(_INIT_LOCKS)]:
                _initialize(connection)
    except BaseException:
        connection.close()
        raise
    return connection


def _cache_unavailable(identity, exc):
    now = monotonic()
    with _RETRY_LOCK:
        first = now >= _CACHE_RETRY.get(identity, 0.0)
        _CACHE_RETRY[identity] = now + 5.0
        _CACHE_RETRY.move_to_end(identity)
        if len(_CACHE_RETRY) > _MAX_COUNT:
            _CACHE_RETRY.popitem(last=False)
    if first:
        logger.warning("F1 checkpoint cache temporarily unavailable for %s (%s)", identity[1], type(exc).__name__)


def daily_f1_checkpoint(repo, symbol, price_basis, inputs, standard, *, period="day", final_segments=None):
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        return chan_f1.analyze_f1(inputs, standard, final_segments)
    retry_key = (str(root), symbol)
    with _RETRY_LOCK:
        cooling_down = monotonic() < _CACHE_RETRY.get(retry_key, 0.0)
    if cooling_down:
        return chan_f1.analyze_f1(inputs, standard, final_segments)
    try:
        identity = [_version(), symbol, price_basis, standard]
        if period != "day":
            identity.append(period)
        key = json.dumps(identity, separators=(",", ":"))
        with closing(_open(root)) as connection:
            row = connection.execute("SELECT data,digest FROM checkpoints WHERE key=?", (key,)).fetchone()
        checkpoint = {}
        if row is not None:
            data, digest = row
            if sha256(data.encode()).hexdigest() == digest:
                checkpoint = json.loads(data)
                if not isinstance(checkpoint, dict):
                    checkpoint = {}
            else:
                logger.warning("F1 checkpoint checksum mismatch; rebuilding %s", symbol)
    except (OSError, sqlite3.Error, ValueError) as exc:
        _cache_unavailable(retry_key, exc)
        return chan_f1.analyze_f1(inputs, standard, final_segments)

    # Keep analysis outside the cache exception handler and SQLite transaction.
    result = chan_f1.analyze_f1(inputs, standard, final_segments, checkpoint=checkpoint)
    if checkpoint:
        try:
            data = json.dumps(checkpoint, separators=(",", ":"), allow_nan=False)
            size = len(data.encode())
            if size <= _MAX_ENTRY:
                with closing(_open(root)) as connection, connection:
                    connection.execute("BEGIN IMMEDIATE")
                    ensure_cache_budget(connection, "checkpoints")
                    connection.execute("""INSERT INTO checkpoints VALUES(?,?,?,?,?)
                        ON CONFLICT(key) DO UPDATE SET data=excluded.data,digest=excluded.digest,
                        touched=excluded.touched,size=excluded.size""",
                        (key, data, sha256(data.encode()).hexdigest(), time_ns(), size))
                    trim_cache(connection, "checkpoints", _MAX_COUNT, _MAX_BYTES)
        except (OSError, sqlite3.Error, ValueError) as exc:
            _cache_unavailable(retry_key, exc)
    return result



# Small, process-wide Gann states. The swing routine verifies the actual
# prefix (including outside-bar order) before reusing its state.
_SWINGS = OrderedDict()
_SWING_LOCK = Lock()


def cached_gann_swing(bars, reversal, identity, orders=None):
    from app.indicators.gann import gann_swing_indicator
    key = (*identity, reversal)
    with _SWING_LOCK:
        checkpoint = deepcopy(_SWINGS.get(key, {}))
    result = gann_swing_indicator(bars, reversal, orders, checkpoint=checkpoint)
    with _SWING_LOCK:
        _SWINGS[key] = checkpoint
        _SWINGS.move_to_end(key)
        while len(_SWINGS) > 512:
            _SWINGS.popitem(last=False)
    return result

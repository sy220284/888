"""Versioned, compressed SQLite storage for reconstructible theory states."""
import json
import logging
import sqlite3
import zlib
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic, sleep, time_ns

from app.indicators import chan_f1
from app.services.theory_cache_budget import ensure_cache_budget, trim_cache

logger = logging.getLogger(__name__)
_MAX_ENTRY = 4 * 1024 * 1024
_MAX_RAW = 32 * 1024 * 1024
_MAX_BYTES = 512 * 1024 * 1024
_MAX_COUNT = 20_000
_MAX_RETRY = 1024
_CACHE_RETRY = OrderedDict()
_RETRY_LOCK = Lock()
_SCHEMA_VERSION = 2
_INIT_LOCKS = tuple(Lock() for _ in range(32))


def _version():
    # One transitive algorithm identity for results and checkpoints.
    from app.services.theory_structure_store import code_version
    return code_version()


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
        if len(_CACHE_RETRY) > _MAX_RETRY:
            _CACHE_RETRY.popitem(last=False)
    if first:
        logger.warning("Theory checkpoint cache temporarily unavailable for %s (%s)", identity[1], type(exc).__name__)


def _checkpoint_key(identity):
    return json.dumps([_version(), *identity], separators=(",", ":"))


def _decode_checkpoint(blob, digest):
    if not isinstance(blob, bytes):
        raise ValueError("invalid theory checkpoint payload type")
    stream = zlib.decompressobj()
    raw = stream.decompress(blob, _MAX_RAW + 1)
    if len(raw) > _MAX_RAW or not stream.eof or stream.unused_data:
        raise ValueError("invalid theory checkpoint stream")
    if sha256(raw).hexdigest() != digest:
        raise ValueError("theory checkpoint checksum mismatch")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("theory checkpoint object required")
    return value


def _read_checkpoint(root, key):
    with closing(_open(root)) as connection:
        row = connection.execute("SELECT data,digest FROM checkpoints WHERE key=?", (key,)).fetchone()
    return _decode_checkpoint(*row) if row is not None else {}


def _write_checkpoint(root, key, value):
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > _MAX_RAW:
        return
    blob = zlib.compress(raw, level=1)
    if len(blob) > _MAX_ENTRY:
        return
    with closing(_open(root)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        ensure_cache_budget(connection, "checkpoints")
        connection.execute("""INSERT INTO checkpoints VALUES(?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET data=excluded.data,digest=excluded.digest,
            touched=excluded.touched,size=excluded.size""",
            (key, blob, sha256(raw).hexdigest(), time_ns(), len(blob)))
        trim_cache(connection, "checkpoints", _MAX_COUNT, _MAX_BYTES)


def _cooling_down(retry_key):
    with _RETRY_LOCK:
        return monotonic() < _CACHE_RETRY.get(retry_key, 0.0)


_CACHE_ERRORS = (OSError, sqlite3.Error, ValueError, zlib.error)


def daily_f1_checkpoint(repo, symbol, price_basis, inputs, standard, *, period="day", final_segments=None):
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        return chan_f1.analyze_f1(inputs, standard, final_segments)
    retry_key = (str(root), symbol)
    if _cooling_down(retry_key):
        return chan_f1.analyze_f1(inputs, standard, final_segments)
    key = _checkpoint_key(("chan-f1", symbol, price_basis, standard, period))
    try:
        checkpoint = _read_checkpoint(root, key)
    except _CACHE_ERRORS as exc:
        _cache_unavailable(retry_key, exc)
        return chan_f1.analyze_f1(inputs, standard, final_segments)

    # Keep numerical errors outside the storage exception boundary.
    result = chan_f1.analyze_f1(inputs, standard, final_segments, checkpoint=checkpoint)
    if checkpoint:
        try:
            _write_checkpoint(root, key, checkpoint)
        except _CACHE_ERRORS as exc:
            _cache_unavailable(retry_key, exc)
    return result


# The small hot cache avoids disk reads within a request; the durable store
# keeps states available across process exits and large market scans.
_SWINGS = OrderedDict()
_SWING_LOCK = Lock()


def cached_gann_swing(bars, reversal, identity, orders=None, *, repo=None):
    from app.indicators.gann import gann_swing_indicator
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    key = _checkpoint_key(("gann-swing", *identity, reversal))
    hot_key = (str(Path(root).resolve()) if root is not None else None, key)
    retry_key = (str(root), identity[0], "gann")
    with _SWING_LOCK:
        # The numerical engine reads the signature, copies the previous
        # result before mutation and replaces the top-level entries.
        checkpoint = dict(_SWINGS.get(hot_key, {}))
    if not checkpoint and root is not None and not _cooling_down(retry_key):
        try:
            checkpoint = _read_checkpoint(root, key)
        except _CACHE_ERRORS as exc:
            _cache_unavailable(retry_key, exc)
    prior = checkpoint.get("signature")
    result = gann_swing_indicator(bars, reversal, orders, checkpoint=checkpoint)
    with _SWING_LOCK:
        _SWINGS[hot_key] = checkpoint
        _SWINGS.move_to_end(hot_key)
        while len(_SWINGS) > 512:
            _SWINGS.popitem(last=False)
    if root is not None and prior != checkpoint.get("signature") and not _cooling_down(retry_key):
        try:
            _write_checkpoint(root, key, checkpoint)
        except _CACHE_ERRORS as exc:
            _cache_unavailable(retry_key, exc)
    return result

"""Versioned, compressed SQLite storage for reconstructible theory states."""
import json
import logging
import sqlite3
import zlib
from collections import OrderedDict
from contextlib import closing, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic, sleep, time_ns

from app.indicators import chan_f1
from app.services.theory_cache_budget import ensure_cache_budget, trim_cache

logger = logging.getLogger(__name__)
_MAX_ENTRY = 4 * 1024 * 1024
_MAX_RAW = 32 * 1024 * 1024
# Stable per-symbol states are a market working set, not a small result LRU.
# The supported 10,000-security request, three periods, and three state
# families and direct-wave proofs need up to 120,000 keys. A measured 5,578-security daily scan
# exhausted 512 MiB before publication (roughly 50 KiB per state). Reserve
# a bounded 3 GiB payload budget for the three-period ordinary market.
_MAX_BYTES = 3 * 1024**3
_MAX_COUNT = 10_000 * 3 * 4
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


def _ensure_structure_table(connection):
    connection.execute("CREATE TABLE IF NOT EXISTS structures (key TEXT PRIMARY KEY, payload BLOB NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")


# One bounded transaction for both state and result caches; no write lock
# is held while numerical work is running.
_WRITE_BATCH = ContextVar("theory_cache_write_batch", default=None)
_BATCH_MAX_BYTES = 16 * 1024**2
_BATCH_MAX_ROWS = 64


def _persist_cache_rows(root, pending, limits, touches):
    with closing(_open(root)) as connection:
        # Multiple panel workers may finish together. Queue the entire bounded
        # batch at SQLite's writer lock without extending interactive read waits.
        connection.execute("PRAGMA busy_timeout=2500")
        if "structures" in limits:
            _ensure_structure_table(connection)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            for table, (count, size) in limits.items():
                column = {"checkpoints": "data", "structures": "payload"}[table]
                ensure_cache_budget(connection, table)
                if table == "structures" and touches:
                    connection.executemany("UPDATE structures SET touched=max(touched,?) WHERE key=?", touches)
                connection.executemany(
                    f"""INSERT INTO {table} VALUES(?,?,?,?,?)
                    ON CONFLICT(key) DO UPDATE SET {column}=excluded.{column},
                    digest=excluded.digest,touched=excluded.touched,size=excluded.size""",
                    (row for (name, _), row in pending.items() if name == table))
                trim_cache(connection, table, count, size)


class _CacheWriteBatch:
    def __init__(self, root):
        self.root = root
        self.rows = {}
        self.limits = {}
        self.touches = []
        self.bytes = 0
        self.reader = None

    def add(self, table, row, max_count, max_bytes, touches):
        key = (table, row[0])
        old = self.rows.get(key)
        self.bytes += row[-1] - (old[-1] if old else 0)
        self.rows[key] = row
        self.limits[table] = (max_count, max_bytes)
        self.touches.extend(touches)
        if self.bytes >= _BATCH_MAX_BYTES or len(self.rows) >= _BATCH_MAX_ROWS:
            self.flush()

    def flush(self):
        if not self.rows:
            return
        try:
            _persist_cache_rows(self.root, self.rows, self.limits, self.touches)
        finally:
            self.rows.clear()
            self.limits.clear()
            self.touches.clear()
            self.bytes = 0


def _active_write_batch(root):
    batch = _WRITE_BATCH.get()
    return batch if batch is not None and batch.root == Path(root).resolve() else None


def pending_cache_row(root, table, key):
    batch = _active_write_batch(root)
    row = batch.rows.get((table, key)) if batch is not None else None
    return (row[1], row[2]) if row is not None else None


def store_cache_row(root, table, row, max_count, max_bytes, *, touches=()):
    batch = _active_write_batch(root)
    if batch is None:
        _persist_cache_rows(root, {(table, row[0]): row}, {table: (max_count, max_bytes)}, touches)
    else:
        batch.add(table, row, max_count, max_bytes, touches)


@contextmanager
def cache_write_batch(repo):
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        yield
        return
    root = Path(root).resolve()
    if _active_write_batch(root) is not None:
        yield
        return
    batch = _CacheWriteBatch(root)
    token = _WRITE_BATCH.set(batch)
    try:
        yield
        try:
            batch.flush()
        except _CACHE_ERRORS as exc:
            from app.services.workload import workload
            workload.record("theory.structure", "failed")
            logger.warning("三理论批量状态缓存提交失败: %s", exc)
    finally:
        if batch.reader is not None:
            batch.reader.close()
        _WRITE_BATCH.reset(token)


@contextmanager
def checkpoint_reader(root):
    """Reuse one worker-local SQLite reader, without a retained read transaction."""
    batch = _active_write_batch(root)
    if batch is None:
        with closing(_open(root)) as connection:
            yield connection
        return
    if batch.reader is None:
        batch.reader = _open(root)
    yield batch.reader


def _read_checkpoint(root, key):
    staged = pending_cache_row(root, "checkpoints", key)
    if staged is not None:
        return _decode_checkpoint(*staged)
    with checkpoint_reader(root) as connection:
        row = connection.execute("SELECT data,digest FROM checkpoints WHERE key=?", (key,)).fetchone()
    return _decode_checkpoint(*row) if row is not None else {}


def _write_checkpoint(root, key, value):
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > _MAX_RAW:
        return
    blob = zlib.compress(raw, level=1)
    if len(blob) > _MAX_ENTRY:
        return
    store_cache_row(root, "checkpoints", (key, blob, sha256(raw).hexdigest(), time_ns(), len(blob)),
                    _MAX_COUNT, _MAX_BYTES)


def _cooling_down(retry_key):
    with _RETRY_LOCK:
        return monotonic() < _CACHE_RETRY.get(retry_key, 0.0)


_CACHE_ERRORS = (OSError, sqlite3.Error, ValueError, zlib.error)


def daily_f1_checkpoint(repo, symbol, price_basis, inputs, standard, *, period="day", final_segments=None, _source_version=None):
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

    # A closed week/month often remains exactly unchanged at the following
    # daily cutoff. Store the completed result alongside its resumable state
    # and require both exact bar identity and final-segment evidence to match.
    # No numerical work or SQLite rewrite is needed on an unchanged chart.
    source = _source_version if _source_version is not None else chan_f1._prefix_digest(inputs)
    supplied_segments = None if final_segments is None else [
        (segment.to_dict(), segment.start_index, segment.end_index)
        for segment in final_segments
    ]
    signature = chan_f1._prefix_digest([source, standard, supplied_segments])
    prior = checkpoint.get("completed_result")
    if prior is not None and prior["signature"] == signature and prior["result"]["source_version"] == source:
        return prior["result"]

    # Keep numerical errors outside the storage exception boundary.
    checkpoint.pop("completed_result", None)
    result = chan_f1.analyze_f1(inputs, standard, final_segments, checkpoint=checkpoint, _source_version=source)
    if checkpoint:
        checkpoint["completed_result"] = {"signature": signature, "result": result}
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


@contextmanager
def wave_proof_checkpoint(repo, symbol, price_basis, period, bars, *, direct_only=False):
    """Persist exact interval proofs using the existing versioned state store."""
    from app.indicators.elliott_grammar import WaveProofGraph
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        yield WaveProofGraph(bars)
        return
    # Direct legs are small, frequently reused cells. Loading the recursive
    # grammar's potentially multi-megabyte DAG for an adjacent period's
    # direct subdivision is unnecessary and dominates next-day scans.
    family = "elliott-subdivision-v1" if direct_only else "elliott-proof-v1"
    key = _checkpoint_key((family, symbol, price_basis, period))
    retry_key = (str(root), symbol, family, period)
    if _cooling_down(retry_key):
        yield WaveProofGraph(bars)
        return
    try:
        saved = _read_checkpoint(root, key)
    except _CACHE_ERRORS as exc:
        _cache_unavailable(retry_key, exc)
        saved = {}
    graph = WaveProofGraph(bars, checkpoint=saved)
    yield graph
    if graph.changed:
        try:
            _write_checkpoint(root, key, graph.checkpoint())
        except _CACHE_ERRORS as exc:
            _cache_unavailable(retry_key, exc)

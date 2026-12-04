"""Content-addressed cross-process theory structure cache.

Uses the existing F1 SQLite database, with an independent bounded table.
The complete verified input and algorithm fingerprints identify every result.
Only a reconstructible cache is stored here; published research artifacts
remain immutable in Engine Jobs. Cache failures are visible in logs/metrics.
"""
import json
import logging
import sqlite3
import zlib
from contextlib import closing, contextmanager
from collections import OrderedDict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic, time_ns

from app.services.theory_checkpoints import _open
from app.services.theory_cache_budget import ensure_cache_budget, trim_cache
from app.services.workload import workload

logger = logging.getLogger(__name__)
MAX_RAW = 4 * 1024**2
MAX_BYTES = 512 * 1024**2
MAX_ENTRIES = 20000
_touch_lock = Lock()
_touches = OrderedDict()
_write_retry = OrderedDict()


def _record_hit(root, key):
    with _touch_lock:
        entry = (root, key)
        _touches[entry] = time_ns()
        _touches.move_to_end(entry)
        if len(_touches) > 4096:
            _touches.popitem(last=False)


def _take_touches(root):
    with _touch_lock:
        entries = [(entry, stamp) for entry, stamp in _touches.items() if entry[0] == root][:128]
        for entry, _ in entries:
            del _touches[entry]
    return [(stamp, entry[1]) for entry, stamp in entries]


def _writes_available(root):
    with _touch_lock:
        return monotonic() >= _write_retry.get(root, 0)


def _defer_writes(root):
    with _touch_lock:
        _write_retry[root] = monotonic() + 5
        _write_retry.move_to_end(root)
        if len(_write_retry) > 128:
            _write_retry.popitem(last=False)


@lru_cache(maxsize=1)
def code_version():
    from app.services.theory_fingerprint import algorithm_digest
    return algorithm_digest()


def _connect(root):
    conn = _open(root)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS structures (key TEXT PRIMARY KEY, payload BLOB NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def structure_cache_session(repo):
    """Keep the shared WAL alive for a batch without holding a transaction.

    Initialize before workers start, preventing competing table creation and
    repeated last-connection WAL cleanup while other workers are opening.
    """
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    connection = None
    if root is not None:
        try:
            connection = _connect(Path(root).resolve())
        except (OSError, sqlite3.Error, ValueError) as exc:
            workload.record("theory.structure", "failed")
            logger.warning("三理论批量缓存初始化失败: %s", exc)
    try:
        yield
    finally:
        if connection is not None:
            connection.close()


def _decode(blob, digest):
    stream = zlib.decompressobj()
    raw = stream.decompress(blob, MAX_RAW+1)
    if len(raw) > MAX_RAW or not stream.eof or stream.unused_data:
        raise ValueError("invalid structure cache size or stream")
    if sha256(raw).hexdigest() != digest:
        raise ValueError("structure cache checksum mismatch")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("structure cache object required")
    return result


def _key(input_digest):
    return sha256((code_version()+":"+input_digest).encode()).hexdigest()


def _read(root, key):
    path = Path(root) / "research" / "theory-checkpoints.sqlite3"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=0.5)) as conn:
        try:
            row = conn.execute("SELECT payload,digest FROM structures WHERE key=?", (key,)).fetchone()
        except sqlite3.OperationalError as exc:
            # The shared DB can contain only the older F1 table.
            if getattr(exc,"sqlite_errorcode",None) == sqlite3.SQLITE_ERROR and str(exc) == "no such table: structures":
                return None
            raise
    return _decode(*row) if row else None


def _write(root, key, raw):
    blob = zlib.compress(raw, level=3)
    if len(blob) > MAX_BYTES:
        return
    with closing(_connect(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        ensure_cache_budget(conn, "structures")
        conn.executemany("UPDATE structures SET touched=max(touched,?) WHERE key=?", _take_touches(root))
        conn.execute("""INSERT INTO structures VALUES(?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET payload=excluded.payload,digest=excluded.digest,
            touched=excluded.touched,size=excluded.size""",
            (key,blob,sha256(raw).hexdigest(),time_ns(),len(blob)))
        trim_cache(conn, "structures", MAX_ENTRIES, MAX_BYTES)


def read_structure(repo, input_digest, *, full_digest=None, projection=None):
    """只读存证：命中返回已存结果（或其投影），未命中/读取失败返回 None。

    与 cached_structure 的读取分支同口径，但绝不触发 calculate，也不写回；
    供批量概览等只许消费存证、不许重算的入口使用。
    """
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        return None
    root = Path(root).resolve()
    try:
        key = _key(input_digest)
        value = _read(root, key)
        if value is not None:
            _record_hit(root, key)
            workload.record("theory.structure", "cache_hit")
            return value
        if full_digest is not None:
            original_key = _key(full_digest)
            original = _read(root, original_key)
            if original is not None:
                _record_hit(root, original_key)
                workload.record("theory.structure", "cache_hit")
                return projection(original)
    except (OSError, sqlite3.Error, ValueError, zlib.error) as exc:
        workload.record("theory.structure", "failed")
        logger.warning("三理论结构缓存只读失败 %s: %s", input_digest[:12], exc)
    return None


def cached_structure(repo, input_digest, calculate, *, full_digest=None, projection=None):
    root = getattr(getattr(repo,"store",None),"data_dir",None)
    if root is None:
        return calculate()
    root = Path(root).resolve()
    try:
        key = _key(input_digest)
    except (OSError, ValueError, ImportError) as exc:
        workload.record("theory.structure","failed")
        logger.warning("三理论缓存版本不可用，使用纯计算: %s",type(exc).__name__)
        return calculate()
    try:
        value = _read(root,key)
        if value is not None:
            _record_hit(root, key)
            workload.record("theory.structure","cache_hit")
            return value
        if full_digest is not None:
            original_key=_key(full_digest)
            original=_read(root,original_key)
            if original is not None:
                _record_hit(root,original_key)
                workload.record("theory.structure","cache_hit")
                return projection(original)
    except (OSError,sqlite3.Error,ValueError,zlib.error) as exc:
        workload.record("theory.structure","failed")
        logger.warning("三理论结构缓存读取失败，重算 %s: %s",key[:12],exc)
    value = calculate()
    # The persisted result is the same JSON contract the API and scan publish.
    raw = json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,
                     separators=(",",":")).encode()
    if len(raw) <= MAX_RAW and _writes_available(root):
        try:
            _write(root,key,raw)
            workload.record("theory.structure","completed")
        except (OSError,sqlite3.Error) as exc:
            _defer_writes(root)
            workload.record("theory.structure","failed")
            logger.warning("三理论结构缓存写入失败 %s: %s",key[:12],exc)
    return json.loads(raw)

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
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from time import time_ns

from app.services.theory_checkpoints import _open
from app.services.workload import workload

logger = logging.getLogger(__name__)
MAX_RAW = 4 * 1024**2
MAX_BYTES = 512 * 1024**2
MAX_ENTRIES = 20000


@lru_cache(maxsize=1)
def code_version():
    from app.services.engine_jobs.theory_scan import algorithm_digest
    return algorithm_digest()


def _connect(root):
    conn = _open(root)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS structures (key TEXT PRIMARY KEY, payload BLOB NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS structures_touched ON structures(touched)")
    except BaseException:
        conn.close()
        raise
    return conn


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
    with closing(_connect(root)) as conn:
        row = conn.execute("SELECT payload,digest FROM structures WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        value = _decode(*row)
        with conn:
            conn.execute("UPDATE structures SET touched=? WHERE key=?", (time_ns(),key))
        return value


def _write(root, key, raw):
    blob = zlib.compress(raw, level=3)
    if len(blob) > MAX_BYTES:
        return
    with closing(_connect(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR REPLACE INTO structures VALUES(?,?,?,?,?)",
                     (key,blob,sha256(raw).hexdigest(),time_ns(),len(blob)))
        count, size = conn.execute("SELECT count(*), coalesce(sum(size),0) FROM structures").fetchone()
        while count > MAX_ENTRIES or size > MAX_BYTES:
            old = conn.execute("SELECT key,size FROM structures ORDER BY touched,key LIMIT 128").fetchall()
            for name,n in old:
                if count <= MAX_ENTRIES and size <= MAX_BYTES:
                    break
                conn.execute("DELETE FROM structures WHERE key=?", (name,))
                count -= 1
                size -= n


def cached_structure(repo, input_digest, calculate):
    root = getattr(getattr(repo,"store",None),"data_dir",None)
    if root is None:
        return calculate()
    key = _key(input_digest)
    try:
        value = _read(root,key)
        if value is not None:
            workload.record("theory.structure","cache_hit")
            return value
    except (OSError,sqlite3.Error,ValueError,zlib.error) as exc:
        workload.record("theory.structure","failed")
        logger.warning("三理论结构缓存读取失败，重算 %s: %s",key[:12],exc)
    value = calculate()
    # The persisted result is the same JSON contract the API and scan publish.
    raw = json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,
                     separators=(",",":")).encode()
    if len(raw) <= MAX_RAW:
        try:
            _write(root,key,raw)
            workload.record("theory.structure","completed")
        except (OSError,sqlite3.Error) as exc:
            workload.record("theory.structure","failed")
            logger.warning("三理论结构缓存写入失败 %s: %s",key[:12],exc)
    return json.loads(raw)

"""Versioned bounded SQLite cache for reconstructible F1 segment checkpoints."""
import json
import logging
import sqlite3
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version
from inspect import getfile
from pathlib import Path
from time import time_ns

from chan.xd import XD
from app.indicators import chan_f1, chan_compiled, chan_strokes

logger = logging.getLogger(__name__)
_MAX_ENTRY = 4 * 1024 * 1024
_MAX_BYTES = 64 * 1024 * 1024
_MAX_COUNT = 256


@lru_cache(maxsize=1)
def _version():
    digest = sha256(version("chan-lun-core").encode())
    for module in (chan_f1, chan_compiled, chan_strokes, XD):
        digest.update(Path(getfile(module)).read_bytes())
    return digest.hexdigest()


def _open(root):
    path = Path(root) / "research" / "theory-checkpoints.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("CREATE TABLE IF NOT EXISTS checkpoints (key TEXT PRIMARY KEY, data TEXT NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")
    return connection


def daily_f1_checkpoint(repo, symbol, price_basis, inputs, standard):
    root = getattr(getattr(repo, "store", None), "data_dir", None)
    if root is None:
        return chan_f1.analyze_f1(inputs, standard)
    key = json.dumps([_version(), symbol, price_basis, standard], separators=(",", ":"))
    with closing(_open(root)) as connection:
        row = connection.execute("SELECT data,digest FROM checkpoints WHERE key=?", (key,)).fetchone()
        checkpoint = {}
        if row is not None:
            data, digest = row
            if sha256(data.encode()).hexdigest() == digest:
                checkpoint = json.loads(data)
            else:
                logger.warning("F1 checkpoint checksum mismatch; rebuilding %s", symbol)
                with connection:
                    connection.execute("DELETE FROM checkpoints WHERE key=?", (key,))
        result = chan_f1.analyze_f1(inputs, standard, checkpoint=checkpoint)
        if checkpoint:
            data = json.dumps(checkpoint, separators=(",", ":"), allow_nan=False)
            size = len(data.encode())
            if size <= _MAX_ENTRY:
                with connection:
                    connection.execute("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?,?)",
                                       (key, data, sha256(data.encode()).hexdigest(), time_ns(), size))
                    entries = connection.execute("SELECT key,size FROM checkpoints ORDER BY touched DESC,key").fetchall()
                    total = 0
                    for i,(old_key,old_size) in enumerate(entries):
                        total += old_size
                        if i >= _MAX_COUNT or total > _MAX_BYTES:
                            connection.execute("DELETE FROM checkpoints WHERE key=?", (old_key,))
        return result

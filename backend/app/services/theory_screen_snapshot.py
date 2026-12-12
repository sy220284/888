"""Durable, atomic read model for complete closed-session market scans."""
import json
import re
import sqlite3
import zlib
from contextlib import closing, contextmanager
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from pydantic_core import from_json

from app.services.theory_immutable import freeze

_PREFIX = "theory-snapshot-"
_VERSION = 2
_KEEP_DATES = 32
_PROFILE_KEYS = ("asset_type", "period", "price_basis", "bi_standard")


class SnapshotCorrupt(ValueError):
    pass


def _profile(settings):
    return "/".join(settings[k] for k in _PROFILE_KEYS)


def _path(repo):
    return Path(repo.store.data_dir) / "theory-screen.sqlite3"


@contextmanager
def _reader(repo):
    file = _path(repo)
    if not file.exists():
        yield None
        return
    try:
        with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.execute("PRAGMA query_only=ON")
            # A just-created first publication may not have committed its schema.
            initialized = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='snapshots'"
            ).fetchone()
            yield db if initialized else None
    except sqlite3.DatabaseError as exc:
        raise SnapshotCorrupt("收盘快照数据库损坏，请保留原文件并重建收盘快照") from exc


def _decode(row):
    if row is None:
        return None
    task_id, checksum, packed = row
    try:
        raw = zlib.decompress(packed)
        if sha256(raw).hexdigest() != checksum:
            raise SnapshotCorrupt("收盘快照校验失败")
        payload = from_json(raw, cache_strings="keys")
    except SnapshotCorrupt:
        raise
    except (zlib.error, UnicodeError, ValueError) as exc:
        raise SnapshotCorrupt("收盘快照无法读取") from exc
    if not isinstance(payload, dict) or not {"rows", "errors", "settings", "as_of", "source_version"}.issubset(payload):
        raise SnapshotCorrupt("收盘快照结构不完整")
    version = payload.get("snapshot_schema")
    if version not in (1, _VERSION) or payload.get("task_id") != task_id:
        raise SnapshotCorrupt("收盘快照版本或身份不一致")
    # V1 could seal an incomplete universe, or even no successful rows.
    # Keep older fully successful snapshots readable; skip false publications.
    if version == 1 and (payload["errors"] or not payload["rows"]):
        return None
    return payload


def read_id(repo, task_id):
    if not re.fullmatch(_PREFIX + r"[0-9a-f]{64}", task_id):
        return None
    with _reader(repo) as db:
        return _decode(db.execute(
            "SELECT task_id, checksum, packed FROM snapshots WHERE task_id=?", (task_id,)
        ).fetchone()) if db else None


@lru_cache(maxsize=1)
def _verified_publication(row):
    # The key includes the actual compressed bytes from this SQLite read.
    # Same-id replacements or corruption must never hit the previous entry.
    return freeze(_decode(row))


def latest(repo, settings, cutoff, *, exact=False, overview=False):
    with _reader(repo) as db:
        if db is None:
            return None
        comparison = "=" if exact else "<="
        # A compact projection keeps the full membership for source validation
        # without reading thousands of chart proofs and signal dictionaries.
        if overview and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='screen_overview'").fetchone():
            row = db.execute(
                f"""SELECT s.task_id, o.checksum, o.packed FROM snapshots s
                    LEFT JOIN screen_overview o ON o.task_id=s.task_id AND o.source_checksum=s.checksum
                    WHERE s.profile=? AND s.deadline{comparison}? ORDER BY s.deadline DESC LIMIT 1""",
                (_profile(settings), cutoff.isoformat()),
            ).fetchone()
            if row and row[1] is not None:
                return _decode(row)
        rows = db.execute(
            f"""SELECT task_id, checksum, packed FROM snapshots
                WHERE profile=? AND deadline{comparison}? ORDER BY deadline DESC""",
            (_profile(settings), cutoff.isoformat()),
        )
        for row in rows:
            payload = _verified_publication(row)
            if payload is not None:
                return payload
        return None


def publish(repo, payload, *, validate, ledger_observations=None, observed_on=None, algorithm=None):
    settings, deadline, source = (payload[k] for k in ("settings", "as_of", "source_version"))
    symbols = [row["symbol"] for row in payload["rows"]] + list(payload["errors"])
    if (not payload["complete"] or not payload["done"] or payload["absent"]
            or payload["errors"] or not symbols
            or len(symbols) != len(set(symbols)) or len(symbols) != payload["total"]):
        raise ValueError("只能发布所有证券均计算成功且已核验的完整收盘快照")
    profile = _profile(settings)
    task_id = _PREFIX + sha256(f"{_VERSION}/{profile}/{deadline}/{source}".encode()).hexdigest()
    payload = {**payload, "snapshot_schema": _VERSION, "task_id": task_id}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    checksum, packed = sha256(raw).hexdigest(), zlib.compress(raw)
    fields = ("symbol", "latest_bar", "chan", "elliott", "gann")
    overview = {**payload, "rows": [{k: row.get(k) for k in fields} for row in payload["rows"]]}
    compact = json.dumps(overview, separators=(",", ":"), allow_nan=False).encode()
    projection = (task_id, checksum, sha256(compact).hexdigest(), zlib.compress(compact, level=1))
    # Build the immutable read model outside the write transaction. Readers
    # still verify database membership and current market sources on every call.
    _verified_publication((task_id, checksum, packed))
    file = _path(repo)
    file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(file, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            profile TEXT NOT NULL, deadline TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE,
            checksum TEXT NOT NULL, packed BLOB NOT NULL, PRIMARY KEY(profile, deadline)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS screen_overview (
            task_id TEXT PRIMARY KEY, source_checksum TEXT NOT NULL,
            checksum TEXT NOT NULL, packed BLOB NOT NULL)""")
        validate()
        if ledger_observations is not None:
            from datetime import date

            from app.services.theory_forward_ledger import register_in_transaction

            register_in_transaction(db, ledger_observations, date.fromisoformat(deadline),
                                    observed_on=observed_on, settings=settings, algorithm=algorithm)
        db.execute("""INSERT INTO snapshots VALUES (?, ?, ?, ?, ?)
                     ON CONFLICT(profile, deadline) DO UPDATE SET
                     task_id=excluded.task_id, checksum=excluded.checksum, packed=excluded.packed""",
                   (profile, deadline, task_id, checksum, packed))
        db.execute("""DELETE FROM snapshots WHERE profile=? AND deadline IN (
                       SELECT deadline FROM snapshots WHERE profile=?
                       ORDER BY deadline DESC LIMIT -1 OFFSET ?)""",
                   (profile, profile, _KEEP_DATES))
        db.execute("INSERT OR REPLACE INTO screen_overview VALUES (?,?,?,?)", projection)
        db.execute("DELETE FROM screen_overview WHERE task_id NOT IN (SELECT task_id FROM snapshots)")
    return payload

"""Durable, atomic read model for complete closed-session market scans."""
import json
import re
import sqlite3
import zlib
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

_PREFIX = "theory-snapshot-"
_VERSION = 3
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
        payload = json.loads(raw)
    except (zlib.error, UnicodeError, json.JSONDecodeError) as exc:
        raise SnapshotCorrupt("收盘快照无法读取") from exc
    if not isinstance(payload, dict) or not {"rows", "errors", "settings", "as_of", "source_version"}.issubset(payload):
        raise SnapshotCorrupt("收盘快照结构不完整")
    version = payload.get("snapshot_schema")
    if version not in (1, 2, _VERSION) or payload.get("task_id") != task_id:
        raise SnapshotCorrupt("收盘快照版本或身份不一致")
    # Older publications lack a mandatory evaluability contract. Preserve
    # their stored bytes but do not use them as current or historical signals.
    if version != _VERSION:
        return None
    _validate_admission(payload["rows"])
    return payload


def read_id(repo, task_id):
    if not re.fullmatch(_PREFIX + r"[0-9a-f]{64}", task_id):
        return None
    with _reader(repo) as db:
        return _decode(db.execute(
            "SELECT task_id, checksum, packed FROM snapshots WHERE task_id=?", (task_id,)
        ).fetchone()) if db else None


def latest(repo, settings, cutoff, *, exact=False):
    with _reader(repo) as db:
        if db is None:
            return None
        comparison = "=" if exact else "<="
        rows = db.execute(
            f"""SELECT task_id, checksum, packed FROM snapshots
                WHERE profile=? AND deadline{comparison}? ORDER BY deadline DESC""",
            (_profile(settings), cutoff.isoformat()),
        )
        for row in rows:
            payload = _decode(row)
            if payload is not None:
                return payload
        return None


def _validate_admission(rows):
    for row in rows:
        if type(row.get("evaluable")) is not bool:
            raise SnapshotCorrupt("收盘快照缺少明确可判定状态")
        if not row["evaluable"] and (any(row.get(name) is not None for name in ("chan", "elliott", "gann"))
                                     or row.get("signal_evidence")):
            raise SnapshotCorrupt("不可判定的收盘快照含有方向证据")


def publish(repo, payload, *, validate, ledger_observations=None, observed_on=None, algorithm=None):
    settings, deadline, source = (payload[k] for k in ("settings", "as_of", "source_version"))
    symbols = [row["symbol"] for row in payload["rows"]] + list(payload["errors"])
    if (not payload["complete"] or not payload["done"] or payload["absent"]
            or payload["errors"] or not symbols
            or len(symbols) != len(set(symbols)) or len(symbols) != payload["total"]):
        raise ValueError("只能发布所有证券均计算成功且已核验的完整收盘快照")
    _validate_admission(payload["rows"])
    profile = _profile(settings)
    task_id = _PREFIX + sha256(f"{_VERSION}/{profile}/{deadline}/{source}".encode()).hexdigest()
    payload = {**payload, "snapshot_schema": _VERSION, "task_id": task_id}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    checksum, packed = sha256(raw).hexdigest(), zlib.compress(raw)
    file = _path(repo)
    file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(file, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            profile TEXT NOT NULL, deadline TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE,
            checksum TEXT NOT NULL, packed BLOB NOT NULL, PRIMARY KEY(profile, deadline)
        )""")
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
    return payload

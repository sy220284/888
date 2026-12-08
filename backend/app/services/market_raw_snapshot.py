"""Shared, reproducible raw daily read model; original partitions remain authoritative.

Build at ingestion, publish one catalog atomically, and only read blocks whose
source identities cover the requested dates. Historical edits, removals and
unmanaged writes cannot turn a previously published cache into current data.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from time import time

import polars as pl
from tivelo_data.legacy.repository_files import date_partition_files, identity

from app.enriched_generation import _exclusive_generation_lock
from app.polars_guard import guarded_collect

logger = logging.getLogger(__name__)

_FIELDS = ("open", "high", "low", "close", "volume")
_FORMAT = 1
_BLOCK = re.compile(r"[0-9a-f]{64}\.parquet")
# Only obsolete, reconstructible blocks are collected. A long-lived reader
# whose block was retired must fail rather than return an unverified result.
_GRACE_SECONDS = 86400


_READ_SCOPE = ContextVar("raw_market_read_scope", default=None)
_READ_PLANS = ContextVar("raw_market_read_plans", default=None)
_READ_AUXILIARY = ContextVar("raw_market_auxiliary_files", default=None)


@contextmanager
def read_scope():
    """Pin one exact manifest per table and observation range per batch.

    Results are staged by the callers and only publish after this context
    exits normally. A changed archive invalidates the entire batch.
    """
    if _READ_SCOPE.get() is not None:
        yield
        return
    manifests = {}
    token = _READ_SCOPE.set(manifests)
    plans_token = _READ_PLANS.set({})
    auxiliary = {}
    aux_token = _READ_AUXILIARY.set(auxiliary)
    try:
        yield
        for (table, start, end), files in manifests.items():
            if files != date_partition_files(table, start, end):
                raise ValueError("批量计算期间原始日 K 已更新，请重新运行")
        for path, stamp in auxiliary.items():
            if stamp != _auxiliary_identity(path):
                raise ValueError("行情读取期间复权或停牌证据已更新，请重新运行")
    finally:
        _READ_AUXILIARY.reset(aux_token)
        _READ_PLANS.reset(plans_token)
        _READ_SCOPE.reset(token)


def _auxiliary_identity(path):
    try:
        return identity(path.stat())
    except FileNotFoundError:
        return None


def pin_auxiliary(*paths):
    """Pin factor/status files, including absent files, with the raw manifest.

    A subsequent access must observe the same file revision. The enclosing
    read scope verifies them again after all prices have been assembled.
    """
    scope = _READ_AUXILIARY.get()
    if scope is None:
        return
    for path in paths:
        path = Path(path)
        stamp = _auxiliary_identity(path)
        if path in scope and scope[path] != stamp:
            raise ValueError("行情读取期间复权或停牌证据已更新，请重新运行")
        scope[path] = stamp


def select_files(table, start, end):
    scope = _READ_SCOPE.get()
    if scope is None:
        return date_partition_files(table, start, end)
    key = table, start, end
    if key not in scope:
        scope[key] = date_partition_files(table, start, end)
    return scope[key]


def verify_files(table, start, end, files):
    if _READ_SCOPE.get() is None and files != date_partition_files(table, start, end):
        raise ValueError("回测期间原始日 K 已更新，请重新运行")


def _directory(table: Path) -> Path:
    root = table.parent / "market_raw_snapshot_v1"
    directory = root / table.name
    if root.is_symlink() or directory.is_symlink():
        raise ValueError("计算行情快照目录不得使用符号链接")
    return directory


def _month(path: Path) -> str:
    return path.parent.name[5:12]


def _manifest(table, files):
    return {p.relative_to(table).as_posix(): list(value) for p, value in sorted(files.items())}


def _groups(files, *, catalog=None):
    # Seal years once they are complete. The active year uses monthly
    # blocks, keeping ordinary daily writes bounded to one month while
    # reducing a 25-year history to roughly 25-36 data files.
    groups = defaultdict(dict)
    if not files:
        return groups
    latest_year = max(_month(path)[:4] for path in files)
    for path, value in files.items():
        month = _month(path)
        year = month[:4]
        key = (year if year in catalog else month) if catalog is not None else (
            year if year < latest_year else month)
        groups[key][path] = value
    return groups


def _catalog(directory):
    path = directory / "catalog.json"
    if path.is_symlink():
        raise ValueError("计算行情快照索引不得使用符号链接")
    try:
        stamp = identity(path.stat())
    except FileNotFoundError:
        return {}
    return _load_catalog(path, stamp)


@lru_cache(maxsize=8)
def _load_catalog(path, stamp):
    result = json.loads(path.read_bytes())
    if identity(path.stat()) != stamp:
        raise ValueError("计算行情快照索引正在更新，请重新读取")
    if (not isinstance(result, dict) or result.get("format") != _FORMAT
            or not isinstance(result.get("months"), dict)):
        raise ValueError("计算行情快照索引格式无效")
    entries = result["months"]
    def valid_stamp(value):
        return isinstance(value, list) and len(value) == 5 and all(type(v) is int for v in value)

    for key, entry in entries.items():
        if (not re.fullmatch(r"\d{4}(?:-(?:0[1-9]|1[0-2]))?", key)
                or not isinstance(entry, dict)
                or not isinstance(entry.get("file"), str)
                or not _BLOCK.fullmatch(entry["file"])
                or not valid_stamp(entry.get("identity"))
                or not isinstance(entry.get("sources"), dict)
                or any(not valid_stamp(value) for value in entry["sources"].values())):
            raise ValueError("计算行情快照索引条目无效")
    return entries


def _file(directory, entry):
    name = entry["file"]
    if not _BLOCK.fullmatch(name):
        raise ValueError("计算行情快照文件名无效")
    path = directory / name
    if path.is_symlink() or not path.is_file() or list(identity(path.stat())) != entry["identity"]:
        raise ValueError("计算行情快照文件已变化，请重新构建")
    return path


def prepare(table: Path, scan, *, cancelled=None) -> dict:
    """Publish a full current raw catalog; only changed blocks are decoded again.

    The caller supplies the repository's canonical raw reader, so numeric
    casts, null semantics and mixed partition layouts cannot diverge.
    """
    directory = _directory(table)
    directory.mkdir(parents=True, exist_ok=True)
    with _exclusive_generation_lock(table.parent, f"raw_snapshot_{table.name}"):
        before = date_partition_files(table, date.min, date.max)
        try:
            previous = _catalog(directory)
        except (ValueError, OSError) as exc:
            # This read model is derived, not the market authority. Rebuild
            # it from canonical files, without trusting any damaged entries.
            logger.warning("重建损坏的计算行情索引: %s", exc)
            previous = {}
        current = {}
        built = 0
        for month, files in sorted(_groups(before).items()):
            if cancelled and cancelled():
                raise ValueError("计算行情快照构建已取消")
            manifest = _manifest(table, files)
            old = previous.get(month)
            if old and old["sources"] == manifest:
                try:
                    _file(directory, old)
                except (OSError, ValueError) as exc:
                    logger.warning("重建损坏的计算行情块 %s: %s", month, exc)
                else:
                    current[month] = old
                    continue
            frame = scan(files, [], _FIELDS).sort(["symbol", "date"])
            dates = {date.fromisoformat(path.parent.name[5:]) for path in files}
            if not set(frame["date"].unique().to_list()).issubset(dates):
                raise ValueError("原始日 K 数据日期与归档分区不一致")
            # A fresh identity permits repairing a corrupt old block without
            # replacing any file which another reader may already have pinned.
            digest = sha256(uuid.uuid4().bytes + json.dumps(
                manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            target = directory / (digest + ".parquet")
            temp = directory / (uuid.uuid4().hex + ".tmp")
            try:
                frame.write_parquet(temp, compression="zstd", row_group_size=4096, statistics=True)
                with temp.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
            current[month] = {"sources": manifest, "file": target.name,
                              "identity": list(identity(target.stat()))}
            built += 1
        if before != date_partition_files(table, date.min, date.max):
            raise ValueError("行情快照构建期间原档案已更新，请重新构建")
        if cancelled and cancelled():
            raise ValueError("计算行情快照构建已取消")
        # Catalog itself is the commit point. Old complete versions remain
        # readable through their immutable files during concurrent publication.
        tmp = directory / (uuid.uuid4().hex + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump({"format": _FORMAT, "months": current}, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, directory / "catalog.json")
            if os.name != "nt":
                fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            tmp.unlink(missing_ok=True)
        live = {entry["file"] for entry in current.values()}
        for path in directory.glob("*.parquet"):
            if (_BLOCK.fullmatch(path.name) and path.name not in live
                    and time() - path.stat().st_mtime > _GRACE_SECONDS):
                # A Windows reader may still have this obsolete file open.
                try:
                    path.unlink()
                except PermissionError:
                    continue
        return {"blocks": len(current), "rebuilt": built, "reused": len(current)-built}


def _read_plan(table, files, entries):
    """Resolve coverage once per verified manifest, independent of symbols."""
    guards = {}
    missing = {}
    dates = []
    indexed_days = {}
    actual_by_day = defaultdict(dict)
    # The selector has already verified direct date=<ISO>/file.parquet paths.
    # Use their two path components once, rather than reconstructing and
    # sorting a relative-path manifest for every trading day.
    for path, stamp in files.items():
        actual_by_day[path.parent.name][path] = stamp
    for day, actual in actual_by_day.items():
        month = day[5:12]
        block = month[:4] if month[:4] in entries else month
        entry = entries.get(block)
        if entry is None:
            missing.update(actual)
            continue
        if block not in indexed_days:
            by_day = defaultdict(dict)
            for name, stamp in entry["sources"].items():
                by_day[name.split("/", 1)[0]][name] = stamp
            indexed_days[block] = by_day
        observed = {f"{day}/{path.name}": list(stamp) for path, stamp in actual.items()}
        if indexed_days[block].get(day) == observed:
            guards[block] = entry
            dates.append(date.fromisoformat(day[5:]))
        else:
            missing.update(actual)
    return list(guards.values()), missing, sorted(dates)


def read(table, files, symbols, fields, scan):
    """Use only exact source-covered blocks; validate immutable blocks on every read."""
    directory = _directory(table)
    entries = _catalog(directory)
    if not entries:
        return scan(files, symbols, fields)
    plans = _READ_PLANS.get()
    key = (table, id(files), id(entries))
    cached = plans.get(key) if plans is not None else None
    if cached is None:
        plan = _read_plan(table, files, entries)
        # Retain references to avoid object-id reuse on changed manifests.
        if plans is not None and any(files is f for f in _READ_SCOPE.get().values()):
            plans[key] = (files, entries, plan)
    else:
        plan = cached[2]
    guards, missing, dates = plan
    paths = [_file(directory, entry) for entry in guards]
    frames = []
    if paths:
        query = pl.scan_parquet(paths, glob=False).filter(pl.col("date").is_in(dates))
        if symbols:
            query = query.filter(pl.col("symbol").is_in(symbols))
        frames.append(guarded_collect(query.select("symbol", "date", *(f"raw_{name}" for name in fields))))
        for entry in guards:
            _file(directory, entry)
    if missing:
        frames.append(scan(missing, symbols, fields))
    return pl.concat(frames) if len(frames) > 1 else frames[0]

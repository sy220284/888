"""Prospective F1 evidence, committed with the verified close snapshot.

Legacy ledger files are preserved, but cannot establish prospective results.
All horizons count actual daily bars after first observed close.
"""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, time
from math import isfinite
from pathlib import Path

from tivelo_contracts.errors import TiveloError

from app.market_time import CN_TZ
from app.services.theory_benchmark_metrics import day
from app.services.theory_truth_metrics import HORIZONS, forward_excursion

_FILE = "theory-screen.sqlite3"
_CATEGORIES = ("first_points", "second_points", "third_points")
_KEYS = ("asset_type", "period", "price_basis", "bi_standard")
DEFAULT_PROFILE = dict(zip(_KEYS, ("stock", "day", "qfq", "81"), strict=True))


def _path(repo):
    return Path(repo.store.data_dir) / _FILE


def _scope(settings, algorithm):
    if algorithm is None:
        from app.services.theory_structure_store import code_version
        algorithm = code_version()
    profile = dict(DEFAULT_PROFILE if settings is None else settings)
    return json.dumps([profile[k] for k in _KEYS], separators=(",", ":")), algorithm


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS forward_entries_v2 (
        identity TEXT PRIMARY KEY, profile TEXT NOT NULL, algorithm TEXT NOT NULL,
        symbol TEXT NOT NULL, level TEXT NOT NULL, category TEXT NOT NULL,
        kind TEXT NOT NULL, dt TEXT NOT NULL, confirmed_dt TEXT NOT NULL,
        registered_on TEXT NOT NULL, direction INTEGER NOT NULL,
        entry_close REAL, h5_json TEXT, h10_json TEXT, h20_json TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS forward_status_v2 (
        profile TEXT NOT NULL, algorithm TEXT NOT NULL, pending_on TEXT,
        error TEXT, PRIMARY KEY(profile, algorithm))""")


def _connect(repo):
    file = _path(repo)
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=15)
    try:
        _schema(db)
        db.commit()
    except BaseException:
        db.close()
        raise
    return db


def extract_f1_points(payload):
    """Confirmed F1 points of one frozen payload, as ledger rows.

    Mirrors evaluate_chan_points' F1 identity (level, category, kind, dt)
    and its future-confirmation guard: points confirmed after the payload
    cutoff are skipped, never registered.
    """
    coverage = payload.get("daily_coverage") or {}
    # A post-gap structure can still be inspected, but it must not enter the
    # prospective confirmed-point sample or be promoted from a stored projection.
    if coverage.get("status", "checked") != "checked" or coverage.get("calendar_tail_unverified"):
        return []
    chan = payload.get("chan") or {}
    cutoff = day(payload["cutoff"]) if payload.get("cutoff") else None
    if payload.get("section") == "screen":
        return [point for point in payload.get("f1_points", [])
                if cutoff is None or day(point["confirmed_dt"]) <= cutoff]
    points = []
    for level in (chan.get("f1") or {}).get("levels", []):
        chain = level.get("next_level_points") or {}
        for category in _CATEGORIES:
            for point in chain.get(category, []):
                kind = str(point.get("kind") or "")
                direction = 1 if kind.startswith("buy") else -1 if kind.startswith("sell") else 0
                if not direction or not point.get("confirmed_dt") or not point.get("dt"):
                    continue
                known = day(point["confirmed_dt"])
                if cutoff is not None and known > cutoff:
                    continue
                points.append({"level": str(level.get("level")),
                               "category": category, "kind": kind,
                               "dt": str(point["dt"]), "confirmed_dt": str(point["confirmed_dt"]),
                               "direction": direction})
    return points


def register_in_transaction(db, observations, cutoff, *, observed_on, settings=None, algorithm=None):
    """Only the actual closed-session observation may register; never a replay."""
    if cutoff != observed_on:
        return 0
    profile, algorithm = _scope(settings, algorithm)
    _schema(db)
    values = []
    for symbol, points in observations:
        for point in points:
            if day(point["confirmed_dt"]) > cutoff or point["direction"] not in (1, -1):
                continue
            identity = json.dumps([profile, algorithm, symbol, point["level"], point["category"],
                                   point["kind"], point["dt"]], separators=(",", ":"))
            values.append((identity, profile, algorithm, symbol, point["level"], point["category"],
                           point["kind"], point["dt"], point["confirmed_dt"], cutoff.isoformat(),
                           point["direction"]))
    cursor = db.executemany(
        """INSERT OR IGNORE INTO forward_entries_v2
           (identity,profile,algorithm,symbol,level,category,kind,dt,confirmed_dt,registered_on,direction)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""", values)
    db.execute("""INSERT INTO forward_status_v2 VALUES (?,?,?,NULL)
        ON CONFLICT(profile,algorithm) DO UPDATE SET pending_on=excluded.pending_on,error=NULL""",
               (profile, algorithm, cutoff.isoformat()))
    # A new close advances open horizons from earlier calculation versions too.
    db.execute("""UPDATE forward_status_v2 SET pending_on=? WHERE profile=? AND algorithm IN (
        SELECT algorithm FROM forward_entries_v2 WHERE profile=? AND algorithm<>?
        AND (h5_json IS NULL OR h10_json IS NULL OR h20_json IS NULL))""",
               (cutoff.isoformat(), profile, profile, algorithm))
    return cursor.rowcount


def register_points(repo, symbol, payload, cutoff, *, observed_on, settings=None, algorithm=None):
    """Explicit prospective observation (tests/research); production uses the snapshot transaction."""
    return register_batch(repo, [(symbol, extract_f1_points(payload))], cutoff,
                          observed_on=observed_on, settings=settings, algorithm=algorithm)


def register_batch(repo, observations, cutoff, *, observed_on, settings=None, algorithm=None):
    with closing(_connect(repo)) as db, db:
        return register_in_transaction(db, observations, cutoff, observed_on=observed_on,
                                       settings=settings, algorithm=algorithm)


def _daily_bars(repo, symbol, start, end, profile):
    from app.services.three_theories import _prepare_history

    asset, _, basis, _ = json.loads(profile)
    if repo.resolve_asset_type(symbol) != asset:
        raise ValueError("账本证券资产口径不一致")
    prepared = _prepare_history(repo, symbol, start, end,
                                datetime.combine(end, time(23, 59), CN_TZ), basis)
    sessions, nontrading, history = prepared.sessions, prepared.nontrading, prepared.history
    if start not in sessions:
        raise ValueError("首次观察日缺少交易日历证据")
    by_day = {bar["date"]: bar for bar in history}
    bars = []
    for session in sessions:
        if session < start:
            continue
        if session > end:
            break
        if session in by_day:
            bars.append(by_day[session])
        elif session not in nontrading or session == start:
            break
    return bars, basis


def backfill(repo, as_of, *, settings=None, algorithm=None, load_bars=None):
    """Resolve each horizon from the actual first registered close, never a later substitute."""
    profile, algorithm = _scope(settings, algorithm)
    basis = json.loads(profile)[2]
    resolved = {f"h{h}": 0 for h in HORIZONS}
    with closing(_connect(repo)) as db:
        pending = db.execute("""SELECT identity,symbol,registered_on,direction,entry_close,
            h5_json,h10_json,h20_json FROM forward_entries_v2 WHERE profile=? AND algorithm=?
            AND (h5_json IS NULL OR h10_json IS NULL OR h20_json IS NULL)""",
                             (profile, algorithm)).fetchall()
        grouped = defaultdict(list)
        for row in pending:
            known = day(row[2])
            if known <= as_of:
                grouped[row[1], known].append(row)
        writes = defaultdict(list)
        errors = {}
        for (symbol, known), rows in grouped.items():
            try:
                bars, actual_basis = (load_bars(repo, symbol, known, as_of) if load_bars
                                      else _daily_bars(repo, symbol, known, as_of, profile))
                if actual_basis != basis:
                    raise ValueError("账本复权口径不一致")
                if not bars or day(bars[0]["date"]) != known:
                    continue
                if any(not all(isfinite(b[k]) and b[k] > 0 for k in ("open","high","low","close"))
                       or not b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]
                       for b in bars):
                    raise ValueError("账本行情价格无效")
            except (ValueError, OSError, KeyError, TypeError, TiveloError) as exc:
                errors[symbol] = str(exc)
                continue
            for identity, _, _, direction, entry_close, *stored in rows:
                updates = {}
                if entry_close is None:
                    updates["entry_close"] = bars[0]["close"]
                for horizon, existing in zip(HORIZONS, stored, strict=True):
                    if existing is not None:
                        continue
                    outcome = forward_excursion(bars, 0, direction, horizon)
                    if outcome is None:
                        continue
                    updates[f"h{horizon}_json"] = json.dumps(
                        {**outcome, "hit": int(outcome["fwd"] > 0)}, allow_nan=False)
                    resolved[f"h{horizon}"] += 1
                if updates:
                    writes[tuple(updates)].append((*updates.values(), identity))
        with db:
            for keys, values in writes.items():
                db.executemany("UPDATE forward_entries_v2 SET {} WHERE identity=?".format(
                    ", ".join(f"{key}=COALESCE({key},?)" for key in keys)), values)
            db.execute("""INSERT INTO forward_status_v2 VALUES (?,?,?,?)
                ON CONFLICT(profile,algorithm) DO UPDATE SET pending_on=excluded.pending_on,error=excluded.error""",
                       (profile, algorithm, as_of.isoformat() if errors else None,
                        json.dumps(errors, ensure_ascii=False) if errors else None))
    return {"examined": len(pending), "resolved": resolved, "errors": errors}


def pending_versions(repo, settings):
    profile, _ = _scope(settings, "")
    if not _path(repo).exists():
        return []
    with closing(_connect(repo)) as db:
        return [row[0] for row in db.execute(
            "SELECT algorithm FROM forward_status_v2 WHERE profile=? AND pending_on IS NOT NULL", (profile,))]


def summary(repo, *, settings=None, algorithm=None):
    """Only current matching prospective evidence; old ledger is never mixed in."""
    profile, algorithm = _scope(settings, algorithm)
    out = {"registered": 0, "pending": 0, "resolved": {f"h{h}": 0 for h in HORIZONS},
           "hits": {f"h{h}": 0 for h in HORIZONS}, "backfill_pending": False}
    if not _path(repo).exists():
        return out
    with closing(_connect(repo)) as db:
        rows = db.execute("SELECT h5_json,h10_json,h20_json FROM forward_entries_v2 WHERE profile=? AND algorithm=?",
                          (profile, algorithm)).fetchall()
        status = db.execute("SELECT pending_on,error FROM forward_status_v2 WHERE profile=? AND algorithm=?",
                            (profile, algorithm)).fetchone()
        previous = db.execute("""SELECT algorithm, count(*),
            sum(h5_json IS NULL OR h10_json IS NULL OR h20_json IS NULL)
            FROM forward_entries_v2 WHERE profile=? AND algorithm<>? GROUP BY algorithm""",
                              (profile, algorithm)).fetchall()
    if previous:
        out["previous_versions"] = [{"algorithm": v, "registered": n, "pending": pending}
                                    for v, n, pending in previous]
    out["registered"] = len(rows)
    out["backfill_pending"] = bool(status and status[0])
    for row in rows:
        out["pending"] += int(any(raw is None for raw in row))
        for horizon, raw in zip(HORIZONS, row, strict=True):
            if raw is not None:
                key = f"h{horizon}"
                out["resolved"][key] += 1
                out["hits"][key] += int(json.loads(raw)["hit"])
    return out

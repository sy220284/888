"""F1 forward ledger: daily registration of newly confirmed F1 points.

Mechanism only.  Each close snapshot registers the F1 points the frozen
payload newly confirms (deduplicated by point identity); when h5/h10/h20
horizons mature, outcomes are backfilled from actual later bars with the
truth layer's own forward_excursion — no second evaluator.  Samples
accumulate over time; the first expectation report at n>=100 is a later
milestone, not this module.  Scores are never probabilities.

Storage is a small SQLite file next to the theory screen snapshots
(repo.store.data_dir/theory-forward-ledger.sqlite3), the same runtime-data
pattern as theory_screen_snapshot.  Nothing here is committed to git.
"""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from app.services.theory_benchmark_metrics import day
from app.services.theory_truth_metrics import HORIZONS, forward_excursion

_FILE = "theory-forward-ledger.sqlite3"
_CATEGORIES = ("first_points", "second_points", "third_points")


def _path(repo):
    return Path(repo.store.data_dir) / _FILE


def _connect(repo):
    file = _path(repo)
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS entries (
        identity TEXT PRIMARY KEY, symbol TEXT NOT NULL,
        level TEXT NOT NULL, category TEXT NOT NULL, kind TEXT NOT NULL,
        dt TEXT NOT NULL, confirmed_dt TEXT NOT NULL,
        registered_on TEXT NOT NULL, direction INTEGER NOT NULL,
        entry_close REAL, price_basis TEXT,
        h5_json TEXT, h10_json TEXT, h20_json TEXT)""")
    db.commit()
    return db


def extract_f1_points(payload):
    """Confirmed F1 points of one frozen payload, as ledger rows.

    Mirrors evaluate_chan_points' F1 identity (level, category, kind, dt)
    and its future-confirmation guard: points confirmed after the payload
    cutoff are skipped, never registered.
    """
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


def register_points(repo, symbol, payload, cutoff):
    """Register newly confirmed F1 points from one snapshot payload.

    Idempotent by point identity; returns the number of newly registered
    points.  Registration never raises into the screen job: a payload
    without an F1 chain simply registers nothing.
    """
    return register_batch(repo, [(symbol, extract_f1_points(payload))], cutoff)


def register_batch(repo, observations, cutoff):
    """Register only verified observations with one durable transaction."""
    registered_on = cutoff.isoformat() if isinstance(cutoff, date) else str(cutoff)
    values = []
    for symbol, points in observations:
        for point in points:
            identity = "|".join((symbol, point["level"], point["category"],
                                 point["kind"], point["dt"]))
            values.append((identity, symbol, point["level"], point["category"],
                           point["kind"], point["dt"], point["confirmed_dt"],
                           registered_on, point["direction"]))
    if not values:
        return 0
    with closing(_connect(repo)) as db, db:
        cursor = db.executemany(
            """INSERT OR IGNORE INTO entries
               (identity, symbol, level, category, kind, dt, confirmed_dt,
                registered_on, direction) VALUES (?,?,?,?,?,?,?,?,?)""", values)
        return cursor.rowcount


def _qfq_bars(repo, symbol, start, end):
    """Daily bars in the screen's qfq basis, via the production kernel.

    Falls back to raw prices (basis "raw") when the symbol carries no
    adjustment-factor record; the basis is stored per entry so a reader
    never mistakes the two.
    """
    from app.services.theory_price_basis import TheoryInputError, project_prices

    asset = repo.resolve_asset_type(symbol)
    frame = repo.get_backtest_raw_daily([symbol], start, end,
                                        asset_type=asset, include_volume=True)
    rows = [{"date": row["date"], "open": row["raw_open"], "high": row["raw_high"],
             "low": row["raw_low"], "close": row["raw_close"],
             "volume": row["raw_volume"]}
            for row in frame.sort("date").to_dicts()]
    if not rows:
        return [], "raw"
    try:
        events = [{"trade_date": row["trade_date"], "ex_factor": row["ex_factor"]}
                  for row in repo.get_theory_factor_events(symbol, end, asset).to_dicts()]
        bars, _meta = project_prices(rows, events, symbol, end, "qfq")
        return bars, "qfq"
    except TheoryInputError:
        return rows, "raw"


def backfill(repo, as_of, *, load_bars=None):
    """Resolve matured horizons for pending entries from actual later bars.

    Entry is the first bar on or after confirmed_dt (the first actual
    replay sighting, matching the truth layer); each horizon is scored
    independently with forward_excursion as soon as its bars exist.
    load_bars, when given, is called as (repo, symbol, start, end) and
    must return (bars, price_basis).  Returns {"examined": n, "resolved":
    {horizon: newly_resolved}}.
    """
    load = load_bars or _qfq_bars
    resolved = {f"h{h}": 0 for h in HORIZONS}
    with closing(_connect(repo)) as db:
        pending = db.execute(
            """SELECT identity, symbol, confirmed_dt, direction, entry_close,
                      h5_json, h10_json, h20_json FROM entries
               WHERE h5_json IS NULL OR h10_json IS NULL OR h20_json IS NULL"""
        ).fetchall()
        grouped = defaultdict(list)
        for row in pending:
            known = day(row[2])
            if known <= as_of:
                grouped[row[1], known].append(row)
        writes = defaultdict(list)
        for (symbol, known), rows in grouped.items():
            try:
                bars, basis = load(repo, symbol, known - timedelta(days=30), as_of)
            except (ValueError, OSError):
                continue
            if not bars:
                continue
            entry = next((i for i, bar in enumerate(bars) if day(bar["date"]) >= known), None)
            if entry is None:
                continue
            for identity, _, _, direction, entry_close, *stored in rows:
                updates = {}
                if entry_close is None:
                    updates["entry_close"] = bars[entry]["close"]
                    updates["price_basis"] = basis
                for horizon, existing in zip(HORIZONS, stored, strict=True):
                    if existing is not None:
                        continue
                    outcome = forward_excursion(bars, entry, direction, horizon)
                    if outcome is None:
                        continue
                    updates[f"h{horizon}_json"] = json.dumps(
                        {**outcome, "hit": int(outcome["fwd"] > 0)}, ensure_ascii=False)
                    resolved[f"h{horizon}"] += 1
                if updates:
                    writes[tuple(updates)].append((*updates.values(), identity))
        with db:
            for keys, values in writes.items():
                db.executemany(
                    "UPDATE entries SET {} WHERE identity=?".format(
                        ", ".join(f"{key}=?" for key in keys)), values)
    return {"examined": len(pending), "resolved": resolved}


def summary(repo):
    """Ledger counts for the UI label.  Hit counts are descriptive only."""
    file = _path(repo)
    if not file.exists():
        return {"registered": 0, "pending": 0,
                "resolved": {f"h{h}": 0 for h in HORIZONS},
                "hits": {f"h{h}": 0 for h in HORIZONS}}
    with closing(_connect(repo)) as db:
        rows = db.execute(
            "SELECT h5_json, h10_json, h20_json FROM entries").fetchall()
    out = {"registered": len(rows), "pending": 0,
           "resolved": {f"h{h}": 0 for h in HORIZONS},
           "hits": {f"h{h}": 0 for h in HORIZONS}}
    for row in rows:
        done = 0
        for horizon, raw in zip(HORIZONS, row, strict=True):
            if raw is None:
                continue
            done += 1
            key = f"h{horizon}"
            out["resolved"][key] += 1
            out["hits"][key] += int(json.loads(raw)["hit"])
        if done < len(HORIZONS):
            out["pending"] += 1
    return out

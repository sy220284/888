"""Truth-layer outcome accounting for the three theories.

Companion to theory_forward_metrics: that module scores the production
forecast's *selected* items, while this one scores the underlying signal
events themselves — every Chan point the frozen payload asserts, every
governance-ranked Elliott scenario, and every emitted Gann time window —
against the actual future path, next to naive or randomised baselines.

Causality discipline matches the rest of the benchmark: pen-level Chan
points carry no first-confirmation ledger, so the earliest honest
assertion time is the observation cutoff (the production forecast takes
the same position); F1 points carry an actual confirmed_dt and are
entered at the first session close on or after it; Elliott scenarios and
Gann windows come from payloads frozen at the cutoff and only resolve
on bars after it.
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from statistics import median

from app.services.theory_benchmark_metrics import day, extrema
from app.services.theory_forward_metrics import evaluate_wave_invalidation

HORIZONS = (5, 10, 20)


def forward_excursion(bars, entry, direction, horizon):
    """Direction-signed forward return and favourable/adverse excursions.

    Entry is the close of bar `entry`; the scored path is the next
    `horizon` bars.  Returns None when the full horizon is unobservable.
    """
    if entry < 0 or entry + horizon >= len(bars):
        return None
    close = bars[entry]["close"]
    path = bars[entry + 1: entry + horizon + 1]
    fwd = direction * (bars[entry + horizon]["close"] / close - 1)
    if direction == 1:
        fav = max(b["high"] for b in path) / close - 1
        adv = 1 - min(b["low"] for b in path) / close
    else:
        fav = 1 - min(b["low"] for b in path) / close
        adv = max(b["high"] for b in path) / close - 1
    return {"fwd": fwd, "fav": fav, "adv": adv}


def evaluate_chan_points(payload, all_bars, metrics, seen, samples, *, after=None):
    """Score every Chan point the frozen payload asserts, once per point.

    Pen points are scored only when their pivot date sits inside the
    payload's last five bars — the recency window the production
    forecast uses — and are entered at the cutoff close.  Quasi third
    points are candidates built from the latest completed segment and
    are likewise entered at the cutoff close.  F1 points are entered at
    their confirmed_dt session close. `after` excludes points already known
    at the split. `seen` dedupes across cutoffs for one instrument.
    """
    chan = payload.get("chan") or {}
    if not chan:
        return
    bars = payload["bars"]
    axis = {day(b["date"]): i for i, b in enumerate(all_bars)}
    cutoff = day(payload["cutoff"])
    if cutoff not in axis:
        return
    origin = axis[cutoff]

    def score(bucket, direction, entry):
        for horizon in HORIZONS:
            outcome = forward_excursion(all_bars, entry, direction, horizon)
            m = metrics[bucket]
            if outcome is None:
                m[f"h{horizon}_unavailable"] += 1
                continue
            m[f"h{horizon}_n"] += 1
            m[f"h{horizon}_fwd_sum"] += outcome["fwd"]
            m[f"h{horizon}_fav_sum"] += outcome["fav"]
            m[f"h{horizon}_adv_sum"] += outcome["adv"]
            m[f"h{horizon}_hit"] += int(outcome["fwd"] > 0)
            m[f"h{horizon}_excursion_win"] += int(outcome["fav"] > outcome["adv"])
            samples.append({"bucket": bucket, "horizon": horizon, **outcome})

    recent = day(bars[-min(5, len(bars))]["date"])
    for key, direction in (("buy_points", 1), ("sell_points", -1)):
        for point in chan.get(key, []):
            when = day(point["dt"])
            if when < recent or when > cutoff:
                continue
            identity = ("pen", key, point.get("type"), str(point["dt"]))
            if identity in seen:
                continue
            seen.add(identity)
            score("chan_pen_all", direction, origin)
            score(f"chan_pen_type{point.get('type')}", direction, origin)
    for point in chan.get("quasi_points", []):
        direction = {"quasi_buy3": 1, "quasi_sell3": -1}.get(point.get("kind"), 0)
        if not direction:
            continue
        identity = ("quasi", point["kind"], point.get("center_index"),
                    str(point.get("leave_end_dt")))
        if identity in seen:
            continue
        seen.add(identity)
        score(f"chan_{point['kind']}", direction, origin)
    dates = [day(b["date"]) for b in all_bars]
    for level in (chan.get("f1") or {}).get("levels", []):
        chain = level.get("next_level_points") or {}
        for category in ("first_points", "second_points", "third_points"):
            for point in chain.get(category, []):
                kind = str(point.get("kind") or "")
                direction = 1 if kind.startswith("buy") else -1 if kind.startswith("sell") else 0
                if not direction or not point.get("confirmed_dt"):
                    continue
                known = day(point["confirmed_dt"])
                if known > cutoff:
                    raise ValueError("future F1 confirmation")
                if after is not None and known <= after:
                    continue
                identity = ("f1", level.get("level"), category, kind, str(point.get("dt")))
                if identity in seen:
                    continue
                seen.add(identity)
                entry = bisect_left(dates, known)
                if entry >= len(dates):
                    continue
                score(f"chan_f1_{category}", direction, entry)


def _identity_key(identity):
    return identity["pattern"], tuple(identity["points"])


def evaluate_elliott_ranks(scenarios, future_bars, metrics, seen):
    """Outcome accounting per governance rank (primary / co-leader / alternate).

    Only candidates carrying a live active projection (targets and an
    invalidation level) can resolve against the future path; the rest
    are counted as non-actionable so rank denominators stay honest.
    Each (group, identity) pair is scored once across cutoffs.
    """
    active = {}
    for record in scenarios.get("active", []):
        key = (record["pattern"], tuple(p["date"] for p in record["points"]))
        active[key] = record
    path = list(future_bars)[:60]
    for group in (scenarios.get("governance") or {}).get("groups", []):
        info = group["group"]
        gkey = (info["direction"], info["start"], info["end"], info["degree_index"])
        primary = group.get("primary")
        leaders = {_identity_key(x) for x in group.get("co_leaders", [])}
        for row in group.get("ranking", []):
            key = _identity_key(row["identity"])
            if primary is not None:
                role = "primary" if key == _identity_key(primary) else "alternate"
            else:
                role = "co_leader" if key in leaders else "alternate"
            dedupe = ("elliott", gkey, key)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            bucket = metrics[f"elliott_rank_{role}"]
            bucket["candidates"] += 1
            record = active.get(key)
            if record is None or not record.get("targets") or record.get("invalidation") is None:
                bucket["non_actionable"] += 1
                continue
            item = {"direction": record["forecast_direction"],
                    "invalidation": record["invalidation"],
                    "targets": [t["price"] for t in record["targets"]]}
            evaluate_wave_invalidation(item, path, bucket)
            evaluate_wave_invalidation(item, path, metrics[f"elliott_family_{record['pattern']}"])


def _event_indexes(bars, move_threshold=0.05, move_span=5):
    """Independent outcome events: radius-2 swing extremes or >=5% moves."""
    events = {i for i, _, _ in extrema(bars, 2)}
    for j in range(move_span, len(bars)):
        if abs(bars[j]["close"] / bars[j - move_span]["close"] - 1) >= move_threshold:
            events.add(j)
    return sorted(events)


def _hit(events, index, tolerance=2):
    i = bisect_left(events, index - tolerance)
    return i < len(events) and events[i] <= index + tolerance


def gann_window_family(method):
    if method.startswith("anniversary"):
        return "anniversary"
    if method.startswith("price_time"):
        return "price_time_square"
    if method == "fixed_cycle":
        return "fixed_cycle"
    return "other"


def evaluate_gann_time_windows(windows, all_bars, cutoff, metrics, seen, rng, *, shifts=20):
    """Hit accounting for emitted Gann time windows vs shifted baselines.

    A window hits when an independent radius-2 swing extreme or a >=5%
    five-session move lands within +/-2 sessions of the window's
    session.  The baseline repeats the identical test at `shifts`
    pseudo-windows displaced by seeded random offsets of 10..120
    sessions, so the comparison shares the series, the tolerance and
    the event density.  Each (method, axis, anchor, date) window is
    scored once across cutoffs.
    """
    dates = [day(b["date"]) for b in all_bars]
    axis = {d: i for i, d in enumerate(dates)}
    origin = axis.get(day(cutoff))
    if origin is None:
        return
    events = _event_indexes(all_bars)
    for item in windows:
        identity = ("gann_time", item["method"], item["axis"],
                    item["anchor_date"], item["date"])
        if identity in seen:
            continue
        seen.add(identity)
        bucket = metrics[f"gann_time_{gann_window_family(item['method'])}"]
        target = day(item["date"])
        if item["axis"] == "session_date":
            index = axis.get(target)
        else:
            index = bisect_left(dates, target)
            if index >= len(dates):
                index = None
        if index is None:
            bucket["session_unresolved"] += 1
            continue
        if index <= origin:
            bucket["not_future"] += 1
            continue
        if index < 2 or index > len(dates) - 3:
            bucket["edge_unavailable"] += 1
            continue
        hit = _hit(events, index)
        baseline_hits = baseline_n = 0
        for _ in range(shifts):
            offset = rng.randint(10, 120) * rng.choice((-1, 1))
            j = index + offset
            if 2 <= j <= len(dates) - 3:
                baseline_n += 1
                baseline_hits += int(_hit(events, j))
        for target_bucket in (bucket, metrics["gann_time_all"]):
            target_bucket["windows"] += 1
            target_bucket["hits"] += int(hit)
            target_bucket["baseline_hits"] += baseline_hits
            target_bucket["baseline_trials"] += baseline_n


def forward_baseline(bars, horizons=HORIZONS):
    """Naive all-bar forward statistics, long and short, per horizon."""
    result = {}
    for horizon in horizons:
        sides = {"long": [], "short": []}
        for entry in range(len(bars) - horizon):
            for side, direction in (("long", 1), ("short", -1)):
                outcome = forward_excursion(bars, entry, direction, horizon)
                if outcome is not None:
                    sides[side].append(outcome)
        result[horizon] = {
            side: {"n": len(values),
                   "hit_rate": (sum(o["fwd"] > 0 for o in values) / len(values)) if values else None,
                   "median_fwd": median(o["fwd"] for o in values) if values else None,
                   "median_fav": median(o["fav"] for o in values) if values else None,
                   "median_adv": median(o["adv"] for o in values) if values else None}
            for side, values in sides.items()}
    return result


def sample_medians(samples):
    grouped = defaultdict(list)
    for sample in samples:
        grouped[(sample["bucket"], sample["horizon"])].append(sample)
    return {f"{bucket}|h{horizon}": {"n": len(rows),
                                     "median_fwd": median(r["fwd"] for r in rows),
                                     "median_fav": median(r["fav"] for r in rows),
                                     "median_adv": median(r["adv"] for r in rows)}
            for (bucket, horizon), rows in sorted(grouped.items())}


def truth_rates(metrics):
    out = {}
    for name, m in metrics.items():
        row = dict(m)
        if name.startswith("chan_"):
            for horizon in HORIZONS:
                n = m.get(f"h{horizon}_n", 0)
                if n:
                    row[f"h{horizon}_hit_rate"] = m[f"h{horizon}_hit"] / n
                    row[f"h{horizon}_excursion_win_rate"] = m[f"h{horizon}_excursion_win"] / n
                    row[f"h{horizon}_mean_fwd"] = m[f"h{horizon}_fwd_sum"] / n
                    row[f"h{horizon}_mean_fav"] = m[f"h{horizon}_fav_sum"] / n
                    row[f"h{horizon}_mean_adv"] = m[f"h{horizon}_adv_sum"] / n
        elif name.startswith("elliott_"):
            n = m.get("eligible", 0)
            if n:
                for field in ("target_first", "invalidation_first", "same_bar_unknown", "neither"):
                    row[f"{field}_rate"] = m.get(field, 0) / n
        elif name.startswith("gann_time_"):
            if m.get("windows", 0):
                row["hit_rate"] = m["hits"] / m["windows"]
            if m.get("baseline_trials", 0):
                row["baseline_rate"] = m["baseline_hits"] / m["baseline_trials"]
            if m.get("windows", 0) and m.get("baseline_trials", 0):
                row["effect"] = row["hit_rate"] - row["baseline_rate"]
        out[name] = row
    return out


def truth_counters():
    return defaultdict(Counter)

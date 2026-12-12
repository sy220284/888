"""Truth-layer outcome accounting for the three theories.

Companion to theory_forward_metrics: that module scores the production
forecast's *selected* items, while this one scores the underlying signal
events themselves — every Chan point the frozen payload asserts, every
governance-ranked Elliott scenario, and every emitted Gann time window —
against the actual future path, next to naive or randomised baselines.

Causality discipline matches the rest of the benchmark: pen-level Chan
points and F1 points are scored at the first actual replay observation.
F1 also carries its structural confirmation date; it cannot backdate a
forecast into a time when this evaluator did not observe it. Elliott scenarios and
Gann windows come from payloads frozen at the cutoff and only resolve
on bars after it.
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from statistics import median

from app.backtest.stats_v2 import (
    bh_fdr_qvalues,
    binomial_sf,
    two_proportion_one_sided_p,
)
from app.services.theory_benchmark_metrics import day, extrema
from app.services.theory_forward_metrics import evaluate_wave_invalidation

HORIZONS = (5, 10, 20)
FDR_THRESHOLD = 0.05


def main_table_fdr(segments_rates):
    """BH-FDR q values over the three main truth tables.

    One pooled family: every displayed main-table cell with a testable
    null, across both segments.  Nulls are the claim each table row
    already carries next to its rate — no new hypothesis is invented:
    - Chan: direction-signed hit rate vs chance 0.5, per bucket x horizon.
    - Elliott rank: target-first share among resolved outcomes
      (target-first vs invalidation-first) vs 0.5.
    - Elliott discrimination: primary vs co-leader target-first rates,
      pooled two-proportion z test — the governance claim shown in the UI.
    - Gann: matched hits vs the matched shifted baseline rate.  Rows
      written before the matched counters existed fall back to all-window
      hits vs the same baseline rate, flagged matched=False.
    Cells that cannot be tested carry p_value/q_value None and do not
    enter m.  Rates stay descriptive; only the q column judges whether a
    row survives multiple-testing correction at FDR_THRESHOLD.
    """
    cells = []
    for segment in sorted(segments_rates):
        rates = segments_rates[segment] or {}
        for bucket in sorted(rates):
            row = rates[bucket]
            if bucket.startswith(("chan_", "early_")):
                for horizon in HORIZONS:
                    n = row.get(f"h{horizon}_n", 0)
                    if not n:
                        continue
                    k = row.get(f"h{horizon}_hit", 0)
                    table = "early" if bucket.startswith("early_") else "chan"
                    cells.append({"cell": f"{segment}/{table}/{bucket}/h{horizon}",
                                  "table": table, "segment": segment,
                                  "n": n, "k": k, "rate": k / n, "null": 0.5,
                                  "test": "binomial_hit_vs_chance",
                                  "p_value": binomial_sf(k, n, 0.5)})
            elif bucket.startswith("elliott_rank_"):
                resolved = row.get("target_first", 0) + row.get("invalidation_first", 0)
                if not resolved:
                    continue
                k = row.get("target_first", 0)
                cells.append({"cell": f"{segment}/{bucket}",
                              "table": "elliott", "segment": segment,
                              "n": resolved, "k": k, "rate": k / resolved,
                              "display_rate": row.get("target_first_rate"),
                              "null": 0.5,
                              "test": "binomial_target_first_vs_chance",
                              "p_value": binomial_sf(k, resolved, 0.5)})
            elif bucket.startswith("gann_time_"):
                matched = row.get("matched_windows", 0)
                if matched:
                    k, n, is_matched = row.get("matched_hits", 0), matched, True
                elif row.get("windows", 0):
                    k, n, is_matched = row.get("hits", 0), row["windows"], False
                else:
                    continue
                null = row.get("baseline_rate")
                if null is None:
                    continue
                cells.append({"cell": f"{segment}/{bucket}",
                              "table": "gann", "segment": segment,
                              "n": n, "k": k, "rate": k / n if n else None,
                              "null": null, "matched": is_matched,
                              "test": "binomial_hit_vs_shifted_baseline",
                              "p_value": binomial_sf(k, n, null)})
        primary, co_leader = rates.get("elliott_rank_primary"), rates.get("elliott_rank_co_leader")
        if primary is not None and co_leader is not None:
            k1, n1 = primary.get("target_first", 0), primary.get("eligible", 0)
            k2, n2 = co_leader.get("target_first", 0), co_leader.get("eligible", 0)
            p_value = two_proportion_one_sided_p(k1, n1, k2, n2)
            if p_value is not None:
                cells.append({"cell": f"{segment}/elliott/primary_vs_co_leader",
                              "table": "elliott", "segment": segment,
                              "n": n1 + n2, "k": None, "n1": n1, "n2": n2,
                              "k1": k1, "k2": k2,
                              "rate": (k1 / n1 - k2 / n2) if n1 and n2 else None,
                              "null": 0.0,
                              "test": "two_proportion_primary_vs_co_leader",
                              "p_value": p_value})
    for cell, q in zip(cells, bh_fdr_qvalues([c["p_value"] for c in cells]), strict=True):
        cell["q_value"] = q
        cell["passes"] = q is not None and q < FDR_THRESHOLD
    return {"family": "truth tables (chan x elliott x gann x early, tuning + holdout pooled)",
            "method": "BH step-up over exact binomial / pooled two-proportion one-sided p-values",
            "threshold": FDR_THRESHOLD,
            "cells": cells}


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
    are likewise entered at the cutoff close. F1 confirmation is a lower
    bound on visibility and never moves the entry earlier than this replay.
    `after` excludes points already known at the split.
    """
    chan = payload.get("chan") or {}
    if not chan:
        return
    bars = payload["bars"]
    cutoff = day(payload["cutoff"])
    if not bars or day(bars[-1]["date"]) != cutoff:
        return
    axis = {day(b["date"]): i for i, b in enumerate(all_bars)}
    if cutoff not in axis:
        return
    origin = axis[cutoff]
    momentum = bars[-1]["close"] - bars[-6]["close"] if len(bars) >= 6 else 0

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
            if momentum:
                m[f"h{horizon}_paired_n"] += 1
                m[f"h{horizon}_paired_signal_hit"] += int(outcome["fwd"] > 0)
                m[f"h{horizon}_paired_momentum_hit"] += int(outcome["fwd"] * direction * momentum > 0)
            samples.append({"bucket": bucket, "horizon": horizon, **outcome})

    recent = day(bars[-min(5, len(bars))]["date"])
    for key, direction in (("buy_points", 1), ("sell_points", -1)):
        for point in chan.get(key, []):
            when = day(point["dt"])
            if when < recent or when > cutoff or (after is not None and when <= after):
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
                score(f"chan_f1_{category}", direction, origin)


def evaluate_early_observations(payload, all_bars, metrics, seen, samples, *, after=None):
    """Score observation-only stages at first visible close, never as confirmed points.

    Same-origin five-session momentum is the matched directional reference.
    Keep the stages distinct from production votes and existing main tables.
    """
    bars = payload.get("bars") or []
    cutoff = day(payload["cutoff"])
    if not bars or day(bars[-1]["date"]) != cutoff:
        return
    axis = {day(bar["date"]): i for i, bar in enumerate(all_bars)}
    if cutoff not in axis:
        return
    origin = axis[cutoff]
    momentum = bars[-1]["close"] - bars[-6]["close"] if len(bars) >= 6 else 0
    forecast = payload.get("forecast") or {}
    warning = (payload.get("chan") or {}).get("early_warning")
    candidates = []
    if warning and warning["status"] in ("watch", "strengthening"):
        candidates.append(("early_chan_" + warning["status"], warning, warning["observed_at"]))
    if forecast.get("status") == "available":
        candidates.extend(("early_elliott_structure_watch", row, row["evidence_known_at"])
                          for row in forecast.get("elliott", []) if row.get("scope") == "structure_watch")
        candidates.extend(("early_gann_" + row["method"], row, row["evidence_known_at"])
                          for row in forecast.get("gann", [])
                          if row.get("method") in ("minor_direction", "main_direction"))
    for bucket, row, known in candidates:
        anchor, known = day(row["anchor_date"]), day(known)
        observed = day(row["observed_at"])
        if not anchor <= known <= observed <= cutoff:
            raise ValueError("提前观察包含未来或倒序证据")
        if after is not None and known <= after:
            continue
        direction = {"up": 1, "down": -1}[row["direction"]]
        identity = (bucket, anchor, direction, row.get("pattern"),
                    tuple(p["date"] for p in row.get("points", ())))
        if identity in seen:
            continue
        seen.add(identity)
        counts = metrics[bucket]
        counts["observations"] += 1
        for horizon in HORIZONS:
            outcome = forward_excursion(all_bars, origin, direction, horizon)
            prefix = f"h{horizon}_"
            if outcome is None:
                counts[prefix + "unavailable"] += 1
                continue
            counts[prefix + "n"] += 1
            counts[prefix + "hit"] += int(outcome["fwd"] > 0)
            counts[prefix + "excursion_win"] += int(outcome["fav"] > outcome["adv"])
            for field in ("fwd", "fav", "adv"):
                counts[prefix + field + "_sum"] += outcome[field]
            if momentum:
                counts[prefix + "paired_n"] += 1
                counts[prefix + "paired_signal_hit"] += int(outcome["fwd"] > 0)
                counts[prefix + "paired_momentum_hit"] += int(outcome["fwd"] * direction * momentum > 0)
            samples.append({"bucket": bucket, "horizon": horizon, **outcome})


def _identity_key(identity):
    return identity["pattern"], tuple(identity["points"])


def evaluate_published_wave(forecast, cutoff, future_bars, metrics):
    """One observation per close, including abstentions. Rank cohorts are separate."""
    bucket = metrics["elliott_published"]
    bucket["observations"] += 1
    item = (forecast.get("selected") or {}).get("elliott")
    if not item:
        bucket["abstained"] += 1
        return
    stamp = cutoff.isoformat()
    if (item.get("observed_at") != stamp or not item.get("evidence_known_at")
            or item["evidence_known_at"][:10] > stamp or item.get("direction") not in ("up", "down")
            or item.get("invalidation") is None or not item.get("targets")):
        raise ValueError("发布主选缺少可核验的当日方向证据")
    bucket["selected"] += 1
    path = future_bars[:60]
    outcome = Counter()
    evaluate_wave_invalidation(item, path, outcome)
    if not path or (len(path) < 60 and outcome["neither"]):
        bucket["outcome_unavailable"] += 1
    else:
        bucket.update(outcome)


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
            sighting = ("elliott_structure", gkey, key)
            projection = ("elliott_projection", gkey, key)
            bucket = metrics[f"elliott_rank_{role}"]
            record = active.get(key)
            actionable = bool(record is not None and record.get("targets") and record.get("invalidation") is not None)
            if sighting not in seen:
                seen.add(sighting)
                bucket["candidates"] += 1
                bucket["non_actionable"] += not actionable
            if not actionable or projection in seen:
                continue
            seen.add(projection)
            bucket["first_actionable"] += 1
            if not path:
                bucket["outcome_unavailable"] += 1
                continue
            item = {"direction": record["forecast_direction"],
                    "invalidation": record["invalidation"],
                    "targets": [t["price"] for t in record["targets"]]}
            outcome = Counter()
            evaluate_wave_invalidation(item, path, outcome)
            if len(path) < 60 and outcome["neither"]:
                bucket["outcome_unavailable"] += 1
                continue
            bucket.update(outcome)
            metrics[f"elliott_family_{record['pattern']}"].update(outcome)


def _event_indexes(bars, move_threshold=0.05, move_span=5):
    """Independent outcome events: radius-2 swing extremes or >=5% moves."""
    events = {i for i, _, _ in extrema(bars, 2)}
    for j in range(move_span, len(bars)):
        if abs(bars[j]["close"] / bars[j - move_span]["close"] - 1) >= move_threshold:
            events.add(j)
    return sorted(events)


def significant_swing_events(rows, session_axis):
    """Fixed outcome comparator: symmetric pivots with a volatility-scaled reversal.

    Requires twenty historical range bars and five subsequent trading sessions.
    These labels are for held outcomes only, never production inputs.
    """
    events = set()
    for j in range(20, len(rows) - 5):
        index = session_axis.get(day(rows[j]["date"]))
        if index is None or session_axis.get(day(rows[j-20]["date"])) != index - 20 or (
            session_axis.get(day(rows[j+5]["date"])) != index + 5
        ):
            continue
        bar = rows[j]
        scale = median(
            max(item["high"] - item["low"], abs(item["high"] - rows[k-1]["close"]),
                abs(item["low"] - rows[k-1]["close"]))
            for k, item in enumerate(rows[j-19:j+1], j-19)
        )
        if scale <= 0:
            continue
        neighbors = [*rows[j-2:j], *rows[j+1:j+3]]
        future = [b["close"] for b in rows[j+1:j+6]]
        top = all(bar["high"] > x["high"] for x in neighbors) and bar["high"] - min(future) >= 2*scale
        bottom = all(bar["low"] < x["low"] for x in neighbors) and max(future) - bar["low"] >= 2*scale
        if top or bottom:
            events.add(index)
    return events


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


def evaluate_gann_time_windows(windows, all_bars, cutoff, metrics, seen, rng, *, shifts=20, event_indexes=None):
    """Hit accounting for emitted Gann time windows vs shifted baselines.

    Controls are strictly after the same issuing cutoff, have a similar
    lead and do not overlap the actual window. Unmatched windows are reported
    separately and cannot affect a paired result. An independently frozen
    event axis can be supplied; by default retain the legacy event definition
    for descriptive reproduction.
    """
    dates = [day(b["date"]) for b in all_bars]
    axis = {d: i for i, d in enumerate(dates)}
    origin = axis.get(day(cutoff))
    if origin is None:
        return
    events = _event_indexes(all_bars) if event_indexes is None else sorted(event_indexes)
    future_events = events[bisect_left(events, origin + 1):]
    def distance(index):
        pos = bisect_left(future_events, index)
        return min(abs(future_events[j]-index) for j in (pos-1,pos) if 0 <= j < len(future_events))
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
        if index - 2 <= origin:
            bucket["not_future"] += 1
            continue
        label_tail = 7 if event_indexes is not None else 2
        if index < 2 or index >= len(dates) - label_tail:
            bucket["edge_unavailable"] += 1
            continue
        hit = _hit(events, index)
        # Same series and issuing date, similar lead, with a fully future
        # observation band. No resampling the target window itself.
        lead = index - origin
        controls = [j for j in range(max(origin + 3, index - lead // 2), min(len(dates) - label_tail, index + lead // 2 + 1))
                    if abs(j - index) > 4]
        control_draws = [rng.choice(controls) for _ in range(shifts)] if controls else []
        baseline_hits = sum(_hit(events, j) for j in control_draws) if control_draws else None

        for target_bucket in (bucket, metrics["gann_time_all"]):
            target_bucket["windows"] += 1
            target_bucket["hits"] += int(hit)
            if baseline_hits is None:
                target_bucket["no_matched_baseline"] += 1
                continue
            target_bucket["matched_windows"] += 1
            target_bucket["matched_hits"] += int(hit)
            target_bucket["baseline_hits"] += baseline_hits
            target_bucket["baseline_trials"] += shifts
            if future_events:
                target_bucket["time_distance_count"] += 1
                target_bucket["time_distance_sum"] += distance(index)
                target_bucket["time_distance_baseline_sum"] += sum(distance(j) for j in control_draws) / shifts
                target_bucket["exact_date_hits"] += int(distance(index) == 0)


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
        if name.startswith(("chan_", "early_")):
            for horizon in HORIZONS:
                n = m.get(f"h{horizon}_n", 0)
                if n:
                    row[f"h{horizon}_hit_rate"] = m[f"h{horizon}_hit"] / n
                    row[f"h{horizon}_excursion_win_rate"] = m[f"h{horizon}_excursion_win"] / n
                    row[f"h{horizon}_mean_fwd"] = m[f"h{horizon}_fwd_sum"] / n
                    row[f"h{horizon}_mean_fav"] = m[f"h{horizon}_fav_sum"] / n
                    row[f"h{horizon}_mean_adv"] = m[f"h{horizon}_adv_sum"] / n
                paired = m.get(f"h{horizon}_paired_n", 0)
                if paired:
                    row[f"h{horizon}_paired_effect"] = (
                        m[f"h{horizon}_paired_signal_hit"] - m[f"h{horizon}_paired_momentum_hit"]
                    ) / paired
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
            if m.get("matched_windows", 0) and m.get("baseline_trials", 0):
                row["matched_hit_rate"] = m["matched_hits"] / m["matched_windows"]
                row["effect"] = row["matched_hit_rate"] - row["baseline_rate"]
            if n := m.get("time_distance_count", 0):
                row["mean_event_distance"] = m["time_distance_sum"] / n
                row["mean_baseline_distance"] = m["time_distance_baseline_sum"] / n
                row["exact_date_rate"] = m["exact_date_hits"] / n
        out[name] = row
    return out


def truth_counters():
    return defaultdict(Counter)

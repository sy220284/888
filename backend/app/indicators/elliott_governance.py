"""Scenario governance: framework 5.3 three-key ranking within groups.

Clean-room implementation of the ranking discipline declared in this
repository's own framework document (docs/research/three-theories/
elliott/framework.md, section 5.3).  No surveyed external Elliott
codebase implements grouped primary/alternate governance, so nothing is
ported; the rules below are the framework's own:

- Candidates are only compared inside a group fixed by direction,
  explained range (first/last endpoint dates) and relative degree.
  Different spans or degrees never compete on one score.
- Inside a group the keys are, in order: (1) an integer evidence score
  0-4, one point per applicable guideline family (alternation,
  proportion, channel, personality); (2) fewer research marks first;
  (3) fewer components first.  Hard rules never become score: they have
  already admitted or rejected the candidate before governance runs.
- If the leading candidates tie on all three keys there is no primary:
  the group reports ``primary=None`` and lists them as co-leaders, as
  the framework requires, instead of letting an engineering sort order
  silently pick a "main count".

Each evidence component reports its state (pass / fail / not_applicable
/ unknown) and the basis it was judged on.  Components whose canonical
test needs data the record does not carry (for example a tick size for
the 2-tick channel tolerance) are judged on a declared proxy or left
unknown -- never silently passed.
"""

# Declared engineering proxy for the proportion guideline: the framework
# tolerance is 2 ticks, but no tick size reaches this layer, so ratio
# anchors are judged inside a relative window on the log-length ratio.
# Named (not inlined) so the truth-layer evaluation can trial alternative
# windows against held-out outcomes without touching the hard rules.
PROPORTION_PROXY_TOLERANCE = 0.02

_SHARP = {"锯齿调整"}
_SIDEWAYS = {"普通平台", "扩张平台", "顺势平台", "收敛三角调整", "扩张三角调整",
             "双重组合调整", "三重组合调整"}
_MOTIVE = {"五浪推动", "失败五浪", "失败五浪候选", "倾斜三角", "推动浪进行中"}


def _identity(record):
    return {"pattern": record["pattern"],
            "points": [point["date"] for point in record["points"]]}


def _family(pattern):
    if pattern in _SHARP:
        return "sharp"
    if pattern in _SIDEWAYS:
        return "sideways"
    return None


def _alternation(record):
    """Framework alternation: wave 2 and wave 4, one sharp, one sideways."""
    if record["pattern"] not in _MOTIVE or len(record["points"]) != 6:
        return {"state": "not_applicable", "basis": "not_a_six_point_motive"}
    rows = {row["leg"]: row for row in record.get("subdivision", ())}
    kinds = []
    for leg in ("2", "4"):
        row = rows.get(leg)
        if row is None or row["status"] != "细分符合":
            return {"state": "unknown", "basis": "subdivision_unresolved"}
        kinds.append(_family(row.get("pattern")))
    if any(kind is None for kind in kinds):
        return {"state": "unknown", "basis": "child_family_unclassified"}
    return {"state": "pass" if kinds[0] != kinds[1] else "fail",
            "basis": "subdivision_child_families"}


def _leg_durations_days(record):
    """Elapsed days of legs 2 and 4 from the endpoint dates, or None."""
    from datetime import datetime
    points = record["points"]
    try:
        stamps = [datetime.fromisoformat(str(point["date"])) for point in points]
    except ValueError:
        return None
    spans = []
    for a, b in ((stamps[1], stamps[2]), (stamps[3], stamps[4])):
        days = (b - a).total_seconds() / 86400
        if days <= 0:
            return None
        spans.append(days)
    return spans


def _alternation_dimensions(record):
    """Alternation sub-evidence beyond the family classification.

    The framework (4.3) names three dimensions on which waves 2 and 4
    can differ: form (the family item in `evidence.alternation`), time
    and complexity.  It fixes no numeric threshold for the latter two,
    so both are DISCLOSED engineering proxies, in the same spirit as
    the channel collinearity proxy: time contrasts when the longer
    corrective leg lasts at least 1.5x the shorter one, and complexity
    contrasts when the two legs' proven subdivision component counts
    differ.  States stay inside the closed vocabulary
    (contrast / similar / unknown / not_applicable); the dimensions are
    reported evidence only and never feed the evidence score.
    """
    if record["pattern"] not in _MOTIVE or len(record["points"]) != 6:
        na = {"state": "not_applicable", "basis": "not_a_six_point_motive"}
        return {"family": dict(na), "time": dict(na), "complexity": dict(na)}
    rows = {row["leg"]: row for row in record.get("subdivision", ())}

    def family_of(leg):
        row = rows.get(leg)
        if row is None or row["status"] != "细分符合":
            return None
        return _family(row.get("pattern"))

    kinds = [family_of("2"), family_of("4")]
    if any(kind is None for kind in kinds):
        family = {"state": "unknown", "basis": "subdivision_unresolved_or_unclassified",
                  "wave2": kinds[0], "wave4": kinds[1]}
    else:
        family = {"state": "contrast" if kinds[0] != kinds[1] else "similar",
                  "basis": "subdivision_child_families",
                  "wave2": kinds[0], "wave4": kinds[1]}

    spans = _leg_durations_days(record)
    if spans is None:
        time = {"state": "unknown", "basis": "endpoint_dates_unusable"}
    else:
        ratio = max(spans) / min(spans)
        time = {"state": "contrast" if ratio >= 1.5 else "similar",
                "basis": "leg_duration_ratio_proxy_threshold_1.5",
                "wave2_days": spans[0], "wave4_days": spans[1],
                "ratio": round(ratio, 6)}

    counts = []
    for leg in ("2", "4"):
        row = rows.get(leg)
        if row is None or row["status"] != "细分符合":
            counts = None
            break
        counts.append(len(row.get("points", ())) + len(row.get("children", ())))
    if counts is None:
        complexity = {"state": "unknown", "basis": "subdivision_unresolved"}
    else:
        complexity = {"state": "contrast" if counts[0] != counts[1] else "similar",
                      "basis": "subdivision_component_count_proxy",
                      "wave2_components": counts[0], "wave4_components": counts[1]}
    return {"family": family, "time": time, "complexity": complexity}


def _log_len(a, b):
    from math import log
    high, low = (a, b) if a >= b else (b, a)
    return log(high) - log(low) if low > 0 else 0.0


def _proportion(record):
    """One canonical ratio anchor hit: 0.618 wave-2, 0.382 wave-4, or Z A/C equality.

    The framework tolerance is 2 ticks; no tick size reaches this layer,
    so the declared engineering proxy is the relative window
    PROPORTION_PROXY_TOLERANCE on the log-length ratio.
    """
    prices = [point["price"] for point in record["points"]]
    hits = []
    if record["pattern"] in _MOTIVE and len(prices) == 6:
        w1 = _log_len(prices[0], prices[1])
        w3 = _log_len(prices[2], prices[3])
        if w1:
            hits.append(abs(_log_len(prices[1], prices[2]) / w1 - 0.618) <= PROPORTION_PROXY_TOLERANCE)
        if w3:
            hits.append(abs(_log_len(prices[3], prices[4]) / w3 - 0.382) <= PROPORTION_PROXY_TOLERANCE)
    elif record["pattern"] == "锯齿调整" and len(prices) == 4:
        a, c = _log_len(prices[0], prices[1]), _log_len(prices[2], prices[3])
        if a:
            hits.append(abs(c / a - 1.0) <= PROPORTION_PROXY_TOLERANCE)
    if not hits:
        return {"state": "not_applicable", "basis": "no_ratio_anchor_for_pattern"}
    return {"state": "pass" if any(hits) else "fail",
            "basis": "log_ratio_within_2pct_of_anchor"}


def _channel(record):
    components = (record.get("guidelines") or {}).get("components") or {}
    if "channel" not in components:
        return {"state": "not_applicable", "basis": "no_channel_component"}
    return {"state": "pass" if components["channel"] >= 0.99 else "fail",
            "basis": "endpoint_collinearity_proxy_r2>=0.99"}


def _research_marks(record):
    marks = 0
    status = record.get("status") or ""
    if any(word in status for word in ("待", "候选", "不足")):
        marks += 1
    for row in record.get("subdivision", ()):
        if row["status"] != "细分符合":
            marks += 1
        if row.get("recursive_status") not in (None, "分辨率不足",
                                               "可观测细分符合，末端分辨率不足"):
            marks += 1
    extension = record.get("extension") or {}
    if extension.get("basis") == "amplitude_only":
        marks += 1
    return marks


def _component_count(record):
    rows = record.get("subdivision", ())
    return (len(record["points"]) - 1) + len(rows) + sum(
        len(row.get("children", ())) for row in rows)


def govern_scenarios(records, personalities=None):
    """Rank scenario records inside fixed groups; never across groups.

    `personalities` maps a record identity key (pattern, first date,
    last date) to a personality state computed by the caller, which owns
    the bar/volume data this layer deliberately does not reach for.
    """
    personalities = personalities or {}
    groups = {}
    for record in records:
        points = record["points"]
        degree = (record.get("wave_degree") or {}).get("index")
        key = (record["direction"], points[0]["date"], points[-1]["date"], degree)
        p_key = (record["pattern"], points[0]["date"], points[-1]["date"])
        evidence = {
            "alternation": _alternation(record),
            "proportion": _proportion(record),
            "channel": _channel(record),
            "personality": personalities.get(p_key) or {
                "state": "not_applicable" if record["pattern"] != "五浪推动" else "unknown",
                "basis": "framework_volume_personality"},
        }
        score = sum(1 for item in evidence.values() if item["state"] == "pass")
        target_prices = []
        for target in record.get("targets") or []:
            price = target.get("price") if isinstance(target, dict) else target
            if isinstance(price, (int, float)) and price > 0:
                target_prices.append(price)
        groups.setdefault(key, []).append({
            "identity": _identity(record), "pattern": record["pattern"],
            "evidence_score": score, "evidence": evidence,
            "research_marks": _research_marks(record),
            "component_count": _component_count(record),
            "alternation_dimensions": _alternation_dimensions(record),
            # Carry the record's own structural invalidation and projection
            # targets through governance so the evidence page can show, for
            # every ranked candidate, where it is wrong and what it projects.
            # Values are copied verbatim from the record; governance never
            # recomputes or invents them.
            "invalidation": record.get("invalidation"),
            "targets": target_prices,
        })
    result = []
    for (direction, start, end, degree), rows in sorted(
            groups.items(), key=lambda kv: (str(kv[0][1]), str(kv[0][2]), str(kv[0][0]))):
        ranked = sorted(rows, key=lambda r: (-r["evidence_score"], r["research_marks"],
                                             r["component_count"], r["pattern"]))
        top = ranked[0]
        top_key = (top["evidence_score"], top["research_marks"], top["component_count"])
        leaders = [row for row in ranked
                   if (row["evidence_score"], row["research_marks"],
                       row["component_count"]) == top_key]
        tied = len(leaders) > 1
        result.append({
            "group": {"direction": direction, "start": start, "end": end,
                      "degree_index": degree},
            "primary": None if tied else leaders[0]["identity"],
            "co_leaders": [row["identity"] for row in leaders] if tied else [],
            "ranking": ranked,
        })
    return {"version": "wave-governance-v1", "basis": "framework_5_3_three_key",
            "groups": result}



def projection_coverage(governance, active, origin_close):
    """Separate structural ranking from comparable forward projections."""
    def key(identity):
        return identity["pattern"], tuple(identity["points"])

    by_key = {}
    for row in active:
        direction = row["forecast_direction"]
        if direction not in ("up", "down") or row["invalidation"] is None:
            continue
        d = 1 if direction == "up" else -1
        targets = sorted(d * (target["price"] - origin_close) for target in row["targets"]
                         if d * (target["price"] - origin_close) > 0)
        risk = d * (origin_close - row["invalidation"])
        if targets and risk > 0:
            by_key[(row["pattern"], tuple(pt["date"] for pt in row["points"]))] = (direction, targets[0], risk)
    counts = dict(groups=0, structural_candidates=0, projectable=0, comparable_groups=0)
    for group in governance["groups"]:
        counts["groups"] += 1
        entries = [key(row["identity"]) for row in group["ranking"]]
        counts["structural_candidates"] += len(entries)
        counts["projectable"] += sum(entry in by_key for entry in entries)
        lead = by_key.get(key(group["primary"])) if group["primary"] else None
        if lead and any(other != key(group["primary"]) and candidate[0] == lead[0]
                        and all(.8 <= b/a <= 1.25 for a,b in zip(lead[1:], candidate[1:]))
                        for other in entries if (candidate := by_key.get(other))):
            counts["comparable_groups"] += 1
    return counts



def choose_active_group(records, ordered_indices):
    """Resolve the preferred observation scope without comparing unlike counts.

    The caller supplies the order after the coarse-period context constraint.
    Only candidates in the first eligible scope compete. The framework's
    three evidence keys, not radius, insertion order or price target, resolve
    distinct counts. Identical observations are deduplicated before a tie.
    """
    if not ordered_indices:
        return None, "unavailable"

    def scope(row):
        points = row["points"]
        return (row["direction"], points[0]["date"], points[-1]["date"],
                (row.get("wave_degree") or {}).get("index"))

    preferred = scope(records[ordered_indices[0]])
    distinct = {}
    for index in ordered_indices:
        row = records[index]
        if scope(row) != preferred:
            continue
        identity = (row["pattern"], row.get("active_leg"), row.get("forecast_direction"),
                    tuple((point.get("label"), point["date"], point["price"]) for point in row["points"]))
        if identity not in distinct:
            distinct[identity] = index
    ranked = []
    for index in distinct.values():
        row = records[index]
        market = row.get("market_guidelines") or {}
        volume = (market.get("volume") or {}).get("status")
        personality = volume if volume in ("pass", "fail") else "unknown"
        evidence = (_alternation(row)["state"], _proportion(row)["state"],
                    _channel(row)["state"], personality)
        key = (sum(value == "pass" for value in evidence),
               -_research_marks(row), -_component_count(row))
        ranked.append((key, index))
    best = max(key for key, _ in ranked)
    leaders = [index for key, index in ranked if key == best]
    return (leaders[0], "primary") if len(leaders) == 1 else (None, "tied")

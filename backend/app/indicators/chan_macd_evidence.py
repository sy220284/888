"""Lesson 24 MACD auxiliary evidence on exact, same-scale A/B/C coordinates."""
from chan import macd_series, scan_strict_divergence, strict_nested_chain
from chan.availability import _available_bars
from chan.first import _positive_area

METHOD = "macd_area_lesson24"
SCOPE = "structure_with_macd_auxiliary"


class MacdEvidence:
    def __init__(self, axes, as_of, zero_axis_ratio=.005):
        """axes: unit-level -> bars; explicit None key is a shared, declared F1 source."""
        self.axes = axes
        self.as_of = as_of
        self.threshold = zero_axis_ratio
        self.series = {}
        self.records = {}

    @staticmethod
    def _key(reference, leave):
        return (reference[0].level, tuple(u.move_id for u in reference), tuple(u.move_id for u in leave))

    def _axis(self, level):
        key = level if level in self.axes else None
        if key not in self.series:
            bars = self.axes.get(key, [])
            rows = _available_bars(bars, self.as_of)
            if any(a is not b for a, b in zip(rows, bars)):
                raise ValueError("MACD 可见行情必须是连续前缀")
            if any(a["available_dt"] > b["available_dt"] for a, b in zip(rows, rows[1:])):
                raise ValueError("MACD 行情到达顺序无效")
            self.series[key] = (rows, {r["dt"]: i for i, r in enumerate(rows)}, macd_series(rows) if rows else ((), (), ()))
        return self.series[key]

    def compare(self, reference, leave):
        key = self._key(reference, leave)
        if key not in self.records:
            self.records[key] = self._measure(reference, leave)
        evidence, _ = self.records[key]
        return (evidence["reference_area"], evidence["leave_area"]) if evidence["status"] == "measured" else None

    def _measure(self, reference, leave):
        a, a_end, c, c_end = reference[0], reference[-1], leave[0], leave[-1]
        level = a.level
        coords = (a.start_dt, a_end.end_dt, c.start_dt, c_end.end_dt)
        base = {"method": METHOD, "scope": SCOPE, "unit_level": level,
                "axis_scope": "level_specific" if level in self.axes else
                              "declared_input_chart" if None in self.axes else "missing_level_axis",
                "windows": {"a": [str(coords[0]), str(coords[1])], "b": [str(coords[1]), str(coords[2])],
                            "c": [str(coords[2]), str(coords[3])]},
                "zero_axis_threshold": self.threshold}
        def unavailable(reason):
            return {**base, "status": reason}, None
        rows, indexes, (dif, dea, hist) = self._axis(level)
        if not rows:
            return unavailable("missing_level_bars")
        if any(dt not in indexes for dt in coords):
            return unavailable("missing_exact_endpoint")
        i, j, k, n = (indexes[dt] for dt in coords)
        if not i < j < k < n:
            return unavailable("invalid_abc_windows")
        prices = (a.start_price, a_end.end_price, c.start_price, c_end.end_price)
        if any(not rows[p]["low"] <= price <= rows[p]["high"] for p, price in zip((i,j,k,n), prices)):
            return unavailable("endpoint_price_mismatch")
        sign = 1 if c_end.end_price > c.start_price else -1
        if (a_end.end_price - a.start_price) * sign <= 0 or (c_end.end_price - c.start_price) * sign <= 0:
            return unavailable("direction_mismatch")
        area_a = _positive_area(hist[i+1:j+1], sign)
        area_c = _positive_area(hist[k+1:n+1], sign)
        nearest = min(range(j, k+1), key=lambda x: max(abs(float(dif[x])), abs(float(dea[x]))) / rows[x]["close"])
        ratio = max(abs(float(dif[nearest])), abs(float(dea[nearest]))) / rows[nearest]["close"]
        known = rows[n]["available_dt"]
        # Directional DIF/DEA heights and changes per bar are descriptive
        # evidence, separate from the area comparison used by the scan.
        def line_evidence(line, left, right):
            oriented = [sign * float(value) for value in line[left:right+1]]
            return {"directional_peak": max(oriented),
                    "directional_change_per_bar": (oriented[-1] - oriented[0]) / (right-left)}
        line_comparison = {name: {"reference": line_evidence(line, i, j),
                                  "leave": line_evidence(line, k, n)}
                           for name, line in (("dif", dif), ("dea", dea))}
        return {**base, "status": ("zero_axis_not_near" if ratio > self.threshold else
                                   "missing_same_direction_area" if min(area_a, area_c) <= 0 else "measured"),
                "reference_area": area_a, "leave_area": area_c, "zero_axis_ratio": ratio,
                "line_comparison": line_comparison,
                "zero_axis_at": str(rows[nearest]["dt"]), "known_at": str(known)}, known

    def evidence(self, units, result):
        by_id = {u.move_id: u for u in units}
        if not result.reference_ids or not result.leave_ids:
            return None, None
        reference, leave = ([by_id[uid] for uid in ids] for ids in (result.reference_ids, result.leave_ids))
        return self.records.get(self._key(reference, leave), (None, None))


def scan_macd(units, as_of, level, evidence):
    scan = scan_strict_divergence(units, as_of, level, force_fn=evidence.compare, force_method=METHOD)
    answers = []
    for point in scan.results:
        _, known = evidence.evidence(units, point)
        answers.append(point._replace(confirmed_dt=max(known, point.confirmed_dt)) if known else point)
    return scan._replace(results=tuple(answers))


def macd_scan_payload(scan, units, evidence):
    result = scan.to_dict()
    for row, point in zip(result["results"], scan.results, strict=True):
        row["macd_evidence"] = evidence.evidence(units, point)[0]
    return {**result, "evidence_scope": SCOPE}


def nested_macd(point, units, layers, as_of, evidence):
    """Stop at missing evidence; a deeper proxy may not bypass an unproved layer."""
    if point.status != "confirmed":
        return None
    known = point.confirmed_dt
    proof_rows = []
    chain = strict_nested_chain(point, units, [], as_of, force_fn=evidence.compare, force_method=METHOD)
    for count, (_, finer) in enumerate(layers, 1):
        chain = strict_nested_chain(point, units, layers[:count], as_of, force_fn=evidence.compare, force_method=METHOD)
        inner = chain.levels[-1]
        proof, visible_at = evidence.evidence(finer, inner)
        if visible_at:
            known = max(known, visible_at)
        proof_rows.append((proof, visible_at))
        if inner.status != "bc":
            break
    output = chain.to_dict()
    for row, (proof, visible_at), model in zip(output["levels"], proof_rows, chain.levels, strict=True):
        row["macd_evidence"] = proof
        if visible_at:
            row["confirmed_dt"] = str(max(model.confirmed_dt, visible_at))
    output["confirmed_dt"] = str(max(known, chain.confirmed_dt))
    return output


def consolidation_macd(units, completed, evidence):
    """Single-center A/B/C exercise. It supplies no first-class trend point."""
    from chan.strict import _chain_windows, _new_extreme_state

    index = {unit.move_id: unit for unit in units}
    output = []
    for move in completed:
        if move.kind != "consolidation" or len(move.centers) != 1:
            continue
        parts = [index[k] for k in move.unit_ids]
        direction = "up" if parts[-1].end_price > parts[-1].start_price else "down"
        reason, a, c, center = _chain_windows(parts, direction)
        row = {"movement_id": move.move_id, "level": move.level, "direction": direction,
               "scope": "single_center_macd_auxiliary", "status": reason, "center_range": center,
               "confirmed_dt": str(move.confirmed_dt)}
        if reason is None:
            prior = parts[:-len(c)]
            new, endpoint = _new_extreme_state(c, direction, max(u.high for u in prior), min(u.low for u in prior))
            if not new or not endpoint:
                row["status"] = "no_new_extreme" if not new else "internal_extreme_time_unknown"
            else:
                force = evidence.compare(a, c)
                proof, known = evidence.records[evidence._key(a, c)]
                row.update(macd_evidence=proof,
                           status=proof["status"] if force is None else
                           "area_weaker" if force[1] < force[0] else "area_not_weaker",
                           confirmed_dt=str(max(move.confirmed_dt, known)) if known else str(move.confirmed_dt),
                           breaks_center=(c[-1].end_price > center[1] if direction == "up" else c[-1].end_price < center[0]))
        output.append(row)
    return output

"""Retrospective, cutoff-anchored views of a versioned local price prefix."""
from hashlib import sha256
import json
from math import isfinite, prod

OHLC = ("open", "high", "low", "close")


class TheoryInputError(ValueError):
    """Invalid or missing evidence attributable to one security."""


def project_prices(rows, events, symbol, cutoff, mode):
    if mode not in ("qfq", "hfq"):
        raise ValueError("复权口径无效")
    unique = {}
    for item in events:
        day, factor = item["trade_date"], item["ex_factor"]
        if day is None:
            raise TheoryInputError("复权事件缺少生效日期")
        if day > cutoff:
            continue
        if factor is None or not isfinite(factor) or factor <= 0:
            raise TheoryInputError("复权事件因子必须为有限正数")
        if day in unique and unique[day] != factor:
            raise TheoryInputError("同日复权事件冲突，请先修复档案")
        unique[day] = factor
    records = [{"symbol": symbol, "trade_date": day, "ex_factor": factor}
               for day,factor in sorted(unique.items())]
    factor_version = sha256(json.dumps(records, default=str, sort_keys=True).encode()).hexdigest()
    meta = {"mode": mode, "anchor": cutoff.isoformat(), "events": len(records),
            "factor_version": factor_version, "availability": "effective_date_only_current_archive"}
    if not rows:
        return rows, meta
    if not records:
        raise TheoryInputError("该标的在分析截止日之前没有复权因子记录，请先同步或选择不复权")
    total = prod(unique.values())
    if not isfinite(total) or total <= 0:
        raise TheoryInputError("累计复权因子超出数值范围")
    # Single-security specialization of pipeline._apply_adj_factor:
    # sorted float64 cumulative product, backward event join and the exact
    # same multiplication order. Avoid constructing and joining three
    # temporary tables for each chart observation.
    cumulative = 1.0
    effective = []
    for record in records:
        cumulative *= float(record["ex_factor"])
        if not isfinite(cumulative) or cumulative <= 0:
            raise TheoryInputError("累计复权因子超出数值范围")
        effective.append((record["trade_date"], cumulative))
    final_factor = cumulative
    current, cursor = 1.0, 0
    result = []
    for row in sorted(rows, key=lambda value: value["date"]):
        day = row["date"]
        while cursor < len(effective) and effective[cursor][0] <= day:
            current = effective[cursor][1]
            cursor += 1
        ratio = current / final_factor
        prices = {key: float(row[key]) * ratio for key in OHLC}
        # Preserve the established HFQ arithmetic, including the input-order
        # factor product used by the general engine.
        if mode == "hfq":
            prices = {key: value * total for key, value in prices.items()}
        if any(not isfinite(value) or value <= 0 for value in prices.values()):
            raise TheoryInputError("复权价格超出有效范围")
        result.append({"date": day, **prices, "volume": row["volume"]})
    return result, meta

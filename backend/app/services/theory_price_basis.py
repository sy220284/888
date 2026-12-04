"""Retrospective, cutoff-anchored views of a versioned local price prefix."""
from hashlib import sha256
import json
from math import isfinite, prod

import polars as pl

from app.indicators.pipeline import _apply_adj_factor

OHLC = ("open", "high", "low", "close")


class TheoryInputError(ValueError):
    """Invalid or missing evidence attributable to one security."""


def _factor_evidence(rows, events, symbol, cutoff, mode):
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
        return records, meta, None
    if not records:
        raise TheoryInputError("该标的在分析截止日之前没有复权因子记录，请先同步或选择不复权")
    total = prod(unique.values())
    if not isfinite(total) or total <= 0:
        raise TheoryInputError("累计复权因子超出数值范围")
    return records, meta, total


def project_prices_batch(inputs, cutoff, mode):
    """Validate each security and preserve the exact production price kernel.

    The batch owns the complete adjustment phase. The existing Polars kernel
    can round a grouped panel differently from a single-symbol panel, so
    arithmetic is deliberately applied to each symbol's original columns.
    This preserves strict price comparisons and historical proof digests.
    """
    if mode not in ("qfq", "hfq"):
        raise ValueError("复权口径无效")
    results, errors = {}, {}
    for symbol, (rows, events) in inputs.items():
        try:
            records, meta, total = _factor_evidence(rows, events, symbol, cutoff, mode)
            if not rows:
                results[symbol] = (rows, meta)
                continue
            frame = pl.DataFrame({"symbol": [symbol] * len(rows),
                                  "date": [row["date"] for row in rows],
                                  **{key: [row[key] for row in rows] for key in (*OHLC, "volume")}})
            adjusted = _apply_adj_factor(frame, pl.DataFrame(records))
            if mode == "hfq":
                adjusted = adjusted.with_columns([pl.col(key) * total for key in OHLC])
            adjusted = adjusted.select("date", *OHLC, "volume")
            valid = pl.all_horizontal(*(pl.col(key).is_finite() & (pl.col(key) > 0) for key in OHLC))
            if not adjusted.select(valid.fill_null(False).all()).item():
                raise TheoryInputError("复权价格超出有效范围")
            results[symbol] = (adjusted.to_dicts(), meta)
        except MemoryError:
            raise
        except Exception as exc:
            # Return typed security-specific errors to the caller; never discard them.
            errors[symbol] = exc
    return results, errors


def project_prices(rows, events, symbol, cutoff, mode):
    results, errors = project_prices_batch({symbol: (rows, events)}, cutoff, mode)
    if symbol in errors:
        raise errors[symbol]
    return results[symbol]

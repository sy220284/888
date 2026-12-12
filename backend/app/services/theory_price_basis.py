"""Retrospective, cutoff-anchored views of a versioned local price prefix."""
import json
from hashlib import sha256
from math import isfinite, prod

import numpy as np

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
    """Project the verified event staircase without per-symbol table joins.

    The existing production float64 kernel multiplies by the reciprocal
    of a constant denominator for vector columns (a single row uses scalar
    division). Preserve that operation order, including the separate HFQ
    multiplication, for bit-for-bit structural price identity.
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
            ordered = sorted(rows, key=lambda row: row["date"])
            effective = np.asarray([row["trade_date"].toordinal() for row in records])
            axis = np.asarray([row["date"].toordinal() for row in ordered])
            prefix = np.cumprod([row["ex_factor"] for row in records], dtype=np.float64)
            numerator = np.concatenate(([1.0], prefix))[np.searchsorted(effective, axis, side="right")]
            prices = np.asarray([[row[key] for key in OHLC] for row in ordered], dtype=np.float64)
            with np.errstate(over="ignore", invalid="ignore", divide="ignore", under="ignore"):
                ratio = numerator / prefix[-1] if len(ordered) == 1 else numerator * (1.0 / prefix[-1])
                prices *= ratio[:, None]
                if mode == "hfq":
                    prices *= total
            if not (np.isfinite(prices).all() and (prices > 0).all()):
                raise TheoryInputError("复权价格超出有效范围")
            results[symbol] = ([{"date": row["date"], **dict(zip(OHLC, values)), "volume": row["volume"]}
                                for row, values in zip(ordered, prices.tolist())], meta)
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

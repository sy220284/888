"""Immutable Qlib archive adapter for the production three-theory service.

Qlib's pinned YahooNormalize1d multiplies OHLC by factor and divides volume;
normalization then divides price AND factor by the same first-close constant.
Therefore raw OHLC = stored OHLC / stored factor, raw volume = stored volume * factor.
The factor event ratios cancel the arbitrary normalization constant.
This is retrospective effective-date evidence, not historical data vintages.
"""
from bisect import bisect_left, bisect_right
from datetime import date
from pathlib import Path
import math
import re
import struct

import polars as pl

FIELDS = ("open", "high", "low", "close", "volume", "factor")
SYMBOL = re.compile(r"(SH|SZ|BJ)[0-9]{6}$")


def read_bin(path, size):
    data = path.read_bytes()
    if len(data) < 8 or len(data) % 4:
        raise ValueError(f"invalid Qlib binary: {path.name}")
    values = struct.unpack(f"<{len(data)//4}f", data)
    start = values[0]
    if not math.isfinite(start) or start != int(start) or start < 0 or start + len(values)-1 > size:
        raise ValueError(f"invalid calendar offset: {path.name}")
    return int(start), values[1:]


class Archive:
    def __init__(self, root):
        self.root = Path(root)
        self.sessions = [date.fromisoformat(s) for s in (self.root/"calendars/day.txt").read_text().splitlines()]
        if not self.sessions or self.sessions != sorted(set(self.sessions)):
            raise ValueError("invalid archive calendar")
        self.instruments = {}
        for line in (self.root/"instruments/all.txt").read_text().splitlines():
            symbol, start, end = line.split()
            if not SYMBOL.fullmatch(symbol.upper()):
                raise ValueError(f"invalid archive symbol: {symbol}")
            self.instruments.setdefault(symbol.upper(), []).append((date.fromisoformat(start), date.fromisoformat(end)))
        self.dirs = {p.name.upper(): p for p in (self.root/"features").iterdir() if p.is_dir()}
        if set(self.instruments) != set(self.dirs):
            raise ValueError("feature/instrument universe mismatch")

    def load(self, symbol):
        fields = {k: read_bin(self.dirs[symbol]/f"{k}.day.bin", len(self.sessions)) for k in FIELDS}
        def at(key, i):
            start, values = fields[key]
            return values[i-start] if start <= i < start+len(values) else float("nan")
        rows, events = [], []
        self.last_diagnostics = {"missing_price_slots":0,"invalid_price_slots":0,"unknown_volume_slots":0}
        previous = None
        for i in range(min(x[0] for x in fields.values()), max(x[0]+len(x[1]) for x in fields.values())):
            values = {k: at(k, i) for k in FIELDS}
            factor = values.pop("factor")
            volume = values.pop("volume")
            if all(math.isnan(x) for x in values.values()):
                self.last_diagnostics["missing_price_slots"]+=1
                continue
            if not all(math.isfinite(x) and x > 0 for x in values.values()) or not math.isfinite(factor) or factor <= 0:
                self.last_diagnostics["invalid_price_slots"]+=1
                continue
            day = self.sessions[i]
            prices = {k: v/factor for k,v in values.items()}
            if not prices["low"] <= min(prices["open"], prices["close"]) <= max(prices["open"], prices["close"]) <= prices["high"]:
                self.last_diagnostics["invalid_price_slots"]+=1
                continue
            if not math.isfinite(volume) or volume<0:
                self.last_diagnostics["unknown_volume_slots"]+=1
            # Rounding the ratio would create artificial corporate actions.
            # A relative 1e-6 threshold ignores float32 quantization only.
            if previous is None:
                events.append({"trade_date": day, "ex_factor": 1.0})
                previous = factor
            elif abs(factor/previous-1) > 1e-6:
                events.append({"trade_date": day, "ex_factor": factor/previous})
                previous = factor
            rows.append({"date": day, **prices, "volume": volume*factor if math.isfinite(volume) and volume >= 0 else None})
        return rows, events


class ReplayRepo:
    def __init__(self, symbol, rows, events, cutoff):
        self.symbol = symbol
        self.rows = [r for r in rows if r["date"] <= cutoff]
        self.events = [e for e in events if e["trade_date"] <= cutoff]
        self.cutoff = cutoff

    def resolve_asset_type(self, symbol):
        if symbol != self.symbol:
            raise ValueError("unexpected symbol")
        # Research adapter: all archive instruments use the same OHLC reader;
        # the manifest does not distinguish stocks and indices.
        return "stock"

    def get_backtest_raw_daily(self, symbols, start, end, *, asset_type="stock", include_volume=False):
        if symbols != [self.symbol] or end > self.cutoff:
            raise ValueError("future or cross-symbol read")
        return pl.DataFrame(
            [{"date": r["date"], **{f"raw_{k}":r[k] for k in FIELDS[:-1]}} for r in self.rows if start <= r["date"] <= end],
            schema={"date":pl.Date, **{f"raw_{k}":pl.Float64 for k in FIELDS[:-1]}}
        )

    def get_theory_factor_events(self, symbol, end, asset):
        if symbol != self.symbol or end > self.cutoff:
            raise ValueError("future factor read")
        return pl.DataFrame([{"symbol":symbol, **e} for e in self.events if e["trade_date"] <= end],
                            schema={"symbol":pl.String,"trade_date":pl.Date,"ex_factor":pl.Float64})


def archive_symbol(symbol):
    return symbol[2:]+"."+symbol[:2]

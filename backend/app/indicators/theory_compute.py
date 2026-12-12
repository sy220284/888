"""Shared matrix/feature runtime for exact closed-price theory axes.

Only the service's already validated, gap-bounded bars are bound to a market
matrix. The matrix's trading mask is not a substitute for source gap evidence.
Preserve float64 prices: converting to the strategy engine's default float32
would change equal extremes and exact Elliott hard rules.
"""
from bisect import bisect_left
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from datetime import datetime
from decimal import Decimal
from functools import cached_property
from threading import RLock

import numpy as np
import polars as pl
from tivelo_backtest.research.matrix import build_market_data_matrix
from tivelo_backtest.research.matrix_features import MatrixComputeCache, njit

_ACTIVE = ContextVar("theory_compute_scope", default=None)
_BATCH = ContextVar("theory_matrix_batch", default=None)


def _axis_key(bars):
    return tuple((b["high"], b["low"]) for b in bars)


class PackedPriceMatrix:
    """Ragged, positional float64 axes packed into one matrix.

    Each column is its own already verified closed chart. Padding is NaN;
    comparisons never bridge a security's missing sessions or use a different
    security's calendar. Shared features are evaluated across all columns.
    """
    def __init__(self, charts):
        self._charts = charts
        self.columns, self.groups, self.axes, self.features = {}, {}, {}, {}

    def _ensure(self):
        if self._charts is None:
            return
        keys = list(dict.fromkeys(_axis_key(bars) for bars in self._charts if bars))
        self._charts = None
        buckets = {}
        for key in keys:
            buckets.setdefault(len(key).bit_length(), []).append(key)
        self.columns, self.groups, self.axes, self.features = {}, {}, {}, {}
        for size, members in buckets.items():
            high = np.full((max(map(len,members)),len(members)),np.nan)
            low = np.full_like(high,np.nan)
            for i,key in enumerate(members):
                self.columns[key]=(size,i)
                pair=np.asarray(key,dtype=np.float64)
                high[:len(key),i],low[:len(key),i]=pair.T
            self.groups[size]=(high,low)

    def axis(self, bars):
        self._ensure()
        key = _axis_key(bars)
        column = self.columns.get(key)
        if column is None:
            return None
        size,i=column
        if column not in self.axes:
            axis=PriceAxis(bars)
            high,low=self.groups[size]
            axis.high,axis.low=high[:len(key),i],low[:len(key),i]
            axis.batch,axis.column=self,column
            self.axes[column]=axis
        return self.axes[column]

    def pivots(self,radius,column):
        size,j=column
        cache=self.features.setdefault(radius,{})
        if size not in cache:
            high,low=self.groups[size]
            n=len(high)
            out=[]
            if n>2*radius:
                center_hi,center_lo=high[radius:n-radius],low[radius:n-radius]
                top=np.ones(center_hi.shape,dtype=bool)
                bottom=top.copy()
                for offset in range(1,radius+1):
                    top &= (center_hi>high[radius-offset:n-radius-offset]) & (center_hi>high[radius+offset:n-radius+offset])
                    bottom &= (center_lo<low[radius-offset:n-radius-offset]) & (center_lo<low[radius+offset:n-radius+offset])
                mask=top^bottom
                for k in range(high.shape[1]):
                    indices=np.flatnonzero(mask[:,k])
                    out.append(np.column_stack((indices+radius,top[indices,k].astype(np.int64))))
            else:
                out=[np.empty((0,2),dtype=np.int64) for _ in range(high.shape[1])]
            cache[size]=out
        return cache[size][j]


@contextmanager
def packed_theory_axes(charts):
    batch = PackedPriceMatrix(charts)
    token = _BATCH.set(batch)
    try:
        yield batch
    finally:
        _BATCH.reset(token)


def _strict_pivots(high, low, radius):
    n = len(high)
    if n <= radius * 2:
        return np.empty((0, 2), dtype=np.int64)
    center_hi, center_lo = high[radius:n-radius], low[radius:n-radius]
    top = np.ones(len(center_hi), dtype=bool)
    bottom = top.copy()
    for offset in range(1, radius + 1):
        top &= (center_hi > high[radius-offset:n-radius-offset]) & (center_hi > high[radius+offset:n-radius+offset])
        bottom &= (center_lo < low[radius-offset:n-radius-offset]) & (center_lo < low[radius+offset:n-radius+offset])
    indices = np.flatnonzero(top ^ bottom)
    return np.column_stack((indices + radius, top[indices].astype(np.int64)))


class PivotPrefixStore:
    """Exact overlap reuse: only unconfirmed right-edge neighborhoods are new."""
    def __init__(self, capacity=256):
        self.capacity = capacity
        self.rows = OrderedDict()
        self.lock = RLock()

    def evaluate(self, key, dates, high, low, radius, cold):
        with self.lock:
            previous = self.rows.get((key, radius))
        result = None
        if previous and dates:
            old_dates, old_high, old_low, old_pivots = previous
            offset = bisect_left(old_dates, dates[0])
            overlap = min(len(old_dates)-offset, len(dates))
            if (overlap >= 2*radius+1 and old_dates[offset:offset+overlap] == dates[:overlap]
                    and np.array_equal(old_high[offset:offset+overlap], high[:overlap])
                    and np.array_equal(old_low[offset:offset+overlap], low[:overlap])):
                indexes = old_pivots[:,0] - offset
                retained = old_pivots[(indexes >= radius) & (indexes < overlap-radius)].copy()
                retained[:,0] -= offset
                start = max(radius, overlap-radius)
                tail_offset = start-radius
                tail = _strict_pivots(high[tail_offset:], low[tail_offset:], radius)
                tail[:,0] += tail_offset
                result = np.concatenate((retained,tail))
        if result is None:
            result = cold()
        if dates and len(dates) <= 10000:
            snapshot = (dates, high.copy(), low.copy(), result.copy())
            with self.lock:
                self.rows[(key,radius)] = snapshot
                self.rows.move_to_end((key,radius))
                while len(self.rows)>self.capacity:
                    self.rows.popitem(last=False)
        return result


_PIVOT_PREFIXES = PivotPrefixStore()


class PriceAxis:
    def __init__(self, bars, cache=None, market=None):
        self.cache = cache
        self.market = market
        self.high = market.high[:, 0] if market is not None else np.asarray([b["high"] for b in bars], dtype=np.float64)
        self.low = market.low[:, 0] if market is not None else np.asarray([b["low"] for b in bars], dtype=np.float64)
        self._extrema = None
        self._pivot_results = {}
        self.wave_lattice = None
        self.batch = None
        self.column = None
        self.incremental_identity = None
        self.dates = ()

    @cached_property
    def decimal_scale(self):
        # Geometry compares the same decimal prices used by its public rules.
        # All interval extrema come from one of these two binary64 columns.
        digits = max((max(0, -Decimal(str(float(price))).as_tuple().exponent)
                      for side in (self.high, self.low) for price in side if np.isfinite(price)), default=0)
        return 10**digits

    def _compute(self, name, params, fn):
        if self.cache is None:
            return fn()
        inputs = (self.market.high, self.market.low) if self.market is not None else (self.high, self.low)
        return self.cache.get_or_compute(name, inputs, params, fn)

    def pivots(self, radius):
        if radius < 1:
            raise ValueError("pivot radius must be positive")
        def cold():
            if self.batch is not None:
                return self.batch.pivots(radius, self.column)
            return self._compute("theory.strict_pivots", radius, lambda: _strict_pivots(self.high, self.low, radius))
        # A PriceAxis is bound to one immutable observation. The many wave
        # parsers and scenario passes on that axis must not revalidate or
        # copy the same prefix on every pivot request.
        if radius not in self._pivot_results:
            result = (_PIVOT_PREFIXES.evaluate(self.incremental_identity, self.dates, self.high, self.low, radius, cold)
                      if self.incremental_identity is not None else cold())
            result.setflags(write=False)
            self._pivot_results[radius] = result
        return self._pivot_results[radius]

    def interval(self, first, last):
        """Inclusive low/high query, preserving the original binary64 extrema."""
        if not 0 <= first <= last < len(self.high):
            raise ValueError("invalid price interval")
        if self._extrema is None:
            def build():
                n = len(self.high)
                levels = n.bit_length()
                table = np.empty((2, levels, n), dtype=np.float64)
                table[0, 0], table[1, 0] = self.low, self.high
                for level in range(1, levels):
                    step = 1 << (level - 1)
                    count = n - 2 * step + 1
                    table[0, level, :count] = np.minimum(table[0, level-1, :count], table[0, level-1, step:step+count])
                    table[1, level, :count] = np.maximum(table[1, level-1, :count], table[1, level-1, step:step+count])
                    table[:, level, count:] = np.nan
                return table
            self._extrema = self._compute("theory.range_extrema", (), build)
        level = (last-first+1).bit_length()-1
        tail = last-(1 << level)+1
        table = self._extrema
        return float(min(table[0, level, first], table[0, level, tail])), float(max(table[1, level, first], table[1, level, tail]))


class TheoryScope:
    def __init__(self):
        self.cache = MatrixComputeCache(max_bytes=32 * 1024**2, max_item_bytes=16 * 1024**2)
        self.axes = {}
        self.bound_bars = []

    def bind(self, bars, symbol, identity=None):
        if not bars or id(bars) in self.axes:
            return
        batch = _BATCH.get()
        axis = batch.axis(bars) if batch is not None else None
        if axis is not None:
            axis = copy(axis)
            axis._pivot_results = {}
            axis.wave_lattice = None
            axis.incremental_identity, axis.dates = identity, tuple(str(b['date']) for b in bars)
            self.axes[id(bars)] = axis
            # Retain the concrete list: otherwise CPython may reuse its id.
            self.bound_bars.append(bars)
            return
        panel = pl.DataFrame([{"symbol": symbol, "datetime": datetime.fromisoformat(str(b["date"])),
                               **{k: b[k] for k in ("open", "high", "low", "close", "volume")},
                               "volume_known": float(b["volume"] is not None)} for b in bars])
        market = build_market_data_matrix(panel, price_dtype=np.float64, field_columns={"volume_known"})
        self.cache.register_market(market)
        axis = PriceAxis(bars, self.cache, market)
        axis.incremental_identity, axis.dates = identity, tuple(str(b['date']) for b in bars)
        self.axes[id(bars)] = axis

    def axis(self, bars):
        axis = self.axes.get(id(bars))
        if axis is None:
            # Sliced axes can be queried without rebuilding a complete panel.
            batch = _BATCH.get()
            axis = batch.axis(bars) if batch is not None else None
            axis = self.axes[id(bars)] = axis if axis is not None else PriceAxis(bars, self.cache)
            self.bound_bars.append(bars)
        return axis


@contextmanager
def theory_scope():
    scope = TheoryScope()
    token = _ACTIVE.set(scope)
    try:
        yield scope
    finally:
        _ACTIVE.reset(token)
        scope.cache.close()


def bind_axis(bars, symbol, identity=None):
    scope = _ACTIVE.get()
    if scope is not None:
        scope.bind(bars, symbol, identity)


def price_axis(bars):
    scope = _ACTIVE.get()
    return scope.axis(bars) if scope is not None else PriceAxis(bars)


@njit(cache=True, nogil=True)
def hilo_state(cl, shi, slo):
    """Compiled causal transition, with the upstream warm-up and strict ties."""
    n = len(cl)
    act = np.full(n, np.nan)
    reg = np.zeros(n, dtype=np.int64)
    state = 1
    for t in range(n):
        if np.isnan(shi[t]) or np.isnan(slo[t]):
            continue
        if state == 1:
            line = slo[t]
            if cl[t] < line:
                state = -1
                line = shi[t]
        else:
            line = shi[t]
            if cl[t] > line:
                state = 1
                line = slo[t]
        act[t] = line
        reg[t] = state
    return act, reg

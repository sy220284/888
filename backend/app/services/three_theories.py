"""Produce inspectable analysis from a closed, unadjusted daily-bar prefix."""

import json
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cached_property, lru_cache
from hashlib import sha256
from itertools import groupby, pairwise
from typing import Literal

import polars as pl

from app.indicators.chan_context import compare_chart_states, latest_fractal_formation, tail_state
from app.indicators.chan_expansion import center_expansions, quasi_third_points
from app.indicators.chan_f1 import analyze_f1
from app.indicators.chan_strokes import BiStandard, analyze_chan_profile, chan_pen_tail
from app.indicators.elliott import confirmed_pivots, wave_geometry_seed, wave_scenarios
from app.indicators.elliott_coarse import coarse_wave_stability
from app.indicators.elliott_cross_period import reconcile_candidates, reconcile_month_through_weeks
from app.indicators.elliott_grammar import parse_wave_grammar
from app.indicators.elliott_top_down import top_down_analysis
from app.indicators.gann import (
    calibrate_swing_speed,
    frozen_atr_fan,
    gann_calendar_replay,
    gann_geometry,
    gann_swing_indicator,
    gann_timing_replay,
    price_time_squares,
)
from app.indicators.gann_angle_study import angle_holdout
from app.indicators.gann_hilo_study import hilo_holdout
from app.indicators.gann_intraday import intraday_evidence
from app.indicators.gann_original import original_analysis, reverse_swing_observation
from app.indicators.theory_compute import bind_axis, theory_scope
from app.indicators.theory_forecasts import build_forecast
from app.indicators.theory_search_budget import SearchLedger
from app.polars_guard import guarded_collect
from app.repository import RawDailyUnavailable
from app.services.shared_work import SharedWork
from app.services.market_raw_snapshot import read_scope
from app.services.theory_checkpoints import (
    cached_gann_swing,
    daily_f1_checkpoint,
    wave_proof_checkpoint,
)
from app.services.theory_forward_ledger import extract_f1_points
from app.services.theory_minute import read_minutes
from app.services.theory_price_basis import TheoryInputError, project_prices, project_prices_batch
from app.services.theory_rulebook import rulebook_provenance
from app.services.theory_structure_store import cached_structure, code_version, read_structure
from app.services.today_research import CLOSE_READY, VENUES, calendar_days, closed_through
from chan import (
    alignment_series,
    boll_state,
    classify_fx,
    classify_gap,
    decompose_levels,
    find_gaps,
    find_xds,
    ma_break_state,
    ma_strength_class,
    macd_below_zero,
    same_level_decompose,
)
from chan.ma_points import ma_observation_features
from chan.zhongyin import boll_features


class TheoryEvidenceUnavailable(LookupError):
    """cache_only 路径下没有可用存证投影；调用方应降级为证据不足，不得重算。"""


Period = Literal["day", "week", "month", "minute"]
TheoryName = Literal["chan", "elliott", "gann"]
OHLC = ("open", "high", "low", "close")
PRICE_BASIS = "原始日 K（不复权）"
MAX_DAILY_F1_BARS = 2520
_F1_WORK = SharedWork("theory.f1", max_pending=32, max_entries=64,
                      max_bytes=16 * 1024 * 1024,
                      size_of=lambda value: len(json.dumps(value, default=str).encode()))


# Reuse deterministic structures across chart periods and requests. Values are
# copied at the boundary so presentation cannot mutate shared evidence.
_CHART_WORK = SharedWork("theory.chart", max_pending=64, max_entries=256,
                         max_bytes=32 * 1024**2,
                         size_of=lambda value: len(json.dumps(value, default=str).encode()))
_ANALYSIS_WORK = SharedWork("theory.analysis", max_pending=32, max_entries=128,
                            max_bytes=64 * 1024**2,
                            size_of=lambda value: len(json.dumps(value, default=str).encode()))


def _content_digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


def _shared_chart(bars, kind, calculate, *options, selection_only=False, chart_digest=None):
    key = (kind, options, chart_digest if chart_digest is not None else _content_digest(bars))
    if selection_only:
        full = _CHART_WORK.lookup(key, lambda value: value)
        if full is not None:
            return full
        key = (*key, "selection")
    # Internal chart evidence is read-only. The response boundary owns the copy.
    return _CHART_WORK.run(key, calculate, ttl_s=300)



def _shared_wave_grammar(repo, bars, chart_digest, budget, calculate, *, durable=True):
    """A scan and detail view share the exact same certified chart structure.

    The input digest includes the complete closed chart, while cached_structure
    adds the transitive rule version. An appended/revised chart must use the
    interval proof checkpoint instead of reusing an obsolete report.
    """
    key = _content_digest(("wave-grammar-report-v1", chart_digest, budget))
    return _shared_chart(bars, "grammar", lambda: cached_structure(repo, key, calculate)
                         if durable else calculate(), budget, chart_digest=chart_digest)


def _cached_daily_f1(inputs, standard, repo=None, symbol=None, price_basis=None):
    # Key the whole observed prefix, including revisions, volume and standard.
    key = (standard, sha256(json.dumps(inputs, default=str, sort_keys=True).encode()).hexdigest())
    return _F1_WORK.run(key, lambda: daily_f1_checkpoint(repo, symbol, price_basis, inputs, standard, _source_version=key[1]), ttl_s=300)


def _period_key(day: date, period: Period) -> tuple[int, int]:
    if period == "month":
        return day.year, day.month
    week = day.isocalendar()
    return week.year, week.week


def _visible_calendar(symbol: str, start: date, now: datetime) -> tuple[list[date], set[date]]:
    venue = VENUES[symbol.rsplit(".", 1)[-1]]
    sessions, closed = _calendar_prefix(venue, start, now, calendar_days)
    return list(sessions), set(closed)


@lru_cache(maxsize=128)
def _calendar_prefix(venue, start, now, getter):
    sessions, closed = [], set()
    for year in range(start.year, max(start.year, now.year + 1) + 1):
        records = getter(venue, year)
        if not records:
            if not sessions and year < now.year:
                continue
            break
        for record in records:
            if record.trading_date < start:
                continue
            if record.available_at > now:
                return tuple(sessions), frozenset(closed)
            if record.is_open:
                sessions.append(record.trading_date)
            else:
                closed.add(record.trading_date)
    return tuple(sessions), frozenset(closed)


@lru_cache(maxsize=128)
def _calendar_digest(venue, first_year, last_year, getter):
    return _content_digest([(d.trading_date, d.is_open, d.available_at)
                            for year in range(first_year, last_year + 1) for d in getter(venue, year)])


def visible_sessions(symbol: str, start: date, now: datetime) -> list[date]:
    return _visible_calendar(symbol,start,now)[0]


def _aggregate(rows: list[dict], period: Period, cutoff: date, sessions: list[date]) -> list[dict]:
    if period == "day":
        return rows
    next_session = next((day for day in sessions if day > cutoff), None)
    unfinished = (
        _period_key(cutoff, period)
        if next_session is None or _period_key(next_session, period) == _period_key(cutoff, period)
        else None
    )
    result = []
    for key, group in groupby(rows, key=lambda row: _period_key(row["date"], period)):
        if key == unfinished:
            continue
        batch = list(group)
        result.append({
            "date": batch[-1]["date"], "open": batch[0]["open"], "close": batch[-1]["close"],
            "high": max(row["high"] for row in batch), "low": min(row["low"] for row in batch),
            "volume": sum(row["volume"] for row in batch) if all(row.get("volume") is not None for row in batch) else None,
        })
    return result


def _complete_input(rows: list[dict], period: Period, cutoff: date, sessions: list[date], nontrading=()):
    """Do not join two structures across an unexplained exchange-session gap."""
    seen = {row["date"] for row in rows}
    absent = [day for day in sessions if rows and rows[0]["date"] <= day <= cutoff and day not in seen]
    confirmed = [day for day in absent if day in nontrading]
    missing = [day for day in absent if day not in nontrading]
    if period in ("week", "month"):
        # If the current period is open, a gap in it cannot invalidate older
        # closed periods. It will be checked when the period becomes eligible.
        next_session = next((day for day in sessions if day > cutoff), None)
        current = _period_key(cutoff, period)
        if next_session is None or _period_key(next_session, period) == current:
            missing = [day for day in missing if _period_key(day, period) != current]
        if missing:
            edge = _period_key(missing[-1], period)
            rows = [row for row in rows if _period_key(row["date"], period) > edge]
    elif missing:
        rows = [row for row in rows if row["date"] > missing[-1]]
    return rows, {
        "status": "truncated_at_missing_session" if missing else "checked" if seen.intersection(sessions) else "unverified",
        "calendar_start": sessions[0].isoformat() if sessions else None,
        "nontrading_count": len(confirmed),
        "nontrading_dates": [day.isoformat() for day in confirmed[-20:]],
        "calendar_prefix_unverified": bool(rows and (not sessions or min(seen) < sessions[0])),
        "missing_count": len(missing),
        "missing_dates": [day.isoformat() for day in missing[-20:]],
    }


def _last_complete_preview(history, period, end, sessions, nontrading, coverage):
    if not history or period == "minute" or not coverage["missing_dates"]:
        return None
    missing = date.fromisoformat(coverage["missing_dates"][-1])
    candidates = [day for day in sessions if day < missing and day <= end]
    if not candidates:
        return None
    cutoff = candidates[-1]
    earlier = [row for row in history if row["date"] <= cutoff]
    contiguous, _ = _complete_input(earlier, period, cutoff, sessions, nontrading)
    preview = _aggregate(contiguous, period, cutoff, sessions)[-420:]
    if not preview:
        return None
    return {"as_of": cutoff.isoformat(), "latest_bar": preview[-1]["date"].isoformat(),
            "bars": [{**row, "date": row["date"].isoformat()} for row in preview]}


def _read_bars(repo, symbol: str, start: date, end: date, nontrading=None, *,
               closed_dates=(), quarantined_dates=None) -> list[dict]:
    asset = repo.resolve_asset_type(symbol)
    if asset not in ("stock", "etf", "index"):
        raise ValueError("三理论分析支持股票、ETF 与指数")
    read_daily = getattr(repo, "get_theory_raw_daily", repo.get_backtest_raw_daily)
    try:
        df = read_daily([symbol], start, end, asset_type=asset, include_volume=True)
    except RawDailyUnavailable:
        return []
    df = df.rename({f"raw_{name}": name for name in (*OHLC, "volume")})
    if df.is_empty():
        return []
    # Fuse projection, ordering and validation into ONE Polars execution.
    # The old sequence dispatched a separate eager collect for every filter
    # and selection, even on a small single-symbol cached history.
    volume = pl.col("volume")
    stopped = pl.lit(False)
    if asset in ("stock", "etf"):
        explicit = (pl.col("open") == 0) & (pl.col("high") == 0)
        recorded = pl.col("date").is_in(sorted(nontrading)) if nontrading else pl.lit(False)
        stopped = (((volume.is_null() | (volume == 0)) & explicit)
                   | ((volume == 0) & recorded)).fill_null(False)
    price_valid = (pl.all_horizontal(*(pl.col(col).is_finite() & (pl.col(col) > 0) for col in OHLC))
                   & (pl.col("low") <= pl.min_horizontal("open", "close"))
                   & (pl.max_horizontal("open", "close") <= pl.col("high"))).fill_null(False)
    volume_valid = (volume.is_null() | (volume.is_finite() & (volume >= 0))).fill_null(False)
    admitted = guarded_collect(df.lazy()
        .select("date", *OHLC, "volume")
        .filter(pl.col("date").is_between(start, end))
        .sort("date")
        .with_columns(stopped.alias("_stopped"), price_valid.alias("_price_valid"),
                      volume_valid.alias("_volume_valid")))
    # A single ordered materialization preserves the previous contract:
    # quarantine closed dates first, reject duplicates even if suspended,
    # reconcile nontrading evidence, then report the earliest invalid row.
    seen, traded, rejected = set(), set(), set()
    halted, rows = [], []
    duplicate = False
    invalid = None
    for day, op, high, low, close, vol, stopped, price_ok, volume_ok in admitted.iter_rows():
        if day in closed_dates:
            rejected.add(day)
            continue
        duplicate |= day in seen
        seen.add(day)
        if stopped:
            halted.append(day)
            continue
        traded.add(day)
        if invalid is None and (not price_ok or not volume_ok):
            invalid = (day, price_ok)
        rows.append({"date":day,"open":op,"high":high,"low":low,"close":close,"volume":vol})
    if quarantined_dates is not None:
        quarantined_dates.update(rejected)
    if duplicate:
        raise TheoryInputError("本地日 K 含重复交易日，请先修复数据")
    if nontrading is not None:
        for day in halted:
            nontrading.setdefault(day, {"source":"raw_daily_partition",
                                        "reason":"explicit_zero_trade_observation"})
        for day in traded.intersection(nontrading):
            nontrading.pop(day)
    if invalid is not None:
        day, price_ok = invalid
        if not price_ok:
            raise TheoryInputError(f"{day} 日 K 价格无效，请先修复数据")
        raise TheoryInputError(f"{day} 日 K 成交量无效，请先修复数据")
    return rows


def _gann(
    bars: list[dict], anchor: date | None, side: str | None, unit: float | None, sessions: list[date],
    period: Period,
) -> dict | None:
    pivots = confirmed_pivots(bars, 4)
    if anchor is not None:
        index = next((i for i, bar in enumerate(bars) if bar["date"] == anchor.isoformat()), None)
        if index is None:
            raise ValueError("江恩锚点必须是当前显示周期内已收盘的 K 线日期")
        high = side == "high"
        price = bars[index]["high" if high else "low"]
        confirmed_at = None
    elif pivots:
        pivot = pivots[-1]
        index, high, price = pivot.index, pivot.high, pivot.price
        confirmed_at = bars[pivot.confirmed_at]["date"]
    else:
        return None
    known = pivots[-1].confirmed_at if anchor is None else index
    anchor_inputs = confirmed_pivots(bars[:known + 1], 4)
    swings = [p for p in anchor_inputs if p.index <= index][-7:]
    if unit is None:
        calibration = calibrate_swing_speed([(p.index,p.price) for p in swings],
                                            known_at=bars[known]["date"])
        if calibration is None:
            return None
        scale, band = calibration
    else:
        scale, band = unit, None
    result = gann_geometry(bars, index, price, -1 if high else 1,
                           scale, sessions, bar_only=period == "minute",
                           scale_basis="manual_price_per_bar" if unit is not None else "median_recent_swing_speed",
                           swing_iqr=band)
    result["anchor"].update({"confirmed_at": confirmed_at, "mode": "manual" if anchor else "confirmed_pivot"})
    result["scale_mode"] = "manual" if unit is not None else "median_recent_swing"
    # Fix the pair at the selected anchor's confirmation rather than taking
    # the subsequent range up to the latest quote.
    if anchor is not None:
        kind = "high" if high else "low"
        anchor_prices = {kind: {"index": index, "price": price, "known_index": index}}
        opposite = next((p for p in reversed(anchor_inputs) if p.high != high), None)
        if opposite is not None:
            anchor_prices["low" if high else "high"] = {"index": opposite.index, "price": opposite.price, "known_index": opposite.confirmed_at}
    else:
        anchor_prices = {}
        for p in reversed(anchor_inputs):
            anchor_prices.setdefault("high" if p.high else "low", {"index": p.index, "price": p.price, "known_index": p.confirmed_at})
    result["original_squares"] = price_time_squares(bars, anchor_prices, sessions, period)
    result["original_tools"] = original_analysis(bars, result)
    if anchor is None:
        result["research_atr_fans"] = {kind: frozen_atr_fan(
            bars, a["index"], a["known_index"], a["price"], -1 if kind == "high" else 1)
            for kind, a in anchor_prices.items()}
    return result


def _gap_snapshot(gap, inputs: list[dict]) -> dict:
    classification = classify_gap(gap, inputs)
    if classification["fill_dt"] is not None:
        classification["fill_dt"] = classification["fill_dt"].isoformat()
    return {**gap.to_dict(), **classification}


def _fractal_coordinate(inputs: list[dict], new_bars, fractal) -> dict:
    group = new_bars[fractal.bar_index]
    column = "high" if fractal.kind == "top" else "low"
    matches = [inputs[i]["dt"].isoformat() for i in group.elements if inputs[i][column] == fractal.value]
    right = new_bars[fractal.bar_index + 1]
    return {
        "group_date": group.dt.isoformat(),
        "source_dates": matches,
        "date": matches[0] if len(matches) == 1 else None,
        "right_group_date": right.dt.isoformat(),
    }


def chan_auxiliary(inputs: list[dict], chan_result) -> dict:
    """Original-lesson auxiliary rules; all observations use the same closed prefix."""
    closes = [row["close"] for row in inputs]
    volumes = [row["volume"] for row in inputs] if all(row.get("volume_known", True) for row in inputs) else None
    observed = [{**row, "closed_dt": row["dt"], "available_dt": row["dt"]} for row in inputs]
    features = ma_observation_features(observed, observed[-1]["dt"] if observed else None,
                                       volume_known=volumes is not None)
    short, long, state = features["short"], features["long"], features["strength"]
    bands, band_events, band_hints = boll_features(closes)
    fractal = None
    if chan_result.fxs:
        fx = chan_result.fxs[-1]
        # FX indices refer to included bars, each retaining original indices.
        right = chan_result.new_bars[fx.bar_index + 1]
        after = max(right.elements) + 1
        fractal = {"kind": fx.kind, "formed_on": inputs[after - 1]["dt"].isoformat(),
                   "power": classify_fx(fx, chan_result.new_bars).to_dict(),
                   "ma_break": ma_break_state(closes[after:], short[after:], fx.kind).to_dict()}
    strength = None
    if chan_result.bis:
        bottom = next((bi for bi in reversed(chan_result.bis[:-1]) if bi.direction == "down"), None)
        if bottom is not None:
            start = max(chan_result.new_bars[bottom.end_index].elements)
            strength = ma_strength_class(closes, start).to_dict()
            strength["start_date"] = inputs[start]["dt"].isoformat()
    ma_points = [point.to_dict() for point in features["points"]
                 if volumes is not None or point.kind in ("ma_buy1_candidate", "ma_sell1_candidate")]
    ma_warning = features["warning"].to_dict() if observed else None
    return {
        "ma_points": ma_points, "ma_warning": ma_warning,
        "fractal_power": fractal,
        "rebound_strength": strength,
        "bollinger": {"band": bands[-1] if closes else None,
                      "state": boll_state(closes[-1], bands[-1]) if closes else None,
                      "events": [{"index": i, "kind": kind} for i, kind in band_events],
                      "first_point_hints": [{"index": i, "kind": kind} for i, kind in band_hints]},
        "ma_periods": [5, 10],
        "alignment": alignment_series(short, long)[-1] if closes else None,
        "volume_evidence": "available" if volumes is not None else "insufficient_data",
        "kisses": [item.to_dict() for item in features["kisses"]],
        "ma_divergence_candidates": features["divergence"],
        "ma_average_divergence_candidates": features["average_divergence"],
        "ma_strength": state.to_dict() if state else None,
        "gaps": [_gap_snapshot(gap, inputs) for gap in find_gaps(inputs)],
        "macd_below_zero": macd_below_zero(float(chan_result.dif[-1]), float(chan_result.dea[-1])) if closes else None,
    }


def _chan_inputs(rows: list[dict]) -> list[dict]:
    return [
        {**{key: row[key] for key in OHLC},
         "dt": row["date"] if isinstance(row["date"], datetime) else datetime.combine(row["date"], datetime.min.time()),
         "volume": row["volume"] if row["volume"] is not None else 0.0,
         "volume_known": row["volume"] is not None}
        for row in rows
    ]


_LOOKBACK_DAYS = {"day": 1100, "week": 3000, "month": 9000, "minute": 90}
_CHART_PERIODS = ("day", "week", "month")
_CHART_LIMIT = 420


def _period_start(end, period):
    start = end - timedelta(days=_LOOKBACK_DAYS[period])
    if period == "week":
        return start - timedelta(days=start.weekday())
    if period == "month":
        return start.replace(day=1)
    return start


def _serialize_axis(rows):
    return [{**row, "date": row["date"].isoformat()} for row in rows]


def _axis_digest(bars):
    return sha256(json.dumps(bars, sort_keys=True, allow_nan=False).encode()).hexdigest()


class _FrozenRecord(dict):
    """JSON-compatible immutable input record; response copies are ordinary dicts."""

    def _immutable(self, *args, **kwargs):
        raise TypeError("已冻结三理论行情不可修改")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _immutable

    def __deepcopy__(self, memo):
        return {deepcopy(k, memo): deepcopy(v, memo) for k, v in self.items()}


class _FrozenRows(list):
    """Retain list wire semantics while preventing shared chart mutation."""

    def _immutable(self, *args, **kwargs):
        raise TypeError("已冻结三理论行情不可修改")

    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = reverse = sort = __iadd__ = __imul__ = _immutable

    def __deepcopy__(self, memo):
        return [deepcopy(value, memo) for value in self]


def _freeze(value):
    if isinstance(value, (_FrozenRecord, _FrozenRows)):
        return value
    if isinstance(value, dict):
        return _FrozenRecord((k, _freeze(v)) for k, v in value.items())
    if isinstance(value, list):
        return _FrozenRows(_freeze(v) for v in value)
    return value


def _freeze_rows(rows):
    # The admitted OHLC and factor record schemas contain scalar values only.
    if isinstance(rows, _FrozenRows):
        return rows
    return _FrozenRows(row if isinstance(row, _FrozenRecord) else _FrozenRecord(row) for row in rows)


@dataclass(frozen=True)
class PreparedChart:
    """One sealed chart shared by all calculations and copied at response boundary."""

    rows: list[dict]
    bars: list[dict]
    coverage: dict

    def __post_init__(self):
        for name in ("rows", "bars"):
            object.__setattr__(self, name, _freeze_rows(getattr(self, name)))
        object.__setattr__(self, "coverage", _freeze(self.coverage))

    @cached_property
    def digest(self):
        return _axis_digest(self.bars)


@dataclass(frozen=True)
class PreparedTheoryHistory:
    """Named, version-bound source shared by chart, batch and replay calculation."""

    symbol: str
    start: date
    end: date
    calendar_now: datetime
    price_basis: str
    sessions: list[date]
    nontrading: dict
    raw_history: list[dict]
    factors: list[dict]
    history: list[dict]
    basis_meta: dict
    basis_label: str
    quarantined_dates: tuple[date, ...]
    _charts: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self):
        # Unadjusted bars and the raw prefix are the same object; freeze once.
        same_history = self.history is self.raw_history
        for name in ("sessions", "nontrading", "basis_meta"):
            object.__setattr__(self, name, _freeze(getattr(self, name)))
        for name in ("raw_history", "factors"):
            object.__setattr__(self, name, _freeze_rows(getattr(self, name)))
        object.__setattr__(self, "history", self.raw_history if same_history else _freeze_rows(self.history))

    def require(self, symbol, start, end, calendar_now, price_basis):
        if (symbol, start, end, calendar_now, price_basis) != (
            self.symbol, self.start, self.end, self.calendar_now, self.price_basis
        ):
            raise ValueError("已准备行情与实际请求的证券、范围、日历时点或复权口径不一致")

    @cached_property
    def raw_digest(self):
        return _axis_digest(_serialize_axis(self.raw_history))

    @cached_property
    def sessions_digest(self):
        return sha256(",".join(day.isoformat() for day in self.sessions).encode()).hexdigest()

    @cached_property
    def nontrading_digest(self):
        rows = {day.isoformat(): value for day, value in sorted(self.nontrading.items())}
        return sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()

    def chart(self, period):
        key = ("chart", period)
        if key not in self._charts:
            start = _period_start(self.end, period)
            complete, coverage = _complete_input(
                [row for row in self.history if row["date"] >= start], period, self.end,
                self.sessions, self.nontrading,
            )
            rows = _aggregate(complete, period, self.end, self.sessions)[-_CHART_LIMIT:]
            self._charts[key] = PreparedChart(rows, _serialize_axis(rows), coverage)
        return self._charts[key]

    def cross_axis(self, period):
        key = ("cross", period)
        if key not in self._charts:
            if period == "day":
                rows, coverage = _complete_input(self.history, "day", self.end, self.sessions, self.nontrading)
            elif period == "week":
                daily = self.cross_axis("day")
                rows = _aggregate(daily.rows, "week", self.end, self.sessions)
                coverage = daily.coverage
            else:
                raise ValueError("跨周期校验仅接受日和周线")
            self._charts[key] = PreparedChart(rows, _serialize_axis(rows), coverage)
        return self._charts[key]


def _prepare_history(repo, symbol, history_start, end, calendar_now, price_basis):
    # One observation pins the raw partitions, factor archive and nontrading
    # evidence together; no response may combine revisions across the read.
    with read_scope():
        return _prepare_history_bound(repo, symbol, history_start, end, calendar_now, price_basis)


def _prepare_history_bound(repo, symbol, history_start, end, calendar_now, price_basis):
    sessions, closed_dates = _visible_calendar(symbol, history_start, calendar_now)
    # External research adapters without a status source carry no positive
    # evidence; their unknown gaps remain gaps rather than assumed suspensions.
    status_reader = getattr(repo, "get_daily_nontrading_evidence", None)
    nontrading = deepcopy(status_reader(symbol, history_start, end)) if status_reader is not None else {}
    quarantined_dates = set()
    raw_history = _read_bars(repo, symbol, history_start, end, nontrading,
                             closed_dates=closed_dates, quarantined_dates=quarantined_dates)
    prepared = PreparedTheoryHistory(symbol, history_start, end, calendar_now, "raw",
        sessions, nontrading, raw_history, [], raw_history,
        {"mode": "raw", "availability": "current_archive_closed_prefix"}, PRICE_BASIS,
        tuple(sorted(quarantined_dates)))
    if price_basis == "raw":
        return prepared
    adjusted, errors = _project_histories(repo, {symbol: prepared}, end, price_basis)
    if symbol in errors:
        raise errors[symbol]
    return adjusted[symbol]


def _project_histories(repo, histories, end, price_basis):
    """Shared adjustment phase for individual charts and market shards."""
    inputs, errors = {}, {}
    for symbol, prepared in histories.items():
        try:
            asset = repo.resolve_asset_type(symbol)
            factors = repo.get_theory_factor_events(symbol, end, asset).to_dicts()
            prepared.require(symbol, prepared.start, end, prepared.calendar_now, "raw")
            inputs[symbol] = (prepared.raw_history, factors)
        except MemoryError:
            raise
        except Exception as exc:
            errors[symbol] = exc
    projections, failures = project_prices_batch(inputs, end, price_basis)
    errors.update(failures)
    basis_label = ("前复权" if price_basis == "qfq" else "后复权") + "（当前档案按截止日生效事件重算）"
    result = {}
    for symbol, (history, meta) in projections.items():
        source = histories[symbol]
        result[symbol] = PreparedTheoryHistory(symbol, source.start, end, source.calendar_now, price_basis,
            source.sessions, source.nontrading, source.raw_history, inputs[symbol][1],
            history, meta, basis_label, source.quarantined_dates)
    return result, errors


def _analyze_three_theories(
    repo, symbol: str, period: Period, now: datetime, as_of: date | None = None,
    anchor: date | None = None, side: str | None = None, unit: float | None = None,
    bi_standard: BiStandard = "81",
    price_basis: Literal["raw", "qfq", "hfq"] = "raw",
    verify_intraday: bool = False,
    minutes: int = 5, session_count: int = 10, *, prepared=None, screen_only=False, theory: TheoryName | None = None,
    cache_only: bool = False, rank_replay: bool = False,
) -> dict:
    cutoff = closed_through(now)
    if as_of is not None and as_of > cutoff:
        raise ValueError("分析日期必须在已收盘日期范围内")
    if cache_only and not screen_only:
        raise ValueError("cache_only 只允许与 screen_only 投影路径组合使用")
    if rank_replay and (screen_only or period != "day" or theory not in (None, "elliott")):
        raise ValueError("波浪排名复盘只接受日线完整波浪证据")
    end = as_of or cutoff
    if period == "minute" and anchor is not None:
        raise ValueError("分钟周期使用已确认拐点自动选锚")
    start = _period_start(end, period)
    # The exchange calendar only affects period closing and session projections.
    # Interpret its publication times at the replay cutoff.
    calendar_now = min(now, datetime.combine(end, CLOSE_READY, tzinfo=now.tzinfo)) if as_of else now
    # Read once across the longest horizon, then preserve each period's
    # previous input bounds for independent candidates and shared context.
    history_start = start if period == "minute" else (end - timedelta(days=9000)).replace(day=1)
    if prepared is None:
        prepared = _prepare_history(repo, symbol, history_start, end, calendar_now, price_basis)
    prepared.require(symbol, history_start, end, calendar_now, price_basis)
    sessions, nontrading = prepared.sessions, prepared.nontrading
    raw_history, factors, history = prepared.raw_history, prepared.factors, prepared.history
    basis_meta, basis_label, quarantined_dates = prepared.basis_meta, prepared.basis_label, prepared.quarantined_dates
    coverage = None
    if period == "minute":
        _, daily_coverage = _complete_input(
            [row for row in history if row["date"] >= start], period, end, sessions, nontrading,
        )
        # Preserve requested slots even when an entire day has no daily bar.
        expected = sorted({row["date"] for row in raw_history}.union(
            day for day in sessions if raw_history and raw_history[0]["date"] <= day <= end and day not in nontrading
        ))[-session_count:]
        rows, coverage = read_minutes(repo, symbol, raw_history, history, minutes, session_count, expected)
        basis_label = basis_label.replace("原始日 K", "原始分钟 K")
        bars = _serialize_axis(rows)
        minute_preview = _serialize_axis(coverage.pop("_historical_preview", []))
    else:
        axis = prepared.chart(period)
        rows, bars = axis.rows, axis.bars
        daily_coverage = deepcopy(prepared.cross_axis("day").coverage)
    daily_coverage.update(quarantined_closed_day_count=len(quarantined_dates),
                          quarantined_closed_dates=[day.isoformat() for day in quarantined_dates[-20:]])
    provenance = {
        "algorithm_sha256": code_version(),
        "rulebook": rulebook_provenance(bi_standard),
        "input_bars_sha256": _axis_digest(bars) if period == "minute" else axis.digest,
        "observed_rows": len(bars),
        "source_daily_rows": len(raw_history),
        "raw_daily_sha256": prepared.raw_digest,
        "first_bar": bars[0]["date"] if bars else None,
        "last_bar": bars[-1]["date"] if bars else None,
        "cutoff": end.isoformat(),
        "price_basis": price_basis,
        "bi_standard": bi_standard,
        "anchor": anchor.isoformat() if anchor else None,
        "anchor_side": side,
        "price_per_bar": unit,
        "verify_intraday": verify_intraday,
        "minutes": minutes if period == "minute" else None,
        "session_count": session_count if period == "minute" else None,
        "nontrading_evidence_sha256": prepared.nontrading_digest,
        "visible_session_count": len(sessions),
        "visible_sessions_sha256": prepared.sessions_digest,
    }
    payload = {"symbol": symbol, "period": period, "cutoff": end.isoformat(), "price_basis": basis_label, "price_basis_evidence": basis_meta,
               "provenance": provenance,
               "latest_bar": bars[-1]["date"] if bars else None, "bars": bars, "daily_coverage": daily_coverage,
               "chan": None, "elliott": [], "elliott_grammar": None, "elliott_cross_period": None, "elliott_top_down": None, "gann": None, "gann_timing_replay": None,
               "gann_calendar_replay": None, "gann_trend_indicators": None, "gann_weekly_trend": None, "gann_intraday_evidence": None,
               # Holdout studies are research evidence, not Gann production
               # output: they live under a separated `research` key.
               "research": {"gann_angle_holdout": None, "gann_hilo_holdout": None}}
    calendar = calendar_days(VENUES[symbol.rsplit(".", 1)[-1]], end.year)
    calendar_record = next((record for record in calendar if record.trading_date == end), None)
    daily_coverage["calendar_tail_unverified"] = calendar_record is None or calendar_record.available_at > calendar_now
    if coverage is not None:
        payload["minute_coverage"] = coverage
    blocked = (daily_coverage["status"] != "checked" or daily_coverage["calendar_tail_unverified"]
               or daily_coverage["calendar_prefix_unverified"] or not rows
               or (coverage is not None and (coverage.get("status") != "complete_suffix"
                       or any(row["status"] != "complete" for row in coverage.get("rows", [])))))
    payload["analysis_status"] = "not_evaluable" if blocked else "evaluable"
    if blocked:
        reason = (daily_coverage["status"] if daily_coverage["status"] != "checked" else
                  "calendar_unverified" if daily_coverage["calendar_tail_unverified"] or daily_coverage["calendar_prefix_unverified"] else
                  "minute_incomplete" if coverage is not None else "no_complete_bars")
        payload.update(bars=[], latest_bar=None, forecast={
            "version": "forward-evidence-v1", "status": "unavailable", "reason": reason,
            "observed_at": end.isoformat(), "origin_date": None, "origin_close": None, "period": period,
            "chan": [], "elliott": [], "gann": [], "gann_geometry": [], "gann_time": [],
            "selected": {"chan": None, "elliott": None, "gann": None},
            "agreement": {"directions": {}, "status": "insufficient"}})
        preview_input = [row for row in history if row["date"] >= start]
        preview = None if daily_coverage["calendar_tail_unverified"] else _last_complete_preview(
            preview_input, period, end, sessions, nontrading, daily_coverage)
        if preview and price_basis != "raw":
            preview_end = date.fromisoformat(preview["as_of"])
            try:
                historical, _ = project_prices([row for row in raw_history if row["date"] >= start],
                                               factors, symbol, preview_end, price_basis)
            except ValueError:
                preview = None
            else:
                preview = _last_complete_preview(historical, period, end, sessions, nontrading, daily_coverage)
        if period == "minute" and price_basis == "raw" and minute_preview:
            preview = {"as_of": minute_preview[-1]["date"][:10], "latest_bar": minute_preview[-1]["date"], "bars": minute_preview}
        if preview:
            payload["historical_preview"] = preview
        return deepcopy(_screen_projection(payload) if screen_only else payload)
    def calculate():
        value = _calculate_prepared(repo, symbol, period, now, end, anchor, side, unit,
                                   bi_standard, price_basis, verify_intraday, raw_history,
                                   history, sessions, nontrading, rows, bars, daily_coverage, payload, prepared,
                                   screen_only=screen_only, theory=theory, rank_replay=rank_replay)
        return _screen_projection(value) if screen_only else value

    # Intraday verification reads additional source minutes; its evidence
    # cannot be keyed by daily input alone. Other analysis inputs have all
    # been frozen and hashed before admitting shared computation.
    if verify_intraday:
        if cache_only:
            raise TheoryEvidenceUnavailable("盘中核验结果不进入存证投影")
        return deepcopy(calculate())
    calendar_version = None
    if period == "day" and theory in (None, "gann"):
        venue = VENUES[symbol.rsplit(".", 1)[-1]]
        # Include publication times, not just the list visible at the latest
        # cutoff: historical Gann target windows depend on earlier knowledge.
        calendar_version = _calendar_digest(venue, rows[0]["date"].year,
                                            max(rows[0]["date"].year, end.year+1), calendar_days)
    # The immutable input bars have already been hashed in provenance.
    # Do not serialize the same full chart again to address this cache.
    identity = {key: value for key, value in payload.items() if key != "bars"}
    key = _content_digest((identity, calendar_version, str(now.tzinfo)))
    full_key = key
    if screen_only:
        # Full analysis is a strict superset of the lightweight evidence.
        # Avoid a second calculation even when no persistent store is present.
        projected = _ANALYSIS_WORK.lookup(full_key, _screen_projection)
        if projected is not None:
            return deepcopy(projected)
        key = _content_digest((full_key,"screen-v1"))
        if cache_only:
            projected = _ANALYSIS_WORK.lookup(key, deepcopy)
            if projected is not None:
                return projected
            # 内存未命中只查持久存证，不进入 _ANALYSIS_WORK.run。
            stored = read_structure(repo, key, full_digest=full_key, projection=_screen_projection)
            if stored is not None:
                return deepcopy(stored)
            raise TheoryEvidenceUnavailable("没有可用的三理论存证投影")
    elif theory is not None:
        key = _content_digest((full_key, "detail-v1", theory))
    if rank_replay:
        key = _content_digest((key, "rank-replay-v1"))
    return deepcopy(_ANALYSIS_WORK.run(key, lambda: cached_structure(repo, key, calculate,
        full_digest=full_key if screen_only else None,
        projection=_screen_projection if screen_only else None) if period != "minute" else calculate(), ttl_s=300))


def point_readiness(f1):
    """Diagnose where the confirmed ancestry ended without loosening a rule."""
    levels = f1.get("levels") or []
    eligible = [row for row in levels if len(row["movements"]) >= 3]
    chains = [row["next_level_points"] for row in eligible if row.get("next_level_points") is not None]
    counts = {kind: sum(len(chain[kind]) for chain in chains)
              for kind in ("first_points", "second_points", "third_points")}
    reason = ("confirmed_points" if any(counts.values()) else
              "chain_unconfirmed" if eligible else "insufficient_completed_units" if levels else
              "no_completed_base_movement")
    return {"status": reason, "source_status": f1.get("status"), "completed_base_units": len(levels[0]["movements"]) if levels else 0,
            "eligible_levels": len(eligible),
            "unresolved_moves": sum(len(chain.get("unresolved_move_ids", ())) for chain in chains), **counts}


def _calculate_chan(repo, symbol, period, end, bi_standard, price_basis, prepared,
                    rows, bars, daily_coverage, screen_only):
    inputs = _chan_inputs(rows)
    chan_result = analyze_chan_profile(inputs, bi_standard, selection_only=True) if screen_only else analyze_chan_profile(inputs, bi_standard)
    confirmed_segments = ([segment for segment in find_xds(chan_result.bis[:-1]) if segment.complete]
                          if not screen_only or period != "day" else None)
    # The scanner consumes only point candidates, current pen state, and
    # confirmed F1. Do not construct panel-only coordinates and decompositions.
    if screen_only:
        chan = {"buy_points": chan_result.buy_points, "sell_points": chan_result.sell_points}
    else:
        chan = chan_result.to_dict()
        chan["center_expansions"] = center_expansions(chan_result.xd_zss, confirmed_segments)
        chan["quasi_points"] = quasi_third_points(chan_result.xd_zss, confirmed_segments)
        coordinates = {fx.bar_index: _fractal_coordinate(inputs, chan_result.new_bars, fx) for fx in chan_result.fxs}
        for item, fx in zip(chan["fxs"], chan_result.fxs, strict=True):
            item["coordinate"] = coordinates[fx.bar_index]
        for item, stroke in zip(chan["bis"], chan_result.bis, strict=True):
            item["start_coordinate"] = coordinates[stroke.start_index]
            item["end_coordinate"] = coordinates[stroke.end_index]
        chan["auxiliary"] = chan_auxiliary(inputs, chan_result)
        chan["fractal_formation"] = latest_fractal_formation(inputs, chan_result, period)
    from app.indicators.theory_rulebook import CHAN
    chan["stroke_evidence"] = {"rule_id": CHAN.PEN, "reason": f"{CHAN.PEN}:selected_stroke_profile", "profile": bi_standard, "count": len(chan_result.bis)}
    chan["tail_state"] = _shared_chart(bars, "chan_tail", lambda: tail_state(chan_result), bi_standard)
    # Daily F1 can use a longer contiguous source prefix than the display.
    # Never join across a missing session or give the first segment a proven origin.
    long_axis = prepared.cross_axis("day") if period == "day" else None
    f1_rows, f1_coverage = (long_axis.rows, long_axis.coverage) if long_axis else (rows, daily_coverage)
    f1_inputs = _chan_inputs(f1_rows[-MAX_DAILY_F1_BARS:]) if period == "day" else inputs
    f1 = (_cached_daily_f1(f1_inputs, bi_standard, repo, symbol, price_basis) if period == "day"
          else daily_f1_checkpoint(repo, symbol, price_basis, f1_inputs, bi_standard,
                                   period=period, final_segments=confirmed_segments) if period != "minute"
          else analyze_f1(f1_inputs, bi_standard, confirmed_segments))
    if len(f1_rows) > len(f1_inputs) or (period != "day" and len(rows) == 420):
        origin_limit = "lookback_limit"
    elif period == "minute":
        origin_limit = "minute_session"
    else:
        origin_limit = "missing_session" if f1_coverage["missing_count"] else "archive_start"
    chan["f1"] = {**f1, "point_readiness":point_readiness(f1), "observed_bars": len(f1_inputs),
                  "first_observed_at": f1_inputs[0]["dt"].isoformat(),
                  "last_observed_at": f1_inputs[-1]["dt"].isoformat(),
                  "origin_limit": origin_limit, "calendar_prefix_unverified": f1_coverage["calendar_prefix_unverified"]}
    if not screen_only:
        from app.indicators.chan_divergence import divergence_summary
        from app.indicators.chan_early_warning import early_warning
        from app.indicators.chan_origin_review import review_origins
        chan["divergence"] = divergence_summary(chan)
        chan["early_warning"]=early_warning(inputs,chan_result,[row.get("volume") for row in rows])
        if not f1.get("levels") and f1.get("segments"):
            chan["f1"]["origin_review"]=review_origins(f1["segments"],f1_inputs)
        chan["segment_decomposition"] = {
            "basis": "已完成线段",
            "same_level": [move.to_dict() for move in same_level_decompose(confirmed_segments)],
            "recursive_levels": [level.to_dict() for level in decompose_levels(confirmed_segments)[1:]],
        }
    # Price-structure calculations and the reference MACD are independent of volume.
    return {**chan, "bi_standard": bi_standard, "signal_mode": "笔级候选"}


def _cross_period_wave(payload, period, symbol, price_basis, prepared, ledger, *, repo=None):
    if period != "day" and payload["elliott_grammar"]["candidates"]:
        daily = prepared.cross_axis("day")
        daily_axis, axis_coverage = daily.bars, daily.coverage
        bind_axis(daily_axis, symbol, (symbol, 'cross-day', price_basis))
        candidates = payload["elliott_grammar"]["candidates"]
        lane = ledger.reserve("cross:direct", 24_000)
        with ExitStack() as stack:
            day_graph = stack.enter_context(wave_proof_checkpoint(repo, symbol, price_basis, "cross-day", daily_axis))
            cross = reconcile_candidates(candidates, period, daily_axis, budget=lane.limit, proof_graph=day_graph)
            lane.absorb(cross["search_receipt"])
            cross["price_basis"] = price_basis
            cross["daily_axis"] = {**axis_coverage, "start": daily_axis[0]["date"] if daily_axis else None,
                                   "end": daily_axis[-1]["date"] if daily_axis else None}
            if period == "month":
                weekly_axis = prepared.cross_axis("week").bars
                bind_axis(weekly_axis, symbol, (symbol, 'cross-week', price_basis))
                lane = ledger.reserve("cross:adjacent", 24_000)
                week_graph = stack.enter_context(wave_proof_checkpoint(repo, symbol, price_basis, "cross-week", weekly_axis))
                adjacent = reconcile_month_through_weeks(candidates, daily_axis, weekly_axis, budget=lane.limit,
                                                          day_graph=day_graph, week_graph=week_graph)
                lane.absorb(adjacent["search_receipt"])
                cross["adjacent_period"] = adjacent
        payload["elliott_cross_period"] = cross


def _calculate_gann(payload, repo, symbol, period, now, anchor, side, unit, price_basis,
                    verify_intraday, raw_history, sessions, bars, get_chart, screen_only):
    if period == "minute":
        payload["gann"] = _gann(bars, None, None, unit, [], period)
        payload["gann_timing_replay"] = gann_timing_replay(bars)
        return
    if not screen_only:
        payload["gann"] = _gann(bars, anchor, side, unit, sessions, period)
        payload["gann_timing_replay"] = gann_timing_replay(bars)
    if period == "day":
        if not screen_only:
            payload["research"]["gann_angle_holdout"] = angle_holdout(bars)
            payload["research"]["gann_hilo_holdout"] = hilo_holdout(bars)
        orders = {}
        if verify_intraday:
            dates = {row["date"] for previous, row in pairwise(bars)
                     if row["high"] > previous["high"] and row["low"] < previous["low"]}
            evidence = intraday_evidence(repo, symbol, raw_history, dates)
            payload["gann_intraday_evidence"] = evidence
            # Within a session, a positive adjustment factor preserves the order.
            orders = {row["date"]: row["order"] for row in evidence["rows"] if row["status"] == "ordered"}
        payload["gann_trend_indicators"] = {
            name: cached_gann_swing(bars, days, (symbol, "day", price_basis, verify_intraday), orders, repo=repo)
            for name, days in (("minor", 1), ("main", 3))
        }
        if not screen_only:
            payload["research"]["gann_wide_reversal"] = gann_swing_indicator(bars, 3, orders, wide_policy=(20, 3.0, 0.1))
            for indicator in payload["gann_trend_indicators"].values():
                indicator["reverse_comparison"] = reverse_swing_observation(bars, indicator)
            # GN-T03: closed weekly chart retains an independent primary trend.
            payload["gann_weekly_trend"] = cached_gann_swing(get_chart("week")[1], 1, (symbol, "week", price_basis, False), repo=repo)
            payload["gann_calendar_replay"] = gann_calendar_replay(
                bars,
                lambda anchor, confirmed: visible_sessions(
                    symbol, anchor, datetime.combine(confirmed, CLOSE_READY, tzinfo=now.tzinfo),
                ),
            )


def _calculate_prepared(repo, symbol, period, now, end, anchor, side, unit, bi_standard,
                        price_basis, verify_intraday, raw_history, history, sessions,
                        nontrading, rows, bars, daily_coverage, payload, prepared, *, screen_only=False, theory=None, rank_replay=False):
    bind_axis(bars, symbol, (symbol, period, price_basis) if period != 'minute' else None)
    want_chan = theory in (None, "chan")
    want_elliott = theory in (None, "elliott")
    want_gann = theory in (None, "gann")
    def get_chart(other):
        if other == period:
            return rows, bars
        axis = prepared.chart(other)
        bind_axis(axis.bars, symbol, (symbol, other, price_basis))
        return axis.rows, axis.bars

    def chart_identity(other):
        if other == period:
            return payload["provenance"]["input_bars_sha256"]
        return prepared.chart(other).digest

    def closed_suffix(chart):
        if not chart or period == "minute":
            return []
        boundary = date.fromisoformat(chart[-1]["date"])
        return [{**row, "date": row["date"].isoformat()} for row in history if row["date"] > boundary]

    other_periods = tuple(other for other in ("month", "week", "day") if other != period) if period != "minute" else ()
    if want_chan:
        payload["chan"] = chan = _calculate_chan(repo, symbol, period, end, bi_standard, price_basis,
            prepared, rows, bars, daily_coverage, screen_only)
        if other_periods and not screen_only:
            chart_states = {period: {**chan["tail_state"], "latest_bar": bars[-1]["date"]}}
            for other in other_periods:
                aggregate, other_bars = get_chart(other)
                chart_states[other] = {**_shared_chart(other_bars, "chan_tail", lambda:
                    chan_pen_tail(_chan_inputs(aggregate), bi_standard), bi_standard),
                    "latest_bar": other_bars[-1]["date"] if other_bars else None}
            chan["chart_context"] = {"states": chart_states, "comparisons": [
                {"higher": higher, "lower": lower, **compare_chart_states(chart_states[higher], chart_states[lower])}
                for higher, lower in (("month", "week"), ("week", "day"))]}

    active_counts = {}
    forecast_context = None
    if want_elliott:
        with ExitStack() as proof_stack:
            period_counts = {}
            subdivision_search = {}
            targets = (period, *other_periods)
            ledger = SearchLedger(60_000 * len(targets) + 18_000
                                  + 24_000 * {"week": 1, "month": 2}.get(period, 0))
            graphs = {}
            def chart_graph(target, chart, *, direct_only=False):
                key = target, direct_only
                if key not in graphs:
                    graphs[key] = proof_stack.enter_context(wave_proof_checkpoint(
                        repo, symbol, price_basis, target, chart, direct_only=direct_only))
                return graphs[key]

            for target in targets:
                _, chart = get_chart(target)
                suffix = closed_suffix(chart)
                intraday = period == "minute"
                lane = ledger.reserve(f"subdivision:{target}", 60_000)
                chart_digest = chart_identity(target)

                def scenarios_for_observation(chart=chart, chart_digest=chart_digest, intraday=intraday,
                                              suffix=suffix, lane=lane, target=target):
                    seed = _shared_chart(chart, "wave_geometry_seed", lambda: wave_geometry_seed(chart),
                                         chart_digest=chart_digest)
                    return wave_scenarios(chart, intraday=intraday, post_bars=suffix,
                                          subdivision_budget=lane.limit, period=target,
                                          selection_only=screen_only, geometry_seed=seed,
                                          proof_graph_factory=(lambda: chart_graph(target, chart)) if target == period else None,
                                          subdivision_graph_factory=lambda: chart_graph(target, chart, direct_only=True))

                scenarios = _shared_chart(chart, "wave_scenarios", scenarios_for_observation,
                    intraday, _content_digest(suffix), lane.limit, target,
                    selection_only=screen_only, chart_digest=chart_digest)
                period_counts[target], active_counts[target] = scenarios["recognition"], scenarios["active"]
                if target == period:
                    if rank_replay:
                        payload["research"]["elliott_rank_replay"] = {k: scenarios[k] for k in ("recognition", "active", "governance")}
                    payload["elliott_projection_coverage"] = scenarios.get("projection_coverage")
                    if not screen_only:
                        payload["elliott_governance"] = scenarios["governance"]
                        payload["elliott_fib_time_windows"] = scenarios["fib_time_windows"]
                if "subdivision_search" in scenarios:
                    report = scenarios["subdivision_search"]
                    lane.absorb(report)
                    subdivision_search[target] = report
            payload["elliott_subdivision_search"] = subdivision_search
            payload["elliott"] = period_counts[period]
            lane = ledger.reserve("grammar", 18_000)
            def grammar_for_observation():
                return parse_wave_grammar(bars, budget=lane.limit, proof_graph=chart_graph(period, bars))

            grammar = _shared_wave_grammar(repo, bars, chart_identity(period), lane.limit,
                                           grammar_for_observation, durable=period != "minute")
            payload["elliott_grammar"] = grammar
            lane.absorb(grammar["search_receipt"])
            if other_periods:
                if not screen_only:
                    payload["elliott_top_down"] = top_down_analysis(period_counts)
                forecast_context = top_down_analysis(active_counts)
                _cross_period_wave(payload, period, symbol, price_basis, prepared, ledger, repo=repo)
            payload["elliott_search_budget"] = ledger.snapshot()

    if want_gann:
        _calculate_gann(payload, repo, symbol, period, now, anchor, side, unit, price_basis,
                        verify_intraday, raw_history, sessions, bars, get_chart, screen_only)
    suffix = closed_suffix(bars)
    gap = daily_coverage["calendar_tail_unverified"]
    if period == "minute":
        gap |= (payload.get("minute_coverage") or {}).get("status") == "previous_complete_block"
        sessions = ()
    else:
        latest = date.fromisoformat(bars[-1]["date"])
        gap |= bool({d.isoformat() for d in sessions if latest < d <= end and d not in nontrading} - {row["date"] for row in suffix})
    swing_states = None
    if want_gann and period in ("week", "month"):
        swing_states = {name: cached_gann_swing(bars, days, (symbol, period, price_basis, False), repo=repo)
                        for name, days in (("minor", 1), ("main", 3))}
    payload["forecast"] = build_forecast(payload, active_counts, forecast_context, suffix, gap=gap,
                                         sessions=sessions, swing_states=swing_states, include_gann=want_gann, screen_only=screen_only)
    if want_elliott and not screen_only and period != "minute":
        from app.indicators.elliott_personality import project_stock_waves
        forecast=payload["forecast"]
        calibration=prepared.cross_axis(period).bars if period in ("day","week") else bars
        forecast["stock_wave_projections"]=project_stock_waves(
            calibration, forecast.get("elliott", []), suffix)
    return payload


def analyze_three_theories(
    repo, symbol: str, period: Period, now: datetime, as_of: date | None = None,
    anchor: date | None = None, side: str | None = None, unit: float | None = None,
    bi_standard: BiStandard = "81",
    price_basis: Literal["raw", "qfq", "hfq"] = "raw",
    verify_intraday: bool = False,
    minutes: int = 5, session_count: int = 10,
    *, theory: TheoryName | None = None, rank_replay: bool = False,
) -> dict:
    with theory_scope():
        return _analyze_three_theories(repo, symbol, period, now, as_of, anchor, side, unit,
                                      bi_standard, price_basis, verify_intraday, minutes, session_count, theory=theory, rank_replay=rank_replay)


def cached_screen_projection(repo, symbol: str, period: Period, now: datetime, as_of: date | None = None,
                             *, bi_standard: BiStandard = "81",
                             price_basis: Literal["raw", "qfq", "hfq"] = "raw") -> dict:
    """只读存证的 screen 投影（与选股扫描同一轻量投影/缓存路径）。

    命中内存缓存或持久结构存证时返回投影；未命中抛
    TheoryEvidenceUnavailable，由调用方降级为证据不足，绝不触发计算。
    """
    with theory_scope():
        return _analyze_three_theories(repo, symbol, period, now, as_of,
                                       bi_standard=bi_standard, price_basis=price_basis,
                                       screen_only=True, cache_only=True)


def analyze_theory_periods(repo, symbol, periods, now, as_of=None, *,
                           bi_standard="81", price_basis="raw"):
    """One source read and adjustment per symbol/cutoff, independent period proofs."""
    periods = tuple(periods)
    if not periods or len(set(periods)) != len(periods) or set(periods)-{"day","week","month"}:
        raise ValueError("批量分析只接受唯一日周月周期")
    cutoff = closed_through(now)
    end = as_of or cutoff
    if end > cutoff:
        raise ValueError("分析日期必须在已收盘日期范围内")
    calendar_now = min(now, datetime.combine(end, CLOSE_READY, tzinfo=now.tzinfo)) if as_of else now
    prepared = _prepare_history(repo, symbol, (end-timedelta(days=9000)).replace(day=1),
                                end, calendar_now, price_basis)
    with theory_scope():
        for period in periods:
            yield period, _analyze_three_theories(repo,symbol,period,now,as_of,
                bi_standard=bi_standard,price_basis=price_basis,prepared=prepared)


def add_coarse_wave_observation(payload):
    """Decorate an explicit wave chart without changing the analyzed snapshot."""
    bars, period = payload["bars"], payload["period"]
    if not bars or period == "minute":
        return payload
    with theory_scope():
        coarse = _shared_chart(bars, "wave_coarse", lambda: coarse_wave_stability(bars, period=period),
                               period, chart_digest=payload["provenance"]["input_bars_sha256"])
    def identity(row):
        return row["pattern"], tuple(point["date"] for point in row["points"])

    adjacent = {identity(row) for row in payload["elliott"]}
    added = [row for row in coarse["candidates"] if identity(row) not in adjacent]
    return {**payload, **deepcopy({
        "elliott_coarse": added, "elliott_coarse_ranges": coarse["ranges"],
        "elliott_coarse_search": {k:v for k,v in coarse.items() if k not in ("candidates","ranges")}
                                 | {"displayed":len(added)},
    })}


def theory_response_section(payload: dict, section: str) -> dict:
    """Project evidence without altering computations or dropping common provenance."""
    if section == "all":
        return payload
    if section not in ("chan", "elliott", "gann", "summary"):
        raise ValueError("未知三理论详情类型")
    chan = payload["chan"] or {}
    f1 = chan.get("f1") or {}
    levels = f1.get("levels", [])
    grammar = payload["elliott_grammar"]
    cross = payload["elliott_cross_period"] or {}
    adjacent = cross.get("adjacent_period") or {}
    gann = payload["gann"] or {}
    session = (payload["gann_calendar_replay"] or {}).get("session") or {}
    result = dict(payload)
    result["section"] = section
    result["overview"] = {
        "f1_count": len(levels[0]["movements"]) if levels else 0,
        "elliott_count": len(grammar["candidates"]) if grammar is not None else len(payload["elliott"]),
        "cross_status": cross.get("status"),
        "adjacent_status": adjacent.get("status"),
        "gann_anchor": gann.get("anchor"),
        "gann_session": {key: session[key] for key in ("samples", "hits", "baseline_hits") if key in session},
    }
    forecast = payload.get("forecast")
    if forecast:
        result["forecast"] = {**forecast}
        for name in ("chan", "elliott", "gann", "gann_geometry", "gann_time", "joint_paths"):
            if name in forecast and name != section and not (section == "gann" and name.startswith("gann_")):
                result["forecast"][name] = []
        if section != "elliott":
            result["forecast"].pop("wave_context", None)
    for key in payload:
        owner = next((name for name in ("chan", "elliott", "gann")
                      if key == name or key.startswith(name + "_")), None)
        if owner is not None and owner != section:
            result[key] = [] if key == "elliott" else None
    if section != "gann":
        # Research holdout studies belong to the Gann section only.
        result["research"] = None
    return result



def _screen_projection(payload):
    """Structural selection inputs; omit report-only statistics and large charts."""
    summary=theory_response_section(payload,"summary")
    forecast=payload.get("forecast") or {}
    return {**{k:payload[k] for k in ("symbol","period","cutoff","latest_bar","daily_coverage","provenance","analysis_status")},
            "overview":{k:summary["overview"][k] for k in ("f1_count","elliott_count","cross_status","adjacent_status")},
            "section":"screen",
            # Newly confirmed F1 points only: the close-snapshot job
            # registers them into the forward ledger.  The full F1 chain
            # stays out of the projection.
            "f1_points":extract_f1_points(payload),
            "forecast":{k:forecast[k] for k in ("status","observed_at","origin_date","selected","agreement","elliott_selection_status") if k in forecast}}

"""Shared multi-security closed-market calculation for screening and snapshots."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import polars as pl

from app.indicators.theory_compute import packed_theory_axes, theory_scope
from app.repository import RawDailyUnavailable
from app.services import three_theories as svc
from app.services.theory_price_basis import TheoryInputError

CHUNK_SIZE = 64
RAW_SCHEMA = {"date":pl.Date, **{f"raw_{k}":pl.Float64 for k in ("open","high","low","close","volume")}}
FACTOR_SCHEMA = {"trade_date":pl.Date,"ex_factor":pl.Float64}


class MarketChunk:
    """Load each asset partition and factor table once per bounded chunk."""
    def __init__(self, repo, symbols, start, end, basis):
        self.assets = {symbol:repo.resolve_asset_type(symbol) for symbol in symbols}
        self.store = getattr(repo,"store",None)
        self.raw, self.factors, self.status = {}, {}, {}
        read_daily = getattr(repo, "get_theory_raw_daily", repo.get_backtest_raw_daily)
        for asset in sorted(set(self.assets.values())):
            members = [s for s in symbols if self.assets[s]==asset]
            try:
                raw=read_daily(members,start,end,asset_type=asset,include_volume=True)
            except RawDailyUnavailable:
                raw=pl.DataFrame(schema={"symbol":pl.String,**RAW_SCHEMA})
            if not raw.is_empty():
                for (symbol,), frame in raw.partition_by("symbol",as_dict=True).items():
                    self.raw[symbol]=frame.select(*RAW_SCHEMA)
            if basis!="raw":
                # Indices deliberately have no adjustment factor.
                if asset!="index":
                    factors=repo.get_theory_factor_events_batch(members,end,asset)
                    for (symbol,), frame in factors.partition_by("symbol",as_dict=True).items():
                        self.factors[symbol]=frame.select(*FACTOR_SCHEMA)
            read_status=getattr(repo,"get_daily_nontrading_evidence_batch",None)
            if read_status is not None:
                self.status.update(read_status(members,start,end,asset))

    def resolve_asset_type(self,symbol):
        return self.assets[symbol]

    def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
        if len(symbols)!=1:
            raise ValueError("已冻结批量行情只允许单列结构读取")
        frame=self.raw.get(symbols[0])
        if frame is None:
            return pl.DataFrame(schema=RAW_SCHEMA)
        return frame.filter(pl.col("date").is_between(start,end))

    def get_theory_factor_events(self,symbol,end,asset):
        if asset=="index":
            raise TheoryInputError("该资产没有复权因子")
        frame=self.factors.get(symbol)
        return pl.DataFrame(schema=FACTOR_SCHEMA) if frame is None else frame.filter(pl.col("trade_date").is_null() | (pl.col("trade_date")<=end))

    def get_daily_nontrading_evidence(self,symbol,start,end):
        return {day:dict(value) for day,value in self.status.get(symbol,{}).items() if start<=day<=end}


def _axes(prepared, end, periods):
    sessions, status, _, _, history, *_ = prepared
    def serialize(rows):
        return [{**r,"date":r["date"].isoformat()} for r in rows]
    for period, lookback in (("day",1100),("week",3000),("month",9000)):
        start=end-timedelta(days=lookback)
        if period=="week":
            start-=timedelta(days=start.weekday())
        elif period=="month":
            start=start.replace(day=1)
        complete,_=svc._complete_input([r for r in history if r["date"]>=start],period,end,sessions,status)
        yield serialize(svc._aggregate(complete,period,end,sessions)[-420:])
    if set(periods)&{"week","month"}:
        complete,_=svc._complete_input(history,"day",end,sessions,status)
        yield serialize(complete)
        if "month" in periods:
            yield serialize(svc._aggregate(complete,"week",end,sessions))


class TheoryBatchError(Exception):
    """Typed per-symbol batch failure record (kind is the exception class name)."""

    def __init__(self, symbol, kind, message, *, period=None):
        super().__init__(message)
        self.symbol = symbol
        self.kind = kind
        self.message = message
        self.period = period

    def as_dict(self):
        return {"symbol": self.symbol, "kind": self.kind, "error": self.message,
                **({"period": self.period} if self.period is not None else {})}


def analyze_market(repo, symbols, periods, now, as_of=None, *, price_basis="raw", bi_standard="81",
                   chunk_size=CHUNK_SIZE, cancelled=None, on_error=None, on_error_record=None,
                   screen_only=False, wave_observations=False):
    def report(symbol, exc, *, period=None):
        if on_error is None and on_error_record is None:
            raise exc
        if on_error is not None:
            on_error(symbol, str(exc))
        if on_error_record is not None:
            on_error_record(TheoryBatchError(symbol, type(exc).__name__, str(exc), period=period))
    """Bounded matrix batches; deterministic symbol/period order; no future data.

    Structural state machines remain independent per security. Missing data
    remains missing. The packed feature matrix does not interpolate calendar
    gaps. When the caller supplies ``on_error``, every per-symbol failure
    (chunk construction, input errors and analysis exceptions alike) is
    reported and the batch
    continues with the remaining symbols; ``on_error`` keeps its legacy
    ``(symbol, message)`` string contract, while ``on_error_record``
    additionally receives a typed :class:`TheoryBatchError`. Process-level
    failures (MemoryError and other BaseExceptions) always propagate.
    """
    symbols=tuple(symbols)
    periods=tuple(periods)
    if not symbols or len(set(symbols))!=len(symbols):
        raise ValueError("证券范围必须非空且唯一")
    if not periods or len(set(periods))!=len(periods) or set(periods)-{"day","week","month"}:
        raise ValueError("批量分析仅接受唯一的日周月周期")
    if not 1<=chunk_size<=128:
        raise ValueError("批量大小须为1至128")
    end=as_of or svc.closed_through(now)
    if end>svc.closed_through(now):
        raise ValueError("分析日期必须已收盘")
    start=(end-timedelta(days=9000)).replace(day=1)
    calendar_now=min(now,datetime.combine(end,svc.CLOSE_READY,tzinfo=now.tzinfo)) if as_of else now
    for offset in range(0,len(symbols),chunk_size):
        if cancelled and cancelled():
            return
        members=symbols[offset:offset+chunk_size]
        try:
            chunk=MarketChunk(repo,members,start,end,price_basis)
        except MemoryError:
            raise
        except Exception as exc:
            # Chunk construction is part of the per-chunk isolation boundary:
            # a corrupt partition or factor table degrades every member of
            # this chunk to a recorded failure instead of aborting the run.
            for symbol in members:
                report(symbol, exc)
            continue
        histories={}
        for symbol in members:
            if cancelled and cancelled():
                return
            try:
                prepared=svc._prepare_history(chunk,symbol,start,end,calendar_now,price_basis)
                histories[symbol]=prepared
            except MemoryError:
                raise
            except Exception as exc:
                report(symbol, exc)
        # The matrix consumes the iterator only if a cold structure needs a
        # price feature. A wholly cached scan never builds chart axes.
        charts=(chart for prepared in histories.values() for chart in _axes(prepared,end,periods))
        with packed_theory_axes(charts):
            for symbol in members:
                if symbol not in histories:
                    continue
                prepared = histories[symbol]
                observation_axis = ()
                if wave_observations:
                    sessions, status, _, _, history, *_ = prepared
                    # Research tracks crossings on actual trading days, even
                    # while the requested weekly or monthly candle stays open.
                    daily, _ = svc._complete_input(history, "day", end, sessions, status)
                    eligible_days = set(sessions)
                    observation_axis = tuple({"date": row["date"].isoformat(),
                                              **{k: row[k] for k in ("low", "high", "close")}}
                                             for row in daily[-420:] if row["date"] in eligible_days)
                with theory_scope():
                    for period in periods:
                        if cancelled and cancelled():
                            return
                        try:
                            payload = svc._analyze_three_theories(
                                chunk, symbol, period, now, as_of, bi_standard=bi_standard,
                                price_basis=price_basis, prepared=prepared, screen_only=screen_only,
                            )
                        except MemoryError:
                            raise
                        except Exception as exc:
                            report(symbol, exc, period=period)
                            continue
                        if wave_observations:
                            axis = () if payload["daily_coverage"]["calendar_tail_unverified"] else observation_axis
                            payload = {**payload, "_wave_observations": axis}
                        yield symbol, period, payload

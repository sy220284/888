"""Shared multi-security closed-market calculation for screening and snapshots."""
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

import polars as pl

from app.indicators.theory_compute import packed_theory_axes, theory_scope
from app.repository import RawDailyUnavailable
from app.services import three_theories as svc
from app.services.market_raw_snapshot import read_scope
from app.services.resident_compute_pool import ResidentComputePool
from app.services.theory_checkpoints import cache_write_batch
from app.services.theory_price_basis import TheoryInputError
from app.services.theory_structure_store import structure_cache_session

CHUNK_SIZE = 64
MAX_READ_PANEL = 3 * CHUNK_SIZE
RAW_SCHEMA = {"date":pl.Date, **{f"raw_{k}":pl.Float64 for k in ("open","high","low","close","volume")}}
FACTOR_SCHEMA = {"trade_date":pl.Date,"ex_factor":pl.Float64}


@dataclass
class FrozenMarketChunk:
    """Read-only-by-contract data adapter; no live repository handle is sent to workers."""

    assets: dict
    raw: dict
    factors: dict
    status: dict
    store: object = None

    def shard(self, members):
        root = getattr(self.store, "data_dir", None)
        return FrozenMarketChunk(
            {s: self.assets[s] for s in members},
            {s: self.raw[s] for s in members if s in self.raw},
            {s: self.factors[s] for s in members if s in self.factors},
            {s: self.status[s] for s in members if s in self.status},
            SimpleNamespace(data_dir=root) if root is not None else None,
        )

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



@dataclass(frozen=True)
class MappedMarketShard:
    """Small descriptor referencing a single read-only Arrow IPC panel."""
    raw_path: str
    factor_path: str
    assets: dict
    status: dict
    root: object
    raw_ranges: dict
    factor_ranges: dict

    def open(self):
        raw = pl.read_ipc(self.raw_path, memory_map=True, rechunk=False)
        factors = pl.read_ipc(self.factor_path, memory_map=True, rechunk=False)
        def split(frame, ranges):
            return {symbol: frame.slice(offset, size) for symbol,(offset,size) in ranges.items()}
        return FrozenMarketChunk(self.assets,split(raw,self.raw_ranges),split(factors,self.factor_ranges),self.status,
                                 SimpleNamespace(data_dir=self.root) if self.root is not None else None)


@contextmanager
def mapped_market_chunk(chunk):
    """Write each bounded panel once; all workers map the same immutable bytes."""
    with TemporaryDirectory(prefix="theory-market-") as directory:
        path = Path(directory)
        raw_path, factor_path = path/"raw.arrow", path/"factors.arrow"
        def write(frames,schema,target):
            ranges, columns, offset = {}, [], 0
            for symbol, frame in frames.items():
                ranges[symbol] = (offset, frame.height)
                offset += frame.height
                columns.append(frame.select(*schema))
            panel = pl.concat(columns,how="vertical") if columns else pl.DataFrame(schema=schema)
            panel.write_ipc(target,compression="uncompressed")
            return ranges
        raw_ranges = write(chunk.raw,RAW_SCHEMA,raw_path)
        factor_ranges = write(chunk.factors,FACTOR_SCHEMA,factor_path)
        root = getattr(chunk.store,"data_dir",None)
        def shard(members):
            return MappedMarketShard(str(raw_path),str(factor_path),
                {s:chunk.assets[s] for s in members},
                {s:chunk.status[s] for s in members if s in chunk.status},root,
                {s:raw_ranges[s] for s in members if s in raw_ranges},
                {s:factor_ranges[s] for s in members if s in factor_ranges})
        yield shard


class MarketChunk(FrozenMarketChunk):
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


def _axes(prepared, periods):
    for period in svc._CHART_PERIODS:
        yield prepared.chart(period).bars
    if set(periods) & {"week", "month"}:
        yield prepared.cross_axis("day").bars
    if "month" in periods:
        yield prepared.cross_axis("week").bars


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


def _calculate_chunk(chunk, members, periods, now, as_of, start, end, calendar_now,
                     price_basis, bi_standard, screen_only, wave_observations, cancelled):
    histories = {}
    for symbol in members:
        if cancelled and cancelled():
            return
        try:
            histories[symbol] = svc._prepare_history(chunk, symbol, start, end, calendar_now, "raw")
        except MemoryError:
            raise
        except Exception as exc:
            yield symbol, None, None, exc
    if price_basis != "raw":
        if cancelled and cancelled():
            return
        histories, errors = svc._project_histories(chunk, histories, end, price_basis)
        for symbol in members:
            if symbol in errors:
                yield symbol, None, None, errors[symbol]
    charts = (chart for prepared in histories.values() for chart in _axes(prepared, periods))
    with packed_theory_axes(charts):
        for symbol in members:
            if symbol not in histories:
                continue
            if cancelled and cancelled():
                return
            prepared = histories[symbol]
            observation_axis = ()
            try:
                if wave_observations:
                    sessions = prepared.sessions
                    daily = prepared.cross_axis("day").rows
                    eligible_days = set(sessions)
                    observation_axis = tuple({"date": row["date"].isoformat(),
                                              **{k: row[k] for k in ("low", "high", "close")}}
                                             for row in daily[-420:] if row["date"] in eligible_days)
            except MemoryError:
                raise
            except Exception as exc:
                yield symbol, None, None, exc
                continue
            with theory_scope():
                for period in periods:
                    if cancelled and cancelled():
                        return
                    try:
                        payload = svc._analyze_three_theories(
                            chunk, symbol, period, now, as_of, bi_standard=bi_standard,
                            price_basis=price_basis, prepared=prepared, screen_only=screen_only,
                        )
                        if wave_observations:
                            axis = () if payload["daily_coverage"]["calendar_tail_unverified"] else observation_axis
                            payload = {**payload, "_wave_observations": axis}
                    except MemoryError:
                        raise
                    except Exception as exc:
                        yield symbol, period, None, exc
                        continue
                    yield symbol, period, payload, None


_WORKER_STOP = None


def _init_market_worker(stop):
    global _WORKER_STOP
    _WORKER_STOP = stop


_PROFILE_STAGES = {
    "ipc_map": ("theory_batch.py", "open"),
    "prepare": ("three_theories.py", "_prepare_history"),
    "adjust": ("three_theories.py", "_project_histories"),
    "chan": ("three_theories.py", "_calculate_chan"),
    "wave_grammar": ("three_theories.py", "_shared_wave_grammar"),
    "wave_cross_period": ("three_theories.py", "_cross_period_wave"),
    "gann": ("three_theories.py", "_calculate_gann"),
    "checkpoint_read": ("theory_checkpoints.py", "_read_checkpoint"),
    "checkpoint_commit": ("theory_checkpoints.py", "_persist_cache_rows"),
}
_MAX_PROFILE_SAMPLES = 32


def profile_market_call(calculate, *, enabled):
    """Diagnostic only. Preserve rows and separately report sampled worker time."""
    if not enabled:
        return calculate(), {}
    import cProfile
    from pstats import Stats

    profile = cProfile.Profile()
    started = perf_counter()
    rows = profile.runcall(calculate)
    elapsed = (perf_counter()-started)*1000
    stats = Stats(profile).stats
    stages = {}
    for name, (filename, function) in _PROFILE_STAGES.items():
        entries = [row for (path, _, code), row in stats.items() if code == function and Path(path).name == filename]
        stages[name] = {"calls": sum(row[1] for row in entries),
                        "self_ms": round(sum(row[2] for row in entries)*1000, 3),
                        "inclusive_ms": round(sum(row[3] for row in entries)*1000, 3)}
    return rows, {"shard_wall_ms": round(elapsed, 3), "stages": stages}


def _run_shard(chunk, members, profile, *args):
    # Error identity is data across the process boundary. Arbitrary exception
    # classes need not be pickleable; MemoryError still propagates.
    def calculate():
        view = chunk.open() if isinstance(chunk, MappedMarketShard) else chunk
        with cache_write_batch(view):
            return [(s, p, value, None if exc is None else (type(exc).__name__, str(exc)))
                    for s, p, value, exc in _calculate_chunk(
                        view, members, *args, cancelled=_WORKER_STOP.is_set)]
    rows, timings = profile_market_call(calculate, enabled=profile)
    return (rows, timings) if profile else rows


def _worker_count(size, requested=None):
    if requested is not None:
        if type(requested) is not int or not 1 <= requested <= 8:
            raise ValueError("三理论并行进程数须为1至8")
        return min(size, requested)
    if size < 32:
        return 1
    from app.services.memory_budget import effective_cpu_count, memory_budget
    cpu = effective_cpu_count()
    # Preserve a GiB for the server; budget 768 MiB per numerical worker.
    memory_slots = max(1, (memory_budget().available_bytes - 1024**3) // (768 * 1024**2))
    return max(1, min(cpu, memory_slots, 8, (size + 7) // 8))


@contextmanager
def _market_executor(repo, workers, cancelled):
    store = getattr(repo,"store",None)
    owner = getattr(store,"theory_compute_pool",None)
    # Research adapters without a store lifetime use a scoped owner.
    local = owner is None
    owner = ResidentComputePool() if local else owner
    try:
        with owner.lease(workers,_init_market_worker,cancelled) as lease:
            yield lease
    finally:
        if local:
            owner.close()


def _wait_shard(future, cancelled):
    while True:
        if cancelled and cancelled():
            return None
        try:
            return future.result(timeout=.1)
        except FutureTimeout:
            if future.done():
                return future.result()


def _read_panel_size(chunk_size, days):
    """Amortize archive selection across compute chunks within memory headroom."""
    from app.services.memory_budget import memory_budget

    # A conservative calendar-day bound: raw OHLCV, date, symbol and temporary
    # copies during partitioning/IPC. Keep at least 1 GiB for the server.
    per_symbol = max(1, days) * 64 * 3
    headroom = max(0, memory_budget().available_bytes - 1024**3)
    slots = headroom // per_symbol
    return min(MAX_READ_PANEL, max(chunk_size, slots // chunk_size * chunk_size))


def analyze_market(repo, symbols, periods, now, as_of=None, *, price_basis="raw", bi_standard="81",
                   chunk_size=None, cancelled=None, on_error=None, on_error_record=None,
                   screen_only=False, wave_observations=False, workers=None, diagnostics=None, between_panels=None):
    """Bounded matrix batches with independent, ordered process shards.

    A memory-bounded read panel supplies several compute chunks from one
    verified archive read. Workers receive only frozen columns. Store-owned processes survive sequential scans.
    Results retain symbol/period order; cancellation drains all tasks before unmapping.
    """
    def report(record, original=None):
        if on_error is None and on_error_record is None:
            raise original if original is not None else record
        if on_error is not None:
            on_error(record.symbol, record.message)
        if on_error_record is not None:
            on_error_record(record)

    symbols = tuple(symbols)
    periods = tuple(periods)
    if not symbols or len(set(symbols)) != len(symbols):
        raise ValueError("证券范围必须非空且唯一")
    if not periods or len(set(periods)) != len(periods) or set(periods) - {"day", "week", "month"}:
        raise ValueError("批量分析仅接受唯一的日周月周期")
    default_panel = chunk_size is None
    chunk_size = CHUNK_SIZE if default_panel else chunk_size
    if not 1 <= chunk_size <= 128:
        raise ValueError("批量大小须为1至128")
    end = svc.analysis_day(now, as_of)
    if end > svc.closed_through(now):
        raise ValueError("分析日期必须已收盘")
    start = (end - timedelta(days=9000)).replace(day=1)
    read_size = _read_panel_size(chunk_size, (end - start).days + 1) if default_panel else chunk_size
    calendar_now = min(now, datetime.combine(end, svc.CLOSE_READY, tzinfo=now.tzinfo)) if as_of else now
    count = _worker_count(len(symbols), workers)
    # Map a bounded read panel once. Small worker shards balance dense trees
    # without forcing all workers to wait at each serial chunk boundary.
    if screen_only and count > 1 and default_panel:
        chunk_size = read_size
    sample_stride = max(1, ((len(symbols)+chunk_size-1)//chunk_size + _MAX_PROFILE_SAMPLES-1)//_MAX_PROFILE_SAMPLES)
    if diagnostics is not None:
        diagnostics.update(worker_count=count, panel_rows=read_size, archive_panel_read_ms=0.0,
                           panels=0, samples=[], sampled_timings="inclusive; not additive or a performance gate")
    args = (periods, now, as_of, start, end, calendar_now, price_basis,
            bi_standard, screen_only, wave_observations)
    with read_scope(), structure_cache_session(repo), _market_executor(repo, count, cancelled) as executor:
        for offset in range(0, len(symbols), read_size):
            if cancelled and cancelled():
                return
            if offset and between_panels is not None:
                between_panels()
            panel_members = symbols[offset:offset + read_size]
            start_read = perf_counter() if diagnostics is not None else 0
            try:
                panel = MarketChunk(repo, panel_members, start, end, price_basis)
            except MemoryError:
                raise
            except Exception as exc:
                for symbol in panel_members:
                    report(TheoryBatchError(symbol, type(exc).__name__, str(exc)), exc)
                continue
            finally:
                if diagnostics is not None:
                    diagnostics["archive_panel_read_ms"] += (perf_counter()-start_read)*1000
                    diagnostics["panels"] += 1
            for suboffset in range(0, len(panel_members), chunk_size):
                if cancelled and cancelled():
                    return
                members = panel_members[suboffset:suboffset + chunk_size]
                chunk = panel.shard(members)
                sample = (diagnostics is not None and (offset+suboffset)//chunk_size % sample_stride == 0 and
                          len(diagnostics["samples"]) < _MAX_PROFILE_SAMPLES)
                if executor is None:
                    def records():
                        with cache_write_batch(chunk):
                            yield from _calculate_chunk(chunk, members, *args, cancelled)
                    if sample:
                        rows, timing = profile_market_call(lambda: list(records()), enabled=True)
                        diagnostics["samples"].append({"members": len(members), **timing})
                        stream = nullcontext(rows)
                    else:
                        stream = closing(records())
                    with stream as rows:
                        for symbol, period, payload, exc in rows:
                            if exc is not None:
                                report(TheoryBatchError(symbol, type(exc).__name__, str(exc), period=period), exc)
                            else:
                                yield symbol, period, payload
                    continue
                # More shards than workers balance dense and sparse Elliott trees.
                width = max(1, min(4, (len(members) + count - 1) // count))
                groups = [members[i:i + width] for i in range(0, len(members), width)]
                with mapped_market_chunk(chunk) as shard:
                    try:
                        futures = [executor.submit(_run_shard, shard(group), group, sample and i == 0, *args)
                                   for i, group in enumerate(groups)]
                        for i, future in enumerate(futures):
                            rows = _wait_shard(future, cancelled)
                            if rows is None:
                                return
                            if sample and i == 0:
                                rows, timing = rows
                                diagnostics["samples"].append({"members": len(groups[i]), **timing})
                            for symbol, period, payload, error in rows:
                                if cancelled and cancelled():
                                    return
                                if error is not None:
                                    report(TheoryBatchError(symbol, *error, period=period))
                                else:
                                    yield symbol, period, payload
                    finally:
                        executor.drain()

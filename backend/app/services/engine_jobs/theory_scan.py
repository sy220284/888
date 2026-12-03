"""Native, immutable-snapshot theory research, using the interactive calculation service."""
from datetime import datetime, time, timedelta
from decimal import Context, localcontext
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

import polars as pl
from pydantic import Field, model_validator
from tivelo_backtest.snapshot import PortableSnapshotReader
from tivelo_contracts.artifacts import ArchiveFile
from tivelo_contracts.base import CalendarDate, Contract, Digest, Key, UTCDateTime, fingerprint
from tivelo_contracts.data import BarQuery, HistoryQuery

from app.market_time import CN_TZ
from app.services.fs_utils import atomic_write_text
from app.services.today_research import CLOSE_READY
from .storage import JobError


class TheoryInstrument(Contract):
    instrument_id: Key
    symbol: Annotated[str, Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")]
    asset: Literal["stock","etf","index"] = "stock"


class TheoryScan(Contract):
    instruments: tuple[TheoryInstrument,...] = Field(min_length=1,max_length=2000)
    cutoffs: tuple[CalendarDate,...] = Field(min_length=1,max_length=100)
    periods: tuple[Literal["day","week","month"],...] = ("day",)
    price_basis: Literal["raw","qfq","hfq"] = "raw"
    bi_standard: Literal["81","106","2007-09-18"] = "81"
    knowledge: Literal["historical_versions","latest_reconstruction"] = "historical_versions"
    known_at: UTCDateTime | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        ids = [i.instrument_id for i in self.instruments]
        symbols = [i.symbol for i in self.instruments]
        if len(set(ids)) != len(ids) or len(set(symbols)) != len(symbols):
            raise ValueError("重复证券")
        if tuple(sorted(set(self.cutoffs))) != self.cutoffs or len(set(self.periods)) != len(self.periods) or not self.periods:
            raise ValueError("截面必须严格递增且周期唯一")
        if len(self.instruments)*len(self.cutoffs)*len(self.periods) > 6000:
            raise ValueError("一次任务最多6000个分析截面")
        if self.knowledge == "latest_reconstruction":
            if self.known_at is None or self.known_at < datetime.combine(self.cutoffs[-1], CLOSE_READY, CN_TZ):
                raise ValueError("回溯重建必须指定不早于末截面收盘的档案可知时间")
        elif self.known_at is not None:
            raise ValueError("历史版本模式固定使用每个截面的收盘可知时间")
        return self


class TheoryScanContents(Contract):
    snapshot_id: Digest
    bundle_id: Digest
    algorithm_sha256: Digest
    request: TheoryScan
    files: tuple[ArchiveFile,...]
    observations: int

    @model_validator(mode="after")
    def complete(self) -> Self:
        total=len(self.request.instruments)*len(self.request.cutoffs)*len(self.request.periods)
        expected={"summary.json",*(f"evidence/{i:06d}.json" for i in range(total))}
        if self.observations != total or {f.path for f in self.files} != expected or len(self.files)!=len(expected):
            raise ValueError("三理论制品不完整")
        return self


class TheoryScanArchive(Contract):
    format: Literal["tsp-theory-scan-v1"] = "tsp-theory-scan-v1"
    archive_id: Digest
    contents: TheoryScanContents

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.archive_id != fingerprint(self.contents):
            raise ValueError("三理论制品摘要不一致")
        return self


def algorithm_digest():
    app = Path(__file__).resolve().parents[2]
    paths = sorted((app/"indicators").glob("*.py")) + sorted((app/"services").glob("theory*.py"))
    paths += [app/"services"/"three_theories.py", app/"services"/"today_research.py", Path(__file__)]
    h = sha256()
    for p in paths:
        h.update(str(p.relative_to(app)).encode()+b"\0"+p.read_bytes()+b"\0")
    return h.hexdigest()


class SnapshotTheoryRepo:
    """One bulk snapshot read per cutoff; retain raw facts and explicit gaps."""
    def __init__(self, reader, spec, cutoff):
        self.spec=spec
        self.mapping={i.symbol:i for i in spec.instruments}
        self.rows={s:[] for s in self.mapping}
        self.events={s:[] for s in self.mapping}
        decision=datetime.combine(cutoff,CLOSE_READY,CN_TZ)
        known=spec.known_at or decision
        ids=tuple(i.instrument_id for i in spec.instruments)
        by_id={i.instrument_id:i.symbol for i in spec.instruments}
        start=(cutoff-timedelta(days=9000)).replace(day=1)
        query=BarQuery(instrument_ids=ids,timeframe="1d",start=datetime.combine(start,time.min,CN_TZ),
                       end=datetime.combine(cutoff+timedelta(days=1),time.min,CN_TZ),as_of=known,price_basis="raw")
        for b in reader.iter_bars(query):
            if b.trading_date>cutoff or b.bar_end>decision or b.quote_currency!="CNY" or b.quantity_unit!="share":
                raise JobError("DATA_CONFLICT","快照日线单位、日期或收盘时间与三理论口径不符")
            self.rows[by_id[b.instrument_id]].append({"date":b.trading_date,**{f"raw_{k}":float(getattr(b,k)) for k in ("open","high","low","close","volume")}})
        if spec.price_basis!="raw":
            groups={s:[] for s in self.mapping}
            for f in reader.factors(HistoryQuery(instrument_ids=ids,effective_at=decision,as_of=known)):
                groups[by_id[f.instrument_id]].append(f)
            for symbol,fs in groups.items():
                fs.sort(key=lambda x:x.effective_at)
                if not fs:
                    continue
                if len({(x.definition_id,x.baseline_id,x.factor_kind) for x in fs})!=1:
                    raise JobError("DATA_CONFLICT","复权因子定义或基准不一致")
                previous=None
                with localcontext(Context(prec=96)):
                    for x in fs:
                        day=x.effective_at.astimezone(CN_TZ).date()
                        if x.effective_at.astimezone(CN_TZ).time()!=time.min:
                            raise JobError("DATA_CONFLICT","日线复权事件不是日界生效")
                        value=x.value
                        ratio=value if x.factor_kind=="event_ratio" or previous is None else value/previous
                        self.events[symbol].append({"trade_date":day,"ex_factor":float(ratio)})
                        previous=value

    def resolve_asset_type(self,symbol):
        return self.mapping[symbol].asset

    def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
        if len(symbols)!=1:
            raise ValueError("三理论适配器只接受单标的计算")
        return pl.DataFrame([b for b in self.rows[symbols[0]] if start<=b["date"]<=end],
                            schema={"date":pl.Date,**{f"raw_{k}":pl.Float64 for k in ("open","high","low","close","volume")}})

    def get_theory_factor_events(self,symbol,end,asset):
        return pl.DataFrame([f for f in self.events[symbol] if f["trade_date"]<=end],
                            schema={"trade_date":pl.Date,"ex_factor":pl.Float64})


def execute_theory_scan(store,locked,directory,observer):
    import json
    from app.services.three_theories import analyze_three_theories,theory_response_section
    from .artifacts import publish_document
    spec=locked.request.theory
    if algorithm_digest()!=locked.theory_code_sha256:
        raise JobError("DATA_CONFLICT","三理论计算版本已改变，请重新建立任务")
    directory.mkdir(parents=True,exist_ok=True)
    (directory/"evidence").mkdir(exist_ok=True)
    files=[]
    def write(path,value):
        data=json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))
        if len(data.encode())>4*1024**2:
            raise JobError("RESOURCE_LIMIT","三理论单项证据超过大小限制")
        target=directory/path
        atomic_write_text(target,data,durable=True)
        raw=data.encode()
        files.append(ArchiveFile(path=path,sha256=sha256(raw).hexdigest(),size_bytes=len(raw)))
    count=0
    rows=[]
    total=len(spec.instruments)*len(spec.cutoffs)*len(spec.periods)
    with PortableSnapshotReader(store.path("inputs/"+locked.request.snapshot),snapshot_id=locked.snapshot_id) as reader:
        selected=[d for d in reader.datasets if d.contents.record_type=="bar" and d.contents.price_basis=="raw"
                  or spec.price_basis!="raw" and d.contents.record_type=="adjustment_factor"]
        if not any(d.contents.record_type=="bar" for d in selected) or spec.price_basis!="raw" and not any(d.contents.record_type=="adjustment_factor" for d in selected):
            raise JobError("DATA_COVERAGE_INSUFFICIENT","快照缺少原始行情或复权因子")
        if spec.knowledge=="historical_versions" and any(d.contents.knowledge_basis!="historical_versions" for d in selected):
            raise JobError("DATA_CONFLICT","快照不具备历史可知版本，必须使用明确的回溯重建模式")
        for cutoff in spec.cutoffs:
            if observer.cancelled(): raise JobError("CANCELLED","三理论研究已取消")
            repo=SnapshotTheoryRepo(reader,spec,cutoff)
            for instrument in spec.instruments:
                for period in spec.periods:
                    observer.progress(count,total,"theory_scan")
                    payload=analyze_three_theories(repo,instrument.symbol,period,datetime.combine(cutoff,CLOSE_READY,CN_TZ),cutoff,
                                                  bi_standard=spec.bi_standard,price_basis=spec.price_basis)
                    path=f"evidence/{count:06d}.json"
                    write(path,payload)
                    summary=theory_response_section(payload,"summary")
                    rows.append({"symbol":instrument.symbol,"instrument_id":instrument.instrument_id,"cutoff":cutoff.isoformat(),
                                 "period":period,"latest_bar":payload["latest_bar"],"coverage":payload["daily_coverage"]["status"],
                                 "overview":summary["overview"],"evidence":path,"sha256":files[-1].sha256})
                    count+=1
        reader.verify()
    if observer.cancelled(): raise JobError("CANCELLED","三理论研究已取消")
    write("summary.json",{"kind":"theory_scan","knowledge":spec.knowledge,"known_at":spec.known_at.isoformat() if spec.known_at else None,
                          "snapshot_id":locked.snapshot_id,"observations":count,"rows":rows})
    contents=TheoryScanContents(snapshot_id=locked.snapshot_id,bundle_id=locked.bundle_id,algorithm_sha256=locked.theory_code_sha256,
                                 request=spec,files=tuple(sorted(files,key=lambda f:f.path)),observations=count)
    manifest=TheoryScanArchive(archive_id=fingerprint(contents),contents=contents)
    publish_document(store,directory/"manifest.json",manifest,observer)

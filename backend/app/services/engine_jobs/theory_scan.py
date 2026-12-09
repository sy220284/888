"""Native, immutable-snapshot theory research, using the interactive calculation service."""
from datetime import datetime, time, timedelta
from decimal import Context, localcontext
from hashlib import sha256
from types import SimpleNamespace

import polars as pl
from tivelo_backtest.snapshot import PortableSnapshotReader
from tivelo_contracts.artifacts import ArchiveFile
from tivelo_contracts.base import fingerprint
from tivelo_contracts.data import BarQuery, HistoryQuery

from app.market_time import CN_TZ
from app.services.theory_admission import analysis_is_evaluable
from app.services.fs_utils import atomic_write_text
from app.services.theory_fingerprint import algorithm_digest
from app.services.today_research import CLOSE_READY, calendar_days

from .storage import JobError
from .theory_scan_models import (
    STRATEGY_EVIDENCE_VERSION,
    TheoryScanArchive,
    TheoryScanContents,
    TheoryScanFailure,
)


def validate_theory_identity(reader, spec, cutoff):
    decision = datetime.combine(cutoff, CLOSE_READY, CN_TZ)
    query = HistoryQuery(
        instrument_ids=tuple(item.instrument_id for item in spec.instruments),
        effective_at=decision, as_of=spec.known_at or decision,
    )
    venues = {"XSHG": "SH", "XSHE": "SZ", "XBSE": "BJ"}
    assets = {"equity": "stock", "fund": "etf", "index": "index"}
    identities = {record.instrument_id: record for record in reader.instruments(query)}
    if len(identities) != len(spec.instruments):
        raise JobError("DATA_COVERAGE_INSUFFICIENT", f"{cutoff} 缺少可知的快照证券身份")
    for item in spec.instruments:
        record = identities.get(item.instrument_id)
        suffix = venues.get(record.venue_id) if record else None
        displayed = record.display_symbol.upper() if record else ""
        authoritative = f"{displayed}.{suffix}" if suffix and displayed.isascii() and displayed.isdigit() else displayed
        if (not record or not suffix or authoritative != item.symbol or not authoritative.endswith(f".{suffix}")
                or assets.get(record.asset_class) != item.asset or record.quote_currency != "CNY"
                or record.market_id != "cn.equity" or record.timezone != "Asia/Shanghai"
                or record.calendar_id != f"cn.equity.{record.venue_id.lower()}.regular-auction"):
            raise JobError("DATA_CONFLICT", f"{cutoff} 快照证券 {item.instrument_id} 的代码、市场、资产类型或交易日历与请求不一致")
    return identities


class SnapshotTheoryRepo:
    """One bulk snapshot read per cutoff; retain raw facts and explicit gaps."""
    def __init__(self, reader, spec, cutoff):
        identities = validate_theory_identity(reader, spec, cutoff)
        self.spec=spec
        self.mapping={i.symbol:i for i in spec.instruments}
        self.rows={s:[] for s in self.mapping}
        self.events={s:[] for s in self.mapping}
        self.proof={s:[] for s in self.mapping}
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
        for symbol,rows in self.rows.items():
            venue=identities[self.mapping[symbol].instrument_id].venue_id
            dates={r["date"] for r in rows}
            for year in range(min(dates | {cutoff}).year, cutoff.year+1):
                calendar={d.trading_date:d for d in calendar_days(venue,year)}
                relevant=[d for d in dates if d.year==year] + ([cutoff] if cutoff.year==year else [])
                if not calendar or any(d not in calendar or calendar[d].available_at > decision for d in relevant):
                    self.proof[symbol].append("calendar_unverified")
                if any(d in calendar and calendar[d].available_at <= decision and not calendar[d].is_open
                       for d in dates if d.year==year):
                    self.proof[symbol].append("bar_on_calendar_closed_day")
            if not rows:
                self.proof[symbol].append("no_bars")
        if spec.price_basis!="raw":
            historical = HistoryQuery(instrument_ids=ids,effective_at=decision,as_of=known)
            action_days={s:set() for s in self.mapping}
            for action in reader.actions(historical):
                action_days[by_id[action.instrument_id]].add(action.effective_at.astimezone(CN_TZ).date())
            groups={s:[] for s in self.mapping}
            for f in reader.factors(HistoryQuery(instrument_ids=ids,effective_at=decision,as_of=known)):
                groups[by_id[f.instrument_id]].append(f)
            for symbol,fs in groups.items():
                fs.sort(key=lambda x:x.effective_at)
                instrument_id=self.mapping[symbol].instrument_id
                trade_dates=[row["date"] for row in self.rows[symbol]]
                if not trade_dates:
                    continue
                first=min(trade_dates)
                def covers(kind):
                    return any(
                        d.contents.record_type==kind and d.contents.knowledge_basis=="historical_versions"
                        and d.contents.coverage.status in ("complete","empty")
                        and (d.contents.coverage.status=="complete" or all(x.reason=="no_events" for x in d.contents.coverage.issues))
                        and d.contents.scope is not None and instrument_id in d.contents.scope.instrument_ids
                        and d.contents.scope.start<=datetime.combine(first,time.min,CN_TZ)
                        and d.contents.scope.end>decision for d in reader.datasets)
                factor_days={x.effective_at.astimezone(CN_TZ).date() for x in fs}
                if not covers("adjustment_factor") or not covers("corporate_action") or (
                    {day for day in action_days[symbol] if first <= day <= cutoff} - factor_days
                ) or (fs and fs[0].factor_kind=="cumulative_forward" and min(factor_days)>first):
                    self.proof[symbol].append("factor_coverage_unverified")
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
        return pl.DataFrame([{"symbol":symbol,**b} for symbol in symbols for b in self.rows[symbol] if start<=b["date"]<=end],
                            schema={"symbol":pl.String,"date":pl.Date,**{f"raw_{k}":pl.Float64 for k in ("open","high","low","close","volume")}})

    def get_theory_factor_events(self,symbol,end,asset):
        return self.get_theory_factor_events_batch([symbol],end,asset).drop("symbol")

    def get_theory_factor_events_batch(self,symbols,end,asset):
        return pl.DataFrame([{"symbol":symbol,**f} for symbol in symbols for f in self.events[symbol] if f["trade_date"]<=end],
                            schema={"symbol":pl.String,"trade_date":pl.Date,"ex_factor":pl.Float64})


def execute_theory_scan(store,locked,directory,observer):
    import json

    from app.indicators.elliott_lifecycle import observe_wave_lifecycle
    from app.services.fs_utils import atomic_write_parquet
    from app.services.theory_batch import analyze_market
    from app.services.three_theories import theory_response_section

    from .artifacts import publish_document
    from .theory_index import INDEX_PATH, INDEX_VERSION, index_frame, structure_row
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
    index_rows=[]
    scan_errors=[]
    failures=[]
    eligible=[]
    wave_history={}
    total=len(spec.instruments)*len(spec.cutoffs)*len(spec.periods)
    with PortableSnapshotReader(store.path("inputs/"+locked.request.snapshot),snapshot_id=locked.snapshot_id) as reader:
        selected=[d for d in reader.datasets if (d.contents.record_type=="bar" and d.contents.price_basis=="raw")
                  or (spec.price_basis!="raw" and d.contents.record_type=="adjustment_factor")]
        if not any(d.contents.record_type=="bar" for d in selected) or (spec.price_basis!="raw" and not any(d.contents.record_type=="adjustment_factor" for d in selected)):
            raise JobError("DATA_COVERAGE_INSUFFICIENT","快照缺少原始行情或复权因子")
        identity_datasets = [d for d in reader.datasets if d.contents.record_type == "instrument"]
        if not identity_datasets:
            raise JobError("DATA_COVERAGE_INSUFFICIENT", "快照缺少证券身份档案")
        if spec.knowledge=="historical_versions" and any(d.contents.knowledge_basis!="historical_versions" for d in [*selected, *identity_datasets]):
            raise JobError("DATA_CONFLICT","快照不具备历史可知版本，必须使用明确的回溯重建模式")
        for cutoff in spec.cutoffs:
            if observer.cancelled(): raise JobError("CANCELLED","三理论研究已取消")
            repo=SnapshotTheoryRepo(reader,spec,cutoff)
            repo.store=SimpleNamespace(data_dir=store.data_dir)
            mapping={instrument.symbol:instrument for instrument in spec.instruments}
            cutoff_records=[]
            yielded=set()
            def record_failure(record):
                cutoff_records.append(record)
            for symbol,period,payload in analyze_market(repo,tuple(mapping),spec.periods,
                    datetime.combine(cutoff,CLOSE_READY,CN_TZ),cutoff,
                    bi_standard=spec.bi_standard,price_basis=spec.price_basis,cancelled=observer.cancelled,
                    on_error_record=record_failure, wave_observations=True):
                yielded.add((symbol,period))
                instrument=mapping[symbol]
                if observer.cancelled(): raise JobError("CANCELLED","三理论研究已取消")
                observer.progress(count,total,"theory_scan")
                reasons=set(repo.proof[instrument.symbol])
                if not analysis_is_evaluable(payload):
                    reasons.add("analysis_not_evaluable")
                coverage=payload["daily_coverage"]
                if coverage["calendar_prefix_unverified"] or coverage["calendar_tail_unverified"] or coverage["status"]=="unverified":
                    reasons.add("calendar_coverage_unverified")
                if coverage["quarantined_closed_day_count"]:
                    reasons.add("bar_on_calendar_closed_day")
                if spec.knowledge!="historical_versions":
                    reasons.add("latest_reconstruction")
                if not reasons:
                    eligible.append(count)
                payload["strategy_input_evidence"]={"eligible":not reasons,"reasons":sorted(reasons)}
                history_key=(instrument.instrument_id,period)
                observations = payload.pop("_wave_observations", ())
                wave = observe_wave_lifecycle(payload, wave_history.get(history_key), observation_bars=observations)
                wave_history[history_key] = wave
                payload["elliott_lifecycle"] = {k: v for k, v in wave.items()
                                                  if k not in ("tracking", "last_bar", "observation_prices")}
                path=f"evidence/{count:06d}.json"
                write(path,payload)
                summary=theory_response_section(payload,"summary")
                indexed=structure_row(payload,instrument,cutoff,period,summary["overview"],path,files[-1].sha256)
                index_rows.append(indexed)
                rows.append({"symbol":instrument.symbol,"instrument_id":instrument.instrument_id,"asset":instrument.asset,
                             "cutoff":cutoff.isoformat(),
                             "period":period,"latest_bar":payload["latest_bar"],"coverage":payload["daily_coverage"]["status"],
                             "overview":summary["overview"],"directions":{name:indexed[name+"_direction"] for name in ("chan","elliott","gann")},
                             "evidence":path,"sha256":files[-1].sha256,"strategy_evidence_eligible":not reasons,
                             "wave_lifecycle":{"main":next((r["scenario_id"] for r in wave["scenarios"] if r["role"]=="main"),None),
                                               "alternatives":sum(r["role"]=="alternative" for r in wave["scenarios"]),
                                               "target_events": {status: sum(e["status"] == status for e in wave["target_events"])
                                                                 for status in ("target_touched", "same_bar_order_unknown")},
                                               "events":{status:sum(e["status"]==status for e in wave["events"])
                                                         for status in sorted({e["status"] for e in wave["events"]})}}})
                count+=1
            # Every requested cell must be accounted for: either it yielded
            # an observation above, or a recorded per-symbol failure explains
            # its absence. An unexplained gap means the batch dropped work
            # silently and the scan must fail rather than publish around it.
            records_by_cell={(record.symbol, record.period):record for record in cutoff_records}
            for instrument in spec.instruments:
                for period in spec.periods:
                    if (instrument.symbol,period) in yielded:
                        continue
                    record=(records_by_cell.get((instrument.symbol, period))
                            or records_by_cell.get((instrument.symbol, None)))
                    if record is None:
                        raise JobError("DATA_CONFLICT",
                            f"{cutoff} {instrument.symbol} {period} 未产出结果且无失败记录")
                    scan_errors.append({**record.as_dict(), "cutoff": cutoff.isoformat(), "period": period})
                    failures.append(TheoryScanFailure(
                        instrument_id=instrument.instrument_id,cutoff=cutoff,period=period,
                        kind=record.kind,error=record.message))
        reader.verify()
    if observer.cancelled(): raise JobError("CANCELLED","三理论研究已取消")
    atomic_write_parquet(index_frame(index_rows),directory/INDEX_PATH)
    index_raw=(directory/INDEX_PATH).read_bytes()
    if len(index_raw)>4*1024**2:
        raise JobError("RESOURCE_LIMIT","三理论结构索引超过大小限制")
    files.append(ArchiveFile(path=INDEX_PATH,sha256=sha256(index_raw).hexdigest(),size_bytes=len(index_raw),row_count=count))
    write("summary.json",{"kind":"theory_scan","index_version":INDEX_VERSION,"knowledge":spec.knowledge,"known_at":spec.known_at.isoformat() if spec.known_at else None,
                          "snapshot_id":locked.snapshot_id,"observations":count,"rows":rows,"errors":scan_errors,
                          "strategy_evidence_version":STRATEGY_EVIDENCE_VERSION})
    contents=TheoryScanContents(snapshot_id=locked.snapshot_id,bundle_id=locked.bundle_id,algorithm_sha256=locked.theory_code_sha256,
                                 request=spec,files=tuple(sorted(files,key=lambda f:f.path)),observations=count,index_version=INDEX_VERSION,
                                 strategy_eligible_rows=tuple(eligible),strategy_evidence_version=STRATEGY_EVIDENCE_VERSION,
                                 errors=tuple(failures))
    manifest=TheoryScanArchive(archive_id=fingerprint(contents),contents=contents)
    publish_document(store,directory/"manifest.json",manifest,observer)

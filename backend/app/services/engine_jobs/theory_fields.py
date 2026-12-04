"""Publish selected directional hypotheses from immutable theory scans to DataEngine.

The source records are derived from historical-version input, with modeled
closed-session observation time, actual ingestion time, and explicit expiry.
Missing evidence stays null; this is a formula operand, not a trade order.
"""
from datetime import date, datetime, time, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Literal

from tivelo_contracts.base import Contract, fingerprint
from tivelo_contracts.extension_fields import (ExtensionField, ExtensionValue, THEORY_CLOSE_BASIS,
    THEORY_FIELD_READY, theory_field_policy)
from tivelo_contracts.providers import SyncRequest
from tivelo_data import DataEngine
from tivelo_data.jsonl import JSONLinesProvider
from tivelo_data.providers import FixedSourceResolver
from app.market_time import CN_TZ
from .artifacts import read_document, read_published_report
from .storage import JobError
from .theory_scan_models import STRATEGY_EVIDENCE_VERSION, TheoryScanArchive
from .theory_index import direction_value, read_index
import polars as pl


def next_trading_day(day: date) -> date | None:
    """Next CN-equity trading day after ``day`` from the installed calendar presets.

    Expiry must follow the trading calendar, never natural days: a Friday
    field fills at Monday's open, so a natural next-midnight expiry lapses
    before its own fill. When no preset covers the target year, fall back to
    skipping weekends only (documented degradation, still past Monday open).
    """
    try:
        from app.services.today_research import calendar_days
    except Exception:
        calendar_days = None
    for offset in range(1, 32):
        target = day + timedelta(days=offset)
        days = calendar_days("XSHG", target.year) if calendar_days is not None else ()
        if days:
            entry = days[(target - date(target.year, 1, 1)).days]
            if entry.is_open:
                return target
        elif target.weekday() < 5:
            return target
    return None


def field_valid_until(cutoff: date) -> datetime:
    """The field stays valid through the whole next trading day.

    ``fill_at`` is next-open, so expiry is the midnight ending the next
    trading day: strictly after that day's open and close, for Fridays and
    holiday eves alike.
    """
    following = next_trading_day(cutoff)
    if following is None:
        raise JobError("DATA_COVERAGE_INSUFFICIENT", "交易日历未覆盖截面后的下一交易日，无法确定字段有效期")
    return datetime.combine(following + timedelta(days=1), time.min, CN_TZ)


class TheoryFieldRequest(Contract):
    period: Literal["day","week","month"]
    theory: Literal["chan","elliott","gann"]
    asset: Literal["stock","etf","index"] = "stock"


def publish_theory_field(store, job_id, node_id, request):
    if request.asset == "index":
        raise JobError("UNSUPPORTED_ASSET","指数可用于研究筛选，不能发布为日线策略字段")
    report = read_published_report(store,job_id,node_id,indexed_only=True)
    if report.execution.kind != "theory_scan":
        raise JobError("DATA_CONFLICT","仅三理论研究制品可以发布方向字段")
    root = report.execution.path
    archive = TheoryScanArchive.model_validate_json(read_document(store.path(root,"manifest.json")))
    if archive.archive_id != report.execution.identity:
        raise JobError("ARTIFACT_CORRUPT","三理论归档摘要已改变")
    spec = archive.contents.request
    if spec.knowledge != "historical_versions":
        raise JobError("DATA_CONFLICT","当前档案回溯结果不能作为历史可知策略字段")
    if (archive.contents.strategy_eligible_rows is None
            or archive.contents.strategy_evidence_version != STRATEGY_EVIDENCE_VERSION):
        raise JobError("DATA_COVERAGE_INSUFFICIENT","旧制品未使用当前时点证据规则，请重新运行三理论研究")
    eligible=set(archive.contents.strategy_eligible_rows)
    if request.period not in spec.periods:
        raise ValueError("该研究未计算所选周期")
    instruments = tuple(i for i in spec.instruments if i.asset == request.asset)
    if not instruments:
        raise ValueError("该研究未包含所选资产类型")
    field = ExtensionField(table_id="theory_scan",table_version=archive.contents.algorithm_sha256,
        field_id=f"{request.period}_{request.theory}_selected_direction",
        field_version=archive.archive_id,value_type="int",unit="direction",granularity="instrument",
        time_basis=THEORY_CLOSE_BASIS)
    digest = fingerprint(field)
    dataset_id = f"theory.{archive.archive_id}.{request.asset}.{field.field_id}"
    source_id = f"theory.derived.{archive.archive_id}"
    spec_request = SyncRequest(dataset_id=dataset_id,record_type="extension_value",market_id="cn.equity",
        asset_class={"stock":"equity","etf":"fund","index":"index"}[request.asset],
        instrument_ids=tuple(sorted(i.instrument_id for i in instruments)),extension_field=field,
        start=datetime.combine(spec.cutoffs[0],time.min,CN_TZ),
        end=datetime.combine(spec.cutoffs[-1]+timedelta(days=1),time.min,CN_TZ))
    state=store.get(job_id)
    finished=datetime.fromisoformat(state["nodes"][node_id+".execute"]["attempts"][-1]["finished_at"])
    records=[]
    nonnull=0
    withheld=0
    frame=read_index(store,root,archive).with_row_index("sequence").filter(
        (pl.col("asset")==request.asset)&(pl.col("period")==request.period))
    observations=frame.select("instrument_id","cutoff",request.theory+"_direction","evidence_sha256","sequence").iter_rows()
    for instrument_id,cutoff,value,revision,sequence in observations:
        if sequence not in eligible:
            withheld+=1
            value=None
        observed=datetime.combine(cutoff,THEORY_FIELD_READY,CN_TZ)
        expires=field_valid_until(cutoff)
        nonnull+=int(value is not None)
        records.append(ExtensionValue(field_sha256=digest,instrument_id=instrument_id,
            effective_at=observed,available_at=observed,valid_until=expires,
            ingested_at=max(finished,observed),revision_id=revision,source_id=source_id,int_value=value))
    if withheld==len(records):
        raise JobError("DATA_COVERAGE_INSUFFICIENT","没有可发布的已核验策略截面")
    with TemporaryDirectory(prefix="theory-field-") as tmp:
        path=Path(tmp)/"observations.jsonl"
        path.write_text("".join(v.model_dump_json()+"\n" for v in records),encoding="utf-8")
        provider=JSONLinesProvider(path,spec_request,source_id=source_id,
            knowledge_basis="historical_versions",bar_convention_id=None)
        data=DataEngine(store.path("data"),FixedSourceResolver(provider,provider.configuration_digest))
        try:
            candidate=data.sync(data.plan_sync(spec_request))
            published=data.publish(candidate)
        finally:
            provider.close()
    return {"dataset":{"dataset_id":dataset_id,"version_id":published.version_id},
            "field_reference":{"dataset_id":dataset_id,"field_sha256":digest},
            "formula_operand":{"dataset_id":dataset_id,"field_sha256":digest,
                               "alias":f"ext_{field.field_id}","value_type":"int"},
            "observations":len(records),"non_null":nonnull,"withheld":withheld,
            "execution_policy":theory_field_policy(field),
            "availability":"15:35 Asia/Shanghai; valid through the next trading day",
            "scope":"historical_input_derived_hypothesis_not_trade_order",
            "archive_id":archive.archive_id}

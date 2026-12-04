"""Publish selected directional hypotheses from immutable theory scans to DataEngine.

The source records are derived from historical-version input, with modeled
closed-session observation time, actual ingestion time, and explicit expiry.
Missing evidence stays null; this is a formula operand, not a trade order.
"""
import json
from datetime import datetime, time, timedelta
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Literal

from tivelo_contracts.base import Contract, fingerprint
from tivelo_contracts.extension_fields import ExtensionField, ExtensionValue
from tivelo_contracts.providers import SyncRequest
from tivelo_data import DataEngine
from tivelo_data.jsonl import JSONLinesProvider
from tivelo_data.providers import FixedSourceResolver
from app.market_time import CN_TZ
from app.services.today_research import CLOSE_READY
from .artifacts import read_document, read_published_report
from .storage import JobError
from .theory_scan_models import TheoryScanArchive
from .theory_index import direction_value, read_index
import polars as pl


class TheoryFieldRequest(Contract):
    period: Literal["day","week","month"]
    theory: Literal["chan","elliott","gann"]
    asset: Literal["stock","etf","index"] = "stock"


def publish_theory_field(store, job_id, node_id, request):
    report = read_published_report(store,job_id,node_id)
    if report.execution.kind != "theory_scan":
        raise JobError("DATA_CONFLICT","仅三理论研究制品可以发布方向字段")
    root = report.execution.path
    archive = TheoryScanArchive.model_validate_json(read_document(store.path(root,"manifest.json")))
    if archive.archive_id != report.execution.identity:
        raise JobError("ARTIFACT_CORRUPT","三理论归档摘要已改变")
    spec = archive.contents.request
    if spec.knowledge != "historical_versions":
        raise JobError("DATA_CONFLICT","当前档案回溯结果不能作为历史可知策略字段")
    if request.period not in spec.periods:
        raise ValueError("该研究未计算所选周期")
    instruments = tuple(i for i in spec.instruments if i.asset == request.asset)
    if not instruments:
        raise ValueError("该研究未包含所选资产类型")
    field = ExtensionField(table_id="theory_scan",table_version=archive.contents.algorithm_sha256,
        field_id=f"{request.period}_{request.theory}_selected_direction",
        field_version=archive.archive_id,value_type="int",unit="direction",granularity="instrument",
        time_basis="derived_at_closed_observation")
    digest = fingerprint(field)
    dataset_id = f"theory.{archive.archive_id}.{request.asset}.{field.field_id}"
    source_id = f"theory.derived.{archive.archive_id}"
    spec_request = SyncRequest(dataset_id=dataset_id,record_type="extension_value",market_id="cn.equity",
        asset_class={"stock":"equity","etf":"fund","index":"index"}[request.asset],
        instrument_ids=tuple(sorted(i.instrument_id for i in instruments)),extension_field=field,
        start=datetime.combine(spec.cutoffs[0],time.min,CN_TZ),
        end=datetime.combine(spec.cutoffs[-1]+timedelta(days=1),time.min,CN_TZ))
    declarations = {f.path:f for f in archive.contents.files}
    state=store.get(job_id)
    finished=datetime.fromisoformat(state["nodes"][node_id+".execute"]["attempts"][-1]["finished_at"])
    records=[]
    nonnull=0
    if archive.contents.index_version:
        frame=read_index(store,root,archive).filter(
            (pl.col("asset")==request.asset)&(pl.col("period")==request.period))
        observations=frame.select("instrument_id","cutoff",request.theory+"_direction","evidence_sha256").iter_rows()
    else:
        # Immutable v1 archives remain publishable; they predate the index.
        def legacy_observations():
            idx=0
            for cutoff in spec.cutoffs:
                for item in spec.instruments:
                    for period in spec.periods:
                        path=f"evidence/{idx:06d}.json"
                        idx+=1
                        if item.asset != request.asset or period != request.period:
                            continue
                        raw=read_document(store.path(root,path),4*1024**2)
                        if sha256(raw).hexdigest()!=declarations[path].sha256:
                            raise JobError("ARTIFACT_CORRUPT","三理论证据摘要已改变")
                        payload=json.loads(raw)
                        if (payload.get("symbol"),payload.get("period"),payload.get("cutoff")) != (item.symbol,period,cutoff.isoformat()):
                            raise JobError("DATA_CONFLICT","三理论证据坐标与归档不符")
                        yield item.instrument_id,cutoff,direction_value(payload,request.theory,cutoff),declarations[path].sha256
        observations=legacy_observations()
    for instrument_id,cutoff,value,revision in observations:
        observed=datetime.combine(cutoff,CLOSE_READY,CN_TZ)
        expires=datetime.combine(cutoff+timedelta(days=1),time.min,CN_TZ)
        nonnull+=int(value is not None)
        records.append(ExtensionValue(field_sha256=digest,instrument_id=instrument_id,
            effective_at=observed,available_at=observed,valid_until=expires,
            ingested_at=max(finished,observed),revision_id=revision,source_id=source_id,int_value=value))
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
            "observations":len(records),"non_null":nonnull,
            "availability":"15:35 Asia/Shanghai; next local midnight expiry",
            "scope":"historical_input_derived_hypothesis_not_trade_order",
            "archive_id":archive.archive_id}

"""Lightweight immutable request and artifact contracts for theory scans."""
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator
from tivelo_contracts.artifacts import ArchiveFile
from tivelo_contracts.base import CalendarDate, Contract, Digest, Key, UTCDateTime, fingerprint

STRATEGY_EVIDENCE_VERSION = "theory-point-in-time-v4"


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
        from app.market_time import CN_TZ
        from app.services.today_research import CLOSE_READY
        if self.knowledge == "latest_reconstruction":
            if self.known_at is None or self.known_at < datetime.combine(self.cutoffs[-1], CLOSE_READY, CN_TZ):
                raise ValueError("回溯重建必须指定不早于末截面收盘的档案可知时间")
        elif self.known_at is not None:
            raise ValueError("历史版本模式固定使用每个截面的收盘可知时间")
        return self


class TheoryScanFailure(Contract):
    """One requested cell that produced no observation because its symbol's
    analysis failed; the failure itself is disclosed, never silently dropped."""
    instrument_id: Key
    cutoff: CalendarDate
    period: Literal["day","week","month"]
    kind: str
    error: str


class TheoryScanContents(Contract):
    snapshot_id: Digest
    bundle_id: Digest
    algorithm_sha256: Digest
    request: TheoryScan
    files: tuple[ArchiveFile,...]
    observations: int
    index_version: Literal["theory-structures-v1"] | None = Field(default=None,exclude_if=lambda v:v is None)

    strategy_eligible_rows: tuple[int,...] | None = Field(default=None,exclude_if=lambda v:v is None)
    strategy_evidence_version: Literal["theory-point-in-time-v2","theory-point-in-time-v3","theory-point-in-time-v4"] | None = Field(
        default=None, exclude_if=lambda v:v is None
    )
    # Cells lost to recorded per-symbol failures. A scan may publish partial
    # results only when every missing cell is explained by one of these
    # records; unexplained gaps still fail completeness.
    errors: tuple[TheoryScanFailure,...] = Field(default=(),exclude_if=lambda v:not v)

    @model_validator(mode="after")
    def complete(self) -> Self:
        total=len(self.request.instruments)*len(self.request.cutoffs)*len(self.request.periods)
        if self.strategy_evidence_version is not None and self.strategy_eligible_rows is None:
            raise ValueError("策略证据版本需要封存资格行")
        if self.strategy_eligible_rows is not None and (not self.index_version or
                tuple(sorted(set(self.strategy_eligible_rows))) != self.strategy_eligible_rows or
                any(i < 0 or i >= self.observations for i in self.strategy_eligible_rows)):
            raise ValueError("策略证据行号无效")
        instrument_ids={i.instrument_id for i in self.request.instruments}
        failed={(e.instrument_id,e.cutoff,e.period) for e in self.errors}
        if len(failed) != len(self.errors) or any(
                e.instrument_id not in instrument_ids or e.cutoff not in self.request.cutoffs
                or e.period not in self.request.periods for e in self.errors):
            raise ValueError("三理论失败截面记录无效")
        if self.observations + len(self.errors) != total:
            raise ValueError("三理论制品不完整")
        expected={"summary.json",*(f"evidence/{i:06d}.json" for i in range(self.observations))}
        if self.index_version:
            expected.add("structures.parquet")
            if not any(f.path=="structures.parquet" and f.row_count==self.observations for f in self.files):
                raise ValueError("三理论结构索引行数不完整")
        if {f.path for f in self.files} != expected or len(self.files)!=len(expected):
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

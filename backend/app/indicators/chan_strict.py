"""Adapter for the upstream confirmed-movement contract (lessons 37 and 61)."""

from datetime import UTC
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.indicators.chan_center_exit import center_transitions, observe_center_exits
from app.indicators.chan_genealogy import point_genealogy
from app.indicators.chan_macd_evidence import (
    SCOPE,
    MacdEvidence,
    consolidation_macd,
    macd_scan_payload,
    nested_macd,
    scan_macd,
)
from chan import (
    ConfirmedMove,
    analyze_point_chain,
    classify_bc_turn,
    confirm_level_up,
    guaranteed_rebound_gap,
    osc_strength,
    oscillation_monitor,
    scan_first_points,
    scan_strict_divergence,
    strict_completion_cascade,
    strict_nested_chain,
    track_center_lineage,
    track_rounds,
    track_zhongyin,
    travel_force,
    zhongyin_health,
    zn_next_estimate,
)

Level = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[\w-]+$")]
Price = Annotated[float, Field(gt=0, le=1e9, allow_inf_nan=False)]


class Movement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    move_id: str = Field(min_length=1, max_length=160)
    direction: Literal["up", "down"]
    start_dt: AwareDatetime
    end_dt: AwareDatetime
    start_price: Price
    end_price: Price
    low: Price
    high: Price
    confirmed_dt: AwareDatetime

    @model_validator(mode="after")
    def validate_structure(self):
        if not self.start_dt < self.end_dt <= self.confirmed_dt:
            raise ValueError("走势结束和确认时点顺序无效")
        if not self.low <= min(self.start_price, self.end_price) <= max(self.start_price, self.end_price) <= self.high:
            raise ValueError("走势区间须覆盖起止价格")
        return self

    def as_unit(self, level: str) -> ConfirmedMove:
        payload = self.model_dump()
        for key in ("start_dt", "end_dt", "confirmed_dt"):
            payload[key] = payload[key].astimezone(UTC)
        return ConfirmedMove(level=level, **payload)


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Level
    units: list[Movement] = Field(min_length=1, max_length=160)


class EvidenceBar(BaseModel):
    """Observed OHLCV on the same price and time coordinates as the movements."""
    model_config = ConfigDict(extra="forbid")

    dt: AwareDatetime
    closed_dt: AwareDatetime
    available_dt: AwareDatetime
    open: Price
    high: Price
    low: Price
    close: Price
    volume: Annotated[float, Field(ge=0, allow_inf_nan=False)]

    @model_validator(mode="after")
    def validate_observation(self):
        if not self.dt <= self.closed_dt <= self.available_dt:
            raise ValueError("K线时间、收盘时间和可见时间顺序无效")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("K线区间须覆盖开收盘价格")
        return self

    def as_bar(self) -> dict:
        row = self.model_dump()
        for key in ("dt", "closed_dt", "available_dt"):
            row[key] = row[key].astimezone(UTC)
        return row


class StrictChanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")
    price_basis: Literal["raw", "qfq", "hfq"]
    source_version: str = Field(min_length=1, max_length=160)
    as_of: AwareDatetime
    trend_level: Level
    parent: Layer
    layers: list[Layer] = Field(default_factory=list, max_length=4)
    completion_layers: list[Layer] = Field(default_factory=list, max_length=4)
    force_method: Literal["structure_only", "travel", "macd_area"] = "structure_only"
    upper_level: Level | None = None
    bars: list[EvidenceBar] = Field(default_factory=list, max_length=20000)
    layer_bars: dict[Level, list[EvidenceBar]] = Field(default_factory=dict, max_length=4)
    zero_axis_ratio: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0.005


def analyze_strict_chan(request: StrictChanRequest) -> dict:
    """Use supplied confirmed movements without inferring their level from a K-line period."""
    layer_names = [request.trend_level, request.parent.level, *(layer.level for layer in request.layers)]
    if request.upper_level is not None and request.upper_level in layer_names:
        raise ValueError("升级级别须与当前级别链不同")
    if len(set(layer_names)) != len(layer_names):
        raise ValueError("趋势级别、父级单元和逐重下级证据须使用不同级别名")
    completion_names = [request.trend_level, request.parent.level, *(layer.level for layer in request.completion_layers)]
    if len(set(completion_names)) != len(completion_names):
        raise ValueError("完成级联须使用不同的逐层级别名")
    as_of = request.as_of.astimezone(UTC)
    units = [item.as_unit(request.parent.level) for item in request.parent.units]
    layers = [(layer.level, [item.as_unit(layer.level) for item in layer.units]) for layer in request.layers]
    completion_layers = [
        (layer.level, [item.as_unit(layer.level) for item in layer.units])
        for layer in request.completion_layers
    ]
    force = {"force_fn": lambda reference, leave: (travel_force(reference), travel_force(leave)),
             "force_method": "unit_travel"} if request.force_method == "travel" else {}
    bar_evidence = [bar.as_bar() for bar in request.bars]
    macd = None
    scope = "travel_proxy_research" if request.force_method == "travel" else "structure_only"
    if request.force_method == "macd_area":
        if set(request.layer_bars) - {name for name, _ in layers}:
            raise ValueError("逐级行情须对应已声明的次级走势")
        if any(len(rows) > 20_000 for rows in request.layer_bars.values()):
            raise ValueError("单级行情不得超过 20000 根")
        axes = {request.parent.level: bar_evidence,
                **{name: [bar.as_bar() for bar in rows] for name, rows in request.layer_bars.items()}}
        macd = MacdEvidence(axes, as_of, request.zero_axis_ratio)
        scan = scan_macd(units, as_of, request.trend_level, macd)
        scope = SCOPE
    else:
        scan = scan_strict_divergence(units, as_of, request.trend_level, **force)
    completed = confirm_level_up(units, as_of, request.trend_level)
    lineage = track_center_lineage(units, as_of, request.trend_level, request.upper_level)
    visible_units = [unit for unit in units if unit.confirmed_dt <= as_of]
    turns = []
    for point in scan.results:
        if point.status != "confirmed":
            continue
        center = max((snap for snap in lineage.centers
                      if snap.center_id == point.center_id and snap.confirmed_dt <= point.confirmed_dt),
                     key=lambda snap: snap.version, default=None)
        trend = "down" if point.kind == "buy1" else "up"
        pull = next((unit for unit in visible_units if unit.start_dt == point.dt), None)
        row = {"divergence_id": point.divergence_id, "kind": point.kind,
               "center_id": point.center_id, "status": "awaiting_pull", "result": None,
               "evidence_scope": scope,
               "guaranteed_gap": guaranteed_rebound_gap(center, point.price, trend) if center else None}
        if center is not None and pull is not None:
            row.update(status="classified", result=classify_bc_turn(center, pull, trend),
                       pull_id=pull.move_id, confirmed_dt=max(point.confirmed_dt, pull.confirmed_dt).isoformat())
        turns.append(row)
    point_chain = None
    first_scan = None
    rounds = None
    point_chain_input_status = "no_bars"
    known_coordinates = {bar["dt"] for bar in bar_evidence if bar["available_dt"] <= as_of}
    if macd and any(endpoint <= as_of and endpoint not in known_coordinates
                    for unit in visible_units for endpoint in (unit.start_dt, unit.end_dt)):
        point_chain_input_status = "missing_exact_endpoint"
    elif bar_evidence:
        point_chain_input_status = "available"
        first_scan = scan_first_points(units, bar_evidence, as_of, request.trend_level, request.zero_axis_ratio).to_dict()
        point_chain = analyze_point_chain(units, bar_evidence, as_of, request.trend_level, request.zero_axis_ratio).to_dict()
        rounds = track_rounds(units, bar_evidence, as_of, request.trend_level, request.zero_axis_ratio).to_dict()
    phase = None
    if completed:
        last = completed[-1]
        visible = [unit for unit in units if unit.confirmed_dt <= as_of and unit.start_dt >= last.end_dt]
        zhongyin = track_zhongyin(visible)
        phase = {"after_move_id": last.move_id, "state": zhongyin.to_dict(), "oscillation": None}
        if zhongyin.center is not None:
            # Only monitor units within the formed center's observed episode.
            formed = next(i for i, kind in zhongyin.events if kind == "center_formed")
            # Upstream center_formed uses the FIRST of the three constituent units.
            consumed = visible[formed:zhongyin.seg[1] + 1]
            report = oscillation_monitor(zhongyin.center, consumed)
            phase["health"] = zhongyin_health(list(last.centers), zhongyin.center)
            phase["oscillation"] = {**report.to_dict(), "strength": osc_strength(report),
                                    "next_range_estimate": zn_next_estimate(consumed) if zhongyin.stage != "ended" else None}
    return {
        "center_lineage": lineage.to_dict(),
        "center_transitions": center_transitions(lineage),
        "consolidation_macd": consolidation_macd(units, completed, macd) if macd else [],
        "center_exit_evidence": observe_center_exits(units, as_of, request.trend_level, lineage),
        "turns": turns, "first_scan": first_scan, "point_chain": point_chain, "rounds": rounds,
        "point_genealogy": point_genealogy(point_chain),
        "point_chain_input_status": point_chain_input_status,
        "zhongyin": phase,
        "symbol": request.symbol, "price_basis": request.price_basis,
        "source_version": request.source_version, "as_of": as_of,
        "evidence_source": "调用方提供的已确认走势类型", "force_method": request.force_method,
        "completed": [item.to_dict() for item in completed],
        "scan": macd_scan_payload(scan, units, macd) if macd else {**scan.to_dict(), "evidence_scope": scope},
        "completion_cascades": [
            strict_completion_cascade(item, units, completion_layers, as_of).to_dict()
            for item in scan.results
        ] if completion_layers else [],
        "chains": [row for item in scan.results if (row := nested_macd(item, units, layers, as_of, macd)) is not None]
        if layers and macd else [
            strict_nested_chain(item, units, layers, as_of, **force).to_dict()
            for item in scan.results if item.leave_ids
        ] if layers else [],
    }

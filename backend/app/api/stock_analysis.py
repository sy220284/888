"""个股分析 API — 关键价位 + AI 四维分析 + 报告持久化。

路由前缀: /api/stock-analysis

端点:
  GET  /levels?symbol=         11 类关键价位(图表 markLine 数据源)
  POST /analyze                AI 流式四维分析(NDJSON)
  GET  /reports                历史报告列表
  POST /reports                保存一条报告
  DELETE /reports/{report_id}  删除一条报告
"""
from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from typing import Annotated, Literal

import polars as pl
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.indicators.chan_strict import StrictChanRequest, analyze_strict_chan
from app.indicators.chan_strokes import BiStandard
from app.indicators.gann_original import calibrated_chart_cell, calibrated_chart_price, fit_chart_grid, format_grid_price
from app.indicators.levels import compute_levels, summarize_levels
from app.market_time import cn_now, cn_today
from app.services import stock_reports, theory_forward_ledger, theory_overview, theory_screener
from app.services.ndjson_heartbeat import with_heartbeat
from app.services.stock_analyzer import analyze_stock_stream
from app.services.three_theories import (
    Period, add_coarse_wave_observation, analyze_three_theories, inspect_coarse_wave_interval, theory_response_section,
)
from app.services.today_research import closed_through, observation_draft_digest
from app.services.shared_work import WorkBusyError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/stock-analysis", tags=["stock-analysis"])


def _to_float_list(series: pl.Series) -> list:
    """polars Series → JSON 安全的 float 列表(null/NaN → None)。"""
    out: list = []
    for v in series.to_list():
        if v is None:
            out.append(None)
            continue
        try:
            f = float(v)
            out.append(round(f, 2) if math.isfinite(f) else None)
        except (TypeError, ValueError):
            out.append(None)
    return out


def _build_series(df: pl.DataFrame) -> dict:
    """提取带状指标(布林带 / Keltner通道 / ATR止损)的每日时间序列。

    这些指标的本质是"每日一条线",随 MA/ATR/σ 漂移,画成曲线才能体现通道形态。
    其余固定价位(枢轴/前高前低等)不在此,仍用水平 markLine。

    返回结构(每个 value 都是按日期对齐的数组):
      {
        "boll":      {"upper": [...], "lower": [...]},
        "keltner_s": {"upper": [...], "lower": [...]},   # 短期 MA20±2ATR
        "keltner_m": {"upper": [...], "lower": [...]},   # 中期 MA60±2.5ATR
        "keltner_l": {"upper": [...], "lower": [...]},   # 长期 MA120±3ATR
        "atr":       {"stop_loss": [...], "take_profit": [...]},  # close∓2ATR
      }
    """
    if df.is_empty() or "close" not in df.columns:
        return {}

    out: dict[str, dict] = {}
    close = df["close"]
    has_atr = "atr_14" in df.columns

    # 布林带(上/下/中轨;中轨 = MA20,数据层已预计算)
    if "boll_upper" in df.columns and "boll_lower" in df.columns:
        out["boll"] = {
            "upper": _to_float_list(df["boll_upper"]),
            "lower": _to_float_list(df["boll_lower"]),
            "mid": _to_float_list(df["ma20"]) if "ma20" in df.columns else None,
        }

    # Keltner 通道三档(需要 ATR)
    if has_atr:
        atr = df["atr_14"]
        # MA120 现场算(不在预计算列中)
        ma120 = df.select(pl.col("close").rolling_mean(120))["close"] if df.height >= 120 else None

        def _channel(ma: pl.Series, n: float) -> dict:
            return {
                "upper": _to_float_list(ma + n * atr),
                "lower": _to_float_list(ma - n * atr),
            }

        if "ma20" in df.columns:
            out["keltner_s"] = _channel(df["ma20"], 2.0)
        if "ma60" in df.columns:
            out["keltner_m"] = _channel(df["ma60"], 2.5)
        if ma120 is not None:
            out["keltner_l"] = _channel(ma120, 3.0)

        # ATR 止损/止盈: close ± 2×ATR(跟随行情漂移的动态止损线)
        out["atr"] = {
            "stop_loss": _to_float_list(close - 2 * atr),
            "take_profit": _to_float_list(close + 2 * atr),
        }

    return out


@router.get("/levels")
def get_levels(
    request: Request,
    symbol: str = Query(..., description="标的代码,如 000001.SZ"),
    days: int = Query(120, ge=30, le=500, description="计算样本天数"),
    include_input: bool = False,
):
    """计算 11 类关键价位(成交密集区压力支撑 / 枢轴点 / 前高前低 /
    布林带 / Keltner短中长 / ATR止损 / 缺口 / 斐波那契 / 整数关口)。

    返回 {levels: {sr, pivot, extreme, boll, keltner_s, keltner_m, keltner_l,
    atr_stop, gap, fib, round}, close, summary, dates, series}。
    前端按 levels 的 key 渲染开关按钮,逐组显隐 markLine / 曲线。
    """
    if not symbol:
        raise HTTPException(400, "symbol 不能为空")

    repo = request.app.state.repo
    end = cn_today()
    start = end - timedelta(days=days * 2)
    # 按资产类型分流: ETF/指数走独立 enriched 存储, 股票保持原路径
    df = repo.get_daily_asset(repo.resolve_asset_type(symbol), symbol, start, end)
    if df.is_empty():
        return {"levels": {"sr": [], "pivot": [], "extreme": [],
                           "boll": [], "keltner_s": [], "keltner_m": [], "keltner_l": [],
                           "atr_stop": [], "gap": [], "fib": [], "round": []},
                "close": None, "summary": "无数据", "symbol": symbol,
                "dates": [], "series": {}}

    levels = compute_levels(df)
    close = float(df.tail(1)["close"][0]) if "close" in df.columns else None
    # 日期 + 带状曲线序列(供前端画 Keltner/ATR/布林带曲线)
    dates = df["date"].to_list()
    series = _build_series(df)
    result = {
        "levels": levels,
        "close": close,
        "summary": summarize_levels(levels, close),
        "symbol": symbol,
        "dates": [str(d) for d in dates],
        "series": series,
    }
    if include_input and {"date", "open", "high", "low", "close", "volume"} <= set(df.columns):
        # Match every input on the theory chart before drawing price levels.
        inputs = df.select("date", "open", "high", "low", "close", "volume").to_dicts()
        if all(all(row[k] is not None and math.isfinite(row[k]) for k in ("open", "high", "low", "close"))
               and (row["volume"] is None or math.isfinite(row["volume"])) for row in inputs):
            result["input_bars"] = [{**row, "date": str(row["date"])} for row in inputs]
    return result


@router.get("/theories")
def get_theories(
    request: Request,
    symbol: str = Query(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$"),
    period: Period = "day",
    as_of: date | None = None,
    anchor: date | None = None,
    anchor_side: Literal["high", "low"] | None = None,
    price_per_bar: float | None = Query(None, gt=0, le=1_000_000, allow_inf_nan=False),
    bi_standard: BiStandard = "81",
    price_basis: Literal["raw", "qfq", "hfq"] = "raw",
    verify_intraday: bool = False,
    minutes: int = Query(5, ge=1, le=60),
    session_count: int = Query(10, ge=1, le=20),
    section: Literal["all", "summary", "chan", "elliott", "gann"] = "all",
    detail_only: bool = False,
    wave_coarse: bool = False,
    screen_task: str | None = Query(None, min_length=1, max_length=128),
    chart_sha256: str | None = Query(None, pattern=r"^[0-9a-f]{64}$"),
    wave_start: date | None = None,
    wave_end: date | None = None,
    wave_family: Literal["I", "Z"] | None = None,
):
    if minutes not in (1, 5, 15, 30, 60):
        raise HTTPException(422, "分钟周期须为 1、5、15、30 或 60")
    if (anchor is None) != (anchor_side is None):
        raise HTTPException(422, "锚点日期与高低点类型必须同时填写")
    wave_interval = any(value is not None for value in (wave_start, wave_end, wave_family))
    if wave_interval and (
        wave_start is None or wave_end is None or wave_start >= wave_end or wave_family is None
        or not chart_sha256 or section != "elliott" or period == "minute"
    ):
        raise HTTPException(422, "波浪区间须提供日周月波浪图表摘要、有序起止日期与浪型")
    theory = section if detail_only and section in ("chan", "elliott", "gann") else None
    if detail_only and theory is None:
        raise HTTPException(422, "单理论详情须选择缠论、波浪或江恩")
    repo = request.app.state.repo
    try:
        snapshot = row = None
        if screen_task is not None:
            if anchor is not None or price_per_bar is not None or verify_intraday:
                raise theory_screener.ScreenSnapshotError("选股截面核对不可更改图表计算条件")
            snapshot, row = theory_screener.verified_screen_row(
                repo, screen_task, symbol, cutoff=as_of, period=period, basis=price_basis, standard=bi_standard,
            )
        payload = analyze_three_theories(
            repo, symbol, period, cn_now(), as_of=as_of,
            anchor=anchor, side=anchor_side, unit=price_per_bar, bi_standard=bi_standard,
            price_basis=price_basis, verify_intraday=verify_intraday,
            minutes=minutes, session_count=session_count, theory=theory,
        )
        if snapshot is not None:
            theory_screener.check_screen_chart(repo, snapshot, row, as_of, payload, theory=theory)
        if wave_interval:
            current_chart = payload["provenance"]["input_bars_sha256"]
            if chart_sha256 != current_chart:
                raise HTTPException(409, "行情截面已变化，请刷新图表后重试")
            return {"chart_sha256": current_chart,
                    "interval": inspect_coarse_wave_interval(payload, wave_family, wave_start, wave_end)}
        if section == "elliott" or (section == "all" and wave_coarse):
            payload = add_coarse_wave_observation(payload)
        result = theory_response_section(payload, section)
        if result.get("forecast") and period != "minute" and price_basis == "raw" and as_of is None:
            drafts = {name: digest for name in ("chan", "elliott", "gann")
                      if (digest := observation_draft_digest(payload, name)) is not None}
            result = {**result, "observation_draft_sha256": drafts}
        if chart_sha256 is not None and result.get("bars") and result["provenance"]["input_bars_sha256"] == chart_sha256:
            return {**result, "bars": [], "chart_reused": True}
        return result
    except theory_screener.ScreenSnapshotError as exc:
        raise HTTPException(409, str(exc)) from exc
    except WorkBusyError as exc:
        raise HTTPException(503, str(exc), headers={"Retry-After": "1"}) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class TheoryOverviewBatchRequest(BaseModel):
    symbols: list[Annotated[str, Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")]] = Field(
        ..., min_length=1, max_length=theory_overview.MAX_SYMBOLS)
    as_of: date | None = None


@router.get("/theories/truth-report")
def get_theories_truth_report(request: Request):
    from app.services.theory_truth_report import current_report
    return current_report(request.app.state.repo)


@router.get("/theories/forward-ledger")
def get_theories_forward_ledger(request: Request):
    """F1 前向账本计数: 已登记样本与各 horizon 已回填数, 均为描述性计数。

    账本文件不存在 (尚未有收盘快照登记) 时返回零值, 不报错。
    """
    return theory_forward_ledger.summary(request.app.state.repo)


@router.post("/theories/overview-batch")
def get_theories_overview_batch(request: Request, req: TheoryOverviewBatchRequest):
    """批量三理论概览：只读选股扫描同路的 screen 投影存证，不触发重算。

    逐只返回方向（up/down/null）与 evidence_status（ok/insufficient/error）；
    无存证或单只失败只影响该只，不整单作废。
    """
    symbols = list(dict.fromkeys(req.symbols))
    now = cn_now()
    if req.as_of is not None and req.as_of > closed_through(now):
        raise HTTPException(422, "分析日期必须在已收盘日期范围内")
    return theory_overview.overview_batch(request.app.state.repo, symbols, now, as_of=req.as_of)


@router.post("/theories/chan-strict")
def get_strict_chan(req: StrictChanRequest):
    if req.as_of > cn_now():
        raise HTTPException(422, "观察时点不能晚于当前时间")
    try:
        return analyze_strict_chan(req)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


GridPrice = Annotated[str, Field(max_length=32, pattern=r"^[+-]?[0-9]+(\.[0-9]+)?$")]


class GannGridRequest(BaseModel):
    profile: Literal["m402-spiral-v1", "m403-column9-v1", "m405-column19-v1", "m400-master12-v1"]
    origin_price: GridPrice | None = None
    price_per_cell: GridPrice | None = None
    range_low: GridPrice | None = None
    range_high: GridPrice | None = None
    price_tick: GridPrice | None = None
    price: GridPrice | None = None
    x: Annotated[int, Field(ge=-18, le=18, strict=True)] | None = None
    y: Annotated[int, Field(ge=-18, le=18, strict=True)] | None = None


@router.post("/theories/gann-grid")
def gann_grid(req: GannGridRequest):
    fit = (req.range_low, req.range_high, req.price_tick)
    if any(value is not None for value in fit):
        if any(value is None for value in fit) or any(value is not None for value in
                (req.origin_price, req.price_per_cell, req.price, req.x, req.y)):
            raise HTTPException(422, "区间标定须独立提供最低价、最高价和报价单位")
        try:
            return fit_chart_grid(req.profile, *fit)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if req.origin_price is None or req.price_per_cell is None:
        raise HTTPException(422, "须提供起始价格及每格步长")
    calibration = {"origin_price": req.origin_price, "price_per_cell": req.price_per_cell}
    if req.price is not None and req.x is None and req.y is None:
        try:
            return calibrated_chart_cell(req.profile, req.price, **calibration)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if req.price is not None or req.x is None or req.y is None:
        raise HTTPException(422, "请输入价格，或同时输入横纵格位坐标")
    try:
        price = calibrated_chart_price(req.profile, req.x, req.y, **calibration)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if price is None:
        return {"profile_id": req.profile, "status": "out_of_domain"}
    return {"profile_id": req.profile, "status": "exact_calibrated_price",
            "x": req.x, "y": req.y, "price": format_grid_price(price), **calibration,
            "scope": "explicit_price_grid_adapter"}


class AnalyzeRequest(BaseModel):
    """AI 个股分析请求。"""
    symbol: str
    focus: str = ""  # 可选:用户追加的分析关注点


@router.post("/analyze")
async def analyze_stock(request: Request, req: AnalyzeRequest):
    """AI 个股四维分析 — NDJSON 流式返回。

    组合 K 线(技术指标)+ 财务表 + 关键价位 → 客观技术分析提示词 →
    流式调用 LLM → 逐 chunk 以 NDJSON 推给前端(每行一个 JSON)。
    """
    if not req.symbol:
        raise HTTPException(400, "symbol 不能为空")

    repo = request.app.state.repo
    data_dir = repo.store.data_dir

    async def stream_gen():
        async for chunk in with_heartbeat(analyze_stock_stream(repo, data_dir, req.symbol, req.focus)):
            yield chunk + "\n"

    return StreamingResponse(
        stream_gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ================================================================
# 报告 CRUD(历史报告持久化)
# ================================================================

class SaveReportRequest(BaseModel):
    """保存一条 AI 个股分析报告。"""
    symbol: str
    name: str = ""
    focus: str = ""
    content: str
    summary: str = ""
    close: float | None = None
    levels: dict | None = None


@router.get("/reports")
def list_reports(request: Request):
    """获取全部历史报告(按时间降序,后端已裁剪到上限)。"""
    return {"reports": stock_reports.list_reports()}


@router.post("/reports")
def save_report(request: Request, req: SaveReportRequest):
    """保存一条报告。"""
    report = stock_reports.save_report({
        "symbol": req.symbol,
        "name": req.name,
        "focus": req.focus,
        "content": req.content,
        "summary": req.summary,
        "close": req.close,
        "levels": req.levels,
    })
    return {"ok": True, "report": report}


@router.delete("/reports/{report_id}")
def delete_report(request: Request, report_id: str):
    """删除一条报告。"""
    ok = stock_reports.delete_report(report_id)
    return {"ok": ok}

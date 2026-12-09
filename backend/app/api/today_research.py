"""Session-only API for the personal daily research page."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time
from math import isfinite
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from tivelo_contracts.errors import TiveloError

from app.api.overview import market_overview
from app.market_time import cn_now
from app.services import today_research as research
from app.services import watchlist

router = APIRouter(prefix="/api/today-research", tags=["today-research"])


class TheoryObservationDraft(BaseModel):
    theory: Literal["chan", "elliott", "gann"]
    period: Literal["day", "week", "month"]
    bi_standard: Literal["81", "106", "2007-09-18"] = "81"
    input_bars_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    raw_daily_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    visible_sessions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    method: str = Field(min_length=1, max_length=120)
    anchor_date: date
    candidate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ObservationRequest(BaseModel):
    symbol: str = Field(pattern=r"^[0-9]{6}\.(SH|SZ|BJ)$")
    as_of: date
    direction: Literal["above", "below"]
    threshold: float = Field(gt=0, allow_inf_nan=False)
    note: str = Field(default="", max_length=240)
    theory_draft: TheoryObservationDraft | None = None


@router.get("")
def overview(request: Request):
    repo = request.app.state.repo
    now = cn_now()
    as_of = research.snapshot_day(repo, now)
    data = market_overview(request, as_of) if as_of else None
    market = {
        "breadth": data["breadth"], "amount": data["amount"]["total"],
        "leading": data["industry_rank"]["leading"][:4],
    } if data and data["breadth"]["total"] else None
    stocks = [row for row in watchlist.list_symbols() if repo.resolve_asset_type(row["symbol"]) == "stock"]
    previous = research.session_near(as_of, "600000.SH", now, -1) if as_of else None
    shown = stocks[:research.MAX_CANDIDATES]
    priced = research.read_prices(repo, [row["symbol"] for row in shown], previous or as_of, as_of) if as_of else {}
    tracked = research.list_items(repo.store.data_dir)
    closed = research.closed_through(now)
    by_day = defaultdict(list)
    for item in tracked:
        due = date.fromisoformat(item["due"])
        if due <= closed:
            by_day[due].append(item["symbol"])
    for due, symbols in by_day.items():
        if as_of != due or any((symbol, due) not in priced for symbol in symbols):
            priced.update(research.read_prices(repo, symbols, due, due))
    items = research.evaluate_observations(repo.store.data_dir, tracked, priced, now)
    candidates = research.candidates(shown, priced, as_of, previous) if as_of else []
    return {
        "as_of": as_of, "expected_as_of": research.expected_day(now), "previous": previous, "market": market,
        "data_basis": "工作台本地原始日 K（不复权）",
        "candidate_total": len(stocks), "candidates": candidates, "observations": items,
    }


@router.post("/observations")
def create(request: Request, body: ObservationRequest):
    repo = request.app.state.repo
    now = cn_now()
    if body.as_of != research.snapshot_day(repo, now):
        raise HTTPException(409, "行情日期已变化，请刷新后重新保存")
    if repo.resolve_asset_type(body.symbol) != "stock" or not any(
        row["symbol"] == body.symbol for row in watchlist.list_symbols()
    ):
        raise HTTPException(422, "首版仅支持自选中的 A 股")
    try:
        due = research.next_session(body.as_of, body.symbol, now)
    except TiveloError:
        due = None
    if due is None:
        raise HTTPException(409, "本地交易日历未覆盖验证日期")
    if not body.theory_draft and (now.date() > due or (now.date() == due and now.time() >= time(15))):
        raise HTTPException(409, "验证日已收盘，请更新行情后再建立观察")
    item = {**body.model_dump(mode="json", exclude={"theory_draft"}), "note": body.note.strip(),
            "due": due.isoformat()}
    if not body.theory_draft:
        close = research.read_prices(repo, [body.symbol], body.as_of, body.as_of).get((body.symbol, body.as_of))
        if close is None:
            raise HTTPException(409, "所选标的缺少该日原始收盘价")
        item["anchor_close"] = close
    if body.theory_draft:
        if body.as_of != research.expected_day(now):
            raise HTTPException(409, "只有最近一个已收盘、数据完整的交易日可以生成理论观察")
        from app.services.shared_work import WorkBusyError
        from app.services.theory_admission import analysis_is_evaluable
        from app.services.three_theories import analyze_three_theories

        draft = body.theory_draft
        try:
            result = analyze_three_theories(repo, body.symbol, draft.period, now, as_of=body.as_of,
                                            bi_standard=draft.bi_standard, price_basis="raw")
        except WorkBusyError as exc:
            raise HTTPException(503, "研究计算繁忙，请稍后重试", headers={"Retry-After": "1"}) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not analysis_is_evaluable(result):
            raise HTTPException(409, "当前截面不可判定，暂不能登记理论观察")
        proof = result.get("provenance") or {}
        matches = all(proof.get(k) == getattr(draft, k) for k in
                      ("input_bars_sha256", "raw_daily_sha256", "visible_sessions_sha256"))
        forecast = result.get("forecast") or {}
        candidate = (forecast.get("selected") or {}).get(draft.theory)
        if (not matches or forecast.get("status") != "available" or not candidate
                or candidate.get("method") != draft.method or candidate.get("anchor_date") != str(draft.anchor_date)
                or research.observation_draft_digest(result, draft.theory) != draft.candidate_sha256):
            raise HTTPException(409, "图上的结构证据已变化，请刷新个股分析后重新确认")
        if candidate.get("direction") not in ("up", "down") or body.direction != (
            "above" if candidate["direction"] == "up" else "below"
        ):
            raise HTTPException(422, "观察方向必须与保存的理论候选一致")
        if result.get("daily_coverage", {}).get("calendar_tail_unverified"):
            raise HTTPException(409, "日历覆盖待核验，暂不能登记理论观察")
        close = forecast.get("origin_close")
        if (forecast.get("origin_date") != body.as_of.isoformat() or not isinstance(close, (int, float))
                or not isfinite(close) or close <= 0 or candidate.get("origin_close") != close):
            raise HTTPException(409, "理论候选没有同一截面的原始收盘价，请刷新后重试")
        item["anchor_close"] = close
        item["kind"] = "theory_close_before_open_v1"
        item["verification_policy"] = "freeze_first_raw_close_v1"
        item["evidence"] = {"algorithm_sha256": proof.get("algorithm_sha256"), "theory": draft.theory, "period": draft.period,
                            "candidate": candidate, "candidate_sha256": draft.candidate_sha256,
                            "provenance": proof, "basis": "raw"}
    try:
        if body.theory_draft:
            return research.save(repo.store.data_dir, item, admission_clock=cn_now,
                                 admission_deadline=datetime.combine(due,time(9,15),now.tzinfo))
        return research.save(repo.store.data_dir, item, created_at=now)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/observations/{key}")
def remove(request: Request, key: str):
    if not research.delete(request.app.state.repo.store.data_dir, key):
        raise HTTPException(404, "跟踪记录不存在")
    return {"ok": True}

"""三理论批量概览：供今日研究台等列表页逐只展示方向徽标。

只消费与选股扫描相同的 screen 投影存证（内存缓存 / 持久结构存证），
绝不逐只触发完整三理论计算；没有存证的标的返回证据不足。单只失败
只影响该只，与扫描的部分发布语义一致，不整单作废。
"""
from datetime import date

from app.services import three_theories
from app.services.theory_screener import screen_row

MAX_SYMBOLS = 50

# screen_row 的方向原值是 1/-1/None；对外统一为 forecast 既有枚举 up/down。
_DIRECTIONS = {1: "up", -1: "down"}


def _item(symbol, status, payload=None, row=None, error=None):
    item = {
        "symbol": symbol,
        "chan_direction": _DIRECTIONS.get(row["chan"]) if row else None,
        "elliott_direction": _DIRECTIONS.get(row["elliott"]) if row else None,
        "gann_direction": _DIRECTIONS.get(row["gann"]) if row else None,
        "evidence_status": status,
        "as_of": payload["cutoff"] if payload else None,
        "latest_bar": payload["latest_bar"] if payload else None,
    }
    if error is not None:
        item["error"] = error
    return item


def overview_batch(repo, symbols, now, *, as_of=None):
    """逐只读取存证投影；symbols 须已由 API 层校验、去重并限制数量。"""
    items = []
    for symbol in symbols:
        try:
            payload = three_theories.cached_screen_projection(repo, symbol, "day", now, as_of=as_of)
            row = screen_row(payload, date.fromisoformat(payload["cutoff"]))
        except three_theories.TheoryEvidenceUnavailable:
            items.append(_item(symbol, "insufficient"))
        except Exception as exc:  # 单只存证损坏/方向证据冲突只影响该只
            items.append(_item(symbol, "error", error=type(exc).__name__))
        else:
            items.append(_item(symbol, "ok", payload=payload, row=row))
    return {"items": items}

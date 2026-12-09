"""今日研究只消费同口径、已核验的收盘扫描，不逐股读取历史行情。"""
from tivelo_contracts.errors import TiveloError

from app.services import theory_screener as screen

MAX_SYMBOLS = 50
_DIRECTIONS = {1: "up", -1: "down"}


def _item(symbol, status, snapshot=None, row=None, error=None):
    item = {
        "symbol": symbol,
        "chan_direction": _DIRECTIONS.get(row["chan"]) if row else None,
        "elliott_direction": _DIRECTIONS.get(row["elliott"]) if row else None,
        "gann_direction": _DIRECTIONS.get(row["gann"]) if row else None,
        "evidence_status": status,
        "as_of": snapshot["as_of"] if row else None,
        "latest_bar": row["latest_bar"] if row else None,
    }
    if error is not None:
        item["error"] = error
    return item


def overview_batch(repo, symbols, now, *, as_of=None):
    """At most one verified read per asset, exact requested closed session."""
    sources = {}
    items = []
    for symbol in symbols:
        try:
            asset = repo.resolve_asset_type(symbol)
            if asset not in ("stock", "etf"):
                items.append(_item(symbol, "insufficient"))
                continue
            if asset not in sources:
                try:
                    snapshot = screen.published(repo, screen.TheoryScreenRequest(
                        asset_type=asset, as_of=as_of), now=now)
                    if snapshot is None or snapshot["snapshot_state"] != "current":
                        sources[asset] = (None, {}, None)
                    else:
                        sources[asset] = (snapshot, {r["symbol"]: r for r in snapshot["rows"]}, None)
                except (ValueError, OSError, TiveloError) as exc:
                    sources[asset] = (None, {}, type(exc).__name__)
            snapshot, rows, error = sources[asset]
            row = rows.get(symbol)
            if row is not None and row.get("evaluable") is not True:
                row = None
            items.append(_item(symbol, "error" if error else "ok" if row else "insufficient",
                               snapshot, row, error))
        except (ValueError, KeyError, OSError, TiveloError) as exc:
            items.append(_item(symbol, "error", error=type(exc).__name__))
    return {"items": items}

"""Versioned, typed columnar index of verified scan evidence.

The index is a projection, never a second theory implementation. It preserves
the exact observation coordinate and the hash of its detailed JSON evidence.
"""
import io
from hashlib import sha256

import polars as pl

from .artifacts import read_document
from .storage import JobError

INDEX_VERSION = "theory-structures-v1"
INDEX_PATH = "structures.parquet"
THEORIES = ("chan","elliott","gann")
SCHEMA = {
    "instrument_id": pl.String, "symbol": pl.String, "asset": pl.String,
    "cutoff": pl.Date, "period": pl.String, "latest_bar": pl.String,
    "coverage": pl.String, "input_sha256": pl.String, "evidence": pl.String,
    "evidence_sha256": pl.String, "f1_count": pl.UInt32, "elliott_count": pl.UInt32,
    "cross_status": pl.String, "adjacent_status": pl.String,
    **{f"{name}_{key}": dtype for name in THEORIES for key,dtype in (
        ("direction",pl.Int8),("method",pl.String),("scope",pl.String),
        ("known_at",pl.String),("target",pl.Float64),("invalidation",pl.Float64))},
}


def direction_value(payload, theory, cutoff):
    coverage = (payload.get("daily_coverage") or {}).get("status")
    if coverage is not None and coverage != "checked":
        return None
    forecast = payload.get("forecast") or {}
    day = cutoff.isoformat()
    if (forecast.get("status") != "available" or forecast.get("observed_at") != day
            or str(forecast.get("origin_date",""))[:10] != day):
        return None
    selected = (forecast.get("selected") or {}).get(theory)
    if not selected:
        return None
    known = str(selected.get("evidence_known_at") or "")[:10]
    if not known or known > day or selected.get("observed_at") != day:
        raise JobError("DATA_CONFLICT","三理论方向证据超出观察截面")
    return {"up":1,"down":-1}.get(selected.get("direction"))


_CHAN_CONFIRMED_METHODS = frozenset(("f1_first_points", "f1_second_points", "f1_third_points"))
_CHAN_CONFIRMED_SCOPES = frozenset(f"conditional_f1_L{level}" for level in range(1, 9))


def strategy_evidence_grade(theory, method, scope):
    """Only selected observations can advance; do not promote a lower-ranked alternative."""
    if theory == "chan" and method in _CHAN_CONFIRMED_METHODS and scope in _CHAN_CONFIRMED_SCOPES:
        return "confirmed_movement"
    if method is None and scope is None:
        return "absent"
    # An Elliott projection or a Gann trend/structural-break proxy can inform
    # research. Neither currently certifies a publishable directional signal.
    return "observation_only"


def structure_row(payload, instrument, cutoff, period, overview, evidence, digest):
    row = {"instrument_id":instrument.instrument_id,"symbol":instrument.symbol,"asset":instrument.asset,
           "cutoff":cutoff,"period":period,"latest_bar":payload["latest_bar"],
           "coverage":payload["daily_coverage"]["status"],
           "input_sha256":payload["provenance"]["input_bars_sha256"],
           "evidence":evidence,"evidence_sha256":digest,
           **{k:overview.get(k) for k in ("f1_count","elliott_count","cross_status","adjacent_status")}}
    selected=(payload.get("forecast") or {}).get("selected") or {}
    for name in THEORIES:
        direction=direction_value(payload,name,cutoff)
        item=selected.get(name) if direction is not None else None
        item=item or {}
        targets=item.get("targets") or []
        row.update({f"{name}_direction":direction,f"{name}_method":item.get("method"),
                    f"{name}_scope":item.get("scope"),f"{name}_known_at":item.get("evidence_known_at"),
                    f"{name}_target":targets[0] if targets else None,
                    f"{name}_invalidation":item.get("invalidation")})
    return row


def index_frame(rows):
    return pl.DataFrame(rows,schema=SCHEMA,strict=True)


def read_index(store,root,archive):
    if archive.contents.index_version != INDEX_VERSION:
        raise JobError("DATA_CONFLICT","三理论结构索引版本不支持")
    files={f.path:f for f in archive.contents.files}
    raw=read_document(store.path(root,INDEX_PATH),4*1024**2)
    if sha256(raw).hexdigest()!=files[INDEX_PATH].sha256:
        raise JobError("ARTIFACT_CORRUPT","三理论结构索引摘要不一致")
    frame=pl.read_parquet(io.BytesIO(raw))
    if frame.schema!=SCHEMA or frame.height!=archive.contents.observations or files[INDEX_PATH].row_count!=frame.height:
        raise JobError("ARTIFACT_CORRUPT","三理论结构索引格式或行数不一致")
    spec=archive.contents.request
    # Partial scans publish only the cells that produced observations; the
    # manifest's recorded failures name exactly the missing coordinates, so
    # the surviving coordinates stay deterministically aligned with the
    # sequentially numbered evidence files.
    failed={(e.instrument_id,e.cutoff,e.period) for e in archive.contents.errors}
    expected=((item,cutoff,period) for cutoff in spec.cutoffs for item in spec.instruments
              for period in spec.periods
              if (item.instrument_id,cutoff,period) not in failed)
    coords=frame.select("instrument_id","symbol","asset","cutoff","period","evidence","evidence_sha256")
    for i,(row,(item,cutoff,period)) in enumerate(zip(coords.iter_rows(),expected,strict=True)):
        path=f"evidence/{i:06d}.json"
        if row!=(item.instrument_id,item.symbol,item.asset,cutoff,period,path,files[path].sha256):
            raise JobError("ARTIFACT_CORRUPT","三理论结构索引与证据坐标不一致")
    for name in THEORIES:
        if frame.filter(pl.col(f"{name}_direction").is_not_null() & ~pl.col(f"{name}_direction").is_in([-1,1])).height:
            raise JobError("ARTIFACT_CORRUPT","三理论结构索引方向值无效")
    return frame

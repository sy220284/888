"""Closed-session market screening using the same production theory service."""
import logging
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from tivelo_contracts.errors import TiveloError
from tivelo_data.legacy.repository_files import date_partition_files

from app.market_time import cn_now
from app.repository import daily_dirname
from app.services import daily_health, strategy_run_queue, theory_screen_snapshot
from app.services.daily_trade_status import _path as status_path
from app.services.daily_trade_status import status_pending
from app.services.engine_jobs.storage import JobError
from app.services.engine_jobs.theory_index import direction_value, strategy_evidence_grade
from app.services.shared_work import WorkBusyError
from app.services.theory_batch import CHUNK_SIZE, analyze_market
from app.services.theory_forward_ledger import backfill as backfill_forward_ledger
from app.services.theory_forward_ledger import extract_f1_points, pending_versions
from app.services.theory_structure_store import code_version
from app.services.three_theories import theory_response_section
from app.services.today_research import closed_through


class TheoryScreenRequest(BaseModel):
    asset_type:Literal["stock","etf"]="stock"
    as_of:date|None=None
    period:Literal["day","week","month"]="day"
    price_basis:Literal["raw","qfq","hfq"]="qfq"
    bi_standard:Literal["81","106","2007-09-18"]="81"
    symbols:list[str]|None=Field(default=None,max_length=10000)

    @model_validator(mode="after")
    def valid(self):
        import re
        if self.symbols is not None and (not self.symbols or len(set(self.symbols))!=len(self.symbols) or
            any(not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)",s) for s in self.symbols)):
            raise ValueError("证券列表须为唯一、带交易所的六位代码")
        return self


def _current_members(repo, asset, cutoff):
    """The current directory cannot reconstruct a historical listing universe."""
    from app.price_limits import parse_listing_date
    from app.services.today_research import expected_day

    if not hasattr(repo, "get_instruments_asset") or cutoff != expected_day(cn_now()):
        return ()
    instruments = repo.get_instruments_asset(asset)
    return tuple(sorted({row["symbol"] for row in instruments.iter_rows(named=True)
                         if row.get("symbol") and row.get("status") not in ("delisted", "退市")
                         and (parse_listing_date(row.get("listing_date")) or cutoff) <= cutoff}))


def _audit_universe(repo, asset, cutoff, observed):
    members = _current_members(repo, asset, cutoff)
    missing = sorted(set(members).difference(observed))
    evidence = repo.get_daily_nontrading_evidence_batch(missing, cutoff, cutoff, asset) if missing else {}
    suspended = [s for s in missing if cutoff in evidence.get(s, {})]
    absent = sorted(set(missing).difference(suspended))
    return absent, {"listed": len(members) or None, "nontrading": suspended}


def _missing_from_close(repo, snapshot, cutoff):
    absent, _ = _audit_universe(repo, snapshot["settings"]["asset_type"], cutoff,
                                (row["symbol"] for row in snapshot["rows"]))
    return bool(absent)


def source_identity(repo,asset,cutoff,basis):
    root=Path(repo.store.data_dir)
    daily_health.assert_usable(root,asset,end=cutoff)
    if status_pending(root, asset):
        raise ValueError("停牌凭证补录尚未完成，暂不能发布或使用新的收盘选股快照")
    files=date_partition_files(root/daily_dirname(asset),(cutoff-timedelta(days=9000)).replace(day=1),cutoff)
    status = status_path(root)
    other = [status, status.with_name(status.name + "-wal")]
    if basis!="raw":
        other.append(root/("adj_factor_etf" if asset=="etf" else "adj_factor")/"all.parquet")
    def identity(path):
        path=Path(path)
        try:
            st=path.stat()
        except FileNotFoundError:
            return str(path),None
        return str(path),st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_dev,st.st_ino
    from app.services.screener_work import digest
    # date_partition_files already checked each non-symlink file and obtained
    # its complete revision identity. Do not stat every partition a second time.
    daily = tuple((str(path), size, mtime, ctime, dev, ino)
                  for path, (dev, ino, size, mtime, ctime) in sorted(files.items()))
    version = digest((code_version(),daily_health.revision(root,asset), daily + tuple(identity(p) for p in other)))
    if status_pending(root, asset):
        raise ValueError("停牌凭证补录尚未完成，暂不能发布或使用新的收盘选股快照")
    return version


class ScreenSnapshotError(ValueError):
    pass


def screen_proof(payload):
    provenance = payload.get("provenance") or {}
    return {k: provenance.get(k) for k in (
        "algorithm_sha256", "input_bars_sha256", "raw_daily_sha256",
        "nontrading_evidence_sha256", "visible_sessions_sha256",
    )}


def verified_screen_row(repo, task_id, symbol, *, cutoff, period, basis, standard):
    snapshot = result(repo, task_id)
    if not snapshot or not snapshot["done"] or snapshot["error"]:
        raise ScreenSnapshotError("扫描结果已过期或尚未发布，请重新扫描")
    settings = snapshot["settings"]
    if (not settings or cutoff is None or (cutoff.isoformat(), period, basis, standard)
            != (snapshot["as_of"], settings["period"], settings["price_basis"], settings["bi_standard"])):
        raise ScreenSnapshotError("当前图表口径与选股扫描截面不一致，请重新打开扫描结果")
    row = next((r for r in snapshot["rows"] if r["symbol"] == symbol), None)
    if (row is None or repo.resolve_asset_type(symbol) != settings["asset_type"]
            or not row.get("chart_proof") or not all(row["chart_proof"].values())):
        raise ScreenSnapshotError("扫描记录没有可核对的图表依据，请重新扫描")
    check_screen_source(repo, snapshot, cutoff)
    return snapshot, row


def check_screen_source(repo, snapshot, cutoff):
    settings = snapshot["settings"]
    try:
        current = source_identity(repo, settings["asset_type"], cutoff, settings["price_basis"])
    except (ValueError, OSError, TiveloError) as exc:
        raise ScreenSnapshotError("扫描行情版本已不可核验，请重新扫描") from exc
    if current != snapshot["source_version"]:
        raise ScreenSnapshotError("扫描行情版本已变化，请重新扫描或显式重算")


def _signal_evidence(signal, theory):
    evidence = {k: signal.get(k) for k in (
        "anchor_date", "evidence_known_at", "method", "scope", "targets", "invalidation",
    )}
    evidence["grade"] = strategy_evidence_grade(theory, signal.get("method"), signal.get("scope"))
    return evidence


def check_screen_chart(repo, snapshot, row, cutoff, payload, *, theory=None):
    if screen_proof(payload) != row["chart_proof"]:
        raise ScreenSnapshotError("图表来源与选股扫描记录不一致，请重新扫描或显式重算")
    selected = (payload.get("forecast") or {}).get("selected", {})
    for name in (theory,) if theory else ("chan", "elliott", "gann"):
        try:
            direction = direction_value(payload, name, cutoff)
        except JobError as exc:
            raise ScreenSnapshotError("图表方向证据超出选股截面，请显式重算") from exc
        evidence = _signal_evidence(selected[name], name) if direction is not None else None
        if direction != row.get(name) or evidence != (row.get("signal_evidence") or {}).get(name):
            raise ScreenSnapshotError("图表方向或证据与已发布选股不一致，请保留原结果并显式重算")
    check_screen_source(repo, snapshot, cutoff)



def screen_row(payload,cutoff):
    summary=payload if payload.get("section")=="screen" else theory_response_section(payload,"summary")
    row={"symbol":payload["symbol"],"period":payload["period"],
         "latest_bar":payload["latest_bar"],"coverage":payload["daily_coverage"]["status"],
         "calendar_prefix_unverified":payload["daily_coverage"]["calendar_prefix_unverified"],
         "quarantined_closed_day_count":payload["daily_coverage"].get("quarantined_closed_day_count",0),
         "f1_count":summary["overview"]["f1_count"],"elliott_count":summary["overview"]["elliott_count"],
         "cross_status":summary["overview"]["cross_status"]}
    selected = (payload.get("forecast") or {}).get("selected", {})
    evidence = {}
    for theory in ("chan","elliott","gann"):
        row[theory]=direction_value(payload,theory,cutoff)
        signal = selected.get(theory)
        if row[theory] is not None and signal:
            evidence[theory] = _signal_evidence(signal, theory)
    row["signal_evidence"] = evidence
    proof = screen_proof(payload)
    if all(proof.values()):
        row["chart_proof"] = proof
    return row


def _settings(request):
    return request.model_dump(include={"asset_type", "period", "price_basis", "bi_standard"})


def _cutoff(request, now):
    from app.services.today_research import expected_day

    cutoff = request.as_of or expected_day(now)
    if cutoff is None or cutoff > closed_through(now):
        raise ValueError("缺少可确认的已收盘交易日期")
    return cutoff


def published(repo, request, *, now=None):
    cutoff = _cutoff(request, now or cn_now())
    snapshot = theory_screen_snapshot.latest(repo, _settings(request), cutoff, exact=request.as_of is not None,
                                             overview=request.symbols is not None)
    if snapshot is None:
        return None
    actual = date.fromisoformat(snapshot["as_of"])
    try:
        check_screen_source(repo, snapshot, actual)
    except ScreenSnapshotError:
        state = "source_changed"
    else:
        state = "current" if actual == cutoff else "previous"
        if state == "current" and _missing_from_close(repo, snapshot, actual):
            state = "source_changed"
    if request.symbols is not None:
        allowed = set(request.symbols)
        snapshot = {**snapshot, "rows": [r for r in snapshot["rows"] if r["symbol"] in allowed]}
    return {**snapshot, "snapshot_state": state, "requested_as_of": cutoff.isoformat()}


def submit(repo,request,on_submit, *, bypass_snapshot=False, diagnostics=None):
    now=cn_now()
    cutoff=_cutoff(request,now)
    root=str(Path(repo.store.data_dir).resolve())
    asset=request.asset_type
    version=source_identity(repo,asset,cutoff,request.price_basis)
    settings=_settings(request)
    algorithm = code_version()
    def backfill_if_pending():
        if cutoff != cn_now().date():
            return
        try:
            for version_id in pending_versions(repo, settings):
                backfill_forward_ledger(repo, cutoff, settings=settings, algorithm=version_id)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, TiveloError) as exc:
            # The atomic publication already marked the pending retry in SQLite.
            logging.getLogger(__name__).warning("前向账本回填待重试: %s", exc)

    if request.symbols is None and not bypass_snapshot:
        snapshot=theory_screen_snapshot.latest(repo,settings,cutoff,exact=True)
        if (snapshot and snapshot["source_version"] == version
                and not _missing_from_close(repo, snapshot, cutoff)):
            backfill_if_pending()
            return {k:snapshot[k] for k in ("task_id","as_of","total")}
    # Historical universe is taken from the actual cutoff partition, never
    # the current listing list. No-data and suspended symbols are disclosed.
    frame=repo.get_backtest_raw_daily([],cutoff,cutoff,asset_type=asset,include_volume=True)
    observed=sorted(set(frame["symbol"].to_list()))
    if request.symbols is not None:
        universe = None
        allowed=set(observed)
        observed=[symbol for symbol in request.symbols if symbol in allowed]
        absent=sorted(set(request.symbols)-allowed)
    else:
        absent, universe = _audit_universe(repo, asset, cutoff, observed)
    if not observed:
        raise ValueError("所选收盘日没有可分析证券")
    # Separate family key avoids accidentally exposing a regular strategy task.
    key=("theory-screen",root,asset,cutoff.isoformat(),request.period,request.price_basis,
         request.bi_standard,request.symbols is None,tuple(observed),tuple(absent),version,
         (universe["listed"], tuple(universe["nontrading"])) if universe else None)
    chunks=[observed[i:i+CHUNK_SIZE] for i in range(0,len(observed),CHUNK_SIZE)]
    ids=[str(i) for i in range(len(chunks))]
    def job(handle):
        # Verify before reading, then stage all rows and verify again before
        # publication. A mid-run revision must never release mixed-version
        # evidence. Progress is separate from unverified rows.
        if source_identity(repo,asset,cutoff,request.price_basis)!=version:
            raise WorkBusyError("扫描期间行情、复权或停牌凭证发生更新，请重新扫描")
        total = len(observed) + len(absent)
        processed = set()
        ledger_observations = []
        membership = {symbol: sid for sid, symbols in zip(ids, chunks, strict=True) for symbol in symbols}
        staged = {sid: {"as_of": cutoff.isoformat(), "total": total, "rows": [], "errors": {},
                        "absent": absent if sid == "0" else [], "source_version": version,
                        "settings": settings, "universe": universe} for sid in ids}
        handle.set_progress(len(absent), total)

        def admit(symbol):
            if symbol not in membership or symbol in processed:
                raise WorkBusyError("扫描产出重复或未知证券，请重新扫描")
            processed.add(symbol)
            handle.set_progress(len(processed) + len(absent), total)
            return staged[membership[symbol]]

        def record_error(symbol, error):
            admit(symbol)["errors"][symbol] = error

        # One scan, one bounded process pool. No row is visible before verification.
        for symbol, period, payload in analyze_market(
                repo, observed, (request.period,), now, cutoff, price_basis=request.price_basis,
                bi_standard=request.bi_standard, on_error=record_error, screen_only=True,
                between_panels=strategy_run_queue.MANAGER.serve_waiting_strategy,
                cancelled=handle.cancel_requested, **({"diagnostics": diagnostics} if diagnostics is not None else {})):
            if handle.cancel_requested():
                break
            try:
                row = screen_row(payload, cutoff)
                if row["symbol"] != symbol or period != request.period:
                    raise ValueError("扫描结果证券或周期与任务不一致")
            except MemoryError:
                raise
            except Exception as exc:
                record_error(symbol, str(exc))
            else:
                admit(symbol)["rows"].append(row)
                # Keep evidence in memory until the source version has
                # passed final verification. A rejected scan must not leave
                # confirmed-point records in the forward ledger.
                points = extract_f1_points(payload)
                if points:
                    ledger_observations.append((symbol, points))
        if handle.cancel_requested():
            handle.fail("扫描已取消", status_code=409)
            return
        if len(processed) != len(observed):
            raise WorkBusyError("扫描有未产出且无失败记录的证券，请重新扫描")
        def verify_source():
            if request.symbols is None and (absent, universe) != _audit_universe(repo, asset, cutoff, observed):
                raise WorkBusyError("扫描期间证券清单发生更新，请重新扫描")
            if source_identity(repo,asset,cutoff,request.price_basis)!=version:
                raise WorkBusyError("扫描期间行情、复权或停牌凭证发生更新，请重新扫描")

        def persist():
            theory_screen_snapshot.publish(repo, {
                "settings": settings, "as_of": cutoff.isoformat(), "source_version": version, "universe": universe,
                "rows": [row for chunk in staged.values() for row in chunk["rows"]],
                "errors": {symbol: error for chunk in staged.values() for symbol, error in chunk["errors"].items()},
                "total": total, "processed": total, "absent": [], "done": True, "complete": True, "error": None,
            }, validate=verify_source, ledger_observations=ledger_observations,
                observed_on=cn_now().date(), algorithm=algorithm)
        has_errors = any(chunk["errors"] for chunk in staged.values())
        has_rows = any(chunk["rows"] for chunk in staged.values())
        if request.symbols is None and not has_errors and not absent:
            handle.publish_verified(staged, persist=persist)
            backfill_if_pending()
        else:
            # Keep per-security diagnostics in the task. Only a fully
            # successful universe can replace the durable verified close.
            handle.publish_verified(staged, persist=verify_source)
            if not has_rows:
                handle.fail("所有证券计算失败，请检查错误详情后重试", status_code=422)
    # The durable snapshot is the only completed-result cache for full
    # market scans. Requests still share running work, and partials retry.
    handle=strategy_run_queue.MANAGER.get_or_submit(key,ids,job,reuse_completed_ms=0,
        source_version=version,on_submit=on_submit)
    return {"task_id":handle.id,"as_of":cutoff.isoformat(),"total":len(observed)+len(absent)}


def result(repo,task_id):
    sealed=theory_screen_snapshot.read_id(repo,task_id)
    if sealed is not None:
        return sealed
    root=str(Path(repo.store.data_dir).resolve())
    snapshot=strategy_run_queue.MANAGER.scoped_snapshot(task_id,("theory-screen",root))
    if snapshot is None:
        return None
    chunks=list(snapshot["results"].values())
    progress=snapshot["progress"]
    errors = {symbol:error for chunk in chunks for symbol,error in chunk["errors"].items()}
    absent = [symbol for chunk in chunks for symbol in chunk["absent"]]
    complete = snapshot["done"] and not (snapshot["error"] or errors or absent)
    return {"task_id":task_id,"as_of":chunks[0]["as_of"] if chunks else None,
            "total":chunks[0]["total"] if chunks else progress.get("total"),
            "processed":progress.get("processed",0),
            "source_version":chunks[0]["source_version"] if chunks else None,
            "settings":chunks[0].get("settings") if chunks else None,
            "universe":chunks[0].get("universe") if chunks else None,
            "rows":[row for chunk in chunks for row in chunk["rows"]],
            "errors":errors, "absent":absent,
            "complete":complete,
            "done":snapshot["done"],"error":snapshot["error"]}



def cancel(repo,task_id):
    root=str(Path(repo.store.data_dir).resolve())
    return strategy_run_queue.MANAGER.cancel_scoped(task_id,("theory-screen",root))


def enqueue_close_snapshots(repo, assets):
    """Called after the existing daily ingest succeeds, for the default profile."""
    import logging

    status = {}
    for asset in assets:
        try:
            status[asset] = submit(repo, TheoryScreenRequest(asset_type=asset), None)
        except (ValueError, WorkBusyError, OSError) as exc:
            # The ingest already committed. Surface materialization failure
            # separately; the last verified snapshot is still readable.
            logging.getLogger(__name__).warning("收盘选股快照未入队 (%s): %s", asset, exc)
            status[asset] = {"error": str(exc)}
    return status

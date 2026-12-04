from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import sqlite3

import polars as pl
import pytest

from app.services import theory_structure_store as cache
from app.services.three_theories import analyze_three_theories, analyze_theory_periods, _ANALYSIS_WORK


def test_structure_persistence_version_corruption_and_bounds(tmp_path,monkeypatch):
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(cache,"code_version",lambda:"a")
    monkeypatch.setattr(cache,"MAX_ENTRIES",2)
    calls=[]
    def compute():
        calls.append(1)
        return {"value":[1,2]}
    first=cache.cached_structure(repo,"first",compute)
    first["value"].clear()
    assert cache.cached_structure(repo,"first",compute)=={"value":[1,2]}
    assert len(calls)==1
    with sqlite3.connect(tmp_path/"research"/"theory-checkpoints.sqlite3") as conn:
        conn.execute("UPDATE structures SET payload=?", (b"broken",))
    assert cache.cached_structure(repo,"first",compute)=={"value":[1,2]}
    assert len(calls)==2
    monkeypatch.setattr(cache,"code_version",lambda:"b")
    cache.cached_structure(repo,"first",compute)
    cache.cached_structure(repo,"second",compute)
    assert len(calls)==4
    with sqlite3.connect(tmp_path/"research"/"theory-checkpoints.sqlite3") as conn:
        assert conn.execute("SELECT count(*) FROM structures").fetchone()[0]==2


def test_period_batch_and_persistent_results(tmp_path,monkeypatch):
    from app.services import three_theories as service
    monkeypatch.setattr(cache,"code_version",lambda:"test-version")
    _ANALYSIS_WORK.clear()
    start=date(2024,1,1)
    cutoff=date(2025,1,24)
    now=datetime(2025,1,24,16,tzinfo=ZoneInfo("Asia/Shanghai"))
    sessions=[d for d in service.visible_sessions("600000.SH",start,now) if start<=d<=cutoff]
    from math import sin
    rows=[{"date":d,"raw_open":p,"raw_high":p+1,"raw_low":p-1,
           "raw_close":p,"raw_volume":100.} for i,d in enumerate(sessions)
           for p in [20+sin(i/5)*2]]
    class Repo:
        store=SimpleNamespace(data_dir=tmp_path)
        reads=0
        def resolve_asset_type(self,symbol): return "stock"
        def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
            self.reads+=1
            return pl.DataFrame(rows)
    repo=Repo()
    result=dict(analyze_theory_periods(repo,"600000.SH",("day","week","month"),now,cutoff))
    assert repo.reads==1
    _ANALYSIS_WORK.clear()
    # Force disk reads rather than accepting the same process's hot results.
    original=service._calculate_prepared
    def unexpected(*args,**kwargs): raise AssertionError("expected persisted structure")
    monkeypatch.setattr(service,"_calculate_prepared",unexpected)
    for period in ("day","week","month"):
        assert analyze_three_theories(repo,"600000.SH",period,now,cutoff)==result[period]
    monkeypatch.setattr(service,"_calculate_prepared",original)
    _ANALYSIS_WORK.clear()
    rows[-1]["raw_close"]+=.1
    revised=analyze_three_theories(repo,"600000.SH","day",now,cutoff)
    assert revised["provenance"]["raw_daily_sha256"]!=result["day"]["provenance"]["raw_daily_sha256"]
    _ANALYSIS_WORK.clear()


def test_structure_hit_survives_writer_lock(tmp_path,monkeypatch):
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(cache,"code_version",lambda:"lock-test")
    assert cache.cached_structure(repo,"key",lambda:{"hit":1})=={"hit":1}
    def unexpected():
        pytest.fail("valid persistent cache hit must not require a write lock")
    with sqlite3.connect(tmp_path/"research"/"theory-checkpoints.sqlite3") as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert cache.cached_structure(repo,"key",unexpected)=={"hit":1}

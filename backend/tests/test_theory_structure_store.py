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


def test_cache_budget_migrates_and_accounts_for_replacement_and_rollback(tmp_path):
    from contextlib import closing
    from app.services.theory_checkpoints import _open, _SCHEMA_VERSION
    from app.services.theory_cache_budget import ensure_cache_budget, trim_cache

    root = tmp_path / "research"
    root.mkdir()
    path = root / "theory-checkpoints.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE checkpoints (key TEXT PRIMARY KEY, data TEXT NOT NULL, digest TEXT NOT NULL, touched INTEGER NOT NULL, size INTEGER NOT NULL)")
        conn.execute("INSERT INTO checkpoints VALUES ('old','a','a',1,10)")
        conn.execute("PRAGMA user_version=1")

    def check(conn):
        for table in ("checkpoints", "structures"):
            actual = conn.execute(f"SELECT count(*),coalesce(sum(size),0) FROM {table}").fetchone()
            saved = conn.execute("SELECT entries,bytes FROM theory_cache_budget WHERE name=?", (table,)).fetchone()
            assert saved == actual

    with closing(cache._connect(tmp_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (_SCHEMA_VERSION,)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            for table in ("checkpoints", "structures"):
                ensure_cache_budget(conn, table)
            check(conn)
            conn.execute("INSERT INTO checkpoints VALUES ('old','b','b',2,20) ON CONFLICT(key) DO UPDATE SET size=excluded.size")
            conn.execute("INSERT INTO checkpoints VALUES ('new','c','c',3,30)")
            conn.execute("INSERT INTO structures VALUES ('s',x'12','d',1,1)")
            check(conn)
            trim_cache(conn, "checkpoints", 1, 30)
            assert conn.execute("SELECT key FROM checkpoints").fetchall() == [("new",)]
            check(conn)
        with pytest.raises(RuntimeError), conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM checkpoints")
            conn.execute("UPDATE structures SET size=100 WHERE key='s'")
            check(conn)
            raise RuntimeError("transaction rollback")
        check(conn)
        assert conn.execute("SELECT key FROM checkpoints").fetchall() == [("new",)]
    with closing(_open(tmp_path)) as conn:
        check(conn)


def test_batch_cache_session_keeps_wal_and_reads_during_writer_transaction(tmp_path,monkeypatch):
    from contextlib import closing
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(cache, "code_version", lambda: "batch-wal")
    path = tmp_path / "research" / "theory-checkpoints.sqlite3"
    with cache.structure_cache_session(repo):
        assert cache.cached_structure(repo,"key",lambda:{"hit":1}) == {"hit":1}
        assert path.with_name(path.name + "-wal").is_file()
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE structures SET touched=touched+1")
            assert cache.read_structure(repo,"key") == {"hit":1}
            writer.rollback()
        assert path.with_name(path.name + "-wal").is_file()
    assert cache.read_structure(repo,"key") == {"hit":1}

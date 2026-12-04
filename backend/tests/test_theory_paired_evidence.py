from datetime import date, timedelta

import pytest

from app.services.theory_paired_evidence import evidence_pairs, summarize_evidence_pairs


def test_same_structure_opportunity_and_prefuture_guard():
    start = date(2025, 1, 6)
    dates = [start + timedelta(days=i) for i in range(10)]
    axis = {day:i for i,day in enumerate(dates)}
    future = [{"date":day,"close":102.} for day in dates[1:6]]
    point = {"anchor_date":"2025-01-03","direction":"up","method":"f1_first_points",
             "scope":"conditional_f1_L1","observed_at":dates[0].isoformat(),
             "evidence_known_at":dates[0].isoformat()}
    window = {"date":dates[2].isoformat(),"axis":"session_date","evidence_known_at":dates[1].isoformat()}
    forecast = {"selected":{"chan":point},"status":"available","observed_at":dates[0].isoformat(),
                "origin_close":100.,"gann_time":[window]}
    [row] = evidence_pairs(forecast,future,start,axis,set())
    assert row["a"] == 1 and row["b"] == 0  # future evidence withheld, opportunity retained
    window["evidence_known_at"]=dates[0].isoformat()
    seen=set()
    [row]=evidence_pairs(forecast,future,start,axis,seen)
    assert row["a"] == row["b"] == 1
    assert not evidence_pairs(forecast,future,start,axis,seen)
    assert not evidence_pairs(forecast,future[1:],start,axis,set())


def test_shared_market_blocks_and_insufficient_evidence():
    inputs=[{"family":"chan","segment":"holdout","symbol":str(i),"identity":[i],
             "session":i*40,"a":-1,"b":0,"gann_window":False} for i in range(40)]
    result=summarize_evidence_pairs(inputs)
    assert result["holdout/chan/40"]["p_value"]<.01
    assert result["holdout/chan/40"]["q_value"]>=result["holdout/chan/40"]["p_value"]
    assert result["holdout/chan/40"]["mean_delta"]==1
    assert result["tuning/chan/40"]["p_value"] is None
    assert summarize_evidence_pairs([{**r,"session":1} for r in inputs])["holdout/chan/40"]["p_value"] is None
    with pytest.raises(ValueError,match="重复"):
        summarize_evidence_pairs(inputs + inputs[:1])

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from chan import ConfirmedMove, confirm_level_up, track_center_lineage

from app.indicators.chan_center_exit import observe_center_exits


def exits(units, as_of):
    return observe_center_exits(units,as_of,"trend",track_center_lineage(units,as_of,"trend"))["events"]


def test_frozen_etf_departure_attempt_reenters_live_center():
    case=json.loads((Path(__file__).parent/"fixtures"/"chan_upstream_completed.json").read_text())["cases"][0]
    # These are the independently frozen pen-level annotations, not F1 output.
    units=[ConfirmedMove(str(i),"bi",r["direction"],
                         datetime.fromisoformat(r["start_dt"]),datetime.fromisoformat(r["end_dt"]),
                         r["start_ticks"]/1000,r["end_ticks"]/1000,r["low_ticks"]/1000,r["high_ticks"]/1000,
                         datetime.fromisoformat(r["confirmed_dt"])) for i,r in enumerate(case["units"])]
    role=case["roles"]["B"]
    leave=units[case["roles"]["c"]["unit"]]
    pull=units[case["roles"]["proof"]["unit"]]
    waiting=next(r for r in exits(units,leave.confirmed_dt) if r["leave_id"]==leave.move_id)
    assert waiting["status"]=="awaiting_first_pullback" and waiting["pull_extreme"] is None
    assert (waiting["zd"],waiting["zg"],waiting["dd"],waiting["gg"])==tuple(
        role[k]/1000 for k in ("zd","zg","dd","gg"))
    failed=next(r for r in exits(units,pull.confirmed_dt) if r["leave_id"]==leave.move_id)
    assert failed["leave_price"]==4.426 and failed["pull_extreme"]==4.320
    assert failed["status"]=="reentered_center" and failed["third_point_kind"] is None
    assert failed["resolved_at"]==str(pull.confirmed_dt)
    assert failed["gg"]==4.383
    assert confirm_level_up(units,pull.confirmed_dt,"trend")==[]


def scenario(prices, *, mirror=False, delay_center=False):
    if mirror:
        prices=[220-p for p in prices]
    start=datetime(2025,1,6,9,30,tzinfo=timezone.utc)
    times=[start+timedelta(minutes=15*i) for i in range(len(prices))]
    return [ConfirmedMove(str(i),"minor","up" if b>a else "down",
                          times[i],times[i+1],a,b,min(a,b),max(a,b),
                          times[i+1]+(timedelta(minutes=5) if i==2 and delay_center else timedelta()))
            for i,(a,b) in enumerate(zip(prices,prices[1:]))]


@pytest.mark.parametrize("mirror",[False,True])
@pytest.mark.parametrize(("pull","confirmed"),[(108,True),(109,True),(107,False)])
def test_first_completed_pullback_threshold_and_visibility(mirror,pull,confirmed):
    # First three completed units form [104,108], then price leaves to 118.
    units=scenario([108,100,110,104,118,pull],mirror=mirror)
    open_row=exits(units,units[3].confirmed_dt)[-1]
    assert open_row["status"]=="awaiting_first_pullback"
    assert open_row["resolved_at"] is None
    assert exits(units[:-1],units[3].confirmed_dt)==exits(units,units[3].confirmed_dt)
    later=exits(units,units[4].confirmed_dt)[-1]
    assert later["status"]==("confirmed_break" if confirmed else "reentered_center")
    assert later["third_point_kind"]==(("sell3" if mirror else "buy3") if confirmed else None)
    assert later["resolved_at"]==str(units[4].confirmed_dt)


def test_structural_exit_does_not_backdate_live_tradable_third_point():
    units=scenario([108,100,110,104,118,108],delay_center=True)
    event=exits(units,units[-1].confirmed_dt)[0]
    assert event["status"]=="confirmed_break"
    assert not event["center_known_at_departure_start"]
    assert event["third_point_kind"] is None


def test_confirmed_move_api_shares_center_exit_evidence():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.stock_analysis import router

    units=scenario([108,100,110,104,118,107])
    values=[]
    for unit in units:
        row=dict(unit._asdict())
        row.pop("level")
        for key in ("start_dt","end_dt","confirmed_dt"):
            row[key]=row[key].isoformat()
        values.append(row)
    app=FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        result=client.post("/api/stock-analysis/theories/chan-strict",json={
            "symbol":"600000.SH","price_basis":"raw","source_version":"fixture",
            "as_of":units[-1].confirmed_dt.isoformat(),"trend_level":"trend",
            "parent":{"level":"minor","units":values},
        })
        assert result.status_code==200,result.text
        assert result.json()["center_exit_evidence"]["events"][-1]["status"]=="reentered_center"


def test_reentry_must_be_followed_by_new_departure_and_break_is_not_repeated():
    units=scenario([108,100,110,104,118,107,121,108,123,109])
    resolved=exits(units,units[-1].confirmed_dt)
    assert [(r["leave_id"],r["pull_id"],r["status"],r["third_point_kind"]) for r in resolved]==[
        ("3","4","reentered_center",None),
        ("5","6","confirmed_break","buy3"),
    ]
    assert resolved[0]==exits(units,units[4].confirmed_dt)[0]


@pytest.mark.parametrize(("prices","kind","first_visible","expected","lower_ids"), [
    ([110,100,112,104,125,111,124,113,126,114],"expanded_up",6,(111,112),2),
    ([110,100,111,104,112,105,112,106,111,105],"reorganized",8,(105,111),1),
])
def test_center_transitions_freeze_upstream_bounds_without_promoting_move(prices, kind, first_visible, expected, lower_ids):
    from app.indicators.chan_center_exit import center_transitions

    units = scenario(prices)
    def get(i):
        return [r for r in center_transitions(track_center_lineage(units, units[i].confirmed_dt, "middle", "upper"))
                if r["kind"] == kind]
    assert get(first_visible - 1) == []
    now, = get(first_visible)
    # Two disjoint cores with peripheral intersection [111,112], or
    # three group ranges [100,111], [104,112], [105,112] whose intersection is [105,111].
    assert (now["zd"], now["zg"]) == expected
    assert now["level"] == "upper" and len(now["source_center_ids"]) == lower_ids
    assert now["confirmed_dt"] == str(units[first_visible].confirmed_dt)
    assert now["unit_ids"] == [str(i) for i in range(first_visible + 1)]
    assert get(len(units) - 1) == [now]

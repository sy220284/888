from datetime import date, datetime, timedelta

import pytest

from app.indicators.gann_intraday import extreme_order
from app.services.theory_price_basis import project_prices


def test_cutoff_adjustment_uses_only_effective_events_and_preserves_volume():
    days = [date(2025,1,i) for i in (1,2,3)]
    rows = [{"date":d, "open":p, "high":p, "low":p, "close":p, "volume":10} for d,p in zip(days,[10.,5.5,4.8])]
    events = [{"trade_date":days[1],"ex_factor":2.},{"trade_date":days[2],"ex_factor":1.25},
              {"trade_date":date(2025,1,4),"ex_factor":99.}]
    qfq, meta = project_prices(rows,events,"600000.SH",days[-1],"qfq")
    hfq, _ = project_prices(rows,events,"600000.SH",days[-1],"hfq")
    assert [r["close"] for r in qfq] == pytest.approx([4,4.4,4.8])
    assert [r["close"] for r in hfq] == pytest.approx([10,11,12])
    assert [r["volume"] for r in qfq] == [10]*3
    assert meta["events"] == 2
    assert project_prices(rows,events[:-1],"600000.SH",days[-1],"qfq") == (qfq,meta)
    with pytest.raises(ValueError,match="冲突"):
        project_prices(rows,events+[{"trade_date":days[1],"ex_factor":3.}],"600000.SH",days[-1],"qfq")


def test_minute_extreme_order_needs_separate_unique_order_and_complete_session():
    first = datetime(2025,1,2,9,30)
    second = datetime(2025,1,2,13)
    minutes = [{"datetime":start+timedelta(minutes=i),"high":105,"low":103}
               for start in (first,second) for i in range(120)]
    minutes[10]["high"] = 110
    minutes[200]["low"] = 100
    day = {"date":"2025-01-02","high":110,"low":100}
    assert extreme_order(day,minutes)["order"] == "high_then_low"
    assert extreme_order(day,minutes[1:])["order"] is None
    minutes[200]["high"] = 110
    assert extreme_order(day,minutes)["status"] == "intrabar_order_unknown"


def test_adjustment_requires_a_record_effective_by_the_cutoff():
    day = date(2025, 1, 2)
    rows = [{"date": day, "open": 10., "high": 10., "low": 10., "close": 10., "volume": 10}]
    with pytest.raises(ValueError, match="没有复权因子记录"):
        project_prices(rows, [], "600000.SH", day, "qfq")
    with pytest.raises(ValueError, match="没有复权因子记录"):
        project_prices(rows, [{"trade_date":day+timedelta(days=1),"ex_factor":2.}], "600000.SH", day, "hfq")
    result, evidence = project_prices(rows, [{"trade_date": day, "ex_factor": 1.}], "600000.SH", day, "qfq")
    assert result == rows
    assert evidence["events"] == 1

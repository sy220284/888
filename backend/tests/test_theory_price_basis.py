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
    minutes = [{"datetime":start+timedelta(minutes=i),"high":105,"low":103,"open":104,"close":104}
               for start in (first,second) for i in range(120)]
    minutes[10]["high"] = 110
    minutes[200]["low"] = 100
    day = {"date":"2025-01-02","high":110,"low":100,"open":104,"close":104}
    assert extreme_order(day,minutes)["order"] == "high_then_low"
    assert extreme_order(day,minutes[1:])["order"] is None
    assert extreme_order({**day, "open": 103}, minutes)["order"] is None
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


@pytest.mark.parametrize("mode", ["qfq","hfq"])
def test_columnar_projection_matches_existing_pipeline_bit_for_bit(mode):
    import polars as pl
    from math import prod
    from random import Random
    from app.indicators.pipeline import _apply_adj_factor
    rng=Random(221204)
    origin=date(2000,1,1)
    symbol="600000.SH"
    days=[origin+timedelta(days=i) for i in range(2000)]
    rows=[]
    for day in days:
        price=rng.uniform(1,200)
        rows.append({"date":day,"open":price,"high":price*1.02,"low":price*.98,
                     "close":price*1.005,"volume":rng.randrange(100000)})
    events=[{"trade_date":origin-timedelta(days=2),"ex_factor":1.00003}]
    events.extend({"trade_date":d,"ex_factor":rng.uniform(.92,1.15)} for d in days[::31])
    rng.shuffle(events)
    rng.shuffle(rows)
    records=[{"symbol":symbol,**row} for row in events]
    old=_apply_adj_factor(pl.DataFrame([{**row,"symbol":symbol} for row in rows]),pl.DataFrame(records))
    fields=("open","high","low","close")
    if mode=="hfq":
        total=prod(row["ex_factor"] for row in events)
        old=old.with_columns([pl.col(key)*total for key in fields])
    expected=old.select("date",*fields,"volume").to_dicts()
    actual,_=project_prices(rows,events,symbol,days[-1],mode)
    assert actual==expected


@pytest.mark.parametrize("mode", ["qfq", "hfq"])
def test_market_adjustment_preserves_exact_kernel_and_isolates_invalid_securities(mode):
    from app.services import theory_price_basis as basis
    from random import Random
    from app.indicators.pipeline import _apply_adj_factor
    import polars as pl
    from math import prod
    rng = Random(1224)
    days = [date(2025,1,1)+timedelta(days=i) for i in range(180)]
    inputs, expected = {}, {}
    for index in range(7):
        symbol = f"{600000+index}.SH"
        rows = [{"date": d, "open": p, "high": p*1.01, "low": p*.98, "close": p,
                 "volume": None if i%11==0 else 100.0}
                for i,d in enumerate(days[index:]) for p in [rng.uniform(1,100)]]
        events = [{"trade_date": d, "ex_factor": rng.uniform(.8,1.2)} for d in days[::17+index]]
        rng.shuffle(events)
        inputs[symbol] = rows, events
        records = [{"symbol":symbol, **event} for event in events]
        old = _apply_adj_factor(pl.DataFrame([{**r,"symbol":symbol} for r in rows]),pl.DataFrame(records))
        if mode == "hfq":
            old = old.with_columns([pl.col(key)*prod(r["ex_factor"] for r in events) for key in basis.OHLC])
        expected[symbol] = old.select("date", *basis.OHLC, "volume").to_dicts()
    inputs["bad"] = (rows, [{"trade_date":days[0],"ex_factor":0.0}])
    results, errors = basis.project_prices_batch(inputs, days[-1], mode)
    assert {symbol: value[0] for symbol,value in results.items()} == expected
    assert set(errors) == {"bad"}

@pytest.mark.parametrize("size", [1, 2, 3, 7, 8, 17, 420])
@pytest.mark.parametrize("mode", ["qfq", "hfq"])
def test_staircase_projection_preserves_scalar_and_vector_rounding(size, mode):
    from random import Random
    from math import prod
    import polars as pl
    from app.indicators.pipeline import _apply_adj_factor

    rng = Random(854)
    symbol = "600000.SH"
    start = date(2020, 1, 1)
    days = [start + timedelta(days=i) for i in range(size)]
    rows = [{"date": day, "open": price, "high": price * 1.01,
             "low": price * .99, "close": price, "volume": None}
            for day in days for price in [rng.uniform(1, 200)]]
    events = [{"trade_date": start-timedelta(days=1), "ex_factor": .86234589}]
    events += [{"trade_date": day, "ex_factor": rng.uniform(.9, 1.1)} for day in days[::3]]
    expected = _apply_adj_factor(pl.DataFrame([{"symbol":symbol, **row} for row in rows]),
                                  pl.DataFrame([{"symbol":symbol, **event} for event in events]))
    fields = ("open", "high", "low", "close")
    if mode == "hfq":
        total = prod(event["ex_factor"] for event in events)
        expected = expected.with_columns([pl.col(key)*total for key in fields])
    actual, _ = project_prices(rows, events, symbol, days[-1], mode)
    assert actual == expected.select("date", *fields, "volume").to_dicts()

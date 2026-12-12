from datetime import datetime, timedelta
from fractions import Fraction
from random import Random

from chan.kiss import find_kisses
from chan.ma_points import ma_observation_features, ma_point_state, find_ma_points
from chan.sector import ma_strength_class, classify_ma_strength, MA_PERIODS
from chan.strength import avg_strength_state, find_ma_bc, sma_series
from chan.zhongyin import boll_features, boll_bands, boll_events, boll_bs1_hints


def test_shared_features_match_independent_consumers():
    rng = Random(20261204)
    for length in (1, 9, 10, 20, 420):
        rows = []
        for i in range(length):
            close = rng.uniform(5, 100)
            day = datetime(2025,1,1)+timedelta(days=i)
            rows.append({"dt":day, "closed_dt":day, "available_dt":day,
                         "open":close,"close":close,"low":close*.98,"high":close*1.02,
                         "volume":rng.uniform(0,1e6)})
        closes = [r["close"] for r in rows]
        short,long = sma_series(closes,5),sma_series(closes,10)
        for known in (True, False):
            features = ma_observation_features(rows,rows[-1]["dt"],volume_known=known)
            assert features["short"] == short and features["long"] == long
            assert features["warning"] == ma_point_state(rows,rows[-1]["dt"])
            assert [p for p in features["points"] if known or p.kind.startswith(("ma_buy1","ma_sell1"))] == [
                p for p in find_ma_points(rows,rows[-1]["dt"],max_volume_ratio=2.0 if known else None)
                if known or p.kind.startswith(("ma_buy1","ma_sell1"))]
            volumes = [r["volume"] for r in rows] if known else None
            assert [k.to_dict() for k in features["kisses"]] == [k.to_dict() for k in find_kisses(short,long,volumes)]
            assert features["divergence"] == find_ma_bc(short,long)
            assert features["average_divergence"] == find_ma_bc(short,long,True)
            state = avg_strength_state(short,long)
            assert (features["strength"].to_dict() if features["strength"] else None) == (state.to_dict() if state else None)
        assert boll_features(closes) == (boll_bands(closes),boll_events(closes),boll_bs1_hints(closes))


def test_exact_rebound_mean_and_first_conquest_match_full_reference():
    rng = Random(981)
    for missing in (False, True):
        values = [rng.uniform(1,100) for _ in range(420)]
        if missing:
            values[230] = None
        lines = {n:[float(sum((Fraction(str(v)) for v in values[i-n+1:i+1]),Fraction(0))/n)
                    if i>=n-1 and None not in values[i-n+1:i+1] else None for i in range(len(values))]
                 for n in MA_PERIODS}
        for start in (0, 220, 419, 420):
            for confirm in (1, 3):
                assert ma_strength_class(values,start,confirm=confirm) == classify_ma_strength(values,lines,start,confirm)
        if not missing:
            for period in (5,13,233):
                assert sma_series(values,period) == lines[period]

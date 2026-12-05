from fractions import Fraction
from random import Random

from chan.strength import sma_series, _finite_price_prefix, _finite_price_sma


def test_exact_price_prefix_matches_independent_decimal_windows():
    rng = Random(20261204)
    values = [rng.randrange(-10000, 10000) / 1000 for _ in range(150)]
    values += [1e-200, 1e100, -1e100, 0.0, 1.0000000000000002]
    for n in (1, 2, 5, 10, 20, 60, len(values), len(values)+1):
        expected = [None if i < n-1 else float(sum(
            (Fraction(str(v)) for v in values[i-n+1:i+1]), Fraction(0))/n)
            for i in range(len(values))]
        assert sma_series(values,n) == expected


def test_sma_reuses_exact_prefix_and_does_not_share_mutable_result():
    _finite_price_prefix.cache_clear()
    _finite_price_sma.cache_clear()
    values = [10.1, 10.2, 10.3, 10.4]
    first = sma_series(values,2)
    first[-1] = -999
    assert sma_series(values,2)[-1] == 10.35
    sma_series(values,3)
    assert _finite_price_prefix.cache_info().hits == 1
    values[-1] = 11.4
    assert sma_series(values,2)[-1] == 10.85
    assert _finite_price_prefix.cache_info().misses == 2


def test_missing_and_nonfinite_keep_existing_semantics():
    import math
    assert sma_series([1.0, float("inf"), 2.0], 2)[1:] == [float("inf"),float("inf")]
    assert math.isnan(sma_series([1.0,float("nan"),2.0],2)[-1])


def test_exact_sma_cache_distinguishes_decimal_text_of_equal_int_and_float():
    value=1e23
    integer=int(value)
    assert value == integer and Fraction(str(value)) != Fraction(str(integer))
    values_float=[value,-integer]
    values_int=[integer,-integer]
    assert sma_series(values_float,2)[-1] == float((Fraction(str(value))-integer)/2)
    assert sma_series(values_int,2)[-1] == 0.0

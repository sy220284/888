"""Exact integer-grid geometry agrees with the Fraction rule oracle."""
from fractions import Fraction
from itertools import product, pairwise
from random import Random

from app.indicators.elliott_grammar import child_templates, geometry


def fraction_oracle(kind, prices, times=None, extrema=None):
    """Exact price ratios and line intersections, with explicit interval extrema."""
    def exact(value):
        return value if isinstance(value, Fraction) else Fraction(str(value))

    p = tuple(exact(x) for x in prices)
    n = len(p)-1
    if not child_templates(kind,n) or any(x <= 0 for x in p):
        return {"status":"invalid","reason":"shape_length_or_price"}
    t = tuple(range(len(p))) if times is None else tuple(times)
    if len(t) != len(p) or any(a >= b for a,b in pairwise(t)):
        return {"status":"invalid","reason":"time_order"}
    sign = 1 if p[1]>p[0] else -1
    q = tuple(sign*x for x in p)
    lengths = tuple((b-a)*(1 if i%2==0 else -1) for i,(a,b) in enumerate(pairwise(q)))
    if any(x <= 0 for x in lengths):
        return {"status":"invalid","reason":"direction_order"}
    ranges = [tuple(sorted((a,b))) for a,b in pairwise(q)]
    if extrema is not None:
        if len(extrema)!=n:
            raise ValueError("每段均须提供极值")
        ranges = [tuple(sorted((sign*exact(lo), sign*exact(hi)))) for lo,hi in extrema]
        if any(lo>min(a,b) or hi<max(a,b) for (lo,hi),(a,b) in zip(ranges,pairwise(q),strict=True)):
            raise ValueError("区间极值必须覆盖端点")
    lo = [x[0] for x in ranges]
    hi = [x[1] for x in ranges]
    def invalid(reason):
        return {"status":"invalid","reason":reason}
    def line(a,b,x):
        return q[a]+(q[b]-q[a])*Fraction(x-t[a],t[b]-t[a])
    status, subtype = "geometry_pass", None
    if kind in ("I","L","E"):
        if lo[1]<=q[0] or lo[3]<=q[2] or q[3]<=q[1]:
            return invalid("EW-R01:retracement_or_wave3_endpoint")
        # Rational oracle for the order of absolute logarithmic lengths.
        ratios = [max(p[i], p[i+1]) / min(p[i], p[i+1]) for i in (0,2,4)]
        if ratios[1]<=min(ratios[0],ratios[2]):
            return invalid("EW-R01:wave3_not_strictly_longer")
        if kind=="I":
            if lo[3]<=hi[0]:
                return invalid("EW-R01:wave1_wave4_overlap")
            if q[5]<=q[3]:
                subtype="touch" if q[5]==q[3] else "short"
                if hi[4]>q[3]:
                    subtype,status="terminal_extreme_differs","review_only"
            else:
                subtype="regular"
        else:
            if not q[0]<lo[3]<hi[0]:
                return invalid("EW-R03:diagonal_overlap")
            g0=line(1,3,t[2])-line(2,4,t[2])
            g1=line(1,3,t[5])-line(2,4,t[5])
            if min(g0,g1)<=0:
                return invalid("EW-R03:crossed_wedge")
            if g1<g0 and lengths[0]>lengths[2]>lengths[4] and lengths[1]>lengths[3]:
                subtype="contracting"
            elif g1>g0 and lengths[0]<lengths[2]<lengths[4] and lengths[1]<lengths[3]:
                subtype="expanding"
                if kind=="E":
                    status="review_only"
            else:
                return invalid("EW-R03:wedge_shape")
            if q[5]<=q[3]:
                status="review_only"
    elif kind=="Z":
        if lo[1]<=q[0]:
            return invalid("EW-R04:B_origin")
        subtype="regular" if q[3]>q[1] else "short_C"
        if subtype!="regular":
            status="review_only"
    elif kind=="F":
        b=lengths[1]/lengths[0]
        if b<Fraction(9,10):
            return invalid("EW-R05:B_retracement_below_90_percent")
        if q[3]>q[1]:
            subtype="expanded" if b>1 else "regular"
        elif b>1 and q[0]<q[3]<q[1]:
            subtype,status="running","review_only"
        else:
            subtype,status="unresolved","review_only"
        if (q[2]>=q[0] and lo[1]<q[0]):
            status="review_only"
    elif kind=="T":
        g0=line(1,3,t[2])-line(2,4,t[2])
        g1=line(1,3,t[5])-line(2,4,t[5])
        if min(g0,g1)<=0 or q[5]<=q[0] or any(
                min(hi[i],hi[i+2])<=max(lo[i],lo[i+2]) for i in range(3)):
            return invalid("EW-R06:triangle_geometry")
        if q[3]<q[1] and q[2]<=q[4]<q[5]<q[3]:
            subtype="barrier" if q[2]==q[4] else "contracting"
        elif q[3]>q[1] and q[4]<q[2] and q[5]>q[3]:
            subtype="expanding"
        else:
            return invalid("EW-R06:triangle_variant")
    elif kind in ("MZ","CMB"):
        if q[-1]<=q[0]:
            return invalid("EW-R07:net_correction")
        subtype="double" if n==3 else "triple"
        if kind=="CMB" and n==5:
            status="review_only"
    return {"status":status,"subtype":subtype,"direction":"up" if sign>0 else "down",
            "running_triangle":kind=="T" and q[2]<q[0]}



def test_integer_grid_matches_fraction_geometry():
    rng = Random(20261203)
    for kind,n in product(("I","L","E","Z","F","T","MZ","CMB"), (3,5)):
        for _ in range(160):
            p = [Fraction(rng.randrange(1,100000), rng.choice((100,1000,10000,7)))]
            sign = rng.choice((-1,1))
            for i in range(n):
                p.append(p[-1]+sign*(-1)**i*Fraction(rng.randrange(1,5000),rng.choice((100,1000,10000,7))))
            t = [0]
            for i in range(n):
                t.append(t[-1]+rng.randrange(1,20))
            ranges = [(min(a,b)-Fraction(rng.randrange(5),100),max(a,b)+Fraction(rng.randrange(5),100)) for a,b in pairwise(p)]
            assert geometry(kind,p,t,ranges) == fraction_oracle(kind,p,t,ranges)
            assert geometry(kind,p,t) == fraction_oracle(kind,p,t)

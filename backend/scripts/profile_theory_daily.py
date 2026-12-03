import sys,cProfile,pstats
from datetime import date,datetime
from zoneinfo import ZoneInfo
from app.services.theory_archive import Archive,ReplayRepo,archive_symbol
from app.services.three_theories import analyze_three_theories
from app.indicators.chan_compiled import _stroke_events
import numpy as np
archive=Archive(sys.argv[1])
d=date(2026,9,30)
now=datetime.combine(d,datetime.min.time().replace(hour=16),ZoneInfo("Asia/Shanghai"))
# Compile before profiling steady-state first-seen observations.
_stroke_events(np.array([1.]),np.array([.9]),np.empty(0),81)
for s in ("SH600519","SZ000001","SZ300750"):
    rows,events=archive.load(s)
    symbol=archive_symbol(s)
    repo=ReplayRepo(symbol,rows,events,d)
    prof=cProfile.Profile()
    prof.enable()
    analyze_three_theories(repo,symbol,"day",now,d,price_basis="qfq")
    prof.disable()
    print("PROFILE",symbol)
    pstats.Stats(prof).sort_stats("cumulative").print_stats(40)
    pstats.Stats(prof).sort_stats("time").print_stats(30)

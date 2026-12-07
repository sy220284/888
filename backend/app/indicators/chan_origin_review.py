"""Alternative conditional origins, replaying actual frozen segment arrivals."""
from collections import defaultdict
from itertools import groupby

from app.indicators.chan_f1 import analyze_movement_levels, freeze_f1
from chan.xd import XD


def review_origins(evidence, inputs, *, limit=16):
    result={"status":"insufficient_segments","evaluated_origins":0,
            "eligible_origins":max(0,len(evidence)-2),"candidates":[],
            "consensus_levels":[],"scope":"conditional_origin_hypotheses"}
    if len(evidence)<4 or not inputs:
        return result
    axis={str(row["dt"]):(i,row["dt"]) for i,row in enumerate(inputs)}
    segments=[]
    arrivals=[]
    for row in evidence:
        i,a=axis[row["start"][0]]
        j,b=axis[row["end"][0]]
        _,known=axis[row["confirmed_dt"]]
        _,proof=axis[row["evidence_dt"]]
        segments.append(XD(row["direction"],(a,row["start"][1],i),(b,row["end"][1],j),
                           row["mode"],row["gg"],row["dd"],True,
                           row["evidence_end_index"],proof))
        arrivals.append(known)
    if any(a>b for a,b in zip(arrivals,arrivals[1:])):
        raise ValueError("confirmed segment arrival order is not monotonic")
    starts=list(range(len(segments)-2))
    if len(starts)>limit:
        starts=sorted({round(i*(len(starts)-1)/(limit-1)) for i in range(limit)})
    supporters=defaultdict(list)
    chains=[]
    def key(move):
        return (move.kind,move.direction,tuple(move.unit_ids))
    for start in starts:
        batches=[]
        for known,group in groupby(range(start,len(segments)),key=arrivals.__getitem__):
            stop=list(group)[-1]+1
            batches.append((known,segments[start:stop]))
        moves,_,status=freeze_f1(batches)
        result["candidates"].append({"origin":str(segments[start].start_dt),
                                     "known_at":str(arrivals[start]),"status":status,
                                     "movement_count":len(moves),
                                     "last_end":str(moves[-1].end_dt) if moves else None})
        chains.append(moves)
        for move in moves:
            supporters[key(move)].append(move)
    result["evaluated_origins"]=len(starts)
    result["observed_at"]=str(inputs[-1]["dt"])
    options={}
    for chain in chains:
        run=[]
        for move in chain:
            votes=supporters[key(move)]
            if len(votes)<2:
                run=[]
                continue
            common=sorted(votes,key=lambda item:item.confirmed_dt)[1]
            if run and (run[-1].end_dt != common.start_dt or
                        run[-1].end_price != common.start_price or
                        run[-1].confirmed_dt>common.confirmed_dt):
                run=[]
            run.append(common)
            options[tuple(key(x) for x in run)]=list(run)
    if not options:
        result["status"]="no_common_closed_movement"
        return result
    rank=lambda chain:(chain[-1].end_dt,len(chain))
    best_rank=max(rank(chain) for chain in options.values())
    best=[chain for chain in options.values() if rank(chain)==best_rank]
    if len(best)!=1:
        result["status"]="ambiguous_common_chain"
        return result
    result["status"]="common_conditional_chain"
    result["consensus_levels"]=analyze_movement_levels(best[0],inputs)
    result["consensus_support"]=[{"move_id":move.move_id,"origins":len(supporters[key(move)])}
                                 for move in best[0]]
    return result

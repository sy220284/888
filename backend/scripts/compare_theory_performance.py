import json,sys
from pathlib import Path
from statistics import median
from collections import Counter
root=Path(sys.argv[1])
versions={}
for name in ("old","new"):
    rows={}
    reports=[json.loads(p.read_text()) for p in root.rglob(name+"-*.json")]
    if sorted(x["shard"] for x in reports)!=list(range(15)):
        raise SystemExit("missing or duplicate shards "+name)
    coverage=Counter()
    for x in reports:
        coverage.update(x["coverage"])
        for m in x["performance"]:
            key=(m["symbol"],m["cutoff"],m["period"])
            if key in rows: raise ValueError("duplicate "+str(key))
            rows[key]=m
    if coverage["analysis_error"] or coverage["load_error"] or coverage["attempted"]!=len(rows):
        raise SystemExit("incomplete coverage "+name)
    versions[name]=(rows,dict(coverage))
old,new=versions["old"][0],versions["new"][0]
if old.keys()!=new.keys(): raise SystemExit("unmatched observations")
diffs=[{"observation":k,"fields":sorted(f for f in old[k]["hashes"].keys()|new[k]["hashes"].keys()
       if old[k]["hashes"].get(f)!=new[k]["hashes"].get(f))} for k in sorted(old) if old[k]["hashes"]!=new[k]["hashes"]]
def stats(x):
    v=sorted(x)
    return {"median":median(v),"p95":v[min(len(v)-1,int(.95*len(v)))],"max":max(v)}
result={"calls":len(old),"coverage":{k:v[1] for k,v in versions.items()},"mismatches":len(diffs),"differences":diffs,
        "periods":{p:{name:{f:stats([x[f] for k,x in rows.items() if k[2]==p]) for f in ("seconds","warm_seconds")}
                      for name,(rows,_) in versions.items()} for p in ("day","week","month")}}
Path("paired-summary.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps({**result,"differences":diffs[:15]},ensure_ascii=False))
if diffs: raise SystemExit("exact payload equivalence failed")

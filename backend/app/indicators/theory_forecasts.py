"""Production forward evidence contract shared by the page, CLI and benchmark.

No probability is assigned to a guideline score. Distinguish strict/conditional
structures, continuation proxies and independent geometry families. A forecast
has an observation time, actual close origin, source anchor and a replacement
or invalidation boundary where available. No subsequent market data enters.
"""
from datetime import date, datetime
from math import isfinite

from app.indicators.elliott_governance import choose_active_group
from app.indicators.gann import (
    calibrate_swing_speed,
    gann_geometry,
    gann_swing_indicator,
    price_time_squares,
)
from app.indicators.gann_original import anniversaries, price_divisions
from app.market_time import CN_TZ


def _joint_price_evidence(direction, chan, gann, price_overlaps):
    """Time-window overlap is context only and never ratifies a forecast."""
    if any(item and item["direction"] != direction for item in (chan, gann)):
        return "conflict"
    confirmed_chan = bool(chan and chan["scope"].startswith("conditional_f1_"))
    confirmed_gann = bool(gann and gann["method"].endswith("_structural_break_direction"))
    return "conditional_confluence" if confirmed_chan and confirmed_gann and price_overlaps else "partial_evidence"


def build_forecast(payload,active_counts,context,post_bars,*,gap=False,sessions=(),swing_states=None,include_gann=True,screen_only=False):
    bars=payload["bars"]
    period=payload["period"]
    cutoff=payload["cutoff"]
    minute=period=="minute"

    def moment(label):
        if not minute:
            return date.fromisoformat(str(label)[:10])
        value=datetime.fromisoformat(str(label))
        return value if value.tzinfo is not None else value.replace(tzinfo=CN_TZ)

    last=bars[-1]
    origin=(post_bars[-1] if post_bars else last)
    close=float(origin["close"])
    observed_at=origin["date"] if minute else cutoff
    observed=moment(observed_at)
    if gap or (period!="minute" and origin["date"][:10]!=cutoff[:10]):
        return {"version":"forward-evidence-v1","status":"unavailable","reason":"missing_observation_session_or_gap",
                "observed_at":observed_at,"origin_date":origin["date"],"origin_close":close,"period":period,
                "chan":[],"elliott":[],"gann":[],"gann_geometry":[],"gann_time":[],
                "selected":{"chan":None,"elliott":None,"gann":None},"agreement":{"directions":{},"status":"insufficient"}}
    def result(source,method,direction,anchor,known,*,targets=(),invalidation=None,scope="conditional",duration=None,trigger=None):
        if direction not in ("up","down") or not anchor or not known or not moment(anchor) <= moment(known) <= observed:
            return None
        d=1 if direction=="up" else -1
        clean=sorted({float(p) for p in targets if p is not None and isfinite(float(p)) and float(p)>0 and d*(float(p)-close)>0},key=lambda p:abs(p-close))
        if invalidation is not None and (not isfinite(float(invalidation)) or d*(close-float(invalidation))<=0):
            return None
        return {"source":source,"method":method,"direction":direction,"anchor_date":anchor,
                "evidence_known_at":known,"observed_at":observed_at,"origin_close":close,
                "targets":clean,"invalidation":invalidation,"scope":scope,"duration_reference":duration,
                "trigger":trigger}
    chan=payload.get("chan") or {}
    candidates=[]
    # Strict F1 ancestry point chains have actual confirmation timestamps;
    # the MACD-origin chain remains explicitly conditional.
    levels=(chan.get("f1") or {}).get("levels",[])
    earliest=moment(bars[-min(5,len(bars))]["date"])
    timed_bars = None
    def still_valid(direction,when,price):
        nonlocal timed_bars
        if direction not in ("up","down"):
            return False
        if timed_bars is None:
            timed_bars = [(moment(b["date"]),b) for b in (*bars,*post_bars)]
        anchor=moment(when)
        return not any((b["low"]<=price if direction=="up" else b["high"]>=price)
            for stamp,b in timed_bars if anchor < stamp <= observed)
    for level in levels:
        chain=level.get("next_level_points") or {}
        for kind in ("first_points","second_points","third_points"):
            for point in chain.get(kind,[]):
                known=point.get("confirmed_dt")
                if not known or moment(known)<earliest:
                    continue
                direction="up" if str(point["kind"]).startswith("buy") else "down" if str(point["kind"]).startswith("sell") else None
                if not still_valid(direction,point["dt"],point["price"]):
                    continue
                candidate=result("chan","f1_"+kind,direction,str(point["dt"]),str(known),
                                 invalidation=point["price"],scope="conditional_f1_"+str(level["level"]),
                                 trigger={"date":str(known),"price":point["price"]})
                if candidate:
                    candidates.append(candidate)
    # Ordinary pen points have no independent first-confirmation ledger.
    # The earliest assertion is the actual observation cutoff.
    for key,direction in (("buy_points","up"),("sell_points","down")):
        for point in chan.get(key,[]):
            if moment(point["dt"])>=earliest and still_valid(direction,point["dt"],point["price"]):
                candidate=result("chan","pen_point_"+str(point["type"]),direction,str(point["dt"]),observed_at,
                                 invalidation=point["price"],scope="observed_pen_candidate",
                                 trigger={"date":observed_at,"price":point["price"]})
                if candidate:
                    candidates.append(candidate)
    candidates.sort(key=lambda r:(r["scope"].startswith("conditional_f1"),moment(r["evidence_known_at"]),moment(r["anchor_date"])),reverse=True)
    # Do not assume pen direction itself proves reversal; separate proxy.
    tail=chan.get("tail_state") or {}
    proxy=result("chan","pen_continuation",tail.get("pen_direction"),str(tail.get("endpoint") or last["date"]),observed_at,scope="continuation_proxy") if tail.get("status")=="observed_pen_candidate" else None
    if proxy:
        candidates.append(proxy)
    active=list(active_counts.get(period,[]))
    selection, selection_status = choose_active_group(active, list(range(len(active))))
    if context:
        context_count = next((row for row in context["counts"] if row["period"] == period), None)
        if context_count is not None:
            selection = context_count["candidate_index"]
            selection_status = context_count.get("selection_status", "primary" if selection is not None else "unavailable")
    ordered = list(range(len(active)))
    if selection is not None and 0 <= selection < len(active):
        ordered = [selection, *(i for i in ordered if i != selection)]
    waves=[]
    wave_primary = None
    selected_watch = False
    for index in ordered:
        item = active[index]
        candidate=result("elliott","active_"+item["active_leg"],item["forecast_direction"],item["points"][-1]["date"],
                         item["known_from"],targets=[x["price"] for x in item["targets"]],invalidation=item["invalidation"],
                         scope="active_conditional",duration=item["duration_reference"],
                         trigger={"date":item["known_from"],"price":item["points"][-1]["price"]})
        if candidate and candidate["targets"]:
            wave={**candidate,"pattern":item["pattern"],"radius":item["radius"],
                          "points":item["points"],"structural_boundary":item["structural_boundary"]}
            if item["pattern"] == "推动浪进行中":
                # Archive replay showed an adverse target-vs-invalidation
                # balance in both annual time splits. Keep its geometry
                # visible, but withhold the automatic directional vote.
                wave.update(scope="structure_watch", decision_status="observation_only")
            if item.get("extension_targets"):
                wave["extension_targets"]=item["extension_targets"]
            waves.append(wave)
            if index == selection:
                if wave["scope"] == "structure_watch":
                    selected_watch = True
                else:
                    wave_primary = wave
    # Structural governance and executable forecast are different decisions.
    # Preserve a withheld primary's identity without promoting an alternate.
    if selection_status == "primary" and wave_primary is None:
        selection_status = "watch_only" if selected_watch else "no_valid_projection"
    indicators = {}
    if include_gann:
        indicators = payload.get("gann_trend_indicators") or swing_states or {
            name: gann_swing_indicator(bars, days) for name, days in (("minor", 1), ("main", 3))
        }
    gs=[]
    for name in ("main","minor"):
        indicator = indicators.get(name)
        if indicator is None:
            continue
        for state in ("structural_break_direction","direction"):
            direction=indicator.get(state)
            last_turn=indicator["turns"][-1] if indicator["turns"] else None
            if not last_turn:
                continue
            # Anchor a proposed stop to the relevant most recent confirmed
            # opposite extreme, not an arbitrary price on the other side.
            kind="bottom" if direction=="up" else "top"
            opposite=next((p for p in reversed(indicator["turns"]) if p["kind"]==kind),None)
            invalid=opposite["price"] if opposite else None
            if opposite and any((b["low"]<=invalid if direction=="up" else b["high"]>=invalid)
                                for b in [*bars,*post_bars] if b["date"]>opposite["date"]):
                continue
            if state=="structural_break_direction":
                event=next((b for b in reversed(indicator["breaks"]) if b["direction"]==direction),None)
                known=event["date"] if event else None
                trigger={"date":event["date"],"price":event["level"]} if event else None
            else:
                known=indicator["direction_known_at"]
                trigger={"date":known,"price":last_turn["price"]} if known else None
            # The protection anchor may be newer than the original state event.
            # Publish the first time the *complete* candidate was observable.
            if known and opposite and moment(opposite["confirmed_at"]) > moment(known):
                known=opposite["confirmed_at"]
            item=result("gann",name+"_"+state,direction,(opposite or last_turn)["date"],known,
                        invalidation=invalid,scope="trend_state_proxy",trigger=trigger)
            if item:
                gs.append(item)
    # Do not manufacture agreement by converting level-only geometry to a
    # directional vote. Preserve individual directions and conflicts.
    # Do not silently replace a withheld first choice with a lower-ranked one.
    selected={"chan":candidates[0] if candidates else None,"elliott":wave_primary,"gann":gs[0] if gs else None}
    directions={name:item["direction"] for name,item in selected.items() if item}
    votes=list(directions.values())
    verdict="unanimous" if len(votes)==3 and len(set(votes))==1 else "conflict" if len(set(votes))>1 else "partial_agreement" if len(votes)>=2 else "insufficient"
    if screen_only:
        return {"status": "available", "observed_at": observed_at, "origin_date": origin["date"],
                "selected": selected, "agreement": {"directions": directions, "status": verdict},
                "elliott_selection_status": selection_status}
    g=payload.get("gann")
    timing=[]
    geometry=[]
    axes={b["date"]:i for i,b in enumerate(bars)}
    anchor_geometries=[]
    if g:
        anchor_geometries.append(("manual" if g["anchor"].get("mode")=="manual" else "pivot",g))
    for name in ("main","minor"):
        if name not in indicators:
            continue
        turns=indicators[name]["turns"]
        for kind in ("top","bottom"):
            p=next((row for row in reversed(turns) if row["kind"]==kind),None)
            if p is None or p["date"] not in axes or p["confirmed_at"] not in axes:
                continue
            index,known_index=axes[p["date"]],axes[p["confirmed_at"]]
            known_turns=[row for row in turns if row["confirmed_at"]<=p["confirmed_at"] and row["date"]<=p["date"]][-7:]
            calibration = calibrate_swing_speed([(axes[row["date"]],row["price"]) for row in known_turns],
                                                known_at=p["confirmed_at"])
            if calibration is None:
                continue
            scale, band = calibration
            direction=1 if kind=="bottom" else -1
            if any((b["low"]<p["price"] if direction==1 else b["high"]>p["price"]) for b in [*bars[index+1:],*post_bars]):
                continue
            item=gann_geometry(bars,index,p["price"],direction,scale,sessions,bar_only=period=="minute",
                               scale_basis="median_recent_swing_speed",
                                swing_iqr=band)
            item["anchor"]["confirmed_at"]=p["confirmed_at"]
            pair={("low" if kind=="bottom" else "high"):{"index":index,"price":p["price"],"known_index":known_index}}
            opposite=next((row for row in reversed(known_turns) if row["kind"]!=kind),None)
            if opposite:
                pair["high" if kind=="bottom" else "low"]={"index":axes[opposite["date"]],"price":opposite["price"],"known_index":axes[opposite["confirmed_at"]]}
            item["original_squares"]=price_time_squares(bars,pair,sessions,period)
            anchor_geometries.append((name+"_"+kind,item))
    def add_time(method,axis,target,source_anchor,confirmed,profile):
        if target and target[:10]>cutoff[:10] and confirmed[:10]<=cutoff[:10]:
            timing.append({"method":method,"axis":axis,"date":target,"anchor_date":source_anchor,
                           "evidence_known_at":confirmed,"observed_at":cutoff,"anchor_profile":profile,
                           "scope":"observation_only"})
    for profile,g in anchor_geometries:
        anchor=g["anchor"]
        known=anchor.get("confirmed_at") or cutoff
        box=g["box"]
        divisions=price_divisions(box["low"],box["high"]) if box["high"]>box["low"] else None
        original=[r[k] for r in divisions["levels"] for k in ("from_low","from_high","absolute_high")] if divisions else []
        for method,values in (("square_of_nine",[r[k] for r in g["square_of_nine"] for k in ("upper","lower")]),
                              ("range_eighths",[r["price"] for r in g["range_divisions"]]),
                              ("original_divisions",original),
                              ("frozen_fan_levels",[r["price"] for r in g["fan"]])):
            for direction in ("up","down"):
                projection=result("gann",profile+"_"+method,direction,anchor["date"],observed_at,targets=values,scope="geometry_level_only")
                if projection and projection["targets"]:
                    geometry.append({**projection,"anchor_profile":profile,"anchor_confirmed_at":known})
        for w in g["time_windows"]:
            for key in ("calendar_date","session_date"):
                add_time("fixed_cycle",key,w.get(key),anchor["date"],known,profile)
        for row in g.get("original_squares",[]):
            for w in row["windows"]:
                for key in ("calendar_date","session_date"):
                    if w.get("axis_status",{}).get(key)=="pending":
                        add_time("price_time_"+row["kind"],key,w.get(key),row["anchor_date"],cutoff if profile=="manual" else row["known_at"],profile)
        if len(anchor["date"])==10:
            for row in anniversaries(date.fromisoformat(anchor["date"])):
                add_time("anniversary_"+row["basis"],"calendar_date",row["date"],anchor["date"],known,profile)
    timing=list({(r["method"],r["axis"],r["date"],r["anchor_date"],r["anchor_profile"]):r for r in timing}.values())
    timing.sort(key=lambda r:(r["date"],r["method"],r["axis"],r["anchor_profile"]))
    # Independent roles: Chan structure, Elliott path, Gann price/time.
    # Fixed geometry tolerance, never tuned on the holdout.
    joint_paths=[]
    future_sessions=[d.isoformat() for d in sessions if d.isoformat()>cutoff]
    for wave in waves[:3]:
        direction=wave["direction"]
        target=wave["targets"][0]
        overlaps=[]
        for item in geometry:
            if item["direction"]!=direction:
                continue
            closest=min(item["targets"],key=lambda p:abs(p-target))
            if abs(closest-target)<=close*.01:
                overlaps.append({"method":item["method"],"price":closest,"anchor_date":item["anchor_date"]})
        duration=wave["duration_reference"]
        time_overlaps=[]
        if period=="day" and duration and len(future_sessions)>=duration["min_remaining_bars"]:
            window=set(future_sessions[duration["min_remaining_bars"]-1:duration["max_remaining_bars"]])
            time_overlaps=[r for r in timing if r["date"] in window]
        def alignment(name):
            return "unknown" if selected[name] is None else "aligned" if selected[name]["direction"]==direction else "conflict"
        ca,ga=alignment("chan"),alignment("gann")
        status = _joint_price_evidence(direction, selected["chan"], selected["gann"], overlaps)
        if wave["scope"] == "structure_watch" and status == "conditional_confluence":
            status = "partial_evidence"
        joint_paths.append({"direction":direction,"method":wave["method"],"anchor_date":wave["anchor_date"],
                            "target":target,"invalidation":wave["invalidation"],"chan_alignment":ca,"gann_alignment":ga,
                            "price_overlaps":overlaps[:12],"time_overlaps":time_overlaps[:12],
                            "time_scope":"observation_only",
                            "status":status})
    return {"version":"forward-evidence-v1","status":"available","observed_at":observed_at,"origin_date":origin["date"],
            "origin_close":close,"period":period,"scope":"conditional_hypotheses_not_calibrated_probability","elliott_selection_status":selection_status,
            "chan":candidates[:12],"elliott":waves[:12],"gann":gs,"gann_geometry":geometry,"gann_time":timing,
            "wave_context":context,"joint_paths":joint_paths,"selected":selected,"agreement":{"directions":directions,"status":verdict}}

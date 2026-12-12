"""Original chan-lun-core 1.2.6 lesson 91/108 adapters.

The last closed bar of each chart is shown explicitly. Calendar periods are
observational chart scales, not proof of an actual recursive movement degree.
"""
from chan import (
    SEVERITY_RANKS,
    ConfirmedFractalRange,
    bi_state,
    disease_stage,
    find_fxs,
    fractal_range_state,
    remove_includes,
)


def tail_state(result):
    return pen_tail_state(result.new_bars, result.fxs, result.bis)


def pen_tail_state(groups, fractals, pens):
    if not pens:
        return {"status":"insufficient_pen","state":None}
    last = pens[-1]
    terminal = last.fx_b
    tail = groups[terminal.bar_index+1:]
    extends = (any(bar.high>last.end_value for bar in tail) if last.direction=="up"
               else any(bar.low<last.end_value for bar in tail))
    later_fx = any(fx.bar_index>terminal.bar_index for fx in fractals)
    if later_fx:
        # A new opposite fractal alone does not prove a qualified new pen.
        # Re-use the pen only after upstream's own pen construction advances.
        return {"status":"unresolved_tail","state":None,"pen_direction":last.direction}
    state = bi_state(last.direction, None if extends else terminal.kind)
    return {"status":"observed_pen_candidate","state":list(state),
            "pen_direction":last.direction,"endpoint":str(terminal.dt)}


def compare_chart_states(higher, lower):
    hs,ls = higher["state"],lower["state"]
    if hs is None or ls is None:
        return {"status":"insufficient_data","stages":None}
    stages = {}
    for trend,label in ((1,"up"),(-1,"down")):
        stage = disease_stage(tuple(hs),tuple(ls),trend)
        stages[label] = {"stage":stage,"severity":SEVERITY_RANKS.get(stage)}
    return {"status":"conditional_chart_scale_comparison","stages":stages}


def latest_fractal_formation(inputs, result, level):
    """Freeze the observed triple, then follow later original bars only."""
    if not inputs or not result.fxs:
        return None
    fx = result.fxs[-1]
    if fx.bar_index + 1 >= len(result.new_bars) or not result.new_bars[fx.bar_index + 1].elements:
        return {"status": "unverified_fractal_version", "range": None, "state": None}
    after = max(result.new_bars[fx.bar_index+1].elements)+1
    previous = find_fxs(remove_includes(inputs[:after]))
    if not any(item.to_dict()==fx.to_dict() for item in previous):
        return {"status":"unverified_fractal_version","range":None,"state":None}
    known = inputs[after-1]["dt"]
    if fx.low>=fx.high:
        return {"status":"degenerate_range","range":None,"state":None}
    interval = ConfirmedFractalRange(fx.kind,fx.dt,fx.low,fx.high,known,level)
    observed = [{**bar,"closed_dt":bar["dt"],"available_dt":bar["dt"]} for bar in inputs]
    state = fractal_range_state(interval,observed,observed[-1]["dt"])
    return {"status":"observed_prefix","range":interval.to_dict(),"state":state.to_dict()}

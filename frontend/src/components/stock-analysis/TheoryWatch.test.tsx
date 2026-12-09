// @vitest-environment jsdom
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import type { TheoryForecast, TheoryForecastCandidate, TheoryResult } from '@/lib/api'
import { TheoryWatch, watchDistances } from './TheoryWatch'

const candidate: TheoryForecastCandidate = {
  source:'elliott', method:'active_3', direction:'up', anchor_date:'2026-01-01',
  evidence_known_at:'2026-01-02', observed_at:'2026-01-03', origin_close:20.85,
  targets:[22,21,20,NaN], invalidation:19.60, scope:'active_conditional', duration_reference:null,
}
const forecast: TheoryForecast = {
  version:'fixture', status:'available', observed_at:'2026-01-03', origin_date:'2026-01-03', origin_close:20.85,
  period:'day', chan:[], elliott:[candidate], gann:[], gann_geometry:[], gann_time:[],
  selected:{ chan:null, elliott:candidate, gann:null }, agreement:{directions:{},status:'partial_agreement'},
}
const data: TheoryResult = {
  analysis_status: "evaluable",
  symbol:'600000.SH', period:'day', cutoff:'2026-01-03', latest_bar:'2026-01-03',
  price_basis:'不复权', bars:[], chan:null, elliott:[], gann:null, forecast,
}
it('uses the same observation price and nearest directional target only', () => {
  expect(watchDistances(candidate,22)).toBeNull()
  expect(watchDistances(candidate,20.85)?.target).toBe(21)
  expect(watchDistances({...candidate, direction:'down', targets:[19,20,22],invalidation:23},20.85)?.target).toBe(20)
  expect(watchDistances({...candidate, targets:[19]},20.85)?.remaining).toBeNull()
  const view=renderToStaticMarkup(<TheoryWatch data={data} theory="elliott" historical={false}/>)
  expect(view).toContain('剩余空间小于失效距离')
  expect(view).toContain('已收盘行情')
  expect(view).toContain('盘中触发与成交条件未核验')
})
it('shows Gann levels as locations rather than a directional vote', () => {
  const view=renderToStaticMarkup(<TheoryWatch data={{...data, forecast:{...forecast,
    gann_geometry:[{...candidate, source:'gann', targets:[19,20,21,23]}]
  }}} theory="gann" historical/>)
  expect(view).toContain('上方最近参考位 21 · 下方最近参考位 20')
  expect(view).toContain('历史截面')
  expect(view).not.toContain('向上观察')
})
it('surfaces the frozen first-retest edge without calling it a confirmed point', () => {
  const event={ center_id:'x',leave_id:'x1',direction:'up' as const,status:'awaiting_first_pullback',
    zd:20,zg:21,leave_price:23,leave_confirmed_at:'2026-01-02',pull_extreme:null,resolved_at:null,
    third_point_kind:null,center_known_at_departure_start:true }
  const view=renderToStaticMarkup(<TheoryWatch data={{...data, chan:{
    fxs:[],bis:[],xds:[],bi_zss:[],xd_zss:[],buy_points:[],sell_points:[],trend_bc:[],pan_bc:[],
    f1:{status:'conditional_on_window_origin',origin:'window_start_unknown',confirmation_basis:'closed_bar_prefix_model',
      source_version:'fixture',segments:[],levels:[{level:'L1',movements:[],next_level_scan:null,
        next_level_exit_evidence:{profile:'fixture',events:[event]}}]}
  }}} theory="chan" historical={false}/>)
  expect(view).toContain('首次回试看 21')
  expect(view).toContain('截面价已穿过回试边界')
})

it('does not render an old forecast on an explicitly blocked observation', () => {
  const view = renderToStaticMarkup(<TheoryWatch data={{...data, analysis_status:'not_evaluable'}} theory="elliott" historical={false}/>)
  expect(view).toBe('')
})

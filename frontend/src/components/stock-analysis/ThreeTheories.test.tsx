// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import type { TheoryRequest, TheoryResult } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { ThreeTheories, matchesPriceLayer } from './ThreeTheories'

const { fetchTheories, fetchInterval, fetchLedger, plot, plotProps } = vi.hoisted(() => ({ fetchTheories: vi.fn(), fetchInterval: vi.fn(), fetchLedger: vi.fn(), plot: vi.fn(), plotProps: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: { stockTheories: fetchTheories, stockWaveInterval: fetchInterval, getForwardLedger: fetchLedger } }))
vi.mock('@/components/charts/FinancialPlot', () => ({
  FinancialPlot: (props: { series: { id: string }[]; onPointSelect?: (point: { time: string; price: number | null }) => void }) => {
    plot(props.series.map(series => series.id))
    plotProps(props)
    return <div />
  },
}))

const date = '2026-11-20'
const response: TheoryResult = {
  symbol: '600000.SH', period: 'day', cutoff: date, latest_bar: date, price_basis: '不复权',
  bars: [{ date: '2026-11-19', open: 10, high: 12, low: 9, close: 11 }, { date, open: 10, high: 12, low: 9, close: 11 }],
  chan: null,
  elliott: [{
    pattern: '锯齿 C 浪候选', direction: '下行', status: '形成中', as_of: date,
    points: [{date: '2026-11-19', price: 12, label:'A', confirmed_at: date}, { date, price: 9, label: 'B', confirmed_at: date }], span: { bars: 6, pivot_radius: 2 },
    invalidation: 12, active_leg: 'C', targets: [{ ratio: 1.618, price: 8 }], subdivision: [],
  }],
  gann: null,
}

it('queries a separate period and opens the requested theory with the same market data', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchTheories.mockImplementation(async (_symbol: string, options: TheoryRequest) => ({
    ...response, period: options.period,
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    await vi.waitFor(() => expect(fetchTheories).toHaveBeenCalledWith('600000.SH', { period: 'day', section: 'chan', detail_only: true }, expect.any(AbortSignal)))
    const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent === name)!
    await act(async () => button('波浪理论').click())
    await vi.waitFor(() => expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH', { period: 'day', section: 'elliott', detail_only: true }, expect.any(AbortSignal)))
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain('锯齿 C 浪候选'))
    })
    expect(host.textContent).toContain('1.618 → 8')
    expect(plot).toHaveBeenLastCalledWith(['price', 'volume', 'waves'])
    await act(async () => button('计算联合研判').click())
    await vi.waitFor(() => expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH', { period: 'day', section: 'elliott', detail_only: false }, expect.any(AbortSignal)))
    const select = host.querySelector('select')!
    await act(async () => {
      select.value = 'week'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH', expect.objectContaining({ period: 'week' }), expect.any(AbortSignal))
    await act(async () => button('江恩理论').click())
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(host.textContent).toContain('暂无可确认的锚点')
    })
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('shows the F1 forward-ledger accumulation label in the research tab', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchTheories.mockImplementation(async (_symbol: string, options: TheoryRequest) => ({
    ...response, period: options.period,
  }))
  fetchLedger.mockResolvedValue({
    registered: 42, pending: 28,
    resolved: { h5: 10, h10: 4, h20: 0 }, hits: { h5: 6, h10: 2, h20: 0 },
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    await vi.waitFor(() => expect(host.textContent).toContain('锯齿 C 浪候选'))
    const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent === name)!
    await act(async () => button('研究').click())
    await vi.waitFor(() => {
      expect(host.textContent).toContain('F1 前向样本积累中 n=42')
    })
    expect(host.textContent).toContain('h5/h10/h20 已回填 10/4/0')
    expect(host.textContent).toContain('满 100 后出首份期望报告')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('exposes the original-course decomposition, extension and square evidence', async () => {
  const expanded: TheoryResult = {
    ...response,
    daily_coverage: {
      status: 'truncated_at_missing_session', calendar_start: date, missing_count: 1, missing_dates: ['2026-11-17'],
      quarantined_closed_day_count: 1, quarantined_closed_dates: ['2026-11-14'],
    },
    chan: {
      fxs: [], bis: [], xds: [], bi_zss: [], xd_zss: [], buy_points: [], sell_points: [], trend_bc: [], pan_bc: [],
      f1: {
        status:'conditional_on_window_origin', origin:'window_start_unknown', confirmation_basis:'closed_bar_prefix_model',
        source_version:'fixture', segments:[], levels:[{level:'L1',movements:[],next_level_scan:null,
          next_level_exit_evidence:{profile:'chan-center-exit-lesson20-v1',events:[{
            center_id:'B',leave_id:'7',direction:'up',status:'reentered_center',zd:4.276,zg:4.335,
            leave_price:4.426,leave_confirmed_at:'2023-05-15 15:05:00',pull_extreme:4.32,
            resolved_at:'2023-05-25 15:05:00',third_point_kind:null,center_known_at_departure_start:false,
          }]},
        }],
      },
      segment_decomposition: {
        same_level: [{ kind: 'consolidation', start_dt: date, end_dt: date, complete: true, centers: [[9, 11]] }],
        recursive_levels: [],
      },
    },
    elliott: [{ ...response.elliott[0], extension_leg: 3,
      extension: {leg:3, amplitude_ratio:2.1, basis:'amplitude_only', status:'unverified_no_subdivision_evidence'},
    }],
    elliott_governance: {version:'wave-governance-v1',basis:'framework_5_3_three_key',groups:[{
      group:{direction:'下行',start:'2026-11-19',end:date,degree_index:2},primary:null,
      co_leaders:[{pattern:'锯齿 C 浪候选',points:['2026-11-19',date]}],
      ranking:[{identity:{pattern:'锯齿 C 浪候选',points:['2026-11-19',date]},pattern:'锯齿 C 浪候选',evidence_score:1,research_marks:1,component_count:2,invalidation:12.5,targets:[8,6.5]}],
    }]},
    elliott_fib_time_windows:{anchor_date:date,basis:'fibonacci_bar_counts_list_only',windows:[{offset_bars:1,date:'2026-11-19',status:'within_data'},{offset_bars:5,date:null,status:'beyond_data'}]},
    elliott_subdivision_search: {day:{budget:100,spent:100,exhausted:true,connector_subquery_cap_count:2}},
    elliott_grammar: {
      partial_candidate_count: 2,
      profile: 'ew-888-cash-v2', search_bounded: false, partitions_examined: 1,
      primary: null, root_role: 'unknown', candidates: [], candidate_count: 0,
      review_candidate_count: 1,
      review_candidates: [{
        family: 'F', status: 'review_only', subtype: 'unresolved', score: 0.5,
        confirmed_at: date, direction: 'down',
        endpoints: [100, 80, 103, 80].map((price, i) => ({
          date: `2026-11-${16 + i}`, price, confirmed_at: date,
        })),
        compatible_parent_roles: [], children: [],
      }],
    },
    elliott_cross_period: {
      period: 'week', family: 'Z', status: 'partial_direct_children', reason: 'no_complete_direct_child_proof',
      bounded: false, confirmed_at: date, endpoints: [], legs: [],
      adjacent_period: {
        candidate_index: 0, family: 'Z', status: 'unresolved', reason: 'weekly_extreme_mismatch',
        bounded: false, confirmed_at: null, verified_legs: 0, tested_parents: 2, endpoints: [], legs: [],
      },
    },
    provenance: {
      input_bars_sha256: 'analysis', raw_daily_sha256: 'raw', visible_sessions_sha256: 'calendar',
      observed_rows: 1, source_daily_rows: 1, first_bar: date, last_bar: date,
    },
    research: {
      gann_angle_holdout: {
        samples: 1, next_open_replay: {
          strategy_return: 0.01, benchmark_return: 0, turnover_events: 1, one_price_assumed_fills: 0,
        },
      },
    },
    gann: {
      anchor: { date: '2026-11-19', price: 12 }, time_count_modes: {bar:'anchor_excluded'}, scale: 0.7, elapsed_bars: 0, fan: [], square_of_nine: [],
      time_windows: [], range_divisions: [], price_time_square: { price: 12 }, confluence: { active: false },
      original_squares: [{
        kind: 'high', anchor_date: date, price_points: 12, period: 'day', breached_at: null,
        windows: [{ multiple: 1, exact_periods: 12, whole_periods: 12, date: null,
          calendar_date: '2026-12-01', session_date: null }],
      }],
      original_tools: {
        profile_id: 'test', anniversaries: [], divisions: null, anchor_events: [], hex_ring_ends: [],
        source_unverified: [], point_swing: { direction: null, turns: [] }, point_swing_scope: 'test',
        historical_angles: [{ profile_id: 'm123:price_per_time=2/1', status: 'source_backed', price: 12.7 }],
      },
    },
  }
  fetchTheories.mockResolvedValue(expanded)
  const client = new QueryClient()
  for (const section of ['chan', 'elliott', 'gann'] as const) {
    client.setQueryData(QK.stockTheories('600000.SH', { period: 'day', section, detail_only: true }), expanded)
  }
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const click = async (name: string) => {
    const button = [...host.querySelectorAll('button')].find(item => item.textContent === name)!
    await act(async () => button.click())
  }
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH" /></QueryClientProvider>))
    expect(host.textContent).toContain('图表仅展示最近缺口之后的结构；不输出当前方向。')
    expect(host.textContent).toContain('同级别分解与逐级上推')
    expect(host.textContent).toContain('已闭合 · 中枢 1')
    expect(host.textContent).toContain('2007-09-18 新笔')
    expect(host.textContent).toContain('已排除 1 根出现在交易所休市日的异常日 K')
    expect(host.textContent).toContain('最近异常日 2026-11-14')
    await click('溯源')
    expect(host.textContent).toContain('分析 K 线 SHA-256 analysis')
    expect(host.textContent).toContain('首次回试返回中枢，离开未确认')
    expect(host.textContent).toContain('4.276—4.335')
    expect(host.textContent).not.toContain('三买条件成立')
    await click('波浪理论')
    expect(host.textContent).toContain('部分子浪已有证据，整组待确认')
    expect(host.textContent).toContain('月线端点与该周真实极值不一致')
    expect(host.textContent).toContain('第 3 浪 · 延长幅度候选，细分待证')
    await vi.waitFor(() => {
      const props = plotProps.mock.calls.at(-1)![0] as { markers?: { text: string }[] }
      expect(props.markers?.some(marker => marker.text === '时窗 1')).toBe(true)
    })
    await click('证据')
    expect(host.textContent).toContain('同区间结构候选治理')
    expect(host.textContent).toContain('并列主选')
    expect(host.textContent).toContain('当前算法及口径尚无已核验的逐日真值报告')
    expect(host.textContent).not.toContain('+8.8 个百分点')
    expect(host.textContent).toContain('失效 12.5')
    expect(host.textContent).toContain('目标 8 / 6.5')
    expect(host.textContent).toContain('尚未到达观察根数')
    await click('研究')
    expect(host.textContent).toContain('平台 · 子型待定 · 研究待核')
    expect(host.textContent).toContain('部分细分搜索触及预算上限')
    expect(host.textContent).toContain('有 2 个连接浪触及各自的搜索上限，仍待证明。')
    expect(host.textContent).toContain('2 个部分候选，不参与跨周期证明')
    expect(host.textContent).toContain('候选 0')
    expect(host.textContent).not.toContain('可用父位')
    await click('江恩理论')
    await vi.waitFor(() => {
      const props = plotProps.mock.calls.at(-1)![0] as { series: { id: string }[] }
      expect(props.series.some(series => series.id === 'hist-angle-m123:price_per_time=2/1')).toBe(true)
    })
    expect(host.textContent).toContain('尚无已核验的江恩逐日真值报告')
    expect(host.textContent).toContain('不参与方向确认')
    await click('研究')
    expect(host.textContent).toContain('次日开盘模拟 · 收益 1.00%')
    expect(host.textContent).toContain('原版三种时价方正')
    expect(host.textContent).toContain('工程摆动速度投影')
    expect(host.textContent).toContain('现代根式九方投影')
    expect(host.textContent).toContain('普通时间窗口不计锚点当日')
    expect(host.textContent).toContain('2026-12-01')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})


it('links chart point selection to wave pivot and center details in the inspector', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const withChan: TheoryResult = {
    ...response,
    chan: {
      fxs: [], bis: [], xds: [], bi_zss: [{ start_dt: date, end_dt: date, zg: 11, zd: 9.5 }], xd_zss: [],
      buy_points: [], sell_points: [], trend_bc: [], pan_bc: [],
    },
  }
  fetchTheories.mockResolvedValue(withChan)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const lastPlotProps = () => plotProps.mock.calls.at(-1)![0] as { onPointSelect?: (point: { time: string; price: number | null }) => void }
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    await vi.waitFor(() => expect(host.textContent).toContain('笔中枢 1'))
    await act(async () => lastPlotProps().onPointSelect!({ time: date, price: 10 }))
    expect(host.textContent).toContain('缠论笔中枢')
    expect(host.textContent).toContain('ZG 11 · ZD 9.5')
    expect(host.textContent).toContain('图上精确命中')
    const button = [...host.querySelectorAll('button')].find(el => el.textContent === '波浪理论')!
    await act(async () => button.click())
    await vi.waitFor(() => expect(host.textContent).toContain('锯齿 C 浪候选'))
    await act(async () => lastPlotProps().onPointSelect!({ time: date, price: 9 }))
    expect(host.textContent).toContain('波浪拐点 B')
    expect(host.textContent).toContain('所属情景 锯齿 C 浪候选')
    expect(host.textContent).not.toContain('缠论笔中枢')
    await act(async () => lastPlotProps().onPointSelect!({ time: '2026-11-19', price: 9 }))
    expect(host.textContent).not.toContain('波浪拐点 B')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('shows independent current forecast and alternative evidence',async()=>{
  const row={source:'elliott' as const,method:'active_3',direction:'up' as const,anchor_date:date,evidence_known_at:date,
    observed_at:date,origin_close:11,targets:[15],invalidation:9,scope:'active_conditional',duration_reference:null,pattern:'进行中第三浪',
    trigger:{date,price:11}}
  const expanded: TheoryResult={...response,forecast:{version:'forward-evidence-v1',status:'available',observed_at:date,
    origin_date:date,origin_close:11,period:'day',chan:[],elliott:[row],gann:[],gann_geometry:[],
    gann_time:[
      {method:'fixed_cycle',axis:'calendar_date',date:'2026-12-01',anchor_date:date,evidence_known_at:date,observed_at:date},
      {method:'price_time_high',axis:'calendar_date',date:'2026-12-05',anchor_date:date,evidence_known_at:date,observed_at:date},
      {method:'anniversary_calendar_years',axis:'calendar_date',date:'2026-12-10',anchor_date:date,evidence_known_at:date,observed_at:date},
    ],
    selected:{chan:null,elliott:row,gann:null},agreement:{directions:{elliott:'up'},status:'insufficient'}}}
  fetchTheories.mockResolvedValue(expanded)
  const client=new QueryClient()
  client.setQueryData(QK.stockTheories('600000.SH',{period:'day',section:'elliott',detail_only:true}),expanded)
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  try{
    await act(async()=>root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH"/></QueryClientProvider>))
    const button=[...host.querySelectorAll('button')].find(el=>el.textContent==='波浪理论')!
    await act(async()=>button.click())
    expect(host.textContent).toContain('当前走势条件研判')
    expect(host.textContent).toContain('进行中第三浪')
    expect(host.textContent).toContain('触发 2026-11-20 · 11')
    expect(host.textContent).toContain('目标 15')
    expect(host.textContent).toContain('失效/重数边界 9')
    expect(host.textContent).toContain('证据等级 进行中条件')
    const gannButton=[...host.querySelectorAll('button')].find(el=>el.textContent==='江恩理论')!
    await act(async()=>gannButton.click())
    await vi.waitFor(() => expect(host.textContent).toContain('固定周期 · 1 个窗口'))
    expect(host.textContent).toContain('时价方正 · 1 个窗口')
    expect(host.textContent).toContain('周年 · 1 个窗口')
    expect(host.textContent).toContain('真值层历史样本未显示区分度，仅作时间提醒，不参与方向确认。')
  }finally{await act(async()=>root.unmount());client.clear();host.remove()}
})

it('distinguishes a tied elliott abstention from insufficient evidence',async()=>{
  const row={source:'elliott' as const,method:'active_3',direction:'up' as const,anchor_date:date,evidence_known_at:date,
    observed_at:date,origin_close:11,targets:[15],invalidation:9,scope:'active_conditional',duration_reference:null,pattern:'进行中第三浪',
    trigger:{date,price:11}}
  const expanded: TheoryResult={...response,forecast:{version:'forward-evidence-v1',status:'available',observed_at:date,
    origin_date:date,origin_close:11,period:'day',chan:[],elliott:[row],gann:[],gann_geometry:[],gann_time:[],
    elliott_selection_status:'tied',
    selected:{chan:null,elliott:null,gann:null},agreement:{directions:{},status:'insufficient'}}}
  fetchTheories.mockResolvedValue(expanded)
  const client=new QueryClient()
  client.setQueryData(QK.stockTheories('600000.SH',{period:'day',section:'elliott',detail_only:true}),expanded)
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  try{
    await act(async()=>root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH"/></QueryClientProvider>))
    await vi.waitFor(() => expect(host.textContent).toContain('锯齿 C 浪候选'))
    expect(host.textContent).toContain('治理 平票弃权：多组主选并列，暂不指定主选')
    const button=[...host.querySelectorAll('button')].find(el=>el.textContent==='波浪理论')!
    await act(async()=>button.click())
    expect(host.textContent).toContain('波浪主选 平票弃权：同区间多组主选证据打平，系统主动弃权，未指定主选情景。')
    expect(host.textContent).toContain('备选证据（1）')
    expect(host.textContent).not.toContain('当前周期无符合条件的预测候选。')
  }finally{await act(async()=>root.unmount());client.clear();host.remove()}
})

it('keeps the screening cutoff and basis and only recomputes on explicit request', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchTheories.mockImplementation(async (_symbol: string, options: TheoryRequest) => {
    if (options.screen_task) throw new Error('扫描行情版本已变化，请重新扫描或显式重算')
    return {...response, period:'week'}
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" screenPreview={{taskId:'scan-42',theory:'elliott',
        options:{period:'week',as_of:date,price_basis:'qfq',bi_standard:'106'}}} />
    </QueryClientProvider>))
    await vi.waitFor(async () => { await act(async () => {}); expect(host.textContent).toContain('扫描行情版本已变化') })
    expect(host.querySelector<HTMLInputElement>('input[type=date]')!.disabled).toBe(true)
    const options = {period:'week',as_of:date,price_basis:'qfq',bi_standard:'106', section:'elliott', detail_only:true}
    expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH',{...options,screen_task:'scan-42'},expect.any(AbortSignal))
    await act(async () => [...host.querySelectorAll('button')].find(el=>el.textContent==='按原日期重新计算')!.click())
    await vi.waitFor(() => expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH',options,expect.any(AbortSignal)))
    expect(host.textContent).toContain('同一日期重新计算')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('uses a single chart and reuses only an axis verified by the response digest', async () => {
  Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true})
  fetchTheories.mockReset()
  const digest = 'a'.repeat(64)
  const provenance = {input_bars_sha256:digest,raw_daily_sha256:digest,visible_sessions_sha256:digest,
    observed_rows:2,source_daily_rows:2,first_bar:'2026-11-19',last_bar:date}
  fetchTheories.mockImplementation(async (_symbol: string, options: TheoryRequest) => ({
    ...response, provenance, section: options.section,
    ...(options.chart_sha256 === digest ? {chart_reused:true,bars:[]} : {}),
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry:false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    const render = (active:boolean) => act(async()=>root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" active={active} market={{rows:response.bars,selected:false,onToggle:()=>{}}}/>
    </QueryClientProvider>))
    await render(false)
    const chart = host.querySelector('[aria-label="共用 K 线"]')
    expect(fetchTheories).not.toHaveBeenCalled()
    await render(true)
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('最后 K 线')})
    await act(async()=>host.querySelector<HTMLInputElement>('[aria-label="叠加图层"] input')!.click())
    await vi.waitFor(async()=>{await act(async()=>{});expect(plot).toHaveBeenLastCalledWith(['price','volume','waves'])})
    expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH',expect.objectContaining({section:'all',chart_sha256:digest}),expect.any(AbortSignal))
    const before = fetchTheories.mock.calls.length
    await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='波浪理论')!.click())
    expect(fetchTheories).toHaveBeenCalledTimes(before)
    expect(host.querySelector('[aria-label="共用 K 线"]')).toBe(chart)
    expect(host.querySelectorAll('[aria-label="共用 K 线"]')).toHaveLength(1)
  } finally {
    await act(async()=>root.unmount())
    client.clear()
    host.remove()
  }
})

it('refuses a level overlay after a historical price or volume revision', () => {
  expect(matchesPriceLayer(response.bars.slice(-1),response.bars)).toBe(true)
  expect(matchesPriceLayer([{...response.bars[1],volume:1}],response.bars)).toBe(false)
  expect(matchesPriceLayer([{...response.bars[1],high:50}],response.bars)).toBe(false)
  expect(matchesPriceLayer([{...response.bars[1],date:'2026-11-23'}],response.bars)).toBe(false)
})

it('draws the selected wider wave range without giving it a prediction', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const bars = Array.from({length: 8}, (_, i) => ({
    date: `2026-11-${i + 13}`, open: 10, high: 14 + i, low: 6 + i, close: 10,
  }))
  const payload: TheoryResult = { ...response, bars, elliott_coarse_ranges: [{
    family: 'Z', start: 0, end: 6, paths: [{ up: true, at: [[0,1], [2,3], [4,5], [6,7]], skipped: 2 },
      { up: true, at: [[0,1], [2,3], [4,5], [6,7]], skipped: 0 }],
  }] }
  fetchTheories.mockResolvedValue(payload)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent?.startsWith(name))!
    await act(async () => button('波浪理论').click())
    await vi.waitFor(() => expect(host.textContent).toContain('按起止区间查看跨小拐点备选'))
    await act(async () => button('画备选 1').click())
    expect(host.textContent).toContain('只画形态，子浪待确认')
    expect(plot).toHaveBeenLastCalledWith(['price','volume','waves'])
    const last = plotProps.mock.calls.at(-1)![0] as { series: { id: string; data: { time: string; value: number }[] }[] }
    expect(last.series.find(s => s.id === 'waves')?.data.map(p => p.value)).toEqual([6,16,10,20])
    await act(async () => button('画备选 2').click())
    expect(host.textContent).toContain('已核对相邻确认拐点及其间 K 线，只画形态，子浪待确认')
    expect(host.textContent).not.toContain('已核对跨过的 0 个小拐点')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('queries a scoped interval only on submit and draws its exact endpoints', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const digest = 'a'.repeat(64)
  const bars = Array.from({length: 8}, (_, i) => ({
    date: `2026-11-${i + 13}`, open: 10, high: 14 + i, low: 6 + i, close: 10,
  }))
  fetchTheories.mockResolvedValue({ ...response, bars,
    provenance: { input_bars_sha256: digest },
    elliott_coarse_ranges: [{ family: 'Z', start: 0, end: 6, paths: [] }],
  })
  fetchInterval.mockClear().mockResolvedValue({ chart_sha256: digest, interval: {
    status: 'matched', family: 'Z', start: 0, end: 6, candidate_count: 1,
    paths: [{ up: true, at: [[0,1], [2,3], [4,5], [6,7]], skipped: 2 }],
  } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent?.startsWith(name))!
    await act(async () => button('波浪理论').click())
    await vi.waitFor(() => expect(button('精查此区间')).toBeDefined())
    expect(fetchInterval).not.toHaveBeenCalled()
    await act(async () => button('精查此区间').click())
    await vi.waitFor(() => expect(button('画备选 1')).toBeDefined())
    expect(fetchInterval).toHaveBeenCalledWith('600000.SH', expect.objectContaining({
      chart_sha256: digest, wave_start: bars[0].date, wave_end: bars[6].date, wave_family: 'Z',
    }), expect.any(AbortSignal))
    await act(async () => button('画备选 1').click())
    const last = plotProps.mock.calls.at(-1)![0] as { series: { id: string; data: { value: number }[] }[] }
    expect(last.series.find(s => s.id === 'waves')?.data.map(p => p.value)).toEqual([6,16,10,20])
    expect(host.textContent).toContain('只画形态，子浪待确认')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it.each([
  ['watch_only', '仅作结构观察，不参与方向判断', '结构仍在形成，只展示观察情景，暂不投方向票。'],
  ['no_valid_projection', '当前无有效目标或失效条件不满足', '主选的目标或失效条件未通过当前价格检查，不以备选替代。'],
] as const)('explains withheld Elliott primary %s', async (status, summary, detail) => {
  const expanded: TheoryResult = {...response, forecast: {version: 'forward-evidence-v1', status: 'available',
    observed_at: date, origin_date: date, origin_close: 11, period: 'day', chan: [], elliott: [], gann: [],
    gann_geometry: [], gann_time: [], elliott_selection_status: status,
    selected: {chan: null, elliott: null, gann: null}, agreement: {directions: {}, status: 'insufficient'}}}
  fetchTheories.mockResolvedValue(expanded)
  const client = new QueryClient()
  client.setQueryData(QK.stockTheories('600000.SH', {period: 'day', section: 'elliott', detail_only: true}), expanded)
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH"/></QueryClientProvider>))
    await vi.waitFor(() => expect(host.textContent).toContain(summary))
    const button = [...host.querySelectorAll('button')].find(el => el.textContent === '波浪理论')!
    await act(async () => button.click())
    expect(host.textContent).toContain(detail)
    expect(host.textContent).not.toContain('治理主选已定')
  } finally { await act(async () => root.unmount()); client.clear(); host.remove() }
})

it('shows a review-only wave without marking it as a primary count', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchLedger.mockResolvedValue(null)
  const expanded: TheoryResult = { ...response, elliott: [{
    ...response.elliott[0], pattern: '顺势平台', status: '仅供复核',
    targets: [], active_leg: null, invalidation: null,
  }] }
  fetchTheories.mockResolvedValue(expanded)
  const client = new QueryClient()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH" /></QueryClientProvider>))
    await act(async () => [...host.querySelectorAll('button')].find(el => el.textContent === '波浪理论')!.click())
    await vi.waitFor(() => expect(host.textContent).toContain('顺势平台'))
    expect(host.textContent).not.toContain('主情景 顺势平台')
    expect(host.textContent).not.toContain('排序首选顺势平台')
    expect(host.textContent).toContain('不参与主浪选择')
  } finally { await act(async () => root.unmount()); client.clear(); host.remove() }
})


it('draws the new chart-first candidate without reinterpreting top-down indexes', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const geometry: TheoryResult['elliott'][number] = {
    ...response.elliott[0], pattern: '锯齿调整', status: '跨小拐点 · 细分待确认',
    recognition_scope: 'coarse_geometry_only', skipped_pivots: 4, targets: [], active_leg: null,
  }
  const expanded = {
    ...response, elliott_coarse: [geometry], elliott_history_order: [1, 0],
    elliott_top_down: {
      counts: [{ period: 'day', pattern: response.elliott[0].pattern, status: 'test', candidate_index: 0 }],
      links: [],
    },
  }
  fetchTheories.mockResolvedValue(expanded)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent === name)!
  const selected = () => host.querySelector('[aria-label="浪型方案"] [aria-pressed="true"]')?.textContent
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH" /></QueryClientProvider>))
    await act(async () => button('波浪理论').click())
    await vi.waitFor(() => expect(selected()).toContain('图表首选 · 子浪待证'))
    expect(host.textContent).not.toContain('1.618 → 8')
    await act(async () => button('查看联立候选').click())
    expect(selected()).toContain('锯齿 C 浪候选')
    expect(host.textContent).toContain('1.618 → 8')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

it('does not label an automatically found price skeleton as the main scenario', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchTheories.mockResolvedValue({ ...response, elliott: [{
    ...response.elliott[0], pattern: '五浪推动', status: '跨小拐点 · 细分待确认',
    recognition_scope: 'coarse_geometry_only', skipped_pivots: 4, targets: [], active_leg: null,
  }] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ThreeTheories symbol="600000.SH" /></QueryClientProvider>))
    await act(async () => [...host.querySelectorAll('button')].find(el => el.textContent === '波浪理论')!.click())
    await vi.waitFor(() => expect(host.textContent).toContain('五浪推动'))
    expect(host.textContent).not.toContain('主情景 五浪推动')
    expect(host.textContent).toContain('子浪待确认')
  } finally { await act(async () => root.unmount()); client.clear(); host.remove() }
})

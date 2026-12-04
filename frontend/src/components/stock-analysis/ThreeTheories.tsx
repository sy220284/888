import { GannGridResearch } from './GannGridResearch'
import { ChanCenterTransitions } from './ChanCenterTransitions'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { SeriesMarker, Time, UTCTimestamp } from 'lightweight-charts'
import { FinancialPlot } from '@/components/charts/FinancialPlot'
import { api, type TheoryPeriod, type TheoryResult, type TheoryRequest, type WaveSubdivision, type GrammarWave, type TheoryForecast, type TheoryForecastCandidate } from '@/lib/api'
import type { PlotSeries } from '@/lib/lightweight-model'
import { QK } from '@/lib/queryKeys'
import { StrictChanEvidence } from './StrictChanEvidence'
import { ChanCenterExitEvidence } from './ChanCenterExitEvidence'

type Tab = 'chan' | 'elliott' | 'gann'
type Point = { date: string; price: number }

const tabs = { chan: '缠论', elliott: '波浪理论', gann: '江恩理论' }
const moveNames: Record<string, string> = { up: '上涨', down: '下跌', consolidation: '盘整', incomplete: '未形成' }
const squareNames = { high: '高点', low: '低点', range: '价差' }
const periods = { day: '日线', week: '周线', month: '月线', minute: '分钟' }
const formatPrice = (price: number | null) => price == null ? '—' : price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
const labelClass = 'flex items-center gap-1.5 text-xs text-muted'
const inputClass = 'rounded-md border border-border bg-surface px-2 py-1.5 text-xs text-foreground'
const buttonClass = 'rounded-md border border-border px-2.5 py-1.5 text-xs'

const forecastMethods: Record<string,string> = {
  f1_first_points:'递归一类点候选', f1_second_points:'递归二类点候选', f1_third_points:'递归三类点候选',
  pen_continuation:'笔方向延续参考', active_3:'进行中第三浪', active_4:'进行中第四浪', active_5:'进行中第五浪', active_C:'进行中C浪',
  main_structural_break_direction:'主趋势结构突破', main_direction:'主摆动方向', minor_structural_break_direction:'次趋势结构突破', minor_direction:'次摆动方向',
  fixed_cycle:'固定周期', price_time_high:'高点方正', price_time_low:'低点方正', price_time_range:'价差方正',
  anniversary_calendar_years:'周年', anniversary_calendar_months:'月周年', anniversary_calendar_days:'日周年',
}
function methodName(method: string) {
  return forecastMethods[method] ?? (method.startsWith('pen_point_') ? '笔级买卖点 '+method.slice(10) : method)
}
function geometryName(method:string) {
  const labels: [string,string][] = [['square_of_nine','现代九方价位'],['range_eighths','八分位'],['original_divisions','原著价位分割'],['frozen_fan_levels','观察日冻结角线']]
  const match=labels.find(([key])=>method.endsWith(key))
  const prefix=match ? method.slice(0,-match[0].length-1) : method
  const anchors: Record<string,string>={pivot:'自动拐点',manual:'手选锚点',main_top:'主趋势顶',main_bottom:'主趋势底',minor_top:'次趋势顶',minor_bottom:'次趋势底'}
  return (anchors[prefix]??prefix)+' · '+(match?.[1]??'几何参考')
}
function ForecastRow({row}: {row:TheoryForecastCandidate}) {
  return <div className="rounded-md border border-border/60 p-2 space-y-1">
    <p className="font-medium">{row.pattern ?? methodName(row.method)} · {row.direction==='up'?'向上':'向下'}</p>
    <p className="text-muted">锚点 {row.anchor_date} · 证据确认 {row.evidence_known_at}</p>
    <p>目标 {row.targets.length?row.targets.slice(0,4).map(formatPrice).join(' / '):'未给出价格目标'} · 失效/重数边界 {formatPrice(row.invalidation)}</p>
    {row.structural_boundary!=null && <p>结构限制 {formatPrice(row.structural_boundary)}</p>}
    {row.duration_reference && <p>时长参考：剩余 {row.duration_reference.min_remaining_bars}–{row.duration_reference.max_remaining_bars} 根（浪间比例指引）</p>}
    {row.scope==='continuation_proxy' && <p className="text-muted">仅方向延续参考</p>}
  </div>
}
function ForecastPanel({forecast,tab,joint}:{forecast:TheoryForecast;tab:Tab;joint:boolean}) {
  if(forecast.status==='unavailable') return <p role="status" className="text-xs text-muted">观察日或连续行情缺失，暂不生成预测。</p>
  const status:Record<string,string>={unanimous:'三方方向一致（未校准）',partial_agreement:'部分方向一致',conflict:'方向有冲突',insufficient:'共同证据不足'}
  return <section className="space-y-2 rounded-md border border-border/60 p-3 text-xs" aria-label="当前走势条件研判">
    <header className="flex flex-wrap items-center justify-between gap-1"><h3 className="font-medium text-sm">当前走势条件研判</h3>{joint && <span className="text-muted">{status[forecast.agreement.status]??'待证'}</span>}</header>
    <p className="text-muted">观察 {forecast.origin_date} · 现价 {formatPrice(forecast.origin_close)} · 历史形态与当前候选独立；规则得分未经概率校准。</p>
    {joint && <dl className="grid grid-cols-3 gap-2">{(Object.keys(tabs) as Tab[]).map(key=><div key={key}><dt className="text-muted">{tabs[key]}</dt><dd>{forecast.selected[key]?forecast.selected[key]!.direction==='up'?'向上':'向下':'证据不足'}</dd></div>)}</dl>}
    {forecast.selected[tab] ? <ForecastRow row={forecast.selected[tab]!}/> : <p className="text-muted">当前周期无符合条件的预测候选。</p>}
    {forecast[tab].length>1 && <details className="space-y-2"><summary>备选证据（{forecast[tab].length-1}）</summary>{forecast[tab].slice(1).map((row,i)=><ForecastRow key={row.method+row.anchor_date+i} row={row}/>)}</details>}
    {tab==='gann' && <>
      {forecast.gann_geometry.length>0 && <details className="space-y-1"><summary>各锚点独立价格参考（{forecast.gann_geometry.length}）</summary>{forecast.gann_geometry.map((row,i)=><p key={row.method+i}>{geometryName(row.method)} · {row.direction==='up'?'上方':'下方'} {row.targets.slice(0,3).map(formatPrice).join(' / ')}</p>)}</details>}
      {forecast.gann_time.length>0 && <details className="space-y-1"><summary>未来时间窗口（{forecast.gann_time.length}）</summary>{forecast.gann_time.map((row,i)=><p key={row.method+row.date+i}>{methodName(row.method)} · {row.axis==='calendar_date'?'自然日':'交易日'} {row.date} · 锚点 {row.anchor_date}</p>)}</details>}
      <p className="text-muted">几何价位为独立参考；不把触位等同于趋势预测成功。</p>
    </>}
  </section>
}

function chartTime(value: string, intraday: boolean): Time {
  return intraday ? Math.floor(Date.parse(value.replace(' ', 'T') + '+08:00') / 1000) as UTCTimestamp : value.slice(0, 10)
}
function line(id: string, points: Point[], color: string, lineStyle: 0 | 2 = 0, intraday = false): PlotSeries {
  const positions = [...new Map(points.map(point => [chartTime(point.date, intraday), point.price])).entries()]
  positions.sort(([a], [b]) => String(a).localeCompare(String(b)))
  return { id, pane: 0, type: 'Line', color, lineStyle, data: positions.map(([time, value]) => ({ time, value })) }
}

function WaveTree({ rows }: { rows: WaveSubdivision[] }) {
  return <ul className="space-y-1 border-l border-border pl-2 text-xs text-muted">
    {rows.map(row => <li key={row.leg}>
      {row.leg} · {row.pattern ? `${row.pattern} · ${row.status}` : row.status} · 观察到 {row.visible} 段，规则要求 {row.expected} 段
      {row.search_bounded && ' · 压缩候选搜索'}
      {row.recursive_status && ` · ${row.recursive_status}`}
      {!!row.points?.length && <div>{row.points.map(p => `${p.label} ${p.date} ${formatPrice(p.price)}`).join(' · ')}</div>}
      {!!row.children?.length && <WaveTree rows={row.children} />}
    </li>)}
  </ul>
}

const familyNames: Record<string, string> = { I: '推动', L: '领先倾斜', E: '终结倾斜', Z: '锯齿', F: '平台', T: '三角', MZ: '多重锯齿', CMB: '横向组合' }
const windowStatuses: Record<string, string> = {
  cancelled: '已取消', pre_confirmation: '确认前', same_bar_order_unknown: '同根待证',
  elapsed: '已过', pending: '待到期', target_unavailable: '无日期', calendar_uncovered: '锚点日历缺失',
  beyond_calendar: '超出已公布日历',
}
const crossPeriodReasons: Record<string, string> = {
  source_extreme_missing_ambiguous_or_out_of_order: '粗周期极值缺失、重复或日线先后有歧义',
  endpoint_not_confirmed_on_fine_axis: '端点尚无独立日线分型证据',
  anchored_extreme_overrun: '细级极值越过了父浪锚点',
  insufficient_fine_pivots: '区间内日线拐点不足',
  no_complete_direct_child_proof: '缺少符合父浪语法的完整子浪组',
  bounded_search: '搜索已达边界',
  pivot_limit: '锚定区间的拐点超过搜索上限',
  shared_budget_exhausted: '候选共用的搜索预算已用完',
  incompatible_child_families: '各段各有候选，子浪类型无法组成合法整组',
  source_endpoints_out_of_order: '映射后的端点在同一周期或先后不明',
  missing_extreme: '较细周期缺少该价格的源极值',
  ambiguous_extreme: '多根日线给出同一极值',
  ambiguous_weekly_extreme: '同一周内多根日线给出相同极值',
  weekly_history_unavailable: '端点所在周线未收盘或没有可核对的周线',
  weekly_extreme_mismatch: '月线端点与该周真实极值不一致',
  parent_grammar_unavailable: '当前父浪缺少适用的子浪语法',
  shared_daily_endpoints_and_parent_grammar: '日线端点与整组父子浪语法已核对',
  direct_children_match_parent_but_finer_subdivision_unproved: '子浪几何吻合，更细部分未取得证明',
  adaptive_scale_geometry:'固定端点的多尺度几何候选，细浪待证',
  adaptive_scale_children_require_finer_proof:'多尺度子浪满足全行情价格规则，完整细浪树待证',
}
const adjacentStatuses: Record<string, string> = {
  exact_month_week_day: '月、周、日逐层吻合',
  weekly_children_daily_unproved: '周线子浪吻合，部分日线子浪待证',
  unresolved: '月线至周线的结构待证',
}
const f1OriginLimits: Record<string, string> = {
  lookback_limit: '触及历史回放上限',
  missing_session: '从最近一次缺档之后回放',
  archive_start: '从可用行情起点回放',
  minute_session: '以经日线核验的完整分钟会话为起点',
}
const grammarNames: Record<string, string> = { recursive_pass: '可观测递归语法通过', leaf_grain: '最细粒度价格结构', scale_geometry:'多尺度几何 · 细浪待证', review_only: '研究待核' }
const flatSubtypeNames: Record<string, string> = { regular: '普通', expanded: '扩张', running: '顺势', unresolved: '子型待定' }
const compoundNames: Record<string, string> = { zigzag_double: "双锯齿", zigzag_triple: "三锯齿", combination_double: "双重联合", combination_triple: "三重联合" }

function GrammarTree({ node }: { node: GrammarWave }) {
  const subtype = node.family === 'F' && node.subtype ? flatSubtypeNames[node.subtype] ?? node.subtype : node.subtype
  return <details className="ml-1 border-l border-border pl-2 text-xs">
    <summary className="cursor-pointer">{compoundNames[node.structure_id ?? ""] ?? familyNames[node.family] ?? node.family} · {subtype ?? '未分型'} · {grammarNames[node.status] ?? node.status}{node.score != null ? ` · 排序 ${(node.score*100).toFixed(1)}` : ""} · {node.endpoints[0]?.date}—{node.endpoints.at(-1)?.date}</summary>
    <p className="text-muted">证据就绪 {node.confirmed_at}{node.lattice_radius ? ` · 搜索半径 ${node.lattice_radius}` : ""}{node.status !== 'review_only' && node.compatible_parent_roles.length > 0 ? ` · 可用父位 ${node.compatible_parent_roles.join(' / ')}` : ""}</p>
    <p>{node.endpoints.map(p => `${p.date} ${formatPrice(p.price)}`).join(' → ')}</p>
    {node.children.map((child, i) => <div key={i}>{node.child_roles?.[i] && <span className="text-muted">{node.child_roles[i]}</span>}<GrammarTree node={child} /></div>)}
  </details>
}
const crossPeriodStatuses: Record<string, string> = {
  exact_direct_children: '直接子浪语法及日线端点吻合',
  exact_endpoints_leaf_geometry: '日线端点与子浪几何吻合，更细结构待证',
  partial_direct_children: '部分子浪已有证据，整组待确认',
  budget_exhausted: '搜索预算耗尽，证据待补',
  child_combination_budget_exhausted: '子浪配型搜索预算耗尽',
  unresolved: '直接子浪证据待确认',
}

function CrossPeriodEvidence({ evidence }: { evidence: NonNullable<TheoryResult['elliott_cross_period']> }) {
  const reason = crossPeriodReasons[evidence.reason]
  const adjacent = evidence.adjacent_period
  return <details className="space-y-2 text-xs rounded-md border border-border/60 p-3" open>
    <summary>跨周期端点与子浪复核</summary>
    {adjacent && <details className="space-y-1 rounded border border-border/60 p-2" open>
      <summary>月线 → 周线 → 日线 · {adjacentStatuses[adjacent.status]}</summary>
      <p>月线候选 {adjacent.candidate_index + 1} / {adjacent.tested_parents} · 日线子浪已核对 {adjacent.verified_legs}/{adjacent.legs.length}{adjacent.confirmed_at && ` · 最早确认 ${adjacent.confirmed_at}`}{adjacent.bounded && ' · 搜索范围受限'}</p>
      {adjacent.status === 'unresolved' && <p>{crossPeriodReasons[adjacent.reason] ?? '暂未找到合法的周线子浪组合'}</p>}
      {adjacent.endpoints.map((point, i) => <p key={i}>月线 {point.period_date} · 周线 {point.date ?? '待证'} · 实际极值日 {point.source_date ?? '待证'} · {formatPrice(point.price)}</p>)}
      {adjacent.legs.map((leg, i) => leg.finer_proof && <div key={i}>
        <p>{leg.start.date}—{leg.end.date} · {crossPeriodReasons[leg.finer_proof.reason] ?? crossPeriodStatuses[leg.finer_proof.status]}</p>
        {leg.chosen && <GrammarTree node={leg.chosen} />}
      </div>)}
    </details>}
    <p>{evidence.period === 'month' ? '月线直接核对日线' : '周线直接核对日线'}</p>
    {evidence.daily_axis && <p>连续日线 {evidence.daily_axis.start ?? '无'}—{evidence.daily_axis.end ?? '无'}{evidence.daily_axis.missing_count > 0 && ' · 已从最后一个缺档交易日之后复核'}</p>}
    {evidence.alternatives && <p>
      已比较 {evidence.alternatives.length} 个父浪候选 · 选中第 {(evidence.candidate_index ?? 0) + 1} 个
      {' · 搜索 '}{evidence.search_evaluations}/{evidence.search_budget}
    </p>}
    <p>{crossPeriodStatuses[evidence.status]} · {evidence.bounded ? '搜索范围受限' : '已检查当前候选'}</p>
    {reason && <p>{reason}</p>}
    {!!evidence.alternatives?.length && <details><summary>其他父浪候选及原因</summary>
      {evidence.alternatives.map(row => <p key={row.candidate_index}>第 {row.candidate_index + 1} 个 · {familyNames[row.family] ?? row.family} · {crossPeriodStatuses[row.status]}{row.reason && crossPeriodReasons[row.reason] && ` · ${crossPeriodReasons[row.reason]}`}</p>)}
    </details>}
    {evidence.endpoints.map(point =>
      <p key={point.period_date}>{point.period_date} → {point.date ?? '实际转折日未唯一确定'} · {formatPrice(point.price)}</p>
    )}
    {evidence.legs.map(leg => <div key={leg.start.date}>
      <p>{leg.start.date}—{leg.end.date} · {leg.recursive_count} 个递归候选 · {leg.leaf_count ?? 0} 个最细几何候选{leg.scaled_count ? ` · ${leg.scaled_count} 个多尺度候选` : ""}{leg.endpoint_status && crossPeriodReasons[leg.endpoint_status] && ` · ${crossPeriodReasons[leg.endpoint_status]}`}{leg.search_bounded && ' · 搜索范围受限'}</p>
      {leg.chosen && <GrammarTree node={leg.chosen} />}
    </div>)}
  </details>
}

export function ThreeTheories({ symbol }: { symbol: string }) {
  const [tab, setTab] = useState<Tab>(() => {
    const value = new URLSearchParams(window.location.search).get('theory')
    return value === 'elliott' || value === 'gann' ? value : 'chan'
  })
  const [options, setOptions] = useState<TheoryRequest>(() => {
    const initial = new URLSearchParams(window.location.search)
    const period = initial.get('period'), basis = initial.get('basis'), cutoff = initial.get('as_of')
    return { period: period === 'week' || period === 'month' || period === 'minute' ? period : 'day',
      ...(basis === 'qfq' || basis === 'hfq' ? { price_basis: basis } : {}),
      ...(cutoff && /^\d{4}-\d{2}-\d{2}$/.test(cutoff) ? { as_of: cutoff } : {}) }
  })
  const [scenario, setScenario] = useState(0)
  const [joint, setJoint] = useState(false)
  const [anchorDraft, setAnchorDraft] = useState('')
  const [side, setSide] = useState<'low' | 'high'>('low')
  const [unitDraft, setUnitDraft] = useState('')
  const [anchorPicking, setAnchorPicking] = useState(false)
  useEffect(() => {
    const url = new URL(window.location.href)
    if (url.pathname !== '/stock-analysis') return
    url.searchParams.set('symbol', symbol)
    url.searchParams.set('theory', tab)
    url.searchParams.set('period', options.period)
    url.searchParams.set('basis', options.price_basis ?? 'raw')
    if (options.as_of) url.searchParams.set('as_of', options.as_of)
    else url.searchParams.delete('as_of')
    window.history.replaceState(window.history.state, '', url)
  }, [symbol, tab, options.period, options.price_basis, options.as_of])
  const request = { ...options, section: tab, detail_only: !joint }
  const result = useQuery({
    queryKey: QK.stockTheories(symbol, request),
    queryFn: ({ signal }) => api.stockTheories(symbol, request, signal),
    staleTime: 60_000,
  })
  const data = result.data
  const client = useQueryClient()
  const observation = useMutation({
    mutationFn: api.createResearchObservation,
    onSuccess: () => { void client.invalidateQueries({ queryKey: QK.todayResearch }) },
  })
  const candidate = data?.forecast?.status === 'available' && data.forecast.selected[tab] || null
  const draftSignature = candidate && data?.provenance ? [symbol, data.cutoff, options.period, options.price_basis ?? 'raw',
    options.bi_standard ?? '81', tab, candidate.method, candidate.anchor_date, data.provenance.input_bars_sha256,
    data.provenance.raw_daily_sha256, data.provenance.visible_sessions_sha256].join('|') : null
  const [observationDraft, setObservationDraft] = useState<{signature: string; threshold: string} | null>(null)
  const wave = data?.elliott[scenario]
  const gann = data?.gann
  const chan = data?.chan
  const currentMovements = data?.overview?.f1_count ?? chan?.f1?.levels[0]?.movements.length ?? 0
  const cross = data?.elliott_cross_period
  const crossStatus = data?.overview?.cross_status ?? cross?.status
  const adjacentStatus = data?.overview?.adjacent_status ?? cross?.adjacent_period?.status
  const gannSession = data?.overview?.gann_session ?? data?.gann_calendar_replay?.session
  const gannAnchor = data?.overview?.gann_anchor ?? gann?.anchor
  const chart = useMemo(() => {
    const intraday = data?.period === 'minute'
    const series: PlotSeries[] = [{
      id: 'price', type: 'Candlestick', pane: 0,
      data: (data?.bars ?? []).map(row => ({ time: chartTime(row.date, intraday), open: row.open, high: row.high, low: row.low, close: row.close })),
    }]
    const markers: SeriesMarker<Time>[] = []
    if (tab === 'chan' && data?.chan) {
      const structures = data.chan
      const strokes = structures.bis.map(b => ({
        start: b.start_coordinate ? b.start_coordinate.date : b.start_dt,
        end: b.end_coordinate ? b.end_coordinate.date : b.end_dt,
        startPrice: b.start,
        endPrice: b.end,
      }))
      let path: { date: string; price: number }[] = []
      for (const stroke of strokes) {
        if (!stroke.start || !stroke.end) {
          if (path.length) series.push(line(`strokes-${series.length}`, path, '#60a5fa', 0, intraday))
          path = []
          continue
        }
        path.push({ date: stroke.start, price: stroke.startPrice }, { date: stroke.end, price: stroke.endPrice })
      }
      if (path.length) series.push(line('strokes', path, '#60a5fa', 0, intraday))
      structures.xds.forEach((segment, i) => series.push(line(
        `segment-${i}`,
        [{ date: segment.start[0], price: segment.start[1] }, { date: segment.end[0], price: segment.end[1] }],
        '#f59e0b', segment.complete ? 0 : 2, intraday,
      )))
      for (const [kind, zones, color] of [
        ['bi', structures.bi_zss, '#818cf8'], ['xd', structures.xd_zss, '#c084fc'],
      ] as const) {
        zones.slice(-12).forEach((z, i) => {
          for (const bound of ['zg', 'zd'] as const) {
            series.push(line(`${kind}-${i}-${bound}`, [
              { date: z.start_dt, price: z[bound] }, { date: z.end_dt, price: z[bound] },
            ], color, 2, intraday))
          }
        })
      }
      for (const [signals, buy] of [[structures.buy_points, true], [structures.sell_points, false]] as const) {
        for (const signal of signals) markers.push({
          time: chartTime(signal.dt, intraday), color: buy ? '#34d399' : '#fb7185', text: `${signal.type}${buy ? '买' : '卖'}候选`,
          position: buy ? 'belowBar' : 'aboveBar', shape: buy ? 'arrowUp' : 'arrowDown',
        })
      }
    }
    if (tab === 'elliott' && wave) {
      series.push(line('waves', wave.points, '#a78bfa', 0, intraday))
      for (const point of wave.points) markers.push({
        time: chartTime(point.date, intraday), color: '#a78bfa', text: point.label, position: 'aboveBar', shape: 'circle',
      })
    }
    if (tab === 'gann' && data && gann) {
      const last = data.bars[data.bars.length - 1]?.date
      const range = {
        min: Math.min(...data.bars.map(bar => bar.low)),
        max: Math.max(...data.bars.map(bar => bar.high)),
      }
      if (last) for (const ray of gann.fan) {
        series.push({ ...line(`fan-${ray.ratio}`, [
          { date: gann.anchor.date, price: gann.anchor.price }, { date: last, price: ray.price },
        ], ray.ratio === '1×1' ? '#f59e0b' : '#64748b', ray.ratio === '1×1' ? 0 : 2, intraday), range })
      }
    }
    markers.sort((a, b) => String(a.time).localeCompare(String(b.time)))
    return { series, markers }
  }, [data, tab, wave, gann])

  function changeWindow(period: TheoryPeriod, asOf: string) {
    setScenario(0)
    setAnchorDraft('')
    setAnchorPicking(false)
    setOptions(current => ({ period, as_of: asOf || undefined, bi_standard: current.bi_standard, price_basis: current.price_basis, verify_intraday: current.verify_intraday, minutes: current.minutes, session_count: current.session_count }))
  }

  return (
    <section aria-label="三理论分析" className="overflow-hidden rounded-card border border-border/60 bg-surface/40">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/50 px-4 py-3">
        <h2 className="text-sm font-semibold">三理论分析</h2>
        <div className="flex flex-wrap gap-3">
          <label className={labelClass}>周期
            <select className={inputClass} value={options.period} onChange={e => changeWindow(e.target.value as TheoryPeriod, options.as_of ?? '')}>
              {Object.entries(periods).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </label>
          {options.period === "minute" && <><label className={labelClass}>分钟周期<select className={inputClass} value={options.minutes ?? 5} onChange={e => {setScenario(0); setOptions(old => ({...old, minutes:Number(e.target.value) as 1 | 5 | 15 | 30 | 60}));}}>{[1,5,15,30,60].map(n => <option key={n} value={n}>{n}分钟</option>)}</select></label><label className={labelClass}>回看交易日<select className={inputClass} value={options.session_count ?? 10} onChange={e => {setScenario(0); setOptions(old => ({...old, session_count:Number(e.target.value)}));}}>{[1,5,10,20].map(n => <option key={n} value={n}>{n}日</option>)}</select></label></>}
          <label className={labelClass}>价格口径<select className={inputClass} value={options.price_basis ?? "raw"} onChange={e => {setScenario(0); setOptions(old => ({...old, price_basis:e.target.value as "raw" | "qfq" | "hfq", anchor:undefined, anchor_side:undefined, price_per_bar:undefined}));}}><option value="raw">不复权</option><option value="qfq">前复权</option><option value="hfq">后复权</option></select></label>
          <label className={labelClass}>回放日期
            <input className={inputClass} type="date" value={options.as_of ?? ''} onChange={e => changeWindow(options.period, e.target.value)} />
          </label>
          {options.as_of && <button className={buttonClass} onClick={() => changeWindow(options.period, '')}>回到最新</button>}
        </div>
      </div>
      <div className="space-y-3 px-4 py-3">
        <div className="flex flex-wrap gap-2" aria-label="选择理论">
          {(Object.keys(tabs) as Tab[]).map(key => (
            <button key={key} aria-pressed={key === tab} className={`${buttonClass} ${key === tab ? 'bg-sky-400/15 text-sky-300' : 'text-muted'}`}
              onClick={() => { setTab(key); setAnchorPicking(false) }}>{tabs[key]}</button>
          ))}
        </div>
        {result.isPending && <p role="status" className="py-10 text-sm text-muted">正在计算行情结构…</p>}
        {result.isError && <div role="alert" className="flex gap-3 text-sm text-muted">
          {result.error.message}
          {/复权因子|档案/.test(result.error.message) && <a className={buttonClass} href="/data">前往数据页补齐复权因子</a>}
          {options.anchor && <button className={buttonClass} onClick={() => changeWindow(options.period, options.as_of ?? '')}>清除锚点</button>}<button className={buttonClass} onClick={() => result.refetch()}>重试</button>
        </div>}
        {data?.minute_coverage?.status === 'previous_complete_block' && <p role="status" className="text-xs text-muted">
          最新交易日分钟数据不完整，当前展示截至 {data.minute_coverage.effective_date} 的连续完整行情。
        </p>}
        {data?.minute_coverage && <details className="text-xs space-y-1"><summary>分钟覆盖 · 连续完整 {data.minute_coverage.used} / {data.minute_coverage.requested} 日 · 最多420根</summary><p>{data.minute_coverage.reason}</p>{data.minute_coverage.rows.map(row => <p key={row.date}>{row.date} · {row.status === "complete" ? (row.closing_auction_folded ? "完整，含收盘集合竞价" : "完整") : row.status === "missing_daily_bar" ? "缺少当日日 K" : row.status} · {row.source_minutes} 根</p>)}</details>}
        {!!data?.daily_coverage?.nontrading_count && <p role="status" className="text-xs text-muted">
          已确认 {data.daily_coverage.nontrading_count} 个非交易日，保留前后走势连续性，不生成虚拟 K 线。
        </p>}
        {!!data?.daily_coverage?.quarantined_closed_day_count && <p role="status" className="text-xs text-warning">
          已排除 {data.daily_coverage.quarantined_closed_day_count} 根出现在交易所休市日的异常日 K。
          {data.daily_coverage.quarantined_closed_dates?.length ? ` 最近异常日 ${data.daily_coverage.quarantined_closed_dates.at(-1)}。` : ''}
        </p>}
        {data?.daily_coverage?.calendar_prefix_unverified && <p role="status" className="text-xs text-muted">
          较早历史超出已核验交易日历范围，缺档检查未覆盖全部历史。
        </p>}
        {!!data?.daily_coverage?.missing_count && <p role="status" className="text-xs text-muted">
          缺少 {data.daily_coverage.missing_count} 个已知交易日的日 K，仅分析最近缺口之后的完整行情。
          最近缺失日 {data.daily_coverage.missing_dates.at(-1)}
        </p>}
        {data?.daily_coverage?.calendar_tail_unverified && <p role="status" className="text-xs text-warning">交易日历未覆盖所选截止日，暂不提供当前研判。</p>}
        {data?.historical_preview && <div className="rounded-md border border-border p-3">
          <p role="status" className="text-sm text-warning">旧行情预览 · 最后一根 {data.historical_preview.latest_bar}；当前截面缺档，不生成当前研判。</p>
          <FinancialPlot scope={`${symbol}-historical-preview-${data.historical_preview.as_of}`} series={[{ id: 'preview-price', type: 'Candlestick', pane: 0,
            data: data.historical_preview.bars.map(row => ({ time: chartTime(row.date, false), open: row.open, high: row.high, low: row.low, close: row.close })) }]}
            height={320} paneHeights={[320]} mainTimeAxis visibleBars={90} />
          <button className={buttonClass} onClick={() => changeWindow(options.period, data.historical_preview!.as_of)}>按该日重新分析</button>
        </div>}
        {data?.bars.length === 0 && !data.historical_preview && <p className="py-8 text-sm text-muted">截止当日没有可用的完整已收盘行情，请同步对应周期数据或调整回放日期。</p>}
        {tab === 'chan' && <StrictChanEvidence key={symbol} symbol={symbol} />}
        {data && data.bars.length > 0 && <>
          <p className="text-xs text-muted">{data.price_basis} · 截至 {data.cutoff} · 最后 K 线 {data.latest_bar}</p>
          <button type="button" className={buttonClass} aria-pressed={joint} onClick={() => setJoint(value => !value)}>
            {joint ? '返回单理论' : '计算联合研判'}
          </button>
          <dl className={`grid gap-2 rounded-md border border-border/60 p-3 text-xs${joint ? ' sm:grid-cols-3' : ''}`} aria-label={joint ? '同一行情的三理论证据' : '当前理论证据'}>
            {(joint || tab === 'chan') && <div><dt className="font-medium">缠论走势</dt><dd className="text-muted">
              {currentMovements > 0 ? `${currentMovements} 段最低层走势按回放起点条件确认` : '完整走势待证'}
            </dd></div>}
            {(joint || tab === 'elliott') && <div><dt className="font-medium">波浪结构</dt><dd className="text-muted">
              {adjacentStatus === 'exact_month_week_day' ? adjacentStatuses.exact_month_week_day
                : crossStatus ? crossPeriodStatuses[crossStatus]
                  : `${data.overview?.elliott_count ?? data.elliott_grammar?.candidates.length ?? data.elliott.length} 套候选数浪`}
            </dd></div>}
            {(joint || tab === 'gann') && <div><dt className="font-medium">江恩窗口</dt><dd className="text-muted">
              {gannSession?.samples ? `交易日命中 ${gannSession.hits}/${gannSession.samples} · 对照 ${gannSession.baseline_hits}/${gannSession.samples}`
                : gannAnchor ? `锚点 ${gannAnchor.date} · ${formatPrice(gannAnchor.price)}` : '窗口证据待补'}
            </dd></div>}
          </dl>
          {options.as_of && data.forecast && <p className="text-xs text-muted">历史截面条件复算，不计入前瞻观察。</p>}
          {data.forecast && <ForecastPanel forecast={data.forecast} tab={tab} joint={joint}/>}
          {!options.as_of && options.period !== 'minute' && (options.price_basis ?? 'raw') === 'raw'
            && candidate && draftSignature && data.provenance && !options.anchor && !options.verify_intraday && <>
            {observationDraft?.signature !== draftSignature && <button className={buttonClass} onClick={() => {
              observation.reset()
              setObservationDraft({ signature: draftSignature, threshold: String(candidate.targets[0] ?? data.forecast?.origin_close ?? '') })
            }}>生成次日观察草稿</button>}
            {observationDraft?.signature === draftSignature && <form className="space-y-2 rounded border border-border p-3" onSubmit={event => {
              event.preventDefault()
              const proof = data.provenance
              if (!proof || !observationDraft) return
              const threshold = Number(observationDraft.threshold)
              if (!Number.isFinite(threshold) || threshold <= 0) return
              observation.mutate({ symbol, as_of: data.cutoff.slice(0,10), direction: candidate.direction === 'up' ? 'above' : 'below',
                threshold, note: '', theory_draft: { theory: tab, period: options.period as 'day' | 'week' | 'month',
                  bi_standard: options.bi_standard, method: candidate.method, anchor_date: candidate.anchor_date.slice(0,10),
                  input_bars_sha256: proof.input_bars_sha256, raw_daily_sha256: proof.raw_daily_sha256,
                  visible_sessions_sha256: proof.visible_sessions_sha256 } })
            }}>
              <p className="text-xs text-muted">仅限自选 A 股。下一交易日以不复权收盘价核验 {candidate.direction === 'up' ? '≥' : '≤'} 你确认的阈值。不会下单。</p>
              <label className={labelClass}>核验阈值<input type="number" min="0.0001" step="any" required className={inputClass} value={observationDraft.threshold}
                onChange={e => setObservationDraft({signature: draftSignature, threshold: e.target.value})} /></label>
              <button type="submit" className={buttonClass} disabled={observation.isPending || observation.isSuccess}>确认保存观察</button>
              <button type="button" className={buttonClass} onClick={() => setObservationDraft(null)}>取消</button>
              {observation.isError && <p role="alert" className="text-xs text-warning">{observation.error.message}</p>}
              {observation.isSuccess && <p role="status" className="text-xs text-muted">已保存。<a href="/today-research" className="underline">前往今日研究核对</a></p>}
            </form>}
          </>}
          {data.provenance && <details className="space-y-1 break-all text-xs text-muted">
            <summary>复算所用行情</summary>
            <p>分析 K 线 {data.provenance.observed_rows} 根 · {data.provenance.first_bar} 至 {data.provenance.last_bar}</p>
            <p>分析 K 线 SHA-256 {data.provenance.input_bars_sha256}</p>
            <p>原始日 K SHA-256 {data.provenance.raw_daily_sha256}</p>
            <p>可见交易日历 SHA-256 {data.provenance.visible_sessions_sha256}</p>
          </details>}
          <FinancialPlot scope={`${symbol}-${options.period}-${options.minutes ?? 5}-${options.session_count ?? 10}-${options.price_basis ?? "raw"}-${data.cutoff}-theories`} series={chart.series}
            markers={chart.markers} intraday={data.period === "minute"} height={390} paneHeights={[390]} mainTimeAxis visibleBars={105}
            onSelect={data.period !== 'minute' && anchorPicking && tab === 'gann' ? time => { setAnchorDraft(time); setAnchorPicking(false) } : undefined} />
          {tab === 'chan' && chan && <div className="space-y-3 text-sm">
            <label className={labelClass}>成笔标准
              <select className={inputClass} value={options.bi_standard ?? '81'}
                onChange={e => setOptions(old => ({ ...old, bi_standard: e.target.value as '81' | '106' | '2007-09-18' }))}>
                <option value="81">第 81 课</option><option value="106">第 106 课</option><option value="2007-09-18">2007-09-18 新笔</option>
              </select>
            </label>
            <p>分型 {chan.fxs.length} · 笔 {chan.bis.length} · 线段 {chan.xds.length} · 笔中枢 {chan.bi_zss.length} · 段中枢 {chan.xd_zss.length}</p>
            {chan.bis.some(b => b.start_coordinate?.date === null || b.end_coordinate?.date === null) && <details className="text-xs text-muted">
              <summary>查看笔端日期歧义</summary>
              {chan.bis.flatMap(b => [b.start_coordinate, b.end_coordinate]).filter(
                (point, index, points) => point?.date === null && points.findIndex(p => p?.group_date === point.group_date) === index,
              ).map(point => point && <p key={point.group_date}>合并组 {point.group_date} · 原 K {point.source_dates.join('、') || '坐标待核'}</p>)}
            </details>}
            <p>趋势背驰 {chan.trend_bc.length} · 盘整背驰 {chan.pan_bc.length} · 买卖点候选 {chan.buy_points.length + chan.sell_points.length}</p>
            {([...chan.buy_points, ...chan.sell_points]).length > 0 && <details className="text-xs text-muted">
              <summary>展开买卖点依据</summary>
              {[...chan.buy_points.map(signal => ({ ...signal, side: '买' })), ...chan.sell_points.map(signal => ({ ...signal, side: '卖' }))]
                .sort((a, b) => b.dt.localeCompare(a.dt)).slice(0, 12).map((signal, index) => <p key={index}>
                  {signal.dt.slice(0, 10)} · {signal.type}{signal.side}候选 · {formatPrice(signal.price)} · {signal.basis}
                </p>)}
            </details>}
            {chan.auxiliary && <details className="space-y-2 text-xs text-muted">
              <summary className="cursor-pointer font-medium">原著辅助规则：均线、力度、缺口与 MACD</summary>
              <p>均线 {chan.auxiliary.ma_periods.join(' / ')} · 体位 {chan.auxiliary.alignment === 'up' ? '短均线在上' : chan.auxiliary.alignment === 'down' ? '短均线在下' : chan.auxiliary.alignment ?? '待确认'} · MACD 双线负区 {chan.auxiliary.macd_below_zero == null ? '待确认' : chan.auxiliary.macd_below_zero ? '是' : '否'}</p>
              {chan.auxiliary.ma_strength && <p>即时平均力度 {formatPrice(chan.auxiliary.ma_strength.avg_cur)} · 前次 {formatPrice(chan.auxiliary.ma_strength.avg_prev)} · {chan.auxiliary.ma_strength.forming_weak == null ? '证据不足' : chan.auxiliary.ma_strength.forming_weak ? '力度减弱候选' : '未减弱'}</p>}
              <p>均线吻 {chan.auxiliary.kisses.length} · 面积背驰候选 {chan.auxiliary.ma_divergence_candidates.length} · 平均力度背驰候选 {chan.auxiliary.ma_average_divergence_candidates.length}</p>
              {chan.auxiliary.ma_divergence_candidates.slice(-4).map(row => <p key={row.idx}>{data.bars[row.idx]?.date} · {row.note}</p>)}
              {chan.auxiliary.ma_warning && <p>均线当下预警 · {({warning: "满足预警条件", no_warning: "当前不满足", insufficient_evidence: "证据不足"} as Record<string, string>)[chan.auxiliary.ma_warning.status] ?? chan.auxiliary.ma_warning.status}</p>}
              {chan.auxiliary.ma_points?.slice(-4).map((point, i) => <p key={i}>均线辅助候选 {point.kind} · {point.dt.slice(0,10)} · {formatPrice(point.price)} · {point.confirmed_dt.slice(0,10)} 确认</p>)}
              {chan.auxiliary.fractal_power && <p>最近分型 {chan.auxiliary.fractal_power.kind === 'top' ? '顶' : '底'} · {chan.auxiliary.fractal_power.formed_on.slice(0, 10)} · 力度 {String(chan.auxiliary.fractal_power.power.power ?? chan.auxiliary.fractal_power.power.kind ?? '见计算证据')} · 均线突破 {String(chan.auxiliary.fractal_power.ma_break.state ?? '待确认')}</p>}
              {chan.auxiliary.rebound_strength && <p>固定下跌笔后反弹 · 起点 {chan.auxiliary.rebound_strength.start_date.slice(0, 10)} · 类别 {chan.auxiliary.rebound_strength.class_no ?? '证据不足'} · 未攻克均线 {chan.auxiliary.rebound_strength.unconquered_period ?? '—'}</p>}
              {chan.auxiliary.bollinger && <div>
                <p>布林通道 · {chan.auxiliary.bollinger.state ?? '样本不足'} · {chan.auxiliary.bollinger.band?.map(formatPrice).join(' / ')}</p>
                {chan.auxiliary.bollinger.first_point_hints.slice(-4).map(row => <p key={row.index}>{data.bars[row.index]?.date} · {row.kind === 'bs1_buy_hint' ? '一买辅助提示' : '一卖辅助提示'}</p>)}
              </div>}
              <p>缺口 {chan.auxiliary.gaps.length} 个（原始 K 线，含可能的除权跳变）</p>
              {chan.auxiliary.gaps.slice(-6).map(row => <p key={row.dt_b}>{row.dt_b.slice(0, 10)} · {formatPrice(row.lower)}—{formatPrice(row.upper)} · {({ unfilled: '未回补', filled_new_extreme: '回补后创新极值', filled_no_new_extreme: '回补后暂未创新极值' } as Record<string, string>)[row.status] ?? row.status}</p>)}
            </details>}
            {chan.f1 && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">自动完整走势与级别递归</summary>
              <p className="text-muted">已完成线段 {chan.f1.segments.length}{chan.f1.observed_bars ? ` · 回放 ${chan.f1.observed_bars} 根` : ""} · {({conditional_on_window_origin: '按行情窗口起点条件确认', insufficient_complete_structure: '当前完整走势证据不足', confirmed_segment_revision: '线段证据修订待核', completed_movement_revision: '走势证据修订待核', segment_discontinuity: '走势连续性待核'} as Record<string, string>)[chan.f1.status] ?? chan.f1.status}</p>
              {chan.f1.first_observed_at && <p>回放 {chan.f1.first_observed_at.slice(0, 10)}—{chan.f1.last_observed_at?.slice(0, 10) ?? data.latest_bar}{chan.f1.origin_limit && ` · ${f1OriginLimits[chan.f1.origin_limit] ?? '行情起点待核'}`}</p>}
              {chan.f1.levels.map(level => <details key={level.level} open>
                <summary>{level.level} · 完整走势 {level.movements.length}</summary>
                {level.movements.map(move => <p key={move.move_id}>{moveNames[move.kind] ?? move.kind} · {move.start_dt.slice(0,10)}—{move.end_dt.slice(0,10)} · 确认 {move.confirmed_dt.slice(0,10)} · 中枢 {move.centers.map(c => c.map(formatPrice).join('—')).join(' / ')}</p>)}
                {level.next_level_scan && <p>上一级结构与 MACD 力度支持 {level.next_level_scan.results.filter(r => r.status === 'confirmed').length} 项</p>}
                {level.next_level_scan?.results.some(row => row.macd_evidence) && <details>
                  <summary>上一级 MACD 证据</summary>
                  {level.next_level_scan.results.flatMap((row, i) => row.macd_evidence ? [<p key={i}>
                    {row.macd_evidence.unit_level} · {row.macd_evidence.status === 'measured' ? '已量化' : '力度待证'} · A {formatPrice(row.macd_evidence.reference_area ?? null)} / C {formatPrice(row.macd_evidence.leave_area ?? null)}
                    {row.macd_evidence?.axis_scope === 'declared_input_chart' && ' · 共用行情轴（条件证据）'}
        {row.macd_evidence?.line_comparison && (['dif', 'dea'] as const).map(line => {
          const { reference, leave } = row.macd_evidence!.line_comparison![line]
          return ` · ${line.toUpperCase()} 同向峰值 A ${reference.directional_peak.toPrecision(4)} / C ${leave.directional_peak.toPrecision(4)}；每根变化 ${reference.directional_change_per_bar.toPrecision(4)} / ${leave.directional_change_per_bar.toPrecision(4)}`
        })}
                    {row.macd_evidence.known_at && ` · ${row.macd_evidence.known_at}`}
                  </p>] : [])}
                </details>}
                {level.automatic_chains?.map(chain => <p key={chain.divergence_id}>自动区间套 · {chain.nested?.levels.map(item => `${item.level} ${item.status}`).join(" / ") || "证据不足"} · 完成级联 {chain.completion.complete ? "通过" : "待证"}（窗口起点条件，MACD 辅助）</p>)}
                {!!level.consolidation_macd?.length && <p>单中枢盘整 MACD · {level.consolidation_macd.filter(row => row.status === 'area_weaker').length} 项面积减弱 / {level.consolidation_macd.length} 项独立观察</p>}
                <ChanCenterTransitions rows={level.next_level_center_transitions} />
                {level.next_level_lineage && <p>上级中枢谱系 · {level.next_level_lineage.centers.length} 个快照 · {level.next_level_lineage.events.length} 个演化事件</p>}
                <ChanCenterExitEvidence evidence={level.next_level_exit_evidence} />
                {level.next_level_points && <div><p>条件点位（MACD 辅助一类锚点）</p>{[...level.next_level_points.first_points, ...level.next_level_points.second_points, ...level.next_level_points.third_points].map((point, i) => <p key={i}>{point.kind} · {point.dt.slice(0, 10)} · {formatPrice(point.price)}</p>)}</div>}
              </details>)}
            </details>}
            {chan.fractal_formation?.range && <p className="text-xs">分型区间构造 · {chan.fractal_formation.range.kind === "bottom" ? "底部" : "顶部"} {formatPrice(chan.fractal_formation.range.low)}—{formatPrice(chan.fractal_formation.range.high)} · {chan.fractal_formation.state?.phase} · 冻结 {chan.fractal_formation.range.confirmed_dt}</p>}
            {chan.chart_context && <details className="space-y-1 text-xs"><summary>两重表里关系（按已收盘图表观察）</summary>{Object.entries(chan.chart_context.states).map(([period,item]) => <p key={period}>{period} · {item.latest_bar} · {item.state?.join(",") ?? "尾部待证"}</p>)}{chan.chart_context.comparisons.map(item => <p key={item.higher}>{item.higher}/{item.lower} · {item.stages ? Object.entries(item.stages).map(([direction,stage]) => `${direction === "up" ? "原上涨" : "原下跌"} ${stage.stage}`).join(" / ") : "证据不足"}</p>)}</details>}
            {chan.segment_decomposition && <details className="space-y-2 text-xs text-muted">
              <summary className="cursor-pointer font-medium">同级别分解与逐级上推</summary>
              <p>以已完成线段为输入。分解中的级别随走势结构递归，和日线、周线选项各自计算。</p>
              {chan.segment_decomposition.same_level.map((move, index) => <p key={index}>
                {moveNames[move.kind] ?? move.kind} · {move.start_dt.slice(0, 10)} 至 {move.end_dt.slice(0, 10)}
                {' · '}{move.complete ? '已闭合' : '未闭合'} · 中枢 {move.centers.length}
              </p>)}
              {chan.segment_decomposition.same_level.length === 0 && <p>已完成线段不足。</p>}
              {chan.segment_decomposition.recursive_levels.map(level => <details key={level.level}>
                <summary>递归第 {level.level} 层 · {level.count} 段</summary>
                {level.moves.map((move, index) => <p key={index}>
                  {moveNames[move.kind] ?? move.kind} · {move.start_dt.slice(0, 10)} 至 {move.end_dt.slice(0, 10)}
                  {' · '}{move.complete ? '已闭合' : '未闭合'}
                </p>)}
              </details>)}
            </details>}
            <p className="text-xs text-muted">蓝线为笔，橙线为线段，橙色虚线为未完成线段，紫色上下沿为中枢。</p>
          </div>}
          {tab === 'elliott' && <div className="space-y-3 text-sm">
            {data.elliott_search_budget && <p className="text-xs text-muted">本次波浪搜索 {data.elliott_search_budget.spent.toLocaleString()} / {data.elliott_search_budget.budget.toLocaleString()} 步{data.elliott_search_budget.exhausted ? " · 有阶段触及上限" : ""}</p>}
            {data.elliott_subdivision_search?.[data.period]?.exhausted && <p role="status" className="text-xs text-warning">
              部分细分搜索触及预算上限，未找到的细分不能视为不存在。
            </p>}
            {data.elliott_cross_period && <CrossPeriodEvidence evidence={data.elliott_cross_period} />}
            {data.elliott_grammar && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">有界局部递归浪树</summary>
              <p className="text-muted">候选 {data.elliott_grammar.candidate_count} · 不同区间 {data.elliott_grammar.distinct_intervals ?? "—"} · 已检查分割 {data.elliott_grammar.partitions_examined} / 组合 {data.elliott_grammar.combinations_examined ?? 0} · {data.elliott_grammar.search_bounded ? '限定范围搜索' : '当前范围搜索'} · {data.elliott_grammar.primary ? '主数已确认' : '父位待证，保留备选'}</p>
              {!!data.elliott_grammar.partial_candidate_count && <p className="text-muted">未完整搜索的区间还有 {data.elliott_grammar.partial_candidate_count} 个部分候选，不参与跨周期证明。</p>}
              {!!data.elliott_grammar.covered_ranges?.length && <details>
                <summary>查看实际搜索范围</summary>
                {data.elliott_grammar.covered_ranges.map(row => <p key={row.end}>
                  终点 {row.end} · 已检查起点 {row.completed_starts.join('、') || '无'}
                  {row.partial_start && ` · 预算截断于起点 ${row.partial_start}`}
                </p>)}
              </details>}
              {data.elliott_grammar.candidates.map((node, i) => <GrammarTree node={node} key={i} />)}
              {!!data.elliott_grammar.review_candidates?.length && <details className="space-y-2">
                <summary>特殊浪型 · 研究待核 {data.elliott_grammar.review_candidate_count ?? data.elliott_grammar.review_candidates.length}</summary>
                <p className="text-muted">子型待定和顺势平台等形态仅供人工核查，不计入普通候选或跨周期确认。</p>
                {data.elliott_grammar.review_candidates.map((node, i) => <GrammarTree node={node} key={i} />)}
              </details>}
            </details>}
            {data.elliott_top_down && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">月线 → 周线 → 日线联立分析</summary>
              <p className="text-muted">按父浪方向、浪型类别和价格窗口复核细级候选；不把周期对应关系当作已确认的精确子浪。</p>
              {data.elliott_top_down.counts.map(row => <div key={row.period} className="space-y-1">
                <p>{periods[row.period]} · {row.pattern ?? '证据不足'} · {row.direction ?? '—'} · {row.status}</p>
                {row.period === options.period && row.candidate_index != null && <button type="button" className={buttonClass} onClick={() => setScenario(row.candidate_index!)}>查看联立候选</button>}
              </div>)}
              {data.elliott_top_down.links.map(link => <p key={link.child}>{periods[link.parent]} {link.context.parent_leg} 浪 → {periods[link.child]} · {({ consistent: '一致', tension: '存在冲突', contradiction: '方向或时间不符' } as Record<string, string>)[link.verdict]} · {link.reason} · {link.survivors} 个候选</p>)}
            </details>}
            {wave ? <>
              <label className={labelClass}>浪型方案
                <select className={inputClass} value={scenario} onChange={e => setScenario(Number(e.target.value))}>
                  {data.elliott.map((item, i) => <option key={i} value={i}>
                    {i === 0 ? '主方案' : `备选 ${i}`} · {item.pattern} · {item.direction} · {item.status}
                  </option>)}
                </select>
              </label>
              <p>{wave.active_leg && `当前推演 ${wave.active_leg} 浪 · `}拐点确认 {wave.as_of} · 跨 {wave.degree.bars} 根 K 线 · 失效边界 {formatPrice(wave.invalidation)}</p>
              {wave.extension_leg && <p>第 {wave.extension_leg} 浪符合延长幅度指引，细分证据见下方。</p>}
              {wave.subdivision.length > 0 && <details>
                <summary className="cursor-pointer text-xs">展开子浪与逐层校验</summary>
                <WaveTree rows={wave.subdivision} />
              </details>}
              {wave.guidelines?.score != null && <p>软规则匹配 {(wave.guidelines.score * 100).toFixed(1)}%（排序分，非成功概率） · {Object.entries(wave.guidelines.components ?? {}).map(([key, value]) => `${({ fib: '斐波那契', time: '时间比例', alternation: '交替', channel: '通道', volume: '成交量', momentum: '动量背离' } as Record<string, string>)[key]} ${(value * 100).toFixed(0)}`).join(' · ')}</p>}
              {wave.market_guidelines?.volume && <p>量能规则 · {wave.market_guidelines.volume.status} · {Object.entries(wave.market_guidelines.volume.legs).map(([leg, v]) => `${leg} ${v ?? "缺失"}`).join(" / ")}</p>}
              {wave.market_guidelines?.momentum && <p>动量背离 · {wave.market_guidelines.momentum.status} · RSI {formatPrice(wave.market_guidelines.momentum.reference_rsi)} → {formatPrice(wave.market_guidelines.momentum.final_rsi)}</p>}
              {wave.fib_zones?.map((zone,i) => <p key={i}>同数浪斐波那契聚集区 {formatPrice(zone.low)}—{formatPrice(zone.high)} · {zone.contributions.length} 个价位</p>)}
              {wave.connector_evidence?.map(row => <p key={row.role}>{row.role} 连接浪 · {({
                unverified: '细分待证', geometry_only: '仅几何吻合', recursive_pass: '递归语法通过', budget_exhausted: '预算耗尽，待证',
              } as Record<string, string>)[row.status]} · {row.start}—{row.end}</p>)}
              {wave.classic_channels?.map(row => <p key={row.kind}>Frost/Prechter 通道 · {({
                initial_1_3_through_2: '1–3 过 2', revised_2_4_through_3: '2–4 过 3', revised_2_4_through_1: '2–4 过 1（备选）',
              } as Record<string, string>)[row.kind]} · 浪 {row.target_wave} {({
                touch: '触轨', no_touch: '未触轨', endpoint_before_channel_available: '端点早于通道可用', endpoint_not_confirmed: '端点待确认',
              } as Record<string, string>)[row.status]} · {row.known_at} 冻结</p>)}
              {wave.channels?.map(channel => <p key={channel.kind}>{channel.kind === 'base' ? '0–2 工程基准通道' : '2–4 工程加速通道'} · 每{data.period === "minute" ? "自然分钟" : "自然日"}斜率 {formatPrice(channel.slope)}{channel.target_date && ` · ${channel.target_date} 投影区间 ${formatPrice(channel.target_low)}—${formatPrice(channel.target_high)}`}</p>)}
              {wave.targets.length > 0 && <p>投影目标 {wave.targets.map(item => `${item.ratio} → ${formatPrice(item.price)}`).join(' · ')}</p>}
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                {wave.points.map(point => <span key={point.date}>{point.label} · {point.date} · {formatPrice(point.price)} · {point.confirmed_at} 确认</span>)}
              </div>
            </> : <p className="text-muted">当前样本没有通过规则的候选浪型。</p>}
          </div>}
          {tab === 'gann' && <div className="space-y-3 text-sm">
            {data.period === "minute" && <p className="text-xs text-muted">分钟江恩以确认拐点自动选锚，时间以实际 K 线根数计算，不混用自然日或交易日。</p>}
            {data.period !== "minute" && <form className="flex flex-wrap items-end gap-2" onSubmit={e => {
              e.preventDefault()
              setOptions(old => ({ ...old, anchor: anchorDraft || undefined,
                anchor_side: anchorDraft ? side : undefined, price_per_bar: unitDraft ? Number(unitDraft) : undefined }))
            }}>
              <label className={labelClass}>锚点日期<input className={inputClass} type="date" value={anchorDraft} onChange={e => setAnchorDraft(e.target.value)} /></label>
              <button className={buttonClass} type="button" aria-pressed={anchorPicking} onClick={() => setAnchorPicking(v => !v)}>
                {anchorPicking ? '点击一根 K 线…' : '从图上选点'}
              </button>
              <label className={labelClass}>锚点<select className={inputClass} value={side} onChange={e => setSide(e.target.value as 'low' | 'high')}>
                <option value="low">最低价</option><option value="high">最高价</option>
              </select></label>
              <label className={labelClass}>1×1 每根价格变化<input className={`${inputClass} w-24`} type="number" min="0.000001"
                max="1000000" step="any" placeholder="自动" value={unitDraft} onChange={e => setUnitDraft(e.target.value)} /></label>
              <button className={buttonClass} type="submit">应用</button>
            </form>}
            {data.gann_timing_replay && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs">
              <summary className="cursor-pointer font-medium">时间窗样本外对照</summary>
              {data.gann_timing_replay.samples ? <>
                <p>留后区间从 {data.gann_timing_replay.holdout_start} 起 · 窗口 ±{data.gann_timing_replay.tolerance_bars} 根 K 线</p>
                <p>江恩窗口 {data.gann_timing_replay.hits}/{data.gann_timing_replay.samples} · 后移 {data.gann_timing_replay.baseline_shift_bars} 根对照 {data.gann_timing_replay.baseline_hits}/{data.gann_timing_replay.samples} · 独立目标日期 {data.gann_timing_replay.unique_target_dates} 个</p>
                <p className="text-muted">同一目标日可能来自多个锚点，命中比例按窗口配对计算。</p>
                <div className="max-h-36 overflow-auto">
                  {data.gann_timing_replay.windows.map((row, i) => <p key={i}>{row.count} 根 · {row.target} {row.hit ? '命中' : '未命中'} · 对照 {row.baseline} {row.baseline_hit ? '命中' : '未命中'}</p>)}
                </div>
              </> : <p className="text-muted">留后区间内可同时验证的窗口不足。</p>}
            </details>}
            {data.research?.gann_hilo_holdout && <details className="space-y-1 text-xs"><summary>Krausz 后期衍生 HiLo 指标与留后对照（非江恩原典）</summary><p>{data.research?.gann_hilo_holdout.period} 日 · {data.research?.gann_hilo_holdout.direction ? moveNames[data.research?.gann_hilo_holdout.direction] : "数据不足"} · {formatPrice(data.research?.gann_hilo_holdout.line ?? null)}</p>{data.research?.gann_hilo_holdout.horizons.map(row => <p key={row.horizon}>{row.horizon} 日 · {row.samples} 个完成窗口 · 模型均值 {row.mean_return == null ? "—" : `${(row.mean_return*100).toFixed(2)}%`} · 随机对照 {row.random_mean == null ? "—" : `${(row.random_mean*100).toFixed(2)}%`} · p {row.p_value?.toFixed(3) ?? "—"}</p>)}</details>}
            {data.research?.gann_angle_holdout && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs">
              <summary className="cursor-pointer font-medium">1×1 角度留后收益检验</summary>
              {data.research?.gann_angle_holdout.samples > 0 ? <>
                <p>校准至 {data.research?.gann_angle_holdout.calibration_end} · 留后从 {data.research?.gann_angle_holdout.holdout_start} 起 · {data.research?.gann_angle_holdout.samples} 个收益观测</p>
                <p>模型收益 {data.research?.gann_angle_holdout.strategy_return == null ? '—' : `${(data.research?.gann_angle_holdout.strategy_return * 100).toFixed(2)}%`} · 持有基准 {data.research?.gann_angle_holdout.benchmark_return == null ? '—' : `${(data.research?.gann_angle_holdout.benchmark_return * 100).toFixed(2)}%`} · HAC t {formatPrice(data.research?.gann_angle_holdout.hac_t ?? null)}</p>
                {data.research?.gann_angle_holdout.placebo && <p>随机时点对照 · {data.research?.gann_angle_holdout.placebo.p_value == null ? "样本状态变化不足" : `p=${data.research?.gann_angle_holdout.placebo.p_value.toFixed(3)} · ${data.research?.gann_angle_holdout.placebo.draws} 次`}</p>}
                {data.research?.gann_angle_holdout.next_open_replay && <p>次日开盘模拟 · 收益 {(data.research?.gann_angle_holdout.next_open_replay.strategy_return * 100).toFixed(2)}% · 同轴基准 {(data.research?.gann_angle_holdout.next_open_replay.benchmark_return * 100).toFixed(2)}% · 一字价成交假设 {data.research?.gann_angle_holdout.next_open_replay.one_price_assumed_fills} 次</p>}
                <p className="text-muted">主表为收盘到收盘假设收益，单边成本 {data.research?.gann_angle_holdout.cost_bps} 基点；未模拟涨跌停、滑点和真实成交。</p>
              </> : <p>历史不足或校准区间无价格变动。</p>}
            </details>}
            {options.period === "day" && <label className={labelClass}><input type="checkbox" checked={options.verify_intraday ?? false} onChange={e => setOptions(old => ({...old, verify_intraday:e.target.checked}))}/>用原始分钟 K 核验双极值顺序</label>}
            {data.gann_intraday_evidence && <details className="text-xs space-y-1" open><summary>参与摆动计算的日内顺序证据 · {data.gann_intraday_evidence.ordered_count ?? 0}/{data.gann_intraday_evidence.requested_count ?? 0}</summary><p>{data.gann_intraday_evidence.reason ?? data.gann_intraday_evidence.status}</p>{data.gann_intraday_evidence.rows.map(row => <p key={row.date}>{row.date} · {row.order === "high_then_low" ? "先高后低" : row.order === "low_then_high" ? "先低后高" : "顺序未能唯一确定"} · {row.status}</p>)}</details>}
            {data.gann_weekly_trend && <p className="text-xs">已收盘周线主趋势 · {data.gann_weekly_trend.direction ?? "待确认"} · 结构突破 {data.gann_weekly_trend.structural_break_direction ?? "未确认"}</p>}
            {data.gann?.original_tools?.volume_observation && <p className="text-xs">当前量 / 前 {data.gann.original_tools.volume_observation.lookback} 根均量 · {data.gann.original_tools.volume_observation.ratio?.toFixed(2) ?? "数据不足"} 倍</p>}
            {data.gann?.original_tools?.angle_observations && <details className="space-y-1 text-xs"><summary>投影线触位与突破</summary>{data.gann.original_tools.angle_observations.map(ray => <p key={ray.ratio}>{ray.ratio} · {ray.position} · {ray.events.map(event => `${event.date} ${event.kind}`).join("；") || "暂无已观测事件"}</p>)}</details>}
            {data.gann_trend_indicators && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">江恩趋势指示器（日线高低点核心规则）</summary>
              <p className="text-muted">摆动方向与突破已确认顶底的方向分别记录；日内高低顺序不明时标记待确认。快速反转例外尚未接入。</p>
              {(['minor', 'main'] as const).map(key => {
                const item = data.gann_trend_indicators![key]
                return <div key={key} className="space-y-1">
                  <p>{item.reversal_days} 日趋势线 · 摆动 {item.direction ? moveNames[item.direction] : '待确认'} · 结构突破 {item.structural_break_direction ? moveNames[item.structural_break_direction] : '待确认'}</p>
                  <p>最近确认顶 {formatPrice(item.last_top)} · 最近确认底 {formatPrice(item.last_bottom)} · 日内歧义 {item.ambiguous_dates.length} 次</p>
                  {item.reverse_comparison && <p>反向价时对比 · {item.reverse_comparison.status === "observed" ? `价距${item.reverse_comparison.price_exceeded ? "超出" : "未超出"} · 时长${item.reverse_comparison.time_exceeded ? "超出" : "未超出"} · 结构${item.reverse_comparison.structure_broken ? "已破" : "未破"}` : "连续摆动证据不足"}</p>}
                  {item.active_extreme && <p>当前极值 {item.active_extreme.date} · {formatPrice(item.active_extreme.price)}</p>}
                  {item.turns.slice(-4).map(row => <p key={row.confirmed_at}>{row.kind === 'top' ? '顶' : '底'} · {row.date} · {formatPrice(row.price)} · {row.confirmed_at} 确认</p>)}
                  {item.breaks.slice(-2).map(row => <p key={row.date}>{row.date} · {moveNames[row.direction]}突破 {formatPrice(row.level)} · 极值 {formatPrice(row.price)}</p>)}
                </div>
              })}
            </details>}
            {data.gann_calendar_replay && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs">
              <summary className="cursor-pointer font-medium">自然日与交易日留后对照</summary>
              <p className="text-muted">使用锚点确认时已经公开的交易日历。自然日非交易日顺延；缺少行情或日历的窗口不计入命中率。</p>
              {(['calendar', 'session'] as const).map(axis => {
                const row = data.gann_calendar_replay![axis]
                const name = axis === 'calendar' ? '自然日' : '交易日'
                return <div key={axis} className="space-y-1">
                  <p>{name} · {row.samples ? `江恩 ${row.hits}/${row.samples} · 后移 ${row.baseline_shift_units} ${name}对照 ${row.baseline_hits}/${row.samples}` : '可验证窗口不足'} · 去重目标日 {row.unique_target_dates}</p>
                  {row.target_only_hit != null && <p>仅江恩命中 {row.target_only_hit} 次 · 仅对照命中 {row.baseline_only_hit} 次{row.hit_rate_delta != null && ` · 命中率差 ${(row.hit_rate_delta * 100).toFixed(1)} 个百分点`}</p>}
                  {row.exclusions && <p>纳入对照 {row.eligible_rate != null ? `${(row.eligible_rate * 100).toFixed(1)}%` : '—'} · 日历待发布 {row.exclusions.unpublished_calendar} · 行情缺档 {row.exclusions.missing_market_bar} · 未结算 {row.exclusions.unsettled} · 确认前 {row.exclusions.pre_confirmation} · 目标与对照同日 {row.exclusions.same_target}</p>}
                  <div className="max-h-28 overflow-auto">{row.windows.map((item, i) => <p key={i}>{item.count} {name} · {item.target} {item.hit ? '命中' : '未命中'} · 对照 {item.baseline} {item.baseline_hit ? '命中' : '未命中'}</p>)}</div>
                </div>
              })}
            </details>}
            {gann ? <>
              <p>锚点 {gann.anchor.date} / {formatPrice(gann.anchor.price)} · {gann.scale_mode === 'manual' ? '手动图表单位' : '工程摆动速度投影'} {formatPrice(gann.scale)} / 根 · 时价共振 {gann.confluence.active ? '进入窗口' : '未重合'}</p>
              {gann.time_count_modes && <p className="text-xs text-muted">普通时间窗口不计锚点当日；原版方正的自然日轴另有含首日口径。</p>}
              <p>时价方正参考价 {formatPrice(gann.price_time_square.price)} · 已走 {gann.elapsed_bars} 根</p>
              <div className="grid gap-4 xl:grid-cols-2">
                <table className="w-full text-left text-xs">
                  <caption className="mb-1 text-left text-sm font-medium">现代根式九方投影</caption>
                  <thead><tr><th>角度</th><th>下方</th><th>上方</th></tr></thead>
                  <tbody>{gann.square_of_nine.map(row => <tr key={row.angle}><td>{row.angle}°</td><td>{formatPrice(row.lower)}</td><td>{formatPrice(row.upper)}</td></tr>)}</tbody>
                </table>
                <table className="w-full text-left text-xs">
                  <caption className="mb-1 text-left text-sm font-medium">时间窗口</caption>
                  <thead><tr><th>步长</th><th>自然日</th><th>交易日</th><th>第 N 根</th></tr></thead>
                  <tbody>{gann.time_windows.map(row => <tr key={row.count}><td>{row.count}</td><td>{row.calendar_date ?? "—"}</td><td>{row.session_date ?? windowStatuses[row.session_status ?? ''] ?? '—'}</td><td>{row.bar_date ?? '—'}</td></tr>)}</tbody>
                </table>
              </div>
              {!!gann.original_squares?.length && <details className="space-y-2 text-xs">
                <summary className="cursor-pointer font-medium">原版三种时价方正</summary>
                {gann.original_squares.map(square => <div key={square.kind} className="overflow-x-auto">
                  <p>{squareNames[square.kind]} · {square.anchor_date} · {formatPrice(square.price_points)} 点
                    {square.known_at && ` · 锚确认 ${square.known_at}`}{square.breached_at && ` · ${square.breached_at} 越界`}</p>
                  <table className="w-full text-left">
                    <thead><tr><th>倍次</th><th>精确周期</th><th>整周期日期</th>
                      {square.period === 'day' && <><th>自然日</th><th>交易日</th></>}
                    </tr></thead>
                    <tbody>{square.windows.map(w => <tr key={w.multiple}>
                      <td>{w.multiple}</td><td>{formatPrice(w.exact_periods)}</td><td>{w.date ?? `第 ${w.whole_periods} 根`} {windowStatuses[w.axis_status?.date ?? ""]}</td>
                      {square.period === 'day' && <><td>{w.calendar_date ?? '—'} {windowStatuses[w.axis_status?.calendar_date ?? ""]}</td><td>{w.session_date ?? '—'} {windowStatuses[w.axis_status?.session_date ?? ""]}</td></>}
                    </tr>)}</tbody>
                  </table>
                </div>)}
              </details>}
              {data.gann_trend_indicators?.main?.rule_profile && <p className="text-xs text-muted">
                三日摆动依 1949 年第七章的连续日确认口径；前摆动高低破位另列。宽幅两日例外仍待原著案例验证。
              </p>}
              {gann.original_tools && <details className="space-y-2 text-xs">
                <summary className="cursor-pointer font-medium">原著版本化工具</summary>
                {gann.original_tools.divisions && <><p>区间中点 {formatPrice(gann.original_tools.divisions.midpoint)} · 极高折半 {formatPrice(gann.original_tools.divisions.absolute_half_high)}</p>
                  <div className="max-h-36 overflow-auto">{gann.original_tools.divisions.levels.map(row => <p key={row.ratio}>{row.ratio} · 低起 {formatPrice(row.from_low)} · 高回 {formatPrice(row.from_high)} · 极高分割 {formatPrice(row.absolute_high)}</p>)}</div></>}
                <GannGridResearch />
                {!!gann.research_atr_fans && <details><summary>确认锚点的波动标定 · 研究</summary>
                  {Object.entries(gann.research_atr_fans).map(([side, fan]) => <p key={side}>{side === "high" ? "高点" : "低点"} {fan.anchor_date} · {fan.known_at} 确认 · {fan.unit == null ? "标定证据不足" : `${fan.lookback} 根平均真实波幅 ${formatPrice(fan.unit)} / K 线`}</p>)}
                </details>}
                <p>六角环末 {gann.original_tools.hex_ring_ends.join(' · ')}</p>
                {gann.original_tools.point_swing.initial_turn && <p>首个已确认摆动锚 · {gann.original_tools.point_swing.initial_turn.date} · {gann.original_tools.point_swing.initial_turn.confirmed_at} 确认</p>}
                <p>适配版收盘价点数摆动 · {formatPrice(gann.original_tools.point_swing.reversal_points ?? null)} 点 · {moveNames[gann.original_tools.point_swing.direction ?? 'incomplete'] ?? '待确认'}</p>
                {gann.original_tools.anchor_events.slice(-5).map((event, i) => <p key={i}>{event.date} · {event.level} · {({touch: '触价', gap_over: '跳空跨越', break_up: '收盘上破', break_down: '收盘下破', retest_held: '回试守位', retest_failed: '回试失效'} as Record<string, string>)[event.kind]}</p>)}
                <div className="max-h-28 overflow-auto">{gann.original_tools.anniversaries.map(row => <p key={row.basis + row.count}>{row.count} {({calendar_years: '日历年', calendar_months: '日历月', calendar_days: '自然日'} as Record<string, string>)[row.basis]} · {row.date}</p>)}</div>
                <p className="text-muted">1941 首版商品专法与未校定外围刻度保持资料待核状态。</p>
              </details>}
              <p className="text-xs text-muted">区间八分位 {gann.range_divisions.map(row => formatPrice(row.price)).join(' · ')}</p>
            </> : <p className="text-muted">暂无可确认的锚点或自动尺度，可手选锚点并填写 1×1 尺度。</p>}
          </div>}
        </>}
      </div>
    </section>
  )
}

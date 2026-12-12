import { GannGridResearch } from './GannGridResearch'
import { GannSquareOfNine } from './GannSquareOfNine'
import { ChanCenterTransitions } from './ChanCenterTransitions'
import { CenterEvolutionTimeline, ChanF1Timeline } from './ChanF1Timeline'
import { GrammarTreeGraph, ThrowOverTimeline } from './ElliottGraphics'
import { useEffect, useMemo, useRef, useState } from 'react'
import { hashKey, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { SeriesMarker, Time, UTCTimestamp } from 'lightweight-charts'
import { AnalysisKChart, type LevelType, type PriceLevel } from './AnalysisKChart'
import type { KlineRow, LevelSeries, WaveIntervalRequest } from '@/lib/api'
import { api, type TheoryPeriod, type TheoryResult, type TheoryRequest, type WaveSubdivision, type TheoryForecast, type TheoryForecastCandidate } from '@/lib/api'
import {
  adjacentStatusName, chanBollStateName, chanDiseaseStageName, chanDivergenceCalibreName, chanDivergenceVerdictName, chanF1OriginLimitName, chanF1StatusName,
  chanFractalPhaseName, chanFxPowerName, chanGapStatusName, chanLevelName, chanMaBreakName,
  chanMaPointKindName, chanMaWarningStatusName, chanPointKindName, chanPointName,
  classicChannelKindName, classicChannelStatusName, connectorProofStatusName,
  crossPeriodReasonName, crossPeriodStatusName, directionName, elliottFamilyName, elliottSelectionStatusName,
  forecastScopeName, gannTimeFamily, gannTimeFamilyName,
  doubleRetracementStatusName, extensionRelationName, forecastMethodName,
  gannAnchorEventKindName, gannAngleEventKindName, gannAnglePositionName, gannIntradayStatusName,
  gannSquareKindName, gannWindowStatusName,
  guidelineComponentName, guidelineStatusName, moveKindName, periodName, throwOverStatusName, waveDegreeLabel, waveDegreeName,
  wavePathBasisName,
} from '@/lib/theoryLabels'
import type { PlotSeries } from '@/lib/lightweight-model'
import type { PlotDrawing } from '@/lib/custom-chart-indicators'
import { QK } from '@/lib/queryKeys'
import { earlyObservationCopy, forwardLedgerLabel, gannWindowCaveat, governanceDiscriminationCopy } from '@/lib/truthFdr'
import { StrictChanEvidence } from './StrictChanEvidence'
import { ResearchBadge, TheoryStatus } from './TheoryStatus'
import { TheoryWatch, watchDistances } from './TheoryWatch'

type Tab = 'chan' | 'elliott' | 'gann'
type Point = { date: string; price: number }

// 图上点选命中的理论元素（就近匹配结果），在检查器顶部呈现。
type PickedElement = { title: string; lines: string[]; matchedBars: number; priceKnown: boolean; note?: string }

const tabs = { chan: '缠论', elliott: '波浪理论', gann: '江恩理论' }
const periods = { day: '日线', week: '周线', month: '月线', minute: '分钟' }
const formatPrice = (price: number | null) => price == null ? '—' : price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
const labelClass = 'flex items-center gap-1.5 text-xs text-muted'
const inputClass = 'rounded-md border border-border bg-surface px-2 py-1.5 text-xs text-foreground'
const buttonClass = 'rounded-md border border-border px-2.5 py-1.5 text-xs'

const methodName = forecastMethodName
function geometryName(method:string) {
  const labels: [string,string][] = [['square_of_nine','现代九方价位'],['range_eighths','八分位'],['original_divisions','原著价位分割'],['frozen_fan_levels','观察日冻结角线']]
  const match=labels.find(([key])=>method.endsWith(key))
  const prefix=match ? method.slice(0,-match[0].length-1) : method
  const anchors: Record<string,string>={pivot:'自动拐点',manual:'手选锚点',main_top:'主趋势顶',main_bottom:'主趋势底',minor_top:'次趋势顶',minor_bottom:'次趋势底'}
  return (anchors[prefix]??prefix)+' · '+(match?.[1]??'几何参考')
}
function ForecastRow({row}: {row:TheoryForecastCandidate}) {
  return <div className="rounded-md border border-border/60 p-2 space-y-1">
    <p className="font-medium">{row.pattern ?? methodName(row.method)} · {row.direction==='up'?'向上':'向下'}{row.scope==='structure_watch'?'情景':''}</p>
    <p>触发 {row.trigger ? `${row.trigger.date} · ${formatPrice(row.trigger.price)}` : '无单一触发价'} · 锚点 {row.anchor_date} · 证据确认 {row.evidence_known_at}</p>
    <p>目标 {row.targets.length?row.targets.slice(0,4).map(formatPrice).join(' / '):'未给出价格目标'} · 失效/重数边界 {formatPrice(row.invalidation)}</p>
    <p>证据等级 {forecastScopeName(row.scope)}</p>
    {row.structural_boundary!=null && <p>结构限制 {formatPrice(row.structural_boundary)}</p>}
    {row.duration_reference && <p>时长参考：剩余 {row.duration_reference.min_remaining_bars}–{row.duration_reference.max_remaining_bars} 根（浪间比例指引）</p>}
    {row.scope==='continuation_proxy' && <p className="text-muted">仅方向延续参考</p>}
    {row.scope==='structure_watch' && <p className="text-muted">仅观察该结构与投射，暂不自动给出方向。</p>}
  </div>
}
function ForecastPanel({forecast,tab,joint}:{forecast:TheoryForecast;tab:Tab;joint:boolean}) {
  if(forecast.status==='unavailable') return <p role="status" className="text-xs text-muted">观察日或连续行情缺失，暂不生成预测。</p>
  const featured=forecast.selected[tab] ?? (tab==='elliott' && forecast.elliott[0]?.scope==='structure_watch' ? forecast.elliott[0] : null)
  const featuredKey=featured ? hashKey([featured]) : null
  const featuredIndex=featuredKey ? forecast[tab].findIndex(row=>hashKey([row])===featuredKey) : -1
  const alternatives=forecast[tab].filter((_,index)=>index!==featuredIndex)
  const status:Record<string,string>={unanimous:'三方方向一致（未校准）',partial_agreement:'部分方向一致',conflict:'方向有冲突',insufficient:'共同证据不足'}
  return <section className="space-y-2 rounded-md border border-border/60 p-3 text-xs" aria-label="当前走势条件研判">
    <header className="flex flex-wrap items-center justify-between gap-1"><h3 className="font-medium text-sm">当前走势条件研判</h3>{joint && <span className="text-muted">{status[forecast.agreement.status]??'待证'}</span>}</header>
    <p className="text-muted">观察 {forecast.origin_date} · 截面价 {formatPrice(forecast.origin_close)} · 历史形态与当前候选独立；规则得分未经概率校准。</p>
    {tab === 'elliott' && forecast.elliott_selection_status && <p>波浪主选 {elliottSelectionStatusName(forecast.elliott_selection_status)}{forecast.elliott_selection_status === 'tied' ? '：同区间多组主选证据打平，系统主动弃权，未指定主选情景。' : forecast.elliott_selection_status === 'unavailable' ? '：当前证据不足以指定主选。' : forecast.elliott_selection_status === 'watch_only' ? '：结构仍在形成，只展示观察情景，暂不投方向票。' : forecast.elliott_selection_status === 'no_valid_projection' ? '：主选的目标或失效条件未通过当前价格检查，不以备选替代。' : '。'}</p>}
    {joint && <dl className="grid grid-cols-3 gap-2">{(Object.keys(tabs) as Tab[]).map(key=><div key={key}><dt className="text-muted">{tabs[key]}</dt><dd>{forecast.selected[key]?forecast.selected[key]!.direction==='up'?'向上':'向下':'证据不足'}</dd></div>)}</dl>}
    {featured ? <ForecastRow row={featured}/>
      : <p className="text-muted">{tab === 'elliott' && forecast.elliott_selection_status === 'tied' ? '平票弃权：同区间多组主选证据打平，系统主动弃权，未指定主选情景。' : '当前周期无符合条件的预测候选。'}</p>}
    {alternatives.length>0 && <details className="space-y-2"><summary>备选证据（{alternatives.length}）</summary>{alternatives.map((row,i)=><ForecastRow key={row.method+row.anchor_date+i} row={row}/>)}</details>}
    {tab==='elliott' && !!forecast.stock_wave_projections?.length && <details className="space-y-2"><summary>个股历史同尺度浪型投射（{forecast.stock_wave_projections.length}）</summary>
      {forecast.stock_wave_projections.map((row,i)=><div key={row.method+row.anchor_date+row.radius+i} className="rounded-md border border-border/60 p-2 space-y-1"><p>{methodName(row.method)} · 锚点 {row.anchor_date} · 同尺度样本 {row.sample_count}/{row.eligible_count}</p><p>历史条件目标区间 {row.target_range.map(formatPrice).join(" / ")}</p><p>{row.median_target==null?"中位目标已触及或超出硬规则":`可观察中位目标 ${formatPrice(row.median_target)}`}{row.remaining_bars&&` · 剩余 ${row.remaining_bars[0]}–${row.remaining_bars[1]} 根`}</p><p className="text-muted">历史几何候选样本 · 独立留后评价</p></div>)}
    </details>}
    {tab==='gann' && <>
      {forecast.gann_geometry.length>0 && <details className="space-y-1"><summary>各锚点独立价格参考（{forecast.gann_geometry.length}）</summary>{forecast.gann_geometry.map((row,i)=><p key={row.method+i}>{geometryName(row.method)} · {row.direction==='up'?'上方':'下方'} {row.targets.slice(0,3).map(formatPrice).join(' / ')}</p>)}</details>}
      {(forecast.gann_time ?? []).length>0 && <details className="space-y-1"><summary>未来时间观察窗口（{(forecast.gann_time ?? []).length}）</summary>
        <p className="text-muted">真值层历史样本未显示区分度，仅作时间提醒，不参与方向确认。</p>
        {(['fixed_cycle', 'price_time', 'anniversary'] as const).map(family => {
          const rows = (forecast.gann_time ?? []).filter(row => gannTimeFamily(row.method) === family)
          if (!rows.length) return null
          return <div key={family} className="space-y-0.5">
            <p className="font-medium">{gannTimeFamilyName(family)} · {rows.length} 个窗口</p>
            {rows.slice(0, 4).map((row, i) => <p key={row.method + row.date + i}>{methodName(row.method)} · {row.axis === 'calendar_date' ? '自然日' : '交易日'} {row.date} · 锚点 {row.anchor_date}</p>)}
            {rows.length > 4 && <p className="text-muted">另有 {rows.length - 4} 个窗口</p>}
          </div>
        })}
      </details>}
      <p className="text-muted">价位与时间分开核对。时间窗仅供观察，不参与方向确认。</p>
    </>}
  </section>
}

function chartTime(value: string, intraday: boolean): Time {
  if (!intraday) return value.slice(0, 10)
  const iso = value.replace(' ', 'T')
  return Math.floor(Date.parse(/(?:Z|[+-]\d{2}:\d{2})$/.test(iso) ? iso : iso + '+08:00') / 1000) as UTCTimestamp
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


function CrossPeriodEvidence({ evidence }: { evidence: NonNullable<TheoryResult['elliott_cross_period']> }) {
  const reason = crossPeriodReasonName(evidence.reason)
  const adjacent = evidence.adjacent_period
  return <details className="space-y-2 text-xs rounded-md border border-border/60 p-3" open>
    <summary>跨周期端点与子浪复核</summary>
    {adjacent && <details className="space-y-1 rounded border border-border/60 p-2" open>
      <summary>月线 → 周线 → 日线 · {adjacentStatusName(adjacent.status)}</summary>
      <p>月线候选 {adjacent.candidate_index + 1} / {adjacent.tested_parents} · 日线子浪已核对 {adjacent.verified_legs}/{adjacent.legs.length}{adjacent.confirmed_at && ` · 最早确认 ${adjacent.confirmed_at}`}{adjacent.bounded && ' · 搜索范围受限'}</p>
      {adjacent.status === 'unresolved' && <p>{crossPeriodReasonName(adjacent.reason) ?? '暂未找到合法的周线子浪组合'}</p>}
      {adjacent.endpoints.map((point, i) => <p key={i}>月线 {point.period_date} · 周线 {point.date ?? '待证'} · 实际极值日 {point.source_date ?? '待证'} · {formatPrice(point.price)}</p>)}
      {adjacent.legs.map((leg, i) => leg.finer_proof && <div key={i}>
        <p>{leg.start.date}—{leg.end.date} · {crossPeriodReasonName(leg.finer_proof.reason) ?? crossPeriodStatusName(leg.finer_proof.status)}</p>
        {leg.wave_path && <p>周线子浪浪位路径 {leg.wave_path} · {wavePathBasisName(leg.wave_path_basis ?? 'reconciled')}</p>}
        {!!leg.finer_proof.leg_wave_paths?.some(path => path) && <p>日线子浪浪位路径 {leg.finer_proof.leg_wave_paths.filter(path => path).join(' · ')}</p>}
        {leg.chosen && <GrammarTreeGraph node={leg.chosen} />}
      </div>)}
    </details>}
    <p>{evidence.period === 'month' ? '月线直接核对日线' : '周线直接核对日线'}</p>
    {evidence.daily_axis && <p>连续日线 {evidence.daily_axis.start ?? '无'}—{evidence.daily_axis.end ?? '无'}{evidence.daily_axis.missing_count > 0 && ' · 已从最后一个缺档交易日之后复核'}</p>}
    {evidence.alternatives && <p>
      已比较 {evidence.alternatives.length} 个父浪候选 · 选中第 {(evidence.candidate_index ?? 0) + 1} 个
      {' · 搜索 '}{evidence.search_evaluations}/{evidence.search_budget}
    </p>}
    <p>{crossPeriodStatusName(evidence.status)} · {evidence.bounded ? '搜索范围受限' : '已检查当前候选'}</p>
    {reason && <p>{reason}</p>}
    {!!evidence.alternatives?.length && <details><summary>其他父浪候选及原因</summary>
      {evidence.alternatives.map(row => <p key={row.candidate_index}>第 {row.candidate_index + 1} 个 · {elliottFamilyName(row.family)} · {crossPeriodStatusName(row.status)}{row.reason && crossPeriodReasonName(row.reason) && ` · ${crossPeriodReasonName(row.reason)}`}</p>)}
    </details>}
    {evidence.endpoints.map(point =>
      <p key={point.period_date}>{point.period_date} → {point.date ?? '实际转折日未唯一确定'} · {formatPrice(point.price)}</p>
    )}
    {evidence.legs.map(leg => <div key={leg.start.date}>
      <p>{leg.start.date}—{leg.end.date} · {leg.recursive_count} 个递归候选 · {leg.leaf_count ?? 0} 个最细几何候选{leg.scaled_count ? ` · ${leg.scaled_count} 个多尺度候选` : ""}{leg.endpoint_status && crossPeriodReasonName(leg.endpoint_status) && ` · ${crossPeriodReasonName(leg.endpoint_status)}`}{leg.search_bounded && ' · 搜索范围受限'}</p>
      {leg.wave_path && <p>子浪浪位路径 {leg.wave_path} · {wavePathBasisName(leg.wave_path_basis ?? 'reconciled')}</p>}
      {leg.chosen && <GrammarTreeGraph node={leg.chosen} />}
    </div>)}
  </details>
}

export interface TheoryScreenPreview {
  taskId: string
  options: Pick<TheoryRequest, 'period' | 'as_of' | 'price_basis' | 'bi_standard'>
  theory: Tab
}

export interface MarketChartLayer {
  rows: KlineRow[]
  inputBars?: KlineRow[]
  levels?: Record<LevelType, PriceLevel[]>
  series?: LevelSeries
  dates?: string[]
  loading?: boolean
  error?: boolean
  selected: boolean
  onToggle: () => void
}

const THEORY_KEYS = Object.keys(tabs) as Tab[]
const EMPTY_BARS: KlineRow[] = []

// A latest quote chart can differ from the proof chart even when both say
// "daily qfq" (in-progress candle, provider revision, or a suspended gap).
export function matchesPriceLayer(live: KlineRow[], evidence: KlineRow[]) {
  if (!live.length || live.length > evidence.length) return false
  return live.every((row, index) => {
    const bar = evidence[evidence.length - live.length + index]
    return row.date === bar.date && row.open === bar.open && row.high === bar.high
      && row.low === bar.low && row.close === bar.close && (row.volume ?? null) === (bar.volume ?? null)
  })
}

function sameChartRequest(previous: TheoryRequest & {screen_task?: string}, next: TheoryRequest & {screen_task?: string}) {
  return previous.period === next.period && previous.as_of === next.as_of
    && (previous.price_basis ?? 'raw') === (next.price_basis ?? 'raw')
    && previous.minutes === next.minutes && previous.session_count === next.session_count
    && previous.screen_task === next.screen_task
}

export function ThreeTheories({ symbol, screenPreview, market, active = true }: {
  symbol: string; screenPreview?: TheoryScreenPreview; market?: MarketChartLayer; active?: boolean
}) {
  const [reconstructed, setReconstructed] = useState(false)
  const locked = !!screenPreview
  const [tab, setTab] = useState<Tab>(() => {
    if (screenPreview) return screenPreview.theory
    const value = new URLSearchParams(window.location.search).get('theory')
    return value === 'elliott' || value === 'gann' ? value : 'chan'
  })
  const [options, setChartOptions] = useState<TheoryRequest>(() => {
    if (screenPreview) return screenPreview.options
    const initial = new URLSearchParams(window.location.search)
    const period = initial.get('period'), basis = initial.get('basis'), cutoff = initial.get('as_of'), standard = initial.get('bi_standard')
    return { period: period === 'week' || period === 'month' || period === 'minute' ? period : 'day',
      ...(basis === 'qfq' || basis === 'hfq' ? { price_basis: basis } : {}),
      ...(standard === '81' || standard === '106' || standard === '2007-09-18' ? { bi_standard: standard } : {}),
      ...(cutoff && /^\d{4}-\d{2}-\d{2}$/.test(cutoff) ? { as_of: cutoff } : {}) }
  })
  const setOptions: typeof setChartOptions = value => { if (!locked) setChartOptions(value) }
  const [extraLayers, setExtraLayers] = useState<Tab[]>([])
  const [chosenScenario, setScenarioIndex] = useState<number | null>(null)
  const [rangePicker, setRangePicker] = useState<{ key: string; group: number; variant: number | null } | null>(null)
  const [interval, setInterval] = useState<{ key: string; input: WaveIntervalRequest; variant: number | null } | null>(null)
  const setScenario = (index: number | null) => { setRangePicker(null); setInterval(null); setScenarioIndex(index) }
  const [joint, setJoint] = useState(false)
  const [anchorDraft, setAnchorDraft] = useState('')
  const [side, setSide] = useState<'low' | 'high'>('low')
  const [unitDraft, setUnitDraft] = useState('')
  const [anchorPicking, setAnchorPicking] = useState(false)
  const [insp, setInsp] = useState<'evidence' | 'research' | 'provenance'>('evidence')
  const inspectorRef = useRef<HTMLDetailsElement>(null)
  const [picked, setPicked] = useState<PickedElement | null>(null)
  useEffect(() => {
    const url = new URL(window.location.href)
    if (!active || locked || url.pathname !== '/stock-analysis') return
    url.searchParams.set('symbol', symbol)
    url.searchParams.set('theory', tab)
    url.searchParams.set('period', options.period)
    url.searchParams.set('basis', options.price_basis ?? 'raw')
    url.searchParams.set('bi_standard', options.bi_standard ?? '81')
    if (options.as_of) url.searchParams.set('as_of', options.as_of)
    else url.searchParams.delete('as_of')
    window.history.replaceState(window.history.state, '', url)
  }, [active, locked, symbol, tab, options.period, options.price_basis, options.as_of, options.bi_standard])
  useEffect(() => { setPicked(null) }, [symbol, active, tab, chosenScenario, rangePicker, interval, options.period, options.as_of, options.price_basis, options.minutes, options.session_count, options.anchor, options.bi_standard])
  const overlays = active ? [tab, ...extraLayers.filter(layer => layer !== tab)] : []
  const client = useQueryClient()
  const axisCache = useRef<{ symbol: string; window: TheoryRequest; bars: KlineRow[]; digest: string } | null>(null)
  const screenTask = screenPreview && !reconstructed ? { screen_task: screenPreview.taskId } : {}
  const fullRequest = { ...options, section: 'all' as const, detail_only: false, ...screenTask,
    ...(overlays.includes('elliott') ? { wave_coarse: true } : {}) }
  const request = overlays.length > 1 || client.getQueryData(QK.stockTheories(symbol, fullRequest))
    ? fullRequest : { ...options, section: tab, detail_only: !joint, ...screenTask }
  const result = useQuery({
    queryKey: QK.stockTheories(symbol, request),
    queryFn: async ({ signal }) => {
      const prior = axisCache.current
      const cached = prior?.symbol === symbol && sameChartRequest(prior.window, request) ? prior : null
      const payload = await api.stockTheories(symbol, cached ? {...request, chart_sha256: cached.digest} : request, signal)
      const digest = payload.provenance?.input_bars_sha256
      if (payload.chart_reused && (!cached || cached.digest !== digest)) {
        throw new Error('行情版本不匹配，请重新加载当前截面。')
      }
      const bars = payload.chart_reused ? cached!.bars : payload.bars
      if (!signal.aborted && bars.length && digest && payload.symbol === symbol) {
        axisCache.current = {symbol, window: request, bars, digest}
      }
      return payload.chart_reused ? {...payload, bars} : payload
    },
    enabled: active,
    // Keep the same candle axis while loading another layer. Do not paint
    // stale evidence or permit saving it against the new selection.
    placeholderData: (previous, query) => !locked && query?.queryKey[1] === symbol
      && sameChartRequest(query.queryKey[2], request) ? previous : undefined,
    staleTime: screenPreview && !reconstructed ? 0 : 60_000,
  })
  const response = active && !(locked && result.isError) ? result.data : undefined
  const data = result.isPlaceholderData ? undefined : response
  // F1 前向账本: 全市场收盘快照登记的已确认 F1 点累计数, 与当前个股截面无关。
  const ledger = useQuery({
    queryKey: QK.forwardLedger,
    queryFn: () => api.getForwardLedger(),
    staleTime: 60_000,
  })
  const truth = useQuery({ queryKey: QK.truthReport, queryFn: () => api.getTruthReport(), staleTime: 60_000,
    enabled: active && options.period === 'day' && options.price_basis === 'qfq' && (options.bi_standard ?? '81') === '81' })
  const truthReport = options.period === 'day' && options.price_basis === 'qfq' && (options.bi_standard ?? '81') === '81'
    && truth.data?.algorithm_sha256 === data?.provenance?.algorithm_sha256 ? truth.data : undefined
  const drawData = data
  const observation = useMutation({
    mutationFn: api.createResearchObservation,
    onSuccess: () => { void client.invalidateQueries({ queryKey: QK.todayResearch }) },
  })
  const candidate = data?.forecast?.status === 'available' && data.forecast.selected[tab] || null
  const draftSignature = candidate ? data?.observation_draft_sha256?.[tab] ?? null : null
  const [observationDraft, setObservationDraft] = useState<{signature: string; threshold: string} | null>(null)
  const waves = useMemo(() => data ? [...data.elliott, ...(data.elliott_coarse ?? [])] : [], [data])
  const reportedOrder = data?.elliott_history_order
  const ranked = !!reportedOrder && reportedOrder.length === waves.length && new Set(reportedOrder).size === waves.length
    && reportedOrder.every(index => Number.isInteger(index) && index >= 0 && index < waves.length)
  const waveOrder = ranked ? reportedOrder : waves.map((_, index) => index)
  // candidate_index in the top-down proof still addresses the original
  // Elliott array. Only the default and the order of buttons change.
  const scenario = chosenScenario != null && waves[chosenScenario]
    ? chosenScenario : (waveOrder[0] ?? 0)
  const coarseRanges = data?.elliott_coarse_ranges ?? []
  const rangeKey = [symbol, data?.period, data?.cutoff, options.price_basis, data?.provenance?.input_bars_sha256].join(':')
  const activeRange = rangePicker?.key === rangeKey ? rangePicker : null
  const suggestedRange = coarseRanges[activeRange?.group ?? 0]
  const activeInterval = interval?.key === rangeKey ? interval : null
  const chartDigest = data?.provenance?.input_bars_sha256
  const intervalRequest = activeInterval && chartDigest ? {
    ...options, ...screenTask, section: 'elliott' as const, detail_only: true,
    chart_sha256: chartDigest, ...activeInterval.input,
  } : null
  const intervalQuery = useQuery({
    queryKey: QK.stockTheories(symbol, intervalRequest ?? { wave_interval_idle: true }),
    queryFn: ({ signal }) => api.stockWaveInterval(symbol, intervalRequest!, signal),
    enabled: active && tab === 'elliott' && intervalRequest !== null,
    retry: false, staleTime: 60_000,
  })
  const intervalResult = intervalQuery.data?.chart_sha256 === chartDigest ? intervalQuery.data?.interval : undefined
  const rangeGroup = activeInterval
    ? (intervalResult && intervalResult.status !== 'outside_chart' ? intervalResult : undefined)
    : suggestedRange
  const rangeIndex = activeInterval ? activeInterval.variant : activeRange?.variant
  const rangeVariant = rangeIndex != null ? rangeGroup?.paths[rangeIndex] : undefined
  const rangeWave = useMemo<TheoryResult['elliott'][number] | undefined>(() => {
    if (!data || !rangeGroup || !rangeVariant) return undefined
    const { at, up } = rangeVariant
    if (at.some(([index, known]) => !data.bars[index] || !data.bars[known])) return undefined
    const labels = rangeGroup.family === 'I' ? ['0', '1', '2', '3', '4', '5'] : ['0', 'A', 'B', 'C']
    return {
      pattern: rangeGroup.family === 'I' ? '五浪推动' : '锯齿调整', direction: up ? '上行' : '下行',
      status: rangeVariant.skipped ? '跨小拐点 · 细分待确认' : '细粒度 · 细分待确认', recognition_scope: 'coarse_geometry_only',
      skipped_pivots: rangeVariant.skipped,
      as_of: data.bars[Math.max(...at.map(([, known]) => known))].date,
      span: { bars: rangeGroup.end - rangeGroup.start, pivot_radius: Math.max(...at.map(([idx, known]) => known - idx)) },
      points: at.map(([idx, known], i) => ({ date: data.bars[idx].date, confirmed_at: data.bars[known].date,
        label: labels[i], price: (i % 2 === 1) === up ? data.bars[idx].high : data.bars[idx].low })),
      subdivision: [], targets: [], active_leg: null, invalidation: null,
    }
  }, [data, rangeGroup, rangeVariant])
  const wave = rangeWave ?? waves[scenario]
  const primaryWave = data?.elliott.find(item => item.status !== '仅供复核' && !item.recognition_scope)
  const gann = data?.gann
  const chan = data?.chan
  const currentMovements = data?.overview?.f1_count ?? chan?.f1?.levels[0]?.movements.length ?? 0
  const cross = data?.elliott_cross_period
  const crossStatus = data?.overview?.cross_status ?? cross?.status
  const adjacentStatus = data?.overview?.adjacent_status ?? cross?.adjacent_period?.status
  const gannAnchor = data?.overview?.gann_anchor ?? gann?.anchor
  const chart = useMemo(() => {
    const data = drawData
    const wave = rangeWave ?? waves[scenario]
    const gann = data?.gann
    const intraday = data?.period === 'minute'
    const series: PlotSeries[] = []
    const markers: SeriesMarker<Time>[] = []
    const drawings: PlotDrawing[] = []
    if ((tab === 'chan' || extraLayers.includes('chan')) && data?.chan) {
      const structures = data.chan
      const strokes = structures.bis.map((b, index) => ({
        forming: index === structures.bis.length - 1,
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
        const points = [{ date: stroke.start, price: stroke.startPrice }, { date: stroke.end, price: stroke.endPrice }]
        if (stroke.forming) series.push(line('stroke-forming', points, '#60a5fa', 2, intraday))
        else path.push(...points)
      }
      if (path.length) series.push(line('strokes', path, '#60a5fa', 0, intraday))
      structures.xds.forEach((segment, i) => series.push(line(
        `segment-${i}`,
        [{ date: segment.start[0], price: segment.start[1] }, { date: segment.end[0], price: segment.end[1] }],
        '#f59e0b', segment.complete ? 0 : 2, intraday,
      )))
      for (const [kind, zones, color, fill] of [
        ['bi', structures.bi_zss, '#818cf8', 'rgba(129,140,248,0.20)'], ['xd', structures.xd_zss, '#c084fc', 'rgba(192,132,252,0.20)'],
      ] as const) {
        zones.slice(-12).forEach((z, i) => {
          // 中枢画成半透明色带（band 原语填充 ZG—ZD 之间），边沿保留实线标出上下沿价位。
          drawings.push({ kind: 'band', color: fill, points: [
            { time: chartTime(z.start_dt, intraday), value: z.zg, end_value: z.zd },
            { time: chartTime(z.end_dt, intraday), value: z.zg, end_value: z.zd },
          ] })
          for (const bound of ['zg', 'zd'] as const) {
            series.push(line(`${kind}-${i}-${bound}`, [
              { date: z.start_dt, price: z[bound] }, { date: z.end_dt, price: z[bound] },
            ], color, 0, intraday))
          }
        })
      }
      for (const [signals, buy] of [[structures.buy_points, true], [structures.sell_points, false]] as const) {
        for (const signal of signals) markers.push({
          time: chartTime(signal.dt, intraday), color: buy ? '#34d399' : '#fb7185', text: `${chanPointName(signal.type, buy ? 'buy' : 'sell')}候选`,
          position: buy ? 'belowBar' : 'aboveBar', shape: buy ? 'arrowUp' : 'arrowDown',
        })
      }
    }
    if ((tab === 'elliott' || extraLayers.includes('elliott')) && data && wave) {
      series.push(line('waves', wave.points, '#a78bfa', !wave.recognition_scope && wave.status !== '形成中' && wave.status !== '仅供复核' && wave.points.every(point => point.confirmed_at) ? 0 : 2, intraday))
      // 备选情景以灰色虚线幽灵线同图呈现，分歧落在哪一浪一眼可见。
      waves.forEach((item, i) => {
        if (i !== scenario && !item.recognition_scope && item.points.length > 1) series.push(line(`wave-alt-${i}`, item.points, '#71717a', 2, intraday))
      })
      for (const point of wave.points) markers.push({
        // 标记不支持分级字体：用浪级记号本身（括号/罗马/大小写）区分浪级，与后端 wave_label 模板一致。
        time: chartTime(point.date, intraday), color: '#a78bfa', text: waveDegreeLabel(wave.wave_degree?.index, point.label), position: 'aboveBar', shape: 'circle',
      })
      // 斐波那契时间窗与江恩时间窗同式打标：已到达的窗口日期在主图底部标记，
      // 与证据页「斐波那契时间观察窗」列表同源；未到达（date 为空）的不画。
      if (!intraday) for (const w of data.elliott_fib_time_windows?.windows ?? []) {
        if (w.date) markers.push({
          time: chartTime(w.date, intraday), color: '#a78bfa', text: `时窗 ${w.offset_bars}`, position: 'belowBar', shape: 'circle',
        })
      }
    }
    if ((tab === 'gann' || extraLayers.includes('gann')) && data && gann) {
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
      // 历史尺度角度线（2×1、1×2 历史剖面）与扇同锚：以虚线射线画到当前根的
      // 投影价，与原著工具列表中的 historical_angles 同源；随江恩图层开关显隐。
      if (last) for (const row of gann.original_tools?.historical_angles ?? []) {
        if (row.status === 'source_backed' && Number.isFinite(row.price)) series.push({ ...line(`hist-angle-${row.profile_id}`, [
          { date: gann.anchor.date, price: gann.anchor.price }, { date: last, price: row.price },
        ], '#38bdf8', 2, intraday), range })
      }
      // 时间窗在主图底部打标记（落在可见行情区间内的窗口），与下方时间窗表同源。
      if (!intraday) {
        const firstBar = data.bars[0]?.date.slice(0, 10)
        const lastBar = data.bars.at(-1)?.date.slice(0, 10)
        for (const w of gann.time_windows) {
          const d = w.bar_date ?? w.session_date ?? w.calendar_date
          if (d && firstBar && lastBar && d >= firstBar && d <= lastBar) markers.push({
            time: chartTime(d, false), color: '#f59e0b', text: `窗 ${w.count}`, position: 'belowBar', shape: 'circle',
          })
        }
      }
    }
    // Plot only exact candle coordinates. A secondary line or marker must
    // not insert a synthetic slot into the shared candlestick time scale.
    const times = new Set(data?.bars.map(row => chartTime(row.date, intraday)))
    const lines = series.map(spec => ({ ...spec, data: spec.data.filter(point => times.has(point.time)) }))
      .filter(spec => spec.data.length > 1)
    const plottedMarkers = markers.filter(marker => times.has(marker.time))
      .sort((a, b) => String(a.time).localeCompare(String(b.time)))
    const bands = drawings.filter(drawing => drawing.points.every(point => times.has(point.time)))
    return { series: lines, markers: plottedMarkers, drawings: bands.length ? [bands] : undefined }
  }, [drawData, extraLayers, tab, scenario, rangeWave, waves])

  const liveDaily = options.period === 'day' && !options.as_of && (options.price_basis ?? 'raw') === 'qfq' && !locked
  // Same-price-scale ordinary candles can stay visible during the first request,
  // but disappear for a definitive empty/error outcome or historical windows.
  const loadingMarket = active && liveDaily && !response && result.isPending && !!market?.rows.length
  const chartRows = !active || loadingMarket ? market?.rows ?? EMPTY_BARS
    : response?.bars.length ? response.bars : response?.historical_preview?.bars ?? EMPTY_BARS
  const liveComparable = liveDaily && !!response?.bars.length && !!market?.inputBars && matchesPriceLayer(market.inputBars, chartRows)
  const drawLevels = !!market && (!active || (market.selected && liveComparable))
  const intraday = active && options.period === 'minute'
  const intradayPrice = useMemo<PlotSeries | undefined>(() => intraday ? {
    id: 'price', type: 'Candlestick', pane: 0,
    data: chartRows.map(row => ({ time: chartTime(row.date, true), open: row.open, high: row.high, low: row.low, close: row.close })),
  } : undefined, [chartRows, intraday])
  const horizon = !active ? 'day:latest:qfq'
    : [options.period, options.as_of ?? 'latest', options.price_basis ?? 'raw',
        intraday ? options.minutes ?? 5 : '', intraday ? options.session_count ?? 10 : '',
        response?.historical_preview?.as_of ?? ''].filter(Boolean).join(':')
  const windowKey = `${symbol}:${horizon}${locked ? `:${screenPreview.taskId}:${reconstructed}` : ''}`


  function changeWindow(period: TheoryPeriod, asOf: string) {
    if (locked) return
    setScenario(null)
    setAnchorDraft('')
    setAnchorPicking(false)
    setOptions(current => ({ period, as_of: asOf || undefined, bi_standard: current.bi_standard, price_basis: current.price_basis, verify_intraday: current.verify_intraday, minutes: current.minutes, session_count: current.session_count }))
  }

  // 检查器「溯源」页签：复算指纹、搜索预算与规则书版本集中在此，不占正文。
  const provenancePane = data?.provenance ? <div className="space-y-1 break-all text-xs text-muted">
    <p>分析 K 线 {data.provenance.observed_rows} 根 · {data.provenance.first_bar} 至 {data.provenance.last_bar}</p>
    <p>分析 K 线 SHA-256 {data.provenance.input_bars_sha256}</p>
    <p>原始日 K SHA-256 {data.provenance.raw_daily_sha256}</p>
    <p>可见交易日历 SHA-256 {data.provenance.visible_sessions_sha256}</p>
    {data.provenance.rulebook && <p>规则书 {data.provenance.rulebook.version} · 成笔口径 {data.provenance.rulebook.chan_stroke_profile}</p>}
    {data.elliott_search_budget && <p>波浪搜索 {data.elliott_search_budget.spent.toLocaleString()} / {data.elliott_search_budget.budget.toLocaleString()} 步{data.elliott_search_budget.exhausted ? ' · 有阶段触及上限' : ''}</p>}
    {data.elliott_subdivision_search?.[data.period] && <p>细分搜索 {data.elliott_subdivision_search[data.period]!.spent.toLocaleString()} / {data.elliott_subdivision_search[data.period]!.budget.toLocaleString()} 步{data.elliott_subdivision_search[data.period]!.exhausted ? ' · 触及上限，未找到 ≠ 不存在' : ''}</p>}
  </div> : <p className="text-xs text-muted">暂无溯源信息。</p>

  // 检查器「研究」页签：研究层与规则层物理分区，研究数字不进入结论条。
  const researchPane = <div className="space-y-3 text-xs">
    <p className="flex items-center gap-2 text-muted"><ResearchBadge />研究层证据仅供人工核查，不进入结论条与规则层判断。</p>
    {ledger.data ? <p>股票日线前复权 81 笔：{forwardLedgerLabel(ledger.data.registered, ledger.data.resolved)}{ledger.data.backfill_pending && " · 回填待重试"}
      {ledger.data.previous_versions?.map(v=><span className="block" key={v.algorithm}>历史版本 {v.algorithm.slice(0,8)} · 登记 {v.registered} · 待核验 {v.pending}</span>)}</p>
      : ledger.isError ? <p className="text-muted">前向账本暂不可用。</p> : null}
    {data?.research?.gann_wide_reversal && <p>江恩宽幅两日反转（研究）：{data.research.gann_wide_reversal.direction ?? "未确认"}，不参与方向确认。</p>}
    {!!data?.elliott_grammar?.review_candidates?.length && <details className="space-y-2">
      <summary className="cursor-pointer font-medium">波浪特殊浪型 · 研究待核 {data.elliott_grammar.review_candidate_count ?? data.elliott_grammar.review_candidates.length} <ResearchBadge /></summary>
      <p className="text-muted">子型待定和顺势平台等形态仅供人工核查，不计入普通候选或跨周期确认。</p>
      {data.elliott_grammar.review_candidates.map((node, i) => <GrammarTreeGraph node={node} key={i} />)}
    </details>}
    {data?.gann_timing_replay && <details className="space-y-2 rounded-md border border-border/60 p-3">
      <summary className="cursor-pointer font-medium">江恩时间窗样本外对照 <ResearchBadge /></summary>
      {data.gann_timing_replay.samples ? <>
        <p>留后区间从 {data.gann_timing_replay.holdout_start} 起 · 窗口 ±{data.gann_timing_replay.tolerance_bars} 根 K 线</p>
        <p>江恩窗口 {data.gann_timing_replay.hits}/{data.gann_timing_replay.samples} · 后移 {data.gann_timing_replay.baseline_shift_bars} 根对照 {data.gann_timing_replay.baseline_hits}/{data.gann_timing_replay.samples} · 独立目标日期 {data.gann_timing_replay.unique_target_dates} 个</p>
        <p className="text-muted">同一目标日可能来自多个锚点，命中比例按窗口配对计算。</p>
        <div className="max-h-36 overflow-auto">
          {data.gann_timing_replay.windows.map((row, i) => <p key={i}>{row.count} 根 · {row.target} {row.hit ? '命中' : '未命中'} · 对照 {row.baseline} {row.baseline_hit ? '命中' : '未命中'}</p>)}
        </div>
      </> : <p className="text-muted">留后区间内可同时验证的窗口不足。</p>}
    </details>}
    {data?.gann_calendar_replay && <details className="space-y-2 rounded-md border border-border/60 p-3">
      <summary className="cursor-pointer font-medium">江恩自然日与交易日留后对照 <ResearchBadge /></summary>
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
    {data?.research?.gann_hilo_holdout && <details className="space-y-1"><summary className="cursor-pointer font-medium">Krausz 后期衍生 HiLo 指标与留后对照（非江恩原典） <ResearchBadge /></summary><p>{data.research.gann_hilo_holdout.period} 日 · {data.research.gann_hilo_holdout.direction ? moveKindName(data.research.gann_hilo_holdout.direction) : "数据不足"} · {formatPrice(data.research.gann_hilo_holdout.line ?? null)}</p>{data.research.gann_hilo_holdout.horizons.map(row => <p key={row.horizon}>{row.horizon} 日 · {row.samples} 个完成窗口 · 模型均值 {row.mean_return == null ? "—" : `${(row.mean_return*100).toFixed(2)}%`} · 随机对照 {row.random_mean == null ? "—" : `${(row.random_mean*100).toFixed(2)}%`} · p {row.p_value?.toFixed(3) ?? "—"}</p>)}</details>}
    {data?.research?.gann_angle_holdout && <details className="space-y-2 rounded-md border border-border/60 p-3">
      <summary className="cursor-pointer font-medium">江恩 1×1 角度留后收益检验 <ResearchBadge /></summary>
      {data.research.gann_angle_holdout.samples > 0 ? <>
        <p>校准至 {data.research.gann_angle_holdout.calibration_end} · 留后从 {data.research.gann_angle_holdout.holdout_start} 起 · {data.research.gann_angle_holdout.samples} 个收益观测</p>
        <p>模型收益 {data.research.gann_angle_holdout.strategy_return == null ? '—' : `${(data.research.gann_angle_holdout.strategy_return * 100).toFixed(2)}%`} · 持有基准 {data.research.gann_angle_holdout.benchmark_return == null ? '—' : `${(data.research.gann_angle_holdout.benchmark_return * 100).toFixed(2)}%`} · HAC t {formatPrice(data.research.gann_angle_holdout.hac_t ?? null)}</p>
        {data.research.gann_angle_holdout.placebo && <p>随机时点对照 · {data.research.gann_angle_holdout.placebo.p_value == null ? "样本状态变化不足" : `p=${data.research.gann_angle_holdout.placebo.p_value.toFixed(3)} · ${data.research.gann_angle_holdout.placebo.draws} 次`}</p>}
        {data.research.gann_angle_holdout.next_open_replay && <p>次日开盘模拟 · 收益 {(data.research.gann_angle_holdout.next_open_replay.strategy_return * 100).toFixed(2)}% · 同轴基准 {(data.research.gann_angle_holdout.next_open_replay.benchmark_return * 100).toFixed(2)}% · 一字价成交假设 {data.research.gann_angle_holdout.next_open_replay.one_price_assumed_fills} 次</p>}
        <p className="text-muted">主表为收盘到收盘假设收益，单边成本 {data.research.gann_angle_holdout.cost_bps} 基点；未模拟涨跌停、滑点和真实成交。</p>
      </> : <p>历史不足或校准区间无价格变动。</p>}
    </details>}
    {!!gann?.research_atr_fans && <details className="space-y-1"><summary className="cursor-pointer font-medium">江恩确认锚点的波动标定 <ResearchBadge /></summary>
      {Object.entries(gann.research_atr_fans).map(([side, fan]) => <p key={side}>{side === "high" ? "高点" : "低点"} {fan.anchor_date} · {fan.known_at} 确认 · {fan.unit == null ? "标定证据不足" : `${fan.lookback} 根平均真实波幅 ${formatPrice(fan.unit)} / K 线`}</p>)}
    </details>}
    {!data?.elliott_grammar?.review_candidates?.length && !data?.gann_timing_replay && !data?.gann_calendar_replay && !data?.research?.gann_hilo_holdout && !data?.research?.gann_angle_holdout && !gann?.research_atr_fans && <p className="text-muted">当前截面没有研究层证据。</p>}
  </div>

  // 检查器「证据」页签：随当前理论页签切换的规则层证据。
  const evidencePane = <div className="space-y-3">
    <p className="text-xs text-muted">{earlyObservationCopy(tab, truthReport)}</p>
    {tab === 'chan' && <>
      {chan?.early_warning && <p className="text-xs">潜在{chan.early_warning.direction==="up"?"底部":"顶部"} · {chan.early_warning.status==="strengthening"?"回撤证据增强":"力度衰减观察"} · MACD 均值比 {(chan.early_warning.macd_rate_ratio*100).toFixed(0)}% · 失效边界 {formatPrice(chan.early_warning.invalidation)}</p>}
      {chan?.f1?.point_readiness && <p className="text-xs text-muted">
        高级别点位：{({ no_completed_base_movement:'尚无闭合走势', insufficient_completed_units:'闭合走势不足',
          chain_unconfirmed:'点位链待确认', confirmed_points:'已有条件点位' } as Record<string,string>)[chan.f1.point_readiness.status]}
        {chan.f1.point_readiness.source_status === 'confirmed_segment_revision' && ' · 先前线段被后续行情改写'}
        {chan.f1.point_readiness.source_status === 'completed_movement_revision' && ' · 先前走势的范围发生改写'}
        {chan.f1.point_readiness.source_status === 'segment_discontinuity' && ' · 已确认线段无法连续拼接'}
        {' · '}已闭合 {chan.f1.point_readiness.completed_base_units} 段
        {' · '}一/二/三类 {chan.f1.point_readiness.first_points}/{chan.f1.point_readiness.second_points}/{chan.f1.point_readiness.third_points}
      </p>}
      <StrictChanEvidence key={symbol} symbol={symbol} />
      {!!chan?.quasi_points?.length && <details className="space-y-1 text-xs">
        <summary>类买卖点候选（{chan.quasi_points.length}）</summary>
        {chan.quasi_points.map(point => <p key={point.kind+point.center_index+point.leave_end_dt}>
          {chanPointKindName(point.kind)} · 中枢 {point.center_index+1} · {point.leave_end_dt.slice(0,10)} · {formatPrice(point.leave_end_price)} · 等待首次回试线段闭合
        </p>)}
        <p className="text-muted">候选证据，尚未形成确认三类点。</p>
      </details>}
      {!!chan?.center_expansions?.length && <details className="space-y-1 text-xs">
        <summary>线段中枢扩展关系（{chan.center_expansions.length}）</summary>
        {chan.center_expansions.map(row => <div key={row.index}>
          <p>中枢 {row.prev_index+1} → {row.index+1} · {({expand:'扩张关系',up:'向上',down:'向下',extend:'延伸'} as Record<string,string>)[row.relation] ?? row.relation} · {({expanded_constructed:'已构造扩展中枢',expand_relation_missing_segment_evidence:'缺少连续线段证据',expand_relation_degenerate_overlap:'重叠区间退化',not_expanded:'未构造扩展中枢'} as Record<string,string>)[row.status] ?? row.status}</p>
          {row.expanded && <p>{row.expanded.start_dt.slice(0,10)}—{row.expanded.end_dt.slice(0,10)} · {formatPrice(row.expanded.zd)}—{formatPrice(row.expanded.zg)}</p>}
        </div>)}
      </details>}
      {chan?.auxiliary && <details className="space-y-2 text-xs text-muted">
        <summary className="cursor-pointer font-medium">原著辅助规则：均线、力度、缺口与 MACD</summary>
        <p>均线 {chan.auxiliary.ma_periods.join(' / ')} · 体位 {chan.auxiliary.alignment === 'up' ? '短均线在上' : chan.auxiliary.alignment === 'down' ? '短均线在下' : chan.auxiliary.alignment ?? '待确认'} · MACD 双线负区 {chan.auxiliary.macd_below_zero == null ? '待确认' : chan.auxiliary.macd_below_zero ? '是' : '否'}</p>
        {chan.auxiliary.ma_strength && <p>即时平均力度 {formatPrice(chan.auxiliary.ma_strength.avg_cur)} · 前次 {formatPrice(chan.auxiliary.ma_strength.avg_prev)} · {chan.auxiliary.ma_strength.forming_weak == null ? '证据不足' : chan.auxiliary.ma_strength.forming_weak ? '力度减弱候选' : '未减弱'}</p>}
        <p>均线吻 {chan.auxiliary.kisses.length} · 面积背驰候选 {chan.auxiliary.ma_divergence_candidates.length} · 平均力度背驰候选 {chan.auxiliary.ma_average_divergence_candidates.length}</p>
        {chan.auxiliary.ma_divergence_candidates.slice(-4).map(row => <p key={row.idx}>{data?.bars[row.idx]?.date} · {row.note}</p>)}
        {chan.auxiliary.ma_warning && <p>均线当下预警 · {chanMaWarningStatusName(chan.auxiliary.ma_warning.status)}</p>}
        {chan.auxiliary.ma_points?.slice(-4).map((point, i) => <p key={i}>{chanMaPointKindName(point.kind)} · {point.dt.slice(0,10)} · {formatPrice(point.price)} · {point.confirmed_dt.slice(0,10)} 确认</p>)}
        {chan.auxiliary.fractal_power && <p>最近分型 {chan.auxiliary.fractal_power.kind === 'top' ? '顶' : '底'} · {chan.auxiliary.fractal_power.formed_on.slice(0, 10)} · 力度 {chanFxPowerName(String(chan.auxiliary.fractal_power.power.power ?? chan.auxiliary.fractal_power.power.kind ?? '见计算证据'))} · 均线突破 {chan.auxiliary.fractal_power.ma_break.state ? chanMaBreakName(String(chan.auxiliary.fractal_power.ma_break.state)) : '待确认'}</p>}
        {chan.auxiliary.rebound_strength && <p>固定下跌笔后反弹 · 起点 {chan.auxiliary.rebound_strength.start_date.slice(0, 10)} · 类别 {chan.auxiliary.rebound_strength.class_no ?? '证据不足'} · 未攻克均线 {chan.auxiliary.rebound_strength.unconquered_period ?? '—'}</p>}
        {chan.auxiliary.bollinger && <div>
          <p>布林通道 · {chan.auxiliary.bollinger.state ? chanBollStateName(chan.auxiliary.bollinger.state) : '样本不足'} · {chan.auxiliary.bollinger.band?.map(formatPrice).join(' / ')}</p>
          {chan.auxiliary.bollinger.first_point_hints.slice(-4).map(row => <p key={row.index}>{data?.bars[row.index]?.date} · {row.kind === 'bs1_buy_hint' ? '一买辅助提示' : '一卖辅助提示'}</p>)}
        </div>}
        <p>缺口 {chan.auxiliary.gaps.length} 个（原始 K 线，含可能的除权跳变）</p>
        {chan.auxiliary.gaps.slice(-6).map(row => <p key={row.dt_b}>{row.dt_b.slice(0, 10)} · {formatPrice(row.lower)}—{formatPrice(row.upper)} · {chanGapStatusName(row.status)}</p>)}
      </details>}
      {!chan?.auxiliary && <p className="text-xs text-muted">辅助规则证据随缠论结构一并返回，当前截面暂无。</p>}
    </>}
    {tab === 'elliott' && <>
      {data?.elliott_projection_coverage && <p className="text-xs text-muted">
        结构候选 {data.elliott_projection_coverage.structural_candidates} 个 · 有效投射 {data.elliott_projection_coverage.projectable} 个
        {' · '}主备可对照 {data.elliott_projection_coverage.comparable_groups} 组
      </p>}
      {data?.elliott_governance && <details className="space-y-2 text-xs">
        <summary>同区间结构候选治理（{data.elliott_governance.groups.length} 组）</summary>
        <p className="text-muted">同方向、同起止区间、同相对浪级内比较。组内主选和当前活动预测分别判定。</p>
        <p className="text-muted">{governanceDiscriminationCopy(truthReport)}</p>
        <div className="max-h-64 overflow-auto space-y-2">
          {data.elliott_governance.groups.map(({group,primary,co_leaders,ranking}, i) => <div key={i} className="rounded border border-border/60 p-2">
            <p>{group.start}—{group.end} · {directionName(group.direction)} · 相对浪级 {group.degree_index ?? '待定'}</p>
            <p>{primary ? '组内主选 '+primary.pattern : '并列主选 '+co_leaders.map(row=>row.pattern).join(' / ')}</p>
            {ranking.map((row,j)=><p key={j}>{row.pattern} · 证据 {row.evidence_score}/4 · 研究标记 {row.research_marks} · 组成 {row.component_count}{row.invalidation != null && ` · 失效 ${formatPrice(row.invalidation)}`}{!!row.targets?.length && ` · 目标 ${row.targets.map(price=>formatPrice(price)).join(' / ')}`}</p>)}
          </div>)}
        </div>
      </details>}
      {data?.elliott_fib_time_windows?.anchor_date && <details className="space-y-1 text-xs">
        <summary>斐波那契时间观察窗</summary>
        <p>锚点 {data.elliott_fib_time_windows.anchor_date} · 按实际 K 线根数观察</p>
        {data.elliott_fib_time_windows.windows.map(row=><p key={row.offset_bars}>{row.offset_bars} 根 · {row.date ?? '尚未到达观察根数'}</p>)}
      </details>}
      {wave && wave.subdivision.length > 0 ? <details open>
        <summary className="cursor-pointer text-xs">子浪细分与逐层校验</summary>
        <WaveTree rows={wave.subdivision} />
      </details> : <p className="text-xs text-muted">当前情景没有子浪细分证据。</p>}
    </>}
    {tab === 'gann' && <>
      {data?.gann_intraday_evidence ? <details className="text-xs space-y-1" open><summary>参与摆动计算的日内顺序证据 · {data.gann_intraday_evidence.ordered_count ?? 0}/{data.gann_intraday_evidence.requested_count ?? 0}</summary><p>{data.gann_intraday_evidence.reason ?? gannIntradayStatusName(data.gann_intraday_evidence.status)}</p>{data.gann_intraday_evidence.rows.map(row => <p key={row.date}>{row.date} · {row.order === "high_then_low" ? "先高后低" : row.order === "low_then_high" ? "先低后高" : "顺序未能唯一确定"} · {gannIntradayStatusName(row.status)}</p>)}</details>
      : <p className="text-xs text-muted">未启用日内顺序核验，或当前截面无顺序证据。</p>}
    </>}
  </div>

  // 图上点选联动：图表只回传时间与价格读数，这里按时间就近匹配当前页签的理论元素
  // （拐点/笔端/锚点容差 2 根 K 线；中枢按时间落入区间匹配，价格读数在带内优先），
  // 命中与否及匹配方式都在检查器顶部如实呈现。江恩选锚进行中时不启用，避免与选锚冲突。
  const pickElement = ({ time, price }: { time: string; price: number | null }) => {
    if (!data || anchorPicking) return
    const intraday = data.period === 'minute'
    const cut = intraday ? 16 : 10
    const keyOf = (value: string) => value.slice(0, cut).replace('T', ' ')
    const barIndex = new Map(data.bars.map((bar, i) => [keyOf(bar.date), i] as const))
    const clicked = barIndex.get(keyOf(time))
    if (clicked == null) { setPicked(null); return }
    const distanceOf = (date: string) => {
      const idx = barIndex.get(keyOf(date))
      return idx == null ? null : Math.abs(idx - clicked)
    }
    const candidates: { rank: number; element: PickedElement }[] = []
    if (tab === 'elliott' && wave) {
      const count = data.elliott_top_down?.counts.find(c => c.period === options.period)
      for (const point of wave.points) {
        const d = distanceOf(point.date)
        if (d == null || d > 2) continue
        candidates.push({ rank: d, element: {
          title: `波浪拐点 ${waveDegreeLabel(wave.wave_degree?.index, point.label)}`,
          lines: [
            `${point.date} · 价格 ${formatPrice(point.price)} · ${point.confirmed_at} 确认`,
            `所属情景 ${wave.pattern}`,
            count?.wave_path
              ? `浪位路径 ${count.wave_path} · 本点为 ${point.label} 浪终点（${wavePathBasisName(count.wave_path_basis ?? 'reconciled')}）`
              : '无父结构，仅显示本级浪序',
          ],
          matchedBars: d, priceKnown: price != null,
        } })
      }
    }
    if (tab === 'chan' && chan) {
      for (const b of chan.bis) {
        for (const [role, coord, fallback, value] of [
          ['笔起点', b.start_coordinate, b.start_dt, b.start],
          ['笔终点', b.end_coordinate, b.end_dt, b.end],
        ] as const) {
          const date = coord ? coord.date : fallback
          if (!date) continue
          const d = distanceOf(date)
          if (d == null || d > 2) continue
          candidates.push({ rank: d, element: {
            title: `缠论${role}`,
            lines: [
              `${date.slice(0, cut)} · 价格 ${formatPrice(value)}`,
              `所属笔 ${b.start_dt.slice(0, cut)}—${b.end_dt.slice(0, cut)} · ${formatPrice(b.start)} → ${formatPrice(b.end)}`,
            ],
            matchedBars: d, priceKnown: price != null,
          } })
        }
      }
      for (const [source, zones] of [['笔中枢', chan.bi_zss], ['段中枢', chan.xd_zss]] as const) {
        for (const z of zones) {
          const start = barIndex.get(keyOf(z.start_dt)), end = barIndex.get(keyOf(z.end_dt))
          if (start == null || end == null || clicked < start || clicked > end) continue
          const inBand = price == null || (price >= z.zd && price <= z.zg)
          const exit = chan.f1?.levels.flatMap(level => level.next_level_exit_evidence?.events ?? [])
            .find(event => event.zd === z.zd && event.zg === z.zg)
          candidates.push({ rank: inBand ? 0.5 : 1.5, element: {
            title: `缠论${source}`,
            lines: [
              `${z.start_dt.slice(0, cut)}—${z.end_dt.slice(0, cut)} · ZG ${formatPrice(z.zg)} · ZD ${formatPrice(z.zd)}`,
              ...(exit ? [`离开证据 ${exit.direction === 'up' ? '向上' : '向下'}离开 ${formatPrice(exit.leave_price)} · ${exit.leave_confirmed_at.slice(0, cut)} 确认`] : []),
              '演化谱系与退出证据全量见下方级别递归的中枢演化时间线',
            ],
            matchedBars: 0, priceKnown: price != null,
            ...(inBand || price == null ? {} : { note: '时间落入中枢区间，价格读数不在 ZG—ZD 带内' }),
          } })
        }
      }
    }
    if (tab === 'gann' && gann) {
      const d = distanceOf(gann.anchor.date)
      if (d != null && d <= 2) candidates.push({ rank: d, element: {
        title: '江恩锚点',
        lines: [
          `${gann.anchor.date} · 价格 ${formatPrice(gann.anchor.price)}`,
          `定标 ${formatPrice(gann.scale)} / 根 · ${gann.scale_mode === 'manual' ? '手动图表单位' : '工程摆动速度投影'} · 已走 ${gann.elapsed_bars} 根`,
          `时价共振 ${gann.confluence.active ? '进入窗口' : '未重合'}`,
        ],
        matchedBars: d, priceKnown: price != null,
      } })
    }
    candidates.sort((a, b) => a.rank - b.rank)
    setPicked(candidates[0]?.element ?? null)
    if (candidates.length && inspectorRef.current) inspectorRef.current.open = true
  }
  const pickedNote = picked ? picked.note ?? (picked.matchedBars === 0
    ? picked.priceKnown ? '图上精确命中（时间一致，价格读数可用）' : '按时间精确命中（本次点击无价格读数）'
    : `按时间就近匹配 · 相差 ${picked.matchedBars} 根 K 线${picked.priceKnown ? '' : '（无价格读数）'}`) : ''

  return (
    <section aria-label="个股 K 线分析" className="overflow-hidden rounded-card border border-border/60 bg-surface/40">
      {active && <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/50 px-4 py-3">
        <h2 className="text-sm font-semibold">三理论分析</h2>
        <div className="flex flex-wrap gap-3">
          <label className={labelClass}>周期
            <select disabled={locked} className={inputClass} value={options.period} onChange={e => changeWindow(e.target.value as TheoryPeriod, options.as_of ?? '')}>
              {Object.entries(periods).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </label>
          {options.period === "minute" && <><label className={labelClass}>分钟周期<select className={inputClass} value={options.minutes ?? 5} onChange={e => {setScenario(null); setOptions(old => ({...old, minutes:Number(e.target.value) as 1 | 5 | 15 | 30 | 60}));}}>{[1,5,15,30,60].map(n => <option key={n} value={n}>{n}分钟</option>)}</select></label><label className={labelClass}>回看交易日<select className={inputClass} value={options.session_count ?? 10} onChange={e => {setScenario(null); setOptions(old => ({...old, session_count:Number(e.target.value)}));}}>{[1,5,10,20].map(n => <option key={n} value={n}>{n}日</option>)}</select></label></>}
          <label className={labelClass}>价格口径<select disabled={locked} className={inputClass} value={options.price_basis ?? "raw"} onChange={e => {setScenario(null); setOptions(old => ({...old, price_basis:e.target.value as "raw" | "qfq" | "hfq", anchor:undefined, anchor_side:undefined, price_per_bar:undefined}));}}><option value="raw">不复权</option><option value="qfq">前复权</option><option value="hfq">后复权</option></select></label>
          <label className={labelClass}>回放日期
            <input disabled={locked} className={inputClass} type="date" value={options.as_of ?? ''} onChange={e => changeWindow(options.period, e.target.value)} />
          </label>
          {!locked && options.as_of && <button className={buttonClass} onClick={() => changeWindow(options.period, '')}>回到最新</button>}
        </div>
      </div>}
      <div className="space-y-3 px-4 py-3">
        {active && <>
          {screenPreview && <p className="text-xs text-muted">{reconstructed ? '同一日期重新计算 · 结果可能与原扫描不同' : '选股截面 · 按原扫描口径核对'}</p>}
          {options.as_of && !locked && <p role="status" className="rounded-md border border-warning/40 p-2 text-xs text-warning">
            历史回放 · 不计入前瞻观察，也不能生成次日观察。
          </p>}
          <div className="flex flex-wrap gap-2" aria-label="选择理论">
            {THEORY_KEYS.map(key => (
              <button key={key} aria-pressed={key === tab} className={`${buttonClass} ${key === tab ? 'bg-sky-400/15 text-sky-300' : 'text-muted'}`}
                onClick={() => { setTab(key); setExtraLayers(current => current.filter(layer => layer !== key)); setAnchorPicking(false) }}>{tabs[key]}</button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs" aria-label="叠加图层">
            <span className="text-muted">叠加</span>
            {THEORY_KEYS.filter(key => key !== tab).map(key => <label key={key} className="flex items-center gap-1">
              <input type="checkbox" checked={extraLayers.includes(key)}
                onChange={event => { const checked = event.target.checked
                  setExtraLayers(current => checked ? [...current, key] : current.filter(layer => layer !== key)) }} />
              {tabs[key]}
            </label>)}
            {market && liveDaily &&
              <label className="flex items-center gap-1"><input type="checkbox" checked={market.selected} onChange={market.onToggle}/>关键价位</label>}
          </div>
          {liveDaily && market?.selected && !drawLevels && !market.loading && <p className="text-xs text-muted">
            关键价位仅叠加在同版本的最新前复权日线；当前行情坐标未核对一致。
          </p>}
          {loadingMarket && <p className="text-xs text-muted">普通前复权日 K · 正在核对已收盘行情</p>}
          {response && <p className="text-xs text-muted">{response.price_basis} · 截至 {response.cutoff} · 最后 K 线 {response.latest_bar ?? '—'}</p>}
        </>}
        {!active && <><div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">关键价位分析</h2>
          {chartRows.length > 0 && <span className="text-xs text-muted">{chartRows.length} 个交易日 · 当前价 {formatPrice(chartRows.at(-1)?.close ?? null)}</span>}
        </div>
          {market?.loading && <p role="status" className="text-sm text-muted">正在加载日 K…</p>}
          {market?.error && <p role="alert" className="text-sm text-warning">日 K 数据加载失败，请检查网络或数据源。</p>}
          {!market?.loading && !market?.error && !chartRows.length && <p className="text-sm text-muted">暂无日 K 数据，请先同步行情。</p>}
        </>}
        {data && <TheoryWatch data={data} theory={tab} historical={!!options.as_of} />}
        <div hidden={!chartRows.length} aria-label="共用 K 线">
          <AnalysisKChart rows={chartRows} windowKey={windowKey} height={480}
            levels={drawLevels ? market?.levels : undefined}
            series={drawLevels ? market?.series : undefined} seriesDates={drawLevels ? market?.dates : undefined}
            intradayPrice={intradayPrice} overlay={active ? chart : undefined}
            onPointSelect={active && !anchorPicking ? pickElement : undefined}
            onDateClick={active && !intraday && anchorPicking && tab === 'gann' ? time => { setAnchorDraft(time); setAnchorPicking(false) } : undefined} />
        </div>
        {active && <>
        {(result.isPending || result.isPlaceholderData) && <p role="status" className="py-10 text-sm text-muted">正在计算行情结构…</p>}
        {result.isError && <div role="alert" className="flex gap-3 text-sm text-muted">
          {result.error.message}
          {locked && !reconstructed && /扫描|截面/.test(result.error.message) &&
            <button type="button" className={buttonClass} onClick={() => setReconstructed(true)}>按原日期重新计算</button>}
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
        {!!data?.daily_coverage?.missing_count && <p role="status" className="text-xs text-warning">
          缺少 {data.daily_coverage.missing_count} 个已知交易日的日 K。{data.period === 'minute'
            ? '分钟结果以已校验的分钟时段为准。'
            : '图表仅展示最近缺口之后的结构；不输出当前方向。'}
          最近缺失日 {data.daily_coverage.missing_dates.at(-1)}
        </p>}
        {data?.daily_coverage?.calendar_tail_unverified && <p role="status" className="text-xs text-warning">交易日历未覆盖所选截止日，暂不提供当前研判。</p>}
        {data?.historical_preview && <div className="rounded-md border border-border p-3">
          <p role="status" className="text-sm text-warning">旧行情预览 · 最后一根 {data.historical_preview.latest_bar}；当前截面缺档，不生成当前研判。</p>
          {!locked && <button className={buttonClass} onClick={() => changeWindow(options.period, data.historical_preview!.as_of)}>按该日重新分析</button>}
        </div>}
        {data?.bars.length === 0 && !data.historical_preview && <p className="py-8 text-sm text-muted">截止当日没有可用的完整已收盘行情，请同步对应周期数据或调整回放日期。</p>}
        {data && data.bars.length > 0 && <>
          <div className="space-y-1" aria-label="三理论结论">
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              <div className="space-y-1 rounded-md border border-border/60 p-3 text-xs">
                <p className="text-sm font-medium">缠论</p>
                {chan ? <>
                  <p>{chan.f1?.levels[0]?.movements.length
                    ? `最低层完整走势 ${chan.f1.levels[0].movements.length} 段 · 最新${moveKindName(chan.f1.levels[0].movements.at(-1)!.kind)} ${chan.f1.levels[0].movements.at(-1)!.end_dt.slice(0, 10)}`
                    : currentMovements > 0 ? `${currentMovements} 段最低层走势按回放起点条件确认` : '完整走势待证'}</p>
                  {(() => { const latest = [...chan.buy_points.map(s => ({ ...s, side: 'buy' as const })), ...chan.sell_points.map(s => ({ ...s, side: 'sell' as const }))].sort((a, b) => b.dt.localeCompare(a.dt))[0]
                    return latest ? <p className="text-muted">最新买卖点 {chanPointName(latest.type, latest.side)}候选 · {formatPrice(latest.price)} · {latest.dt.slice(0, 10)}</p> : <p className="text-muted">暂无买卖点候选</p> })()}
                  {chan.f1 && <p className="text-muted">{chanF1StatusName(chan.f1.status)}</p>}
                  {chan.divergence && <p className="text-muted">背驰 {chanDivergenceVerdictName(chan.divergence.verdict)}{chan.divergence.verdict !== 'insufficient_evidence' && ` · 佐证 ${chan.divergence.corroboration_count}/${chan.divergence.corroboration_total}`}</p>}
                  {data.forecast?.selected.chan && (() => {
                    const row = data.forecast!.selected.chan!
                    const distance = watchDistances(row, data.forecast!.origin_close)
                    if (!distance) return null
                    return <p className="text-muted">盯盘 最近目标 {formatPrice(distance.target)} · 失效 {formatPrice(row.invalidation)}{distance.remaining != null && distance.adverse != null ? ` · 距目标 ${formatPrice(distance.remaining)} / 距失效 ${formatPrice(distance.adverse)}` : ''}</p>
                  })()}
                </> : <p className="text-muted">{data.overview ? `${data.overview.f1_count} 段最低层走势（摘要）` : '切到缠论页签查看结构'}</p>}
              </div>
              <div className="space-y-1 rounded-md border border-border/60 p-3 text-xs">
                <p className="text-sm font-medium">波浪</p>
                {primaryWave ? <>
                  <p>主情景 {primaryWave.pattern} · {directionName(primaryWave.direction)} · {primaryWave.status}</p>
                  {data.forecast?.elliott_selection_status && <p className="text-muted">治理 {elliottSelectionStatusName(data.forecast.elliott_selection_status)}{data.forecast.elliott_selection_status === 'tied' ? '：多组主选并列，暂不指定主选' : data.forecast.elliott_selection_status === 'unavailable' ? '：证据不足' : data.forecast.elliott_selection_status === 'watch_only' ? '：仅作结构观察，不参与方向判断' : data.forecast.elliott_selection_status === 'no_valid_projection' ? '：当前无有效目标或失效条件不满足' : ''}</p>}
                  {(() => { const count = data.elliott_top_down?.counts.find(c => c.period === options.period)
                    return count?.wave_path
                      ? <p>浪位路径 <span className="font-medium">{count.wave_path}</span> · <TheoryStatus kind={count.wave_path_basis === 'reconciled' ? 'confirmed' : 'pending'}>{wavePathBasisName(count.wave_path_basis ?? 'reconciled')}</TheoryStatus></p>
                      : <p className="text-muted">浪位路径 —（无父结构，不显示）</p> })()}
                  <p className="text-muted">失效位 {formatPrice(primaryWave.invalidation)}</p>
                  {data.elliott_governance && (() => {
                    const groups = data.elliott_governance!.groups
                    const primaries = groups.map(g => g.primary?.pattern).filter((p): p is string => !!p)
                    const tiedGroups = groups.filter(g => !g.primary).length
                    return <p className="text-muted">治理标记 {groups.length} 组同区间候选{primaries.length ? ` · 主选 ${primaries.slice(0, 2).join(' / ')}${primaries.length > 2 ? ` 等 ${primaries.length} 个` : ''}` : ''}{tiedGroups ? ` · 并列主选 ${tiedGroups} 组` : ''}</p>
                  })()}
                  {data.forecast && (() => {
                    const row = data.forecast!.selected.elliott ?? (data.forecast!.elliott[0]?.scope === 'structure_watch' ? data.forecast!.elliott[0] : null)
                    const distance = row && watchDistances(row, data.forecast!.origin_close)
                    if (!row || !distance) return null
                    return <p className="text-muted">盯盘 最近目标 {formatPrice(distance.target)} · 失效 {formatPrice(row.invalidation)}{distance.remaining != null && distance.adverse != null ? ` · 距目标 ${formatPrice(distance.remaining)} / 距失效 ${formatPrice(distance.adverse)}` : ''}</p>
                  })()}
                  {(data.elliott_subdivision_search?.[data.period]?.exhausted || data.elliott_search_budget?.exhausted) && <p className="text-warning">部分细分搜索触及上限，未找到 ≠ 不存在（见检查器溯源）</p>}
                </> : <p className="text-muted">{data.elliott.some(item => item.status === '仅供复核') ? '仅有复核候选，暂无主情景'
                  : adjacentStatus === 'exact_month_week_day' ? adjacentStatusName(adjacentStatus)
                  : crossStatus ? crossPeriodStatusName(crossStatus)
                    : data.overview ? `${data.overview.elliott_count} 套候选数浪（摘要）` : '当前样本没有通过规则的候选浪型'}</p>}
              </div>
              <div className="space-y-1 rounded-md border border-border/60 p-3 text-xs">
                <p className="text-sm font-medium">江恩</p>
                {gann ? <>
                  <p>锚点 {gann.anchor.date} · {formatPrice(gann.anchor.price)}</p>
                  {(() => { const future = data.forecast?.gann_time[0]; const win = gann.time_windows.find(w => w.bar_date || w.session_date || w.calendar_date)
                    return future ? <p className="text-muted">最近时间窗 {future.date} · {methodName(future.method)}</p>
                      : win ? <p className="text-muted">时间窗 {win.count} 根 · {win.bar_date ?? win.session_date ?? win.calendar_date}</p>
                        : <p className="text-muted">时间窗证据待补</p> })()}
                  <p className="text-muted">时价共振 {gann.confluence.active ? '进入窗口' : '未重合'}</p>
                  {data.forecast && (() => {
                    const price = data.forecast!.origin_close
                    const levels = (data.forecast!.gann_geometry ?? []).flatMap(x => x.targets).filter(p => Number.isFinite(p) && p > 0)
                    const upper = levels.filter(p => p > price).reduce<number | null>((a, p) => a == null || p < a ? p : a, null)
                    const lower = levels.filter(p => p < price).reduce<number | null>((a, p) => a == null || p > a ? p : a, null)
                    if (upper == null && lower == null) return null
                    return <p className="text-muted">盯盘 上方最近参考位 {formatPrice(upper)} · 下方最近参考位 {formatPrice(lower)}</p>
                  })()}
                </> : <p className="text-muted">{gannAnchor ? `锚点 ${gannAnchor.date} · ${formatPrice(gannAnchor.price)}（摘要）` : '窗口证据待补'}</p>}
              </div>
              <div className="space-y-1 rounded-md border border-border/60 p-3 text-xs">
                <p className="flex items-center justify-between gap-2"><span className="text-sm font-medium">联合研判</span>
                  <button type="button" className={buttonClass} aria-pressed={joint} onClick={() => setJoint(value => !value)}>
                    {joint ? '返回单理论' : '计算联合研判'}
                  </button></p>
                {joint && data.forecast ? <>
                  <p>{({ unanimous: '三方方向一致（未校准）', partial_agreement: '部分方向一致', conflict: '方向有冲突', insufficient: '共同证据不足' } as Record<string, string>)[data.forecast.agreement.status] ?? '待证'}</p>
                  <p className="text-muted">{(Object.keys(tabs) as Tab[]).map(key => `${tabs[key]} ${data.forecast!.selected[key] ? (data.forecast!.selected[key]!.direction === 'up' ? '向上' : '向下') : '证据不足'}`).join(' · ')}</p>
                </> : joint ? <p className="text-muted">共同证据不足，暂不形成联合结论。</p>
                  : <p className="text-muted">未计算。计算后按同一行情截面汇总三方方向，只报一致/冲突，不合成总分。</p>}
              </div>
            </div>
            <p className="text-xs text-muted">{options.as_of ? '历史截面复算，不计入前瞻观察。' : '有效期：至下一交易日收盘。'}</p>
          </div>
          {data.elliott_top_down && <div className="flex flex-wrap items-center gap-2" aria-label="多周期嵌套">
            <span className="text-xs text-muted">多周期嵌套</span>
            {(['month', 'week', 'day'] as const).map(p => {
              const count = data.elliott_top_down!.counts.find(c => c.period === p)
              if (!count) return null
              return <button key={p} type="button" className={`${buttonClass} text-left ${p === options.period ? 'bg-violet-400/15 text-violet-200' : 'text-muted'}`}
                onClick={() => changeWindow(p, options.as_of ?? '')}>
                {periods[p]} · {count.pattern ?? '证据不足'} · {count.direction ? directionName(count.direction) : '—'}
                {count.wave_path && <> · 浪位路径 {count.wave_path}（{wavePathBasisName(count.wave_path_basis ?? 'reconciled')}）</>}
              </button>
            })}
            {data.elliott_top_down.links.map(link => <span key={link.child} className="text-xs">
              <TheoryStatus kind={link.verdict === 'consistent' ? 'confirmed' : link.verdict === 'tension' ? 'pending' : 'invalid'}>
                {periods[link.parent]}→{periods[link.child]} {({ consistent: '一致', tension: '存在冲突', contradiction: '方向或时间不符' } as Record<string, string>)[link.verdict]}
              </TheoryStatus></span>)}
          </div>}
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
                  visible_sessions_sha256: proof.visible_sessions_sha256, candidate_sha256: draftSignature } })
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
          <details ref={inspectorRef} className="space-y-3 rounded-md border border-border/60 p-3">
            <summary className="cursor-pointer text-sm font-medium">检查器与分析详情</summary>
            <aside className="space-y-2 rounded-md border border-border/60 p-3" aria-label="检查器">
              {picked && <div className="space-y-1 rounded-md border border-sky-400/40 bg-sky-400/5 p-2 text-xs" aria-label="图上点选详情">
                <p className="flex items-center justify-between gap-2">
                  <span className="font-medium">{picked.title}</span>
                  <button type="button" className={buttonClass} onClick={() => setPicked(null)}>关闭</button>
                </p>
                {picked.lines.map((lineText, i) => <p key={i} className={i ? 'text-muted' : ''}>{lineText}</p>)}
                <p className="text-muted">{pickedNote}</p>
              </div>}
              <div className="flex gap-2" aria-label="检查器页签">
                {([['evidence', '证据'], ['research', '研究'], ['provenance', '溯源']] as const).map(([key, name]) => (
                  <button key={key} type="button" aria-pressed={insp === key}
                    className={`${buttonClass} ${insp === key ? 'bg-sky-400/15 text-sky-300' : 'text-muted'}`}
                    onClick={() => setInsp(key)}>{name}</button>
                ))}
              </div>
              {insp === 'evidence' && evidencePane}
              {insp === 'research' && researchPane}
              {insp === 'provenance' && provenancePane}
            </aside>
          {tab === 'chan' && chan && <div className="space-y-3 text-sm">
            <label className={labelClass}>成笔标准
              <select className={inputClass} value={options.bi_standard ?? '81'}
                disabled={locked} onChange={e => setOptions(old => ({ ...old, bi_standard: e.target.value as '81' | '106' | '2007-09-18' }))}>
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
            {chan.divergence && <div className="space-y-1 rounded-md border border-border/60 p-2 text-xs">
              <p className="font-medium">背驰主判定 · {chanDivergenceCalibreName(chan.divergence.primary.calibre)}</p>
              <p>{chanDivergenceVerdictName(chan.divergence.verdict)}{chan.divergence.primary.level ? ` · ${chanLevelName(chan.divergence.primary.level)}扫描 ${chan.divergence.primary.evaluated} 项，其中背驰 ${chan.divergence.primary.divergent} 项` : ''}{chan.divergence.primary.directions.length ? ` · ${chan.divergence.primary.directions.map(directionName).join(' / ')}` : ''}</p>
              {chan.divergence.verdict !== 'insufficient_evidence' && <p className="text-muted">佐证 {chan.divergence.corroboration_count}/{chan.divergence.corroboration_total} · 其余三套口径只作佐证，不改主判定</p>}
              {chan.divergence.corroboration.map(row => <p key={row.calibre} className="text-muted">{chanDivergenceCalibreName(row.calibre)} · {chanDivergenceVerdictName(row.verdict)}{row.directions.length ? ` · ${row.directions.map(directionName).join(' / ')}` : ''}{row.agrees == null ? ' · 待主判定' : row.agrees ? ' · 与主判定一致' : ' · 与主判定不一致'}{row.count ? `（${row.count}）` : ''}</p>)}
            </div>}
            {([...chan.buy_points, ...chan.sell_points]).length > 0 && <div className="space-y-1 text-xs">
              <p className="font-medium text-sm">买卖点候选清单（笔级）</p>
              <ul className="divide-y divide-border/50 rounded-md border border-border/60">
                {[...chan.buy_points.map(signal => ({ ...signal, side: 'buy' as const })), ...chan.sell_points.map(signal => ({ ...signal, side: 'sell' as const }))]
                  .sort((a, b) => b.dt.localeCompare(a.dt)).slice(0, 12).map((signal, index) => <li key={index} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-1.5">
                    <span className={`rounded px-1.5 py-0.5 font-medium ${signal.side === 'buy' ? 'bg-sky-400/15 text-sky-300' : 'bg-zinc-400/15 text-zinc-300'}`}>{chanPointName(signal.type, signal.side)}候选</span>
                    <span>{signal.dt.slice(0, 10)}</span>
                    <span>价格 {formatPrice(signal.price)}</span>
                    <span className="text-muted">依据 {signal.basis}</span>
                  </li>)}
              </ul>
              <p className="text-muted">笔级候选与走势级（一买/二买/三买）分开呈现；走势级条件点位见下方级别递归。</p>
            </div>}

            {chan.f1 && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">自动完整走势与级别递归</summary>
              <p className="text-muted">已完成线段 {chan.f1.segments.length}{chan.f1.observed_bars ? ` · 回放 ${chan.f1.observed_bars} 根` : ""} · {chanF1StatusName(chan.f1.status)}</p>
              {chan.f1.first_observed_at && <p>回放 {chan.f1.first_observed_at.slice(0, 10)}—{chan.f1.last_observed_at?.slice(0, 10) ?? data.latest_bar}{chan.f1.origin_limit && ` · ${chanF1OriginLimitName(chan.f1.origin_limit)}`}</p>}
              {chan.f1.origin_review && <details className="space-y-1"><summary>多起点条件复核 · {chan.f1.origin_review.evaluated_origins}/{chan.f1.origin_review.eligible_origins} 个起点</summary><p>共同闭合走势 {chan.f1.origin_review.consensus_levels[0]?.movements.length??0} 段</p>{chan.f1.origin_review.candidates.map(row=><p key={row.origin} className="text-muted">{row.origin.slice(0,10)} · 条件闭合 {row.movement_count} 段</p>)}</details>}
               <ChanF1Timeline levels={chan.f1.levels} />
              {chan.f1.levels.map(level => <details key={level.level} open>
                <summary>{chanLevelName(level.level)} · 完整走势 {level.movements.length}</summary>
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
                {!!level.consolidation_macd?.length && <p>单中枢盘整 MACD · {level.consolidation_macd.filter(row => row.status === 'area_weaker').length} 项面积减弱 / {level.consolidation_macd.length} 项独立观察</p>}
                <ChanCenterTransitions rows={level.next_level_center_transitions} closures={level.upper_center_closures} />
                <CenterEvolutionTimeline lineage={level.next_level_lineage} exitEvidence={level.next_level_exit_evidence} />
                {level.next_level_points && <div><p>条件点位（MACD 辅助一类锚点）</p>{[...level.next_level_points.first_points, ...level.next_level_points.second_points, ...level.next_level_points.third_points].map((point, i) => <p key={i}>{chanPointKindName(point.kind)} · {point.dt.slice(0, 10)} · {formatPrice(point.price)}</p>)}</div>}
                {level.point_genealogy?.links.some(link => link.relation === 'confirmed_context') && <details>
                  <summary>买卖点谱系</summary>
                  {level.point_genealogy.links.filter(link => link.relation === 'confirmed_context').map(link => {
                    const anchor = level.point_genealogy?.nodes.find(point => point.id === link.from)
                    const point = level.point_genealogy?.nodes.find(item => item.id === link.to)
                    if (!anchor || !point) return null
                    return <p key={link.to}>{chanPointKindName(anchor.kind)} · {anchor.confirmed_dt.slice(0, 10)} → {chanPointKindName(point.kind)} · {point.confirmed_dt.slice(0, 10)} 确认 · {formatPrice(point.price)}</p>
                  })}
                </details>}
              </details>)}
            </details>}
            {chan.fractal_formation?.range && <p className="text-xs">分型区间构造 · {chan.fractal_formation.range.kind === "bottom" ? "底部" : "顶部"} {formatPrice(chan.fractal_formation.range.low)}—{formatPrice(chan.fractal_formation.range.high)} · {chan.fractal_formation.state?.phase ? chanFractalPhaseName(chan.fractal_formation.state.phase) : '阶段待证'} · 冻结 {chan.fractal_formation.range.confirmed_dt}</p>}
            {chan.chart_context && <details className="space-y-1 text-xs"><summary>两重表里关系（按已收盘图表观察）</summary>{Object.entries(chan.chart_context.states).map(([period,item]) => <p key={period}>{periodName(period)} · {item.latest_bar} · {item.state?.join(",") ?? "尾部待证"}</p>)}{chan.chart_context.comparisons.map(item => <p key={item.higher}>{periodName(item.higher)}/{periodName(item.lower)} · {item.stages ? Object.entries(item.stages).map(([direction,stage]) => `${direction === "up" ? "原上涨" : "原下跌"} ${chanDiseaseStageName(stage.stage)}`).join(" / ") : "证据不足"}</p>)}</details>}
            {chan.segment_decomposition && <details className="space-y-2 text-xs text-muted">
              <summary className="cursor-pointer font-medium">同级别分解与逐级上推</summary>
              <p>以已完成线段为输入。分解中的级别随走势结构递归，和日线、周线选项各自计算。</p>
              {chan.segment_decomposition.same_level.map((move, index) => <p key={index}>
                {moveKindName(move.kind)} · {move.start_dt.slice(0, 10)} 至 {move.end_dt.slice(0, 10)}
                {' · '}{move.complete ? '已闭合' : '未闭合'} · 中枢 {move.centers.length}
              </p>)}
              {chan.segment_decomposition.same_level.length === 0 && <p>已完成线段不足。</p>}
              {chan.segment_decomposition.recursive_levels.map(level => <details key={level.level}>
                <summary>递归第 {level.level} 层 · {level.count} 段</summary>
                {level.moves.map((move, index) => <p key={index}>
                  {moveKindName(move.kind)} · {move.start_dt.slice(0, 10)} 至 {move.end_dt.slice(0, 10)}
                  {' · '}{move.complete ? '已闭合' : '未闭合'}
                </p>)}
              </details>)}
            </details>}
            <p className="text-xs text-muted">蓝线为笔，橙线为线段，橙色虚线为未完成线段，半透明色带为中枢（靛色为笔中枢、紫色为段中枢，色带上沿 ZG、下沿 ZD）。</p>
          </div>}
          {tab === 'elliott' && <div className="space-y-3 text-sm">

            {data.elliott_subdivision_search?.[data.period]?.exhausted && <p role="status" className="text-xs text-warning">
              部分细分搜索触及预算上限，未找到的细分不能视为不存在。
            </p>}
            {!!data.elliott_subdivision_search?.[data.period]?.connector_subquery_cap_count && <p role="status" className="text-xs text-warning">
              有 {data.elliott_subdivision_search[data.period]!.connector_subquery_cap_count} 个连接浪触及各自的搜索上限，仍待证明。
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
              {data.elliott_grammar.candidates.map((node, i) => <GrammarTreeGraph node={node} key={i} />)}

            </details>}
            {data.elliott_top_down && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">月线 → 周线 → 日线联立分析</summary>
              <p className="text-muted">按父浪方向、浪型类别和价格窗口复核细级候选；不把周期对应关系当作已确认的精确子浪。</p>
              {data.elliott_top_down.counts.map(row => <div key={row.period} className="space-y-1">
                <p>{periods[row.period]} · {row.pattern ?? '证据不足'} · {row.direction ? directionName(row.direction) : '—'} · {row.status}</p>
                {row.wave_path && <p>浪位路径 {row.wave_path}{row.wave_path_basis && ` · ${wavePathBasisName(row.wave_path_basis)}`}</p>}
                {row.period === options.period && row.candidate_index != null && <button type="button" className={buttonClass} onClick={() => setScenario(row.candidate_index!)}>查看联立候选</button>}
              </div>)}
              {data.elliott_top_down.links.map(link => <p key={link.child}>{periods[link.parent]} {link.context.parent_leg} 浪 → {periods[link.child]} · {({ consistent: '一致', tension: '存在冲突', contradiction: '方向或时间不符' } as Record<string, string>)[link.verdict]} · {link.reason} · {link.survivors} 个候选</p>)}
            </details>}
            {(!!coarseRanges.length || (chartDigest && data.period !== 'minute')) && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs">
              <summary className="cursor-pointer font-medium">按起止区间查看跨小拐点备选（含细粒度）</summary>
              {!!coarseRanges.length && <label className={labelClass}>区间
                <select className={inputClass} value={activeRange?.group ?? 0}
                  onChange={e => { setInterval(null); setRangePicker({ key: rangeKey, group: Number(e.target.value), variant: null }) }}>
                  {coarseRanges.map((group, i) => <option key={i} value={i}>
                    {data.bars[group.start]?.date} → {data.bars[group.end]?.date} · {group.family === 'I' ? '五浪推动' : '锯齿调整'}
                  </option>)}
                </select>
              </label>}
              {chartDigest && data.period !== 'minute' && <form key={`${rangeKey}:${activeRange?.group ?? 0}`}
                className="flex flex-wrap items-end gap-2"
                onSubmit={event => {
                  event.preventDefault()
                  const fields = new FormData(event.currentTarget)
                  const wave_start = String(fields.get('wave_start')), wave_end = String(fields.get('wave_end'))
                  if (wave_start >= wave_end) {
                    const end = event.currentTarget.elements.namedItem('wave_end') as HTMLInputElement
                    end.setCustomValidity('终点必须晚于起点')
                    end.reportValidity()
                    end.setCustomValidity('')
                    return
                  }
                  setInterval({ key: rangeKey, variant: null,
                    input: { wave_start, wave_end, wave_family: fields.get('wave_family') === 'Z' ? 'Z' : 'I' } })
                }}>
                <label className={labelClass}>起点<input type="date" name="wave_start" className={inputClass} required
                  defaultValue={suggestedRange ? data.bars[suggestedRange.start]?.date : ''} /></label>
                <label className={labelClass}>终点<input type="date" name="wave_end" className={inputClass} required
                  defaultValue={suggestedRange ? data.bars[suggestedRange.end]?.date : ''} /></label>
                <label className={labelClass}>浪型<select name="wave_family" className={inputClass} defaultValue={suggestedRange?.family ?? 'I'}>
                  <option value="I">五浪推动</option><option value="Z">锯齿调整</option>
                </select></label>
                <button type="submit" className={buttonClass} disabled={!!activeInterval && intervalQuery.isFetching}>精查此区间</button>
                {activeInterval && <button type="button" className={buttonClass} onClick={() => setInterval(null)}>返回预选</button>}
              </form>}
              {activeInterval && <p role="status" className="text-muted">
                {activeInterval.input.wave_start} → {activeInterval.input.wave_end} ·{' '}
                {intervalQuery.isFetching ? '正在检查指定区间…'
                  : intervalQuery.isError ? '区间查询未完成。行情如已更新，请刷新图表再试。'
                  : intervalResult?.status === 'outside_chart' ? '起点或终点不在当前图表；周月线请选择实际 K 线日期。'
                  : intervalResult?.status === 'pending_confirmation' ? '终点附近仍有尺度未到确认时限，暂不判定。'
                  : intervalResult?.status === 'search_incomplete' ? '搜索触及上限，未找到不等于不存在。'
                  : intervalResult?.status === 'no_match' ? '在已检查的尺度中没有符合硬规则的形态。'
                  : intervalResult?.status === 'matched' ? `找到 ${intervalResult.candidate_count} 个价格形态，子浪待证。${intervalResult.search_incomplete ? '部分尺度触及搜索上限。' : ''}${intervalResult.display_limited ? '仅显示排序靠前的 32 个。' : ''}` : ''}
              </p>}
              {!!rangeGroup?.paths.length && <div className="flex flex-wrap gap-2">
                {rangeGroup.paths.map((variant, i) => <button type="button" className={buttonClass} key={i}
                  aria-pressed={rangeIndex === i}
                  onClick={() => activeInterval
                    ? setInterval({ ...activeInterval, variant: i })
                    : setRangePicker({ key: rangeKey, group: activeRange?.group ?? 0, variant: i })}>
                  画备选 {i + 1} · {variant.skipped ? `跳过 ${variant.skipped} 个小拐点` : '细粒度相邻拐点'}
                </button>)}
              </div>}
            </details>}
            {wave ? <>
              <div className="flex flex-wrap gap-2" aria-label="浪型方案">
                {waveOrder.map((index, rank) => {
                  const item = waves[index]
                  const selected = !rangeWave && index === scenario
                  return <button key={index} type="button" aria-pressed={selected} onClick={() => setScenario(index)}
                    className={`space-y-0.5 rounded-md border p-2.5 text-left text-xs ${selected ? 'border-violet-400/60 bg-violet-400/10' : 'border-border/60 text-muted'}`}>
                    <span className="block font-medium text-foreground">{item.status === '仅供复核' ? '复核候选' : item.recognition_scope ? (ranked && rank === 0 ? '图表首选 · 子浪待证' : item.skipped_pivots ? '跨小拐点备选' : '细粒度备选') : rank === 0 ? '图表首选' : `备选 ${rank}`}</span>
                    <span className="block">{item.pattern}</span>
                    <span className="block">{directionName(item.direction)} · {item.status}{item.guidelines?.score != null ? ` · 排序分 ${(item.guidelines.score * 100).toFixed(1)}（非概率）` : ''}</span>
                  </button>
                })}
              </div>
              <p className="text-xs text-muted">{wave.status === '仅供复核' ? '仅展示价格形态，不参与主浪选择或目标推演。' : wave.recognition_scope ? (wave.skipped_pivots ? `已核对跨过的 ${wave.skipped_pivots} 个小拐点及其间 K 线，只画形态，子浪待确认。` : "已核对相邻确认拐点及其间 K 线，只画形态，子浪待确认。") : "图表首选按本周期近期完成结构排序，不是预测结论；其他情景以虚线对照。"}</p>
              {wave.discovery_basis === 'nested_counter_swing' && <p className="text-xs text-muted">跨过一对内部拐点；已核对区间全部高低价，子浪证据另列。</p>}
              {wave.radius_stability && <p className="text-xs text-muted">相邻拐点尺度 · {
                wave.radius_stability.status==='stable'?'端点一致':
                wave.radius_stability.status==='param_sensitive'?'对尺度敏感':'等待确认或搜索未测完'}</p>}
              <p>{wave.active_leg && `当前推演 ${wave.active_leg} 浪 · `}拐点确认 {wave.as_of} · 跨 {wave.span.bars} 根 K 线 · 失效边界 {formatPrice(wave.invalidation)}{waveDegreeName(wave.wave_degree) && ` · 浪级 ${waveDegreeName(wave.wave_degree)}（相对浪级）`}</p>
              {wave.extension_leg && <p>第 {wave.extension_leg} 浪 · {wave.extension?.basis === 'subdivision_confirmed' ? '细分已证实延长' : '延长幅度候选，细分待证'}{wave.extension && ` · 幅度比 ${wave.extension.amplitude_ratio.toFixed(2)}`}</p>}
              {wave.double_retracement && <details className="space-y-1 text-xs">
                <summary>延长五浪双重回撤 · {doubleRetracementStatusName(wave.double_retracement.status)}</summary>
                <p>延长起点 {wave.double_retracement.extension_start.date} · {formatPrice(wave.double_retracement.extension_start.price)}</p>
                {(['first_pass','bounce','second_pass'] as const).map((key,i) => {
                  const row=wave.double_retracement![key]
                  return <p key={key}>{['首次经过','反弹','第二次经过'][i]} · {row ? `${row.date} · ${formatPrice(row.extreme_price)}` : '尚未观察到'}</p>
                })}
                <p>{wave.double_retracement.abc_formed ? '已观察到三段回撤' : '三段回撤尚未完整'}{wave.double_retracement.bounce?.same_bar && ' · 同根 K 线先后顺序不明'}</p>
              </details>}
              {!!wave.extension_targets?.length && <p>延长目标 · {wave.extension_targets.map(item => `${extensionRelationName(item.relation)} ${formatPrice(item.price)}`).join(' · ')}</p>}

              {wave.guidelines?.score != null && <p>软规则匹配 {(wave.guidelines.score * 100).toFixed(1)}%（排序分，非成功概率） · {Object.entries(wave.guidelines.components ?? {}).map(([key, value]) => `${guidelineComponentName(key)} ${(value * 100).toFixed(0)}`).join(' · ')}</p>}
              {wave.market_guidelines?.volume && <p>量能规则 · {guidelineStatusName(wave.market_guidelines.volume.status)} · {Object.entries(wave.market_guidelines.volume.legs).map(([leg, v]) => `${leg} ${v ?? "缺失"}`).join(" / ")}</p>}
              {wave.market_guidelines?.momentum && <p>动量背离 · {guidelineStatusName(wave.market_guidelines.momentum.status)} · RSI {formatPrice(wave.market_guidelines.momentum.reference_rsi)} → {formatPrice(wave.market_guidelines.momentum.final_rsi)}</p>}
              {wave.triangle_volume?.volume_decline && <p>三角量能 · {guidelineStatusName(wave.triangle_volume.volume_decline.status)} · {Object.entries(wave.triangle_volume.volume_decline.legs).map(([leg, v]) => `${leg} ${v ?? "缺失"}`).join(" / ")}</p>}
              {wave.fib_zones?.map((zone,i) => <p key={i}>同数浪斐波那契聚集区 {formatPrice(zone.low)}—{formatPrice(zone.high)} · {zone.contributions.length} 个价位</p>)}
              {wave.connector_evidence?.map(row => <p key={row.role}>{row.role} 连接浪 · {connectorProofStatusName(row.status)} · {row.start}—{row.end}</p>)}
              {wave.classic_channels?.map(row => <div key={row.kind} className="space-y-1">
                <p>经典通道（弗罗斯特/普莱切特） · {classicChannelKindName(row.kind)} · 浪 {row.target_wave} {classicChannelStatusName(row.status)}{row.throw_over && row.throw_over.status !== 'no_touch' ? ` · 过冲 ${throwOverStatusName(row.throw_over.status)}` : ''} · {row.known_at} 冻结</p>
                <ThrowOverTimeline channel={row} />
              </div>)}
              {wave.channels?.map(channel => <p key={channel.kind}>{channel.kind === 'base' ? '0–2 工程基准通道' : '2–4 工程加速通道'} · 每{data.period === "minute" ? "自然分钟" : "自然日"}斜率 {formatPrice(channel.slope)}{channel.target_date && ` · ${channel.target_date} 投影区间 ${formatPrice(channel.target_low)}—${formatPrice(channel.target_high)}`}</p>)}
              {wave.targets.length > 0 && <p>投影目标 {wave.targets.map(item => `${item.ratio} → ${formatPrice(item.price)}`).join(' · ')}</p>}
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                {wave.points.map(point => <span key={point.date}>{waveDegreeLabel(wave.wave_degree?.index, point.label)} · {point.date} · {formatPrice(point.price)} · {point.confirmed_at} 确认</span>)}
              </div>
            </> : <p className="text-muted">当前样本没有通过规则的候选浪型。</p>}
          </div>}
          {tab === 'gann' && <div className="space-y-3 text-sm">
            {data.period === "minute" && <p className="text-xs text-muted">分钟江恩以确认拐点自动选锚，时间以实际 K 线根数计算，不混用自然日或交易日。</p>}
            {!locked && data.period !== "minute" && <form className="flex flex-wrap items-end gap-2" onSubmit={e => {
              e.preventDefault()
              setOptions(old => ({ ...old, anchor: anchorDraft || undefined,
                anchor_side: anchorDraft ? side : undefined, price_per_bar: unitDraft ? Number(unitDraft) : undefined }))
            }}>
              <label className={labelClass}>锚点日期<input className={inputClass} type="date" value={anchorDraft} onChange={e => setAnchorDraft(e.target.value)} /></label>
              <button className={buttonClass} type="button" aria-pressed={anchorPicking} disabled={locked} onClick={() => setAnchorPicking(v => !v)}>
                {anchorPicking ? '点击一根 K 线…' : '从图上选点'}
              </button>
              <label className={labelClass}>锚点<select className={inputClass} value={side} onChange={e => setSide(e.target.value as 'low' | 'high')}>
                <option value="low">最低价</option><option value="high">最高价</option>
              </select></label>
              <label className={labelClass}>1×1 每根价格变化<input className={`${inputClass} w-24`} type="number" min="0.000001"
                max="1000000" step="any" placeholder="自动" value={unitDraft} onChange={e => setUnitDraft(e.target.value)} /></label>
              <button className={buttonClass} type="submit">应用</button>
            </form>}
{!locked && options.period === "day" && <label className={labelClass}><input type="checkbox" checked={options.verify_intraday ?? false} onChange={e => setOptions(old => ({...old, verify_intraday:e.target.checked}))}/>用原始分钟 K 核验双极值顺序</label>}
            {data.gann_weekly_trend && <p className="text-xs">已收盘周线主趋势 · {data.gann_weekly_trend.direction ? directionName(data.gann_weekly_trend.direction) : "待确认"} · 结构突破 {data.gann_weekly_trend.structural_break_direction ? directionName(data.gann_weekly_trend.structural_break_direction) : "未确认"}</p>}
            {data.gann?.original_tools?.volume_observation && <p className="text-xs">当前量 / 前 {data.gann.original_tools.volume_observation.lookback} 根均量 · {data.gann.original_tools.volume_observation.ratio?.toFixed(2) ?? "数据不足"} 倍</p>}
            {data.gann?.original_tools?.angle_observations && <details className="space-y-1 text-xs"><summary>投影线触位与突破</summary>{data.gann.original_tools.angle_observations.map(ray => <p key={ray.ratio}>{ray.ratio} · {gannAnglePositionName(ray.position)} · {ray.events.map(event => `${event.date} ${gannAngleEventKindName(event.kind)}`).join("；") || "暂无已观测事件"}</p>)}</details>}
            {data.gann_trend_indicators && <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs" open>
              <summary className="cursor-pointer font-medium">江恩趋势指示器（日线高低点核心规则）</summary>
              <p className="text-muted">摆动方向与突破已确认顶底的方向分别记录；日内高低顺序不明时标记待确认。快速反转例外尚未接入。</p>
              {(['minor', 'main'] as const).map(key => {
                const item = data.gann_trend_indicators![key]
                return <div key={key} className="space-y-1">
                  <p>{item.reversal_days} 日趋势线 · 摆动 {item.direction ? moveKindName(item.direction) : '待确认'} · 结构突破 {item.structural_break_direction ? moveKindName(item.structural_break_direction) : '待确认'}</p>
                  <p>最近确认顶 {formatPrice(item.last_top)} · 最近确认底 {formatPrice(item.last_bottom)} · 日内歧义 {item.ambiguous_dates.length} 次</p>
                  {item.reverse_comparison && <p>反向价时对比 · {item.reverse_comparison.status === "observed" ? `价距${item.reverse_comparison.price_exceeded ? "超出" : "未超出"} · 时长${item.reverse_comparison.time_exceeded ? "超出" : "未超出"} · 结构${item.reverse_comparison.structure_broken ? "已破" : "未破"}` : "连续摆动证据不足"}</p>}
                  {item.active_extreme && <p>当前极值 {item.active_extreme.date} · {formatPrice(item.active_extreme.price)}</p>}
                  {item.turns.slice(-4).map(row => <p key={row.confirmed_at}>{row.kind === 'top' ? '顶' : '底'} · {row.date} · {formatPrice(row.price)} · {row.confirmed_at} 确认</p>)}
                  {item.breaks.slice(-2).map(row => <p key={row.date}>{row.date} · {moveKindName(row.direction)}突破 {formatPrice(row.level)} · 极值 {formatPrice(row.price)}</p>)}
                </div>
              })}
            </details>}

            {gann ? <>
              <p>锚点 {gann.anchor.date} / {formatPrice(gann.anchor.price)} · {gann.scale_mode === 'manual' ? '手动图表单位' : '工程摆动速度投影'} {formatPrice(gann.scale)} / 根 · 时价共振 {gann.confluence.active ? '进入窗口' : '未重合'}</p>
              {gann.time_count_modes && <p className="text-xs text-muted">普通时间窗口不计锚点当日；原版方正的自然日轴另有含首日口径。</p>}
              {!!gann.confluence.family_count && <p className="text-xs text-muted">命中 {gann.confluence.family_count} 类证据，同类重复窗口只计一次。</p>}
              {gann.fan_calibration?.swing_iqr && <p className="text-xs">冻结速度带 · {gann.fan_calibration.swing_iqr.known_at} · {gann.fan_calibration.swing_iqr.sample_size} 个速度样本 · {gann.fan_calibration.swing_iqr.status === 'available' ? '可用' : '样本不足，暂不画带'}</p>}
              {!!gann.original_tools?.historical_angles?.length && <details className="space-y-1 text-xs">
                <summary>历史角线版本对照 <ResearchBadge /></summary>
                {gann.original_tools.historical_angles.map(row=><p key={row.profile_id}>{row.profile_id} · {formatPrice(row.price)} · {row.status}</p>)}
              </details>}
              {gann.fan.some(ray=>ray.price_low!==undefined)&&<details className="space-y-1 text-xs">
                <summary>角度线价格区间</summary>
                {gann.fan.map(ray=><p key={ray.ratio}>{ray.ratio} · {formatPrice(ray.price_low ?? null)} 至 {formatPrice(ray.price_high ?? null)}</p>)}
              </details>}
              <p>时价方正参考价 {formatPrice(gann.price_time_square.price)} · 已走 {gann.elapsed_bars} 根</p>
              <div className="grid gap-4 xl:grid-cols-2">
                <div className="space-y-2">
                  <p className="text-sm font-medium">现代根式九方投影</p>
                  <GannSquareOfNine anchorPrice={gann.anchor.price} />
                  <table className="w-full text-left text-xs">
                    <thead><tr><th>角度</th><th>下方</th><th>上方</th></tr></thead>
                    <tbody>{gann.square_of_nine.map(row => <tr key={row.angle}><td>{row.angle}°</td><td>{formatPrice(row.lower)}</td><td>{formatPrice(row.upper)}</td></tr>)}</tbody>
                  </table>
                </div>
                <table className="w-full text-left text-xs">
                  <caption className="mb-1 text-left text-sm font-medium">时间窗口</caption>
                  <thead><tr><th>步长</th><th>自然日</th><th>交易日</th><th>第 N 根</th></tr></thead>
                  <tbody>{gann.time_windows.map(row => <tr key={row.count}><td>{row.count}</td><td>{row.calendar_date ?? "—"}</td><td>{row.session_date ?? (row.session_status ? gannWindowStatusName(row.session_status) : '—')}</td><td>{row.bar_date ?? '—'}</td></tr>)}</tbody>
                </table>
                {gannWindowCaveat(truthReport) && <p className="text-xs text-muted">{gannWindowCaveat(truthReport)}</p>}
              </div>
              {!!gann.original_squares?.length && <details className="space-y-2 text-xs">
                <summary className="cursor-pointer font-medium">原版三种时价方正</summary>
                {gann.original_squares.map(square => <div key={square.kind} className="overflow-x-auto">
                  <p>{gannSquareKindName(square.kind)} · {square.anchor_date} · {formatPrice(square.price_points)} 点
                    {square.known_at && ` · 锚确认 ${square.known_at}`}{square.breached_at && ` · ${square.breached_at} 越界`}</p>
                  <table className="w-full text-left">
                    <thead><tr><th>倍次</th><th>精确周期</th><th>整周期日期</th>
                      {square.period === 'day' && <><th>自然日</th><th>交易日</th></>}
                    </tr></thead>
                    <tbody>{square.windows.map(w => <tr key={w.multiple}>
                      <td>{w.multiple}</td><td>{formatPrice(w.exact_periods)}</td><td>{w.date ?? `第 ${w.whole_periods} 根`} {w.axis_status?.date ? gannWindowStatusName(w.axis_status.date) : ''}</td>
                      {square.period === 'day' && <><td>{w.calendar_date ?? '—'} {w.axis_status?.calendar_date ? gannWindowStatusName(w.axis_status.calendar_date) : ''}</td><td>{w.session_date ?? '—'} {w.axis_status?.session_date ? gannWindowStatusName(w.axis_status.session_date) : ''}</td></>}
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

                <p>六角环末 {gann.original_tools.hex_ring_ends.join(' · ')}</p>
                {gann.original_tools.point_swing.initial_turn && <p>首个已确认摆动锚 · {gann.original_tools.point_swing.initial_turn.date} · {gann.original_tools.point_swing.initial_turn.confirmed_at} 确认</p>}
                <p>适配版收盘价点数摆动 · {formatPrice(gann.original_tools.point_swing.reversal_points ?? null)} 点 · {moveKindName(gann.original_tools.point_swing.direction ?? 'incomplete')}</p>
                {gann.original_tools.anchor_events.slice(-5).map((event, i) => <p key={i}>{event.date} · {event.level} · {gannAnchorEventKindName(event.kind)}</p>)}
                <div className="max-h-28 overflow-auto">{gann.original_tools.anniversaries.map(row => <p key={row.basis + row.count}>{row.count} {({calendar_years: '日历年', calendar_months: '日历月', calendar_days: '自然日'} as Record<string, string>)[row.basis]} · {row.date}</p>)}</div>
                <p className="text-muted">1941 首版商品专法与未校定外围刻度保持资料待核状态。</p>
              </details>}
              <p className="text-xs text-muted">区间八分位 {gann.range_divisions.map(row => formatPrice(row.price)).join(' · ')}</p>
            </> : <p className="text-muted">暂无可确认的锚点或自动尺度，可手选锚点并填写 1×1 尺度。</p>}
          </div>}
          </details>
        </>}
        </>}
      </div>
    </section>
  )
}

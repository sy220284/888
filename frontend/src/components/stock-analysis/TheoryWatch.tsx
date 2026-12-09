import type { TheoryForecastCandidate, TheoryResult } from '@/lib/api'

const fmt = (price: number | null | undefined) => price == null
  ? '—' : price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })

export function watchDistances(row: TheoryForecastCandidate, reference: number) {
  const sign = row.direction === 'up' ? 1 : -1
  if (!Number.isFinite(reference) || reference <= 0 || row.origin_close !== reference) return null
  const boundary = row.invalidation
  const adverse = boundary != null && Number.isFinite(boundary) && boundary > 0
    ? sign * (reference - boundary) : null
  const target = row.targets.filter(p => Number.isFinite(p) && p > 0 && sign * (p - reference) > 0)
    .sort((a, b) => sign * (a - b))[0]
  return { adverse, target, remaining: target == null ? null : sign * (target - reference) }
}

export function TheoryWatch({ data, theory, historical }: {
  data: TheoryResult
  theory: 'chan' | 'elliott' | 'gann'
  historical: boolean
}) {
  const forecast = data.forecast
  if (data.analysis_status !== 'evaluable' || !forecast || forecast.status !== 'available') return null
  const price = forecast.origin_close
  const context = historical ? '历史截面' : data.period === 'minute' ? '最后一根已核验分钟 K' : '已收盘行情'
  const row = forecast.selected[theory]
    ?? (theory === 'elliott' && forecast.elliott[0]?.scope === 'structure_watch' ? forecast.elliott[0] : null)
  const warning = theory === 'chan' ? data.chan?.early_warning : null
  const firstPullbacks = theory === 'chan' ? (data.chan?.f1?.levels ?? []).flatMap(level => {
    const event = level.next_level_exit_evidence?.events.at(-1)
    return event?.status === 'awaiting_first_pullback' && event.center_known_at_departure_start
      && event.leave_confirmed_at.slice(0, 10) <= forecast.observed_at.slice(0, 10)
      ? [event] : []
  }) : []
  const firstPullback = firstPullbacks.sort((a, b) => b.leave_confirmed_at.localeCompare(a.leave_confirmed_at))[0]
  const returnEdge = firstPullback ? (firstPullback.direction === 'up' ? firstPullback.zg : firstPullback.zd) : null
  const levels = theory === 'gann' ? forecast.gann_geometry.flatMap(x => x.targets).filter(p => Number.isFinite(p) && p > 0) : []
  const upper = levels.filter(p => p > price).reduce<number | null>((a, p) => a == null || p < a ? p : a, null)
  const lower = levels.filter(p => p < price).reduce<number | null>((a, p) => a == null || p > a ? p : a, null)
  const distance = row && watchDistances(row, price)
  return <section className="rounded-md border border-border bg-surface px-3 py-2 text-xs space-y-1" aria-label="盯盘要点">
    <div className="flex flex-wrap justify-between gap-x-3 gap-y-1">
      <h3 className="font-semibold">盯盘要点</h3>
      <p className="text-muted">{context} · {forecast.origin_date} · 参考价 {fmt(price)}</p>
    </div>
    {theory === 'gann' ? <>
      <p>上方最近参考位 {fmt(upper)} · 下方最近参考位 {fmt(lower)}</p>
      <p className="text-muted">等触位后的价格反应；仅凭价位或时间窗不判断涨跌。</p>
    </> : firstPullback && returnEdge != null ? <>
      <p>{firstPullback.direction === 'up' ? '向上离开' : '向下离开'} · 首次回试看 {fmt(returnEdge)} · 离开端点 {fmt(firstPullback.leave_price)}</p>
      <p className="text-muted">{(firstPullback.direction === 'up' ? price < returnEdge : price > returnEdge)
        ? '截面价已穿过回试边界，先撤掉这次观察。'
        : '等待回试反应；尚未确认新买卖点。'}</p>
    </> : warning ? <>
      <p>{warning.direction === 'up' ? '潜在底部' : '潜在顶部'} · 先看回撤能否转向 · 失效位 {fmt(warning.invalidation)}</p>
      <p className="text-muted">这是力度预警，尚无首次回试触发价。</p>
    </> : row && distance ? <>
      <p>{row.direction === 'up' ? '向上观察' : '向下观察'} · 最近目标 {fmt(distance.target)} · 失效位 {fmt(row.invalidation)}</p>
      {distance.adverse != null && distance.adverse <= 0
        ? <p>参考价已到失效侧。</p>
        : distance.remaining != null && distance.adverse != null
          ? <p>距最近目标 {fmt(distance.remaining)} · 距失效 {fmt(distance.adverse)}
            {distance.remaining < distance.adverse && ' · 剩余空间小于失效距离'}</p>
          : <p className="text-muted">缺少目标或失效价，暂不比较空间。</p>}
      <p className="text-muted">价位基于当前截面；盘中触发与成交条件未核验。</p>
    </> : <p className="text-muted">当前没有可用的观察价位。</p>}
  </section>
}

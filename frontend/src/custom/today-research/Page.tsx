import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/PageHeader'
import { openStockPreview } from '@/extensions/stockPreview'
import { api, type ResearchCandidate, type ResearchObservationInput, type TheoryOverviewItem } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { directionName } from '@/lib/theoryLabels'

const button = 'rounded-btn border border-border px-3 py-1.5 text-sm hover:bg-elevated disabled:opacity-50'
const panel = 'rounded-lg border border-border bg-surface p-4'
const formatPrice = (value: number | null) => value == null ? '—' : value.toFixed(2)
const formatPct = (value: number | null) => value == null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
const labels = { pending: '待收盘', missing: '验证日缺数据', hit: '已触发', miss: '未触发', unrecorded: '首次验证未留档' }
const label = { above: '收盘 ≥', below: '收盘 ≤' }

const theoryBadgeDefs = [
  { key: 'chan', short: '缠', name: '缠论' },
  { key: 'elliott', short: '浪', name: '波浪理论' },
  { key: 'gann', short: '江', name: '江恩理论' },
] as const

// 迷你徽标：方向只能来自批量概览接口；无存证/证据不足一律「—」，不编造方向。
// 箭头 + 状态点双编码，完整文案在 title/aria 中（方向词走 theoryLabels 单一映射）。
function TheoryBadges({ symbol, item, asOf }: { symbol: string; item: TheoryOverviewItem | undefined; asOf?: string }) {
  const query = new URLSearchParams({ symbol, view: 'theories', basis: 'qfq', period: 'day', bi_standard: '81' })
  if (item?.as_of || asOf) query.set('as_of', item?.as_of || asOf!)
  return (
    <span className="inline-flex items-center gap-1">
      {theoryBadgeDefs.map(({ key, short, name }) => {
        const direction = item?.evidence_status === 'ok' ? item[`${key}_direction`] : null
        const arrow = direction === 'up' ? '↑' : direction === 'down' ? '↓' : '—'
        const text = direction ? directionName(direction) : '证据不足'
        const tone = direction === 'up' ? 'bg-sky-400/15 text-sky-300' : direction === 'down' ? 'bg-zinc-400/15 text-zinc-300' : 'text-muted'
        const dot = direction === 'up' ? 'bg-sky-400' : direction === 'down' ? 'bg-zinc-400' : 'bg-zinc-500'
        return (
          <Link key={key} to={`/stock-analysis?${query}&theory=${key}`}
            title={`${name}：${text}`} aria-label={`${symbol} ${name}：${text}`}
            className={`inline-flex items-center gap-1 rounded px-1 py-0.5 text-[11px] leading-4 hover:underline ${tone}`}>
            <span aria-hidden className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
            {short}{arrow}
          </Link>
        )
      })}
    </span>
  )
}

export default function TodayResearch() {
  const query = useQuery({ queryKey: QK.todayResearch, queryFn: api.todayResearch, refetchInterval: 60_000 })
  const client = useQueryClient()
  const [form, setForm] = useState<{ candidate: ResearchCandidate; day: string } | null>(null)
  const [answer, setAnswer] = useState('')
  const [removing, setRemoving] = useState<string | null>(null)
  const refresh = () => client.invalidateQueries({ queryKey: QK.todayResearch })
  const create = useMutation({
    mutationFn: api.createResearchObservation,
    onSuccess: () => { setForm(null); setAnswer('观察已保存'); void refresh() },
  })
  const remove = useMutation({
    mutationFn: api.deleteResearchObservation,
    onSuccess: () => { setRemoving(null); setAnswer('观察已移除'); void refresh() },
  })
  const data = query.data
  // 徽标数据：当前列表一次性批量取（上限与后端接口一致），失败只降级徽标。
  const badgeSymbols = (data?.candidates ?? []).map(item => item.symbol).slice(0, 50)
  const badgeDay = data?.as_of ?? undefined
  const overview = useQuery({
    queryKey: QK.theoryOverviewBatch(badgeSymbols, badgeDay),
    queryFn: () => api.stockTheoriesOverviewBatch(badgeSymbols, badgeDay),
    enabled: !!badgeDay && badgeSymbols.length > 0,
    retry: false,
  })
  const overviewBySymbol = new Map((overview.data?.items ?? []).map(item => [item.symbol, item]))
  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <PageHeader title="今日研究台" subtitle="盘后事实 · 自选证据 · 下一交易日验证"
        right={<button className={button} disabled={query.isFetching} onClick={() => void query.refetch()}>{query.isFetching ? '刷新中…' : '刷新'}</button>} />
      {answer && <p role="status" className="text-sm text-secondary">{answer}</p>}
      {query.isPending && <p role="status" className={panel}>正在读取本地行情与观察记录…</p>}
      {query.isError && <p role="alert" className={panel}>读取失败：{query.error.message}。可点击刷新重试。</p>}
      {data && <>
        <section aria-label="盘后简报" className={panel}>
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[16px] font-semibold leading-6 text-foreground">盘后简报</h2>
            <span className="text-xs text-secondary">行情日期：{data.as_of ?? '暂无'} · 不依赖 AI</span>
          </div>
          {data.expected_as_of && (!data.as_of || data.as_of < data.expected_as_of) &&
            <p className="mt-2 text-sm text-warning">本地日 K 尚未同步到 {data.expected_as_of}。</p>}
          {data.market ? <>
            <dl className="mt-3 grid grid-cols-3 gap-2 text-sm">
              {([['上涨', data.market.breadth.up], ['下跌', data.market.breadth.down], ['平盘', data.market.breadth.flat]] as const).map(([name, value]) =>
                <div key={name} className="rounded-btn bg-elevated p-3"><dt className="text-xs text-secondary">{name}</dt><dd className="mt-1 text-lg font-semibold tabular-nums">{value.toLocaleString('zh-CN')}</dd></div>)}
            </dl>
            <p className="mt-3 text-xs text-secondary">市场统计覆盖 {data.market.breadth.total.toLocaleString('zh-CN')} 只；行业领先：{data.market.leading.map(item => item.name).join('、') || '暂无'}</p>
          </> : <p className="mt-3 text-sm text-secondary">当日市场汇总尚未就绪。可到 <Link className="underline" to="/data">数据页</Link> 检查同步。</p>}
        </section>

        <section className={panel} aria-label="自选研究">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[16px] font-semibold leading-6 text-foreground">自选研究</h2>
            <span className="text-xs text-secondary">{data.data_basis} · 对比日 {data.previous ?? '未覆盖'}</span>
          </div>
          {data.candidates.length === 0 && <p className="mt-3 text-sm text-secondary">{data.as_of ? '暂无支持的自选股票。' : '等待本地日 K 数据。'} <Link className="underline" to="/watchlist">查看自选</Link></p>}
          {data.candidate_total > data.candidates.length && data.candidates.length > 0 && <p className="mt-2 text-xs text-secondary">显示 {data.candidates.length} / {data.candidate_total} 只自选 A 股。</p>}
          {data.candidates.length > 0 && <p className="mt-2 text-xs text-secondary">原始价格的变化可能含除权影响。点标的查看个股图表。</p>}
          <ul className="mt-2 divide-y divide-border">
            {data.candidates.map(item => <li key={item.symbol} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
              <div className="min-w-28 flex-1">
                <button className="rounded-btn text-left font-mono text-sm text-accent hover:underline" onClick={() => openStockPreview({ symbol: item.symbol })}>{item.symbol}</button>
                <Link className="ml-2 text-xs text-accent underline" to={`/stock-analysis?symbol=${encodeURIComponent(item.symbol)}&view=theories`}>三理论分析</Link>
                {item.note && <p className="break-words text-xs text-secondary">{item.note}</p>}
              </div>
              <span className="text-xs tabular-nums text-secondary">{item.close == null ? '当日缺数' : `收盘 ${formatPrice(item.close)} · ${formatPct(item.change_pct)}`}</span>
              <TheoryBadges symbol={item.symbol} item={overviewBySymbol.get(item.symbol)} asOf={badgeDay} />
              <button className={button} disabled={item.close == null || create.isPending} aria-label={`观察条件 ${item.symbol}`} onClick={() => {
                if (!data.as_of) return
                create.reset(); setAnswer(''); setForm({ candidate: item, day: data.as_of })
              }}>观察条件</button>
            </li>)}
          </ul>
        </section>

        {form && <section className={panel} aria-label="新增观察">
          <h2 className="text-[16px] font-semibold leading-6 text-foreground">观察 {form.candidate.symbol}</h2>
          <p className="mt-1 text-xs text-secondary">基于 {form.day}，以紧接的交易日原始收盘验证。不会下单。</p>
          <form key={form.candidate.symbol} className="mt-3 flex flex-wrap items-end gap-3" onSubmit={event => {
            event.preventDefault()
            const values = new FormData(event.currentTarget)
            const payload: ResearchObservationInput = {
              symbol: form.candidate.symbol, as_of: form.day,
              direction: values.get('direction') === 'below' ? 'below' : 'above',
              threshold: Number(values.get('threshold')), note: String(values.get('note') ?? ''),
            }
            create.mutate(payload)
          }}>
            <label className="grid gap-1 text-xs text-secondary">条件
              <select name="direction" className={button}><option value="above">收盘 ≥</option><option value="below">收盘 ≤</option></select>
            </label>
            <label className="grid gap-1 text-xs text-secondary">价格（元）
              <input name="threshold" className={`${button} w-28`} type="number" min="0.01" step="0.01" required defaultValue={form.candidate.close?.toFixed(2)} />
            </label>
            <label className="grid min-w-44 flex-1 gap-1 text-xs text-secondary">研究备注（可选）
              <input name="note" className={button} maxLength={240} placeholder="记录你要验证的判断" />
            </label>
            <button className={button} disabled={create.isPending} type="submit">{create.isPending ? '保存中…' : '保存观察'}</button>
            <button className={button} type="button" disabled={create.isPending} onClick={() => setForm(null)}>取消</button>
          </form>
          {create.isError && <p role="alert" className="mt-2 text-sm text-secondary">{create.error.message}</p>}
        </section>}

        <section className={panel} aria-label="观察记录">
          <h2 className="text-[16px] font-semibold leading-6 text-foreground">观察记录</h2>
          {!data.observations.length && <p className="mt-3 text-sm text-secondary">还没有观察记录。从自选标的保存一条条件开始。</p>}
          <ul className="mt-2 divide-y divide-border">
            {data.observations.map(item => <li key={item.id} className="flex flex-wrap items-center gap-3 py-3">
              <div className="min-w-52 flex-1">
                <p className="text-sm font-medium">{item.symbol} · {label[item.direction]} {formatPrice(item.threshold)}</p>
                <p className="text-xs text-muted">{item.kind === 'theory_close_before_open_v1' ? '盘前登记 · 理论候选的次日原始收盘核验' : item.created_at ? '手工观察 · 不计入预测评测' : '旧手工观察 · 创建时间未知'}</p>
                {item.evidence && <details className="mt-1 space-y-1 text-xs text-secondary">
                  <summary className="cursor-pointer">查看已保存的原始判断</summary>
                  <p>观察日 {item.as_of} · {item.evidence.candidate.pattern ?? item.evidence.candidate.method} · 锚点 {item.evidence.candidate.anchor_date}</p>
                  <p>目标 {item.evidence.candidate.targets.join(' / ') || '未给出'} · 失效 {formatPrice(item.evidence.candidate.invalidation)}</p>
                  <Link className="underline" to={`/stock-analysis?symbol=${encodeURIComponent(item.symbol)}&view=theories&theory=${item.evidence.theory}&period=${item.evidence.period}&basis=raw&bi_standard=81&as_of=${item.as_of}`}>按该日期重新计算图表</Link>
                </details>}
                <p className="mt-1 break-words text-xs text-secondary">验证日 {item.due} · {labels[item.status]}{item.observed_close == null ? '' : ` · 收盘 ${formatPrice(item.observed_close)}`}{item.note ? ` · ${item.note}` : ''}</p>
                {item.verification && <p className="text-xs text-muted">首次核验 {item.verification.checked_at.slice(0, 16).replace('T', ' ')}</p>}
                {item.latest_revision && <p className="text-xs text-muted">行情修订 · {labels[item.latest_revision.status]} · 收盘 {formatPrice(item.latest_revision.observed_close)}</p>}
                {item.current_recalculation && <p className="text-xs text-muted">按当前行情重算 · {labels[item.current_recalculation.status]} · 收盘 {formatPrice(item.current_recalculation.observed_close)}</p>}
              </div>
              {removing === item.id ? <>
                <button type="button" className={button} disabled={remove.isPending} onClick={() => remove.mutate(item.id)}>确认移除</button>
                <button type="button" className={button} disabled={remove.isPending} onClick={() => setRemoving(null)}>取消</button>
              </> : <button type="button" className={button} disabled={remove.isPending} onClick={() => { remove.reset(); setRemoving(item.id) }}>移除</button>}
            </li>)}
          </ul>
          {remove.isError && <p role="alert" className="text-sm text-secondary">{remove.error.message}</p>}
        </section>
      </>}
    </div>
  )
}

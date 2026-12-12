import { ChanCenterTransitions } from './ChanCenterTransitions'
import { useState } from 'react'
import { ChanCenterExitEvidence } from './ChanCenterExitEvidence'
import { api, type StrictChanResult } from '@/lib/api'
import { chanLevelName, chanOscStrengthName, priceBasisName } from '@/lib/theoryLabels'

const outcomes: Record<string, string> = {
  candidate: '趋势未闭合', confirmed: '结构与力度符合', rejected: '规则否决',
  insufficient_evidence: '证据不足', no_new_extreme: '未创新极值',
  not_covered: '次级走势覆盖不足', no_sub_center: '次级中枢未形成',
  force_not_declining: '力度未减弱', force_missing: '未比较力度', force_unavailable: '力度数据不足',
  missing_level_bars: '缺少本级行情', missing_exact_endpoint: '缺少精确行情端点',
  endpoint_price_mismatch: '端点价与本级行情不符', zero_axis_not_near: '黄白线未接近零轴',
  missing_same_direction_area: '缺少同向柱面积', invalid_abc_windows: '比较区间不完整',
  direction_mismatch: '比较段方向不同', no_compare_legs: '缺少可比较的走势', parent_rejected: '父级结构已否决',
}

export function StrictChanEvidence({ symbol }: { symbol: string }) {
  const [result, setResult] = useState<StrictChanResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function analyze(file: File) {
    setLoading(true)
    setResult(null)
    setError('')
    try {
      if (file.size > 1024 * 1024) throw new Error('走势证据文件须小于 1 MB')
      const payload = JSON.parse(await file.text())
      if (!payload || payload.symbol !== symbol) throw new Error('证据文件的证券代码与当前标的不同')
      setResult(await api.stockChanStrict(payload))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '走势证据分析失败')
    } finally {
      setLoading(false)
    }
  }

  return <details className="space-y-2 rounded-md border border-border/60 p-3 text-xs">
    <summary className="cursor-pointer font-medium">严格背驰与区间套</summary>
    <p className="text-muted">导入带确认时刻的父级与次级走势类型，可复核每重区间套。若提供 completion_layers，还可独立复核次级走势完成证据。提供同价格坐标的 bars（含 closed_dt、available_dt）时，可计算辅助一类点及二三类条件点、反转轮次；选择 macd_area 时，逐级用 layer_bars 提供可见行情。文件只用于本次计算。</p>
    <label className="block">
      <span className="sr-only">导入走势证据 JSON</span>
      <input type="file" accept=".json,application/json" disabled={loading} onChange={event => {
        const file = event.currentTarget.files?.[0]
        event.currentTarget.value = ''
        if (file) void analyze(file)
      }} />
    </label>
    {loading && <p role="status">正在校验证据…</p>}
    {error && <p role="alert" className="text-rose-400">{error}</p>}
    {result && <>
      <p>{result.source_version} · 价格口径 {priceBasisName(result.price_basis)} · 已完成走势 {result.completed.length} 段</p>
      {result.force_method === 'macd_area' && <p className="text-muted">MACD 证据使用各级精确 A/B/C 端点；任一级待证时停止下钻。</p>}
      {result.force_method === 'travel' && <p className="text-muted">价格行程只作力度研究，正式背驰另需对应级别和力度证据。</p>}
      {!result.scan.results.length && <p>当前证据没有形成待检验的严格趋势背驰。</p>}
      {result.scan.results.map((row, index) => <p key={index}>
        {outcomes[row.status] ?? row.status}
        {row.reason && ` · ${outcomes[row.reason] ?? row.reason}`}
        {row.macd_evidence && ` · ${row.macd_evidence.status === 'measured' ? '柱面积已量化' : outcomes[row.macd_evidence.status] ?? '力度待证'}`}
        {row.macd_evidence?.reference_area != null && ` · A ${row.macd_evidence.reference_area.toPrecision(4)} / C ${row.macd_evidence.leave_area?.toPrecision(4) ?? '—'}`}
        {row.macd_evidence?.axis_scope === 'declared_input_chart' && ' · 共用行情轴（条件证据）'}
        {row.macd_evidence?.line_comparison && (['dif', 'dea'] as const).map(line => {
          const { reference, leave } = row.macd_evidence!.line_comparison![line]
          return ` · ${line.toUpperCase()} 同向峰值 A ${reference.directional_peak.toPrecision(4)} / C ${leave.directional_peak.toPrecision(4)}；每根变化 ${reference.directional_change_per_bar.toPrecision(4)} / ${leave.directional_change_per_bar.toPrecision(4)}`
        })}
        {row.dt && ` · ${row.dt}`}{row.price != null && ` / ${row.price}`}
      </p>)}
      {result.chains.map((chain, index) => <p key={index}>
        {chain.complete ? '区间套已定位' : '区间套待确认'}
        {chain.turn_dt && ` · ${chain.turn_dt}`}{chain.turn_price != null && ` / ${chain.turn_price}`}
        {chain.break_reason && ` · ${outcomes[chain.break_reason] ?? chain.break_reason}`}
      </p>)}
      {result.point_chain && <p>确认走势条件点位 · 一类辅助候选 {result.point_chain.first_points.length} · 二类 {result.point_chain.second_points.length} · 三类 {result.point_chain.third_points.length} · 反转轮次 {result.rounds?.rounds.length ?? 0}</p>}
      {result.turns?.map(turn => <p key={turn.divergence_id}>背驰转折定理 · {turn.result?.note ?? "等待首个已完成回抽走势"}</p>)}
      {result.consolidation_macd?.map(row => <p key={row.movement_id}>
        盘整 MACD（独立观察） · {row.status === 'area_weaker' ? '同向面积减弱' : row.status === 'area_not_weaker' ? '力度未减弱' : outcomes[row.status] ?? '证据待核'}
        {row.breaks_center != null && (row.breaks_center ? ' · 已越中枢边界，回试另核' : ' · 未越中枢边界')}
      </p>)}
      <ChanCenterTransitions rows={result.center_transitions} />
      <ChanCenterExitEvidence evidence={result.center_exit_evidence} />
      {result.center_lineage && <p>中枢谱系 · {result.center_lineage.centers.length} 个快照 · {result.center_lineage.events.length} 个演化事件（完整证据见下载）</p>}
      {result.zhongyin && <div>
        <p>最近完成走势后的中阴阶段 · {({ before: '中枢未成', center: '震荡中', ended: '阶段结束' } as Record<string, string>)[result.zhongyin.state.stage] ?? result.zhongyin.state.stage} · {result.zhongyin.state.center?.join('—') ?? '暂无中枢'}</p>
        {result.zhongyin.oscillation && <p>震荡中轴 {result.zhongyin.oscillation.z} · {chanOscStrengthName(result.zhongyin.oscillation.strength)} · 下一区间估计 {result.zhongyin.oscillation.next_range_estimate?.join('—') ?? '暂无'}</p>}
      </div>}
      {result.completion_cascades?.map((cascade, index) => <div key={index} className="space-y-1 border-l border-border pl-2">
        <p>走势完成级联 · {cascade.complete ? '声明层全部确认' : '待复核'} · {cascade.confirmed_dt}</p>
        {cascade.levels.map(level => <p key={level.level}>{chanLevelName(level.level)} · {level.status === 'confirmed' ? '完成证据吻合' : level.status === 'not_covered' ? '证据未覆盖' : '尚未复核'}{level.confirmed_dt && ` · ${level.confirmed_dt}`}</p>)}
      </div>)}
      <button className="rounded-md border border-border px-2 py-1" type="button" onClick={() => {
        const uri = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }))
        const link = document.createElement('a')
        link.href = uri
        link.download = `${symbol}-chan-strict.json`
        link.click()
        setTimeout(() => URL.revokeObjectURL(uri), 1000)
      }}>下载区间套校验结果</button>
    </>}
  </details>
}

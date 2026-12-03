import { useState } from 'react'
import { api, type StrictChanResult } from '@/lib/api'

const outcomes: Record<string, string> = {
  candidate: '趋势未闭合', confirmed: '结构与力度符合', rejected: '规则否决',
  insufficient_evidence: '证据不足', no_new_extreme: '未创新极值',
  not_covered: '次级走势覆盖不足', no_sub_center: '次级中枢未形成',
  force_not_declining: '力度未减弱', force_missing: '未比较力度', force_unavailable: '力度数据不足',
  no_compare_legs: '缺少可比较的走势', parent_rejected: '父级结构已否决',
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
    <p className="text-muted">导入带确认时刻的父级与次级走势类型，可复核每重区间套。文件只用于本次计算。</p>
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
      <p>{result.source_version} · 价格口径 {result.price_basis} · 已完成走势 {result.completed.length} 段</p>
      {!result.scan.results.length && <p>当前证据没有形成待检验的严格趋势背驰。</p>}
      {result.scan.results.map((row, index) => <p key={index}>
        {outcomes[row.status] ?? row.status}
        {row.reason && ` · ${outcomes[row.reason] ?? row.reason}`}
        {row.dt && ` · ${row.dt}`}{row.price != null && ` / ${row.price}`}
      </p>)}
      {result.chains.map((chain, index) => <p key={index}>
        {chain.complete ? '区间套已定位' : '区间套待确认'}
        {chain.turn_dt && ` · ${chain.turn_dt}`}{chain.turn_price != null && ` / ${chain.turn_price}`}
        {chain.break_reason && ` · ${outcomes[chain.break_reason] ?? chain.break_reason}`}
      </p>)}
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

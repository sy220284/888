import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { api } from '@/lib/api'
import type { EngineResearchReport } from '@/lib/engineJobTypes'
import { coverageName, periodName } from '@/lib/theoryLabels'
import { Button, ErrorNotice, inputClass } from './ui'
import { decimalLabel, downloadFile, downloadReport, list, priceLabel, record, text } from './viewModel'

function Metrics({ value }: { value: unknown }) {
  const metrics = record(value)
  const checkpoints = metrics.calculation === 'checkpoint_equity_decimal12_half_even'
  if (metrics.metrics_version !== '1.0' || (!checkpoints && metrics.calculation !== 'daily_equity_decimal12_half_even'))
    return <p className="text-sm text-secondary">此指标版本暂不支持展示，可以导出报告检查原始结果。</p>
  return (
    <dl className="grid gap-x-5 gap-y-1.5 text-sm sm:grid-cols-2">
      {[
        ['初始资金', `${decimalLabel(metrics.initial_capital)} ${text(metrics.currency, '')}`],
        ['期末权益', `${decimalLabel(metrics.final_equity)} ${text(metrics.currency, '')}`],
        ['区间收益率', decimalLabel(metrics.total_return, true)],
        ['最大回撤', decimalLabel(metrics.maximum_drawdown, true)],
        [checkpoints ? '成交委托数' : '成交笔数', typeof metrics.filled_orders === 'number' ? String(metrics.filled_orders) : '未提供'],
      ].map(([label, value]) => (
        <div
          key={label}
          className="flex min-w-0 flex-wrap items-baseline justify-between gap-2 border-b border-border/60 py-1.5"
        >
          <dt className="text-secondary">{label}</dt>
          <dd className="break-all font-mono text-foreground">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function Study({ summary }: { summary: Record<string, unknown> }) {
  const study = record(summary.study)
  const result = record(summary.report)
  const request = record(study.request)
  const windows = list(result.windows).map(record)
  const [windowIndex, setWindowIndex] = useState(0)
  const [page, setPage] = useState(0)
  if (
    study.plan_version !== '1.0' ||
    result.report_version !== '1.0' ||
    !['grid', 'walk_forward'].includes(text(request.mode))
  )
    return <ErrorNotice error="当前页面无法解释此研究报告版本，请导出报告查看。" />
  const selected = windows[windowIndex]
  if (!selected) return <p className="text-sm text-secondary">报告未包含可展示的研究窗口。</p>
  const window = record(list(study.windows)[windowIndex])
  const training = list(selected.training).map(record)
  const candidates = list(study.candidates).map(record)
  const winnerIndex = training.findIndex((trial) => trial.candidate_id === selected.winner_candidate_id)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <h4 className="font-medium">{request.mode === 'walk_forward' ? '滚动验证' : '参数搜索'}</h4>
          <label className="block text-sm text-secondary" htmlFor="study-window">
            研究窗口
          </label>
          <select
            id="study-window"
            className={inputClass}
            value={windowIndex}
            onChange={(event) => {
              setWindowIndex(Number(event.target.value))
              setPage(0)
            }}
          >
            {windows.map((_, index) => (
              <option value={index} key={index}>
                窗口 {index + 1}
              </option>
            ))}
          </select>
        </div>
        <p className="text-sm text-secondary">{training.length} 个候选 · 按训练期结果选择</p>
      </div>
      <p className="text-sm text-secondary">
        训练区间：{text(window.train_start)} 至 {text(window.train_end)}
      </p>
      {request.mode === 'walk_forward' && (
        <>
          <p className="text-sm text-secondary">
            样本外区间：{text(window.test_start)} 至 {text(window.test_end)}
          </p>
          {result.aggregate_method === 'independent_fold_return_product' ? (
            <p className="border-y border-border py-3 text-sm leading-6">
              各窗口重置账户。样本外收益按独立窗口收益连乘汇总：
              <strong className="font-mono">{decimalLabel(result.oos_compounded_return, true)}</strong>
              ，不代表连续持仓账户的收益。
            </p>
          ) : (
            <ErrorNotice error="报告使用了未知的汇总方式，未展示合并收益。" />
          )}
          <div className="space-y-2">
            <h4 className="text-sm font-medium">本窗口样本外结果</h4>
            <Metrics value={record(selected.test).metrics} />
          </div>
        </>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-medium">训练候选结果</h4>
        {winnerIndex >= 0 && (
          <Button onClick={() => setPage(Math.floor(winnerIndex / 25))}>查看选中候选</Button>
        )}
      </div>
      <div className="relative max-w-full overflow-x-auto rounded-btn border border-border">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">当前窗口的训练候选结果</caption>
          <thead className="bg-base text-secondary">
            <tr>
              {['候选', '收益率', '最大回撤', '成交笔数'].map((label) => (
                <th key={label} scope="col" className="whitespace-nowrap px-2.5 py-1.5 font-medium">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {training.slice(page * 25, (page + 1) * 25).map((trial) => {
              const metrics = record(trial.metrics)
              const id = text(trial.candidate_id, '')
              const winner = id === selected.winner_candidate_id
              const candidate = candidates.find((candidate) => candidate.candidate_id === id)
              const known =
                metrics.metrics_version === '1.0' &&
                metrics.calculation === 'daily_equity_decimal12_half_even'
              return (
                <tr key={id} className="border-t border-border align-top">
                  <th scope="row" className="px-2.5 py-1.5 font-normal">
                    <span className="font-mono">{id.slice(0, 10)}</span>
                    {winner && (
                      <span className="ml-2 whitespace-nowrap text-blue-700 dark:text-blue-400">训练选中</span>
                    )}
                    {candidate && (
                      <details className="mt-2 text-xs text-secondary">
                        <summary className="cursor-pointer py-1">查看参数</summary>
                        <pre className="mt-2 max-w-xs overflow-x-auto whitespace-pre-wrap break-all">
                          {JSON.stringify(candidate, null, 2)}
                        </pre>
                      </details>
                    )}
                  </th>
                  <td className="px-2.5 py-1.5 font-mono">
                    {known ? decimalLabel(metrics.total_return, true) : '未知口径'}
                  </td>
                  <td className="px-2.5 py-1.5 font-mono">
                    {known ? decimalLabel(metrics.maximum_drawdown, true) : '未知口径'}
                  </td>
                  <td className="px-3 py-3 font-mono">
                    {known && typeof metrics.filled_orders === 'number' ? metrics.filled_orders : '未提供'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {training.length > 25 && (
        <div className="flex items-center justify-between gap-3 text-sm">
          <Button disabled={page === 0} onClick={() => setPage(page - 1)}>
            上一页
          </Button>
          <span>
            {page + 1} / {Math.ceil(training.length / 25)}
          </span>
          <Button disabled={(page + 1) * 25 >= training.length} onClick={() => setPage(page + 1)}>
            下一页
          </Button>
        </div>
      )}
    </div>
  )
}

function TheoryScanReport({ summary }: { summary: Record<string, unknown> }) {
  const rows = list(summary.rows).map(record)
  const failures = list(summary.errors).map(record)
  const [page, setPage] = useState(0)
  const [filter, setFilter] = useState('')
  const [structure, setStructure] = useState('all')
  const [direction, setDirection] = useState('all')
  const filtered = rows.filter(r => {
    const overview = record(r.overview)
    const directions = record(r.directions)
    const votes = ['chan','elliott','gann'].map(name => directions[name])
    const directionalMatch = direction === 'all' ||
      (direction === 'unanimous_up' && votes.every(v => v === 1)) ||
      (direction === 'unanimous_down' && votes.every(v => v === -1)) ||
      (direction === 'conflict' && votes.includes(1) && votes.includes(-1))
    return directionalMatch && text(r.symbol,'').includes(filter.trim()) && (structure === 'all' ||
      (structure === 'f1' && typeof overview.f1_count === 'number' && overview.f1_count > 0) ||
      (structure === 'elliott' && typeof overview.elliott_count === 'number' && overview.elliott_count > 0) ||
      (structure === 'both' && typeof overview.f1_count === 'number' && overview.f1_count > 0 &&
        typeof overview.elliott_count === 'number' && overview.elliott_count > 0))
  })
  return <div className="space-y-3">
    <h4 className="font-medium">三理论历史结构研究</h4>
    <p className="text-sm text-secondary">{rows.length} 个分析截面 · {summary.knowledge === 'historical_versions' ? '历史可知版本' : '指定档案时间回溯'} · 快照 {text(summary.snapshot_id)}</p>
    <label className="block text-sm">筛选证券<input className={inputClass} value={filter} onChange={e => { setFilter(e.target.value); setPage(0) }} placeholder="证券代码" /></label>
    <label className="block text-sm">结构筛选<select id="theory-structure-filter" className={inputClass} value={structure} onChange={e => { setStructure(e.target.value); setPage(0) }}><option value="all">全部</option><option value="f1">存在条件完整 F1 走势</option><option value="elliott">存在波浪候选</option><option value="both">两类结构均存在</option></select></label>
    {summary.index_version === 'theory-structures-v1' && <label className="block text-sm">方向筛选<select className={inputClass} value={direction} onChange={e => { setDirection(e.target.value);setPage(0) }}><option value="all">全部</option><option value="unanimous_up">三理论方向一致向上</option><option value="unanimous_down">三理论方向一致向下</option><option value="conflict">方向冲突</option></select></label>}
    <p className="text-sm text-secondary">匹配 {filtered.length} 个截面。结构与方向条件仅作研究筛选。</p>
    <div className="overflow-x-auto"><table className="w-full text-left text-sm">
      <thead><tr>{['证券','截面','周期','最新K线','覆盖状态','结构概览'].map(x => <th key={x} className="px-2 py-2 whitespace-nowrap">{x}</th>)}</tr></thead>
      <tbody>{filtered.slice(page*25,(page+1)*25).map((r,i) => {
        const waveTargets = record(record(r.wave_lifecycle).target_events)
        const touched = waveTargets.target_touched
        const uncertain = waveTargets.same_bar_order_unknown
        return <tr key={text(r.evidence,String(i))} className="border-t border-border">
          {[r.symbol,r.cutoff,periodName(text(r.period)),r.latest_bar,coverageName(text(r.coverage))]
            .map((v,j) => <td key={j} className="px-2 py-2 whitespace-nowrap">{text(v)}</td>)}
          <td className="px-2 py-2">
            <details><summary>查看结构</summary>
              {typeof touched === 'number' && touched > 0 && <p>目标触及 {touched} 项</p>}
              {typeof uncertain === 'number' && uncertain > 0 && <p>目标与失效同根，先后不明 {uncertain} 项</p>}
              <pre className="whitespace-pre-wrap break-all">{JSON.stringify({...record(r.overview),directions:r.directions,wave_lifecycle:r.wave_lifecycle},null,2)}</pre>
            </details>
          </td></tr>
      })}</tbody>
    </table></div>
    {!filtered.length && <p className="text-sm text-secondary">无匹配截面。</p>}
    <div className="flex items-center gap-3"><Button disabled={!page} onClick={() => setPage(page-1)}>上一页</Button><span>{page+1} / {Math.max(1,Math.ceil(filtered.length/25))}</span><Button disabled={(page+1)*25>=filtered.length} onClick={() => setPage(page+1)}>下一页</Button></div>
    {failures.length > 0 && <details className="text-sm">
      <summary>{failures.length} 个失败截面</summary>
      <ul className="max-h-64 overflow-y-auto space-y-1">
        {failures.map((row,i)=><li key={i}>{text(row.symbol)} · {text(row.cutoff)} · {periodName(text(row.period))}：{text(row.error)}</li>)}
      </ul>
    </details>}
    <p className="text-sm text-secondary">结果 ZIP 包含每个截面的完整结构证据及校验摘要；本报告不模拟交易或收益。</p>
  </div>
}

function TheoryFieldPublish({ report }: { report: EngineResearchReport }) {
  const summary = record(report.summary)
  const periods = Array.from(new Set(list(summary.rows).map(r => record(r).period))).filter((v): v is 'day' | 'week' | 'month' => v === 'day' || v === 'week' || v === 'month')
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>(periods[0] ?? 'day')
  const [theory, setTheory] = useState<'chan' | 'elliott' | 'gann'>('chan')
  const assets = Array.from(new Set(list(summary.rows).map(r => record(r).asset))).filter((v): v is 'stock' | 'etf' => v === 'stock' || v === 'etf')
  const [asset, setAsset] = useState<'stock' | 'etf'>(assets[0] ?? 'stock')
  const publish = useMutation({ mutationFn: () => api.publishTheoryField(report.plan_id, report.node_id.replace(/\.report$/, ''), { period, theory, asset }) })
  if (summary.knowledge !== 'historical_versions') return <p className="text-sm text-secondary">回溯重建结果只用于观察研究，历史策略字段需要历史可知版本。</p>
  if (summary.strategy_evidence_version !== 'theory-point-in-time-v3') return <p className="text-sm text-secondary">此报告使用旧版时点规则，重新运行研究后才能发布策略字段；原报告仍可查看和导出。</p>
  if (!list(summary.rows).some(r => record(r).strategy_evidence_eligible === true)) return <p className="text-sm text-secondary">本报告没有已核验策略截面，可重新准备证据并运行研究；原报告仍可查看和导出。</p>
  if (!assets.length) return <p className="text-sm text-secondary">指数仅用于研究筛选。</p>
  return <section className="space-y-3 border-t border-border pt-3">
    <h4 className="font-medium">发布策略研究字段</h4>
    <p className="text-sm text-secondary">方向假设：1 向上，-1 向下，无证据为空。截面 15:35 可知，有效期至下一交易日结束；策略须自行定义条件与下一交易时段执行规则。</p>
    <div className="grid gap-2 sm:grid-cols-3">
      <label className="text-sm">周期<select className={inputClass} value={period} disabled={publish.isPending} onChange={e => {setPeriod(e.target.value as typeof period);publish.reset()}}>{periods.map(p => <option key={p} value={p}>{({day:'日线',week:'周线',month:'月线'})[p]}</option>)}</select></label>
      <label className="text-sm">理论<select className={inputClass} value={theory} disabled={publish.isPending} onChange={e => {setTheory(e.target.value as typeof theory);publish.reset()}}><option value="chan">缠论</option><option value="elliott" disabled>波浪（仅研究）</option><option value="gann" disabled>江恩（仅研究）</option></select></label>
      <label className="text-sm">资产<select className={inputClass} value={asset} disabled={publish.isPending} onChange={e => {setAsset(e.target.value as typeof asset);publish.reset()}}>{assets.map(a => <option key={a} value={a}>{a === 'stock' ? '股票' : 'ETF'}</option>)}</select></label>
    </div>
    <Button disabled={publish.isPending || !periods.length} onClick={() => publish.mutate()}>{publish.isPending ? '正在校验并发布' : '发布到数据引擎'}</Button>
    {publish.error && <ErrorNotice error={publish.error}/>}
    {publish.data && <div className="space-y-2 text-sm"><p>已发布 {publish.data.observations} 个截面，其中 {publish.data.non_null} 个有可用于策略研究的方向。{publish.data.withheld} 个因历史证据不足留空
      {!!publish.data.observation_only_withheld && `，${publish.data.observation_only_withheld} 个观察方向未发布为策略信号`}。</p>
      <p>将固定数据版本放入 prepare.versions，字段引用和执行配置放入 prepare.run，公式字段放入策略定义。不会修改现有策略。</p>
      <pre className="whitespace-pre-wrap break-all">{JSON.stringify({versions:[publish.data.dataset],extension_fields:[publish.data.field_reference],formula_operand:publish.data.formula_operand,execution:{timeframe:"1d",signal_at:"bar_close",fill_at:publish.data.execution_policy.fill_at,decision_delay_seconds:publish.data.execution_policy.minimum_delay_seconds}},null,2)}</pre></div>}
  </section>
}

export function Report({ report }: { report: EngineResearchReport }) {
  const nodeId = report.node_id.replace(/\.report$/, '')
  const download = useMutation({
    mutationFn: async () => {
      const file = await api.engineJobResultZip(report.plan_id, nodeId)
      downloadFile(file, `tivelo-result-${report.execution.identity}.zip`)
    },
  })
  const summary = record(report.summary)
  const semantics = record(summary.semantics)
  const execution = record(semantics.execution)
  const prices = record(semantics.price_view)
  const account =
    semantics.accounting_model === 'event_ledger'
      ? '事件账本'
      : semantics.accounting_model === 'legacy_adjusted_curve'
        ? '旧版复权曲线'
        : '未知账户模型'
  return (
    <section aria-labelledby="research-report-title" className="space-y-3 border-t border-border pt-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="research-report-title" className="min-w-0 break-all text-lg font-semibold">
          研究报告 · {nodeId}
        </h3>
        <div className="flex flex-wrap gap-2">
          <Button variant="quiet" onClick={() => downloadReport(report)}>
            <Download aria-hidden="true" className="h-4 w-4" />
            导出报告 JSON
          </Button>
          <Button
            aria-busy={download.isPending}
            disabled={download.isPending}
            onClick={() => download.mutate()}
          >
            <Download aria-hidden="true" className="h-4 w-4" />
            {download.isPending ? '正在校验并打包' : '导出结果 ZIP'}
          </Button>
        </div>
      </div>
      {download.error && <ErrorNotice error={download.error} />}
      {report.format !== 'tsp-engine-report' || report.version !== '1.0' ? (
        <ErrorNotice error="报告版本不受当前页面支持，请导出原始报告。" />
      ) : report.execution.kind === 'theory_scan' && summary.kind === 'theory_scan' ? (
        <><TheoryScanReport key={`scan-${report.execution.identity}`} summary={summary} /><TheoryFieldPublish key={`publish-${report.execution.identity}`} report={report} /></>
      ) : (
        <>
          <dl className="grid gap-x-5 gap-y-1.5 border-y border-border py-2.5 text-sm sm:grid-cols-2">
            {[
              ['回测区间', `${text(semantics.start)} 至 ${text(semantics.end)}`],
              ['价格口径', priceLabel(prices.mode, prices.provider_id)],
              ['账户模型', account],
              [
                '成交时刻',
                execution.fill_at === 'next_open'
                  ? '下一交易时段开盘'
                  : execution.fill_at === 'legacy_same_close'
                    ? '旧版同日收盘'
                    : execution.fill_at === 'witnessed_trade'
                      ? '按逐笔报告确认'
                      : '未提供',
              ],
              [
                '信息要求',
                semantics.knowledge_requirement === 'historical_versions'
                  ? '按历史可知版本'
                  : semantics.knowledge_requirement === 'latest_reconstruction'
                    ? '按最新资料重建'
                    : '未提供',
              ],
              [
                '期末处理',
                execution.end_policy === 'mark_to_market'
                  ? '按市场价格估值'
                  : execution.end_policy === 'attempt_liquidation'
                    ? '尝试按规则平仓'
                    : '未提供',
              ],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-secondary">{label}</dt>
                <dd className="mt-1 break-words">{value}</dd>
              </div>
            ))}
          </dl>
          {summary.metrics ? (
            <Metrics value={summary.metrics} />
          ) : (
            <Study key={report.plan_id + report.node_id} summary={summary} />
          )}
          {list(summary.diagnostics).length > 0 && (
            <div className="space-y-2 text-sm">
              <h4 className="font-medium">运行诊断</h4>
              <ul className="list-inside list-disc space-y-1 text-secondary">
                {list(summary.diagnostics).map((item, index) => (
                  <li key={index} className="break-words">
                    {text(item)}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <details className="border-t border-border pt-3 text-sm">
            <summary className="cursor-pointer py-2 text-secondary focus-visible:outline-accent">
              查看锁定输入与规则
            </summary>
            <dl className="mt-3 space-y-3">
              {[
                ['快照', semantics.snapshot_id],
                ['运行锁', semantics.lock_id],
                ['市场规则', record(semantics.market_profile).definition_id],
                ['策略', record(semantics.strategy).definition_id],
                ['价格锚点', prices.anchor_at],
              ].map(([label, value]) => (
                <div key={String(label)}>
                  <dt className="text-secondary">{String(label)}</dt>
                  <dd className="mt-1 break-all font-mono text-xs">{text(value)}</dd>
                </div>
              ))}
            </dl>
          </details>
        </>
      )}
    </section>
  )
}

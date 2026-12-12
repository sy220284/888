import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useMutation,useQuery,useQueryClient } from '@tanstack/react-query'
import { Modal } from '@/components/Modal'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { DatePicker } from '@/components/DatePicker'
import { StockDataTable } from '@/components/stock-table/StockDataTable'
import { useTableSort } from '@/components/stock-table/useTableSort'
import type { ColumnConfig } from '@/lib/list-columns'
import { ThreeTheories, type TheoryScreenPreview } from '@/components/stock-analysis/ThreeTheories'

type Period = 'day'|'week'|'month'
type Basis = 'raw'|'qfq'|'hfq'
type Standard = '81'|'106'|'2007-09-18'
// 方向矩阵用色块呈现：箭头+文字双编码，颜色不冒充价格涨跌（红绿只用于价格方向）。
const DirBlock=({value}:{value:number|null})=>value===1
  ?<span className="inline-block rounded bg-sky-400/15 px-1.5 py-0.5 font-medium text-sky-300">↑ 向上</span>
  :value===-1
    ?<span className="inline-block rounded bg-zinc-400/15 px-1.5 py-0.5 font-medium text-zinc-300">↓ 向下</span>
    :<span className="text-muted">— 不足</span>
type EvidenceRow = Awaited<ReturnType<typeof api.theoryScreenResult>>['rows'][number]
type ResultRow = { symbol: string; evidence?: EvidenceRow; error?: string }
const SCREEN_COLUMNS: ColumnConfig[] = [
  ['symbol', '证券'], ['chan', '缠论'], ['elliott', '波浪'], ['gann', '江恩'],
  ['f1_count', 'F1'], ['elliott_count', '浪形'], ['latest_bar', '最后收盘'], ['coverage', '覆盖'],
].map(([id, label]) => ({ id, label, source: { type: 'builtin', key: id }, visible: true }))
const sortValue = (row: ResultRow, col: ColumnConfig) => col.id === 'symbol'
  ? row.symbol : row.evidence?.[col.id as keyof EvidenceRow]

export function TheoryScreenPanel({asset,asOf,maxDate,active}: {
  asset: 'stock' | 'etf'; asOf: string; maxDate?: string; active: boolean
}) {
  const [period,setPeriod]=useState<Period>('day')
  const [basis,setBasis]=useState<Basis>('qfq')
  const [standard,setStandard]=useState<Standard>('81')
  const [pool,setPool]=useState('')
  const [chosenDay,setDay]=useState<string|null>(null)
  const day=chosenDay??(maxDate && asOf===maxDate ? "" : asOf)
  const [filter,setFilter]=useState('all')
  const [search,setSearch]=useState('')
  const {sort,toggle,sortRows}=useTableSort<ResultRow>(sortValue)
  const lookupKey=JSON.stringify([asset,day,period,basis,standard,pool])
  const [submitted,setTask]=useState<{task_id:string;as_of:string;total:number;key:string}|null>(null)
  const task=submitted?.key===lookupKey?submitted:null
  const [preview,setPreview]=useState<(TheoryScreenPreview & { symbol:string; key:string })|null>(null)
  const published=useQuery({
    queryKey:QK.theoryScreenPublished(lookupKey),
    queryFn:()=>api.theoryScreenPublished({asset_type:asset,as_of:day||undefined,period,price_basis:basis,bi_standard:standard}),
    enabled:active&&!pool.trim(),
    refetchOnWindowFocus:true,
  })
  const launch=useMutation({mutationFn:async()=>({
    ...await api.startTheoryScreen({asset_type:asset,as_of:day||undefined,period,price_basis:basis,bi_standard:standard,symbols:pool.trim()?Array.from(new Set(pool.trim().toUpperCase().split(/[\s,，]+/))):undefined}),
    key:lookupKey,
  }),onSuccess:value=>{setTask(value);cancel.reset()}})
  const query=useQuery({queryKey:QK.theoryScreen(task?.task_id ?? ''),queryFn:()=>api.theoryScreenResult(task!.task_id),enabled:!!task && active,refetchInterval:q=>q.state.data?.done||q.state.error?false:1500})
  const cancel=useMutation({mutationFn:()=>api.cancelTheoryScreen(task!.task_id)})
  const taskResult=query.data?.done?query.data:null
  const client=useQueryClient()
  const completedId=taskResult?.task_id
  useEffect(()=>{
    if (!completedId || pool.trim()) return
    for (const queryKey of [QK.theoryScreenPublished(lookupKey), QK.todayResearch, QK.forwardLedger]) {
      void client.invalidateQueries({queryKey})
    }
  },[client,completedId,lookupKey,pool])
  const saved=pool.trim()?null:published.data
  const showsTask=!!taskResult && (!saved || (!!taskResult.rows.length &&
    (taskResult.as_of ?? '') > (saved.as_of ?? '')))
  const shownSnapshot=showsTask?null:saved
  const data=showsTask?taskResult:saved
  const running=launch.isPending||!!task&&!query.data?.done&&!query.error
  const normalizedSearch=search.trim().toUpperCase()
  const rows=useMemo(()=>sortRows((data?.rows??[]).filter(r=>{
    const v=[r.chan,r.elliott,r.gann]
    return r.symbol.includes(normalizedSearch)&&(filter==='all'||filter==='up'&&v.every(x=>x===1)
      ||filter==='down'&&v.every(x=>x===-1)
      ||filter==='confirmed'&&Object.values(r.signal_evidence??{}).some(x=>x?.grade==='confirmed_movement')||filter==='conflict'&&v.includes(1)&&v.includes(-1)
      ||filter==='insufficient'&&v.includes(null)
      ||filter==='chan'&&r.chan===1||filter==='elliott'&&r.elliott===1||filter==='gann'&&r.gann===1)
  }).map(evidence=>({symbol:evidence.symbol,evidence})),SCREEN_COLUMNS),[data?.rows,filter,normalizedSearch,sortRows])
  const failures=Object.entries(data?.errors??{}).filter(([symbol])=>symbol.includes(normalizedSearch))
  const tableRows: ResultRow[]=[...rows,...failures.map(([symbol,error])=>({symbol,error}))]
  const done=query.data?.processed??0
  const open = (symbol: string, theory?: 'chan' | 'elliott' | 'gann') => {
    if (!data?.settings || !data.as_of) return
    const settings = data.settings
    setPreview({symbol,key:lookupKey,taskId:data.task_id,
      theory:theory??(filter==='elliott'||filter==='gann'?filter:'chan'),
      options:{period:settings.period,price_basis:settings.price_basis,bi_standard:settings.bi_standard,as_of:data.as_of}})
  }
  const renderCell=(row: ResultRow,col: ColumnConfig) => {
    const r=row.evidence
    let value: ReactNode='—'
    if (col.id === 'symbol') value=r
      ? <button type="button" className="text-accent disabled:text-muted" disabled={!data?.settings||shownSnapshot?.snapshot_state==='source_changed'}
          onClick={()=>open(r.symbol)} aria-label={r.symbol}>{r.symbol}</button>
      : <span>{row.symbol}</span>
    else if (col.id === 'coverage') value=row.error ? `计算失败：${row.error}` : r ? <>
      {r.coverage==='checked'?'已核验':r.coverage==='unverified'?'待核验':'缺档截断'}
      {r.calendar_prefix_unverified?' / 早期日历待核':''}
      {r.quarantined_closed_day_count ? ` / 已隔离 ${r.quarantined_closed_day_count} 根休市日 K` : ''}
    </> : '—'
    else if (r && (col.id==='chan'||col.id==='elliott'||col.id==='gann')) {
      const theory=col.id
      const evidence=r.signal_evidence?.[theory]
      const quote=(p: number) => p.toLocaleString('zh-CN', {maximumFractionDigits:4})
      const target=evidence?.targets?.[0]
      const stop=theory==='gann'?null:evidence?.invalidation
      value=<><DirBlock value={r[theory]}/>
        {evidence&&<button type="button" className="ml-1 text-xs text-accent disabled:text-muted"
          aria-label={r.symbol+' '+({chan:'缠论',elliott:'波浪',gann:'江恩'}[theory])+'观察详情'}
          disabled={!data?.settings||shownSnapshot?.snapshot_state==='source_changed'}
          onClick={()=>open(r.symbol,theory)}>{evidence.grade==='confirmed_movement'?'结构':'观察'}</button>}
        {theory!=='gann'&&(target!=null||stop!=null)&&<p className="mt-1 text-xs text-muted">
          {target!=null&&'目标 '+quote(target)}{target!=null&&stop!=null&&' · '}{stop!=null&&'失效 '+quote(stop)}
        </p>}</>
    }
    else if (r) value=r[col.id as 'f1_count'|'elliott_count'|'latest_bar'] ?? '—'
    return <td className={`px-3 py-2 ${col.id==='coverage'?'break-words':'whitespace-nowrap'}`}>{value}</td>
  }
  return <section hidden={!active} aria-label="三理论选股" className="min-w-0 space-y-4 p-4 sm:px-8">
      <h2 className="text-base font-semibold">三理论选股</h2>
      <p className="text-xs text-muted">使用本地已收盘行情，全市场范围为该日有原始记录的证券。方向是结构假设，空值表示证据不足。价位与图表使用同一收盘截面，点「观察」直达对应理论。</p>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-sm">
        <div className="space-y-1" role="group" aria-label="截面日期">
          <span>截面日期</span>
          {running ? <p>{day || '最近收盘'}</p> : <div className="flex flex-wrap items-center gap-1">
            <DatePicker value={day} onChange={setDay} max={maxDate} placeholder="最近收盘" align="left"/>
            {day && <button type="button" className="text-xs text-accent" onClick={()=>setDay('')}>用最近收盘</button>}
          </div>}
        </div>
        <label>周期<select value={period} disabled={running} onChange={e=>setPeriod(e.target.value as Period)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="day">日线</option><option value="week">周线</option><option value="month">月线</option></select></label>
        <label>复权<select value={basis} disabled={running} onChange={e=>setBasis(e.target.value as Basis)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="qfq">前复权</option><option value="raw">不复权</option><option value="hfq">后复权</option></select></label>
        <label>成笔标准<select value={standard} disabled={running} onChange={e=>setStandard(e.target.value as Standard)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="81">81课</option><option value="106">106课</option><option value="2007-09-18">新笔</option></select></label>
      </div>
      <label className="block text-sm">证券池（留空扫描全市场）<input value={pool} disabled={running} onChange={e=>setPool(e.target.value)} placeholder="600000.SH, 000001.SZ" className="w-full border border-border rounded-btn bg-surface p-2"/></label>
      <button disabled={running} onClick={()=>launch.mutate()} className="px-3 py-2 bg-accent text-white rounded-btn text-sm disabled:opacity-50">{running?'计算中':'开始筛选'}</button>
      {task&&running&&<button disabled={cancel.isPending||cancel.isSuccess} onClick={()=>cancel.mutate()} className="ml-2 px-3 py-2 rounded-btn border border-border text-sm">{cancel.isSuccess?'取消请求已提交':'取消扫描'}</button>}
      {task&&<div className="text-sm space-y-1"><p>{task.as_of} · 已处理 {done}/{task.total} · {query.data?.complete?'完成':query.data?.done?query.data.error?'失败':'部分完成':done===task.total?'核验行情版本':'计算中'}</p><progress className="w-full" max={task.total} value={done}/></div>}
      {shownSnapshot && taskResult?.complete && taskResult.as_of===shownSnapshot.as_of &&
        taskResult.source_version!==shownSnapshot.source_version &&
        <p role="status" className="text-xs text-warning">本次任务与发布快照的来源版本不同，以下显示发布快照。</p>}
      {shownSnapshot&&<p role="status" className="text-xs text-muted">
        已核验快照：{shownSnapshot.as_of}{shownSnapshot.snapshot_state==='previous'?'（新收盘结果尚未发布）':
          shownSnapshot.snapshot_state==='source_changed'?'（源数据已更新，等待重新核验）':''}
      </p>}
      {data?.universe && <div className="text-xs text-muted">
        {data.universe.listed == null ? '覆盖当日有行情的证券，缺少该日独立证券清单，无法核对整只缺档。'
          : <>已核对证券清单 {data.universe.listed} 项，确认无交易 {data.universe.nontrading.length} 项。</>}
        {!!data.universe.nontrading.length && <details><summary>查看已确认无交易的证券</summary>{data.universe.nontrading.join('、')}</details>}
      </div>}
      {published.error&&<p role="alert" className="text-xs text-warning">收盘快照读取失败：{String(published.error)}</p>}
      {(launch.error||query.error||cancel.error||query.data?.error)&&<p role="alert" className="text-sm text-red-500">{String(launch.error||query.error||cancel.error||query.data?.error)}</p>}
      {taskResult && !showsTask && !taskResult.complete && <details className="text-xs">
        <summary>本次未发布，仍显示已核验快照（成功 {taskResult.rows.length} 项，缺行情 {taskResult.absent.length} 项）</summary>
        <p>成功证券：{taskResult.rows.map(row=>row.symbol).join('、')}</p>
        {!!taskResult.absent.length && <p>无当日行情：{taskResult.absent.join('、')}</p>}
      </details>}
      {taskResult && !showsTask && Object.keys(taskResult.errors).length>0 &&
        <details className="text-xs"><summary>本次失败证券</summary>{Object.entries(taskResult.errors).map(([symbol,error])=>
          <p key={symbol}>{symbol}：{error}</p>)}</details>}
      {data&&(data.rows.length>0||Object.keys(data.errors).length>0||data.absent.length>0)&&<>
        {!data.complete&&!data.error&&<p role="status" className="text-xs text-muted">本次仅有部分证券完成，成功行可查看；未替换全市场收盘快照，可重新筛选。</p>}
        <div className="flex flex-wrap items-center gap-2 text-sm"><select aria-label="筛选条件" value={filter} onChange={e=>setFilter(e.target.value)} className="border border-border rounded-btn bg-surface p-2"><option value="confirmed">仅含已确认结构</option><option value="up">三理论观察方向一致向上</option><option value="down">三理论观察方向一致向下</option><option value="conflict">方向冲突</option><option value="chan">缠论向上</option><option value="elliott">波浪向上</option><option value="gann">江恩向上</option><option value="insufficient">证据不足</option><option value="all">全部证据</option></select><input aria-label="搜索证券" value={search} onChange={e=>setSearch(e.target.value)} placeholder="搜索代码" className="border border-border rounded-btn bg-surface p-2"/><span className="text-muted">{rows.length} 项 · {Object.keys(data.errors).length} 项数据错误 · {data.absent.length} 项无当日行情</span></div>
        {tableRows.length ? <StockDataTable columns={SCREEN_COLUMNS} rows={tableRows} minWidth={730}
          sort={sort} onSortToggle={toggle} renderCell={renderCell}
          rowClassName={(row:ResultRow)=>`border-t border-border ${row.error?'text-warning':'hover:bg-elevated/50'}`}/>
          : <p className="text-sm text-muted">当前已返回结果中没有符合条件的证券。</p>}
        {data.absent.length>0&&<details className="text-xs"><summary>查看无当日行情的证券</summary><p>无当日行情：{data.absent.join('、')}</p></details>}
      </>}
      {active && preview?.key===lookupKey && preview && <Modal onClose={()=>setPreview(null)} ariaLabel={`${preview.symbol} 历史截面`}
        panelClassName="w-[94vw] max-w-5xl max-h-[90vh] overflow-y-auto bg-surface border border-border rounded-card shadow-xl">
        <div className="space-y-3 p-3">
          <div className="flex items-center justify-between gap-2">
            <button type="button" onClick={()=>setPreview(null)}>返回筛选结果</button>
            <span>{preview.symbol}</span>
          </div>
          <ThreeTheories key={preview.symbol+preview.taskId} symbol={preview.symbol} screenPreview={{
            taskId:preview.taskId, theory:preview.theory, options:preview.options,
          }}/>
        </div>
      </Modal>}
    </section>
}

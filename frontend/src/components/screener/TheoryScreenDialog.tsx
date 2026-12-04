import { useLayoutEffect, useRef, useState } from 'react'
import { useMutation,useQuery } from '@tanstack/react-query'
import { Modal } from '@/components/Modal'
import { api } from '@/lib/api'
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
export function TheoryScreenDialog({asset,asOf,onClose}:{asset:'stock'|'etf';asOf:string;onClose:()=>void}) {
  const [period,setPeriod]=useState<Period>('day')
  const [basis,setBasis]=useState<Basis>('qfq')
  const [standard,setStandard]=useState<Standard>('81')
  const [pool,setPool]=useState('')
  const [day,setDay]=useState(asOf)
  const [filter,setFilter]=useState('up')
  const [search,setSearch]=useState('')
  const [page,setPage]=useState(0)
  const [task,setTask]=useState<{task_id:string;as_of:string;total:number}|null>(null)
  const [preview,setPreview]=useState<(TheoryScreenPreview & { symbol:string })|null>(null)
  const content=useRef<HTMLDivElement>(null)
  const scroll=useRef(0)
  useLayoutEffect(()=>{
    const panel=content.current?.parentElement
    if (panel) panel.scrollTop=preview?0:scroll.current
  },[preview])
  const launch=useMutation({mutationFn:()=>api.startTheoryScreen({asset_type:asset,as_of:day||undefined,period,price_basis:basis,bi_standard:standard,symbols:pool.trim()?Array.from(new Set(pool.trim().toUpperCase().split(/[\s,，]+/))):undefined}),onSuccess:value=>{setTask(value);setPage(0);cancel.reset()}})
  const query=useQuery({queryKey:['theory-screen',task?.task_id],queryFn:()=>api.theoryScreenResult(task!.task_id),enabled:!!task,refetchInterval:q=>q.state.data?.done||q.state.error?false:1500})
  const cancel=useMutation({mutationFn:()=>api.cancelTheoryScreen(task!.task_id)})
  const data=query.data
  const running=launch.isPending||!!task&&!data?.done&&!query.error
  const rows=(data?.rows??[]).filter(r=>{
    const v=[r.chan,r.elliott,r.gann]
    return r.symbol.includes(search.trim().toUpperCase())&&(filter==='all'||filter==='up'&&v.every(x=>x===1)||filter==='down'&&v.every(x=>x===-1)||filter==='conflict'&&v.includes(1)&&v.includes(-1)||filter==='chan'&&r.chan===1||filter==='elliott'&&r.elliott===1||filter==='gann'&&r.gann===1)
  })
  const done=data?.processed??((data?.rows.length??0)+Object.keys(data?.errors??{}).length+(data?.absent.length??0))
  const open = (symbol: string) => {
    if (!data?.settings || !data.as_of) return
    const settings = data.settings
    scroll.current = content.current?.parentElement?.scrollTop ?? 0
    setPreview({symbol,taskId:data.task_id,
      theory:filter==='elliott'||filter==='gann'?filter:'chan',
      options:{period:settings.period,price_basis:settings.price_basis,bi_standard:settings.bi_standard,as_of:data.as_of}})
  }
  return <Modal onClose={preview ? ()=>setPreview(null) : onClose} ariaLabel="三理论选股" panelClassName="w-[94vw] max-w-4xl max-h-[90vh] overflow-y-auto bg-surface border border-border rounded-card shadow-xl">
    <div ref={content} className="p-4 space-y-4">
      {preview ? <>
        <div className="flex items-center justify-between gap-2">
          <button type="button" onClick={()=>setPreview(null)}>返回筛选结果</button>
          <span>{preview.symbol}</span>
        </div>
        <ThreeTheories key={preview.symbol+preview.taskId} symbol={preview.symbol} screenPreview={preview}/>
      </> : <>
      <div className="flex items-center justify-between"><h2 className="text-base font-semibold">三理论选股</h2><button onClick={onClose} className="text-sm text-muted">关闭</button></div>
      <p className="text-xs text-muted">使用本地已收盘行情，全市场范围为该日有原始记录的证券。方向是结构假设，空值表示证据不足。盘中报价不会改变已确认结构。</p>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-sm">
        <label>截面日期（留空取最近收盘）<input type="date" value={day} disabled={running} onChange={e=>setDay(e.target.value)} className="w-full border border-border rounded-btn bg-surface p-2"/></label>
        <label>周期<select value={period} disabled={running} onChange={e=>setPeriod(e.target.value as Period)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="day">日线</option><option value="week">周线</option><option value="month">月线</option></select></label>
        <label>复权<select value={basis} disabled={running} onChange={e=>setBasis(e.target.value as Basis)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="qfq">前复权</option><option value="raw">不复权</option><option value="hfq">后复权</option></select></label>
        <label>成笔标准<select value={standard} disabled={running} onChange={e=>setStandard(e.target.value as Standard)} className="w-full border border-border rounded-btn bg-surface p-2"><option value="81">81课</option><option value="106">106课</option><option value="2007-09-18">新笔</option></select></label>
      </div>
      <label className="block text-sm">证券池（留空扫描全市场）<input value={pool} disabled={running} onChange={e=>setPool(e.target.value)} placeholder="600000.SH, 000001.SZ" className="w-full border border-border rounded-btn bg-surface p-2"/></label>
      <button disabled={running} onClick={()=>launch.mutate()} className="px-3 py-2 bg-accent text-white rounded-btn text-sm disabled:opacity-50">{running?'计算中':'开始筛选'}</button>
      {task&&running&&<button disabled={cancel.isPending||cancel.isSuccess} onClick={()=>cancel.mutate()} className="ml-2 px-3 py-2 rounded-btn border border-border text-sm">{cancel.isSuccess?'取消请求已提交':'取消扫描'}</button>}
      {task&&<div className="text-sm space-y-1"><p>{task.as_of} · 已处理 {done}/{task.total} · {data?.complete?'完成':data?.done?'失败':done===task.total?'核验行情版本':'计算中'}</p><progress className="w-full" max={task.total} value={done}/></div>}
      {(launch.error||query.error||cancel.error||data?.error)&&<p role="alert" className="text-sm text-red-500">{String(launch.error||query.error||cancel.error||data?.error)}</p>}
      {data&&(data.rows.length>0||Object.keys(data.errors).length>0)&&<>
        {!data.complete&&<p role="status" className="text-xs text-muted">扫描{data.done?'已结束':'进行中'}，已完成的结果先行展示；失败标的在表内行内标原因，不整单作废。</p>}
        <div className="flex flex-wrap items-center gap-2 text-sm"><select aria-label="筛选条件" value={filter} onChange={e=>{setFilter(e.target.value);setPage(0)}} className="border border-border rounded-btn bg-surface p-2"><option value="up">三理论一致向上</option><option value="down">三理论一致向下</option><option value="conflict">方向冲突</option><option value="chan">缠论向上</option><option value="elliott">波浪向上</option><option value="gann">江恩向上</option><option value="all">全部证据</option></select><input aria-label="搜索证券" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}} placeholder="搜索代码" className="border border-border rounded-btn bg-surface p-2"/><span className="text-muted">{rows.length} 项 · {Object.keys(data.errors).length} 项数据错误 · {data.absent.length} 项无当日行情</span></div>
        <div className="overflow-x-auto"><table className="w-full text-xs whitespace-nowrap"><thead><tr>{['证券','缠论','波浪','江恩','F1','浪形','最后收盘','覆盖'].map(s=><th key={s} className="text-left p-2">{s}</th>)}</tr></thead><tbody>{rows.slice(page*50,page*50+50).map(r=><tr key={r.symbol} className="border-t border-border"><td className="p-2"><button className="text-accent" disabled={!data.settings} onClick={()=>open(r.symbol)}>{r.symbol}</button></td><td><DirBlock value={r.chan}/></td><td><DirBlock value={r.elliott}/></td><td><DirBlock value={r.gann}/></td><td>{r.f1_count}</td><td>{r.elliott_count}</td><td>{r.latest_bar||'—'}</td><td>{r.coverage==='checked'?'已核验':r.coverage==='unverified'?'待核验':'缺档截断'}{r.calendar_prefix_unverified?' / 早期日历待核':''}{r.quarantined_closed_day_count ? ` / 已隔离 ${r.quarantined_closed_day_count} 根休市日 K` : ''}</td></tr>)}{Object.entries(data.errors).map(([s,e])=><tr key={`err-${s}`} className="border-t border-border text-warning"><td className="p-2">{s}</td><td colSpan={7} className="p-2 whitespace-normal">计算失败：{e}</td></tr>)}</tbody></table></div>
        {!rows.length&&<p className="text-sm text-muted">当前已返回结果中没有符合条件的证券。</p>}
        <div className="flex items-center gap-3 text-sm"><button disabled={page===0} onClick={()=>setPage(p=>p-1)}>上一页</button><span>{page+1}/{Math.max(1,Math.ceil(rows.length/50))}</span><button disabled={(page+1)*50>=rows.length} onClick={()=>setPage(p=>p+1)}>下一页</button></div>
        {data.absent.length>0&&<details className="text-xs"><summary>查看无当日行情的证券</summary><p>无当日行情：{data.absent.join('、')}</p></details>}
      </>}
      </>}
    </div>
  </Modal>
}

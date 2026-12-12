// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import type { TheoryScreenPreview } from '../stock-analysis/ThreeTheories'
import { TheoryScreenPanel } from './TheoryScreenPanel'

const {start, result, inspect, published} = vi.hoisted(()=>({start:vi.fn(),result:vi.fn(),inspect:vi.fn(),published:vi.fn().mockResolvedValue(null)}))
vi.mock('@/lib/api',()=>({api:{startTheoryScreen:start,theoryScreenResult:result,theoryScreenPublished:published,cancelTheoryScreen:vi.fn()}}))
vi.mock('../stock-analysis/ThreeTheories',()=>({ThreeTheories:({symbol,screenPreview}:{symbol:string;screenPreview:TheoryScreenPreview})=>{
  inspect(symbol,screenPreview)
  return <div>扫描截面预览</div>
}}))

it('opens the published screen coordinate and restores the existing results without rescanning',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  start.mockResolvedValue({task_id:'scan1',as_of:'2025-01-06',total:1})
  result.mockResolvedValue({complete:true,done:true,task_id:'scan1',as_of:'2025-01-06',total:1,processed:1,
    settings:{asset_type:'stock',period:'week',price_basis:'hfq',bi_standard:'106'},
    errors:{},absent:[],rows:[{symbol:'600000.SH',chan:1,elliott:1,gann:1,coverage:'checked',
      signal_evidence:{elliott:{grade:'observation_only',targets:[21],invalidation:19.6}}}]})
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  const click=(label:string)=>[...document.querySelectorAll('button')].find(b=>b.textContent===label)!.click()
  try {
    await act(async()=>root.render(<QueryClientProvider client={client}><TheoryScreenPanel asset="stock" asOf="2025-01-06" active/></QueryClientProvider>))
    await act(async()=>click('开始筛选'))
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('600000.SH')})
    expect(host.textContent).toContain('目标 21 · 失效 19.6')
    await act(async()=>host.querySelector<HTMLButtonElement>('[aria-label="600000.SH 波浪观察详情"]')!.click())
    expect(inspect).toHaveBeenLastCalledWith('600000.SH',{taskId:'scan1',theory:'elliott',
      options:{period:'week',as_of:'2025-01-06',price_basis:'hfq',bi_standard:'106'}})
    await act(async()=>click('返回筛选结果'))
    await act(async()=>click('600000.SH'))
    expect(inspect).toHaveBeenLastCalledWith('600000.SH',{taskId:'scan1',theory:'chan',
      options:{period:'week',as_of:'2025-01-06',price_basis:'hfq',bi_standard:'106'}})
    await act(async()=>click('返回筛选结果'))
    expect(host.textContent).toContain('600000.SH')
    expect(start).toHaveBeenCalledTimes(1)
  } finally {
    await act(async()=>root.unmount())
    client.clear()
    host.remove()
  }
})

it('reads an earlier verified close without submitting a scan',async()=>{
  start.mockClear()
  published.mockResolvedValueOnce({
    complete:true,done:true,task_id:'snapshot',as_of:'2025-01-06',total:1,processed:1,
    settings:{asset_type:'stock',period:'day',price_basis:'qfq',bi_standard:'81'},
    snapshot_state:'previous',requested_as_of:'2025-01-07',
    errors:{},absent:[],rows:[{symbol:'600000.SH',chan:1,elliott:1,gann:1,coverage:'checked'}]
  })
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  try {
    await act(async()=>root.render(<QueryClientProvider client={client}>
      <TheoryScreenPanel asset="stock" asOf="" active/>
    </QueryClientProvider>))
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('已核验快照：2025-01-06')})
    expect(host.textContent).toContain('新收盘结果尚未发布')
    expect(host.textContent).toContain('600000.SH')
    expect(start).not.toHaveBeenCalled()
  } finally {
    await act(async()=>root.unmount())
    client.clear()
    host.remove()
  }
})

it('uses a single historical date for snapshot lookup, scan, and visible task',async()=>{
  published.mockReset().mockResolvedValue(null)
  start.mockReset().mockResolvedValue({task_id:'historical-task',as_of:'2025-01-03',total:1})
  result.mockReset().mockResolvedValue({done:true,complete:true,task_id:'historical-task',as_of:'2025-01-03',total:1,
    processed:1,settings:{asset_type:'stock',period:'day',price_basis:'qfq',bi_standard:'81'},
    errors:{},absent:[],rows:[{symbol:'600001.SH',chan:1,elliott:null,gann:null}]})
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  const render=(asOf:string)=>act(async()=>root.render(<QueryClientProvider client={client}>
    <TheoryScreenPanel asset="stock" asOf={asOf} active/>
  </QueryClientProvider>))
  try {
    await render('2025-01-03')
    expect(published).toHaveBeenLastCalledWith(expect.objectContaining({as_of:'2025-01-03'}))
    await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='开始筛选')!.click())
    expect(start).toHaveBeenLastCalledWith(expect.objectContaining({as_of:'2025-01-03'}))
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('600001.SH')})
    await render('2025-01-06')
    expect(published).toHaveBeenLastCalledWith(expect.objectContaining({as_of:'2025-01-06'}))
    expect(host.textContent).not.toContain('600001.SH')
  } finally {
    await act(async()=>root.unmount())
    client.clear()
    host.remove()
  }
})

it('keeps a verified previous close visible when the new market scan fails', async()=>{
  const settings={asset_type:'stock',period:'day',price_basis:'qfq',bi_standard:'81'}
  published.mockReset().mockResolvedValue({
    complete:true,done:true,task_id:'old-verified',as_of:'2025-01-06',total:1,processed:1,settings,
    snapshot_state:'previous',requested_as_of:'2025-01-07',
    errors:{},absent:[],rows:[{symbol:'600000.SH',chan:1,elliott:null,gann:null}]
  })
  start.mockReset().mockResolvedValue({task_id:'new-failed',as_of:'2025-01-07',total:1})
  result.mockReset().mockResolvedValue({complete:false,done:true,task_id:'new-failed',as_of:'2025-01-07',
    total:1,processed:1,settings,errors:{'000001.SZ':'模拟缺档'},absent:[],rows:[],error:'所有证券计算失败，请检查错误详情后重试'})
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  try {
    await act(async()=>root.render(<QueryClientProvider client={client}>
      <TheoryScreenPanel asset="stock" asOf="" active/>
    </QueryClientProvider>))
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('600000.SH')})
    await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='开始筛选')!.click())
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('所有证券计算失败')})
    expect(host.textContent).toContain('已核验快照：2025-01-06')
    expect(host.textContent).toContain('本次失败证券')
    expect(host.textContent).toContain('000001.SZ：模拟缺档')
    expect([...host.querySelectorAll('button')].find(b=>b.textContent==='开始筛选')?.disabled).toBe(false)
  } finally {
    await act(async()=>root.unmount())
    client.clear()
    host.remove()
  }
})

it('refreshes the sealed source after completion and keeps same-day revisions visible',async()=>{
  const base={done:true,complete:true,as_of:'2025-01-06',total:1,processed:1,errors:{},absent:[],
    settings:{asset_type:'stock',period:'day',price_basis:'qfq',bi_standard:'81'}}
  const row={symbol:'600000.SH',chan:1,elliott:1,gann:1,coverage:'checked'}
  published.mockReset().mockResolvedValueOnce(null).mockResolvedValue({...base,task_id:'sealed',source_version:'new',
    snapshot_state:'source_changed',universe:{listed:null,nontrading:[]},rows:[{...row,symbol:'000001.SZ'}]})
  start.mockResolvedValue({...base,task_id:'old'})
  result.mockResolvedValue({...base,task_id:'old',source_version:'old',rows:[row]})
  const client=new QueryClient()
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  try {
    await act(async()=>root.render(<QueryClientProvider client={client}>
      <TheoryScreenPanel asset="stock" asOf="2025-01-06" active/>
    </QueryClientProvider>))
    await act(async()=>host.querySelector<HTMLButtonElement>('button.bg-accent')!.click())
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('源数据已更新')})
    expect(host.textContent).toContain('缺少该日独立证券清单')
    expect(host.textContent).not.toContain('600000.SH')
    expect(host.querySelector<HTMLButtonElement>('[aria-label="000001.SZ"]')?.disabled).toBe(true)
  } finally {await act(async()=>root.unmount());client.clear();host.remove()}
})

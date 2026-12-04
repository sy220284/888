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
    errors:{},absent:[],rows:[{symbol:'600000.SH',chan:1,elliott:1,gann:1,coverage:'checked'}]})
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  const host=document.body.appendChild(document.createElement('div'))
  const root=createRoot(host)
  const click=(label:string)=>[...document.querySelectorAll('button')].find(b=>b.textContent===label)!.click()
  try {
    await act(async()=>root.render(<QueryClientProvider client={client}><TheoryScreenPanel asset="stock" asOf="2025-01-06" active/></QueryClientProvider>))
    await act(async()=>click('开始筛选'))
    await vi.waitFor(async()=>{await act(async()=>{});expect(host.textContent).toContain('600000.SH')})
    await act(async()=>click('600000.SH'))
    expect(inspect).toHaveBeenLastCalledWith('600000.SH',{symbol:'600000.SH',taskId:'scan1',theory:'chan',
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
      <TheoryScreenPanel asset="stock" asOf="2025-01-07" active/>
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

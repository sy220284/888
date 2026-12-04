import { useState, type FormEvent } from 'react'
import { api, type GannGridResult } from '@/lib/api'

export function GannGridResearch() {
  const [mode, setMode] = useState<'price' | 'coordinate' | 'fit'>('price')
  const [result, setResult] = useState<GannGridResult>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const value = (name: string) => String(form.get(name) ?? '').trim()
    setPending(true); setError(''); setResult(undefined)
    try {
      setResult(await api.stockGannGrid({
        profile: value('profile'),
        ...(mode === 'fit' ? { range_low: value('low'), range_high: value('high'), price_tick: value('tick') } : {
          origin_price: value('origin'), price_per_cell: value('step'),
          ...(mode === 'price' ? { price: value('price') } : { x: Number(value('x')), y: Number(value('y')) }),
        }),
      }))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '格位查询失败')
    } finally {
      setPending(false)
    }
  }

  return <details className="space-y-2">
    <summary>价格与原图格位互查 · 研究适配</summary>
    <p className="text-muted">可按价格区间标定，或直接填写第 1 格的价格和每格步长。</p>
    <form className="grid grid-cols-1 gap-2 sm:grid-cols-2" onSubmit={event => void submit(event)}>
      <label>原图 <select name="profile" className="border border-border bg-background">
        <option value="m402-spiral-v1">M p.402 中心螺旋</option>
        <option value="m403-column9-v1">M p.403 九方列图</option>
        <option value="m405-column19-v1">M p.405 方圆列图</option>
        <option value="m400-master12-v1">M p.400 十二方</option>
      </select></label>
      <label>方向 <select value={mode} disabled={pending} onChange={event => {
        setMode(event.target.value as 'price' | 'coordinate' | 'fit'); setResult(undefined); setError('')
      }} className="border border-border bg-background">
        <option value="price">价格查格位</option><option value="coordinate">格位查价格</option><option value="fit">价格区间自动标定</option>
      </select></label>
      {mode === 'fit' ? <>
        <label>区间最低价 <input required name="low" inputMode="decimal" /></label>
        <label>区间最高价 <input required name="high" inputMode="decimal" /></label>
        <label>报价单位 <input required name="tick" inputMode="decimal" /></label>
      </> : <><label>第 1 格价格 <input required name="origin" inputMode="decimal" maxLength={32} className="w-full border border-border bg-background" /></label>
      <label>每格步长 <input required name="step" inputMode="decimal" maxLength={32} className="w-full border border-border bg-background" /></label>
      {mode === 'price' ? <label>查询价格 <input required name="price" inputMode="decimal" maxLength={32} className="w-full border border-border bg-background" /></label> :
        <><label>横坐标 <input required name="x" type="number" min={-18} max={18} className="w-full border border-border bg-background" /></label>
           <label>纵坐标 <input required name="y" type="number" min={-18} max={18} className="w-full border border-border bg-background" /></label></>}</>}
      <button type="submit" disabled={pending} className="justify-self-start rounded border border-border px-2 py-1">查询格位</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <p role="status">{result.status === 'range_fitted' ? `起始价 ${result.origin_price}，每格 ${result.price_per_cell}，覆盖至 ${result.covered_high}（区间适配）` : result.status === 'between_cells' ?
      ['价格落在两格之间', ...(result.adjacent_cells ?? []).map(cell => `第 ${cell.value} 格 (${cell.x}, ${cell.y}) · ${cell.price}`)].join('，') :
      result.status === 'out_of_domain' ? '超出原图范围' :
      result.price != null ? `格位 (${result.x}, ${result.y}) 对应价格 ${result.price}` :
      `第 ${result.value} 格 · 坐标 (${result.x}, ${result.y})`}</p>}
  </details>
}

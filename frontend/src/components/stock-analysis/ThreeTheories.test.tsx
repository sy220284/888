// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import type { TheoryRequest, TheoryResult } from '@/lib/api'
import { ThreeTheories } from './ThreeTheories'

const { fetchTheories, plot } = vi.hoisted(() => ({ fetchTheories: vi.fn(), plot: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: { stockTheories: fetchTheories } }))
vi.mock('@/components/charts/FinancialPlot', () => ({
  FinancialPlot: (props: { series: { id: string }[] }) => {
    plot(props.series.map(series => series.id))
    return <div />
  },
}))

const date = '2026-11-20'
const response: TheoryResult = {
  symbol: '600000.SH', period: 'day', cutoff: date, latest_bar: date, price_basis: '不复权',
  bars: [{ date, open: 10, high: 12, low: 9, close: 11 }],
  chan: null,
  elliott: [{
    pattern: '锯齿 C 浪候选', direction: '下行', status: '形成中', as_of: date,
    points: [{ date, price: 9, label: 'B', confirmed_at: date }], degree: { bars: 6, pivot_radius: 2 },
    invalidation: 12, active_leg: 'C', targets: [{ ratio: 1.618, price: 8 }], subdivision: [],
  }],
  gann: null,
}

it('queries a separate period and opens the requested theory with the same market data', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fetchTheories.mockImplementation(async (_symbol: string, options: TheoryRequest) => ({
    ...response, period: options.period,
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <ThreeTheories symbol="600000.SH" />
    </QueryClientProvider>))
    await vi.waitFor(() => expect(fetchTheories).toHaveBeenCalledWith('600000.SH', { period: 'day' }))
    const button = (name: string) => [...host.querySelectorAll('button')].find(el => el.textContent === name)!
    await act(async () => button('波浪理论').click())
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain('锯齿 C 浪候选'))
    })
    expect(host.textContent).toContain('1.618 → 8')
    expect(plot).toHaveBeenLastCalledWith(['price', 'waves'])
    const select = host.querySelector('select')!
    await act(async () => {
      select.value = 'week'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(fetchTheories).toHaveBeenLastCalledWith('600000.SH', expect.objectContaining({ period: 'week' }))
    await act(async () => button('江恩理论').click())
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain('暂无可确认的锚点'))
    })
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import Page from './Page'
import { QK } from '@/lib/queryKeys'

const calls = vi.hoisted(() => ({ save: vi.fn(async (_input: unknown) => ({})) }))
vi.mock('@/lib/api', () => ({ api: { createResearchObservation: calls.save, todayResearch: vi.fn() } }))
vi.mock('@/extensions/stockPreview', () => ({ openStockPreview: vi.fn() }))

it('shows local evidence and saves the explicit date and price condition', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  client.setQueryData(QK.todayResearch, {
    as_of: '2026-06-05', expected_as_of: '2026-06-05', previous: '2026-06-04',
    data_basis: '工作台本地原始日 K（不复权）',
    candidate_total: 1, candidates: [{ symbol: '600000.SH', note: '量价观察', close: 10, change_pct: 2 }],
    market: { breadth: { up: 2, down: 1, flat: 0, total: 3 }, leading: [] },
    observations: [{ id: 'fixture', symbol: '600000.SH', direction: 'above', threshold: 11, due: '2026-06-08', status: 'missing', observed_close: null }],
  })
  vi.spyOn(client, 'invalidateQueries').mockResolvedValue()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Page /></MemoryRouter>
    </QueryClientProvider>))
    expect(host.textContent).toContain('不依赖 AI')
    expect(host.textContent).toContain('验证日缺数据')
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="观察条件 600000.SH"]')!.click())
    const form = host.querySelector('form')!
    await act(async () => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    expect(calls.save.mock.calls[0]?.[0]).toEqual({
      symbol: '600000.SH', as_of: '2026-06-05', direction: 'above', threshold: 10, note: '',
    })
    expect(client.invalidateQueries).toHaveBeenCalledWith({ queryKey: QK.todayResearch })
  } finally {
    await act(async () => root.unmount())
    client.clear()
    host.remove()
  }
})

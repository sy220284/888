// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import Page from './Page'
import { QK } from '@/lib/queryKeys'

const calls = vi.hoisted(() => ({
  save: vi.fn(async (_input: unknown) => ({})),
  overview: vi.fn(async (_symbols: string[]) => ({ items: [] as unknown[] })),
}))
vi.mock('@/lib/api', () => ({
  api: { createResearchObservation: calls.save, todayResearch: vi.fn(), stockTheoriesOverviewBatch: calls.overview },
}))
vi.mock('@/extensions/stockPreview', () => ({ openStockPreview: vi.fn() }))

const fixture = {
  as_of: '2026-06-05', expected_as_of: '2026-06-05', previous: '2026-06-04',
  data_basis: '工作台本地原始日 K（不复权）',
  candidate_total: 1, candidates: [{ symbol: '600000.SH', note: '量价观察', close: 10, change_pct: 2 }],
  market: { breadth: { up: 2, down: 1, flat: 0, total: 3 }, leading: [] },
  observations: [{ id: 'fixture', symbol: '600000.SH', direction: 'above', threshold: 11, due: '2026-06-08', status: 'missing', observed_close: null }],
}

async function renderPage() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  client.setQueryData(QK.todayResearch, fixture)
  vi.spyOn(client, 'invalidateQueries').mockResolvedValue()
  await act(async () => root.render(<QueryClientProvider client={client}>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Page /></MemoryRouter>
  </QueryClientProvider>))
  return { client, host, root }
}

async function cleanup({ client, host, root }: Awaited<ReturnType<typeof renderPage>>) {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
}

it('shows local evidence and saves the explicit date and price condition', async () => {
  calls.overview.mockResolvedValue({ items: [] })
  const page = await renderPage()
  const { host, client } = page
  try {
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
    await cleanup(page)
  }
})

it('renders theory badges from one batch call and links to the matching theory tab', async () => {
  calls.overview.mockClear()
  calls.overview.mockResolvedValue({
    items: [{
      symbol: '600000.SH', chan_direction: 'up', elliott_direction: 'down', gann_direction: null,
      evidence_status: 'ok', as_of: '2026-06-05', latest_bar: '2026-06-05',
    }],
  })
  const page = await renderPage()
  const { host } = page
  try {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
    // 当前列表只发一个批量请求，不是逐只请求。
    expect(calls.overview.mock.calls).toEqual([[['600000.SH'], '2026-06-05']])
    const chan = host.querySelector<HTMLAnchorElement>('[aria-label="600000.SH 缠论：上行"]')!
    expect(chan).not.toBeNull()
    expect(chan.textContent).toContain('缠↑')
    expect(chan.getAttribute('href')).toBe('/stock-analysis?symbol=600000.SH&view=theories&basis=qfq&period=day&bi_standard=81&as_of=2026-06-05&theory=chan')
    const elliott = host.querySelector<HTMLAnchorElement>('[aria-label="600000.SH 波浪理论：下行"]')!
    expect(elliott.textContent).toContain('浪↓')
    expect(elliott.getAttribute('href')).toBe('/stock-analysis?symbol=600000.SH&view=theories&basis=qfq&period=day&bi_standard=81&as_of=2026-06-05&theory=elliott')
    // 无方向证据的理论只显示「—」，不得编造方向。
    const gann = host.querySelector<HTMLAnchorElement>('[aria-label="600000.SH 江恩理论：证据不足"]')!
    expect(gann.textContent).toContain('江—')
    expect(gann.getAttribute('href')).toBe('/stock-analysis?symbol=600000.SH&view=theories&basis=qfq&period=day&bi_standard=81&as_of=2026-06-05&theory=gann')
  } finally {
    await cleanup(page)
  }
})

it('shows insufficient badges when the batch has no evidence for the symbol', async () => {
  calls.overview.mockResolvedValue({
    items: [{
      symbol: '600000.SH', chan_direction: null, elliott_direction: null, gann_direction: null,
      evidence_status: 'insufficient', as_of: null, latest_bar: null,
    }],
  })
  const page = await renderPage()
  const { host } = page
  try {
    for (const name of ['缠论', '波浪理论', '江恩理论']) {
      const badge = host.querySelector(`[aria-label="600000.SH ${name}：证据不足"]`)
      expect(badge).not.toBeNull()
      expect(badge!.textContent).toContain('—')
    }
  } finally {
    await cleanup(page)
  }
})

it('keeps the research page working when the overview batch fails', async () => {
  calls.overview.mockRejectedValue(new Error('概览接口不可用'))
  const page = await renderPage()
  const { host } = page
  try {
    expect(host.textContent).toContain('自选研究')
    expect(host.querySelector('[aria-label="观察条件 600000.SH"]')).not.toBeNull()
    // 徽标整体降级为「—」，主功能不报错。
    expect(host.querySelector('[aria-label="600000.SH 缠论：证据不足"]')).not.toBeNull()
    expect(host.querySelector('[role="alert"]')).toBeNull()
  } finally {
    await cleanup(page)
  }
})

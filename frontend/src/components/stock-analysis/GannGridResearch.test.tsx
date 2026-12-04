// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { GannGridResearch } from './GannGridResearch'
import { ChanCenterTransitions } from './ChanCenterTransitions'
import { api } from '@/lib/api'

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

test('searches Gann price in a declared chart and switches to inverse coordinates', async () => {
  const query = vi.spyOn(api, 'stockGannGrid')
    .mockResolvedValueOnce({ profile_id: 'm402-spiral-v1', status: 'between_cells', adjacent_cells: [
      { value: 7, x: 1, y: -1, price: '6.5' }, { value: 8, x: 0, y: -1, price: '6.75' },
    ] })
    .mockResolvedValueOnce({ profile_id: 'm402-spiral-v1', status: 'exact_calibrated_price', x: 1, y: -1, price: '6.5' })
  await act(async () => root.render(<GannGridResearch />))
  const setValue = (name: string, value: string) => { host.querySelector<HTMLInputElement>(`input[name="${name}"]`)!.value = value }
  setValue('origin', '5')
  setValue('step', '0.25')
  setValue('price', '6.51')
  const submit = () => { host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })) }
  await act(async () => submit())
  expect(host.textContent).toContain('价格落在两格之间')
  expect(host.textContent).toContain('第 8 格 (0, -1) · 6.75')
  expect(query).toHaveBeenNthCalledWith(1, { profile: 'm402-spiral-v1', origin_price: '5', price_per_cell: '0.25', price: '6.51' })
  const mode = host.querySelectorAll('select')[1]
  await act(async () => { mode.value = 'coordinate'; mode.dispatchEvent(new Event('change', { bubbles: true })) })
  setValue('x', '1')
  setValue('y', '-1')
  await act(async () => submit())
  expect(query).toHaveBeenNthCalledWith(2, { profile: 'm402-spiral-v1', origin_price: '5', price_per_cell: '0.25', x: 1, y: -1 })
  expect(host.textContent).toContain('格位 (1, -1) 对应价格 6.5')
})

test('shows the higher-level center while keeping completed move separate', async () => {
  await act(async () => root.render(<ChanCenterTransitions rows={[{ event_id: 'e1', kind: 'expanded_up', level: 'L3', confirmed_dt: '2025-03-21',
    zd: 111, zg: 112, source_center_ids: ['a', 'b'], unit_ids: ['d', 'e', 'f'] }]} />))
  expect(host.textContent).toMatch(/波动重叠构造上级中枢.*111–112.*2 个来源中枢/)
  expect(host.textContent).toContain('走势是否完成及买卖点另行核对')
})

test('shows the confirmation date for a higher-level movement with verified center members', async () => {
  await act(async () => root.render(<ChanCenterTransitions rows={[{ event_id: 'e1', kind: 'expanded_up', level: 'L3',
    confirmed_dt: '2025-03-21', zd: 111, zg: 112, source_center_ids: [], unit_ids: ['d', 'e', 'f'] }]}
    closures={[{ event_id: 'e1', status: 'closed_with_confirmed_movement', confirmed_dt: '2025-03-27' }]} />))
  expect(host.textContent).toContain('上级走势已闭合 · 2025-03-27 确认')
})

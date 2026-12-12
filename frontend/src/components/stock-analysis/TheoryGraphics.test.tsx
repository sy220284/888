// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'
import { GannSquareOfNine } from './GannSquareOfNine'
import { CenterEvolutionTimeline, ChanF1Timeline } from './ChanF1Timeline'
import { GrammarTreeGraph, ThrowOverTimeline } from './ElliottGraphics'

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })

async function render(node: React.ReactNode) {
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(node))
  return { host, root }
}

it('renders the square-of-nine as an 81-cell spiral whose first rotation matches the root projection', async () => {
  const { host, root } = await render(<GannSquareOfNine anchorPrice={100} />)
  try {
    const cells = host.querySelectorAll('g[role="button"]')
    expect(cells.length).toBe(81)
    expect(host.textContent).toContain('锚点价 100 居中')
    // 第 8 步为整圈 360°：价位应为 (√100 + 2)² = 144，与根式投影 360° 上方一致。
    await act(async () => (cells[8] as SVGGElement).dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(host.textContent).toContain('价位 144')
    expect(host.textContent).toContain('累计角度 360°')
    expect(host.textContent).toContain('与现代根式九方投影 360° 上方价位一致')
  } finally { await act(async () => root.unmount()); host.remove() }
})

it('renders the F1 recursion timeline with cascade status lights', async () => {
  const levels = [{
    level: 'L1',
    movements: [
      { move_id: 'm1', kind: 'down', start_dt: '2026-01-01', end_dt: '2026-02-01', confirmed_dt: '2026-02-03', centers: [] as [number, number][] },
      { move_id: 'm2', kind: 'up', start_dt: '2026-02-01', end_dt: '2026-03-01', confirmed_dt: '2026-03-03', centers: [[9, 11]] as [number, number][] },
    ],
    automatic_chains: [{
      divergence_id: 'd1',
      nested: { depth: 2, complete: false, levels: [{ level: 'L1', status: 'bc' }, { level: 'L2', status: 'candidate' }] },
      completion: { depth: 2, complete: false },
    }],
  }]
  const { host, root } = await render(<ChanF1Timeline levels={levels} />)
  try {
    expect(host.textContent).toContain('级别递归时间轴')
    expect(host.textContent).toContain('第 1 级 · 完整走势 2 段')
    expect(host.textContent).toContain('下跌 → 上涨')
    expect(host.textContent).toContain('区间套级联')
    expect(host.textContent).toContain('第 1 级 背驰')
    expect(host.textContent).toContain('第 2 级 候选')
    expect(host.textContent).toContain('级联待证')
  } finally { await act(async () => root.unmount()); host.remove() }
})

it('merges center snapshots, evolution events and exit evidence into one timeline', async () => {
  const lineage = {
    centers: [{ center_id: 'C1', level: 'L2', version: 0, zd: 4.276, zg: 4.335, gg: 4.4, dd: 4.2,
      start_dt: '2023-05-01', end_dt: '2023-05-10', unit_ids: ['1'], confirmed_dt: '2023-05-12' }],
    events: [{ event_id: 'e1', kind: 'formed', center_id: 'C1', level: 'L2', version: 0,
      prev_center_id: null, relation: null, confirmed_dt: '2023-05-12', source_center_ids: [], basis: null }],
  }
  const exitEvidence = { profile: 'p', events: [{ center_id: 'C1', leave_id: '7', direction: 'up' as const,
    status: 'reentered_center', zd: 4.276, zg: 4.335, leave_price: 4.426, leave_confirmed_at: '2023-05-15',
    pull_extreme: 4.32, resolved_at: '2023-05-25', third_point_kind: null, center_known_at_departure_start: true }] }
  const { host, root } = await render(<CenterEvolutionTimeline lineage={lineage} exitEvidence={exitEvidence} />)
  try {
    expect(host.textContent).toContain('中枢演化时间线 · 1 个快照 · 1 个演化事件 · 1 次离开观察')
    expect(host.textContent).toContain('中枢形成')
    expect(host.textContent).toContain('ZD 4.276—ZG 4.335')
    expect(host.textContent).toContain('离开尝试 · 向上 · 首次回试返回中枢，离开未确认')
  } finally { await act(async () => root.unmount()); host.remove() }
})

it('renders grammar nodes as cards and flags same-bar throw-over reentry as pending review', async () => {
  const node = {
    family: 'F', status: 'review_only', subtype: 'unresolved', score: 0.5, confirmed_at: '2026-11-20',
    direction: 'down', endpoints: [{ date: '2026-11-16', price: 100, confirmed_at: '2026-11-20' }],
    compatible_parent_roles: [], children: [],
  }
  const channel = {
    kind: 'revised_2_4_through_3', known_at: '2026-11-10', target_wave: '5', status: 'touch',
    throw_over: { status: 'throw_over_reentry_ambiguous', frozen_at: '2026-11-10', events: [
      { event: 'touch' as const, index: 3, date: '2026-11-12', line: 10, extreme: 10.1 },
      { event: 'beyond' as const, index: 4, date: '2026-11-13', line: 10.2, extreme: 10.8 },
      { event: 'reentry' as const, index: 4, date: '2026-11-13', line: 10.2, close: 10.1, status: 'ambiguous_same_bar' },
    ] },
  }
  const { host, root } = await render(<div><GrammarTreeGraph node={node} /><ThrowOverTimeline channel={channel} /></div>)
  try {
    expect(host.textContent).toContain('平台 · 子型待定 · 研究待核')
    expect(host.textContent).toContain('排序 50.0（非概率）')
    expect(host.textContent).toContain('过冲事件序列')
    expect(host.textContent).toContain('触轨 · 2026-11-12')
    expect(host.textContent).toContain('越界 · 2026-11-13')
    expect(host.textContent).toContain('回归 · 2026-11-13')
    expect(host.textContent).toContain('同根待核')
    expect(host.textContent).toContain('通道冻结于 2026-11-10')
  } finally { await act(async () => root.unmount()); host.remove() }
})

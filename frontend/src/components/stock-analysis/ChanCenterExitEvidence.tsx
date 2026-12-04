import type { ChanExitEvidence } from '@/lib/api'

const statuses: Record<string, string> = {
  awaiting_first_pullback: '待首次回试',
  reentered_center: '首次回试返回中枢，离开未确认',
  confirmed_break: '回试守沿，中枢破坏已确认',
  reentered_before_reverse: '反向回试前已返回中枢',
  indeterminate_flat_pullback: '回试方向不明',
  superseded_by_new_center: '新中枢已形成，原尝试停止跟踪',
}

export function chanExitStatusName(status: string): string {
  return statuses[status] ?? '待核实'
}

export function ChanCenterExitEvidence({ evidence }: { evidence?: ChanExitEvidence | null }) {
  if (!evidence) return null
  return <details className="space-y-1 text-xs">
    <summary>中枢离开与首次回试 · {evidence.events.length} 次观察</summary>
    <p className="text-muted">回试看离开前的中枢边界；这一栏记录离开是否成立，走势是否完成另列。</p>
    {evidence.events.length === 0 && <p>暂无可见的离开尝试。</p>}
    {evidence.events.slice(-8).reverse().map(row => <div className="border-l border-border pl-2" key={row.center_id + ':' + row.leave_id}>
      <p>{row.direction === 'up' ? '向上' : '向下'} · {chanExitStatusName(row.status)}{row.third_point_kind ? ` · ${row.third_point_kind === 'buy3' ? '三买' : '三卖'}条件成立` : ''}</p>
      <p>原中枢 {row.zd}—{row.zg} · 离开 {row.leave_price} · {row.leave_confirmed_at} 确认</p>
      {row.pull_extreme != null && <p>复核极值 {row.pull_extreme} · {row.resolved_at}</p>}
      {row.status === 'confirmed_break' && !row.center_known_at_departure_start && <p className="text-muted">中枢晚于离开起点才可见，仅记录回放中的结构证据。</p>}
    </div>)}
  </details>
}

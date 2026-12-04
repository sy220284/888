import type { ChanCenterTransition } from '@/lib/api'

const kinds: Record<string, string> = {
  extended: '中枢延伸', expanded_up: '波动重叠构造上级中枢', reorganized: '九段重组构造上级中枢',
}

export function ChanCenterTransitions({ rows }: { rows?: ChanCenterTransition[] | null }) {
  if (!rows?.length) return null
  return <details className="space-y-1 text-xs">
    <summary>中枢演化证据 · {rows.length} 项</summary>
    <p className="text-muted">此处记录中枢如何形成或变动；走势是否完成及买卖点另行核对。</p>
    {rows.map(row => <p key={row.event_id}>
      {kinds[row.kind] ?? row.kind} · {row.level} · 区间 {row.zd}–{row.zg} · {row.confirmed_dt}
      {row.source_center_ids.length > 0 && ` · ${row.source_center_ids.length} 个来源中枢`}
      {` · ${row.unit_ids.length} 个组成单元`}
    </p>)}
  </details>
}

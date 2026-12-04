import type { ChanCenterTransition } from '@/lib/api'
import { chanCenterKindName, chanLevelName } from '@/lib/theoryLabels'

export function ChanCenterTransitions({ rows }: { rows?: ChanCenterTransition[] | null }) {
  if (!rows?.length) return null
  return <details className="space-y-1 text-xs">
    <summary>中枢演化证据 · {rows.length} 项</summary>
    <p className="text-muted">此处记录中枢如何形成或变动；走势是否完成及买卖点另行核对。</p>
    {rows.map(row => <p key={row.event_id}>
      {chanCenterKindName(row.kind)} · {chanLevelName(row.level)} · 区间 {row.zd}–{row.zg} · {row.confirmed_dt}
      {row.source_center_ids.length > 0 && ` · ${row.source_center_ids.length} 个来源中枢`}
      {` · ${row.unit_ids.length} 个组成单元`}
    </p>)}
  </details>
}

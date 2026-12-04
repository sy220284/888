import type { ChanCenterClosure, ChanCenterTransition } from '@/lib/api'
import { chanCenterKindName, chanLevelName } from '@/lib/theoryLabels'

const closureNames = {
  unresolved: '递归组成待核对',
  center_proven_awaiting_movement: '已核对中枢组成，走势待闭合',
  closed_with_confirmed_movement: '上级走势已闭合',
}

export function ChanCenterTransitions({ rows, closures }: {
  rows?: ChanCenterTransition[] | null
  closures?: ChanCenterClosure[]
}) {
  if (!rows?.length) return null
  const byEvent = new Map(closures?.map(item => [item.event_id, item]))
  return <details className="space-y-1 text-xs">
    <summary>中枢演化证据 · {rows.length} 项</summary>
    <p className="text-muted">此处记录中枢如何形成或变动；走势是否完成及买卖点另行核对。</p>
    {rows.map(row => {
      const closure = byEvent.get(row.event_id)
      return <div key={row.event_id}>
        <p>{chanCenterKindName(row.kind)} · {chanLevelName(row.level)} · 区间 {row.zd}–{row.zg} · {row.confirmed_dt}
          {row.source_center_ids.length > 0 && ` · ${row.source_center_ids.length} 个来源中枢`}
          {` · ${row.unit_ids.length} 个组成单元`}</p>
        {closure && <p>{closureNames[closure.status]}{closure.status === 'closed_with_confirmed_movement' &&
          ` · ${closure.confirmed_dt.slice(0, 10)} 确认`}</p>}
      </div>
    })}
  </details>
}

import type { GrammarWave, TheoryResult } from '@/lib/api'
import { elliottCompoundName, elliottFamilyName, elliottGrammarStatusName, elliottSubtypeName, throwOverStatusName } from '@/lib/theoryLabels'
import { TheoryStatus, type TheoryStatusKind } from './TheoryStatus'

// 波浪图形化呈现（方案 §4 C 期）：语法树节点卡片化、过冲事件时间线。只用现有字段渲染。
const formatPrice = (price: number) => price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })

function grammarKind(status: string): TheoryStatusKind {
  if (status === 'review_only') return 'review'
  if (status === 'confirmed' || status === 'recursive_pass' || status === 'geometry_pass') return 'confirmed'
  if (status === 'invalid') return 'invalid'
  if (status === 'insufficient') return 'limited'
  return 'pending'
}

/** 图形化语法树：节点为浪型卡（家族+子型+状态），子节点缩进连线；
 * 研究待核节点用灰紫虚线框（TheoryStatus 的 review 样式），不计入确认。 */
export function GrammarTreeGraph({ node }: { node: GrammarWave }) {
  const subtype = node.subtype ? elliottSubtypeName(node.family, node.subtype) : null
  const review = node.status === 'review_only'
  return <div className={`space-y-1 rounded-md border p-2 text-xs ${review ? 'border-dashed border-violet-400/60' : 'border-border/60'}`}>
    <p className="flex flex-wrap items-center gap-x-2">
      <span className="font-medium">{`${elliottCompoundName(node.structure_id ?? '') ?? elliottFamilyName(node.family)} · ${subtype ?? '未分型'} · `}</span>
      <TheoryStatus kind={grammarKind(node.status)}>{elliottGrammarStatusName(node.status)}</TheoryStatus>
      {node.score != null && <span className="text-muted">排序 {(node.score * 100).toFixed(1)}（非概率）</span>}
    </p>
    <p className="text-muted">证据就绪 {node.confirmed_at}{node.lattice_radius ? ` · 搜索半径 ${node.lattice_radius}` : ''}
      {node.status !== 'review_only' && node.compatible_parent_roles.length > 0 ? ` · 可用父位 ${node.compatible_parent_roles.join(' / ')}` : ''}</p>
    <p>{node.endpoints.map(p => `${p.date} ${formatPrice(p.price)}`).join(' → ')}</p>
    {!!node.children.length && <div className="ml-1 space-y-2 border-l border-border pl-2">
      {node.children.map((child, i) => <div key={i} className="space-y-1">
        {node.child_roles?.[i] && <p className="text-muted">{node.child_roles[i]}</p>}
        <GrammarTreeGraph node={child} />
      </div>)}
    </div>}
  </div>
}

type ClassicChannel = NonNullable<TheoryResult['elliott'][number]['classic_channels']>[number]

const throwOverEventNames: Record<string, string> = { touch: '触轨', beyond: '越界', reentry: '回归' }

/** 过冲事件时间线：同一条冻结通道线上的 触轨 → 越界 → 回归 序列；
 * 越界与回归落在同一根 K 线时顺序不可定，回归事件如实标「同根待核」。 */
export function ThrowOverTimeline({ channel }: { channel: ClassicChannel }) {
  const over = channel.throw_over
  if (!over?.events?.length) return null
  return <div className="space-y-1 text-xs">
    <p className="text-muted">过冲事件序列 · {throwOverStatusName(over.status)}{over.frozen_at && ` · 通道冻结于 ${over.frozen_at}，冻结后不重拟合`}</p>
    <div className="space-y-1.5 border-l border-border pl-3">
      {over.events.map((event, i) => <div key={i} className="relative">
        <span aria-hidden className="absolute -left-[17px] top-1 inline-block h-2 w-2 rounded-full bg-violet-400" />
        <p>{throwOverEventNames[event.event] ?? event.event} · {event.date}
          {event.status === 'ambiguous_same_bar' && <> · <TheoryStatus kind="pending">同根待核</TheoryStatus></>}</p>
        <p className="text-muted">通道线 {formatPrice(event.line)}
          {event.extreme != null && ` · 极值 ${formatPrice(event.extreme)}`}
          {event.close != null && ` · 收盘 ${formatPrice(event.close)}`}
          {event.status === 'ambiguous_same_bar' && ' · 越界与收回同根，无更细时序，顺序未定'}</p>
      </div>)}
    </div>
  </div>
}

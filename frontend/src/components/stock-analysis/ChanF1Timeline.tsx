import type { ChanCenterEvent, ChanCenterSnapshot, ChanExitEvidence } from '@/lib/api'
import { chanCenterKindName, chanLevelName, chanNestedStatusName, moveKindName } from '@/lib/theoryLabels'
import { TheoryStatus, type TheoryStatusKind } from './TheoryStatus'
import { chanExitStatusName } from './ChanCenterExitEvidence'

// F1 级别递归与中枢演化的图形化呈现（方案 §3 C 期）：走势时间轴条、
// 区间套级联状态灯、中枢快照→演化事件→退出证据时间线。全部只用现有字段渲染。
const formatPrice = (price: number) => price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
const parseTime = (value: string) => Date.parse(value.replace(' ', 'T'))

type F1Movement = { move_id: string; kind: string; start_dt: string; end_dt: string; confirmed_dt: string; centers: [number, number][] }
type F1Chain = { divergence_id: string; nested: { depth: number; complete: boolean; levels: { level: string; status: string }[] } | null; completion: { depth: number; complete: boolean } }
type F1Level = { level: string; movements: F1Movement[]; automatic_chains?: F1Chain[] }

const kindFill: Record<string, string> = {
  up: 'rgba(199,64,64,0.75)', down: 'rgba(45,155,101,0.75)', consolidation: 'rgba(245,158,11,0.60)',
}

function nestedKind(status: string): TheoryStatusKind {
  return status === 'confirmed' ? 'confirmed' : status === 'rejected' ? 'invalid'
    : status === 'candidate' || status === 'bc' ? 'pending' : 'limited'
}

/** 各级别走势横向时间轴：同一时间尺度下逐级对照，色块即走势类型，悬停看起止与确认时间。 */
export function ChanF1Timeline({ levels }: { levels: F1Level[] }) {
  const all = levels.flatMap(level => level.movements)
  if (!all.length) return null
  const min = Math.min(...all.map(move => parseTime(move.start_dt)))
  const max = Math.max(...all.map(move => parseTime(move.end_dt)))
  const span = Math.max(1, max - min)
  const pct = (value: string) => ((parseTime(value) - min) / span) * 100
  return <div className="space-y-2">
    <p className="font-medium">级别递归时间轴</p>
    {levels.filter(level => level.movements.length).map(level => <details key={level.level} open>
      <summary className="cursor-pointer">{chanLevelName(level.level)} · 完整走势 {level.movements.length} 段</summary>
      <div className="relative mt-1 h-6 rounded bg-zinc-400/10" role="img"
        aria-label={`${chanLevelName(level.level)}走势时间轴 ${level.movements.length} 段`}>
        {level.movements.map(move => <div key={move.move_id} className="absolute top-1 h-4 rounded-sm"
          style={{ left: `${pct(move.start_dt)}%`, width: `${Math.max(1.2, pct(move.end_dt) - pct(move.start_dt))}%`, background: kindFill[move.kind] ?? 'rgba(148,163,184,0.6)' }}
          title={`${moveKindName(move.kind)} · ${move.start_dt.slice(0, 10)}—${move.end_dt.slice(0, 10)} · 确认 ${move.confirmed_dt.slice(0, 10)}${move.centers.length ? ` · 中枢 ${move.centers.map(c => c.map(formatPrice).join('—')).join(' / ')}` : ''}`} />)}
      </div>
      <p className="text-muted">{level.movements.map(move => moveKindName(move.kind)).join(' → ')}</p>
      {level.automatic_chains?.map(chain => chain.nested && <p key={chain.divergence_id} className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>区间套级联</span>
        {chain.nested.levels.map(item => <TheoryStatus key={item.level} kind={nestedKind(item.status)}>
          {chanLevelName(item.level)} {chanNestedStatusName(item.status)}
        </TheoryStatus>)}
        <TheoryStatus kind={chain.completion.complete ? 'confirmed' : 'pending'}>
          {chain.completion.complete ? '级联完成' : '级联待证'}
        </TheoryStatus>
        <span className="text-muted">（窗口起点条件，MACD 辅助）</span>
      </p>)}
    </details>)}
    <p className="text-muted">红为上涨、绿为下跌、金为盘整（与主图 K 线同向配色）；各级别共用同一时间尺度。</p>
  </div>
}

type TimelineEntry = { dt: string; title: string; detail: string }

/** 中枢演化时间线：快照形成/演化事件与离开回试证据按确认时间合并成一条线。 */
export function CenterEvolutionTimeline({ lineage, exitEvidence }: {
  lineage?: { centers: ChanCenterSnapshot[]; events: ChanCenterEvent[] } | null
  exitEvidence?: ChanExitEvidence | null
}) {
  if (!lineage?.events.length && !exitEvidence?.events.length) return null
  const snapshotOf = (event: ChanCenterEvent) =>
    lineage?.centers.find(c => c.center_id === event.center_id && c.version === event.version)
  const entries: TimelineEntry[] = [
    ...(lineage?.events ?? []).map(event => {
      const snap = snapshotOf(event)
      return {
        dt: event.confirmed_dt,
        title: `${chanCenterKindName(event.kind)} · ${chanLevelName(event.level)}${event.version ? ` · 快照 v${event.version}` : ''}`,
        detail: snap
          ? `ZD ${formatPrice(snap.zd)}—ZG ${formatPrice(snap.zg)} · ${snap.start_dt.slice(0, 10)}—${snap.end_dt.slice(0, 10)} · ${event.confirmed_dt.slice(0, 10)} 确认`
          : `${event.confirmed_dt.slice(0, 10)} 确认`,
      }
    }),
    ...(exitEvidence?.events ?? []).map(row => ({
      dt: row.leave_confirmed_at,
      title: `离开尝试 · ${row.direction === 'up' ? '向上' : '向下'} · ${chanExitStatusName(row.status)}`,
      detail: `原中枢 ${formatPrice(row.zd)}—${formatPrice(row.zg)} · 离开 ${formatPrice(row.leave_price)} · ${row.leave_confirmed_at.slice(0, 10)} 确认`
        + (row.third_point_kind ? ` · ${row.third_point_kind === 'buy3' ? '三买' : '三卖'}条件成立` : ''),
    })),
  ].sort((a, b) => a.dt.localeCompare(b.dt))
  return <details className="space-y-1 text-xs" open>
    <summary className="cursor-pointer font-medium">中枢演化时间线 · {lineage?.centers.length ?? 0} 个快照 · {lineage?.events.length ?? 0} 个演化事件 · {exitEvidence?.events.length ?? 0} 次离开观察</summary>
    <p className="text-muted">快照按形成时首三段区间冻结，演化只追加新版本不回写；离开是否成立与走势是否完成分开核对。</p>
    <div className="space-y-2 border-l border-border pl-3">
      {entries.map((entry, i) => <div key={i} className="relative">
        <span aria-hidden className="absolute -left-[17px] top-1 inline-block h-2 w-2 rounded-full bg-sky-400" />
        <p>{entry.title}</p>
        <p className="text-muted">{entry.detail}</p>
      </div>)}
    </div>
  </details>
}

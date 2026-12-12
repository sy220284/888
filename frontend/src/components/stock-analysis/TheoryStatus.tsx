// 三理论统一状态视觉（方案 §7 状态五色）：颜色之外必须带文字，
// 且红/绿不用于价格方向以外的场合时仍以点形+文字双编码区分状态。
export type TheoryStatusKind = 'confirmed' | 'pending' | 'review' | 'invalid' | 'limited'

const dotClass: Record<TheoryStatusKind, string> = {
  confirmed: 'bg-emerald-400',
  pending: 'bg-amber-400',
  review: 'bg-violet-400',
  invalid: 'bg-rose-500',
  limited: 'bg-zinc-500',
}

export function TheoryStatus({ kind, children }: { kind: TheoryStatusKind; children: React.ReactNode }) {
  if (kind === 'review') {
    // 研究待核：灰紫虚线框是全站唯一标识，不与规则层状态混用。
    return <span className="inline-flex items-center gap-1 rounded border border-dashed border-violet-400/60 px-1.5 py-0.5 text-violet-300">{children}</span>
  }
  return <span className="inline-flex items-center gap-1.5">
    <span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${dotClass[kind]}`} />
    <span>{children}</span>
  </span>
}

export function ResearchBadge() {
  return <span className="inline-flex items-center rounded border border-dashed border-violet-400/60 px-1.5 py-0.5 text-[10px] leading-4 text-violet-300">研究</span>
}

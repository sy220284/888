import type { TruthReport } from './api'

/** No archived constants: only current algorithm, matching profile, complete replay. */
export function governanceDiscriminationCopy(report?: TruthReport): string {
  if (report?.status !== 'verified') return '当前算法及口径尚无已核验的逐日真值报告。'
  const holdout = report.segments?.holdout
  const primary = holdout?.elliott_rank_primary
  const co = holdout?.elliott_rank_co_leader
  if (!primary || !co) return '当前留后样本不足以比较浪型排序。'
  return `留后主选 n=${primary.n}、先达目标 ${(primary.rate*100).toFixed(1)}%；并列主选 n=${co.n}、${(co.rate*100).toFixed(1)}%。描述性统计，不是胜率或概率。`
}

export function gannWindowCaveat(report?: TruthReport): string {
  const gann = report?.status === 'verified' ? report.segments?.holdout.gann_time_all : undefined
  if (!gann || gann.baseline == null) return '当前算法及口径尚无已核验的江恩逐日真值报告；时间窗仅供研究，不参与方向确认。'
  return `留后匹配时间窗 n=${gann.n}，命中 ${(gann.rate*100).toFixed(1)}%，匹配对照 ${(gann.baseline*100).toFixed(1)}%。仅作描述性参考，不参与方向确认。`
}

/** F1 forward-ledger label: n is the registered-sample count, never a rate. */
export function forwardLedgerLabel(registered: number, resolved: { h5: number; h10: number; h20: number }): string {
  const base = `F1 前向样本积累中 n=${registered} · h5/h10/h20 已回填 ${resolved.h5}/${resolved.h10}/${resolved.h20}`
  return registered < 100 ? `${base} · 满 100 后出首份期望报告` : base
}

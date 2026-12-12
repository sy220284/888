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

const earlyLabels: Record<string, string> = {
  early_chan_watch: '缠论力度衰减',
  early_chan_strengthening: '缠论回撤证据增强',
  early_elliott_structure_watch: '波浪形成中',
  early_gann_minor_direction: '江恩短期趋势',
  early_gann_main_direction: '江恩主趋势',
}

export function earlyObservationCopy(theory: 'chan'|'elliott'|'gann', report?: TruthReport): string {
  if (report?.status !== 'verified') return '提前观察仅供研究；当前口径尚无已核验的逐日评价。'
  const holdout = report.segments?.holdout ?? {}
  const rows = Object.entries(earlyLabels).filter(([key]) => key.startsWith('early_' + theory + '_'))
    .flatMap(([key, label]) => {
      const row = holdout[key + '_h5']
      if (!row) return []
      const paired = row.paired_n && row.paired_rate != null && row.baseline != null
        ? `；同样本动量对照 n=${row.paired_n}，观察 ${(100*row.paired_rate).toFixed(1)}% / 动量 ${(100*row.baseline).toFixed(1)}%` : ''
      return [`${label} n=${row.n}，5日同向 ${(100*row.rate).toFixed(1)}%${paired}`]
    })
  if (!rows.length) return '提前观察的留后样本尚不足，不参与方向确认。'
  return '留后提前观察（描述性统计）：' + rows.join('；') + '。不参与方向确认。'
}

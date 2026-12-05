import { describe, expect, it } from 'vitest'
import {
  TRUTH_FDR_THRESHOLD,
  TRUTH_FDR_VERDICTS,
  forwardLedgerLabel,
  gannWindowCaveat,
  governanceDiscriminationCopy,
} from './truthFdr'

describe('truthFdr', () => {
  it('keeps the passing governance sentence verbatim', () => {
    expect(TRUTH_FDR_VERDICTS.elliott_discrimination.passes).toBe(true)
    expect(TRUTH_FDR_THRESHOLD).toBe(0.05)
    expect(governanceDiscriminationCopy()).toBe(
      '真值层真实样本回放中，主选情景先达目标的比例高于并列主选（调参段 +8.8 个百分点、留后段 +11.7 个百分点）。这是治理排序的区分度证据，不是胜率或概率。',
    )
  })

  it('caveats Gann time windows on effect size: FDR passes but ~1pp', () => {
    expect(TRUTH_FDR_VERDICTS.gann_time_windows.passes_fdr).toBe(true)
    expect(TRUTH_FDR_VERDICTS.gann_time_windows.cells_passing).toBe(6)
    expect(TRUTH_FDR_VERDICTS.gann_time_windows.max_effect_pp).toBeLessThan(5)
    expect(gannWindowCaveat()).toContain('约 1 个百分点')
    expect(gannWindowCaveat()).toContain('价格时间平方格未通过')
    expect(gannWindowCaveat()).toContain('不参与方向确认')
  })

  it('labels the forward ledger by counts, never by a rate', () => {
    expect(forwardLedgerLabel(42, { h5: 10, h10: 4, h20: 0 })).toBe(
      'F1 前向样本积累中 n=42 · h5/h10/h20 已回填 10/4/0 · 满 100 后出首份期望报告',
    )
    expect(forwardLedgerLabel(120, { h5: 90, h10: 80, h20: 70 })).not.toContain('满 100')
    expect(forwardLedgerLabel(0, { h5: 0, h10: 0, h20: 0 })).toContain('n=0')
  })
})

import { describe, expect, it } from 'vitest'
import { forwardLedgerLabel, gannWindowCaveat, governanceDiscriminationCopy } from './truthFdr'

describe('truthFdr', () => {
  it('never displays archived rates without a matching verified report', () => {
    expect(governanceDiscriminationCopy()).toContain('尚无已核验')
    expect(gannWindowCaveat({status:'unavailable'})).toContain('尚无已核验')
  })
  it('only displays the verified supplied rates and denominators', () => {
    const report = { status:'verified' as const, segments:{ tuning:{}, holdout:{
      elliott_rank_primary:{n:25,rate:.52},elliott_rank_co_leader:{n:40,rate:.4},
      gann_time_all:{n:100,rate:.5,baseline:.6}
    }}}
    expect(governanceDiscriminationCopy(report)).toContain('n=25')
    expect(gannWindowCaveat(report)).toContain('60.0%')
  })
  it('labels the forward ledger by counts, never by a rate', () => {
    expect(forwardLedgerLabel(42, { h5: 10, h10: 4, h20: 0 })).toBe(
      'F1 前向样本积累中 n=42 · h5/h10/h20 已回填 10/4/0 · 满 100 后出首份期望报告',
    )
    expect(forwardLedgerLabel(120, { h5: 90, h10: 80, h20: 70 })).not.toContain('满 100')
    expect(forwardLedgerLabel(0, { h5: 0, h10: 0, h20: 0 })).toContain('n=0')
  })
})

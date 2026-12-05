// Archived BH-FDR verdicts for the three main truth tables.
//
// Source: the 85d499d7 rerun ~/workspace/code-review/truth-real-gannab.json
// (sample150, 2025-06 -> 2026-09, archive sha c8f8a21d...), computed by
// backend main_table_fdr: one pooled BH family over the Chan / Elliott /
// Gann main-table cells of both segments (31 cells), threshold 0.05.
// The backend pins the verdicts of the OLD archived run (truth-real.json,
// daea547d-era harness) in test_main_table_fdr_archived_real_data_verdicts;
// the two runs differ because the harness moved in e3656839 (independent
// significant-swing event axis for Gann, tightened direction output), so
// their verdicts differ too.  This file tracks the current-head rerun,
// which is what the live-computed tables on screen reflect.
//
// Verdicts (rerun): Elliott governance discrimination passes FDR in both
// segments (tuning +8.8pp, holdout +11.7pp), so the governance sentence
// stays, with the rerun's numbers.  Gann time windows: 6/8 cells pass
// FDR, but the effects are tiny (matched hit rate only +0.4..+1.8pp over
// the pooled baseline; price-time-square fails both segments) — passing
// with a ~1pp effect at n ~ 7k..36k is statistical significance, not a
// tradable edge, so time windows still render with the caveat below.
// All Chan pen-point rows fail; the UI makes no Chan accuracy claim, so
// there is nothing to downgrade there.
export const TRUTH_FDR_THRESHOLD = 0.05

export const TRUTH_FDR_VERDICTS = {
  elliott_discrimination: { passes: true, tuning_q: 2.97e-5, holdout_q: 1.29e-5 },
  gann_time_windows: {
    passes_fdr: true,
    cells_passing: 6,
    cells_total: 8,
    max_effect_pp: 1.8,
    price_time_square: { passes: false, tuning_q: 0.49, holdout_q: 0.13 },
  },
} as const

/** Governance discrimination sentence: strong form only while it passes FDR. */
export function governanceDiscriminationCopy(): string {
  if (TRUTH_FDR_VERDICTS.elliott_discrimination.passes) {
    return '真值层真实样本回放中，主选情景先达目标的比例高于并列主选（调参段 +8.8 个百分点、留后段 +11.7 个百分点）。这是治理排序的区分度证据，不是胜率或概率。'
  }
  return '真值层真实样本回放中，主选情景先达目标的比例高于并列主选（调参段 +8.8 个百分点、留后段 +11.7 个百分点），但该区分度未通过多重检验校正（BH-FDR q ≥ 0.05），仅作描述性统计，不是胜率或概率。'
}

/**
 * Gann time-window caveat: FDR passes on 6/8 cells, but the effects are
 * ~1pp, so the caveat is about effect size, not about failing correction.
 */
export function gannWindowCaveat(): string | null {
  if (TRUTH_FDR_VERDICTS.gann_time_windows.max_effect_pp < 5) {
    return '真值层：新一轮回放中时间窗 6/8 格通过 BH-FDR 校正，但命中率仅高于基线约 1 个百分点（价格时间平方格未通过），效应很小，仅作描述性参考，不参与方向确认。'
  }
  return null
}

/** F1 forward-ledger label: n is the registered-sample count, never a rate. */
export function forwardLedgerLabel(registered: number, resolved: { h5: number; h10: number; h20: number }): string {
  const base = `F1 前向样本积累中 n=${registered} · h5/h10/h20 已回填 ${resolved.h5}/${resolved.h10}/${resolved.h20}`
  return registered < 100 ? `${base} · 满 100 后出首份期望报告` : base
}

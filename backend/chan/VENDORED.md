# Vendored: chan-lun-core

This package is **vendored** (copied into this repository) — it is no longer
an external pip dependency.

- Upstream: chan-lun-core **1.2.6** (PyPI), source
  https://github.com/lushi78778/chan-lun
- License: **MIT** — see `LICENSE` in this directory (verbatim upstream copy,
  Copyright (c) 2026 lushi78778).
- Vendored on: 2026-12-04
- Local modifications: `completion.py` can return the exact ordered center
  formation units alongside confirmed movements. The existing partition rule
  and default response are preserved. `xd.py` reuses prefix-local search
  results and stops an unqualified search once later starts cannot precede
  the earliest evidence, and retains completed contextless segment proofs
  across identical evidence prefixes. `recurse.py` supports resuming at a
  confirmed partition boundary with global trace indices; `completion.py`
  consumes the exact completion index from one causal scan, preserving
  batched arrival evidence. Only the `completion.py` / `xd.py` changes carry
  inline `# VENDORED-LOCAL-CHANGE:` marks (4 sites: `completion.py:247,269`,
  `xd.py:465,633`); the remaining local changes below are inventoried here
  and in repository history, not inline-marked — do not assume every local
  change has an inline mark.
- Additional local changes: `recurse.py` / `lineage.py` maintain an incremental
  partition cursor and persist per-level completed partition / lineage state;
  `strength.py`, `sector.py`, `ma_points.py`, `zhongyin.py`
  reuse exact common feature calculations; `analysis.py` exposes a shared
  pen-evidence core for report and selection. See repository history for the
  complete source diff; these files are not byte-identical to upstream.
- Version identity: `chan.__upstream_version__` is `1.2.6`, and
  `chan.__version__` identifies the local derivative as `1.2.6+tivelo.1`.
  Runtime checkpoint/algorithm fingerprints include the actual source hashes.
- Upgrading: obtain the pinned old and new upstream sources, compare both with
  the local tree, reapply or deliberately retire each local change, and update
  the upstream/local version and this inventory. Check every private adapter
  below (a rename or signature change upstream breaks the adapter or the
  vendored tree itself), then run independent prefix, complete-output, and
  same-runner performance gates. Do not replace the modified tree wholesale.
  - [ ] Adapter direct dependency — `chan.bi._touch_ma5`
    (`backend/app/indicators/chan_strokes.py:16`, called at `:66`)
  - [ ] Adapter direct dependency — `chan.completion._visible_units`
    (`backend/app/indicators/chan_center_exit.py:4`, called at `:19`)
  - [ ] Adapter direct dependency — `chan.second._time`
    (`backend/app/indicators/chan_center_exit.py:5`, called at `:64`)
  - [ ] Adapter direct dependency — `chan.recurse._unit_dir`
    (`backend/app/indicators/chan_f1.py:27`, called at `:52-53`)
  - [ ] Adapter direct dependency — `chan.recurse.CausalPartitionCursor`
    (`backend/app/indicators/chan_f1.py:27`, constructed at `:70`)
  - [ ] Adapter direct dependency — `chan.availability._available_bars`
    (`backend/app/indicators/chan_macd_evidence.py:3`, called at `:27`)
  - [ ] Adapter direct dependency — `chan.first._positive_area`
    (`backend/app/indicators/chan_macd_evidence.py:4`, called at `:68-69`)
  - [ ] Adapter direct dependency — `chan.strict._chain_windows`
    (`backend/app/indicators/chan_macd_evidence.py:139`, called at `:148`)
  - [ ] Adapter direct dependency — `chan.strict._new_extreme_state`
    (`backend/app/indicators/chan_macd_evidence.py:139`, called at `:154`)
  - [ ] Vendored-internal dependency — `chan.recurse._level_up_traced`
    (defined at `backend/chan/recurse.py:204`; used only inside the vendored
    tree: `backend/chan/completion.py:157`, `backend/chan/lineage.py:202`,
    `backend/chan/recurse.py:108`; no `backend/app/` reference)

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
  batched arrival evidence. Local changes use inline
  `# VENDORED-LOCAL-CHANGE:` comments.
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
  the upstream/local version and this inventory. Check private adapters
  (including `chan.bi._touch_ma5` and `chan.recurse.CausalPartitionCursor`),
  then run independent prefix, complete-output, and same-runner performance
  gates. Do not replace the modified tree wholesale.

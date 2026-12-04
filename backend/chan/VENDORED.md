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
- Version identity: `chan.__version__` remains `"1.2.6"`; runtime version
  fingerprints (theory checkpoints / algorithm digest) include the local
  theory changes through their source hashes.
- Upgrading: replace the `.py` files wholesale with the new upstream release,
  bump this note, and re-run the full theory test suite (the local adapters
  use some upstream private helpers such as `chan.bi._touch_ma5`).

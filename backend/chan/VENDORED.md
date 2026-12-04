# Vendored: chan-lun-core

This package is **vendored** (copied into this repository) — it is no longer
an external pip dependency.

- Upstream: chan-lun-core **1.2.6** (PyPI), source
  https://github.com/lushi78778/chan-lun
- License: **MIT** — see `LICENSE` in this directory (verbatim upstream copy,
  Copyright (c) 2026 lushi78778).
- Vendored on: 2026-12-04
- Local modifications: **none**. Every `.py` file is byte-identical to the
  installed 1.2.6 wheel. If a local change ever becomes necessary, mark it
  inline with a `# VENDORED-LOCAL-CHANGE:` comment and list it here.
- Version identity: `chan.__version__` remains `"1.2.6"`; runtime version
  fingerprints (theory checkpoints / algorithm digest) read the vendored
  package, so digests are unchanged from the installed-package era.
- Upgrading: replace the `.py` files wholesale with the new upstream release,
  bump this note, and re-run the full theory test suite (the local adapters
  use some upstream private helpers such as `chan.bi._touch_ma5`).

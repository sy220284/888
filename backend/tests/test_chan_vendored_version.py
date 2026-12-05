"""Vendored chan-lun-core version identity and private-adapter inventory.

Guards the C4 fix (local version tag) against silent rollback and pins the
ten private upstream symbols the upgrade checklist in
``backend/chan/VENDORED.md`` must cover: eight private symbols plus
``CausalPartitionCursor`` used directly by the adapter layer, and
``_level_up_traced`` used only inside the vendored tree.
"""

from pathlib import Path

import chan
from chan.availability import _available_bars
from chan.bi import _touch_ma5
from chan.completion import _visible_units
from chan.first import _positive_area
from chan.recurse import CausalPartitionCursor, _level_up_traced, _unit_dir
from chan.second import _time
from chan.strict import _chain_windows, _new_extreme_state

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_local_version_tag():
    """Local derivative keeps its own tag; upstream version stays pinned."""
    assert chan.__upstream_version__ == "1.2.6"
    assert chan.__version__ == "1.2.6+tivelo.1"
    assert chan.__version__ == chan.__upstream_version__ + "+tivelo.1"


def test_vendored_license_matches_adapter_copy():
    """Vendored LICENSE is the verbatim upstream MIT text (see VENDORED.md)."""
    vendored = (REPO_ROOT / "backend" / "chan" / "LICENSE").read_bytes()
    adapter_copy = (
        REPO_ROOT / "backend" / "app" / "indicators" / "licenses" / "chan-lun-mit.txt"
    ).read_bytes()
    assert vendored == adapter_copy


def test_private_adapter_symbols_exist():
    """All ten checklist symbols resolve (9 private + CausalPartitionCursor).

    Grouped as in VENDORED.md: adapter direct dependencies first, then the
    vendored-internal ``_level_up_traced``.
    """
    adapter_direct = (
        _touch_ma5,
        _visible_units,
        _time,
        _unit_dir,
        CausalPartitionCursor,
        _available_bars,
        _positive_area,
        _chain_windows,
        _new_extreme_state,
    )
    for symbol in adapter_direct:
        assert callable(symbol), symbol
    assert callable(_level_up_traced)

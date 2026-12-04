"""Durable shared theory states: roundtrip, capacity and exact resume."""
from datetime import date, timedelta
from math import sin
from types import SimpleNamespace
from contextlib import closing
from hashlib import sha256
import json
import zlib

import pytest

from app.indicators import gann
from app.services import theory_checkpoints as store


def test_checkpoint_codec_exact_and_bounded(monkeypatch):
    state = {"signature": [[str(i), i, i - 1, None] for i in range(200)], "result": {"turns": [1, 2]}}
    raw = json.dumps(state).encode()
    blob = zlib.compress(raw)
    assert store._decode_checkpoint(blob, sha256(raw).hexdigest()) == state
    with pytest.raises(ValueError, match="checksum"):
        store._decode_checkpoint(blob, "0" * 64)
    with pytest.raises(ValueError, match="stream"):
        store._decode_checkpoint(blob + b"junk", sha256(raw).hexdigest())
    monkeypatch.setattr(store, "_MAX_RAW", 50)
    with pytest.raises(ValueError, match="stream"):
        store._decode_checkpoint(blob, sha256(raw).hexdigest())


def test_checkpoint_store_counts_compressed_bytes_and_evicts(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_MAX_COUNT", 2)
    state = {"values": [100] * 1000}
    for key in ("a", "b", "c"):
        store._write_checkpoint(tmp_path, key, state)
    assert store._read_checkpoint(tmp_path, "a") == {}
    assert store._read_checkpoint(tmp_path, "b") == state
    with closing(store._open(tmp_path)) as conn:
        assert conn.execute("SELECT count(*) FROM checkpoints").fetchone() == (2,)
        assert conn.execute("SELECT sum(length(data)) FROM checkpoints").fetchone()[0] == conn.execute(
            "SELECT bytes FROM theory_cache_budget WHERE name='checkpoints'").fetchone()[0]
        assert conn.execute("SELECT typeof(data) FROM checkpoints LIMIT 1").fetchone() == ("blob",)


@pytest.mark.parametrize("reversal", [1, 3])
def test_gann_persistent_resume_revision_and_result_isolation(tmp_path, monkeypatch, reversal):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": 20 + sin(i / 4) + i % 3, "low": 18 + sin(i / 4) - i % 2}
            for i in range(100)]
    identity = ("600000.SH", "day", "raw", False)
    original = gann.gann_swing_indicator
    orders = {bars[17]["date"]: "high_then_low"}
    initial = store.cached_gann_swing(bars[:80], reversal, identity, orders, repo=repo)
    assert initial == original(bars[:80], reversal, orders)
    initial["turns"].clear()
    with store._SWING_LOCK:
        store._SWINGS.clear()
    resumed = []
    def spy(*args, **kwargs):
        state = kwargs.get("checkpoint")
        resumed.append(bool(state and state.get("signature")))
        return original(*args, **kwargs)
    monkeypatch.setattr(gann, "gann_swing_indicator", spy)
    assert store.cached_gann_swing(bars, reversal, identity, orders, repo=repo) == original(bars, reversal, orders)
    assert resumed == [True]
    revised = [dict(row) for row in bars]
    revised[5]["high"] += 1
    assert store.cached_gann_swing(revised, reversal, identity, orders, repo=repo) == original(revised, reversal, orders)
    assert store.cached_gann_swing(revised[1:], reversal, identity, orders, repo=repo) == original(revised[1:], reversal, orders)

import json
import sys

import pytest

from app.services import theory_fingerprint as fingerprint
from app.services.theory_fingerprint import source_manifest
from app.services.theory_rulebook import RULEBOOK_VERSION, rulebook_provenance


def test_source_manifest_detects_transitive_helper_and_data_admission_changes(tmp_path):
    files=("repository.py","services/daily_trade_status.py","indicators/nested/helper.py")
    for name in files:
        f=tmp_path/name
        f.parent.mkdir(exist_ok=True,parents=True)
        f.write_text("X = 1\n")
    first=source_manifest({"app":tmp_path})
    assert set(first)=={"app/"+name for name in files}
    (tmp_path/files[1]).write_text("X = 2\n")
    revised=source_manifest({"app":tmp_path})
    assert first["app/"+files[1]]!=revised["app/"+files[1]]
    assert first["app/"+files[2]]==revised["app/"+files[2]]


def test_rulebook_provenance_identifies_compatible_and_engineering_profiles():
    result=rulebook_provenance("2007-09-18")
    assert result["version"]==RULEBOOK_VERSION
    assert result["chan_stroke_profile"]=="2007-09-18"
    index={rule["id"]:rule for rule in result["rules"]}
    assert len(index)==len(result["rules"])
    assert index["EW-R01"]["kind"]=="hard"
    assert index["GANN-ANGULATION"]["kind"]=="engineering"
    assert all(value["source"] and value["version"] for value in index.values())


def test_frozen_digest_matches_bundle_and_tracks_mounted_engine(tmp_path, monkeypatch):
    digest = fingerprint.algorithm_digest()
    file = tmp_path / "theory-algorithm.json"
    file.write_text(json.dumps(fingerprint.algorithm_inputs()), encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    archive = tmp_path / "pyz"
    embedded = dict.fromkeys(fingerprint.DEPENDENCY_ROOTS, archive)
    monkeypatch.setattr(fingerprint, "_dependency_roots", lambda: embedded)
    assert fingerprint.algorithm_digest() == digest

    engine = tmp_path / "tivelo_data"
    engine.mkdir()
    (engine / "__init__.py").write_text("version = 2", encoding="utf-8")
    embedded["tivelo_data"] = engine
    assert fingerprint.algorithm_digest() != digest
    embedded["tivelo_data"] = archive
    assert fingerprint.algorithm_digest() == digest

    file.write_text('{"sources": {}, "distributions": {}}', encoding="utf-8")
    with pytest.raises(ValueError, match="算法清单不完整"):
        fingerprint.algorithm_digest()
    file.unlink()
    with pytest.raises(FileNotFoundError):
        fingerprint.algorithm_digest()


def test_calculation_version_ignores_static_server_but_keeps_price_admission(monkeypatch):
    from app.services import theory_fingerprint as fp
    sources = {"app/frontend_static.py": "1", "app/repository.py": "2"}
    monkeypatch.setattr(fp, "algorithm_inputs", lambda: {"sources": sources, "distributions": {}})
    initial = fp.algorithm_digest()
    sources["app/frontend_static.py"] = "3"
    assert fp.algorithm_digest() == initial
    sources["app/repository.py"] = "4"
    assert fp.algorithm_digest() != initial

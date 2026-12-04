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

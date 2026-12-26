"""What may be committed under sittings/: real sittings only, and only ones that hold."""

import json

from conftest import blank_record, committed_records

from cbc.record import save, verify


def stand_ins(paths):
    """Every record among these files whose speeches are a test script."""
    return [
        path
        for path in paths
        if json.loads(path.read_text(encoding="utf-8")).get("provenance") != "live"
    ]


def test_a_stand_in_record_under_a_folder_is_found(tmp_path, personas):
    live = blank_record(personas) | {"provenance": "live"}
    save(live, tmp_path / "a-real-sitting.json")
    assert stand_ins(sorted(tmp_path.rglob("*.json"))) == []
    save(blank_record(personas), tmp_path / "deeper" / "a-rehearsal.json")
    found = stand_ins(sorted(tmp_path.rglob("*.json")))
    assert found == [tmp_path / "deeper" / "a-rehearsal.json"]


def test_no_stand_in_record_is_kept_among_the_sittings():
    # A scripted record in sittings/ could be taken for a sitting that was really held.
    assert committed_records(), "the first sittings should be found"
    assert stand_ins(committed_records()) == []


def test_every_sitting_kept_in_the_repository_holds():
    for path in committed_records():
        assert verify(json.loads(path.read_text(encoding="utf-8"))) == [], path

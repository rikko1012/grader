"""Archive verification must distinguish unavailable metadata from a fresh empty store."""
from contextlib import closing
import hashlib
import json
import lzma
import sqlite3

import pytest

from sports import expansion_archive as xa, expansion_compact as xc


def _side(directory, *, manifest=True, listed=True, segment=True):
    name = "learning-00000001.jsonl.xz"
    path = directory / "archive" / "learning" / name
    raw = b'{"id":"one"}\n'
    data = lzma.compress(raw, preset=0)
    with closing(sqlite3.connect(directory / "learning.db")) as con:
        if manifest:
            xa.ensure(con)
        if listed:
            con.execute("INSERT INTO exp_archive(file,tbl,rows,sha256,bytes,created_at) VALUES(?, ?, 1, ?, ?, ?)",
                        (name, "predictions", hashlib.sha256(raw).hexdigest(), len(data), xa.now_s()))
            con.commit()
    if segment:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def test_sql_error_never_passes_as_no_archive():
    with closing(sqlite3.connect(":memory:")) as con:
        assert not xa.verify(con, ".")["bad"]  # no table yet
        con.execute("CREATE TABLE exp_archive(id INTEGER)")
        result = xa.verify(con, ".")
        assert result["bad"] == [{"error": "manifest_unreadable", "kind": "OperationalError"}]
    assert xa.verify(con, ".")["bad"][0]["error"] == "manifest_unreadable"


def test_new_store_and_explicitly_empty_retained_manifest_are_healthy(tmp_path):
    _side(tmp_path, manifest=False, listed=False, segment=False)
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 0
    assert xc.verify_status(tmp_path)["archived_stores"] == 0
    assert not xc.verify_round(tmp_path, 2)["verified"]
    _side(tmp_path, listed=False, segment=False)
    previous = {"stores": {"side:learning": {"files": 3, "n_bad": 0, "at": xa.now_s()}}}
    (tmp_path / xc.VERIFY_FILE).write_text(json.dumps(previous))
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 0
    assert xc.verify_status(tmp_path)["archived_stores"] == 0


@pytest.mark.parametrize("prior", [True, False])
def test_final_missing_side_segment_with_or_without_a_previous_report(tmp_path, prior):
    path = _side(tmp_path, segment=prior)
    if prior:
        assert xc.verify_round(tmp_path, 2)["n_bad"] == 0
        path.rename(path.with_suffix(".held"))
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 1
    assert xc.verify_status(tmp_path)["bad"]["side:learning"] == "missing_expected_archive"
    _side(tmp_path, listed=False)
    assert xc.verify_round(tmp_path, 2, every_h=0)["n_bad"] == 0


def test_missing_canonical_archive_and_database_are_detected_without_creating_them(tmp_path):
    comp = tmp_path / "esp.1"
    comp.mkdir()
    db = comp / "canonical.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE archive_files (file TEXT PRIMARY KEY)")
        con.execute("INSERT INTO archive_files VALUES ('result-esp.1-001.jsonl.xz')")
        con.commit()
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 1
    assert xc.verify_status(tmp_path)["bad"]["esp.1"] == "missing_expected_archive"
    db.rename(db.with_suffix(".held"))
    assert xc.verify_round(tmp_path, 2, every_h=0)["n_bad"] == 1
    assert xc.verify_status(tmp_path)["bad"]["esp.1"] == "archive_database_missing"
    assert not db.exists() and not (comp / "archive").exists()


def test_present_segment_requires_readable_metadata(tmp_path):
    _side(tmp_path, manifest=False, listed=False)
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 1
    assert xc.verify_status(tmp_path)["bad"]["side:learning"] == "manifest_missing"
    (tmp_path / "learning.db").write_bytes(b"not sqlite")
    assert xc.verify_round(tmp_path, 2, every_h=0)["n_bad"] == 1
    assert "manifest_unreadable" in xc.verify_status(tmp_path)["bad"]["side:learning"]


def test_budget_defers_discovery_and_then_reports_even_without_any_segments(tmp_path):
    _side(tmp_path, segment=False)
    assert xc.verify_round(tmp_path, 0)["pending"] == 1
    assert xc.verify_round(tmp_path, 2)["n_bad"] == 1

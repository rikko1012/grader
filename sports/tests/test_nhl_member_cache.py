"""Read-time NHL grade withdrawal on the real warm member board."""
import json
import os
from datetime import datetime, timezone

import pytest

from gradecore import nhl_grades
from sports.new_sports import member
from sports.tests.test_nhl_grades_rollback_1220 import OFFER, RECEIPT, passing  # noqa: F401

NOW = datetime(2026, 12, 20, 22, tzinfo=timezone.utc)
ENV = {member.switch_name("nhl"): "1"}


@pytest.fixture(autouse=True)
def local_caches(monkeypatch):
    monkeypatch.setattr(member, "_BOARD", {})
    monkeypatch.setattr(member, "_READ", {})
    monkeypatch.setattr(nhl_grades, "_cache", {"key": None, "doc": None})


def snapshot(root, *chances):
    rows = []
    for i, chance in enumerate(chances):
        receipt = dict(RECEIPT, outcome_probs={"over": chance, "under": 1 - chance, "push": 0.0})
        rows.append({"row_id": str(i), "policy": member._policy("nhl", OFFER, receipt, ENV),
                     "offer": dict(OFFER), "forecast": dict(version=receipt["version"],
                         artifact_sha256=receipt["artifact_sha256"], p_over=chance, p_under=1-chance, p_push=0.0)})
    directory = root / "nhl"
    directory.mkdir()
    doc = {"schema": member.SCHEMA, "sport": "nhl", "built_at": NOW.isoformat(), "feeds": {}, "rows": rows}
    (directory / member.SNAPSHOT_NAME).write_text(json.dumps(doc), encoding="utf-8")
    return doc


def read(root, **switches):
    status, body = member.board(root, "nhl", {**ENV, **switches}, now=NOW)
    assert status == 200
    return body, [r["policy"] for r in json.loads(body)["rows"]]


def replace_cut(path, cut):
    # An atomic deploy may preserve both byte length and mtime.
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["passing"][0]["min_chance"] = cut
    new = path.with_suffix(".new")
    new.write_text(json.dumps(doc), encoding="utf-8")
    old = path.stat()
    os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
    new.replace(path)


def test_warm_switch_withdrawal_preserves_original_snapshot(tmp_path, passing):
    doc = snapshot(tmp_path, .64)
    warm, [graded] = read(tmp_path)
    assert graded["letter"] == "A-" and graded["stake_units"] == .5 and graded["slip_ok"]
    assert read(tmp_path)[0] is warm
    off, [hidden] = read(tmp_path, SPORTS_NHL_GRADES="0")
    assert hidden == member._withheld(graded)
    assert read(tmp_path, SPORTS_NHL_GRADES="OFF")[0] is off
    assert member.read_snapshot(tmp_path, "nhl", NOW) == doc
    assert read(tmp_path)[1] == [graded]


def test_recheck_minimum_for_each_row_without_upgrading_on_read(tmp_path, passing):
    doc = snapshot(tmp_path, .64, .36, .7, .75, .56)
    warm, policies = read(tmp_path)
    assert policies[1]["chosen_side"] == "under"
    assert policies[-1]["letter"] == "Lean"
    replace_cut(passing, .7)
    expected = [member._withheld(pol) if i < 2 else pol for i, pol in enumerate(policies)]
    assert [r["policy"] for r in member.regate(doc, ENV)["rows"]] == expected
    tightened, current = read(tmp_path)
    assert tightened is not warm and current == expected
    assert read(tmp_path)[0] is tightened
    assert member.read_snapshot(tmp_path, "nhl", NOW) == doc


def test_same_size_table_replacement_then_removal(tmp_path, passing):
    snapshot(tmp_path, .64)
    warm, [graded] = read(tmp_path)
    replace_cut(passing, .71)
    changed, [policy] = read(tmp_path)
    assert changed is not warm and policy == member._withheld(graded)
    replace_cut(passing, .57)
    assert read(tmp_path)[1] == [graded]
    passing.unlink()
    assert read(tmp_path)[1] == [member._withheld(graded)]


def test_read_never_promotes_a_stored_lean_or_withheld_row(tmp_path, passing):
    replace_cut(passing, .7)
    doc = snapshot(tmp_path, .64, .64)
    first = doc["rows"][0]["policy"]
    assert first["letter"] == "Lean"
    doc["rows"][1]["policy"] = member._withheld(first)
    replace_cut(passing, .57)
    assert member.regate(doc, ENV) == doc


def test_rotation_during_encoding_does_not_publish_a_mixed_board(tmp_path, passing, monkeypatch):
    original = snapshot(tmp_path, .64)["rows"][0]["policy"]
    encode = member._canon

    def rotate(doc):
        result = encode(doc)
        replace_cut(passing, .71)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(member, "_canon", rotate)
        assert read(tmp_path)[1] == [member._withheld(original)]
    assert "nhl" not in member._BOARD
    assert read(tmp_path)[1] == [member._withheld(original)]


@pytest.mark.parametrize("bad", [None, True, "0.64", float("nan"), 1.1])
def test_invalid_stored_chance_cannot_keep_a_grade(tmp_path, passing, bad):
    doc = snapshot(tmp_path, .64)
    pol = doc["rows"][0]["policy"]
    pol["chosen_p"] = bad
    assert member.regate(doc, ENV)["rows"][0]["policy"] == member._withheld(pol)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")

"""Private Auto-build screen inputs. No member fields or invented historical proof."""
import json

import pytest

import autobuild_entry as gate
import autobuild_log as log
from tests.test_autobuild_receipt_1215 import page, slip


def draft(q, **flags):
    doc = slip()
    for leg in doc["legs"]:
        leg.update(rank_p=q, multiplier=1.0, **flags)
    return doc


def test_exact_rank_separates_opposite_decisions_at_the_same_rounded_rank(tmp_path, monkeypatch):
    path = tmp_path / "receipts"
    monkeypatch.setenv("AUTOBUILD_LOG", "1")
    # 3.5 * q squared is just under or over one. Four decimals give the same value.
    a, b = draft(.534520), draft(.534525)
    assert log.record(path, "a", {}, [a, b, b]) == 2
    rows = page(path)
    assert len(rows) == 2 and rows[0]["id"] != rows[1]["id"]
    for row, original, ok in zip(rows, (a,b), (False,True)):
        legs = row["legs"]
        assert row["source"] == "autobuild" and row["used"]["origin"] == "generate"
        assert row["payout_status"] == "not_recorded" and row["member"] is None
        for leg in legs:
            assert leg["rank_p"] == .5345
            assert leg["rank_p_exact"] == original["legs"][0]["rank_p"]
            assert leg["board"] is leg["unpriced"] is leg["market_decided"] is False
        restored = [dict(leg, rank_p=leg["rank_p_exact"]) for leg in legs]
        assert gate.Screen("underdog", "standard", 2, restored).accepts(restored) is ok


def test_origin_and_basis_survive_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOBUILD_LOG", "1")
    path = tmp_path / "receipts"
    base = draft(.57)
    cases = [base, draft(.57, market_decided=True), draft(.57, board=True), draft(.57, unpriced=True)]
    assert log.record(path, "a", {}, cases, source="generate") == 4
    assert log.record(path, "a", {}, [base], source="ev-slips") == 1
    log._SEEN.clear()
    log._SEEDED.clear()
    assert log.record(path, "b", {}, cases, source="generate") == 0
    assert log.record(path, "b", {}, [base], source="ev-slips") == 0
    audit = page(path)
    assert len(audit) == len({s["id"] for s in audit}) == 5
    assert [s["used"]["origin"] for s in audit] == ["generate"]*4 + ["ev-slips"]
    for row, field in zip(audit[1:4], ("market_decided", "board", "unpriced")):
        assert row["legs"][0][field] is True


@pytest.mark.parametrize("source", [None, "generate", "ev-slips", "private-origin", {"extra": "private-origin"}])
def test_legacy_identity_origin_allowlist_and_missing_precision(tmp_path, source):
    path = tmp_path / "receipts"
    old = dict(draft(.61), v="abl-1", source=source, decision_id="unchanged", at="a")
    path.write_text(json.dumps(old)+"\n", encoding="utf-8")
    before = path.read_bytes()
    row, = page(path)
    assert path.read_bytes() == before and row["id"] == "unchanged" and row["source"] == "autobuild"
    assert row["used"].get("origin") == (source if source in ("generate","ev-slips") else None)
    assert not {"rank_p_exact","market_decided","board","unpriced"}.intersection(row["legs"][0])
    assert "private-origin" not in json.dumps(row)


def test_audit_read_does_not_echo_malformed_screen_fields(tmp_path):
    path = tmp_path / "receipts"
    leg = draft(.57, market_decided=True, board=False, unpriced=False, rank_p_exact=.57)
    leg["legs"][0].update(board={"secret":"do-not-echo"})
    leg["legs"][1].update(rank_p_exact=.59)
    path.write_text(json.dumps(dict(leg, at="a"))+"\n",encoding="utf-8")
    row, = page(path)
    assert "do-not-echo" not in json.dumps(row)
    assert all("rank_p_exact" not in x for x in row["legs"])

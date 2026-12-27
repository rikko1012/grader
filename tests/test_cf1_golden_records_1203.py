"""cf-1 golden replay, workspace half (review 2026-12-03, finding 6): workspace_sports.record_of + the card's "Behind the
grade" block for every NBA quote of the golden board subset, sha256 per item (sports/tests/fixtures/cf1_golden_a11d011d.json).
No sports import (test_sports_isolation).

After #110 (pb-2, review 2026-12-03 step 1): on main's own compact quotes, x and the card equal main byte for byte and each
record differs from main's by exactly one added key, scout.chance_basis = "incl_push" (every row carries its probability
basis); on the branch's own compact quotes, every item equals the regenerated, reviewed branch golden
(sports/tests/fixtures/n4push_golden_nba_branch.json; GOLDEN_DIFF.md in repairs_1203b/n4push)."""
import pytest
import hashlib
import json
from pathlib import Path

from tests import cf1_golden_records as recs

FIX = json.loads((Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "cf1_golden_a11d011d.json")
                 .read_text(encoding="utf-8"))
BR = json.loads((Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "n4push_golden_nba_branch.json")
                .read_text(encoding="utf-8"))


def _h(x):
    # sweep-1212: the held-row label was reworded "Research estimate" -> "Model estimate" (owner wording); the reviewed goldens
    # predate it, so the label is mapped back and every other byte is still compared
    s = json.dumps(x, sort_keys=True, separators=(",", ":"), default=str).replace('"Model estimate"', '"Research estimate"')
    return hashlib.sha256(s.encode()).hexdigest()[:20]


def _plain(rec):
    """lp-1 (2026-12-24): a chance made with book prices also names their count, scout.validation.books; the goldens predate it. That one key
    is checked and taken out, every other byte is still compared."""
    v = (rec.get("scout") or {}).get("validation") or {}
    if "books" in v:
        assert v["books"] == rec["market_chance"]["sources"] > 0
        rec = dict(rec, scout=dict(rec["scout"], validation={k: x for k, x in v.items() if k != "books"}))
    return rec


def test_nba_records_on_mains_quotes_differ_from_main_only_by_the_basis_key(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # the Dec 3 golden was captured under ua-1
    b = FIX["boards"]["nba"]
    ms = [dict(m, q=g["q"], kn=g["kn"]) for m, g in zip(b["markets"], FIX["golden"]["nba"]["quotes"])]
    out = recs.run(json.loads(json.dumps(b)), json.loads(json.dumps(ms)))
    gold = FIX["golden_records_nba"]
    assert sorted(out) == sorted(gold)
    for k in ("x", "cards"):
        assert [_h(x) for x in out[k]] == gold[k], k
    based = 0
    for rec, want in zip(out["records"], gold["records"]):
        sc = rec.get("scout")
        if sc is not None and "chance_basis" in sc:
            assert sc["chance_basis"] == "incl_push" and "shown" not in sc      # this subset: half lines only
            rec = dict(rec, scout={k: v for k, v in sc.items() if k != "chance_basis"})
            based += 1
        assert _h(_plain(rec)) == want
    assert len(gold["records"]) == sum(len(m["q"]) for m in ms) >= 20 and based == len(gold["records"])


def test_nba_records_x_and_cards_are_byte_identical_to_the_reviewed_branch_golden(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # the Dec 3 golden was captured under ua-1
    b = FIX["boards"]["nba"]
    ms = [dict(m, q=g["q"], kn=g["kn"]) for m, g in zip(b["markets"], BR["golden_nba"]["quotes"])]
    out = recs.run(json.loads(json.dumps(b)), json.loads(json.dumps(ms)))
    gold = BR["golden_records_nba"]
    assert sorted(out) == sorted(gold) and BR["main_sha"] == FIX["main_sha"]
    # Auto-build now retains the original price veto and cap privately.
    # Require both exact sets of fields before comparing the old wire hashes.
    signals = [q["x"] for m in ms for q in m["q"]]
    private = [dict(x) for x in out["x"]]
    assert len(signals) == len(private) == len(gold["x"])
    for i in (16, 18, 21):
        assert signals[i]["pe"] is False and out["records"][i]["scout"]["no_stake"] == "no_edge"
        assert private[i].pop("pe") is False
    for i in (17, 19, 20):
        assert private[i].pop("gen_hold") == signals[i]["b"] == "cap"
    assert [_h(x) for x in private] == gold["x"]
    assert [_h(_plain(x)) for x in out["records"]] == gold["records"]
    assert [_h(x) for x in out["cards"]] == gold["cards"]


def test_binding_default_changes_only_the_thirteen_legacy_stakes_and_their_wording(monkeypatch):
    """Exact paired replay against BOTH frozen goldens. Holds and all other fields must match."""
    from workspace_sports import UA_REASON

    for src in (FIX["golden"]["nba"], BR["golden_nba"]):
        def replay():
            b = FIX["boards"]["nba"]
            ms = [dict(m, q=g["q"], kn=g["kn"]) for m, g in zip(b["markets"], src["quotes"])]
            return recs.run(json.loads(json.dumps(b)), json.loads(json.dumps(ms)))

        monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
        expected = replay()
        monkeypatch.delenv("SCOUT_UNITS_ALL")
        actual = replay()
        saved = []
        for rec, card in zip(expected["records"], expected["cards"]):
            sc = rec["scout"]
            if not sc.get("units"):
                continue
            assert sc.pop("units_model") == 0 and sc["stake_reason"] == UA_REASON
            assert sc["units"] == card["stake"]["units"] and card["stake"]["rule"] == UA_REASON
            saved.append(sc["units"])
            sc.update(units=0, stake_reason="Stakes remain 0.")
            sc["validation"]["detail"] = "Grader grade. Stakes remain 0."
            card["stake"].update(units=0, rule="Stakes remain 0.")
        assert sorted(saved) == [0.5] * 11 + [1.0] * 2
        assert actual == expected


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")

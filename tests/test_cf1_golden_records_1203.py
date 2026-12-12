"""cf-1 golden replay, workspace half (review 2026-12-03, finding 6): workspace_sports.record_of + the card's "Behind the
grade" block for every NBA quote of the golden board subset, sha256 per item (sports/tests/fixtures/cf1_golden_a11d011d.json).
No sports import (test_sports_isolation).

After #110 (pb-2, review 2026-12-03 step 1): on main's own compact quotes, x and the card equal main byte for byte and each
record differs from main's by exactly one added key, scout.chance_basis = "incl_push" (every row carries its probability
basis); on the branch's own compact quotes, every item equals the regenerated, reviewed branch golden
(sports/tests/fixtures/n4push_golden_nba_branch.json; GOLDEN_DIFF.md in repairs_1203b/n4push)."""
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


def test_nba_records_on_mains_quotes_differ_from_main_only_by_the_basis_key():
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
        assert _h(rec) == want
    assert len(gold["records"]) == sum(len(m["q"]) for m in ms) >= 20 and based == len(gold["records"])


def test_nba_records_x_and_cards_are_byte_identical_to_the_reviewed_branch_golden():
    b = FIX["boards"]["nba"]
    ms = [dict(m, q=g["q"], kn=g["kn"]) for m, g in zip(b["markets"], BR["golden_nba"]["quotes"])]
    out = recs.run(json.loads(json.dumps(b)), json.loads(json.dumps(ms)))
    gold = BR["golden_records_nba"]
    assert sorted(out) == sorted(gold) and BR["main_sha"] == FIX["main_sha"]
    for k in sorted(gold):
        assert [_h(x) for x in out[k]] == gold[k], k

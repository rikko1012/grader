"""rc-1 role-change guard, workspace half (no sports import): the member record and the card of a quote the snapshot marked
rc-1 (sports/tests/test_rc1_role_change_1203.py proves the snapshot emits exactly main's x plus gr Lean / gr0 / cr rc-1 /
rcp / mw) read the cf-1 channel: grade Lean, 0U with "Stakes remain 0.", no letter band on the card. Main's own quotes
(fixtures rc1_golden_main_8ada5c25.json) give the same rows as A 1U - the workspace code is unchanged, this pins the
contract the guard relies on."""
import json
from pathlib import Path

from tests import cf1_golden_records as recs

FIX = json.loads((Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "rc1_golden_main_8ada5c25.json")
                 .read_text(encoding="utf-8"))
RC_RIDS = {"offer:prizepicks:rc1:rc_under_a:0", "offer:underdog:rc1:rc_under_a:1", "offer:prizepicks:rc1:rc_under_rec:2",
           "offer:underdog:rc1:rc_over:3", "offer:betrivers:rc1:rc_book:4"}
RC_WHY = "Shown as Lean: Grader's chance on this side is 90% or higher, not counting pushes"   # = sports board_view.RC_WHY


def _markets(patch):
    b = FIX["board_nfl"]
    ms = []
    for m, g in zip(b["markets"], FIX["golden"]["nfl"]["quotes"]):
        q = json.loads(json.dumps(g["q"]))
        if patch:
            for cq in q:
                if cq["r"] in RC_RIDS:
                    cq["x"] = dict(cq["x"], gr="Lean", gr0="A", cr="rc-1", rcp=cq["x"]["pl"], mw=RC_WHY)
        ms.append(dict(m, q=q, kn=g["kn"]))
    return b, ms


def _by_rid(out, ms):
    rids = [cq["r"] for m in ms for cq in m["q"]]
    return {r: (rec, x, card) for r, rec, x, card in zip(rids, out["records"], out["x"], out["cards"])}


def test_main_quotes_show_the_role_change_rows_as_staked_letters(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    b, ms = _markets(False)
    got = _by_rid(recs.run(json.loads(json.dumps(b)), ms), ms)
    for r in RC_RIDS:
        sc = got[r][0]["scout"]
        assert sc["grade"] == "A" and sc["side"] in ("over", "under"), r


def test_rc1_quotes_are_a_lean_with_no_stake_and_no_band(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    b, ms0 = _markets(False)
    b1, ms1 = _markets(True)
    base = _by_rid(recs.run(json.loads(json.dumps(b)), ms0), ms0)
    got = _by_rid(recs.run(json.loads(json.dumps(b1)), ms1), ms1)
    for r in got:
        if r not in RC_RIDS:
            assert got[r] == base[r], r                  # every other quote: the same record, x and card
            continue
        sc, sc0 = got[r][0]["scout"], base[r][0]["scout"]
        assert sc["grade"] == "Lean" and sc["side"] == sc0["side"] and sc["p_side"] == sc0["p_side"]
        assert sc["projection"] == sc0["projection"]
        assert sc["units"] == 0 and sc["stake_reason"] == "Stakes remain 0.", r
        assert got[r][1]["cr"] == "rc-1"
        card = got[r][2]                                 # the card: a Lean with no chance band, no calibration wording
        assert card.get("lean", "").startswith("Lean ") and "letter" not in card, r
        assert "upper" not in (card.get("letter_rule") or {}) and "calibrat" not in json.dumps(card).lower(), r

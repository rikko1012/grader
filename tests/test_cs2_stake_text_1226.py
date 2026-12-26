"""Card explanations must refer to the same units as the member badge."""
import copy
import json

import pytest

import grade_every as g
from tests.test_cs2_payout_evidence_1226 import case
from tests.test_standard_line_1223 import defaults, on  # noqa: F401


def _regular(book="underdog"):
    doc = case(.554, "B-", multiplier=1., units=0.)
    doc["record"]["offer"]["platform"] = book
    doc["record"]["scout"]["stake_reason"] = "No stake on this grade."
    doc["grade_inputs"]["stake"]["rule"] = "No stake on this grade."
    return doc


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_default_price_updates_only_stale_rule_with_current_member_stake(book):
    doc = _regular(book)
    before = copy.deepcopy(doc)
    out = json.loads(g._card("cs2", json.dumps(doc).encode()))
    s = out["record"]["scout"]
    assert s["units"] == .5 and s["units_model"] == 0 and s["grade"] == "B-"
    assert out["grade_inputs"]["stake"] == dict(before["grade_inputs"]["stake"], units=.5, rule=s["stake_reason"])
    assert "No stake" not in s["stake_reason"]
    assert out["grade_inputs"]["letter_rule"] == before["grade_inputs"]["letter_rule"]
    assert doc == before


@pytest.mark.parametrize("has_rule", [True, False])
def test_an_unlettered_lean_keeps_its_side_and_uses_the_displayed_units(has_rule):
    doc = _regular()
    doc["record"]["scout"]["grade"] = None
    e = doc["grade_inputs"]
    if not has_rule:
        e["stake"] = {"units": 0.}
    e.pop("letter")
    e["lean"] = "Lean Over"
    e["letter_rule"] = {"label": "Lean Over"}
    out = json.loads(g._card("cs2", json.dumps(doc).encode()))
    assert out["record"]["scout"]["units_model"] == 0
    assert out["grade_inputs"]["stake"]["units"] == out["record"]["scout"]["units"] == .5
    assert out["grade_inputs"]["stake"]["rule"] == "A Lean carries 0.5U."
    assert out["grade_inputs"]["lean"] == "Lean Over"
    assert "letter" not in out["grade_inputs"]


@pytest.mark.parametrize("change", ["caution", "missing", "other_side", "zero", "hold", "reason", "different_letter", "different_stake", "block", "modeled", "alternate"])
def test_no_stale_rule_correction_without_an_exact_match(change):
    doc = _regular()
    r = g.view(doc["record"])
    s, e = r["scout"], doc["grade_inputs"]
    if change == "caution":
        e["stake"]["rule"] = "TAPE FIGHT - recent results conflict"
    if change == "missing":
        e.pop("stake")
    if change == "other_side":
        e["side"] = "under"
    if change == "zero":
        s["units"] = 0
    if change == "hold":
        e["hold"] = {"reasons": ["Held"]}
    if change == "reason":
        s["stake_reason"] = "Other reason"
    if change == "different_letter":
        e["letter"] = "B"
    if change == "different_stake":
        e["stake"]["units"] = .75
    if change == "block":
        s["no_stake"] = True
    if change == "modeled":
        s["units_model"] = .1
    if change == "alternate":
        s["std"] = {"grade": "B-"}
    before = copy.deepcopy(doc)
    g._cs2_payout_evidence(doc, r)
    assert doc == before

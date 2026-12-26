"""Price-adjusted CS2 grades on a card must have one explanation and one displayed stake."""
import copy
import json

import pytest

import card_grade_inputs as inputs
import grade_every as g
from tests.test_standard_line_1223 import at, defaults, on, own  # noqa: F401


def case(chance=.617, grade="B", side="over", multiplier=.91, units=0., sport="cs2"):
    sc = own(chance, grade, side=side, units=units, stake_reason="FORM FIGHT - recent form disagrees")
    row = at(1, 15.5, "underdog", sport=sport, stat="hs", period="maps12", scout=sc,
             **{side: multiplier})
    detail = inputs._head(sport, row)
    detail["factors"] = [{"label":"Role", "value":"Rifle", "live":True}]
    return {"record":row, "forecast":{"grade":grade, "p_side":chance},
            "grade_inputs":detail, "books":[], "history":{"games":[{"value":16}]}}


@pytest.mark.parametrize("side", ["over", "under"])
@pytest.mark.parametrize("chance,grade,want", [(.617,"B","B-"), (.57,"B-","Lean"), (.76,"A","A-")])
def test_evidence_uses_the_final_letter_and_units_and_keeps_the_actual_chance(side, chance, grade, want):
    doc = case(chance, grade, side)
    original = json.dumps(doc).encode()
    shown = json.loads(g.card_body("cs2","underdog","o1",original))
    s, evidence = shown["record"]["scout"], shown["grade_inputs"]
    assert s["grade"] == want == shown["forecast"]["grade"]
    word = "Lean " + side.title() if want == "Lean" else want
    assert evidence.get("letter", evidence.get("lean")) == word
    assert evidence["letter_rule"] == {"label": word, "basis":"payout"}
    assert evidence["stake"]["units"] == s["units"] and "band_units" not in evidence["stake"]
    assert g.PAYS_LESS in evidence["stake"]["rule"] and "FORM FIGHT" in evidence["stake"]["rule"]
    assert evidence["chance"] == s["p_side"] == chance
    assert evidence["factors"] == doc["grade_inputs"]["factors"]
    assert shown["history"] == doc["history"] and original == json.dumps(doc).encode()
    assert json.loads(g.card_body("cs2","underdog","o1",original)) == shown


@pytest.mark.parametrize("correction", [
    {"side":"under"}, {"line":14.5}, {"chance":.615}, {"projection":8.5}, {"sport":"lol"}
])
def test_another_offer_cannot_inherit_the_payout_explanation(correction):
    doc = case()
    doc["grade_inputs"].update(correction)
    out = json.loads(g._card("cs2",json.dumps(doc).encode()))
    assert out["record"]["scout"]["grade"] == "B-"
    assert out["grade_inputs"] == doc["grade_inputs"]


@pytest.mark.parametrize("change", ["full", "better", "off", "same", "absent", "held"])
def test_other_inputs_are_not_rewritten(change,monkeypatch):
    doc = case(.58 if change == "same" else .617, "B-" if change == "same" else "B",
               multiplier={"full":1., "better":1.05, "same":.96}.get(change,.91), units=.5)
    if change == "off":
        monkeypatch.setenv("SCOUT_LETTER_PAYS","0")
    if change == "absent":
        doc.pop("grade_inputs")
    if change == "held":
        doc["record"]["scout"]["letter_held"] = True
    before = copy.deepcopy(doc)
    out = json.loads(g._card("cs2",json.dumps(doc).encode()))
    assert out.get("grade_inputs") == before.get("grade_inputs")


def test_malformed_optional_reasons_do_not_lose_the_adjusted_badge():
    doc = case()
    shown = g.view(doc["record"])
    shown["scout"]["stake_reason"] = {"text": "other"}
    doc["grade_inputs"]["stake"] = {"rule": []}
    g._cs2_payout_evidence(doc, shown)
    assert doc["grade_inputs"]["letter"] == "B-"
    assert doc["grade_inputs"]["stake"]["rule"].startswith(g.PAYS_LESS)

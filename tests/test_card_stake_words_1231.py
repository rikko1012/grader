"""A line without a stake says why in plain words. Only a line with a hold says the model has a hold on it (cards audit, Dec 31, 2026)."""
import pytest

import offer_sizing
from tests.test_offer_sizing_1226 import on, pick  # noqa: F401  (the autouse switch of that file)


def stake(rec, original=None):
    s = offer_sizing.apply(rec, original)["scout"]
    assert s["units"] == 0 and s["stake_reason"].count("Stake 0U.") == 1
    return s["stake_reason"]


def test_a_read_again_line_keeps_the_reason_that_decided_it():
    said = stake(pick())
    assert "57.7%" in said
    again = pick(no_stake="entry_price", stake_reason=said)
    assert "has a hold" not in stake(again) and "57.7%" in stake(again)
    r = pick(no_stake="price_pending")
    r["offer"]["over"].pop("payout", None)
    r["offer"]["platform"] = "sleeper"
    assert stake(r) == offer_sizing.PRICE_PENDING + " Stake 0U."


def test_a_price_sentence_is_never_carried_to_another_offer():
    told = pick("underdog", p=.60, no_stake="entry_price", stake_reason="PrizePicks Power 2-pick needs 57.7% per pick. Stake 0U.")
    assert stake(told) == "Research only. Stake 0U."


@pytest.mark.parametrize("own,said", [
    ("The model allocated 0U to this line. Stake 0U.", "The model allocated 0U to this line. Stake 0U."),
    ("Too close to the line", "Too close to the line. Stake 0U."),
    ("The model has a hold on this offer. Stake 0U.", "Research only. Stake 0U."),
    (None, "Research only. Stake 0U."),
    ("A Lean carries 0.5U. Stake 0U.", "Research only. Stake 0U."),
    ("Grade C carries 0.5U.", "Research only. Stake 0U."),
    ("D: the only side offered is less likely than not. Smallest stake. Stake 0U.", "Research only. Stake 0U."),
    ("Stake 0U · new model", "Research only. Stake 0U."),
])
def test_its_own_reason_or_research_only(own, said):
    assert stake(pick(no_stake="model_hold", stake_reason=own)) == said


def test_only_a_hold_says_it_has_one():
    held = pick(hold={"short": "Lineup", "reason": "The lineup changed."}, no_stake="model_hold")
    assert stake(held) == "The model has a hold on this offer. Stake 0U."

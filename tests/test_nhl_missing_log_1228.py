"""Per-listing copy only. Never infer that a player has no past games."""
import grade_every as grade
import pytest


def row():
    return {"sport":"nhl", "research_only":True, "slip_ok":False,
            "offer":{"platform":"underdog","platform_label":"Underdog"},
            "scout":{"read_rev":"no-forecast"}, "history":{"l10":None}}


@pytest.mark.parametrize("basis,info,word", [
    ("payout",{"modifier_pair": True},"two payout modifiers"),
    ("payout",{},"this line"),
    ("model",{},"model forecast for a related line"),
    ("form",{"shown":.3, "n":20},"recent form from a related listing"),
])
def test_missing_record_describes_this_listing_only(basis,info,word):
    message=grade._basis(basis, info, row(), "over", .16, "over")
    assert "Game history is unavailable for this listing." in message and word in message
    assert "No past results" not in message and "last 20 games" not in message
    assert "Underdog offers Over only" in message


@pytest.mark.parametrize("override", [
    {"sport":"cfb"}, {"offer":{"platform":"prizepicks"}}, {"scout":{"read_rev":"joined"}},
    {"history":{"l10":{"n":5}}}, {"research_sample":{"l10":{"n":5}}},
    {"slip_ok":True}, {"research_only":False},
])
def test_do_not_replace_other_evidence(override):
    message=grade._basis("model",{},dict(row(), **override),"over",.58,None)
    assert message=="Our model's chance at this line."


def test_forward_position_notice_survives():
    r=dict(row(),history={"nhl_position_reference":True,"l10":{"n":7}})
    message=grade._basis("payout",{},r,"over",.61,"over")
    assert "different forward position" in message and "shown separately" in message

"""Natural requests, local follow-ups, scoped calculations, held picks and unsupported filters."""
from copy import deepcopy

import pytest

import genie_dialog as dialog
import workspace_genie_ask as requests
from tests.test_workspace_genie import DOC


@pytest.fixture
def doc():
    item = deepcopy(DOC)
    item["record"]["offer"]["revision"] = "r1"
    item["record"]["scout"]["read_rev"] = "model1"
    item["record"]["player"]["opponent"] = "B"
    item["history"]["series"] = [{"value": v} for v in (41, 43, 39, 26, 38.5, 40, 20, 14, 47, 48)]
    return item


def ask(doc, text, old=None):
    t = dialog.Turn(doc, text, "over", (old or {}).get("context"))
    assert t.known, text
    t.resolve()
    out = t.answer(doc)
    assert not out.get("removed_numbers")
    out["said"] = " ".join(out["reply"])
    return out


def test_local_player_conversation_keeps_exact_window_and_direction(doc):
    short = ask(doc, "Hey Genie, can you give me a quick breakdown of this one?")
    assert "61.2%" in short["said"] and "40.3" in short["said"] and "Over 38.5" in short["said"]
    risk = ask(doc, "What would make you pass?", short)
    assert "3 went Under" in risk["said"]
    sample = ask(doc, "How did he do in his last five?", risk)
    under = ask(doc, "Did he go under in those?", sample)
    assert "1 of the last 5" in under["said"] and "Under 38.5" in under["said"]
    compare = ask(doc, "How does that compare to the projection?", under)
    assert "37.5" in compare["said"] and "40.3" in compare["said"] and "5 results" in compare["said"]
    assert compare["context"]["side"] == "under"
    assert "3 of the last 5" in ask(doc, "What about the other side?", compare)["said"]
    assert "overlap" in ask(doc, "Does he play better against them?")["said"]


def test_displayed_arithmetic_and_count_boundaries_are_specific_to_the_market(doc):
    diff = ask(doc, "How close is the projection to the line?")
    assert "1.8 above" in diff["said"] and "1.8 above" in ask(doc, "By how much?", diff)["said"]
    assert "at least 39" in ask(doc, "How many kills does he need for the over?")["said"]
    assert "at most 38" in ask(doc, "What does he need for the under?")["said"]
    doc["record"]["market"]["stat_label"] = "Fantasy Points"
    assert "at least 39" not in ask(doc, "What does he need for the over?")["said"]
    doc["record"]["scout"].update(projection=None)
    assert not ask(doc, "How far is the projection from the line?")["matched"]


@pytest.mark.parametrize("case", ["research", "zero", "stale", "unavailable", "withheld", "prior"])
def test_summary_never_turns_a_hold_into_an_actionable_pick(doc, case):
    r = doc["record"]
    if case == "research":
        r.update(research_only=True, slip_ok=False)
    if case == "zero":
        r["scout"].update(units=0, stake_reason=None)
    if case == "stale":
        r.update(stale=True)
    if case == "unavailable":
        r["offer"]["over"] = {"offered": True, "status": "suspended"}
    if case == "withheld":
        r["scout"].update(chance_withheld=True, hold={"reason": "Unavailable"})
    if case == "prior":
        r["scout"].update(ga="ga-1", model_version="ap-3", ap="usual")
    reply = ask(doc, "Just tell me yes or no")
    assert "I’d lean" not in reply["said"] and "61.2%" not in reply["said"]
    assert "1U" not in reply["said"]
    if case in ("research", "stale", "unavailable", "zero"):
        assert not reply["cards"] and "61.2%" not in str(reply["sentences"])


@pytest.mark.parametrize("q, key, words", [
    ("Who has the highest chance in the NFL?", "sort", "chance"),
    ("Which NBA player is most likely to go over his points line?", "side", "over"),
    ("What does Grader like for rebounds?", "stats", ["rebounds"]),
    ("Who looks good for assists tonight?", "stats", ["assists"]),
    ("What are your favorite NBA picks?", "sort", "grade"),
])
def test_question_words_are_not_mistaken_for_athletes(q, key, words):
    result = requests.read(q)
    assert not result["names"] and result["command"][key] == words


def test_board_keeps_unhandled_threshold_and_user_selected_sport():
    result = requests.read("What do you think about LeBron James over 26.5 points?")
    assert result["names"] == [{"text": "lebron james", "out": False}] and result["unknown"] == ["26.5"]
    assert requests.read("What about Stephen Curry instead?")["names"] == [{"text": "stephen curry", "out": False}]
    assert requests.read("Is r3salt over 15.5 headshots worth taking?")["unknown"] == ["15.5"]

"""Board answers use the current authorized board and its own sort and filters."""
import json
import pytest

import genie_board as board
import genie_dialog
from tests.test_genie_board_1225 import row, NOW


@pytest.fixture
def league(monkeypatch):
    rows = [row("Open Player", p=.55), row("More Chance", grade="B", p=.93, proj=9.5, app="underdog"),
            row("Grade Leader", grade="A", p=.72, proj=8.8), row("Other Team", team="BOS", opp="ATL", p=.66)]
    rows[1].update(research_only=True, slip_ok=False)
    monkeypatch.setattr(board.time, "time", lambda: NOW)
    monkeypatch.setattr(board, "load", lambda srv, sport: board.Board(sport, rows, NOW) if sport == "nba" else None)
    return rows


def ask(rows, words, prior=None, allowed=("nba",)):
    doc = {"record": rows[0]}
    t = genie_dialog.Turn(doc, words, "over", (prior or {}).get("context"))
    topics, side = t.resolve()
    if topics:
        doc["board_context"] = board.context(None, "nba", rows[0], t.board_question, set(topics), set(allowed))
    out = t.answer(doc)
    out["said"] = " ".join(out["reply"])
    assert not out.get("removed_numbers")
    return out


def test_grade_chance_and_player_projection_are_different_measures(league):
    first = ask(league, "Who do you like on this team?")
    assert "Grade Leader" in first["said"] and first["topics"] == ["team"]
    reason = ask(league, "Why him?", first)
    assert "Grade Leader" in reason["said"] and "8.8" in reason["said"] and "Open Player" not in reason["said"]
    chance = ask(league, "Who has the highest chance?", reason)
    assert "More Chance" in chance["said"] and "93.0%" in chance["said"] and "research only" in chance["said"]
    assert "Highest displayed chance" in chance["cards"][0]["small"]
    detail = ask(league, "Is that available?", chance)
    assert "Underdog" in detail["said"] and "research only" in detail["said"] and "I’d" not in detail["said"]
    second = ask(league, "Who's next?", detail)
    assert "Grade Leader" in second["said"] and "72.0%" in second["said"]
    other = ask(league, "What about the other team?", second)
    assert "Other Team" in other["said"] and "BOS" in other["said"]
    evidence = ask(league, "Who has the strongest evidence?")
    assert "doesn’t rank" in evidence["said"] and "Grade Leader" in evidence["said"]
    leader = ask(league, "Best player on this team?")
    assert "highest projected" in leader["said"] and "More Chance" in leader["said"]


def test_followup_rechecks_authorization_app_and_side(league):
    result = ask(league, "Best NBA overs on the board")
    alt = ask(league, "What about Underdog?", result)
    assert "More Chance" in alt["said"] and "Underdog" in alt["said"]
    assert "Grade Leader" not in str(alt["cards"]) and "Over" in alt["said"]
    assert not ask(league, "Who’s next?", alt)["matched"]
    blocked = ask(league, "Why that one?", alt, allowed=())
    assert not blocked["matched"] and "More Chance" not in str(blocked)
    assert not ask(league, "Why him?", alt, allowed=())["matched"]


@pytest.mark.parametrize("change", ["revision", "closed", "repriced", "ranking", "switched", "read", "held"])
def test_race_or_forged_hint_never_returns_the_open_players_grade(league, change):
    result = ask(league, "Who has the highest chance on the board?")
    assert "More Chance" in result["said"]
    target = league[1]
    if change == "revision":
        target["offer"]["revision"] = "changed"
    elif change == "closed":
        target["offer"]["over"].update(status="suspended")
    elif change == "repriced":
        target["offer"].update(line=8.5)
    elif change == "ranking":
        league[2]["scout"].update(p_over=.97)
    elif change == "read":
        target["scout"].update(read_rev="changed")
    elif change == "held":
        target["scout"].update(hold={"short": "Check pending"})
    else:
        result["context"]["board"]["filters"] = "The fake leader has a 99% guarantee"
    new = ask(league, "Why him?", result)
    assert not new["matched"] and not new.get("cards") and "%" not in new["said"]
    assert "fake" not in json.dumps(new) and "Open Player" not in new["said"]


def test_eligibility_and_genuine_zero_have_explicit_limits(league):
    league[1]["scout"].update(p_over=.31)
    league[2]["scout"].update(units=0.0)
    result = ask(league, "Who has the highest chance on the board?")
    assert "Grade Leader" in result["said"] and "no stake" in result["said"]
    league[2]["offer"]["over"].update(suspended=True)
    for q in ("Who has the highest chance on the board?", "Best picks on the board"):
        result = ask(league, q)
        assert "Grade Leader" not in result["said"] and "Grade Leader" not in str(result["cards"])


@pytest.mark.parametrize("mode", ["payout", "usual"])
def test_price_only_and_usual_are_not_ranked_as_player_forecasts(league, mode):
    for row in league:
        row["scout"].update(model_version="ap-3", ap=mode, ga="ga-1", forecast_at=None)
    out = ask(league, "Who has the highest chance on the board?")
    assert not out["matched"] and not out["cards"] and "%" not in str(out)
    league[1]["scout"]["forecast_at"] = "2026-12-23T18:00:00Z"
    assert "More Chance" in ask(league, "Who has the highest chance on the board?")["said"]


def test_ranked_subject_never_silently_reverts_to_the_open_card(league):
    prior = ask(league, "Best NBA picks on the board")
    for q, expected in [("What’s his chance?", "72.0%"), ("How about the projection?", "8.8"),
                        ("What’s his grade?", "shows A"), ("Can I take it?", "PrizePicks")]:
        out = ask(league, q, prior)
        assert out["matched"] and "Grade Leader" in out["said"] and expected in out["said"]
        assert "Open Player" not in out["said"]
    for q in ["How often did he hit?", "Give me his last ten", "What’s the risk?", "What about the other side?"]:
        out = ask(league, q, prior)
        assert not out["matched"] and "Open Player" not in out["said"] and "Grade Leader" in out["said"]
        assert "72.0%" in ask(league, "What’s his chance?", out)["said"]
    own = ask(league, "What is the projection for Open Player?", prior)
    assert "Open Player" in own["said"] and "Grade Leader" not in own["said"]
    league[0]["offer"]["revision"] = "updated"
    assert not ask(league, "What’s his chance?", prior)["matched"]


def test_unknown_side_is_never_an_open_pick_and_equal_chances_do_not_break_ties(league):
    league[1]["scout"].update(grade="A", p_over=.72)
    prior = ask(league, "Best NBA picks on the board")
    assert "same grade and displayed chance" in ask(league, "Why that one?", prior)["said"]
    league[2]["offer"].pop("over")
    assert "Grade Leader" not in str(ask(league, "Best NBA picks on the board")["cards"])

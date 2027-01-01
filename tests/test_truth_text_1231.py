"""What a card says is true of the number beside it (reader audit, Dec 31, 2026). Made-up players and prices only."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import card_books
import grade_every
import role_context
import workspace_sports

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "tests" / "test_truth_text_1231.js"
CASES = re.findall(r"^  (?:async )?(\w+)\(\) \{$", JS.read_text(encoding="utf-8"), re.M)
NOW = 1782000000


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("case", CASES)
def test_card(case):
    r = subprocess.run(["node", str(JS), case], capture_output=True, encoding="utf-8", cwd=ROOT, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-1500:]


def line(book, over=1.9, under=1.9, at=8.5, kind="sportsbook", **kw):
    side = lambda p: None if p is None else {"offered": True, "price": p}  # noqa: E731
    return dict(book=book, book_label=book.title(), kind=kind, line=at, line_type="standard", price_kind="decimal", main=True,
                over=side(over), under=side(under), _end=NOW + 60, id=None, **kw)


def test_one_number_is_not_the_same_everywhere_when_a_book_does_not_take_the_side():
    rows = [line("alpha"), line("beta", under=None), line("gamma", under=None)]
    mains, _, v = card_books.rank(rows, "under", NOW)
    assert v["kind"] == "offered" and v["books"] == ["alpha"] and v["label"] == "Alpha" and v["line"] == 8.5 and len(mains) == 3
    assert "unsure" not in v
    some = card_books.rank([*rows, line("delta", over=None, under=None, reported=True)], "under", NOW)[2]      # its sides are not known: nobody is "only"
    assert some["kind"] == "offered" and some["books"] == ["alpha"] and some["unsure"] is True
    assert card_books.rank(rows, "over", NOW)[2]["kind"] == "same"
    assert card_books.rank([line("beta", under=None), line("gamma", under=None)], "under", NOW)[2] is None
    known = [line("alpha"), line("beta", over=None, under=None, reported=True)]            # its sides are not known, so nothing is denied
    assert card_books.rank(known, "under", NOW)[2]["kind"] == "same"


def test_a_market_chance_says_when_its_prices_were_moved_to_this_line():
    here = [{"in_consensus": True}, {"in_consensus": True}, {"in_consensus": False}]
    assert workspace_sports._market_source(2, here) == "2 market prices at this line"
    assert workspace_sports._market_source(3, here) == "3 market prices, 1 moved to this line"
    assert workspace_sports._market_source(3, here[2:]) == "3 market prices, moved to this line"
    assert workspace_sports._market_source(1, []) == "1 market price, moved to this line"


@pytest.mark.parametrize("sport,role,group,shown", [
    ("nfl", "SAF", "CB", False), ("nfl", "SAF", "S", True), ("nfl", "K", "PK", True), ("nfl", "OLB", "LB", True), ("nfl", "DE", "DT", False),
    ("nba", "SF", "G", False), ("nba", "PG", "G", True), ("nba", "G-F", "F", True), ("nba", "", "G", True),
    ("cfb", "WR", "Running backs", False), ("cfb", "WR", "Wide receivers", True), ("cbb", "G", "Shooting guards", True), ("nhl", "F", "Centers", True),
    ("nhl", "D", "Left wings", False), ("nfl", "Example", "CB", True)])
def test_a_player_is_compared_with_his_own_position(monkeypatch, sport, role, group, shown):
    from tests.test_role_context import card
    monkeypatch.setattr(role_context, "_CACHE", {})
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")
    monkeypatch.setattr(role_context.time, "time", lambda: NOW)
    doc = card(sport)
    doc["record"]["player"]["role"] = role
    next(iter(role_context._CACHE[sport]["cohorts"].values()))["label"] = group
    assert ("role_context" in role_context.enrich(doc)) is shown


@pytest.mark.parametrize("sport,said", [("soccer", "This soccer line is shown without a stake."), ("tennis", "This tennis line is shown without a stake."),
                                        ("nba", "The model allocated 0U to this line.")])
def test_a_sport_without_stakes_says_so(sport, said):
    assert grade_every.no_units(sport) == said


def test_the_two_numbers_of_a_playing_time_card_are_named_apart():
    text = (ROOT / "workspace_newsports.py").read_text(encoding="utf-8")
    assert "separate distribution" not in text and text.count("The chance is worked out separately from this projection.") == 2


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_the_stored_sentence_stays_so_auto_build_still_knows_it(monkeypatch, sport):
    """slip_quality.price_zero and upgrade.js compare it word for word; only the page prints other words for these sports."""
    import slip_quality
    from tests.test_offer_sizing_1226 import NOW as AT, pick
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_PRICE_GUARD", "SCOUT_PARITY_EDGE"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_AB_LETTERS_0101", "1")
    said = slip_quality.ALLOCATED_ZERO + " Stake 0U."
    rec = dict(pick(p=.62, units=0., no_stake="model_hold", stake_reason=said), sport=sport)
    sc = grade_every.view(rec, now=AT)["scout"]
    assert sc["stake_reason"] == said and sc["units"] == 0 and sc["grade"] == "B" and slip_quality.price_zero(sc)
    for page in ("web/upgrade-hub.js", "web/v3/player.js"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert "zeroWords(r" in text and f"'{slip_quality.ALLOCATED_ZERO}'" in text and "line is shown without a stake." in text

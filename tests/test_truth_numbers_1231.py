"""truth-1231: results from every finished game move no number; a goblin or demon at the standard number. Made-up rows only."""
from copy import deepcopy
import json
from pathlib import Path
import re
import runpy

import pytest

import grade_every as g
import workspace_listings as web
from tests.test_alternate_evidence_1228 import rung, stamp
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row  # noqa: F401
from tests.test_nba_ladder_history_1228 import rung as nba_rung

NUMBERS = ("side", "p_side", "p_over", "p_under", "p_push", "grade", "model_grade", "units", "units_model", "projection", "hold", "std")


def windows(*over):
    return dict({"scope": "full_game", "avg": 9.}, **{f"l{n}": dict(n=n, over=o, under=n - o, push=0) for n, o in zip((5, 10, 20), over)})


COUNTS = re.compile(r"(?:(\d+) of )?(?:the last )?(\d+) (?:decided )?games")


def agrees(rec):
    """No sentence of the row names another number of games (or of Overs / Unders) than the results shown beside it."""
    h, sc = rec["history"]["l20"], rec["scout"]
    for text in (sc.get("stake_reason"), (sc.get("validation") or {}).get("detail"), (sc.get("hold") or {}).get("reason")):
        for won, n in COUNTS.findall(text or ""):
            assert int(n) in (h["n"], h["over"] + h["under"]), text
            assert not won or int(won) in (h["over"], h["under"]), text
    return True


# ---- (1) results a member sees

def test_newer_results_change_no_number_on_the_board_the_card_or_a_second_read():
    plain = [nba_rung(), row(2, player="p2", history=hist(15, 5, 14.0)), row(3, player="p3", app="prizepicks", history=hist(4, 16, 8.0), over=None)]
    new = [windows(5, 10, 20), hist(1, 19, 2.0), hist(20, 0, 30.0)]
    more = [dict(deepcopy(r), history_newest=h) for r, h in zip(plain, new)]
    a = json.loads(g.board_body("nba", body(*plain)))["records"]
    g.reset()
    out = g.board_body("nba", body(*more))
    b = json.loads(out)["records"]
    for x, y, h, was in zip(a, b, new, plain):
        words = ("validation", "hold", "stake_reason")                             # only a sentence that names games may read otherwise
        assert {k: v for k, v in x["scout"].items() if k not in words} == {k: v for k, v in y["scout"].items() if k not in words}
        assert x["history"] == was["history"] and agrees(y)
        assert y["history"] == h and y["history_basis"] == was["history"] and "history_newest" not in y
        again = g.view(y, now=NOW)
        assert again["history"] == h and again["history_basis"] == was["history"]
        assert {k: again["scout"].get(k) for k in NUMBERS} == {k: g.view(x, now=NOW)["scout"].get(k) for k in NUMBERS}
    card = json.loads(g.card_body("nba", "prizepicks", "o1", json.dumps(dict(record=more[0])).encode()))["record"]
    assert card["history"] == new[0] and card["scout"]["p_side"] == b[0]["scout"]["p_side"]


def test_a_shown_row_never_feeds_its_new_results_back_into_a_grade():
    shown = g.view(dict(row(2, history=hist(15, 5, 14.0)), history_newest=hist(0, 20, 1.0)), now=NOW)
    r = g.Read("nba", "points")
    r.add(shown, NOW)
    assert r.form[0] == 14.0


def l20(n, over):
    return dict(n=n, over=over, under=n - over, push=0)


# every sentence grade_every makes about past games: how it was read, its numbers
SAID = [("form", dict(n=10, shown=9.2), None), ("share", dict(n=10, won=7, one="over"), "over"),
        ("share", dict(n=10, won=7, one="over", source="underdog"), "over"), ("form", dict(over=7, exchange_form=9.2), None)]


@pytest.mark.parametrize("how,x,one", SAID)
def test_a_sentence_never_names_the_games_of_the_earlier_list(how, x, one):
    rec = row(2, history=dict(l20=l20(10, 7)))
    text = g._basis(how, x, rec, "over", .6, one)
    assert COUNTS.search(text)                                                    # else this test no longer reads what the card prints
    if "exchange_form" in x:
        text = text.replace("last 20", "last 10")
    old, new = l20(10, 7), l20(15, 7)
    said = g._counts_said(text, new, old, False)
    assert not COUNTS.search(said) and said.endswith(g.EARLIER) and said.count(g.EARLIER) == 1
    assert g._counts_said(said, new, old, False) == said                          # a second read of the same row
    assert g._counts_said(text, old, None, False) == text                         # nothing new to show: the words of before


def test_a_history_estimate_says_that_its_list_is_an_earlier_one():
    """Over 61.1% "from 10 decided games" stood beside 15 games, 7 Over and 8 Under."""
    alt = dict(nba_rung(), history=windows(4, 7, 7))
    alt["history"]["l20"] = l20(10, 7)
    alt["point_estimate"].update(n=10)
    more = dict(deepcopy(alt), history_newest=dict(windows(2, 4, 7), l20=l20(15, 7)))
    a = read(g.board_body("nba", body(alt)))["o1"]
    assert "from 10 decided games" in a["scout"]["validation"]["detail"]
    g.reset()
    b = read(g.board_body("nba", body(more)))["o1"]
    said = b["scout"]["validation"]["detail"]
    assert b["history"]["l20"]["n"] == 15 and agrees(b) and "10" not in said and said.endswith(g.EARLIER)
    assert {k: a["scout"].get(k) for k in NUMBERS} == {k: b["scout"].get(k) for k in NUMBERS}
    assert g.view(b, now=NOW)["scout"]["validation"]["detail"] == said
    card = json.loads(g.card_body("nba", "prizepicks", "o1", json.dumps(dict(record=more)).encode()))["record"]
    assert card["scout"]["validation"]["detail"] == said


def test_as_many_games_but_not_the_last_ones():
    text = "Projection 9.2 from the last 20 games against this line."
    assert g._counts_said(text, l20(20, 12), l20(20, 10), False) == "Projection 9.2 from 20 games against this line."


def test_a_list_that_can_miss_games_is_never_called_the_last_ones():
    """Touchdowns: 9 games are listed, the player has 20."""
    r = row(2, sport="nfl", app="underdog", stat="rush_rec_td", line=.5, over=2.4, under=None, history=dict(
        scope="full_game", avg=.1, l5=l20(5, 0), l10=l20(9, 1), l20=l20(9, 1)))
    plain = g.view(dict(r), now=NOW)["scout"]["validation"]["detail"]
    assert "in 1 of the last 9 games" in plain
    out = g.view(dict(r, history_part=True), now=NOW)
    assert "in 1 of 9 games" in out["scout"]["validation"]["detail"] and agrees(out)
    assert {k: v for k, v in out["scout"].items() if k != "validation"} == {k: v for k, v in g.view(dict(r), now=NOW)["scout"].items() if k != "validation"}


def test_only_a_stat_of_the_history_file_can_be_called_whole(monkeypatch):
    markets = runpy.run_path(str(Path(g.__file__).with_name("sports") / "markets.py"))["MARKETS"]      # read as a file: the web imports no sports code
    assert {lg: set(v) for lg, v in web._WHOLE.items()} == dict(nba=set(markets["basketball"]), nfl=set(markets["football"]))
    assert not web._part("nba", "points", "full_game") and not web._part("nhl", "double_double", "full_game")
    assert web._part("nba", "points", "q1") and web._part("nfl", "rush_rec_td", "full_game")
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "0")
    assert not web._part("nfl", "rush_rec_td", "full_game")


# ---- (3) a goblin or demon at the standard number

def standard(p=.12, **kw):
    r = row(2, sport="nhl", app="underdog", stat="shots_on_goal", line=3.5, history=hist(4, 16, 2.1), scout=dict(
        side="under", grade="B", units=1., p_side=round(1 - p, 6), p_over=p, p_under=round(1 - p, 6), p_push=0., projection=1.9, hold=None,
        model_version="m1", read_rev="r", forecast_at=stamp(NOW - 600)))
    alt = rung()
    r["event"], r["player"] = deepcopy(alt["event"]), deepcopy(alt["player"])
    r["offer"].update(seen_at=stamp(NOW - 60), revision_kind="exact", revision="6" * 64)
    r["key"] = "nhl:nhl:12|nhl:nhl:55|shots_on_goal|full_game|3.5"
    return dict(r, **kw)


def board(*rows):
    g.reset()
    return read(g.board_body("nhl", body(*rows)))


def estimate(std):
    """The standard row without a forecast of its own: Grader's estimate from the price is what it prints."""
    std["scout"].update(side=None, grade=None, p_side=None, p_over=None, p_under=None)
    return dict(std, history={})


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("own", [True, False])
def test_the_same_number_carries_the_same_chance_whatever_comes_first(first, own, monkeypatch):
    std = standard() if own else estimate(standard())
    rows = [std, rung()] if first else [rung(), std]
    old = board(*rows)
    assert old["o1"]["scout"]["validation"]["kind"] in ("alternate_history", "alternate_model")
    monkeypatch.setenv("SCOUT_ALT_SAME_LINE_1231", "1")
    new = board(*rows)
    std, alt = new["o2"]["scout"], new["o1"]["scout"]
    assert new["o2"] == old["o2"]                                                 # the standard row itself never moves
    assert alt["p_over"] == std["p_over"] and alt["p_side"] == alt["p_over"] and alt["side"] == "over" and alt["p_under"] is None
    assert alt["grade"] is None and alt["units"] == alt["units_model"] == 0 and not new["o1"]["slip_ok"]
    assert alt["std"]["line"] == 3.5 and alt["std"]["grade"] == std["grade"] and alt["projection"] == old["o1"]["scout"]["projection"]
    assert own or alt["p_over"] != old["o1"]["scout"]["p_over"]                   # with a forecast of its own the two agreed already here


@pytest.mark.parametrize("change", ["line", "event", "player", "period", "no_chance", "other_app_number"])
def test_another_bet_never_lends_its_chance(change, monkeypatch):
    std, alt = standard(), rung()
    if change == "line":
        std["offer"]["line"] = 2.5
    if change == "event":
        std["event"]["id"] = "nhl:nhl:13"
    if change == "player":
        std["player"].update(id="nhl:nhl:56", key="nhl:nhl:56")
    if change == "period":
        std["market"]["period"] = "first_period"
    if change == "no_chance":
        std = estimate(std)
        std["event"]["status"] = "cancelled"
    if change == "other_app_number":
        std["market"]["line_type"] = "alternate"
    old = board(deepcopy(std), deepcopy(alt))
    monkeypatch.setenv("SCOUT_ALT_SAME_LINE_1231", "1")
    assert board(std, alt)["o1"]["scout"] == old["o1"]["scout"]


@pytest.mark.parametrize("both", [True, False])
def test_a_standard_line_without_a_pick_lends_its_chance_and_no_pick(both, monkeypatch):
    std, alt = standard(.62), rung()
    std["scout"].update(side=None, grade=None, units=0., p_side=None, projection=2.9, rotation_split=True, point_hold=True,
                        projection_model="rate-shape-1", projection_at=stamp(NOW - 300), workload_games=40, no_stake="model_hold",
                        units_model=0., hold=dict(label="Models differ", short="Models differ", reason="x"),
                        validation=dict(kind="research", label="Models differ", detail="x"))
    alt["offer"]["under"]["offered"] = both
    monkeypatch.setenv("SCOUT_ALT_SAME_LINE_1231", "1")
    out = board(std, alt)
    a, b = out["o2"]["scout"], out["o1"]["scout"]
    assert a["side"] is None and a["p_over"] == .62 == b["p_over"] and b["grade"] is None and b["units"] == 0
    assert (b["side"], b["p_side"], b["p_under"]) == ((None, None, .38) if both else ("over", .62, None))


def test_the_standard_read_expires_with_its_row(monkeypatch):
    monkeypatch.setenv("SCOUT_ALT_SAME_LINE_1231", "1")
    alt = board(standard(), rung())["o1"]["scout"]
    assert NOW < alt["alternate_until"] <= NOW + 120

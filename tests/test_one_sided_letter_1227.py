"""os-l1 (owner order of Dec 23, 2026): a standard line an app sells only on the side our model is against carries its letter
again, at 0 units, the same letter wherever a member reads the row, and it never becomes a pick."""
from copy import deepcopy
import json

import pytest

import board_first
import gen_sports
import genie_board
import grade_every as g
import member_coverage as coverage
import potd
import workspace_alerts
import workspace_genie
from tests.test_grade_every_1223 import NOW, hist, row

FLAG = "SCOUT_ONE_SIDED_LETTER"


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_STD_LINE", "SCOUT_GRADE_EVERY_WAIT"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    monkeypatch.setattr(g, "STATS", dict(g.STATS, errors=0))
    yield
    assert not g.STATS["errors"]
    g.reset()


def sold(n=1, sport="soccer", p=.2419, app="underdog", line=11.5, line_type="standard", hold=None, side="over", **scout):
    """What the board feed says of a line sold on one side: soccer grades the side on sale, the new sports name none."""
    other = "under" if side == "over" else "over"
    named = sport in ("soccer", "tennis")
    s = {"side": side if named else None, "p_side": p if named else None, "p_" + side: p, "p_" + other: round(1 - p, 4), "grade": "Lean" if named else None,
         "projection": 9.4, "units": None, "stake_reason": None, "model_version": "fixture", "forecast_at": "2026-12-01T12:00:00Z",
         "hold": hold if hold or named else {"short": g.ESTIMATE, "reason": "Model estimate from 30 completed games."},
         "validation": {"kind": "model_estimate", "label": "Model estimate", "detail": "Model estimate from 16 completed games."},
         "offer_fact": {"kind": "model_side_not_offered", "actionable": False, "text": f"Only {g.WORD[side]} offered", "model_side": other,
                        "model_p": round(1 - p, 4), "label": f"Model: {g.WORD[other]} {100 - p * 100:.1f}% · only {g.WORD[side]} offered"}, **scout}
    r = row(n, sport=sport, app=app, line=line, scout=s, history=hist(4, 16, 9.), lt=line_type, slip_ok=False, research_only=True,
            **{other: None})
    r["offer"]["platform_label"] = app.title()
    return r


def feed(sport, *rows):
    return json.dumps({"sport": sport, "records": rows, "feeds": {}}, separators=(",", ":")).encode()


def board(sport, *rows):
    return json.loads(g.board_body(sport, feed(sport, *rows), wait=True))["records"]


def everywhere(sport, r):
    """The row as the board, the card, the card's list of apps, the search and Form rows, the slips read it."""
    first = g.member_row(sport, r)["scout"]                  # before the first board after a start the standard line is not known
    assert first["grade"] is None and first["units"] == 0
    shown = board(sport, r)[0]
    yield shown
    yield g.view(shown)                                      # read again
    yield g.member_row(sport, r)
    yield g.member_rows(sport, [r])[0]
    yield g.for_slips(sport, [r])[0]
    o = r["offer"]
    card = json.loads(g.card_body(sport, o["platform"], o["offer_id"], json.dumps(
        {"record": r, "forecast": {"grade": "Lean", "units": 1, "p_side": None},
         "books": [{"row_id": o["offer_id"], "platform": o["platform"], "grade": None, "units": None, "p_side": None}]}).encode()))
    yield card["record"]
    s = shown["scout"]
    for part in (card["forecast"], card["books"][0]):
        assert (part["grade"], part["units"], part["p_side"]) == (s["grade"], 0, s["p_side"])
    assert g.shown_row(sport, o["platform"], o["offer_id"]) == (s["grade"], s["p_side"], s["side"])


@pytest.mark.parametrize("sport,p", [("soccer", .2419), ("nhl", .1265), ("cfb", .31), ("valorant", .44), ("tennis", .4), ("nfl", .3), ("nba", .2)])
def test_the_only_side_offered_has_its_letter_and_no_stake_everywhere(sport, p):
    r = sold(sport=sport, p=p)
    saved, seen = deepcopy(r), list(everywhere(sport, r))
    for v in seen:
        s = v["scout"]
        assert (s["side"], s["grade"], s["p_side"], s["p_over"], s["hold"]) == ("over", "D", p, p, None), sport
        assert s["units"] == s["units_model"] == 0 and s["no_stake"] == "model_zero" and not s.get("featured")
        assert v["slip_ok"] is False and v["research_only"] is True
        assert s["offer_fact"] == saved["scout"]["offer_fact"]                                  # the fact line stays
        assert s["stake_reason"] == "Underdog offers Over only; Under is the likelier side. Stake 0U."
        assert "No bet" not in str(v) and "hit rate" not in str(v).lower()
    assert r == saved


def test_the_letter_is_the_ordinary_rule_and_the_under_reads_the_same():
    r = sold(sport="nhl", p=.37, side="under")
    s = board("nhl", r)[0]["scout"]
    assert (s["side"], s["grade"], s["p_side"]) == ("under", g.letter("nhl", .37, 1.), .37)
    assert s["stake_reason"] == "Underdog offers Under only; Over is the likelier side. Stake 0U."


def test_a_receipt_is_stored_as_before_without_a_letter_or_a_stake():
    r = sold()
    board("soccer", r)
    got = g.receipt("soccer", dict(on_side=True, scout_side="over", units=.1, grade="Lean"), r)
    assert (got["grade"], got["units"], got["units_model"], got["displayed_p"]) == (None, 0, 0, .2419)


@pytest.mark.parametrize("why", ["withheld", "reliability", "no chance", "data hold", "policy hold", "state", "started", "over half", "both sides"])
def test_a_chance_that_is_held_back_or_not_ours_gets_no_letter(why):
    r = sold(sport="nhl", p=.3)
    s = r["scout"]
    if why == "withheld":
        s.update(chance_withheld=True)
    elif why == "reliability":
        s.update(reliability="x")
    elif why == "no chance":
        s.update(p_over=None)
    elif why == "data hold":
        s["hold"] = {"short": "Under 5 player games"}
    elif why == "policy hold":
        s["hold"] = {"short": "No clear side"}
    elif why == "state":
        r["state"] = {"kind": "stale"}
    elif why == "started":
        r["event"] = dict(r["event"], status="started")
    elif why == "over half":
        s.update(p_over=.6)
    else:
        r["offer"]["under"] = {"offered": True, "payout": 1.}
    on = [g.view(r), board("nhl", r)[0], g.for_slips("nhl", [r])[0]]
    assert all(v["scout"].get("grade") is None and not v["scout"].get("units") for v in on)


def test_only_the_model_sides_chance_is_held_back_the_sold_side_keeps_its_own():
    """Soccer holds back an extreme chance of the side nobody sells; the sold side's own chance stays printed, so it has its letter."""
    r = sold(p=.04)
    r["scout"]["p_under"] = None
    r["scout"]["offer_fact"] = {"kind": "model_side_not_offered", "actionable": False, "text": "Only Over offered", "model_side": "under",
                                "label": "Model: Under · only Over offered", "chance_withheld": True}
    for v in everywhere("soccer", r):
        s = v["scout"]
        assert (s["grade"], s["p_side"], s["p_under"], s["units"]) == ("D", .04, None, 0) and "%" not in str(s["offer_fact"])


@pytest.mark.parametrize("kind", ["goblin", "demon", "alternate"])
def test_no_letter_beside_the_standard_line(kind):
    r = sold(line_type=kind)
    assert all(v["scout"].get("grade") is None for v in (g.view(r), board("soccer", r)[0], g.for_slips("soccer", [r])[0]))


@pytest.mark.parametrize("sport", ["soccer", "nhl"])
def test_another_number_of_the_prop_has_no_letter_on_the_board_or_in_a_slip(sport):
    """Underdog calls every rung "standard". With a standard line known at 11.5 the rung at 14.5 is a side line."""
    lead = row(2, sport=sport, app="prizepicks", line=11.5, scout={"side": "under", "p_side": .55, "p_over": .45, "p_under": .55, "grade": "Lean", "units": .5, "hold": None})
    twin = row(3, sport=sport, app="underdog", line=11.5, scout={"side": "under", "p_side": .55, "p_over": .45, "p_under": .55, "grade": "Lean", "units": .5, "hold": None})
    r = sold(sport=sport, line=14.5, p=.2)
    for v in (board(sport, lead, twin, r)[2], g.member_row(sport, r), g.member_rows(sport, [r])[0], g.for_slips(sport, [lead, twin, r])[2]):
        assert v["scout"]["grade"] is None and v["scout"]["units"] == 0


def test_an_exchange_line_has_a_letter_only_once_its_standard_line_is_known():
    r = sold(sport="nba", app="polymarket", p=.41, kind=None)
    r["scout"].pop("kind")
    assert g.member_row("nba", r)["scout"]["grade"] is None
    assert board("nba", r)[0]["scout"]["grade"] == "D" and g.for_slips("nba", [r])[0]["scout"]["grade"] == "D"


def test_never_two_answers_for_one_line():
    lead = row(2, sport="nba", app="prizepicks", scout={"side": "over", "p_side": .58, "p_over": .58, "p_under": .42, "grade": "B", "units": .5, "hold": None})
    r = sold(sport="nba", app="betrivers", p=.48)
    seen = board("nba", lead, r)
    assert seen[0]["scout"]["side"] == "over" and seen[1]["scout"]["grade"] is None
    assert g.for_slips("nba", [lead, r])[1]["scout"]["grade"] is None


def test_a_refresh_does_not_take_the_letter_away():
    """Before: a D from past results, then none once the sport's own forecast arrived."""
    early = row(1, sport="soccer", app="underdog", line=.5, under=None, history=hist(2, 18, .1), scout={"read_rev": "history-only"})
    late = sold(line=.5, p=.12)
    letters = [board("soccer", x)[0]["scout"]["grade"] for x in (early, late, late)]
    assert letters == ["D", "D", "D"]


@pytest.mark.parametrize("sport", ["soccer", "nhl", "cfb", "nba"])
def test_it_is_never_a_pick(sport):
    r = sold(sport=sport)
    shown, slip = board(sport, r)[0], g.for_slips(sport, [r])[0]
    for v in (shown, slip):
        assert not workspace_alerts.actionable(v) and not workspace_alerts.actionable(workspace_alerts.slim_row(v))
        assert potd.exclusion(sport, v, NOW, None) is not None
        assert not gen_sports.letter_ok(v, generated=True) and not gen_sports.letter_ok(v, generated=False)
        assert not g.graded(v) and g.protected(v["scout"]) is False
    assert g.stake(sport, "D") == .1 and shown["scout"]["units"] == 0          # the smallest stake of a two-sided D is not given here


def test_the_watch_of_the_board_accepts_this_letter_and_nothing_better():
    r = sold(sport="nhl")
    raw, good = feed("nhl", r), board("nhl", r)[0]
    assert not coverage.measure("nhl", raw, feed("nhl", good))["counts"].get("unavailable_pick")
    for change in ({"grade": "B"}, {"units": .1}, {"units_model": .5}, {"side": "under"}):
        bad = dict(good, scout=dict(good["scout"], **change))
        assert coverage.measure("nhl", raw, feed("nhl", bad))["counts"].get("unavailable_pick") == 1, change
    assert coverage.measure("nhl", raw, feed("nhl", dict(good, slip_ok=True)))["counts"].get("unavailable_pick") == 1


def test_genie_reads_the_same_letter_and_calls_it_no_pick():
    v = board("nhl", sold(sport="nhl"))[0]
    x = genie_board._row(v, "nhl", NOW)
    assert (x.side, x.grade, x.chance, x.restriction) == ("over", "D", .2419, "Research only")
    assert workspace_genie._verdict(v, "over") == "D Over"
    said = workspace_genie._read(v, "over")
    assert said == "Grader's read is D Over. Model: Under 75.8% · only Over offered."


def test_genie_never_gives_away_a_chance_that_is_held_back():
    r = sold(p=.11)
    r["scout"]["offer_fact"] = dict(r["scout"]["offer_fact"], chance_withheld=True, label="Model: Under · only Over offered")
    r["scout"]["offer_fact"].pop("model_p", None)
    v = board("soccer", r)[0]
    x = genie_board._row(v, "soccer", NOW)
    assert (v["scout"]["grade"], x.grade, x.chance) == ("D", "D", None)
    assert "%" not in workspace_genie._read(v, "over") + workspace_genie._verdict(v, "over")


def test_switch_off_the_watch_and_genie_treat_such_a_letter_as_before(monkeypatch):
    v = board("nhl", sold(sport="nhl"))[0]
    assert "unavailable_pick" not in list(coverage._offer_errors("nhl", v, 0)) and genie_board._row(v, "nhl", NOW).grade == "D"
    monkeypatch.setenv(FLAG, "0")
    assert "unavailable_pick" in list(coverage._offer_errors("nhl", v, 0))
    x = genie_board._row(v, "nhl", NOW)
    assert (x.side, x.grade, x.chance) == (None, None, None)


def test_the_first_rows_on_a_phone_keep_the_boards_order(monkeypatch):
    v = board("nhl", sold(sport="nhl"))[0]
    s, o = v["scout"], v["offer"]
    assert board_first._not_offered(v, s, o) and board_first._edge(v, s, o, True, True, .5) == (None, 0)


@pytest.mark.parametrize("sport", ["soccer", "nhl", "cfb", "nba", "tennis"])
def test_switch_off_is_the_board_of_before(monkeypatch, sport):
    monkeypatch.setenv(FLAG, "0")
    r = sold(sport=sport)
    for v in (board(sport, r)[0], g.member_row(sport, r), g.for_slips(sport, [r])[0]):
        s = v["scout"]
        assert (s["grade"], s["units"], s["side"], s["hold"]) == (None, 0, r["scout"]["side"], r["scout"]["hold"])
        assert s["stake_reason"] == "The model’s side is unavailable. Stake 0U."


def test_the_free_page_never_takes_such_a_line_as_its_example():
    import landing_v3
    from datetime import datetime, timedelta, timezone
    at = datetime.now(timezone.utc)
    row = {"sport": "cs2", "player": {"name": "Test", "key": "t"}, "event": {"id": "e", "lock_utc": (at + timedelta(hours=3)).isoformat()},
           "market": {"stat": "kills", "period": "maps12", "line_type": "standard"}, "state": {"kind": "ok"},
           "offer": {"platform": "underdog", "line": 20.5}, "scout": {"side": "over", "p_side": .58, "grade": "B"}}
    sold = deepcopy(row)
    sold["scout"] = {"side": "over", "p_side": .42, "grade": "D", "units": 0, "offer_fact": {"actionable": False, "model_side": "under"}}
    for rec, n in ((row, 1), (sold, 0)):
        board = {"board_at": at.isoformat(), "records": [rec]}
        assert len(landing_v3._groups(board)) == n and len(landing_v3._pool_candidates(board)) == n


def test_a_side_number_has_no_letter_on_the_card_before_the_first_board():
    """A restart: the card opened then must not print a D that the first board takes away again."""
    std = row(1, sport="cfb", app="prizepicks", line=60.5, scout={"side": "over", "grade": "B", "p_side": .58, "p_over": .58, "p_under": .42, "hold": None}, history=hist(4, 16, 9.))
    aside = sold(2, sport="cfb", p=.3, line=75.5)
    o = aside["offer"]
    body = json.dumps({"record": aside, "forecast": {}, "books": []}).encode()
    before = [g.member_row("cfb", aside), json.loads(g.card_body("cfb", o["platform"], o["offer_id"], body))["record"]]
    for v in before + [board("cfb", std, aside)[1], g.member_row("cfb", aside)]:
        assert (v["scout"]["grade"], v["scout"]["units"]) == (None, 0)


def test_genie_never_calls_such_a_line_the_best_of_a_match_a_team_or_the_board():
    v = board("nhl", sold(sport="nhl"))[0]
    pick = deepcopy(v)
    pick["scout"].update(side="over", grade="Lean", p_side=.53, p_over=.53, p_under=.47, offer_fact=None)
    pick["offer"]["offer_id"] = "real"
    pick["player"].update(id="nhl:player:9", name="Other Man")
    b = genie_board.Board("nhl", [v, pick], NOW)
    assert [x.sold for x in b.rows] == [True, False] and [x.oid for x in b.top] == ["real"]
    src = open(genie_board.__file__, encoding="utf-8").read()
    assert src.count("x.grade and not x.sold and x.chance is not None") == 3 and "x.grade and x.chance is not None" not in src

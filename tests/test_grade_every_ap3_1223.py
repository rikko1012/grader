"""ap-3 (grade_every): the college basketball chance as far as it stood up, the payout in the hockey and college letters, half a unit at
most on college football, NFL receptions with their own spread. Numbers pinned from cs2_scout_ops/logs/night_1223/models/build."""
import json
import math

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row  # noqa: F401 (`on` is the module's own fixture)

SWITCHES = ("SCOUT_NEWSPORT_HONEST", "SCOUT_CBB_WIDTH", "SCOUT_NEWSPORT_PAID", "SCOUT_CFB_HALF", "SCOUT_NFL_REC_SPREAD", "SCOUT_CBB_ORDER", "SCOUT_NBA_AGREE")


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    for k in SWITCHES:
        monkeypatch.delenv(k, raising=False)
    g._EVEN.clear()
    yield
    g._EVEN.clear()


def own(p, grade, side="over", units=0.0, **kw):
    """A sport's own graded row: the model's chance, letter and stake."""
    po = p if side == "over" else 1 - p
    return {"side": side, "grade": grade, "units": units, "p_side": p, "p_over": po, "p_under": 1 - po, "p_push": 0.0, "projection": 12.0,
            "hold": None, "stake_reason": "No stake on this grade.", **kw}


def scout(*rows, sport):
    return {k: r["scout"] for k, r in read(g.board_body(sport, body(*rows, sport=sport))).items()}


# ------------------------------------------------------------------------------------------------------- college basketball
def test_a_college_chance_keeps_its_side_and_13_percent_of_its_log_odds():
    out = scout(row(1, sport="cbb", app="prizepicks", scout=own(.7103930636, "A")),
                row(2, sport="cbb", app="prizepicks", player="p2", scout=own(.8, "A+", "under")), sport="cbb")
    a, b = out["o1"], out["o2"]
    assert (a["side"], a["grade"], a["units"], a["p_side"]) == ("over", "Lean", .5, pytest.approx(.529129, abs=1e-6))
    assert (b["side"], b["grade"], b["units"], b["p_side"]) == ("under", "Lean", .5, pytest.approx(.544933, abs=1e-6))
    for s in (a, b):
        assert s["p_side"] == s["p_" + s["side"]] and s["p_over"] + s["p_under"] == pytest.approx(1)
        assert s["stake_reason"] == "A Lean carries 0.5U."
    assert a["p_side"] == pytest.approx(1 / (1 + math.exp(-.13 * math.log(.7103930636 / .2896069364))), abs=1e-6)


def test_a_held_college_chance_uses_the_same_width_and_other_sports_keep_theirs():
    held = {"p_over": .7, "p_under": .3, "hold": {"short": "No clear side"}}
    assert scout(row(1, sport="cbb", scout=held), sport="cbb")["o1"]["p_side"] == pytest.approx(.527509, abs=1e-6)
    g.reset()
    assert scout(row(1, sport="nhl", scout=held), sport="nhl")["o1"]["p_side"] == pytest.approx(.573600, abs=1e-6)


def test_one_side_offered_is_drawn_to_what_that_side_pays():
    s = scout(row(1, sport="cbb", app="prizepicks", under=None, scout=own(.62, "A-")), sport="cbb")["o1"]
    assert (s["side"], s["grade"], s["units"]) == ("over", "D", .1) and s["p_side"] == pytest.approx(.445919, abs=1e-6)
    g.reset()                                                              # 18 of 20 games over the line count, as on a held row
    s = scout(row(1, sport="cbb", app="prizepicks", under=None, scout=own(.62, "A-"), history=hist(18, 2, 14.)), sport="cbb")["o1"]
    assert .5 < s["p_side"] < .55 and s["grade"] == "Lean"


@pytest.mark.parametrize("p", [.52, .62, .75, .9])
def test_one_prop_never_shows_two_chances_at_one_line(p):
    """Underdog offers the Over only, PrizePicks both sides of the very same line: one chance, never a D "Under is likelier" beside an Over."""
    out = scout(row(1, sport="cbb", app="prizepicks", scout=own(p, "A")), row(2, sport="cbb", under=None, scout=own(p, "A")), sport="cbb")
    assert out["o1"]["p_over"] == out["o2"]["p_over"] > .5 and out["o2"]["grade"] != "D"


def test_the_college_card_reads_as_the_board():
    a, b = (row(n, sport="cbb", app=app, scout=own(.71, "A")) for n, app in ((1, "prizepicks"), (2, "underdog")))
    s = scout(a, b, sport="cbb")
    line = lambda r: {"platform": r["offer"]["platform"], "row_id": r["offer"]["offer_id"], "scout_side": "over", "p_side": .71, "grade": "A"}
    doc = {"record": a, "forecast": {"grade": "A", "p_side": .71, "side": "over"}, "books": [line(a), line(b)]}
    out = json.loads(g.card_body("cbb", "prizepicks", "o1", json.dumps(doc).encode()))
    assert "0.71" not in json.dumps([out["forecast"], out["books"], {k: v for k, v in out["record"]["scout"].items()}])
    for x in (out["forecast"], out["record"]["scout"], *out["books"]):
        assert (x["grade"], x["p_side"]) == ("Lean", s["o1"]["p_side"])


# ----------------------------------------------------------------------------------------------- the payout in a published letter
def test_a_hockey_letter_counts_what_the_side_pays():
    paid = row(1, sport="nhl", over=1.5, under=.65, scout=own(.794, "A+", "under"))
    out = scout(paid, row(2, sport="nhl", app="prizepicks", player="p2", scout=own(.794, "A+", "under")),
                row(3, sport="nhl", player="p3", under=.88, scout=own(.794, "A+", "under")), sport="nhl")
    assert (out["o1"]["grade"], out["o1"]["units"], out["o1"]["side"], out["o1"]["p_side"]) == ("Lean", .5, "under", .794)
    assert (out["o2"]["grade"], out["o2"]["units"]) == ("A+", 3.0)         # PrizePicks' standard pick: nothing to count
    assert (out["o3"]["grade"], out["o3"]["units"]) == ("A", 2.0)          # .794 x .88 = 69.9%


@pytest.mark.parametrize("sport", ["nhl", "cbb", "cfb"])
def test_the_payout_never_raises_a_letter_and_gives_none_to_a_row_without_one(sport, monkeypatch):
    monkeypatch.setenv("SCOUT_CBB_WIDTH", "0")
    out = scout(row(1, sport=sport, over=1.0, scout=own(.57, "Lean")), row(2, sport=sport, player="p2", over=1.4, scout=own(.70, "B")),
                row(3, sport=sport, player="p3", over=.6, scout=own(.70, None)), sport=sport)
    assert [out[k]["grade"] for k in ("o1", "o2", "o3")] == ["Lean", "B", None]


def test_a_stake_the_hockey_model_set_follows_the_letter_down_and_is_kept_beside_it():
    keep = row(2, sport="nhl", app="prizepicks", player="p2", scout=own(.67, "A", units=1.5))
    b = body(row(1, sport="nhl", over=.65, scout=own(.794, "A+", units=3.0)), keep, sport="nhl")
    out = g.board_body("nhl", b)
    s = read(out)["o1"]["scout"]
    assert (s["grade"], s["units"], s["units_model"], s["stake_reason"]) == (
        "Lean", .5, 3.0, "This side pays less than a standard pick and the letter counts that. A Lean carries 0.5U.")
    assert json.dumps(keep, separators=(",", ":")).encode() in out         # an unchanged letter: the model's own row, byte for byte


def test_a_tracked_hockey_pick_keeps_what_the_member_saw_and_what_the_model_said():
    rec = row(1, sport="nhl", over=.65, scout=own(.794, "A+", units=3.0))
    pay = {"on_side": True, "scout_side": "over", "grade": "A+", "units": 3.0, "displayed_p": .794, "forecast_grade": "A+", "forecast_units": 3.0,
           "stake_reason": "Stake 3U"}
    for warm in (False, True):                                             # also in the first minute after a restart, without a board
        if warm:
            g.board_body("nhl", body(rec, sport="nhl"))
        got = g.receipt("nhl", pay, rec)
        assert (got["grade"], got["units"], got["units_model"], got["displayed_p"]) == ("Lean", .5, 3.0, .794)
        assert (got["forecast_grade"], got["forecast_units"]) == ("A+", 3.0) and pay["grade"] == "A+"
    full = row(1, sport="nba", app="prizepicks", scout=own(.794, "A+", units=3.0))                         # a standard pick: nothing to count
    assert g.receipt("nba", pay, full) is pay and g.receipt("nhl", dict(pay, on_side=False), rec)["grade"] == "A+"


def test_receipts_and_cards_go_the_old_way_with_the_switches_off_and_on_a_row_the_model_did_not_grade(monkeypatch):
    rec = row(1, sport="nhl", over=.65, scout=own(.794, "A+"))
    pay = {"on_side": True, "scout_side": "over", "grade": "A+", "units": 0.0, "displayed_p": .794, "forecast_grade": "A+"}
    bare = row(2, sport="nhl", player="p2", scout={"p_over": .7, "p_under": .3, "side": "over", "hold": {"short": "No clear side"}})
    held = dict(pay, grade=None, displayed_p=.7)
    assert g.receipt("nhl", held, bare) == g.receipt("nhl", held) and g.receipt("nhl", held, bare)["displayed_p"] == .7
    monkeypatch.setenv("SCOUT_NEWSPORT_HONEST", "0")
    monkeypatch.setenv("SCOUT_CFB_HALF", "0")
    monkeypatch.setenv("SCOUT_LETTER_PAYS", "0")                            # std-1: its two switches stand beside these
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    for sport in ("nhl", "cbb", "cfb"):
        r = dict(rec, sport=sport)
        assert g.receipt(sport, pay, r) == g.receipt(sport, pay) and g.receipt(sport, pay, r)["grade"] == "A+"
    line = {"platform": "underdog", "row_id": "o1", "scout_side": "over", "p_side": .6, "grade": "B"}
    g.board_body("nhl", body(rec, sport="nhl"))
    doc = json.loads(g.card_body("nhl", "underdog", "o1", json.dumps({"record": rec, "forecast": {"grade": "B", "p_side": .6}, "books": [line]}).encode()))
    assert (doc["forecast"]["grade"], doc["books"][0]["grade"], doc["books"][0]["p_side"]) == ("B", "B", .6)


def test_the_track_route_hands_over_the_new_sports_record():
    import inspect
    import workspace_api
    assert '_leg_record(l["sport"], x)' in inspect.getsource(workspace_api.post_track)
    rec = {"sport": "nba"}
    assert workspace_api._leg_record("nba", {"rec": rec}) is rec and workspace_api._leg_record("nba", {"rec": '{"sport": "nba"}'}) == rec
    assert workspace_api._leg_record("cs2", {"line": 3})["offer"]["line"] == 3                   # std-2: a CS2 leg is the board's row itself
    assert workspace_api._leg_record("dota", {"line": 3}) is None and workspace_api._leg_record("nba", {"rec": "{"}) is None


# ------------------------------------------------------------------------------------------------------------ college football
def test_college_football_stakes_half_a_unit_at_most(monkeypatch):
    rows = [row(1, sport="cfb", app="prizepicks", scout=own(.94, "A+", "under")), row(2, sport="cfb", player="p2", over=1.6, scout=own(.94, "A+")),
            row(3, sport="cfb", app="prizepicks", player="p3", scout=own(.94, "A+", units=3.0))]
    out = scout(*rows, sport="cfb")
    assert [(out[k]["grade"], out[k]["units"]) for k in ("o1", "o2", "o3")] == [("A+", .5), ("A+", .25), ("A+", .5)]
    assert [g.stake(s, "A") for s in ("cfb", "nhl", "cbb", "dota", "soccer")] == [.5, 2.0, 2.0, 2.0, 2.0] and g.stake("cfb", "D") == .1
    monkeypatch.setenv("SCOUT_CFB_HALF", "0")
    g.reset()
    out = scout(*rows, sport="cfb")
    assert [out[k]["units"] for k in ("o1", "o2", "o3")] == [3.0, .25, 3.0]


# ------------------------------------------------------------------------------------------------------------- NFL receptions
def test_receptions_have_their_own_spread():
    o = lambda m, line, stat="rec", sport="nfl": round(g._over(m, line, sport, stat, ""), 6)
    assert (o(4., 4.5), o(4., 2.5), o(8., 7.5)) == (.370804, .739900, .527951)
    assert (o(4., 4.5, "targets"), o(4., 4.5, "rec", "nba")) == (.369621, .369621)
    assert o(8., 7.5, "targets") == round(g._phi(.5 / g.spread("nfl", "targets", 8.)), 6)          # every other stat: a normal curve from 7
    for line in (2.5, 4.5, 7.5):
        assert g._over(g._centre(.61, line, "nfl", "rec", ""), line, "nfl", "rec", "") == pytest.approx(.61, abs=1e-5)


def test_the_receptions_projection_stays_on_the_side_of_the_pick():
    for line in (.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5):
        for k in range(41):
            p = .4 + k * .005
            if abs(p - .5) > 1e-6:
                t = g.typical(g._centre(p, line, "nfl", "rec", ""), line, "nfl", "rec", "")
                assert (t > line) == (p > .5), (line, p, t)


# --------------------------------------------------------------------------------------------------------------- the ways back
def test_each_part_has_its_own_way_back(monkeypatch):
    cbb, nhl = row(1, sport="cbb", app="prizepicks", scout=own(.71, "A")), row(1, sport="nhl", over=.65, scout=own(.794, "A+"))
    def now():
        g.reset()
        a = scout(cbb, sport="cbb")["o1"]
        g.reset()
        b = scout(nhl, sport="nhl")["o1"]
        return round(a["p_side"], 2), a["grade"], b["grade"]
    assert now() == (.53, "Lean", "Lean")
    monkeypatch.setenv("SCOUT_LETTER_PAYS", "0")                            # std-1 counts the payout in every sport: its own switch
    for name, want in (("SCOUT_CBB_WIDTH", (.71, "A", "Lean")), ("SCOUT_NEWSPORT_PAID", (.53, "Lean", "A+")),
                       ("SCOUT_NEWSPORT_HONEST", (.71, "A", "A+"))):
        monkeypatch.setenv(name, "0")
        assert now() == want, name
        monkeypatch.delenv(name)
    new = g._over(4., 4.5, "nfl", "rec", "")
    monkeypatch.setenv("SCOUT_NFL_REC_SPREAD", "0")
    assert g._over(4., 4.5, "nfl", "rec", "") == g._over(4., 4.5, "nfl", "targets", "") != new


def test_the_input_is_never_changed_and_a_graded_copy_is_never_graded_twice():
    for sport, r in (("cbb", row(1, sport="cbb", scout=own(.71, "A"))), ("nhl", row(1, sport="nhl", over=.65, scout=own(.794, "A+", units=3.0)))):
        keep = json.dumps(r)
        g.view(r, None, NOW)
        assert json.dumps(r) == keep


# --------------------------------------------------------------------------------------------- found by the check of the built code
def test_a_college_board_read_again_keeps_its_chances():
    """The test above looks at the input only. A graded row that comes back in (a saved board, a copied row) was drawn in twice."""
    rows = [row(1, sport="cbb", app="prizepicks", scout=own(.8, "A+")),
            row(2, sport="cbb", app="underdog", player="p2", under=None, scout=own(.62, "A-"))]
    first = read(g.board_body("cbb", body(*rows, sport="cbb")))
    again = {k: g.view(r)["scout"] for k, r in first.items()}
    for k, r in first.items():
        assert {x: again[k][x] for x in ("p_side", "p_over", "grade", "units")} == {x: r["scout"][x] for x in ("p_side", "p_over", "grade", "units")}
    assert first["o1"]["scout"]["p_side"] == pytest.approx(.544933, abs=1e-6)


@pytest.mark.parametrize("held", [False, True])
def test_the_lower_line_is_never_less_likely_to_go_over(held):
    """One-sided lines are drawn to what they pay, two-sided ones to even: Over 16.5 read 47.2% beside Over 17.5 at 48.1%."""
    low = {"p_over": .50, "p_under": .50, "hold": {"short": "No clear side"}} if held else own(.50, "Lean")
    out = scout(row(1, sport="cbb", app="underdog", line=16.5, under=None, scout=low),
                row(2, sport="cbb", app="prizepicks", line=17.5, scout=own(.55, "Lean", "under")), sport="cbb")
    assert out["o1"]["p_over"] >= out["o2"]["p_over"] - 1e-6
    g.reset()                                                              # and a higher one never likelier
    high = own(.60, "B+")
    out = scout(row(1, sport="cbb", app="underdog", line=18.5, over=.7, under=None, scout=high),
                row(2, sport="cbb", app="prizepicks", line=17.5, scout=own(.62, "A-")), sport="cbb")
    assert out["o1"]["p_over"] <= out["o2"]["p_over"] + 1e-6


def test_the_order_of_lines_can_raise_a_one_sided_pick_and_has_its_own_way_back(monkeypatch):
    """Meant: 17.5 is offered both ways and read Over 51.3%, so Over 16.5 is not a D. By itself the same line is one (44.6%). With std-1 on
    16.5 is not the standard line: its chance follows, and it has no letter or stake either way."""
    rows = [row(1, sport="cbb", app="underdog", line=16.5, under=None, scout=own(.62, "A-")),
            row(2, sport="cbb", app="prizepicks", line=17.5, scout=own(.60, "B+"))]
    s = scout(*rows, sport="cbb")["o1"]
    assert (s["side"], s["grade"], s["units"], s["p_side"]) == ("over", None, None, pytest.approx(.513175, abs=1e-6))
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    g.reset()
    s = scout(*rows, sport="cbb")["o1"]
    assert (s["side"], s["grade"], s["units"], s["p_side"]) == ("over", "Lean", .5, pytest.approx(.513175, abs=1e-6))
    monkeypatch.setenv("SCOUT_CBB_ORDER", "0")
    g.reset()
    s = scout(*rows, sport="cbb")["o1"]
    assert (s["side"], s["grade"], s["units"], s["p_side"]) == ("over", "D", .1, pytest.approx(.445919, abs=1e-6))


def assert_unpriced(r, sport, side):
    shown = read(g.board_body(sport, body(r, sport=sport)))["o1"]
    sc = shown["scout"]
    assert sc["side"] == side and g.RANK.index(sc["grade"]) >= g.RANK.index("A")
    assert sc["units"] == 0 and sc["no_stake"] == "price_old" and shown["slip_ok"] is False
    g.reset()


@pytest.mark.parametrize("sport", ["cbb", "nhl", "cfb"])
@pytest.mark.parametrize("app", ["prizepicks", "underdog", "sleeper", "dabble", "fanduel", "polymarket", "draftkings"])
@pytest.mark.parametrize("stat", ["points", "never_seen_stat"])
def test_any_app_and_a_stat_nobody_knows_keep_the_side_and_never_gain_a_letter(sport, app, stat):
    before = g.STATS["errors"]                                             # counts the whole test session
    for player in ("p1", "p1+p2"):                                         # two players on one line
        for side in g.SIDES:
            for over, under in ((None, 1.7), (1.7, None), (1.7, 1.7), (.6, 1.4)):
                g.reset()
                r = row(1, sport=sport, app=app, stat=stat, player=player, over=over, under=under, scout=own(.68, "A", side))
                if not r["offer"][side]["offered"]:
                    continue
                if app == "polymarket":
                    # The model's side survives a missing or expired receipt.
                    # Neither a single nor a pair can fund it on those terms.
                    assert_unpriced(r, sport, side)
                    r["offer"].update(seen_at=NOW-300, revision="old")
                    assert_unpriced(r, sport, side)
                    r["offer"].update(seen_at=NOW-1, revision="live")
                    if over == .6:
                        assert_unpriced(r, sport, side)  # 60 cents is an ask, never a decimal payout.
                        r["offer"]["over"].update(price=None, ask=.6)
                s = scout(r, sport=sport)["o1"]
                assert s["side"] == side and g.RANK.index(s["grade"]) >= g.RANK.index("A") and s["units"] > 0
                assert s["p_side"] == s["p_" + side] and s["p_over"] + s["p_under"] == pytest.approx(1, abs=2e-6)
    assert g.STATS["errors"] == before


# ------------------------------------------------------------------------------------------------------- NBA: price and model on one side
def _nba(model, book, **kw):
    held = {"p_over": model, "p_under": 1 - model, "hold": {"short": "No clear side"}} if model else {"hold": {"short": "No clear side"}}
    g.reset()
    return scout(row(1, sport="nba", app="prizepicks", stat="points", scout=held,
                     market_chance={"p_over": book, "p_under": 1 - book, "sources": 2}, **kw), sport="nba")["o1"]


@pytest.mark.parametrize("model,book,side", [(.42, .66, "over"), (.58, .34, "under")])
def test_an_nba_letter_needs_our_model_on_the_same_side(model, book, side, monkeypatch):
    s = _nba(model, book)
    assert (s["side"], s["grade"], s["units"], s["ap"]) == (side, "Lean", .5, "model+books") and s["p_side"] > .5559
    assert s["validation"]["detail"].endswith("Our model is on the other side, so this stays a Lean.")
    same = _nba(1 - model, book)
    assert (same["side"], same["grade"]) == (side, "B") and "other side" not in same["validation"]["detail"]
    monkeypatch.setenv("SCOUT_NBA_AGREE", "0")
    off = _nba(model, book)
    assert off["grade"] in ("B", "C") and off["p_side"] == s["p_side"] and "other side" not in off["validation"]["detail"]


def test_an_nba_line_without_a_model_keeps_the_letter_of_its_price():
    s = _nba(None, .66)
    assert s["ap"] == "books" and s["grade"] in ("B", "C")

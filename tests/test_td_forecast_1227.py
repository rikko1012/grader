"""sm-1t: anytime touchdowns, full game and first half, from forecast workload and the player's own recent touchdowns. Always 0U."""
import json

import pytest

import grade_every as g
import workspace_listings as lists
from history_point import derived_forecast as df
from history_point import td_forecast as td
from tests.test_display_stake_history_1226 import on, shown  # noqa: F401
from tests.test_grade_every_1223 import hist, row

FLAG = "SPORTS_PROJ_TD_1227"
FULL, HALF = "nfl|rush_rec_td|full_game", "nfl|rush_rec_td|first_half"
GAMES = [1, 0, 0, 1, 0, 0, 0, 1, 0, 0]


def line(period="full_game", role="WR", avg=.3, both=True, name="Test Player", app="underdog", **kw):
    r = row(sport="nfl", app=app, stat="rush_rec_td", history=hist(10, 3, avg), inventory_only=True, research_only=True, slip_ok=False, view_only=False,
            scout={"read_rev": "line-only", "hold": {"short": "Research", "reason": "No forecast"}})
    r["market"].update(period=period, stat_label="Anytime TDs")
    r["event"]["id"] = "nfl:espn:1"
    r["player"].update(id="nfl:player:espn:2", role=role, name=name)
    r["offer"].update(line=.5, offer_id=f"{app}-{period}")
    if not both:
        r["offer"]["under"] = None
        r["market"]["line_type"] = "over only"
    r["point_estimate"] = {"model": "history-p1", "projection": avg, "n": 10}
    r.update(kw)
    return r


def attach(r, work=None, games=GAMES):
    k = r["event"]["id"], r["player"]["id"]
    return df.attach(r, {(*k, "rec"): 5., (*k, "rush_att"): 15.} if work is None else work, None, None, games)


@pytest.mark.parametrize("key", sorted(td.fitted()))
def test_one_spread(key):
    for mu in (.03, .2, .5, .69, .8, 1.6):
        c = [td.over(key, mu, k / 2) for k in range(1, 12)]
        assert all(a >= b for a, b in zip(c, c[1:])) and .005 <= c[-1] <= c[0] <= .995
        assert abs(sum(td.below(key, mu, k) - td.below(key, mu, k - 1) for k in range(15)) - 1) < 1e-6
        assert abs(sum(k * (td.below(key, mu, k) - td.below(key, mu, k - 1)) for k in range(15)) - mu) < 1e-3
        mid = td.typical(key, mu)
        assert (mid > .5) == (td.over(key, mu, .5) > .5)


def test_own_touchdowns_and_the_half():
    base = td.mean(FULL, "WR", 5., [0] * 10)
    assert 0 < base < td.mean(FULL, "WR", 5., GAMES) < td.mean(FULL, "WR", 5., [1] * 10)
    assert td.mean(FULL, "RB", 10., GAMES) < td.mean(FULL, "RB", 18., GAMES)
    for role in ("RB", "WR", "TE"):
        assert td.mean(HALF, role, 6., GAMES) < td.mean(FULL, role, 6., GAMES)
    for bad in (dict(role="QB"), dict(role="FB"), dict(role=None), dict(work=None), dict(work=.2), dict(games=None), dict(games=[1, 0]), dict(games=[1, None, 0]),
                dict(games=[1] * 21)):
        a = dict(dict(role="WR", work=5., games=GAMES), **bad)
        assert td.mean(FULL, a["role"], a["work"], a["games"]) is None


def test_what_gets_a_number(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    assert attach(line()) and attach(line("first_half")) and attach(line(role="RB"))
    r = line()
    k = r["event"]["id"], r["player"]["id"]
    for bad, kw in ((line("q1"), {}), (line(role="QB"), {}), (line(role="FB"), {}), (line(), dict(work={(*k, "rush_att"): 15.})), (line(role="RB"), dict(work={(*k, "rec"): 5.})),
                    (line(), dict(games=None)), (line("first_half", avg=.15), {}), (line(point_estimate=None), {}), (line(point_estimate={"projection": .3, "n": 2}), {}),
                    (line(point_estimate={"projection": .3, "n": 10, "previous_clubs_only": True}), {}), (line(history={"prior_only": True}), {})):
        assert attach(bad, **kw) is None and "period_forecast" not in bad["scout"]
    assert attach(line("first_half", avg=.1)) and attach(line("first_half", avg=.22))
    monkeypatch.setenv(FLAG, "0")
    r = line()
    assert attach(r) is None and not df.needs("nfl", "rec")


@pytest.mark.parametrize("both", [True, False])
@pytest.mark.parametrize("guard", ["0", "1"])
def test_always_no_stake(monkeypatch, guard, both):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", guard)
    for role, games in (("WR", GAMES), ("RB", [2] * 20)):
        r = line(role=role, both=both)
        attach(r, games=games)
        for rec in (shown(r), g.view(r)):
            s = rec["scout"]
            assert s["units"] == s["units_model"] == 0 and s["stake_reason"] == "Touchdown projection for research. Stake 0U."
            assert rec["slip_ok"] is False and s["grade"] not in ("A", "A-", "A+", "B+")
            if both:
                assert (s["projection"] > .5) == (s["side"] == "over")


def printed(rows, **kw):
    return [r["scout"] for r in json.loads(g.build("nfl", json.dumps({"sport": "nfl", "records": rows}).encode(), **kw)[0])["records"]]


def test_order_and_the_quarter_scaled_from_the_game(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SPORTS_PROJ_PERIOD_1227", "0")
    game, half, quarter = line(avg=.4), line("first_half", avg=.05), line("q1", point_estimate=None, history=None)
    before = printed([game, half, quarter])
    attach(game)
    got = printed([game, half, quarter])
    assert got[0]["period_forecast"] and got[1:] == before[1:]                       # the scaled quarter does not move with the game's new number
    assert got[2]["projection"] <= got[1]["projection"] <= got[0]["projection"] or got[2] == before[2]
    high = line("first_half", avg=1.4)                                               # his half keeps an average above the game's new number
    before = printed([line(avg=2.4), high])
    game = line(avg=2.4)
    attach(game)
    assert printed([game, high]) == before


def test_the_games_come_from_the_checked_full_game_history(monkeypatch):
    seen = []
    monkeypatch.setattr(lists, "_history", lambda lg, r, proof, now, app=None: (seen.append((r[8], r[10])) or ("2", [["2026-12-20", "GB", 1], ["2026-12-13", "NE", 0]], {})))
    r = [None] * 15
    r[8], r[10] = "rush_rec_td", "first_half"
    assert lists._touchdowns("nfl", "underdog", r, {}, 0) == [1, 0] and seen == [("rush_rec_td", "full_game")] and r[10] == "first_half"
    r[8] = "rec"
    assert lists._touchdowns("nfl", "underdog", r, {}, 0) is None and len(seen) == 1
    monkeypatch.setattr(lists, "_history", lambda *a: (None, [], None))
    r[8] = "rush_rec_td"
    assert lists._touchdowns("nfl", "underdog", r, {}, 0) is None


def test_a_chance_of_60_percent_keeps_todays_reading_on_every_app(monkeypatch):
    import workspace_points
    monkeypatch.setenv(FLAG, "1")
    rows = [line(), line(app="prizepicks"), line(name="Other Player", app="underdog", both=True)]
    rows[2]["player"].update(id="nfl:player:espn:3", key="other")
    rows[2]["offer"]["offer_id"] = "other"
    before = printed(rows)
    for r in rows:
        attach(r)
    new = printed(rows)
    assert all("period_forecast" in s and s["ap"] == "model" for s in new)
    top = max(s["p_side"] for s in new)
    assert workspace_points.UNPROVEN_LIMIT == .60 and top < .6
    monkeypatch.setattr(workspace_points, "UNPROVEN_LIMIT", round(top, 3))
    assert printed(rows) == before                                                   # all of it: number, side, chance, letter, sentence, stake text
    assert g.view(rows[0])["scout"] == before[0]
    monkeypatch.setattr(workspace_points, "UNPROVEN_LIMIT", round(top, 3) + .001)
    assert printed(rows) == new
    monkeypatch.setattr(workspace_points, "UNPROVEN_LIMIT", .5)
    monkeypatch.setattr(td, "PROVEN", True)
    assert all("period_forecast" in s for s in printed(rows))


def test_a_side_line_or_a_period_line_at_the_limit(monkeypatch):
    """Every family: from 60% on a standard line the prop goes back, an alternate line of it says nothing about the prop."""
    import standard_line
    from tests.test_period_forecast_1227 import prop
    monkeypatch.setenv("SPORTS_PROJ_PERIOD_1227", "1")
    monkeypatch.setitem(g.WEIGHTS, "nba", (.72, .11, .6))
    monkeypatch.setattr(g, "CROWDED", {})

    def scouts(rows):
        body = g.build("nba", json.dumps({"sport": "nba", "records": rows}).encode())[0]
        return [r["scout"] for r in json.loads(body)["records"]]
    rows = [prop("first_half", 11., 9., line=5.5, app="prizepicks")]                 # Over far above 60%
    plain = [json.loads(json.dumps(r)) for r in rows]
    for r in plain:
        r["scout"].pop("period_forecast")
    assert scouts(rows) == scouts(plain) and scouts(rows)[0]["ap"] == "form"
    near = [prop("first_half", 11., 9., line=9.5, app="prizepicks")]
    assert scouts(near)[0]["ap"] == "model" and scouts(near)[0]["p_side"] < .6
    if standard_line.on():
        far = prop("first_half", 11., 9., line=3.5, app="prizepicks", oid="alt")
        far["market"]["line_type"] = "goblin"
        assert scouts([*near, far])[0]["ap"] == "model"


@pytest.mark.parametrize("period", ["full_game", "first_half"])
def test_a_card_never_reads_a_number_the_board_did_not(monkeypatch, period):
    """The offer keeps its revision when the forecast behind it moves or is withdrawn: the card then waits for the board."""
    monkeypatch.setenv(FLAG, "1")
    r = line(period)
    assert attach(r)
    _, reads, rows = g.build("nfl", json.dumps({"sport": "nfl", "records": [r]}).encode())
    base = dict(reads=reads, rows=rows, period_source=g._period_source("nfl"))
    read = reads[g.prop_key(r)]
    assert read.period and g._member_read("nfl", r, base) == (read, True)
    moved, gone = json.loads(json.dumps(r)), json.loads(json.dumps(r))
    moved["scout"]["period_forecast"]["mean"] += .1
    del gone["scout"]["period_forecast"]
    for other in (moved, gone):
        assert g._member_read("nfl", other, base) == (None, True)
    assert g._member_read("nfl", r, dict(base, period_source=("another poll", 0, 0))) == (None, True)
    monkeypatch.setenv(FLAG, "0")
    assert g._member_read("nfl", r, base) == (None, True)
    plain = line(period)
    _, reads, rows = g.build("nfl", json.dumps({"sport": "nfl", "records": [plain]}).encode())
    assert g._member_read("nfl", plain, dict(reads=reads, rows=rows)) == (reads[g.prop_key(plain)], False)


def test_a_switch_that_moves_makes_the_board_old(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    hit = {"period_switch": ("nfl", df.state("nfl"))}
    assert g._proof_fresh(hit)
    monkeypatch.setenv(FLAG, "0")
    assert not g._proof_fresh(hit)


def test_a_projection_is_gone_with_its_quote(monkeypatch):
    """Main's expiry comes first: an expired quote gives its projection to no other app, and brings no side or letter back."""
    monkeypatch.setenv(FLAG, "1")
    rec = line()
    assert attach(rec)
    read = g.Read("nfl", "rush_rec_td", "Anytime TDs")
    monkeypatch.setattr(g, "_donor_until", lambda r, now=None: 0.)
    assert read.add(rec, 1., shared=True) is False and read.period is None and not read.unproven


def test_a_pair_of_two_players_keeps_its_own_reading(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    a, b, c, d = (g.Read("nfl", "rush_rec_td") for _ in range(4))
    pair = line(app="prizepicks", name="First Man + Second Man", team="DAL")
    pair["market"].update(stat="pp_combo_x", stat_label="Anytime TDs (Combo)")
    pair["player"]["team"] = "DAL"
    monkeypatch.setitem(g._COMBO, "anytimetds", "rush_rec_td")
    for read, before, avg in ((a, c, .3), (b, d, .5)):
        r = line(avg=avg)
        before.add(r)
        assert attach(r)
        read.add(r)
        assert read.period and read.centre() != read.usual_centre()
    start = int(g._epoch(pair["event"]["start_utc"]) // 600)
    people = {(g._name("nfl", n), "DAL", start, "rush_rec_td", "full_game"): r for n, r in (("First Man", a), ("Second Man", b))}
    assert g._both_players(pair, people)[0] == pytest.approx(c.centre() + d.centre())

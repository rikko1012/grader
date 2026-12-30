"""sm-1p: a quarter or half read from the player's full-game forecast. Always 0U, one spread per prop, off = the board of before."""
import json

import pytest

import every_track
import grade_every as g
import workspace_listings as lists
from history_point import period_forecast as pf
from tests.test_display_stake_history_1226 import on, shown  # noqa: F401
from tests.test_grade_every_1223 import hist, row
from tests.test_member_inventory_1213 import FIXTURE, document

FLAG = "SPORTS_PROJ_PERIOD_1227"


@pytest.fixture(autouse=True)
def any_chance(monkeypatch):
    """These tests read lines far from the number. The 60% limit of unproven numbers has its own tests (test_td_forecast_1227.py)."""
    import workspace_points
    monkeypatch.setattr(workspace_points, "UNPROVEN_LIMIT", 2.)
EVENT, PID = "nba:espn:401910195", "nba:player:espn:778"


@pytest.mark.parametrize("key", sorted(pf.fitted()))
def test_one_spread(key):
    sport, stat, period = key.split("|")
    for full in (f for f in (1.5, 4., 9., 22., 48.) if f >= pf.fitted()[key]["least"]):
        for pos in pf.fitted()[key]["share"]:
            mu = pf.mean(sport, stat, period, pos, full, [0, 0, 0])
            half = pf.mean(sport, stat, "first_half", pos, full, [0, 0, 0])
            assert 0 < mu <= half <= full
            chances = [pf.over(key, mu, k / 2) for k in range(0, 80)]
            assert all(.005 <= p <= .995 for p in chances)
            whole = chances[1::2]                            # 0.5, 1.5, ...
            assert all(a >= b for a, b in zip(whole, whole[1:]))
            if period == "q1":
                assert all(pf.over(key, mu, k + .5) <= pf.over(f"{sport}|{stat}|first_half", half, k + .5) + 1e-9 for k in range(40))
            mid = pf.typical(key, mu)
            for k in range(30):
                if round(mid, 6) != k + .5 and .005 < pf.over(key, mu, k + .5) < .995:
                    assert (mid > k + .5) == (pf.over(key, mu, k + .5) > .5)


def test_missing_input_is_no_number():
    ok = ("nfl", "rec_yds", "first_half", "WR", 60., [1200, 600, 260])
    assert pf.mean(*ok) > 0
    for i, bad in ((1, "pass_yds"), (2, "q1"), (2, "q4"), (4, 7.), (3, "CB"), (3, None), (4, None), (4, 0), (4, float("nan")), (5, None), (5, [1, 2]), (5, [1, None, 2])):
        args = list(ok)
        args[i] = bad
        assert pf.mean(*args) is None
    for period in pf.PERIODS:                                # not better than the average in the test, or not certain on the live file
        assert pf.mean("nfl", "rush_yds", period, "RB", 60., [900, 450, 200]) is None
    more, less = (pf.mean("nfl", "rec_yds", "first_half", "WR", 60., [1200, h, 100]) for h in (800, 400))
    assert more > less


def test_only_a_tested_player_with_no_open_question():
    f = {"m": "sm-1", "mu": 21.4, "tp": 1}
    assert pf.full_game(f, None) == pf.full_game(f, "cap") == 21.4
    for code in ("av_out", "role_low", "ratio_high", "starter_change", "unsupported", "thin", "anything new"):
        assert pf.full_game(f, code) == 0
    assert pf.full_game(dict(f, tp=None), None) == 0 and pf.full_game(dict(f, m="mc-1"), None) is None and pf.full_game(None, None) is None
    x = dict(e="e", pid="p", st="points")
    assert pf.full_games({1: dict(x, pj=21.4), 2: dict(x, pj=21.4)}) == {("e", "p", "points"): 21.4}
    assert pf.full_games({1: dict(x, pj=21.4), 2: dict(x, pj=0)}) == {}
    assert pf.full_games({1: dict(x, pj=21.4, started=True), 2: x}) == {} == pf.full_games(None)


def listed(monkeypatch, flag="1", sums=(300, 150, 80), pj=21.4):
    monkeypatch.setenv(FLAG, flag)
    src = document()
    rows = src["books"][0]["rows"]
    series = [["2027-03-01", "GS", 8], ["2027-02-28", "NY", 0], ["2027-02-27", "NY", 15]]
    point = dict(model="history-p1", n=3, projection=7.5, through=series[0][0])
    keys = [lists._binding("nba", r) for r in rows]
    src["research"] = dict(v=1, at=FIXTURE, league="nba", series={k: ["778", series, point] for k in keys})
    if sums:
        src["research"]["period_sums"] = {k: list(sums) for k in keys}
    start = lists._iso(rows[0][1])
    event = dict(id=EVENT, id_kind="canonical", start_utc=start, lock_utc=start, status="scheduled", teams=["SA", "GS"], label="SA at GS")
    index = {("prizepicks", "full"): dict(e=EVENT, pid=PID, st="points", start=start, pkey="nbaplayerespn778", name="Test Guard",
                                          rec=json.dumps({"event": event}).encode(), **({} if pj is None else {"pj": pj}))}
    return json.loads(lists.build("nba", {"index": index, "gen": 1}, src, FIXTURE)["body"])["records"]


def test_the_listing_gets_its_block_and_nothing_else_moves(monkeypatch):
    new, old = listed(monkeypatch), listed(monkeypatch, "0")
    assert [r["event"]["id"] for r in new] == [EVENT] * 2
    for a, b in zip(new, old):
        block = a["scout"].pop("period_forecast")
        assert block["model"] == "sm-1p" and block["part"] == f"nba|points|{a['market']['period']}"
        assert a == b and a["scout"]["forecast_at"] is None and a["scout"]["projection"] is None
    for missing in (dict(sums=None), dict(pj=None), dict(pj=0)):
        assert listed(monkeypatch, **missing) == old


def source(lg, stat, period, mu, line=1.5, **kw):
    r = row(sport=lg, app=kw.pop("app", "prizepicks"), stat=stat, history=hist(10, 2, 9.), inventory_only=True, research_only=True, slip_ok=False,
            view_only=False, scout={"read_rev": "line-only", "hold": {"short": "Research", "reason": "No forecast"},
                                    "period_forecast": pf.block(f"{lg}|{stat}|{period}", mu)})
    r["market"]["period"] = period
    r["offer"]["line"] = line
    return r


@pytest.mark.parametrize("guard", ["0", "1"])
@pytest.mark.parametrize("unsupported", ["0", "1"])
@pytest.mark.parametrize("mu", [.4, 1.2, 2., 9., 60.])
def test_always_no_stake(monkeypatch, guard, unsupported, mu):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", guard)
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", unsupported)
    for line in (.5, 1.5, 4.5, 20.5, 60.5):
        r = source("nba", "points", "first_half", mu, line)
        for rec in (shown(r), g.view(r)):
            s = rec["scout"]
            assert s["units"] == s["units_model"] == 0 and s["no_stake"] == "unmatched_forecast"
            assert s["stake_reason"] == "Period projection for research. Stake 0U."
            assert rec["slip_ok"] is False and rec["research_only"] is True and every_track._personal_only(rec)
            assert s["ap"] == "model" and abs(s["p_over"] + s["p_under"] - 1) < 1e-9
            assert (s["projection"] > line) == (s["side"] == "over") or round(s["projection"], 1) == line
            assert "full-game forecast" in s["validation"]["detail"] and "No bet" not in json.dumps(rec)


def test_two_apps_two_numbers_one_projection(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    read = g.Read("nfl", "rec_yds", "Rec Yards")
    rows = [source("nfl", "rec_yds", "first_half", 29.3, n, app=app) for app, n in (("prizepicks", 25.5), ("underdog", 26.5))]
    for r in rows:
        read.add(r)
    a, b = (g.view(r, read)["scout"] for r in rows)
    assert a["projection"] == b["projection"] == round(pf.typical("nfl|rec_yds|first_half", 29.3), 2) and a["p_over"] > b["p_over"]


def test_switch_off_reads_the_average_again(monkeypatch):
    r = source("nba", "points", "q1", 3.)
    plain = json.loads(json.dumps(r))
    del plain["scout"]["period_forecast"]
    monkeypatch.setenv(FLAG, "0")
    got = g.view(r)
    got["scout"].pop("period_forecast")
    assert {k: v for k, v in got["scout"].items() if k != "stake_reason"} == {k: v for k, v in g.view(plain)["scout"].items() if k != "stake_reason"}


@pytest.mark.parametrize("unsupported", ["0", "1"])
def test_the_same_player_under_another_apps_id_is_held_too(monkeypatch, unsupported):
    """His line there has no history of its own. It shares the prop's number, so it shares the 0U and the sentence."""
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", unsupported)
    read = g.Read("nba", "rebounds", "Rebounds")
    read.add(source("nba", "rebounds", "q1", 4.))
    other = source("nba", "rebounds", "q1", 4., app="underdog")
    del other["scout"]["period_forecast"]
    other["history"] = None
    s = g._supported_stake(g._view(other, read), other)["scout"]
    assert s["projection"] == round(pf.typical("nba|rebounds|q1", 4.), 2) and s["period_forecast"]["mean"] == 4.
    assert s["units"] == s["units_model"] == 0 and s["stake_reason"] == "Period projection for research. Stake 0U."


def test_the_index_keeps_the_raw_mean_not_the_corrected_one(monkeypatch):
    """pa-1b pulls the shown NFL number toward the line. The period shares were tested on the mean before it."""
    import workspace_sports as ws
    ca = {"po": .43, "pu": .57, "pp": 0., "raw": [.25, .75, 0.], "v": "pa-1b:2026-12-14", "mode": "L", "mu": 55.5, "mu0": 48.}
    m = {"e": "e1", "pid": "p1", "n": "A Player", "st": "rec_yds", "sc": "full_game", "tm": "SF", "k": "e1|p1|rec_yds|full_game"}

    def item(b=None, tp=1, **q):
        doc = {"events": {"e1": {"start_utc": "2027-01-03T18:00:00Z"}}, "stats": {}, "fc": {"f1": {"m": "sm-1", "mu": 48., "po": .25, "pu": .75, "pp": 0., "tp": tp}}}
        quote = dict({"p": "underdog", "l": 60.5, "v": "balanced", "o": [1, 1], "r": "r1", "f": "f1", "ca": ca, "x": {"b": b, "t": "held"} if b else {}}, **q)
        rec, x = ws.record_of("nfl", doc, m, quote, {})
        return rec, x
    monkeypatch.setenv(FLAG, "1")
    rec, x = item()
    assert rec["scout"]["projection"] == 55.5 and x["pj"] == 48.
    assert item("cap")[1]["pj"] == 48.                       # about a price, not about the player
    for code in ("ratio_high", "ratio_low", "role_high", "role_low", "floor", "certain", "thin", "stale", "av_out"):
        assert item(code)[1]["pj"] == 0, code
    assert item(tp=None)[1]["pj"] == 0
    monkeypatch.setenv(FLAG, "0")
    off, y = item()
    assert "pj" not in y and off == rec


# ------------------------------------------------------------------------------------------------ second round: size, ceiling, withheld states
def bare(lg="nfl", stat="rec_yds", period="first_half", avg=30., role="WR", **kw):
    r = source(lg, stat, period, 1.)
    del r["scout"]["period_forecast"]
    r["event"]["id"] = "e"
    r["player"].update(id="p", role=role)
    r["point_estimate"] = {"model": "history-p1", "projection": avg, "n": 10}
    r.update(kw)
    return r


def got(r, full=60., sums=(1200, 600, 260), other=None):
    return pf.attach(r, {("e", "p", r["market"]["stat"]): full}, list(sums), other)


def test_from_the_size_of_average_where_it_beat_the_average():
    assert got(bare(avg=24.)) and got(bare(avg=23.9)) is None
    assert got(bare(stat="rec", period="q1", avg=.6), 5., (100, 50, 24)) and got(bare(stat="rec", period="q1", avg=.59), 5., (100, 50, 24)) is None
    assert got(bare("nba", "assists", "q1", .49, "G"), 5., (100, 50, 24)) is None
    assert "nfl|rec_yds|q1" not in pf.fitted()


def test_a_first_quarter_never_stands_above_the_first_half():
    half = bare(stat="rec", avg=1.5)
    new = pf.typical("nfl|rec|first_half", got(half, 3., (60, 30, 14)))
    low = {"projection": .5, "n": 10}                        # his first quarter keeps today's average: under .6
    assert got(bare(stat="rec", avg=1.5), 3., (60, 30, 14), low)
    new = pf.typical("nfl|rec_yds|first_half", got(bare()))      # his first quarter always keeps today's average
    assert got(bare(), other={"projection": new - .1, "n": 10})
    r = bare()
    assert got(r, other={"projection": new + .1, "n": 10}) is None and "period_forecast" not in r["scout"]
    quarter = bare(stat="rec", period="q1", avg=.9)
    assert got(quarter, 5., (100, 50, 24), {"projection": .7, "n": 10}) is None       # the half keeps .7 there


@pytest.mark.parametrize("why, kw", [
    ("no point", dict(point_estimate=None)), ("too few games", dict(point_estimate={"projection": 30., "n": 2})),
    ("no count", dict(point_estimate={"projection": 30.})), ("no number", dict(point_estimate={"projection": None, "n": 10})),
    ("another club", dict(point_estimate={"projection": 30., "n": 10, "previous_clubs_only": True})),
    ("last season only", dict(history={"prior_only": True}))])
def test_no_number_where_the_average_is_withheld(why, kw):
    r = bare(**kw)
    assert got(r) is None and "period_forecast" not in r["scout"], why


def test_another_clubs_games_withhold_it_for_the_whole_prop(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    a, b = source("nfl", "rec", "q1", 1.), source("nfl", "rec", "q1", 1., app="underdog")
    b["point_estimate"] = {"projection": 1., "n": 10, "previous_clubs_only": True}
    for order in ((a, b), (b, a)):
        read = g.Read("nfl", "rec", "Receptions")
        for r in order:
            read.add(r)
        assert not read.period


STATES = {
    "the series is not bound to this player": lambda s, k: s["series"].pop(k),
    "the count of games differs": lambda s, k: s["series"][k][2].update(n=4),
    "the newest game differs": lambda s, k: s["series"][k][2].update(through="2027-02-28"),
    "no point": lambda s, k: s["series"][k].__setitem__(2, None),
    "the results are too old": lambda s, k: s.update(at=FIXTURE - 2401),
    "another league": lambda s, k: s.update(league="nfl"),
    "no sums": lambda s, k: s["period_sums"].pop(k),
}


@pytest.mark.parametrize("state", STATES)
def test_the_listing_in_every_withheld_state(monkeypatch, state):
    real = lists.build

    def build(lg, snap, src, now):
        for r in src["books"][0]["rows"]:
            STATES[state](src["research"], lists._binding("nba", r)) if state not in ("the results are too old", "another league") else STATES[state](src["research"], None)
        return real(lg, snap, src, now)
    monkeypatch.setattr(lists, "build", build)
    new = listed(monkeypatch)
    assert len(new) == 2 and not any("period_forecast" in r["scout"] for r in new)


def test_after_the_lock_there_is_no_row_and_no_reading(monkeypatch):
    real = lists.build
    monkeypatch.setattr(lists, "build", lambda lg, snap, src, now: real(lg, snap, src, FIXTURE + 300) or {"body": '{"records": []}'})
    assert listed(monkeypatch) == []
    monkeypatch.setenv(FLAG, "1")
    r = source("nba", "points", "q1", 5.)
    r["event"]["lock_utc"] = r["event"]["start_utc"] = "2026-01-01T00:00:00Z"
    s = g.view(r)["scout"]
    assert s.get("projection") is None and s.get("grade") is None


@pytest.mark.parametrize("sport, stat, period, top", [("nba", "points", "q1", .5890), ("nfl", "rec", "q1", .5744)])
def test_the_letter_ceiling_is_the_clamp_of_the_recent_games(monkeypatch, sport, stat, period, top):
    monkeypatch.setenv(FLAG, "1")
    assert g._sig(g.FORM_SLOPE[sport] * g.CLAMP) == pytest.approx(top, abs=1e-4) and g.letter(sport, top, 1.) == "B"
    r = source(sport, stat, period, 1., .5)
    for side in g.SIDES:
        assert g._no_better("A", r, side, True) == "B" and g._no_better("Lean", r, side, True) == "Lean" and g._no_better("D", r, side, True) == "D"
    if sport == "nba":                                       # CROWDED stops a chance of this kind just under 60% there
        return
    monkeypatch.setattr(pf, "over", lambda *a: .995)
    monkeypatch.setitem(g.WEIGHTS, sport, (.72, .11, .30))
    assert g.view(r)["scout"]["grade"] == "B" and g.view(r)["scout"]["p_side"] > .6
    monkeypatch.setattr(pf, "PROVEN", True)
    assert g.view(r)["scout"]["grade"] == "A"


@pytest.mark.parametrize("why", ["forecast hours old", "chance withheld", "ruled out", "starter changed"])
def test_a_withheld_full_game_forecast_gives_no_number(monkeypatch, why):
    """An old forecast is no longer sent with the line (snapshots.league_stale); every other hold travels as a code on the quote."""
    import workspace_sports as ws
    monkeypatch.setenv(FLAG, "1")
    fc = {"f1": {"m": "sm-1", "mu": 21.4, "po": .5, "pu": .5, "pp": 0., "tp": 1}}
    doc = {"events": {"e1": {"start_utc": "2027-04-30T18:00:00Z"}}, "stats": {}, "fc": fc}
    m = {"e": "e1", "pid": "p1", "n": "Test Guard", "st": "points", "tm": "SA", "k": "e1|p1|points|full_game"}
    q = {"p": "underdog", "l": 20.5, "v": "balanced", "o": [1, 1], "r": "r1", "f": "f1", "x": {}}
    assert ws.record_of("nba", doc, m, q, {})[1]["pj"] == 21.4
    held = dict(q, f=None) if why == "forecast hours old" else dict(q, x={"b": {"chance withheld": "unsupported", "ruled out": "av_out", "starter changed": "starter_change"}[why], "t": why, "wh": 1})
    x = ws.record_of("nba", doc, m, held, {})[1]
    assert not x.get("pj") and pf.full_games({1: x}) == {}
    # another app's line of the same player, not held yet, does not bring the number back; an old forecast is missing from every line
    fresh = ws.record_of("nba", doc, m, dict(q, p="prizepicks", r="r2"), {})[1]
    if why != "forecast hours old":
        assert pf.full_games({1: x, 2: fresh}) == {}
    assert listed(monkeypatch, pj=x.get("pj")) == listed(monkeypatch, "0")


# ------------------------------------------------------------------------------------------------ release: one league alone, and the printed order
@pytest.mark.parametrize("value, nba, nfl", [("1", True, True), ("nba", True, False), (" NBA ", True, False), ("nfl", False, True), ("0", False, False),
                                             ("", False, False), ("nhl", False, False), ("off", False, False)])
def test_one_league_alone(monkeypatch, value, nba, nfl):
    monkeypatch.setenv(FLAG, value)
    assert (pf.on("nba"), pf.on("nfl"), pf.on()) == (nba, nfl, nba or nfl)
    for lg, stat, want in (("nba", "points", nba), ("nfl", "rec", nfl)):
        read = g.Read(lg, stat, stat)
        read.add(source(lg, stat, "first_half", 9.))
        assert bool(read.period) is want
        s = g.view(source(lg, stat, "first_half", 9.))["scout"]
        assert s["units"] == 0 and (s["ap"] == "model") is want


def board(rows):
    return json.dumps({"sport": rows[0]["sport"], "records": rows}, separators=(",", ":")).encode()


def printed(rows):
    body, reads, scouts = g.build(rows[0]["sport"], board(rows))
    return [r["scout"] for r in json.loads(body)["records"]], reads


def prop(period, mu=None, avg=None, app="underdog", line=9.5, player="Test Guard", oid=None):
    r = source("nba", "points", period, mu or 1., line, app=app)
    if mu is None:
        del r["scout"]["period_forecast"]
    if avg is not None:
        r["point_estimate"] = {"model": "history-p1", "projection": avg, "n": 10}
        r["history"] = hist(10, 2, avg)
    r["player"]["name"] = player
    r["offer"]["offer_id"] = oid or f"{app}-{period}-{line}"
    return r


def test_the_printed_first_quarter_half_and_game_stand_in_order(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    half = pf.typical("nba|points|first_half", 11.)
    old = [r for r in printed([prop("first_half", avg=7., line=9.5)])[0]]
    for app in ("underdog", "prizepicks"):                   # the longer part of the game may stand on another app's row, with another spelling
        rows = [prop("first_half", 11., 7.), prop("full_game", avg=half - 2., app=app, line=8.5, player="Test Guard Jr.")]
        got, reads = printed(rows)
        assert "period_forecast" not in got[0] and got[0] == old[0]
        assert got[0]["units"] == 0 and got[0]["stake_reason"] == old[0]["stake_reason"] != "Period projection for research. Stake 0U."
        rec = g.view(rows[0], reads[g.prop_key(rows[0])])    # the card reads the board's own decision
        assert rec["scout"] == got[0]
        got, _ = printed([rows[0], prop("full_game", avg=half + 6., app=app, line=14.5)])
        assert got[0]["period_forecast"] and got[0]["projection"] == round(half, 2)


def test_a_withdrawn_half_takes_the_first_quarter_with_it(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    rows = [prop("q1", 6., 3., line=5.5), prop("first_half", 11., 4., line=9.5), prop("full_game", avg=6., line=6.5)]
    got, _ = printed(rows)
    assert not any("period_forecast" in s for s in got)
    q1, first_half, full = (s["projection"] for s in got)
    assert q1 <= first_half <= full
    plain = [json.loads(json.dumps(r)) for r in rows]
    for r in plain:
        r["scout"].pop("period_forecast", None)
    assert got == printed(plain)[0]


@pytest.mark.parametrize("kind, line, payout", [("goblin", 4.5, 1.), ("demon", 14.5, 1.)])
def test_an_alternate_without_a_number_loses_the_withdrawn_letter_too(monkeypatch, kind, line, payout):
    """Its letter is the one of the standard line. Printed without a number, it must still go back with the prop."""
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setitem(g.WEIGHTS, "nba", (.72, .11, .6))    # a new number whose letter differs from the recent games'
    monkeypatch.setattr(pf, "PROVEN", True)
    alt = prop("first_half", avg=7., app="prizepicks", line=line)
    alt["market"]["line_type"] = kind
    alt["offer"]["under"] = None
    rows = [alt, prop("first_half", 11., 7., app="prizepicks", line=6.5), prop("full_game", avg=6., app="prizepicks", line=6.5)]
    plain = [json.loads(json.dumps(r)) for r in rows]
    for r in plain:
        r["scout"].pop("period_forecast", None)
    kept, was = printed(rows[:2])[0], printed(plain)[0]
    assert kept[0].get("projection") is None or "period_forecast" in kept[0]
    assert kept[0] != was[0]                                 # the new number does speak on this line while it stands
    assert printed(rows)[0] == was


def test_an_extra_tab_keeps_the_boards_decision(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    _, reads, _ = g.build("nba", board([prop("first_half", 11., 7.)]))
    tab = [prop("first_half", avg=7., app="sleeper", line=8.5), prop("full_game", avg=5., app="sleeper", line=5.5)]
    body, _, _ = g.build("nba", board(tab), base=reads)
    assert json.loads(body)["records"][0]["scout"]["projection"] == round(pf.typical("nba|points|first_half", 11.), 2)


def test_the_admin_list_shows_one_league_as_on():
    import scout_flags as sf
    for value, on in (("1", True), ("nba", True), ("nfl", True), ("0", False)):
        for service in sf.PROCESSES:
            assert {s["name"]: s["on"] for s in sf.effective(service, {FLAG: value})["switches"]}[FLAG] is on
    env = {FLAG: "nba"}
    sf.apply(sf.WEB, env)
    assert env[FLAG] == "nba"


def test_the_listing_follows_the_league(monkeypatch):
    assert listed(monkeypatch, "nba") == listed(monkeypatch, "1") and listed(monkeypatch, "nfl") == listed(monkeypatch, "0")


@pytest.mark.parametrize("stat,scope,n", [
    ("rec", "q1", 6174), ("rec", "first_half", 6174), ("rec_yds", "first_half", 6166),
])
def test_receiving_fit_does_not_mix_old_period_means(monkeypatch, stat, scope, n):
    monkeypatch.setenv(FLAG, "1")
    key = pf.part("nfl", stat, scope)
    assert pf.fitted()[key]["rows"] == n
    mu = pf.mean("nfl", stat, scope, "WR", 40. if stat == "rec_yds" else 4., [0, 0, 0])
    b = pf.block(key, mu)
    assert b["model"] == "sm-1p-r2" and pf.read(b) == (key, mu)
    assert pf.read(dict(b, model="sm-1p")) is None
    assert pf.read(dict(b, part=["nfl"])) is None
    assert pf.read(dict(b, part="nba|points|q1")) is None
    assert pf.block("nba|points|q1", 3.)["model"] == "sm-1p"
    r = source("nfl", stat, scope, mu)
    read = g.Read("nfl", stat, "Receptions" if stat == "rec" else "Rec Yards")
    r["scout"]["period_forecast"]["model"] = "sm-1p"
    read.add(r)
    assert read.period is None

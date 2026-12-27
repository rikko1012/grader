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
EVENT, PID = "nba:espn:401910195", "nba:player:espn:778"


@pytest.mark.parametrize("key", sorted(pf.fitted()))
def test_one_spread(key):
    sport, stat, period = key.split("|")
    for full in (1.5, 4., 9., 22., 48.):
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
    ok = ("nfl", "rec_yds", "q1", "WR", 60., [1200, 600, 260])
    assert pf.mean(*ok) > 0
    for i, bad in ((1, "pass_yds"), (2, "q4"), (3, "CB"), (3, None), (4, None), (4, 0), (4, float("nan")), (5, None), (5, [1, 2]), (5, [1, None, 2])):
        args = list(ok)
        args[i] = bad
        assert pf.mean(*args) is None
    assert pf.mean("nfl", "rush_yds", "q1", "RB", 60., [900, 450, 200]) is None      # not better than the average in the test
    more, less = (pf.mean("nfl", "rec_yds", "q1", "WR", 60., [1200, 600, q]) for q in (400, 100))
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
                                    "period_forecast": {"model": "sm-1p", "part": f"{lg}|{stat}|{period}", "mean": mu}})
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
    rows = [source("nfl", "rec_yds", "q1", 9.3, n, app=app) for app, n in (("prizepicks", 5.5), ("underdog", 6.5))]
    for r in rows:
        read.add(r)
    a, b = (g.view(r, read)["scout"] for r in rows)
    assert a["projection"] == b["projection"] == round(pf.typical("nfl|rec_yds|q1", 9.3), 2) and a["p_over"] > b["p_over"]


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

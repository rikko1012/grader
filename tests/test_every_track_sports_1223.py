"""et-1 on soccer, tennis and the new sports: the same path (check, receipt, result) as tests/test_every_track_1223.py, on their own
boards and settlement routes."""
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import every_track as et
import grade_every
import server
import workspace_api
from tests.test_every_track_1223 import mine, one, played, tracked, wire
from tests.test_slip_expansion_1126 import exp  # noqa: F401
from tests.test_workspace_all_sports import env, get  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401


@pytest.fixture
def every(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    grade_every.reset()
    yield
    grade_every.reset()


def pair(sport, stat, **kw):
    """Two games, so that the two lines make an entry."""
    return [offer(sport, "c1", stat=stat, line=2.5, **kw),
            offer(sport, "c2", stat=stat, line=2.5, team="CCC", team_name="Lynx", opponent="DDD", teams=["CCC", "DDD"], match="CCC @ DDD",
                  player="Robin Vale")]


def against(fx, sport, *at):
    """Lines sold on the Over only whose saved forecast is on the Under: the sport's own board leaves them without a pick."""
    doc = fx.exp["docs"][sport]
    for i in at:
        o = doc["offers"][i]
        o["sides"] = {"over": {}}
        next(f for f in doc["forecasts"].values() if f["offer_id"] == o["offer_id"]).update(side="under", p_over=.4, p_under=.6, p_side=.6, projection=2.1, grade=None)


def layer(fx, sport):
    st, doc = get(fx, f"board?sport={sport}")
    assert st == 200, doc
    return [r for r in doc["records"] if r["scout"].get("ga")]


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_soccer_and_tennis_lines_check_track_and_settle_on_their_saved_forecast(exp, every, sport):
    against(exp, sport, 0, 2)
    rows = [r for r in layer(exp, sport) if r["scout"].get("ap")]
    assert len(rows) == 2 and all(r["scout"]["side"] == "over" for r in rows)
    for r in rows:
        got, s = one(exp, r), r["scout"]
        assert got["ok"], got["problems"]
        assert (got["current"]["shown"]["grade"], got["current"]["shown"]["units"], got["current"]["shown"]["p"]) == (s["grade"], s["units"], s["p_side"])
        # An unavailable model side can be tracked manually on the
        # offered side, but carries no allocation from the model.
        assert s["units"] == 0 and s["no_stake"] in ("model_zero", "missing_history")
        assert r["slip_ok"] is False and r["research_only"] is True
    r = rows[0]
    rid = tracked(exp, wire(r))
    v = next(x for x in mine(exp)["receipts"] if x["id"] == rid)
    assert v["every"]["mark"] == "ga-1" and v["units"] == r["scout"]["units"] and v["forecast_id"].startswith(f"fc-{sport}-")
    over = r["scout"]["side"] == "over"
    exp.exp["settle"][v["forecast_id"]] = {"line": 2.5, "actual": 4 if over else 1, "known_at": "2026-12-24T01:00:00Z", "review_id": "r1"}
    played()
    v = next(x for x in mine(exp)["receipts"] if x["id"] == rid)
    assert v["status"] == "hit" and v["final"] == (4 if over else 1)


def test_a_line_offered_on_one_side_is_a_pick_on_that_side(exp, every):
    against(exp, "soccer", 0)
    r = next(x for x in layer(exp, "soccer") if x["scout"].get("ap"))
    assert r["scout"]["side"] == "over" and one(exp, r)["ok"]
    assert "side" in [p["code"] for p in one(exp, r, "under")["problems"]]


@pytest.mark.parametrize("sport, stat", [("cfb", "rec"), ("nhl", "points"), ("cbb", "points")])
def test_a_new_sport_line_checks_and_tracks_with_the_layers_numbers(ns, every, monkeypatch, sport, stat):
    publish(ns, monkeypatch, sport, pair(sport, stat), p_over=.61)
    monkeypatch.setenv(SW[sport], "1")
    rows = layer(ns, sport)
    assert len(rows) == 2
    r = next(x for x in rows if x["player"]["team"] == "AAA")
    s = r["scout"]
    got = one(ns, r)
    assert got["ok"], got["problems"]
    assert got["current"]["shown"]["grade"] == s["grade"] and got["current"]["shown"]["units"] == s["units"] > 0
    rid = tracked(ns, wire(r))
    v = next(x for x in mine(ns)["receipts"] if x["id"] == rid)
    assert (v["grade"], v["units"], v["displayed_p"]) == (s["grade"], s["units"], s["p_side"]) and v["every"]["settles"] is True
    assert v["every"]["version"] == grade_every.VERSION
    assert not workspace_api._check_one(server, wire(r), None, {}, datetime.now(timezone.utc), {sport: True}, automated=True)["ok"]
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
    assert not one(ns, r)["ok"]


# ---------------------------------------------------------------------------------------------------------------- where a result is read
START = "2026-12-26T18:00:00+00:00"


def bare(sport, stat, scope="full_game", app="underdog", /, **log):
    """A line with no saved forecast, bound to the source's own game and player by the research pass."""
    src = "nhl" if sport == "nhl" else "espn"
    log = dict({"event_id": f"{sport}:{src}:55", "player_id": f"{sport}:{src}:7", "stat": stat, "scope": scope, "games": [{"value": 1}]}, **log)
    rec = {"sport": sport, "event": {"id": f"{sport}:book:e"}, "player": {"id": "p", "name": "A B"}, "market": {"stat": stat, "period": scope},
           "offer": {"platform": app, "offer_id": "n-1", "line": .5}, "scout": {}}
    return rec, {"x": {"row": {"offer": {"offer_id": "o", "start": START}, "research_log": log}}, "listing": False, "key": None, "rec": rec, "snap": {}}


def kind(*a, app="underdog", **log):
    rec, got = bare(*(a + ("full_game",) if len(a) == 2 else a), app, **log)
    return et.settle_of(rec, got, "over")


def test_a_bound_line_without_a_forecast_reads_the_box_score():
    s = kind("nhl", "first_goal_scorer")
    assert s["kind"] == et.BOX and s["ref"]["event"] == "nhl:nhl:55" and s["ref"]["player"] == "nhl:nhl:7" and s["ref"]["start"] == START
    assert s["key"] == et.box_key(s["ref"]) and s["forecast_id"] == et.NO_ID
    assert kind("cfb", "rec_yds", "first_half")["kind"] == et.BOX


@pytest.mark.parametrize("log", [dict(games=[]), dict(stat="other"), dict(scope="q2"), dict(event_id="cfb:underdog:5"), dict(player_id="nhl:nhl:7"),
                                 dict(prior_only=True), dict(participants=[1, 2]), dict(schedule_difference=True), dict(late_roster_at="x")])
def test_an_unproved_binding_never_promises_a_result(log):
    s = kind("cfb", "rec", **log)
    assert s["kind"] is None and s["ref"] is None and s["why"] and s["key"].startswith("every|none|cfb|")


def test_starter_stats_no_rule_is_published_for_are_named():
    assert kind("nhl", "saves", app="prizepicks")["why"] == et.STARTER
    assert kind("nhl", "saves", app="underdog")["kind"] == et.BOX
    assert kind("mlb", "pitcher_outs")["why"] == et.STARTER


def soccer(**f):
    f = dict({"id": "f1", "line": .5}, **f)
    rec = bare("soccer", "shots")[0]
    return et.settle_of(rec, {"x": {"forecast": f, "offer": {"offer_id": "9"}}, "listing": False}, "over")


def test_soccer_halves_extra_time_and_other_lines_have_no_result():
    assert soccer()["kind"] == "forecast" and soccer()["key"] == "soccer|f1|over|0.5"
    assert soccer(history_scope="first_half")["why"] == et.SOCCER_HALF
    assert soccer(settlement_scope="regulation_plus_extra_time")["why"] == et.EXTRA_TIME
    assert soccer(line=1.5)["why"] == et.UNMATCHED and soccer(id=None)["why"] == et.UNMATCHED


def one_app_side(exp, units=1.):
    """Underdog sells this line on Grader's side only and the soccer model's own letter stands (Thierno Barry Over 2.5, Dec 23): a stake, a
    result that can be read, and no mark of the every-line layer."""
    from tests.test_slip_expansion_1126 import _fkey, adapter
    doc = exp.exp["docs"]["soccer"]
    for o, sides in ((doc["offers"][0], ("over",)), (doc["offers"][1], ("over", "under"))):          # the second is the entry's other pick
        f, research = doc["forecasts"].pop(_fkey(o)), doc["research"].pop(adapter._key(o))
        o.update(platform="underdog", variant="balanced", sides={s: {"multiplier": 1.0} for s in sides})
        f.update(platform="underdog", units=units)
        doc["forecasts"][_fkey(o)], doc["research"][adapter._key(o)] = f, research
    doc["sources"]["underdog"] = dict(doc["sources"]["prizepicks"])
    st, got = get(exp, "board?sport=soccer")
    assert st == 200, got
    return next(r for r in got["records"] if r["offer"]["platform"] == "underdog" and not r["offer"]["under"]["offered"])


def test_zero_soccer_allocation_cannot_become_staked_on_an_offered_side(exp, every):
    r = one_app_side(exp, units=0.)
    assert r["scout"]["units"] == 0 and r["scout"]["no_stake"] == "model_zero"
    assert grade_every.for_slips("soccer", [r])[0].get("slip_ok") is False


def test_a_positive_archived_amount_never_appears_on_a_current_zero(exp, every, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    r = one_app_side(exp, units=1.)
    s = r["scout"]
    assert s["units"] == s["units_model"] == 0
    assert s["stake_reason"] == "Stake 0U."
    assert grade_every.for_slips("soccer", [r])[0].get("slip_ok") is False


def test_a_staked_soccer_line_underdog_sells_on_graders_side_only_goes_on_a_slip(exp, every, monkeypatch):
    # A real positive source and the stake-enabled adapter. With stakes off
    # this adapter explicitly publishes 0U even for a positive archive.
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    r = one_app_side(exp)
    s = r["scout"]
    assert (r["slip_ok"], s["side"], bool(s.get("ga")), r["offer"]["under"]["offered"]) == (True, "over", False, False) and s["units"] > 0
    got = one(exp, r)
    assert got["ok"], got["problems"]
    assert (got["current"]["shown"]["grade"], got["current"]["shown"]["units"]) == (s["grade"], s["units"])
    assert "side" in [p["code"] for p in one(exp, r, "under")["problems"]]
    rid = tracked(exp, wire(r))
    v = next(x for x in mine(exp)["receipts"] if x["id"] == rid)
    assert (v["grade"], v["units"], v["forecast_id"]) == (s["grade"], s["units"], "fc-soccer-0")
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
    assert "not_gradable" in [p["code"] for p in one(exp, r)["problems"]]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_puts_that_line_on_the_slip_too(exp, every, monkeypatch):
    """The plus was drawn and its press answered "One side offered. Open this line in Underdog instead."."""
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    r = one_app_side(exp)
    both = dict(r, offer=dict(r["offer"], over=dict(r["offer"]["over"], offered=False), under={"offered": True, "payout": 1.0, "price": None}))
    src = (Path(server.__file__).parent / "web" / "upgrade.js").read_text(encoding="utf-8")
    layer = next(x for x in src.splitlines() if x.startswith("  const layerLeg = "))
    refusal = src[src.index("  const gaGuards"):src.index("  /* Facts about one leg")]
    run = ("const T={legs:[]},MAX_LEGS=6,started=()=>false,startWord=()=>'',when=()=>'',slipOffer=()=>true,oneSided=()=>false,oneSidedNote=()=>'',held=()=>false,"
           "cap=s=>s;let R={me:{features:%s},boards:{}};\n%s\n%s\nconsole.log(JSON.stringify(%s.map(r=>addRefusal(r,r.offer.over.offered?'over':'under'))))")
    says = {}
    for on in (True, False):
        code = run % (json.dumps({"ga_guards": True, "every_track": on}), layer, refusal, json.dumps([r, both]))
        out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True, timeout=30, encoding="utf-8")
        assert out.returncode == 0, out.stderr
        says[on] = json.loads(out.stdout)
    assert says[True] == [None, "One side offered. Open this line in Underdog instead."]                     # the other side stays refused
    assert says[False][0] == "One side offered. Open this line in Underdog instead."

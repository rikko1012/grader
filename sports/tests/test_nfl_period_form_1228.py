"""Offline SQL -> optional receipt -> held board, player and slip copies."""
import base64
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import zlib

import pytest

import grade_every
from history_point import ladders, nfl_period_form as form, offer_stats
from sports import listed, listed_research as research, names, nfl_period_form as worker
from sports.tests.test_nfl_period_gaps_1220 import build, NOW as CLOCK, PID, WHO
import workspace_ladders as cards
import workspace_listings as web

NOW = int(CLOCK)
TIP = NOW + 14400
BOOK = "prizepicks"
RB = "124"
FLAG = "SPORTS_NFL_PERIOD_FORM_1228"


def line(scope="q1", *, runner=False, yards=False):
    if runner:
        return ["200" if scope == "full_game" else "201", TIP, "601", "40" if scope == "full_game" else "41",
                "Test Runner", "IND", "TEN", "RB", "rush_rec_td", "Anytime TDs", scope, .5, True, None, 0]
    tag = "31" if scope == "q1" else "32"
    return [tag + ("1" if yards else "2"), TIP, "601", tag, WHO, "IND", "TEN", "QB",
            "pass_yds" if yards else "pp_fantasy", "Pass Yards" if yards else "Fantasy Score",
            scope, 30.5 if yards else 3.5, True, True, 0]


def snaps(hidden):
    plays = []

    def play(q, kind, yards, **actors):
        i = len(plays) + 1
        plays.append(dict(seq=i, play_id=str(i), period=q, type=kind, team_id="h", offense_id="h",
                          defense_id="v", penalty=0, scoring=int("Touchdown" in kind), yards=yards,
                          athletes=json.dumps([dict(role=k, id=v) for k, v in actors.items()])))

    play(1, "Pass Reception", 10, passer=PID, receiver="71")
    if hidden:
        play(1, "Fumble Recovery (Opponent)", -3, passer=PID, returner="81", passDefender="81",
             fumbler="81", forcedBy="71", recoverer="73")
    else:
        play(1, "Pass Interception Return", 0, passer=PID, returner="81", passDefender="81")
    play(1, "Rush", 5, rusher=RB)
    play(2, "Pass Reception", 15, passer=PID, receiver="71")
    play(2, "Rushing Touchdown", 6, scorer=RB, rusher=RB)
    if hidden:
        play(3, "Fumble Recovery (Own)", 1, rusher=RB, fumbler=RB, recoverer=RB)
    else:
        play(3, "Rush", 4, rusher=RB)
    play(4, "Pass Interception Return", 15, passer=PID, returner="82", passDefender="82")
    return plays


def seed(tmp_path, case=""):
    facts = {"passing.passingAttempts": 4, "passing.completions": 2, "passing.passingYards": 25,
             "passing.passingTouchdowns": 0, "passing.interceptions": 2}
    rush = {"rushing.rushingAttempts": 3, "rushing.rushingYards": 15, "rushing.rushingTouchdowns": 1}
    receive = {"receiving.receptions": 2, "receiving.receivingYards": 25,
               "receiving.receivingTouchdowns": 0, "receiving.receivingTargets": 2}
    third = case == "third"
    one = snaps(not third)
    db, logs = build([(facts, one), (facts, snaps(False)), (facts, snaps(third)), (facts, snaps(False))])
    with closing(db):
        db.execute("CREATE TABLE sports_game_plays_z(league,event_id,cols,data)")
        for eid, log in logs.items():
            first = eid == ("3" if third else "1")
            if third and eid == "2":
                log[0]["yards"] = 12  # separate non-reconciling game remains missing
            for player, team, display, stats in (
                (RB, "h", "Test Runner", rush), ("71", "h", "Test Receiver", receive),
                ("73", "h", "Test Recoverer", {"fumbles.fumblesRecovered": int(first)}),
                ("81", "v", "One Defender", {"interceptions.interceptions": 1, "fumbles.fumblesLost": int(first)}),
                ("82", "v", "Other Defender", {"interceptions.interceptions": 1}),
            ):
                if player == "81" and first and case == "no_loss":
                    stats["fumbles.fumblesLost"] = 0
                if player == "82" and first and case == "defense":
                    stats["interceptions.interceptions"] = 0
                if player == "73" and first and case == "opponent":
                    team = "v"
                if player == RB and first and case in ("td_total", "zero", "absent", "unresolved"):
                    stats = dict(rush, **{"rushing.rushingTouchdowns": 0})
                db.execute("INSERT INTO sports_game_players VALUES ('nfl',?,?,?,?,?,?,?,?,1)",
                           (eid, names.key(display), display, player, team, "v" if team == "h" else "h",
                            1, json.dumps(stats)))
            for side, opp, loss in (("h", "v", 0), ("v", "h", int(first))):
                totals = dict(rushingAttempts=3, completions=2, passingAttempts=4, interceptions=2, fumblesLost=loss)
                db.execute("INSERT INTO sports_game_teams VALUES ('nfl',?,?,?,?)", (eid, side, opp, json.dumps(totals)))
            if first:
                if case == "actor":
                    log[1]["athletes"] = log[1]["athletes"].replace('"81"', '"82"')
                elif case == "duplicate":
                    actors = json.loads(log[5]["athletes"])
                    log[5]["athletes"] = json.dumps([*actors, dict(role="returner", id="81")])
                elif case == "penalty":
                    log[1]["penalty"] = 1
                elif case == "td_scorer":
                    log[4]["athletes"] = log[4]["athletes"].replace(RB, "71", 1)
                elif case in ("zero", "absent", "unresolved"):
                    log[4].update(type="Rush", scoring=int(case == "unresolved"), athletes=log[2]["athletes"])
                    if case == "absent":
                        log[2]["athletes"] = log[4]["athletes"] = "[]"
                elif case == "late":
                    db.execute("UPDATE sports_game_games SET fetched_at=start WHERE event_id='1'")
                elif case == "order":
                    log[1]["seq"] = log[0]["seq"]
            cols = list(one[0])
            packed = json.dumps([[p[k] for k in cols] for p in log]).encode()
            db.execute("INSERT INTO sports_game_plays_z VALUES('nfl',?,?,?)",
                       (eid, ",".join(cols), base64.b64encode(zlib.compress(packed)).decode()))
        db.commit()
        with closing(sqlite3.connect(tmp_path / "games.db")) as output:
            db.backup(output)
    root = tmp_path / "feed"
    root.mkdir()
    rows = [line(s, yards=y) for s in ("q1", "first_half") for y in (True, False)]
    prices = [("demon", line(s, runner=True)) for s in ("first_half", "full_game")]
    source = dict(v=1, league="nfl", book=BOOK, at=NOW, rows=rows, ladders=ladders.pack(prices, rows))
    listed.write(root, "nfl", BOOK, source)
    return root


def run(root):
    result = research.run(root, NOW, seconds=4)
    assert isinstance(result["nfl"], int), result
    return json.loads(listed.response(root, "nfl", NOW)[1])


def board(src, now=NOW, **kw):
    event = dict(id="nfl:espn:977", id_kind="canonical", teams=["IND", "TEN"], status="scheduled",
                 start_utc=listed.iso(TIP), lock_utc=listed.iso(TIP))
    event.update(kw)
    entry = dict(e=event["id"], start=listed.iso(TIP), rec=web._dump(dict(event=event)))
    snap = dict(index={(BOOK, "native"): entry})
    return web.build("nfl", snap, src, now)


def record(view, row, now=NOW):
    if row[7] == "RB":
        rid = cards._id("nfl", row, "demon")
        raw = cards.resolve(view, rid, now)["cards"][BOOK, rid][0]
    else:
        raw, = [raw for raw, _, source in view["cards"].values() if source == row[0]]
    return json.loads(raw)


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for flag in (FLAG, "SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_PP_LADDERS",
                 "SPORTS_PERIOD_SUMMARIES_1213", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(web.time, "time", lambda: NOW)
    monkeypatch.setattr(grade_every, "_OUT", {})


@pytest.mark.parametrize("units", ["0", "1"])
def test_period_point_is_outside_grade_and_expiry_is_exact(tmp_path, monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    root = seed(tmp_path)
    monkeypatch.setenv(FLAG, "0")
    before = run(root)
    monkeypatch.setenv(FLAG, "1")
    src = run(root)
    assert before["research"]["series"] == src["research"]["series"]
    assert before["books"] == src["books"] and form.FIELD not in before["research"]
    assert len(src["research"][form.FIELD]) == 3
    view = board(src)
    for row, expected in ((line(), -.6), (line("first_half"), 0.), (line("first_half", runner=True), 1.)):
        r = record(view, row)
        assert "point_estimate" not in r
        raw = web._dump(dict(records=[r]))
        rendered = json.loads(grade_every.build("nfl", raw, now=NOW)[0])["records"][0]
        status, body = web.line(view, BOOK, r["offer"]["offer_id"])
        assert status == 200
        card = json.loads(grade_every._card("nfl", body))["record"]
        for shown in (rendered, card, grade_every.view(r, now=NOW)):
            assert shown["point_estimate"]["projection"] == expected
            assert shown["point_estimate"]["n"] == 4
            assert shown["history_until"] == shown["scout"]["alternate_until"] == NOW + web.FRESH
            assert not grade_every.view(shown, now=NOW + web.FRESH).get("point_estimate")
            assert shown["offer"] == r["offer"]
            for held in (shown, *grade_every.for_slips("nfl", [shown])):
                s = held["scout"]
                assert held["research_only"] and held["view_only"] and not held["slip_ok"]
                assert s["units"] == s["units_model"] == 0
                assert all(s.get(k) is None for k in ("side", "p_side", "grade", "projection"))


@pytest.mark.parametrize("case,qb,rb", [
    ("actor", False, True), ("defense", False, True), ("opponent", False, True), ("no_loss", False, True),
    ("duplicate", False, True),
    ("penalty", False, True), ("td_total", True, False), ("td_scorer", True, False),
    ("order", False, False), ("late", False, False),
])
def test_terminal_play_has_to_balance_its_own_box(tmp_path, case, qb, rb):
    bag = run(seed(tmp_path, case))["research"].get(form.FIELD, {})
    for row in (line(), line("first_half")):
        assert (form.key(row) in bag) == qb
    assert (form.key(line("first_half", runner=True)) in bag) == rb


@pytest.mark.parametrize("case", ["BUDGET", "PACKED_LIMIT", "WIRE_LIMIT"])
def test_optional_work_never_displaces_the_ordinary_pass(tmp_path, monkeypatch, case):
    monkeypatch.setattr(worker, case, 0)
    proof = run(seed(tmp_path))["research"]
    assert form.FIELD not in proof and proof["series"]


def test_recovered_third_game_does_not_fill_or_estimate_the_second(tmp_path):
    src = run(seed(tmp_path, "third"))
    for r in (line(), line("first_half")):
        _, _, games = src["research"][form.FIELD][form.key(r)]
        assert [g[0] for g in games] == ["1", "3", "4"]
        assert grade_every.view(record(board(src), r), now=NOW)["point_estimate"]["n"] == 3


@pytest.mark.parametrize("case", ["zero", "absent", "unresolved"])
def test_zero_td_requires_real_first_half_usage(tmp_path, case):
    src = run(seed(tmp_path, case))
    row = line("first_half", runner=True)
    held = grade_every.view(record(board(src), row), now=NOW)
    if case != "zero":
        assert not held.get("point_estimate")
    else:
        assert src["research"][form.FIELD][form.key(row)][2][0][5] == 0
        assert held["point_estimate"]["projection"] == .72
    assert held["scout"]["units"] == 0 and not held["slip_ok"]


@pytest.mark.parametrize("runner", [False, True])
@pytest.mark.parametrize("clock", ["expiry", "lock", "quote"])
def test_earliest_deadline_on_board_and_open_card(tmp_path, monkeypatch, runner, clock):
    src = run(seed(tmp_path))
    row = line("first_half", runner=runner)
    t = NOW + {"expiry": 2399, "lock": 0, "quote": web.FRESH - 1}[clock]
    if clock == "expiry":
        src["books"][0]["at"] = t
    monkeypatch.setattr(web.time, "time", lambda: t)
    view = board(src, t, lock_utc=listed.iso(t + 1 if clock == "lock" else TIP))
    r = record(view, row, t)
    original = web._dump(dict(records=[r]))
    body = web.line(view, BOOK, r["offer"]["offer_id"])[1]
    funding = {}
    shown = json.loads(grade_every.build("nfl", original, now=t, funding=funding)[0])["records"][0]
    assert funding["alternate_until"] == shown["history_until"] == t + 1
    shown_card = grade_every._card("nfl", body)
    assert json.loads(shown_card)["record"]["point_estimate"] == shown["point_estimate"]
    monkeypatch.setattr(web.time, "time", lambda: t + 1)
    for raw in (original, web._dump(dict(records=[shown]))):
        after = json.loads(grade_every.build("nfl", raw, now=t + 1)[0])["records"][0]
        assert "point_estimate" not in after and "nfl_period_form" not in after
        assert not after["scout"].get("units") and not after["slip_ok"]
    for raw in (body, shown_card):
        after = json.loads(grade_every._card("nfl", raw))["record"]
        assert not after.get("point_estimate") and not after["scout"].get("alternate_until")


def test_no_ambiguous_stale_or_mismatched_sample(tmp_path):
    src = run(seed(tmp_path))
    for target in (line(), line("first_half", runner=True)):
        for problem in ("event", "scope", "provider", "sibling", "pid", "gap", "time", "repeated",
                        "club", "opponent", "future", "bad_value", "too_thin", "box", "stamp"):
            proof = deepcopy(src["research"])
            row = list(target)
            k = form.key(row)
            stamp, pid, games = proof[form.FIELD][k]
            if problem == "event":
                row[2] = "966"
            elif problem == "scope":
                row[10] = "second_half"
            elif problem == "provider":
                row[3] = "351"
            elif problem == "sibling":
                proof["series"] = {}
            elif problem == "pid":
                pid = "555"
            elif problem == "gap":
                games.pop(0)
            elif problem == "time":
                games[0][2] = games[0][1]
            elif problem == "repeated":
                games[1][0] = games[0][0]
            elif problem == "club":
                games[0][3] = "DET"
            elif problem == "opponent":
                games[0][4] = "MIN"
            elif problem == "future":
                games[0][2] = NOW + 1
            elif problem == "too_thin":
                games = games[:2]
            elif problem == "bad_value":
                games[0][5] += 5
            elif problem == "box":
                if row[7] == "QB":
                    games[0][6][0] += 25
                    games[0][5] += 1
                else:
                    games[0][6] = [1]
            elif problem == "stamp":
                games[0][5] += 1
            if problem != "stamp":
                proof[form.FIELD][k] = form.wire.pack(k, NOW, pid, games)
            event = dict(id="nfl:espn:977", id_kind="canonical", teams=["IND", "TEN"], status="scheduled",
                         start_utc=listed.iso(TIP), lock_utc=listed.iso(TIP))
            assert form.checked(proof, row, event, NOW, web._team, web._ts) is None, problem
        for wrong in ({"status": "started"}, {"id_kind": "provider"}, {"teams": ["IND", "LAC"]},
                      {"id": "nfl:espn:2"}, {"start_utc": listed.iso(TIP + 10)}, {"lock_utc": listed.iso(NOW)}):
            assert not form.checked(src["research"], target, dict(event, **wrong), NOW, web._team, web._ts)


def test_display_is_revision_and_hold_specific(tmp_path):
    view = board(run(seed(tmp_path)))
    for row in (line(), line("first_half", runner=True)):
        shown = grade_every.view(record(view, row), now=NOW)
        for name, field, value in (("offer", "line", 5.5), ("offer", "revision", "changed"),
                                   ("offer", "offer_id", "changed"), ("market", "period", "full_game"),
                                   ("player", "id", "nfl:player:espn:888"), ("event", "status", "cancelled"),
                                   ("state", "kind", "closed")):
            copy = deepcopy(shown)
            copy[name][field] = value
            assert not grade_every.view(copy, now=NOW).get("point_estimate")
        copy = deepcopy(shown)
        copy["scout"]["hold"] = {"code": "av_out", "short": "Out"}
        assert not grade_every.view(copy, now=NOW).get("point_estimate")
        assert not grade_every.view(dict(shown, stale=True), now=NOW).get("point_estimate")


def test_browser_expiry_keeps_the_same_research_hold(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for browser helper")
    view = board(run(seed(tmp_path)))
    rows = [grade_every.view(record(view, row), now=NOW) for row in (line(), line("first_half", runner=True))]
    js = (Path(__file__).resolve().parents[2] / "web/upgrade.js").read_text(encoding="utf8")
    source = js[js.index("  function formExpiry("):js.index("  function offeredRead(")]
    script = """
const assert=require('node:assert/strict'),isNum=Number.isFinite,formSports=new Set(),armHistory=()=>{};
const rows=""" + json.dumps(rows) + ";\n" + source + """
for(const row of rows){
  const end=row.scout.alternate_until*1000;
  assert.equal(formExpiry(row,{record:row},end-1),false);
  const expected=structuredClone(row);
  delete expected.point_estimate; delete expected.nfl_period_form;
  delete expected.history_until; delete expected.scout.alternate_until;
  assert.equal(formExpiry(row,{record:row},end),true);
  assert.deepEqual(row,expected);
}
"""
    subprocess.run([node, "-"], input=script, text=True, check=True, timeout=10)


def test_the_card_finds_its_own_row(tmp_path):
    """SOC-2's pattern for a period row: the served end is the one inside the snapshot's own form."""
    import player_research
    rec = record(board(run(seed(tmp_path))), line())
    ident = player_research.identity(grade_every.view(rec, now=NOW))
    snap = {"index": {(ident["book"], ident["id"]): {"rec": json.dumps(rec)}}}
    assert ident["history_until"] and player_research.bound(snap, ident)
    assert not player_research.bound(snap, dict(ident, history_until=ident["history_until"] - 1))


def test_the_file_carries_each_games_own_day_beside_the_utc_series(tmp_path):
    """PC-08: the two clubs and the tip-off, so the card can print the day at the arena. The series keep the UTC day."""
    from collections import defaultdict
    root = seed(tmp_path)
    doc = run(root)["research"]
    named = {(day, g.split(" ")[0].split("@")[i]) for day, games in doc["game_days"].items() for g in games for i in (0, 1)}
    assert named and all((day, opp) in named for _, games, _ in doc["series"].values() for day, opp, _ in games)
    days = defaultdict(set)
    for start in ("2026-12-30T03:00:00Z", "2026-12-30T21:00:00Z"):
        research._day_of(days, dict(start=start, away_abbr="AAA", home_abbr="BBB"))
    research._day_of(days, dict(start="2026-12-30T03:00:00Z", away_abbr=None, home_abbr="BBB"))
    assert days == {"2026-12-30": {"AAA@BBB 03:00", "AAA@BBB 21:00"}}

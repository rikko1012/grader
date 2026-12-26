"""Prove exact provider scores from final boxes, typed scoring plays and verified identity."""

import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from history_point import offer_stats as rules
from sports import config, listed, listed_research as research, listed_stats as stats, results_values
from sports.games import store
from sports.tests.test_listing_continuity_1213 import base, line as regular, send, run as publish
from sports.tests.test_nba_box_observations_1213 import box, offer, replay
from sports.tests.test_nfl_period_gaps_1220 import PID, build, row
from sports.tests.test_period_inventory_1213 import NOW, game_db, play

UD, PP = rules.UD_POINTS, rules.PP_NFL
LABEL = {UD: "Fantasy Points", PP: "Fantasy Score", rules.FIRST_RUSH: "Yards on 1st Rush",
         rules.PASS_20: "Qtrs w/20+ Pass Yds", rules.PASS_30: "Qtrs w/ 30+ Pass Yds"}


def line(stat=UD, scope="full_game", role="WR"):
    r = row(scope)
    r[7:10] = [role, stat, LABEL[stat]]
    return r


def receiver():
    facts = dict(rush_yds=-1, rush_td=0, rush_att=1, rec=2, targets=2, rec_yds=30, rec_td=1,
                 fumbles_lost=1, pass_att=0, pass_cmp=0, pass_td=0, pass_yds=0, pass_int=0)
    targets = [(PID, "receiver"), ("12", "passer")]
    plays = [
        play(1, 1, "Pass Reception", targets, yards=10),
        play(2, 2, "Passing Touchdown", targets + [(PID, "scorer")], yards=20),
        play(3, 3, "Rush", [(PID, "rusher")], yards=-1),
        play(4, 3, "Fumble Recovery (Opponent)", [(PID, "fumbler")]),
        play(5, 4, "Kickoff Return Touchdown", [(PID, "scorer")]),
    ]
    return {stats.NFL_FIELDS[k]: v for k, v in facts.items()}, plays


def run(monkeypatch, markets, games, *, lost=1):
    conn, logs = build(games)
    monkeypatch.setattr(research, "store", SimpleNamespace(plays=lambda _r, _lg, eid: logs[eid]))
    supporting = {}
    with closing(conn):
        for eid in logs:
            teams = [("h", "v", dict(completions=2, rushingAttempts=1, fumblesLost=lost)),
                     ("v", "h", dict(interceptions=0))]
            for team, opp, totals in teams:
                conn.execute("INSERT INTO sports_game_teams VALUES ('nfl',?,?,?,?)",
                             (eid, team, opp, json.dumps(totals)))
        out = research.compute(conn, "nfl", markets, NOW, time.monotonic() + 10, supporting=supporting)
    return out, supporting


def test_complete_finals_reach_separate_period_and_provider_series(monkeypatch):
    markets = [line(), line(PP), line(PP, "first_half"), line(PP, "q1"), line(rules.FIRST_RUSH)]
    result, supporting = run(monkeypatch, markets, [receiver()] * 3)
    assert len(result) == 5 and not supporting
    # 29 scrimmage yards, 2 catches, a receiving TD, a lost fumble, a return TD.
    for r, expected in zip(markets, (7.9, 15.9, 11, 2, -1)):
        pid, history, point = result[research.binding("nfl", r)]
        assert pid == PID and [game[2] for game in history] == [expected] * 3
        assert point == dict(projection=expected, n=3, model="history-p1", through=history[0][0])
    result, _ = run(monkeypatch, [line()], [receiver()] * 2)
    assert result[research.binding("nfl", line())][2] is None


@pytest.mark.parametrize("failure", ["unknown_conversion", "missing_period", "unassigned_loss",
                                     "bad_touchdowns", "bad_fraction", "missing_yards", "missing_team_total",
                                     "no_attempt", "fewer_targets"])
def test_no_estimate_when_latest_busy_game_unavailable(monkeypatch, failure):
    facts, plays = receiver()
    if failure == "unknown_conversion":
        plays[1]["text"] = "TWO POINT ATTEMPT SUCCEEDS"
    elif failure == "missing_period":
        plays.pop()
    elif failure == "unassigned_loss":
        plays[3]["athletes"] = "[]"
    elif failure == "bad_touchdowns":
        facts["receiving.receivingTouchdowns"] = 0
    elif failure == "bad_fraction":
        facts["receiving.receivingYards"] = 4.3
    elif failure == "missing_yards":
        del facts["receiving.receivingYards"]
    elif failure == "no_attempt":
        facts["rushing.rushingAttempts"] = 0
    elif failure == "fewer_targets":
        facts["receiving.receivingTargets"] = 1
    latest = (facts, plays)
    result, support = run(monkeypatch, [line(), line(PP)], [latest] + [receiver()] * 3,
                          lost=None if failure == "missing_team_total" else 1)
    assert not result and support[research.binding("nfl", line())][1] == "receiver"


def test_unverified_participation_is_not_a_zero_period():
    facts, plays = receiver()
    plays[0]["period"] = 2
    out = stats.football(plays, {PID: stats.box("nfl", facts)}, with_fantasy=True)[PID]
    assert PP not in out["q1"] and out["first_half"][PP] == 11
    assert UD not in out["first_half"] and PP not in out["second_half"]


def test_passing_conversion_and_interception_belong_to_the_exact_people():
    facts, plays = receiver()
    plays[1].update(text="TWO POINT CONVERSION PASS ATTEMPT SUCCEEDS",
                    athletes=json.dumps(json.loads(plays[1]["athletes"])
                                        + [dict(id="12", role="patPasser"), dict(id=PID, role="patScorer")]))
    plays.append(play(6, 4, "Pass Interception Return", [("12", "passer")], yards=0))
    qb = dict(pass_att=3, pass_cmp=2, pass_td=1, pass_yds=30, pass_int=1, rush_yds=0,
              rush_att=0, rush_td=0, rec=0, rec_yds=0, rec_td=0, rush_rec_td=0, fumbles_lost=0)
    out = stats.football(plays, {PID: stats.box("nfl", facts), "12": qb}, with_fantasy=True)
    assert out["12"]["first_half"][PP] == 7.2
    assert out["12"]["full_game"][UD] == out["12"]["full_game"][PP] == 6.2
    assert out[PID]["full_game"][UD] == 9.9
    assert out[PID]["full_game"][PP] == 17.9


def test_wrong_kicker_and_offense_do_not_exchange_credits(monkeypatch):
    assert not run(monkeypatch, [line(PP, role="K")], [receiver()] * 3)[0]
    assert not rules.accepts("nfl", line(UD, role="K"), "underdog")
    kick = dict(field_goals=3, fg_att=4, xp_att=0, extra_points=0)
    plays = [play(i, i, "Field Goal Good" if i < 4 else "Field Goal Missed",
                  [(PID, "kicker")], yards=yds) for i, yds in enumerate((39, 40, 50, 34), 1)]
    out = stats.football(plays, {PID: kick}, with_fantasy=True)[PID]
    assert out["full_game"] == {PP: 11} and out["first_half"][PP] == 7
    assert out["q1"][PP] == 3 and UD not in out["full_game"]


def test_first_rush_and_passing_thresholds_are_observed_events():
    p = [(PID, "passer")]
    plays = [play(i, i, "Pass Reception", p, yards=v) for i, v in enumerate((20, 30, 19, 29), 1)]
    qb = dict(pass_att=4, pass_cmp=4, pass_yds=98, pass_td=0, rush_att=0, rush_yds=0, rush_td=0)
    full = stats.football(plays, {PID: qb})[PID]["full_game"]
    assert full[rules.PASS_20] == 3 and full[rules.PASS_30] == 1
    assert rules.FIRST_RUSH not in full
    assert rules.PASS_20 not in stats.football(plays, {PID: dict(qb, pass_att=5)})[PID]["full_game"]
    plays.append(play(5, 5, "Pass Reception", p, yards=1))
    qb.update(pass_att=5, pass_cmp=5, pass_yds=99)
    full = stats.football(plays, {PID: qb})[PID]["full_game"]
    assert full[rules.PASS_20] == 3 and rules.PASS_30 not in full
    facts, plays = receiver()
    facts["rushing.rushingYards"] = 9
    assert rules.FIRST_RUSH not in stats.football(plays, {PID: stats.box("nfl", facts)})[PID]["full_game"]


@pytest.mark.parametrize("stat,raw", [(rules.FIRST_RUSH, "Yards on First Rush Attempt"),
                                    (rules.PASS_20, "Quarters with 20+ Pass Yards"),
                                    (rules.PASS_30, "Quarters with 30+ Pass Yards")])
def test_native_market_contracts(stat, raw):
    assert listed.stat_key("nfl", raw, LABEL[stat], True) == stat
    assert rules.accepts("nfl", line(stat, role="QB"), "prizepicks")
    assert not rules.accepts("nfl", line(stat, role="QB"), "underdog")
    assert not rules.accepts("nfl", line(stat, "q1", "QB"), "prizepicks")


def test_basketball_exacts_share_weights_but_never_keys_or_periods(tmp_path):
    rows = [offer(rules.PP_NBA, "Fantasy Score"), offer(UD, "Fantasy Points"),
            offer(UD, "Fantasy Points", "first_half")]
    result = replay(tmp_path, rows, box())
    assert len(result) == 2
    for r in rows[:2]:
        assert result[research.binding("nba", r)][2]["projection"] == 35.7
    assert research.binding("nba", rows[1]) != research.binding("nfl", rows[1])
    assert not rules.accepts("nba", rows[0], "underdog")
    assert not rules.accepts("nba", rows[1], "prizepicks")


def test_provider_refresh_preserves_only_matching_history_without_storing_prices_or_ids(base):
    root, db = base
    with db:
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id!='8'", (json.dumps(box()),))
    r = offer(UD, "Fantasy Points")
    r[3], r[11] = "private-native-id", 19.825
    key = rules.binding("nba", r)
    send(root, "underdog", NOW, [r])
    assert publish(root, NOW)["research"]["series"][key][2]["projection"] == 35.7
    send(root, "underdog", NOW + 1, [])
    send(root, "prizepicks", NOW + 1, [regular("points")])
    result = publish(root, NOW + 1)
    assert key in result["research"]["series"]
    cached = (root / "listed-nba-keys.v1").read_text()
    assert "private-native-id" not in cached and "19.825" not in cached
    assert not any(r[8] == UD for b in result["books"] for r in b["rows"])
    changed = r.copy()
    changed[3] = "new-athlete"
    assert rules.binding("nba", changed) not in result["research"]["series"]


def test_wrong_book_cannot_precompute_or_publish_a_fantasy_binding(base):
    root, _ = base
    r = offer(UD, "Fantasy Points")
    send(root, "prizepicks", NOW, [r])
    assert research._prepare(root, "nba", NOW, {"inputs": {}}, root / "none") is None


def ask(monkeypatch, tmp_path, sport, items):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    results_values.reset()
    try:
        status, doc = results_values.values(SimpleNamespace(query={"sport": sport, "items": json.dumps(items)}))
        assert status == 200
        return doc["values"]
    finally:
        results_values.reset()


def test_receipt_api_reads_matching_nfl_final_only_and_confirms_every_source(monkeypatch, tmp_path):
    db, logs = build([receiver()] * 2)
    with closing(db), closing(sqlite3.connect(tmp_path / "games.db")) as saved:
        db.execute("UPDATE sports_game_players SET played=0 WHERE event_id='2'")
        db.execute("INSERT INTO sports_game_teams VALUES ('nfl','1','h','v',?)", (json.dumps({"fumblesLost": 1}),))
        db.execute("INSERT INTO sports_game_teams VALUES ('nfl','1','v','h',?)", (json.dumps({"interceptions": 0}),))
        db.commit()
        db.backup(saved)
    monkeypatch.setattr(store, "plays", lambda db, lg, eid: logs[eid])

    def pick(stat, book="prizepicks", scope="full_game", game=1, pid=PID):
        return [book, "nfl:espn:" + str(game), "nfl:player:espn:" + pid, stat, scope, listed.iso(NOW)]

    correct = [pick(UD, "underdog"), pick(PP), pick(PP, scope="q1"), pick(PP, scope="first_half"),
               pick(rules.FIRST_RUSH)]
    reversed_ids = pick(PP)
    reversed_ids[1], reversed_ids[2] = "nfl:player:espn:1", "nfl:espn:" + PID
    invalid = [pick(UD), pick(PP, "underdog"), pick(UD, "underdog", "q1"), pick(PP, pid="987"),
               pick(UD, game=2), pick(rules.PP_NBA), reversed_ids]
    results = ask(monkeypatch, tmp_path, "nfl", correct + [pick(PP, game=2)] + invalid)
    assert [r["value"] for r in results[:5]] == [7.9, 15.9, 2, 11, -1]
    assert [r["source"] for r in results[:5]] == [item[:5] for item in correct]
    assert results[5]["status"] == "void"
    assert results[6:] == [results_values.OPEN] * len(invalid)
    logs["1"].pop()
    assert ask(monkeypatch, tmp_path, "nfl", correct) == [results_values.OPEN] * len(correct)


def test_nba_same_score_is_never_evidence_of_the_wrong_provider(monkeypatch, tmp_path):
    with closing(game_db(tmp_path / "games.db")) as db, db:
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id='1'", (json.dumps(box()),))
    pp = ["prizepicks", "nba:espn:1", "nba:player:espn:77", rules.PP_NBA, "full_game", listed.iso(NOW)]
    ud = ["underdog", *pp[1:3], UD, *pp[4:]]
    invalid = [["underdog", *pp[1:]], ["prizepicks", *ud[1:]], [*ud[:4], "first_half", ud[5]]]
    results = ask(monkeypatch, tmp_path, "nba", [pp, ud] + invalid)
    assert [r["value"] for r in results[:2]] == [35.7, 35.7]
    assert results[0]["source"] == pp[:5] and results[1]["source"] == ud[:5]
    assert results[2:] == [results_values.OPEN] * len(invalid)

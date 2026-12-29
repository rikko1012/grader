"""Exact NFL play-specific rushing receipts. No external calls or hardcoded athlete facts."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from sports import listed, listed_stats as scores
from sports.games import rush_receipts as rr

NOW = 1798280000
EID, PID = "701", "12"


@pytest.fixture
def case(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_RUSH_RECEIPTS_1226", "1")
    monkeypatch.setattr(rr.net, "holds", lambda: {})
    monkeypatch.setattr(rr, "time", SimpleNamespace(time=lambda: NOW, monotonic=lambda: 0))
    game = dict(event_id=EID, start=listed.iso(NOW-90000), ended_at=listed.iso(NOW-80000),
                fetched_at=listed.iso(NOW-79999), n_plays=4, season=2026)
    plays = [dict(seq=i, play_id=str(i), period=i, type="Rush", scoring=0, text="rush", yards=y,
                  penalty=int(i == 1), offense_id="1", defense_id="2",
                  athletes=json.dumps([dict(role="rusher", id=PID)]))
             for i, y in enumerate([-8, 6, 1, 4], 1)]
    box = dict(rush_att=4, longest_rush=6, rush_yds=14, rush_td=0, pass_att=0, pass_int=0, pass_td=0,
               pass_yds=0, pass_cmp=0, rec_yds=0, rec_td=0, rec=0, rush_rec_td=0, fumbles_lost=0)
    athlete = dict(athlete_id=PID, team_id="1", opp_id="2",
                   stats=json.dumps({scores.NFL_FIELDS[k]: box[k] for k in rr.RUSH}))
    db = SimpleNamespace(all=lambda sql, args: [game] if sql == rr.SQL else [athlete])
    saved = {}
    monkeypatch.setattr(rr.store, "setting", lambda db, key, fallback=None: saved.get(key, fallback))
    monkeypatch.setattr(rr.store, "set_setting", lambda db, key, value: saved.update({key: value}))
    monkeypatch.setattr(rr.store, "plays", lambda db, sport, eid: plays)
    root = rr._url(EID) + "/1"
    link = root + "/participants/12/statistics/0"
    who = rr.espn_game.CORE + "/football/leagues/nfl/seasons/2026/athletes/12"

    def ref(path):
        return {"$ref": path + "?lang=en&region=us"}

    actor = dict(type="rusher", athlete=ref(who), playStatistics=ref(link))
    item = dict(id="1", participants=[actor], teamParticipants=[dict(id="1", type="offense")],
                period={"number": 1}, type={"text": "Rush"}, text="rush", statYardage=-8,
                isPenalty=True, scoringPlay=False, **ref(root))
    split = dict(id="0", name="play", categories=[])
    for category, values in [
        ("general", dict(fumbles=0, fumblesLost=0)),
        ("rushing", dict(rushingAttempts=1, rushingTouchdowns=0, rushingYards=3)),
    ]:
        split["categories"].append(dict(name=category, stats=[dict(name=k, value=v) for k, v in values.items()]))
    detail = dict(play=ref(root), athlete=ref(who), splits=split, **ref(link))
    calls = []

    def public(url, **kw):
        assert kw["tries"] == 1 and kw["timeout"] <= 3 and kw["max_bytes"] <= 8_000_000
        calls.append(url)
        if url == rr._url(EID):
            return dict(pageCount=1, items=[item])
        assert url == link
        return detail

    monkeypatch.setattr(rr.net, "get_json", public)
    return SimpleNamespace(**locals())


def run(c):
    return rr.collect(c.db, 30)


def overlay(c, row):
    boxes = {PID: c.box}
    baseline = scores.football(c.plays, boxes, with_fantasy=True, parts=True)
    old = deepcopy(baseline)
    got = rr.apply(row, c.game, c.plays, {PID: c.athlete}, boxes, baseline, True)
    assert baseline == old
    return got


def test_exact_receipt_and_observation_cutoff(case, monkeypatch):
    c = case
    assert run(c) == 1 and len(c.calls) == 2
    assert run(c) == "none" and len(c.calls) == 2
    assert not rr.available(c.db, NOW - 1)
    row = rr.available(c.db, NOW)[EID]
    assert row["seen"][PID] == NOW
    restored = overlay(c, row)
    assert set(restored) == {(PID, "q1"), (PID, "first_half")}
    assert restored[PID, "q1"][rr.PP_NFL] == .3
    assert restored[PID, "first_half"][rr.PP_NFL] == .9
    assert restored[PID, "first_half"]["_parts"][3] == 9
    assert c.plays[0]["yards"] == -8
    monkeypatch.setenv("SPORTS_NFL_RUSH_RECEIPTS_1226", "0")
    assert not rr.available(c.db, NOW)
    assert run(c) == "skipped" and len(c.calls) == 2


@pytest.mark.parametrize("reason", ["actor", "period", "play", "host", "running_total", "duplicate",
                                    "club", "lost", "gain", "empty", "fraction", "attempts", "mixed"])
def test_bad_source_never_supplies_a_period(case, reason):
    c = case
    if reason == "actor":
        c.detail["athlete"] = {"$ref": c.who + "1"}
    elif reason == "period":
        c.item["period"]["number"] = 2
    elif reason == "play":
        c.detail["play"] = {"$ref": c.root + "9"}
    elif reason == "host":
        c.actor["playStatistics"]["$ref"] = "https://example.test/"
    elif reason == "running_total":
        c.split["id"] = "1"
    elif reason == "duplicate":
        c.item["participants"].append(c.actor)
    elif reason == "club":
        c.item["teamParticipants"][0]["id"] = "3"
    elif reason == "lost":
        c.split["categories"][0]["stats"][1]["value"] = 1
    elif reason == "empty":
        c.split["categories"] = []
    elif reason == "attempts":
        c.split["categories"][1]["stats"][0]["value"] = 2
    elif reason == "mixed":
        c.actor["type"] = "receiver"
    else:
        c.split["categories"][1]["stats"][2]["value"] = 3.5 if reason == "fraction" else 9
    run(c)
    assert not rr.available(c.db, NOW)
    assert len(c.calls) <= 2


@pytest.mark.parametrize("change", ["box", "opponent", "stamp", "role", "corrupt", "no_sequence"])
def test_no_reuse_after_correction(case, change):
    assert run(case) == 1
    row = rr.available(case.db, NOW)[EID]
    if change == "box":
        case.box["longest_rush"] = 10
    elif change == "opponent":
        case.athlete["opp_id"] = "4"
    elif change == "stamp":
        case.game["fetched_at"] = listed.iso(NOW - 1)
    elif change == "role":
        case.plays[0]["athletes"] = "[]"
    elif change == "no_sequence":
        case.plays[1]["seq"] = 0
    else:
        stale = json.loads(case.saved[rr.KEY])
        stale["games"][EID]["values"][PID]["1"] = 11
        case.saved[rr.KEY] = json.dumps(stale)
        assert not rr.available(case.db, NOW)
        return
    assert not overlay(case, row)


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_no_retry_or_displacement(case, monkeypatch, status):
    c = case

    def held(url, **kwargs):
        c.calls.append(url)
        raise rr.net.HttpError(status, url, not_before=NOW + 7200)

    monkeypatch.setattr(rr.net, "get_json", held)
    assert rr.collect(c.db, 4) == "skipped" and not c.calls
    assert run(c) == "source_hold"
    assert run(c) == "hold"
    assert len(c.calls) == 1 and not rr.available(c.db, NOW)
    assert json.loads(c.saved[rr.KEY])["until"] >= NOW + 7200


def test_receipt_version_tracks_only_covered_nfl_inputs(case, tmp_path):
    import sqlite3
    assert run(case) == 1
    path = tmp_path / "games.db"
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE sports_game_settings(key, value)")
        con.execute("CREATE TABLE sports_game_games(league,event_id,fetched_at,ended_at,n_plays,completed,participants)")
        con.execute("INSERT INTO sports_game_settings VALUES(?,?)", (rr.KEY, case.saved[rr.KEY]))
        con.execute("INSERT INTO sports_game_games VALUES('nfl',?,?,'end',4,1,1)", (EID, case.game["fetched_at"]))
        con.commit()
        token = rr.generation(path, NOW)
        assert len(token) == 64 and token != rr.generation(path, NOW - 1)
        con.execute("INSERT INTO sports_game_games VALUES('nfl','702','new','end',5,1,1)")
        con.commit()
        assert token == rr.generation(path, NOW + 45)
        con.execute("UPDATE sports_game_games SET fetched_at='corrected' WHERE event_id=?", (EID,))
        con.commit()
        assert token != rr.generation(path, NOW + 46)
    finally:
        con.close()


def _td_and_extra_point(c):
    # The feed groups the PAT and score under the touchdown play.
    c.plays[1].update(type="Rushing Touchdown", team_id="1", scoring=1, scoring_type="touchdown",
                      athletes=json.dumps([dict(role=role, id=member) for role, member in
                                            (("rusher", PID), ("scorer", PID),
                                             ("kicker", "73"), ("patScorer", "73"))]))
    c.box.update(rush_td=1, rush_rec_td=1)
    c.athlete["stats"] = json.dumps({scores.NFL_FIELDS[k]: c.box[k] for k in rr.RUSH})


def test_separate_kicker_on_scoring_run_keeps_verified_yards(case):
    _td_and_extra_point(case)
    assert run(case) == 1 and len(case.calls) == 2
    restored = overlay(case, rr.available(case.db, NOW)[EID])
    assert restored[PID, "first_half"]["rush_yds"] == 9
    assert restored[PID, "first_half"]["rush_td"] == 1
    assert restored[PID, "q1"]["rush_yds"] == 3
    assert run(case) == "none" and len(case.calls) == 2


@pytest.mark.parametrize("change", ["different_pat", "missing_pat", "different_scorer", "same_kicker",
                                    "duplicate", "not_td", "penalized", "fumble", "team", "lateral"])
def test_a_kicking_role_requires_an_independent_unambiguous_pat(case, change):
    _td_and_extra_point(case)
    p = case.plays[1]
    people = json.loads(p["athletes"])
    if change == "different_pat":
        people[-1]["id"] = "90"
    elif change == "missing_pat":
        people.pop()
    elif change == "different_scorer":
        people[1]["id"] = "91"
    elif change == "same_kicker":
        people[-1]["id"] = people[-2]["id"] = PID
    elif change == "duplicate":
        people.append(people[-2])
    elif change == "not_td":
        p["scoring"] = 0
    elif change == "team":
        p["team_id"] = "2"
    else:
        people.append(dict(role="fumbler" if change == "fumble" else change, id="92"))
    p["athletes"] = json.dumps(people)
    assert run(case) == "none"
    assert not case.calls and not rr.available(case.db, NOW)


@pytest.mark.parametrize("had_prior", [True, False])
def test_upgrade_rechecks_stored_final_only_for_missing_actor(case, had_prior):
    _td_and_extra_point(case)
    assert run(case) == 1
    state = json.loads(case.saved[rr.KEY])
    old = state["games"][EID]
    old.pop("scan", None)
    if not had_prior:
        # A different runner's plays may have been checked in the previous scan.
        old.update(values={"99": {"111": 1}}, seen={"99": NOW}, tried=["99"])
        old["signature"] = rr._digest([EID, old["seen"], old["stamp"], old["values"]])
    case.saved[rr.KEY] = json.dumps(state)
    case.calls.clear()
    assert run(case) == ("none" if had_prior else 2)
    assert len(case.calls) == (0 if had_prior else 2)
    assert rr.available(case.db, NOW)[EID]["values"][PID] == {"1": 3}
    assert json.loads(case.saved[rr.KEY])["games"][EID]["scan"] == rr.RUN_SCAN
    assert run(case) == "none"


def test_due_retry_does_not_starve_an_untouched_finished_game(case, monkeypatch):
    source = rr.net.get_json
    monkeypatch.setattr(rr.net, "get_json", lambda *a, **kw: {"pageCount": 2})
    assert run(case) == "verification_hold"
    prior = json.loads(case.saved[rr.KEY])["games"][EID]
    # The next owner of the single reserved request should be a game with
    # no completed attempt, even when a newer disputed record is due again.
    other = dict(case.game, event_id="702")
    orig = case.db.all
    case.db.all = lambda sql, params: [case.game, other] if sql == rr.SQL else orig(sql, params)
    monkeypatch.setattr(rr.time, "time", lambda: prior["retry_at"])
    seen = []
    monkeypatch.setattr(rr.net, "get_json", lambda url, **kw: seen.append(url) or {"pageCount": 2})
    assert run(case) == "verification_hold" and seen == [rr._url("702")]
    assert not rr.available(case.db, prior["retry_at"])
    monkeypatch.setattr(rr.net, "get_json", source)
    assert run(case) == 1


def test_official_revision_supersedes_receipt(case):
    assert run(case) == 1
    row = rr.available(case.db, NOW)[EID]
    case.plays[0].update(yards=3, penalty=0)
    assert not overlay(case, row)
    direct = scores.football(case.plays, {PID: case.box}, with_fantasy=True, parts=True)
    assert direct[PID]["q1"][rr.PP_NFL] == .3


@pytest.mark.parametrize("conflict", [
    None, "role", "team", "defender", "duplicate", "ordinary_pick", "cross_actor", "attempts",
    "yards", "completions", "tds", "score", "existing", "off",
])
def test_intercepted_return_needs_two_boxes_and_exact_actors(case, monkeypatch, conflict):
    from sports.tests.test_nfl_terminal_1226 import passing, snap

    plays, box = passing()
    for p in plays:
        p.update(offense_id="1", defense_id="2", scoring=0, penalty=0)
    actors = json.loads(plays[-1]["athletes"])
    actors.extend([dict(id="7", role="forcedBy"), dict(id="7", role="tackler")])
    box.update(rush_att=1, rush_yds=2, rush_td=0, rec=0, rec_td=0, rec_yds=0, rush_rec_td=0, fumbles_lost=0)
    boxes = {"7": box, "8": {"defensive_ints": 1}}
    roster = {"7": dict(team_id="1", opp_id="2"), "8": dict(team_id="2"), "10": dict(team_id="2")}
    wanted = {"7": [("full_game", rr.PP_NFL)]}
    extra = {"7": {"full_game": {"longest_completion": 32}, "q1": {"pass_yds": 32}}}
    if conflict == "role":
        actors.pop()
    elif conflict == "team":
        roster["10"]["team_id"] = "1"
    elif conflict == "defender":
        boxes["8"]["defensive_ints"] = 0
    elif conflict == "duplicate":
        actors.append(actors[0])
    elif conflict in ("ordinary_pick", "cross_actor"):
        plays.append(dict(snap(6, 4, "Pass Interception Return", 1, passer="7" if conflict == "ordinary_pick" else "6",
                               passDefender="8", returner="8"), offense_id="1", defense_id="2", penalty=0))
    elif conflict in ("attempts", "yards", "completions", "tds"):
        field = {"attempts": "pass_att", "yards": "pass_yds", "completions": "pass_cmp", "tds": "pass_td"}[conflict]
        box[field] += 1
    elif conflict == "score":
        plays[4]["scoring"] = 1
    elif conflict == "existing":
        extra["7"]["full_game"][rr.PP_NFL] = 5
    elif conflict == "off":
        monkeypatch.setenv("SPORTS_NFL_RUSH_RECEIPTS_1226", "0")
    plays[4]["athletes"] = json.dumps(actors)
    monkeypatch.setattr(rr.store, "plays", lambda *a: plays)
    original = deepcopy((plays, boxes, extra))
    got, clocks = rr.overlay(case.db, dict(event_id=EID, n_plays=len(plays)), extra, roster, boxes, wanted, {})
    assert not clocks and (plays, boxes, extra) == original
    if conflict:
        assert got == extra
    else:
        assert got["7"]["full_game"][rr.PP_NFL] == 2.84
        assert got["7"]["full_game"][rr.UD_POINTS] == 2.84
        assert got["7"]["q1"] == extra["7"]["q1"]


@pytest.mark.parametrize("case_type", ["left", "spent", "source_errors", "host_hold", "off", "nba_only"])
def test_actual_backfill_main_runs_only_with_time_left(case, case_type, monkeypatch, capsys):
    from sports.games import backfill_job as job

    monkeypatch.setattr(job.flags, "require", lambda key: None)
    monkeypatch.setattr(job.store, "connect", lambda: case.db)
    case.db.close = lambda: None
    monkeypatch.setattr(job.store, "pack_plays", lambda *a, **kw: 0)
    monkeypatch.setattr(job, "compact", lambda db: "skipped")

    def listing(*args):
        if case_type == "source_errors":
            raise rr.net.HttpError(503, "https://sports.core.api.espn.com/")
        return []

    monkeypatch.setattr(job.espn_game, "season_event_ids", listing)
    if case_type == "host_hold":
        monkeypatch.setattr(rr.net, "holds", lambda: {"sports.core.api.espn.com": NOW + 3600})
    if case_type == "off":
        monkeypatch.delenv("SPORTS_NFL_RUSH_RECEIPTS_1226")
    argv = ["--budget", "0" if case_type == "spent" else "120"]
    if case_type == "nba_only":
        argv.extend(["--leagues", "nba"])
    assert job.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["budget"] == ("spent" if case_type == "spent" else "left")
    if case_type == "left":
        assert result["rush_receipts"] == 1 and len(case.calls) == 2
        assert rr.available(case.db, NOW)[EID]["values"][PID] == {"1": 3}
    else:
        assert not case.calls and "rush_receipts" not in result


@pytest.mark.parametrize("failure", ["pointer", "box", "source"])
def test_partial_verification_cools_down_then_retries(case, monkeypatch, failure):
    source = rr.net.get_json
    pointer = case.actor["playStatistics"]["$ref"]
    if failure == "pointer":
        case.actor["playStatistics"]["$ref"] = "https://example.test/invalid"
    elif failure == "box":
        case.split["categories"][1]["stats"][2]["value"] = 4
    else:
        monkeypatch.setattr(rr.net, "get_json", lambda *a, **kw: {"pageCount": 2})
    assert run(case) == "verification_hold"
    saved = json.loads(case.saved[rr.KEY])["games"][EID]
    assert not saved["done"] and not saved["tried"] and saved["retry_at"] > NOW
    prior = len(case.calls)
    monkeypatch.setattr(rr.time, "time", lambda: saved["retry_at"] - 1)
    assert run(case) == "none" and len(case.calls) == prior
    monkeypatch.setattr(rr.time, "time", lambda: saved["retry_at"])
    case.actor["playStatistics"]["$ref"] = pointer
    case.split["categories"][1]["stats"][2]["value"] = 3
    monkeypatch.setattr(rr.net, "get_json", source)
    assert run(case) == 1 and len(case.calls) == prior + 2
    assert rr.available(case.db, saved["retry_at"])[EID]["seen"][PID] == saved["retry_at"]


@pytest.mark.parametrize("bad", [None, [], {}, {"values": {"12": [1]}, "seen": None}, {"retry_at": "never"}])
def test_broken_neighbor_cannot_hide_valid_final(case, bad):
    assert run(case) == 1
    old = rr.available(case.db, NOW)
    state = json.loads(case.saved[rr.KEY])
    state["games"]["702"] = bad
    case.saved[rr.KEY] = json.dumps(state)
    assert rr.available(case.db, NOW) == old
    assert run(case) == "none"
    state["games"][EID] = bad
    case.saved[rr.KEY] = json.dumps(state)
    assert run(case) == 1 and rr.available(case.db, NOW) == old

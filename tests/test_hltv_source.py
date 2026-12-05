"""hltv-only-1205 (owner 2026-12-05: "get rid of all bo3.gg"): the HLTV-database data client that replaces BO3.gg.

Adapter tests run hltv_source against synthetic rows (tests/fixtures/hltv_source_rows.json) through a fake cursor that
answers each of the module's queries; no database, no network. The no-network tests make every BO3.gg / HTTP constructor
raise and drive the grade, search, settlement-recheck and veto paths on CS2_SOURCE=hltv."""
import json
import os
from datetime import date, datetime

import pytest

import cs2_source
import hltv
import hltv_source

FIX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "hltv_source_rows.json"), encoding="utf-8"))
D = date.fromisoformat


class FakeCursor:
    """Answers hltv_source's SQL from the fixture (matched on a distinctive piece of each statement)."""

    def __init__(self, fix, schedule_fresh=True, log=None):
        self.fix, self.fresh, self.rows, self.log = fix, schedule_fresh, [], log if log is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        f, s = self.fix, " ".join(sql.split())
        self.log.append(s[:60])
        ids = set(params[0]) if isinstance(params, tuple) and params and isinstance(params[0], list) else None
        if s.startswith("SELECT teamid, name, country, country_name FROM teams"):
            out = [tuple(r) for r in f["teams"]]
        elif s.startswith("SELECT mapid, name FROM maps"):
            out = [tuple(r) for r in f["maps"]]
        elif s.startswith("SELECT matchid, event, date, lan, forfeited_maps FROM match_overview"):
            out = [(m, e, D(d), lan, ff) for m, e, d, lan, ff in f["match_overview"] if m in ids]
        elif s.startswith("SELECT matchid, teamid, mapid, score FROM matches"):
            out = [tuple(r) for r in f["matches_total"] if r[0] in ids]
        elif s.startswith("SELECT mm.matchid, mm.number"):
            out = [tuple(r) for r in f["match_maps"] if r[0] in ids]
        elif s.startswith("SELECT matchid, step, teamid, action, mapid FROM map_vetoes"):
            out = [tuple(r) for r in f["map_vetoes"] if r[0] in ids]
        elif s.startswith("SELECT mm.mapstatsid, mm.matchid, ps.playerid"):
            out = [tuple(r) for r in f["board"] if r[0] in ids]
        elif s.startswith("SELECT DISTINCT ps.playerid, ps.matchid, ps.teamid, mo.date"):
            out = [(p, m, t, D(d)) for p, m, t, d in f["player_series"] if p in ids]
        elif s.startswith("SELECT DISTINCT m.matchid, mo.date"):
            out = [(m, D(d)) for m, d in f["team_series"].get(str(params[0]), [])]
        elif s.startswith("SELECT DISTINCT ps.playerid, p.name"):
            out = [tuple(r) for r in f["lineup"].get(f"{params[0]}:{params[1]}", [])]
        elif "max(scraped_at)" in s:
            out = [(self.fresh,)]
        elif s.startswith("SELECT matchid, time, live, team1, team2, event, format FROM upcoming_matches"):
            out = [(m, datetime.fromisoformat(t), lv, a, b, e, fm) for m, t, lv, a, b, e, fm in f["upcoming"]]
        elif s.startswith("WITH c AS"):
            like = params["like"].strip("%")
            out = [(p, n, D(d) if d else None, t) for p, n, d, t in f["search"]
                   if hltv_source._norm(n) in params["nicks"] or like in hltv_source._norm(n)]
        elif s.startswith("SELECT name FROM players"):
            out = [(n,) for p, n in f["players"] if p == params[0]]
        elif s.startswith("SELECT name, lan FROM events"):
            out = []
        elif s.startswith("SELECT min(event), array_agg(DISTINCT lan) FROM match_overview"):
            flags = sorted({lan for m, e, d, lan, ff in f["match_overview"] if hltv_source._norm(e) == params[0]})
            names = [e for m, e, d, lan, ff in f["match_overview"] if hltv_source._norm(e) == params[0]]
            out = [(min(names) if names else None, flags or None)]
        else:
            raise AssertionError("unexpected query: " + s[:120])
        self.rows = out

    def fetchall(self):
        return self.rows


@pytest.fixture
def db(monkeypatch):
    """hltv_source reading the fixture; returns the query log."""
    log, state = [], {"fresh": True, "fail": None}

    def run(fn):
        if state["fail"]:
            raise state["fail"]
        return fn(FakeCursor(FIX, state["fresh"], log))
    monkeypatch.setattr(hltv_source, "_run", run)
    hltv_source._MEM.clear()
    monkeypatch.setenv("CS2_SOURCE", "hltv")
    yield {"log": log, "state": state}
    hltv_source._MEM.clear()


def _client():
    return hltv_source.HLTVSource(ttl_hours=12, background=True)


# ------------------------------------------------------------------ flag
def test_source_flag_default_hltv_and_rollback(monkeypatch):
    monkeypatch.delenv("CS2_SOURCE", raising=False)
    assert cs2_source.name() == "hltv" and cs2_source.label() == "HLTV"
    assert isinstance(cs2_source.client(), hltv_source.HLTVSource)
    monkeypatch.setenv("CS2_SOURCE", "bo3")
    assert cs2_source.name() == "bo3" and cs2_source.label() == "BO3.gg"
    monkeypatch.setenv("CS2_SOURCE", "anything-else")
    assert cs2_source.name() == "hltv"


def test_grade_env_switch_and_model_hash_cover_the_source():
    import picklog
    assert ("CS2_SOURCE", "hltv") in picklog.GRADE_ENV_SWITCHES
    src = open(picklog.__file__, encoding="utf-8").read()
    assert '"hltv_source.py"' in src and '"cs2_source.py"' in src


# ------------------------------------------------------------------ matches
def test_match_shape_scores_maps_vetoes(db):
    m = _client().match_veto("hltv-1001")
    assert m["slug"] == "hltv-1001" and m["status"] == "finished" and m["start_date"] == "2026-12-01"
    assert (m["team1_id"], m["team2_id"], m["team1_score"], m["team2_score"]) == (1, 2, 2, 1)
    assert m["winner_team_id"] == 1 and m["loser_team_id"] == 2 and m["team1"]["name"] == "Alpha"
    assert m["bo_type"] == 3 and m["env"] == "lan" and m["tier"] is None and m["source"] == "hltv"
    assert m["tournament"]["slug"] == "hltv-ev-testmajor2026"
    g = m["games"]
    assert [x["number"] for x in g] == [1, 2, 3]
    assert [x["map_name"] for x in g] == ["de_mirage", "de_nuke", "de_inferno"]
    assert [x["id"] for x in g] == [5001, 5002, 5003]
    assert (g[0]["winner_clan_score"], g[0]["loser_clan_score"], g[0]["winner_team_clan"]["team_id"]) == (13, 10, 1)
    assert g[1]["winner_team_clan"]["team_id"] == 2 and g[0]["rounds_count"] == 23
    assert "partial" not in g[0] and g[2]["partial"] is True        # 10 recorded rounds < 13-5 score
    assert [v["choice_type"] for v in m["match_maps"]] == [2, 2, 1, 1, 2, 2, 3]
    assert m["match_maps"][2]["map_name"] == "de_mirage" and m["match_maps"][2]["team_id"] == 1


def test_forfeit_with_no_maps_is_defwin(db):
    got = _client().match_veto_many(["hltv-1002", "hltv-999999", "some-bo3-slug"])
    assert got["hltv-1002"]["status"] == "defwin" and got["hltv-1002"]["games"] == []
    assert got["hltv-1002"]["env"] == "online" and got["hltv-1002"]["bo_type"] is None
    assert isinstance(got["hltv-999999"], LookupError) and isinstance(got["some-bo3-slug"], LookupError)


def test_matches_are_cached(db):
    b = _client()
    b.match_veto("hltv-1001")
    n = len(db["log"])
    b.match_veto("hltv-1001")
    assert len(db["log"]) == n


# ------------------------------------------------------------------ scoreboards
def test_scoreboard_rows(db):
    rows = _client().game_players(5001)
    assert [r["steam_profile"]["player_id"] for r in rows] == [11, 21]
    a, b = rows
    assert (a["kills"], a["death"], a["assists"], a["headshots"]) == (22, 15, 4, 12)
    assert a["kast"] == 0.76 and a["hltv_rating"] == 1.31 and a["player_rating"] is None
    assert a["trade_kills"] is None and a["trade_death"] == 3           # HLTV 'td' = traded deaths, not trade kills
    assert (a["first_kills"], a["first_death"]) == (4, 2)
    assert a["damage"] == round(91.5 * 23) and a["win"] is True and b["win"] is False
    assert a["clan_name"] == "Alpha" and a["enemy_clan_name"] == "Bravo"
    assert a["steam_profile"]["steam_id_64"] is None
    assert a["steam_profile"]["player"]["slug"] == "hltvp-11"
    assert b["headshots"] is None                                        # unknown stays unknown, never 0
    short = _client().game_short_stats(5001)
    assert short[0] == {"player_id": 11, "kills_sum": 22, "headshots_sum": 12}


def test_short_board_has_short_cache(db):
    _client().game_players_many([5001])
    hit = hltv_source._MEM.get(("board", 5001))
    assert hit[2] == hltv_source.TTL["board_partial"]                    # 2 rows < 10: re-read soon


# ------------------------------------------------------------------ players, teams
def test_search_exact_first_inactive_namesake_dropped(db):
    res = _client().search_players("ace", 10)["results"]
    assert [r["id"] for r in res] == [11, 41]
    assert res[0]["slug"] == "hltvp-11" and res[0]["team"]["name"] == "Alpha" and res[0]["last_map"] == "2026-12-01"


def test_player_team_is_home_team(db):
    p = _client().player("hltvp-11")
    assert p["nickname"] == "ace" and p["team"]["id"] == 1 and p["joined_team_at"] is None
    with pytest.raises(LookupError):
        _client().player("ace")                                          # a BO3.gg slug is never read as an HLTV id
    assert hltv_source.HLTVSource.owns_slug("hltvp-11") and not hltv_source.HLTVSource.owns_slug("ace")


def test_home_team_majority_then_newest():
    assert hltv_source.home_team([(5, 1, "d5"), (4, 2, "d4"), (3, 2, "d3"), (2, 1, "d2"), (1, 1, "d1")]) == 1
    assert hltv_source.home_team([(4, 2, "d4"), (3, 1, "d3"), (2, 2, "d2"), (1, 1, "d1")]) == 2   # tie: newest
    assert hltv_source.home_team([]) is None


def test_roster_excludes_stand_in(db):
    t = _client().team("hltvt-1")
    assert t["name"] == "Alpha"
    assert [(x["nickname"], x["status"], x["is_coach"]) for x in t["players"]] == [("ace", 1, False), ("cid", 1, False)]
    assert all(x["country"] == {"code": None, "name": None} for x in t["players"])


def test_moved_core_is_the_new_teams_roster_not_stand_ins(db, monkeypatch):
    """A rebrand (THE UNIT -> THE GRIT): the whole lineup's last-5 majority is still the old team. 3+ of the lineup sharing
    one other home team are this team's core; a single player from elsewhere stays a stand-in."""
    lineup = [(31, "a"), (32, "b"), (33, "c"), (34, "d"), (35, "sub")]
    old = lambda pid, team: [(900 + i, team, f"2026-10-0{i}") for i in range(5, 0, -1)]
    homes = {31: [(1001, 1, "2026-12-03")] + old(31, 7)[:4], 32: [(1001, 1, "2026-12-03")] + old(32, 7)[:4],
             33: [(1001, 1, "2026-12-03")] + old(33, 7)[:4], 34: [(1001, 1, "2026-12-03")] + old(34, 7)[:4],
             35: [(1001, 1, "2026-12-03")] + old(35, 8)[:4]}
    monkeypatch.setattr(hltv_source, "_team_series", lambda tid, fresh=False: [(1001, "2026-12-03")])
    monkeypatch.setattr(hltv_source, "_player_series", lambda pids, days=0, fresh=False: {p: homes[p] for p in pids})
    monkeypatch.setattr(hltv_source, "_run", lambda fn: lineup)
    assert [x["id"] for x in hltv_source._roster(1)] == [31, 32, 33, 34]       # 'sub' (home 8) stays a stand-in


def test_matches_for_player(db):
    ms = _client().player_matches(11)["results"]
    assert [m["slug"] for m in ms] == ["hltv-1001", "hltv-1002"]


def test_resolve_team_exact_affix_ambiguous(db):
    assert hltv_source.resolve_team("Alpha") == 1
    assert hltv_source.resolve_team("Team Bravo") == 2                  # org affix variant
    assert hltv_source.resolve_team("Delta") is None                     # two HLTV teams: never a guess
    assert hltv_source.resolve_team("Nobody") is None
    assert _client().search_teams("Alpha")["results"][0]["slug"] == "hltvt-1"
    assert _client().team_country("hltvt-2") == ("FR", "France")


def test_event_type(db):
    assert _client().tournament("hltv-ev-testmajor2026")["event_type"] == "lan"
    assert _client().tournament("hltv-ev-testonlinecup")["event_type"] == "online"
    with pytest.raises(LookupError):
        _client().tournament("pgl-major")


# ------------------------------------------------------------------ schedule
def test_schedule(db):
    b = _client()
    sl = b.slate_raw(10 ** 6)
    assert [m["id"] for m in sl] == [2003, 2001]                          # TBD left out; live one kept
    up = sl[1]
    assert up["team1_id"] == 1 and up["team2_id"] == 2 and up["bo_type"] == 3 and up["status"] == "upcoming"
    assert up["games"] == [] and up["slug"] == "hltv-2001"
    assert [m["id"] for m in b.team_upcoming(2)["results"]] == [2001, 2002]
    # upcoming AND current, as BO3.gg's per-team list (cs2_scout.upcoming_matches keeps only status 'upcoming')
    assert [(m["id"], m["status"]) for m in b.team_upcoming(1)["results"]] == [(2003, "current"), (2001, "upcoming")]


def test_started_but_not_yet_live_row_is_current(db, monkeypatch):
    from datetime import timedelta, timezone
    now = datetime.now(timezone.utc)
    rows = [(3001, (now - timedelta(hours=1)).isoformat(), False, "Alpha", "Bravo", "Test Major 2026", "bo3"),
            (3002, (now - timedelta(hours=5)).isoformat(), False, "Alpha", "Bravo", "Test Major 2026", "bo3")]
    monkeypatch.setattr(hltv_source, "_schedule", lambda fresh=False: rows)
    sl = _client().slate_raw(36)
    assert [(m["id"], m["status"]) for m in sl] == [(3001, "current")]          # 5 h ago: gone
    assert _client().slate_raw(36, statuses=("upcoming",)) == []


def test_stale_schedule_is_transient(db):
    db["state"]["fresh"] = False
    with pytest.raises(hltv.Unavailable) as e:
        _client().slate_raw(36)
    assert hltv.is_transient(e.value)


def test_failures_never_cached(db):
    db["state"]["fail"] = hltv.Unavailable("db down")
    with pytest.raises(hltv.Unavailable):
        _client().team("hltvt-1")
    db["state"]["fail"] = None
    assert _client().team("hltvt-1")["players"]                           # next call reads again


# ------------------------------------------------------------------ never BO3.gg on CS2_SOURCE=hltv
@pytest.fixture
def no_bo3(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a BO3.gg client / HTTP session was constructed on CS2_SOURCE=hltv")
    import bo3
    import cs2api
    monkeypatch.setattr(bo3.BO3, "__init__", refuse)
    monkeypatch.setattr(cs2api.CS2, "__init__", refuse)
    try:
        import aiohttp
        monkeypatch.setattr(aiohttp.ClientSession, "__init__", refuse)
    except ImportError:
        pass
    import requests

    def no_get(url, *a, **k):
        if "bo3.gg" in str(url):
            raise AssertionError("request to " + str(url))
        raise requests.ConnectionError("network off in tests")
    monkeypatch.setattr(requests, "get", no_get)
    monkeypatch.setattr(requests.Session, "request", lambda self, m, url, *a, **k: no_get(url))


def test_no_bo3_grade_search_paths(db, no_bo3, monkeypatch):
    import cs2_scout
    import server
    assert cs2_scout.CS2Data is cs2_source.client and server.CS2Data is cs2_source.client
    b = cs2_scout.CS2Data(ttl_hours=12, background=True)
    assert isinstance(b, hltv_source.HLTVSource)
    assert b.search_players("ace", 5)["results"]
    assert cs2_scout._slate_raw(b, 10 ** 6)
    res = cs2_scout.grade("nobody-at-all", 20.5, "kills", background=True, light=True)
    assert res.get("error")                                               # not found - no BO3.gg fallback


def test_no_bo3_found_player_full_grade(db, no_bo3, monkeypatch):
    """A found player graded end to end under the refusal: search, profile, roster, opponent, schedule, scoreboards."""
    import cs2_scout
    import market_odds
    monkeypatch.setattr(market_odds, "select", lambda *a, **k: None)
    monkeypatch.delenv("HLTV_DB_DSN", raising=False)
    monkeypatch.delenv("HLTV_DATABASE_URL", raising=False)
    res = cs2_scout.grade("ace", 20.5, "kills", team_hint="Alpha", opponent="Bravo", match_start="2099-01-01T12:00:00Z",
                          background=True, light=True)
    assert not res.get("error"), res.get("error")
    pb = res["player_block"]
    assert pb["data_source"] == "hltv" and pb["player"]["slug"] == "hltvp-11"
    assert (res.get("next_match") or {}).get("slug") == "hltv-2001"
    assert res["grade"].get("p_more") is not None


def test_no_bo3_settlement_and_veto_paths(db, no_bo3):
    import picklog
    import veto_serve
    b = cs2_source.client()
    out = picklog.recheck_bo3_quick(b, [])
    assert out["checked"] == 0 and out.get("skipped")
    assert picklog._bo3_totals(b, [], {"player_id": 1}) == "BO3.gg not read (HLTV-only data client)"
    veto_serve.refresh_known()
    assert veto_serve.STATE["known"] == {} and "HLTV-only" in veto_serve.STATE["known_error"]


def _row(key, slug, pid, match_slug, start, opponent="Natus Vincere", line=27.0, book="prizepicks"):
    from datetime import timezone as tz
    return {"key": key, "logged_at": datetime.now(tz.utc).isoformat(timespec="seconds"), "player": "s1ren", "slug": slug,
            "player_id": pid, "team": "BetBoom", "opponent": opponent, "match_slug": match_slug, "match_start": start,
            "prop": "kills", "line": line, "line_type": "standard", "scope": "12", "book": book, "test": 2,
            "status": "open", "pick": "More", "p_more": 0.55, "p_pick": 0.55, "grade": "B-", "units": 0.5, "lambda": 28.0}


@pytest.fixture
def pdb(monkeypatch, tmp_path):
    import picklog
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: None)
    return picklog


def test_switch_adopts_the_open_bo3_era_row_instead_of_a_second_one(pdb):
    """At the switch every open pick has a BO3.gg key (player / match slugs); the HLTV grade of the same line must update
    that row - a second row would count the pick twice."""
    from datetime import timedelta, timezone as tz
    start = (datetime.now(tz.utc) + timedelta(hours=5)).replace(microsecond=0)
    old = pdb.write_row(_row("s1ren|kills|27.0|standard|natus-vincere-vs-betboom-team|pp", "s1ren", 29730,
                             "natus-vincere-vs-betboom-team", start.isoformat()))
    new = pdb.write_row(_row("hltvp-17497|kills|27.0|standard|hltv-2401068|pp", "hltvp-17497", 17497, "hltv-2401068",
                             (start + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")))
    assert new == old
    con = pdb._db()
    rows = con.execute("SELECT key, slug, player_id, match_slug, regrades FROM picks").fetchall()
    assert len(rows) == 1 and rows[0]["slug"] == "hltvp-17497" and rows[0]["match_slug"] == "hltv-2401068"
    assert rows[0]["player_id"] == 17497 and rows[0]["regrades"] == 1
    # another line (a bump), another platform or another opponent is never merged
    assert pdb.write_row(_row("hltvp-17497|kills|27.5|standard|hltv-2401068|pp", "hltvp-17497", 17497, "hltv-2401068",
                              start.isoformat(), line=27.5)) != old
    pdb.write_row(_row("s1ren|kills|26.5|standard|x-vs-y", "s1ren", 29730, "x-vs-y", start.isoformat(), line=26.5,
                       opponent="Vitality", book=None))
    n0 = con.execute("SELECT count(*) FROM picks").fetchone()[0]
    pdb.write_row(_row("hltvp-17497|kills|26.5|standard|hltv-9", "hltvp-17497", 17497, "hltv-9", start.isoformat(),
                       line=26.5, opponent="G2", book=None))
    assert con.execute("SELECT count(*) FROM picks").fetchone()[0] == n0 + 1
    con.close()


def test_member_wording_names_hltv_not_bo3(monkeypatch):
    import cs2_scout
    monkeypatch.setenv("CS2_SOURCE", "hltv")
    g = {"projection_source": "perf-2", "flags": [], "p_more": 0.3, "units": 0}
    pf = {"version": "perf-2", "newest_map_day": date(2026, 3, 16).toordinal()}
    pb = {"recent_maps": [{"date": f"2026-09-{d:02d}", "match_id": d} for d in (1, 5, 9)], "hltv": {"team": "Ground Zero"},
          "current_team": "Rooster"}
    cs2_scout._hltv_staleness(g, pf, pb)
    assert g["flags"][0].startswith("HLTV STALE: the projection's HLTV history ends 2026-03-16")
    assert not any("BO3" in f for f in g["flags"])
    assert (g["p_more"], g["units"]) == (0.3, 0)


def test_outside_n0_player_keeps_the_fallback_route_on_hltv_rows(monkeypatch):
    """A player the pinned history (N0) does not know got perf-2-bo3 on his BO3.gg maps (sr-bo3-1 0U, sr-bo3-2 shadow
    only). On the HLTV client the same route runs on his card's HLTV rows - never the old pipeline with letters / stakes."""
    from types import SimpleNamespace
    import cs2_scout
    import perf_live
    from tests.test_bo3_env_rule import DAY, _pb
    monkeypatch.setenv("CS2_SOURCE", "hltv")
    monkeypatch.setattr(perf_live, "projection", lambda *a, **k: {"error": "player 'tester' (T) not found in HLTV"})
    monkeypatch.setattr(perf_live, "opp_maps", lambda opp, since: (None, []))
    monkeypatch.setattr(perf_live, "g7_fields", lambda pf: {})
    pb = dict(_pb(["lan", "online", "online", "lan"]), player={"nick": "tester"}, _env={"tonight": "online"},
              data_source="hltv")
    args = SimpleNamespace(scope="12", prop="kills", match_start=date.fromordinal(DAY).isoformat() + "T12:00:00Z",
                           opponent="Opp")
    out = cs2_scout._perf_input_once(pb, args, "12")
    assert out["version"] == "perf-2-bo3" and out["player_maps"] == 4
    assert out["source"] == "HLTV maps outside the pinned history (N0)"

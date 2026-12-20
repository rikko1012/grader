"""A2 research-only participation and cutoff regressions, on synthetic results."""
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import research_cs2 as cs
import research_lol as lol


DAY = date(2025, 12, 10)


def cs_row(mid=1, day=DAY, *, deaths=12, forfeits=0, score=13):
    return (mid, day, 1, "mirage", 10, 1, "Home", 2, "Away", score, 7, 14, deaths, 5, 7, 84,
            72, 1.22, None, None, True, "Series", "bo1", 1, 0, forfeits)


def cs_team(mid=1):
    return [(mid, 10, 1, i, str(i), k, 12) for i, k in enumerate((14, 19, 10, 6, 7), 1)]


def test_cs2_gamelog_needs_played_final_maps_on_or_before_as_of():
    rows = [cs_row(2, DAY + timedelta(days=1)), cs_row(), cs_row(3, forfeits=1), cs_row(4, score=11)]
    base = cs.build_player(1, rows, [], [], DAY)
    assert [r["id"] for r in base["series"]] == [1]


def test_cs2_research_needs_same_team_complete_map_and_paired_kd(monkeypatch):
    monkeypatch.setitem(sys.modules, "cs2_roles", SimpleNamespace(card_role=lambda *a, **kw: None))
    x = dict(team_name="Home", scope="1", prop="kills")
    rows = [cs_row(), cs_row(2, deaths=None)]
    for team in (cs_team()[:1], cs_team()[1:], cs_team() + [cs_team()[0]], cs_team()[1:] + [(1, 10, 1, 1, "1", 11, 8)]):
        base = cs.build_player(1, rows, team, [], DAY)
        role = cs.role(base, x, 12.5)
        assert role["kill_share"] is None and role["finish"]["n"] == 0
        assert role["kd"] == 1.17
    base = cs.build_player(1, rows, cs_team(), [], DAY)
    role = cs.role(base, x, 12.5)
    assert role["kill_share"] == .25 and role["finish"]["2"] == 1
    role = cs.role(base, dict(x, team_name="Unrelated"), 12.5)
    assert role["maps"] == 0 and role["kill_share"] is None


def game(i=1, **kw):
    row = dict(status="complete", sid="s", gid=i, game_n=i, tid="a", team1="a", team2="b", opp_tid="b",
               score1=2, score2=0, best_of=3, g_team1="a", start_utc="2025-12-09T10:00:00Z",
               team_kills=10, kills=5, deaths=2, assists=4, champion="One", win=1)
    return dict(row, **kw)


def team(i=1):
    return [dict(gid=i, sid="s", tid="a", pid=j, kills=k, team_kills=10)
            for j, k in enumerate((5, 2, 2, 1, 0), 1)]


def player(rows, mates=(), as_of=DAY):
    return lol.build_player(1, rows, mates, {"a": "Home", "b": "Away"}, as_of)


LINE = dict(team="Home", stat="kills", scope="Maps 1-3", line=4.5, bo=3)


@pytest.mark.parametrize("patch", [
    {"nullified": 1}, {"start_utc": "2025-12-11T00:00:00Z"}, {"start_utc": "bad"},
    {"start_utc": "2025-12-10T23:00:01-01:00"}, {"tid": "b", "opp_tid": "b"},
])
def test_lol_unverified_game_is_never_a_result(patch):
    assert not player([game(**patch)], team())["series"]


def test_lol_exact_end_cutoff_today():
    now = datetime.now(timezone.utc)
    start = (now - timedelta(seconds=120)).isoformat()
    assert not player([game(start_utc=start, length_s=3600)], as_of=now.date())["series"]


def test_lol_role_uses_paired_observations_and_the_active_team():
    base = player([game(), game(2, deaths=None, assists=None)], team() + team(2))
    out = lol.role(base, LINE)
    assert out["games"] == 2 and out["kill_share"] == .5
    assert (out["kd"], out["kda"], out["kill_participation"]) == (2.5, 4.5, .9)
    old = lol.role(base, dict(LINE, team="Unrelated"))
    assert old["games"] == 0 and old["spot"] is None and old["kill_share"] is None
    assert lol.role(player([game()], team()[:2]), LINE)["finish"]["n"] == 0


def test_lol_two_games_are_not_a_sweep_if_three_were_played():
    # Third map without this player; no shared teammate may claim three appearances.
    mates = team() + team(2) + team(3)[1:]
    rows = [game(score2=1), game(2, score2=1)]
    b = player(rows, mates)
    out = lol.gamelog(b, LINE)["series"][0]
    assert out["values"]["kills:12"] == 10 and "kills:123" not in out["values"]
    assert not lol.role(b, LINE)["team_kill_share"]
    sweep = player([game(), game(2)], mates)
    assert lol.gamelog(sweep, LINE)["series"][0]["values"]["kills:123"] == 10
    e = dict(id="s", player_id=1, team_id="a", player="One", date=DAY.isoformat(),
             games=b["series"][0]["games"], won=2, lost=1, bo=3)
    assert lol.similar(LINE, [e], {}, {})["rows"][0]["value"] is None


def test_lol_quoted_timestamp_may_not_postdate_the_forecast():
    def price(stamp):
        tw = {"market": dict(found=True, p=.67, retrieved_at=stamp)}
        x = dict(at="2025-12-09T12:00:00Z", start="2025-12-09T13:00:00Z", member={"team_win": tw})
        return lol.tonight_of(x)[0]
    assert price("2025-12-09T11:59:59Z") == .67
    assert price("2025-12-09T12:00:01Z") is None
    assert price("2025-12-09T14:00:00Z") is None
    assert price("bad") is None


def test_different_slider_period_counts_its_own_maps_without_borrowing_a_quote():
    base = cs.build_player(1, [cs_row()], cs_team(), [], DAY)
    x = dict(team_name="Home", scope="12", prop="kills", line=24.5)
    summary = cs.split(base, x, {"stat": "kills:1"})
    assert summary["maps"] == 1 and summary["line_market"]["maps"] == 0
    assert summary["over"] is None and summary["line"] is None
    b = player([game(), game(2)], team() + team(2))
    summary = lol.split(b, LINE, {"stat": "kills:1"})
    assert summary["maps"] == 1 and summary["line_market"]["maps"] == 2
    assert summary["over"] is None and summary["line"] is None


def test_cs2_today_does_not_read_tomorrows_rank():
    league = cs.build_league([], [], [(1, "2025-12-09", 10), (1, "2025-12-11", 1)], DAY)
    assert league["ranks"]["1"]["rank"] == 10


def test_lol_stored_game_requires_matching_series_and_map(tmp_path):
    from tests.workspace_other_fixture import lol_schema
    con = sqlite3.connect(tmp_path / "lol.db")
    try:
        con.executescript(lol_schema())
        for s, null, wrong, at in [("ok",0,0,"2025"), ("void",1,0,"2025"), ("bad",0,1,"2025"), ("future",0,0,"2099")]:
            stamp = at + "-12-09T12:00:00Z"
            con.execute("INSERT INTO c_series(sid,status,nullified,team1,team2,scheduled_utc) VALUES(?,'complete',?,'a','b',?)",
                        (s,null,stamp))
            con.execute("INSERT INTO c_games(gid,sid,game_n,start_utc) VALUES(?,?,?,?)", (s,s,1+wrong,stamp))
            con.execute("INSERT INTO c_player_games(gid,pid,sid,game_n,start_utc,tid,opp_tid,kills) VALUES(?,'p',?,1,?,'a','b',4)",
                        (s,s,stamp))
        con.commit()
    finally:
        con.close()
    root = SimpleNamespace(LOL_CENTER=str(tmp_path))
    observed = lol._load_player(root, "p", "2025-01-01")[0]
    assert [r["sid"] for r in observed] == ["ok"]
    assert [r["sid"] for r in lol._load_opp(root, "b", "2025-01-01")] == ["ok"]
    assert not {"void", "future"} & {r["sid"] for r in lol._form_read(root, "a")["series"]}
    counts = lol._load_league(root, "2025-01-01")[0]
    assert len(counts) == 1 and counts[0][2:5] == (1, 1, 4)


def dota_sample(period="Maps 1-2"):
    stop = datetime(2025, 12, 9, 12, tzinfo=timezone.utc)
    rec = {"event": {"id": "dota:X", "start_utc": "2025-12-10T00:00:00Z"},
           "market": {"stat": "kills", "period": period}, "player": {"id": "p"},
           "offer": {"platform": "underdog", "line": 12.5, "revision": "rev"}}
    rows = [(1, n, stop, 4+n, 2, 4 if n == 1 else None, "Hero"+str(n), 600, 700, 1, 1, "A", "B",
             100+n, 2, stop, 14, 31 if n == 3 else 12, True, 7, 150) for n in range(1, 4)]
    return rec, {"rows": rows, "id": 7, "read_at": stop + timedelta(hours=1)}


def test_dota_eligibility_needs_known_offer_timestamp_and_verified_identity():
    import research_dota as d
    rec, entry = dota_sample()
    assert len(d.rows_of(rec, entry)) == 3
    assert not d.rows_of(dict(rec, event={}), entry)
    assert not d.rows_of(dict(rec, event={"start_utc": "invalid"}), entry)
    assert not d.rows_of(rec, dict(entry, id=99))
    assert not d.rows_of(rec, dict(entry, read_at=entry["rows"][0][2]))
    for seen in ("bad", rec["event"]["start_utc"]):
        first = list(entry["rows"][0])
        first[15] = seen
        assert not d.rows_of(rec, dict(entry, rows=[first]))
    assert d.role(rec, entry)["kda"] == 4.5


def test_dota_split_scope_controls_map_count_hero_and_blowout_without_cross_scope_prices():
    import research_dota as d
    rec, entry = dota_sample()
    out = d.split(rec, entry, {"no_blowout":"1"})
    assert out["maps"] == 2 and out["n"] == 1
    assert d.split(rec, entry, {"map":"Hero3"})["n"] == 0
    slider = d.split(rec, entry, {"stat":"kills:3"})
    assert slider["maps"] == 1 and slider["avg"] == 7 and slider["over"] is None
    rec, entry = dota_sample("Map 2")
    assert d.gamelog(rec, entry)["series"][0]["values"]["kills:2"] == 6
    assert d.split(rec, entry, {})["maps"] == 1
    assert d.split(rec, entry, {"map":"Hero1"})["n"] == 0


def test_dota_duplicate_map_numbers_cannot_overwrite_a_result_or_inflate_shares():
    import research_dota as d
    rec, entry = dota_sample()
    entry["rows"].append(entry["rows"][0])
    assert not d.gamelog(rec, entry)["series"]
    assert d.role(rec, entry)["shares"]["maps"] == 0
    assert d.scope_value([dict(n=1, kills=5), dict(n=1, kills=8)], "kills", [1]) is None


def test_same_book_id_does_not_cross_a_fresh_player_event_or_scope(monkeypatch):
    import research_api as api
    q = dict(sport="nba", book="prizepicks", id="a")
    row = dict(pid="one", e="fixture", start="2025-12-10T12:00:00Z", l=18.5, st="pts", scope="full_game", rev="1")
    monkeypatch.setattr(api, "_sports_row", lambda *a: (row, "nba"))
    monkeypatch.setattr(api, "_send", lambda h, srv, key, *a: key)
    def keys():
        return api._sports_research(None, None, q, "gamelog"), api._sports_split(None, None, q)
    original = keys()
    for field in ("pid", "e", "start", "st", "rev"):
        value = row[field]
        row[field] = "changed"
        assert all(a != b for a, b in zip(original, keys())), field
        row[field] = value
    rec, entry = dota_sample()
    snap = {"at": 1}
    monkeypatch.setattr(api, "_dota_row", lambda *a: (rec, entry, snap))
    d = dict(q, sport="dota")
    one = api._dota_split(None, None, dict(d, stat="kills:2"))
    assert one != api._dota_split(None, None, dict(d, stat="kills:3"))
    snap["at"] += 1
    assert one != api._dota_split(None, None, dict(d, stat="kills:2"))


def test_offer_cutoff_never_mutates_the_shared_player_history():
    import research_api as api
    for sport, event, past, boundary in (
        ("lol", {"sid":"s2"}, {"_ended":"2025-12-10T11:30:00+00:00"}, {"_ended":"2025-12-10T12:00:00+00:00"}),
        ("cs2", {"match_id":"hltv:2"}, {"date":"2025-12-09"}, {"date":"2025-12-10"}),
    ):
        rows = [dict(past, id="s1" if sport == "lol" else 1), dict(past, id="s2" if sport == "lol" else 2),
                dict(boundary, id="s3" if sport == "lol" else 3)]
        base = {"series": rows, "mates": {"team": {}}}
        x = dict(event, start="2025-12-10T12:00:00Z")
        safe = api._before_offer(base, x, sport)
        assert safe["series"] == rows[:1] and safe["mates"] == {}
        assert len(base["series"]) == 3 and base["mates"]

"""research-1220 LoL research data (research_lol) on a real lol.db built with the worker's own schema (read as text - a member-app
test never imports lol): the real SQL runs. Checks the gamelog's counting (remakes / forfeits / unfinished series out, Maps 1-3
needs three games on a best-of-five line), finish ranks, kill share, long / stomp flags, saved win chances, the split chance
(no filter = the printed chance exactly, from the saved negative binomial), defense by team and role, form, similar (saved
projections vs actual), and the routes (flag off, members only, every tab)."""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import line_chance
import research_cache
import research_core as rc
import research_lol as L
from tests.workspace_other_fixture import lol_schema

TODAY = date.today()
ME = "lol:player:me"
TEAM, OPP, OTHER = "lol:team:A", "lol:team:B", "lol:team:C"


def _iso(d, h=12):
    return datetime(d.year, d.month, d.day, h, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def db(tmp_path):
    con = sqlite3.connect(tmp_path / "lol.db")
    con.executescript(lol_schema())
    con.execute("ALTER TABLE lol_forecasts ADD COLUMN grade TEXT")
    for eid, label in ((TEAM, "Alpha"), (OPP, "Bravo"), (OTHER, "Charlie"), ("lol:team:old", "Bravo Old")):
        con.execute("INSERT INTO entities VALUES(?, 'team', ?, '2026-01-01')", (eid, label))
    con.execute("INSERT INTO meta(k, v) VALUES('merged:lol:team:old', ?)", (json.dumps(OPP),)) if _has_meta(con) else None
    mates = [(ME, "Me", "mid")] + [(f"lol:player:a{i}", f"A{i}", r) for i, r in enumerate(("top", "jungle", "bot", "support"))]
    opps = {OPP: [(f"lol:player:b{i}", f"B{i}", r) for i, r in enumerate(("top", "jungle", "mid", "bot", "support"))],
            OTHER: [(f"lol:player:c{i}", f"C{i}", r) for i, r in enumerate(("top", "jungle", "mid", "bot", "support"))]}
    # 14 best-of-three series, newest first: even i vs Bravo (won 2-1), odd vs Charlie (lost 0-2); my kills = 4 + i % 3 + game
    for i in range(14):
        d = TODAY - timedelta(days=2 + 3 * i)
        sid = f"lol:series:s{i}"
        opp = OPP if i % 2 == 0 else OTHER
        games = (1, 2, 3) if opp == OPP else (1, 2)
        won = (1, 0, 1) if opp == OPP else (0, 0)
        con.execute("INSERT INTO c_series(sid, best_of, team1, team2, team1_name, team2_name, score1, score2, status, ff, scheduled_utc, tournament) "
                    "VALUES(?,3,?,?,?,?,?,?,'complete',0,?,'LCK 2026')",
                    (sid, TEAM, opp, "Alpha", "Bravo" if opp == OPP else "Charlie", sum(won), len(won) - sum(won), _iso(d)))
        for n, w in zip(games, won):
            gid = f"g{i}-{n}"
            length = 40 * 60 if n == 3 else 30 * 60
            mine_k = 4 + i % 3 + n
            tk = mine_k + 10
            ok = tk - 20 if (i == 0 and n == 1) else tk - 3
            con.execute("INSERT INTO c_games(gid, sid, game_n, start_utc, length_s, team1, team2, winner_tid, team1_kills, team2_kills, remake, ff) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,0,0)", (gid, sid, n, _iso(d, 10 + n), length, TEAM, opp, TEAM if w else opp, tk, ok))
            for j, (pid, name, role) in enumerate(mates):
                k = mine_k if pid == ME else [3, 2, 5, 0][j - 1]
                con.execute("INSERT INTO c_player_games(gid, pid, tid, opp_tid, sid, game_n, start_utc, role, champion, kills, deaths, assists, "
                            "team_kills, cs, win, name_shown) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (gid, pid, TEAM, opp, sid, n, _iso(d, 10 + n), role, "Ahri" if n == 1 else "Azir", k, 2, 6, tk, 250, w, name))
            for j, (pid, name, role) in enumerate(opps[opp]):
                k = 3 + j if opp == OPP else 1 + j
                con.execute("INSERT INTO c_player_games(gid, pid, tid, opp_tid, sid, game_n, start_utc, role, champion, kills, deaths, assists, "
                            "team_kills, cs, win, name_shown) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (gid, pid, opp, TEAM, sid, n, _iso(d, 10 + n), role, "Jinx", k, 3, 5, ok, 220, 1 - w, name))
        if i < 6:                        # saved forecasts with the pre-match market chance + projections against the opponent
            inputs = json.dumps({"team_win": {"elo": 0.6, "market": {"found": True, "p": 0.55 + 0.05 * (i % 2)}}})
            con.execute("INSERT INTO lol_forecasts(forecast_at, platform, market_key, stat, scope, odds_type, line, sid, pid, tid, opp_tid, "
                        "series_start, lambda, nb_size, p_over, p_under, inputs) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (_iso(d, 8), "prizepicks", f"k{i}", "kills", "Maps 1-2", "standard", 12.5, sid, ME, TEAM, opp, _iso(d), 13.0, 8.0, 0.55, 0.45, inputs))
            con.execute("INSERT INTO lol_forecasts(forecast_at, platform, market_key, stat, scope, odds_type, line, sid, pid, tid, opp_tid, "
                        "series_start, lambda, nb_size, p_over, p_under, inputs) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (_iso(d, 8), "prizepicks", f"o{i}", "kills", "Maps 1-2", "standard", 6.5, sid, opps[opp][2][0], opp, TEAM, _iso(d), 6.0, 8.0, 0.5, 0.5, inputs))
    # left out by the counting rule: a remade game, a forfeited series and an unfinished one
    con.execute("INSERT INTO c_series(sid, best_of, team1, team2, status, ff, scheduled_utc) VALUES('lol:series:ff', 3, ?, ?, 'complete', 1, ?)", (TEAM, OPP, _iso(TODAY - timedelta(days=1))))
    con.execute("INSERT INTO c_series(sid, best_of, team1, team2, status, ff, scheduled_utc) VALUES('lol:series:live', 3, ?, ?, 'live', 0, ?)", (TEAM, OPP, _iso(TODAY)))
    for sid in ("lol:series:ff", "lol:series:live"):
        con.execute("INSERT INTO c_player_games(gid, pid, tid, opp_tid, sid, game_n, start_utc, kills, deaths, assists, cs) VALUES(?,?,?,?,?,1,?,99,0,0,0)",
                    (sid + "-1", ME, TEAM, OPP, sid, _iso(TODAY)))
    con.execute("INSERT INTO c_games(gid, sid, game_n, remake) VALUES('g0-9', 'lol:series:s0', 9, 1)")
    con.execute("INSERT INTO c_player_games(gid, pid, tid, opp_tid, sid, game_n, start_utc, kills, deaths, assists, cs) VALUES('g0-9', ?, ?, ?, 'lol:series:s0', 9, ?, 99, 0, 0, 0)",
                (ME, TEAM, OPP, _iso(TODAY - timedelta(days=2), 20)))
    con.commit()
    con.close()
    research_cache.clear()
    L.league_reset()
    yield SimpleNamespace(LOL_CENTER=str(tmp_path))
    research_cache.clear()
    L.league_reset()


def _has_meta(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone() is not None


def _x(line=12.5, lam=13.0, nb=8.0, scope="Maps 1-2", **kw):
    o, u, _ = line_chance.nb_probs(lam, nb, line)
    x = {"pid": ME, "name": "Me", "team": "Alpha", "stat": "kills", "scope": scope, "line": line, "fc_line": line, "lam": lam, "nb": nb,
         "po": round(o, 4), "pu": round(u, 4), "sid": "lol:series:tonight", "bo": 3,
         "member": {"opponent": "Bravo", "best_of": 3, "team_win": {"elo": 0.62, "market": {"found": True, "p": 0.57}}}}
    x.update(kw)
    return x


def test_gamelog_counts_like_the_settlement(db):
    base = L.player_base(db, ME)
    lg = L.league(db, block=True)
    gl = L.gamelog(base, _x(), 0.57, lg["win_ps"])
    s = gl["series"]
    assert len(s) == 14 and [r["id"] for r in s][:2] == ["lol:series:s0", "lol:series:s1"]
    assert all(r["id"] not in ("lol:series:ff", "lol:series:live") for r in s)
    assert [g[0] for g in s[0]["games"]] == [1, 2, 3]                  # the remade game 9 is not a game
    assert s[0]["values"]["kills:12"] == (4 + 1) + (4 + 2) and s[0]["values"]["kills:123"] == 5 + 6 + 7
    assert s[1]["values"]["kills:123"] == s[1]["values"]["kills:12"]    # a 0-2 best-of-three settles on two games (best-of-three line)
    bo5 = L.gamelog(base, _x(bo=5), 0.57, lg["win_ps"])["series"]
    assert "kills:123" not in bo5[1]["values"] and bo5[0]["values"]["kills:123"] == 18   # best-of-five line: all three games
    assert s[0]["values"]["fantasy_points:1"] == round(3 * 5 + 2 * 6 - 2 + 0.02 * 250, 2)
    assert s[0]["result"] == "W" and s[0]["score"] == "2-1" and s[1]["result"] == "L" and s[1]["opp"] == "Charlie"
    assert s[0]["blowout"] is True and s[2]["blowout"] is False and s[0]["high_round"] is False
    g = dict(zip(gl["game_fields"], s[0]["games"][0]))
    assert g["finish"] == 1 and g["minutes"] == 30.0 and g["champion"] == "Ahri"
    assert s[0]["win_p"] == 0.55 and s[1]["win_p"] == 0.6 and gl["coverage"]["with_price"] == 6
    assert s[0]["opp_rank"] is None and gl["coverage"]["with_rank"] == 0 and "hit rate" not in json.dumps(gl).lower()


def test_split_chance_is_the_printed_chance_without_filters(db):
    base = L.player_base(db, ME)
    x = _x()
    sp = L.split(base, x, {}, 0.57, {})
    c = sp["split_chance"]
    assert c["available"] and c["form_ratio"] == 1.0 and c["p_side"] == c["official"]["p_side"]
    assert c["p_side"] == round(max(x["po"], x["pu"]), 3)
    lost = L.split(base, x, {"result": "L"}, 0.57, {})
    assert lost["n"] == 7 and lost["split_chance"]["p_side"] != c["p_side"]
    thin = L.split(base, x, {"result": "W", "since": (TODAY - timedelta(days=7)).isoformat()}, 0.57, {})
    assert thin["n"] == 1 and thin["maps"] == 2 and thin["thin"] is True and thin["split_chance"]["thin"] is True
    assert L.split(base, x, {"tier": "S", "env": "lan"}, 0.57, {})["filters"] == {}     # not stored for LoL: dropped, never an empty sample
    bad = L.split(base, dict(x, po=0.9, pu=0.1), {}, 0.57, {})
    assert bad["split_chance"]["available"] is False


def test_role_defense_form_similar_matchup(db):
    base = L.player_base(db, ME)
    lg = L.league(db, block=True)
    ro = L.role(base, _x(), 0.57)
    assert ro["role"] == "mid" and ro["spot"] == 1 and ro["of"] == 5 and ro["role_change"] is False
    assert sum(ro["finish"][str(i)] for i in range(1, 6)) == ro["finish"]["n"] == ro["games"]
    assert ro["if_win_lose"]["expected"] == round(0.57 * ro["wins_losses"]["win"]["avg"] + 0.43 * ro["wins_losses"]["loss"]["avg"], 1)
    assert {c["champion"] for c in ro["champions"]} == {"Ahri", "Azir"}
    d = L.defense_for(lg, "Bravo", "kills", "mid")
    assert d["team"] == "Bravo" and d["focus"]["allowed"] is not None and d["vs_role"]["role"] == "mid"
    rk = L.rankings(lg, "kills")
    assert [r["team"] for r in rk["teams"]][:1] and all(r["label"] in ("Soft", "Neutral", "Tough") for r in rk["teams"])
    assert "mid" in rk["roles"] and L.rankings(lg, "kills", "mid")["role"] == "mid"
    fo = L.team_form(db, TEAM)
    assert fo["team"] == "Alpha" and fo["streak"] == {"result": "W", "n": 1, "label": "W1"} and fo["last10"] == {"won": 5, "lost": 5}
    assert len(fo["roster"]) == 5 and not fo["stand_in"] and fo["days_since_last"] == 2
    si = L.similar(_x(), L.opponent_rows(db, OPP), lg, lg["win_ps"], 0.57, "mid")
    assert si["coverage"]["series"] == 7 and si["model_vs_team"]["n"] == 3
    row = next(r for r in si["rows"] if r["id"] == "lol:series:s0" and r["player"] == "Me")
    assert row["line"] == 12.5 and row["projection"] == 13.0 and row["value"] == 11 and row["vs_line"] == "under" and row["spot"] == 1
    assert row["win_p"] == 0.55 and row["result"] == "W"
    assert si["model_vs_team"]["avg_miss"] == 0.0 and si["model_vs_team"]["direction"] == "even"     # 11-13, 15-13, 13-13
    m = L.matchup(_x(), base, 0.57, 0.62, lg["win_ps"])
    assert m["derived_scores"]["basis"] == "derived" and m["exact_score"]["available"] is False
    assert m["record_at_odds"]["n"] == 6 and m["record_at_odds"]["won"] == 3
    od = L.by_odds(base, _x(), 0.57, lg["win_ps"])
    assert od["tonight_bucket"] == "40-60%" and od["coverage"]["with_price"] == 6


def test_lol_db_missing_is_unavailable_never_data(tmp_path):
    research_cache.clear()
    with pytest.raises(research_cache.Unavailable):
        L.player_base(SimpleNamespace(LOL_CENTER=str(tmp_path / "none")), ME)


# ---------------------------------------------------------------------------------------------------------- routes

from tests.test_upgrade_browser import env  # noqa: E402,F401
from tests.test_v3_player_maps import _get  # noqa: E402


def _lol_row(env):
    import workspace_lol as wl
    import server
    assert wl.snapshot(server) is not None
    (book, rid), x = next((k, v) for k, v in wl._SNAP["index"].items() if v.get("pid"))
    return book, rid


def test_lol_routes(env, monkeypatch):
    research_cache.clear()
    L.league_reset()
    monkeypatch.delenv("RESEARCH_TABS_1220", raising=False)
    book, rid = _lol_row(env)
    for tab in ("gamelog", "role", "defense", "form", "similar", "odds", "matchup", "maps"):
        st, body = _get(env, f"/api/upgrade/research?sport=lol&book={book}&id={rid}&tab={tab}")
        assert st in (200, 503), (tab, body[:300])
        if tab != "defense":
            assert st == 200, (tab, body[:300])
        assert "hit rate" not in body.decode().lower()
    st, body = _get(env, f"/api/upgrade/research?sport=lol&book={book}&id={rid}&tab=gamelog")
    doc = json.loads(body)
    assert doc["sport"] == "lol" and len(doc["series"]) == 11              # the fixture's 12 series minus the forfeited one
    st, body = _get(env, f"/api/upgrade/research-split?sport=lol&book={book}&id={rid}&last=5")
    assert st == 200 and json.loads(body)["n"] <= 5
    st, body = _get(env, "/api/upgrade/defense-rankings?sport=lol&stat=kills")
    assert st in (200, 503)
    assert _get(env, f"/api/upgrade/research?sport=lol&book={book}&id={rid}&tab=gamelog", cookie=False)[0] in (401, 404)
    assert _get(env, f"/api/upgrade/research?sport=lol&book={book}&id=nope&tab=gamelog")[0] == 404
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    assert _get(env, f"/api/upgrade/research?sport=lol&book={book}&id={rid}&tab=gamelog") == _get(env, "/api/upgrade/no-such-route")
    research_cache.clear()
    L.league_reset()


def test_lol_700_concurrent_members_one_read(env, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    research_cache.clear()
    L.league_reset()
    calls = []
    real = L._load_player

    def loader(srv, pid, since):
        calls.append(pid)
        time.sleep(0.3)
        return real(srv, pid, since)
    monkeypatch.setattr(L, "LOADER", loader)
    book, rid = _lol_row(env)
    paths = [f"/api/upgrade/research?sport=lol&book={book}&id={rid}&tab={t}" for t in ("gamelog", "role", "odds", "matchup")]
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    assert all(s == 200 for s, _ in res), [s for s, _ in res if s != 200][:5]
    assert len(calls) == 1
    research_cache.clear()
    L.league_reset()

"""Member research is independent of grades. No network, provider credentials or live accounts."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

import player_research as research
import player_research_cs2 as cs
import player_research_lol as league
import server
import workspace_dota
import workspace_expansion
import workspace_lol
import workspace_sports
from tests.test_workspace_all_sports import env, get, recs  # noqa: F401
from tests.workspace_other_fixture import lol_schema

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 20, 13, tzinfo=timezone.utc)


def record(sport, stat, period):
    return {"sport": sport, "offer": {"offer_id": "row", "revision": "revision", "platform": "underdog", "line": 24.5},
            "event": {"id": "hltv:60000" if sport == "cs2" else "next", "teams": ["Alpha", "Bravo"],
                      "start_utc": (NOW + timedelta(hours=3)).isoformat(), "best_of": 3},
            "player": {"id": 1, "key": "ace", "name": "Ace", "team": "Alpha", "opponent": "Bravo"},
            "market": {"stat": stat, "period": period}, "history": {}, "scout": {"grade": "A", "p_side": .72}}


def shared(items):
    return SimpleNamespace(_RESULTS={k: (time.time(), 200, v, time.time() + 300) for k, v in items.items()},
                           _RG=threading.Lock())


def test_member_route_reuses_the_visible_offer_and_blocks_untrusted_lookups(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    # The shared sports stub uses a placeholder inside every file. Mirror
    # snapshot.build's canonical player key for this identity-sensitive test.
    for pid, entry in env.sports.history.items():
        entry["player_id"] = pid
    for sport, name in (("nba", "Karl Anders"), ("lol", "Guigo")):
        r = recs(env, sport)[name, "underdog"]
        path = f"?sport={sport}&book=underdog&id={r['offer']['offer_id']}"
        status, doc = get(env, "line" + path)
        assert status == 200
        status, out = get(env, "player-research" + path)
        assert status == 200
        assert out["identity"] == research.identity(r)
        assert [row["value"] for row in out["series"]] == [row["value"] for row in doc["history"]["series"]]
        assert not any(k in out for k in ("scout", "grade", "inputs", "forecast", "crew", "p_side"))
        assert get(env, "line" + path)[1] == doc
        assert get(env, "player-research" + path, user=None)[0] == 404
        if sport == "nba":
            assert out["series"][0]["stats"]["points"] == 24
            assert out["series"][0]["home"] is False and out["series"][0]["season"] == "2027"
        else:
            assert out["series"][0]["stats"]["cs"] == 900
            assert out["series"][0]["values"] == [5, 6, 0]
    assert get(env, "player-research?sport=nba&book=underdog&id=missing")[0] == 404
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert get(env, "player-research" + path)[0] == 404


def test_team_odds_use_the_exact_fresh_event_in_player_order_and_never_the_prop(monkeypatch):
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    r = record("soccer", "shots", "regulation")
    data = {"teams": ["Bravo", "Alpha"], "prices": [200, -120], "kind": "american", "source": "Book", "draw": 250,
            "seen_at": (NOW - timedelta(seconds=10)).isoformat(), "expires_at": (NOW + timedelta(seconds=70)).isoformat()}
    srv = shared({("ws_team_odds", "soccer"): {"events": {"next": data}, "sport": "soccer"}})
    answer = research._odds(srv, r, NOW)
    overround = 1 / 3 + 120 / 220 + 100 / 350
    assert answer["win_pct"] == pytest.approx(100 * (120/220) / overround, abs=.001)
    assert answer["draw_pct"] == pytest.approx(100 * (100/350) / overround, abs=.001)
    assert not research._odds(srv, r, NOW + timedelta(minutes=2))
    data.update(teams=["Alpha", "Other"])
    assert not research._odds(srv, r, NOW)
    data.update(teams=["Alpha", "Bravo"], prices=[1.8, 2.0], kind="decimal")
    data.pop("draw")
    assert research._odds(srv, r, NOW)["win_pct"] == pytest.approx(52.632)
    data.update(kind="chance", prices=[.58, .42])
    assert research._odds(srv, r, NOW)["win_pct"] == 58
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "0")
    assert not research._odds(srv, r, NOW)


def test_missing_and_crossed_scopes_and_non_hltv_history():
    r = record("soccer", "shots", "full_game")
    doc = {"record": r, "history": {"scope": "regulation", "series": [
        {"date": "2026-11-12", "value": 0, "zero_filled": True, "stats": {"owner_id": 1, "shots": 0}, "user": "secret"},
        {"date": "2026-01-01", "value": None}, {"date": "2026-01-02", "value": float("nan")}]}}
    out = research.for_line(None, doc)
    assert out["history_scope"] == "regulation" and not out["comparable"]
    assert len(out["series"]) == 1 and out["series"][0]["zero_filled"]
    assert out["series"][0]["stats"] == {"shots": 0} and "secret" not in json.dumps(out, allow_nan=False)
    doc = {"record": record("cs2", "kills", "maps12"), "history": {"series": [
        {"date": "2026-12-03", "source": "other", "value": 21}]}}
    doc["record"]["event"]["id"] = "unlinked"
    assert research.for_line(None, doc)["series"] == []


def test_nba_and_nfl_keep_dnp_and_other_periods_out_of_hits_and_rest():
    r = record("nba", "points", "first_half")
    pid = r["player"]["id"] = "nba:player:espn:13"
    games = [{"event_id": str(i), "start_utc": (NOW - timedelta(days=i)).isoformat(), "home": False,
              "participation": "played" if i != 1 else "did_not_play", "values": {"points": 20, "rebounds": 8},
              "parts": {"min": 30}, "period_values": {"first_half": {"points": i, "assists": 3}} if i != 3 else {},
              "team": {"abbr": "BOS"}, "opponent": {"abbr": "MIA"}} for i in range(4)]
    hist = workspace_sports.trim({"family": "basketball", "games": games})
    srv = shared({("ws_sp_file", "/api/sports/history", "nba", pid): hist})
    doc = {"record": r, "history": {"series": None, "full_game": [{"date": "2026-10-01", "value": 50}]}}
    before = deepcopy(doc)
    out = research.for_line(srv, doc)
    assert [row["value"] for row in out["series"]] == [0, 2]
    assert out["series"][0]["stats"] == {"points": 0, "assists": 3, "rest_days": 1}
    assert out["series"][0]["team"] == "BOS"
    assert doc == before
    for bad in ({"player_id": "nba:player:espn:99"}, {"league": "nfl"}):
        crossed = shared({("ws_sp_file", "/api/sports/history", "nba", pid): dict(hist, **bad)})
        assert not research.for_line(crossed, doc)["series"]
    r["market"]["period"] = "third_quarter"
    assert not research.for_line(srv, doc)["series"]
    stats = {"pass_att": 30, "pass_cmp": 20, "pass_yds": 250, "pass_int": 1, "pass_td": 2}
    assert research._passer_rating(stats) == 100.7
    assert research._passer_rating(dict(stats, pass_att=0)) is None


def test_scoped_map_segments_preserve_real_modes_and_totals():
    doc = {"record": record("cod", "kills", "maps1_2"), "history": {"series": [{
        "date": "2026-11-11", "value": 29,
        "splits": [{"position": 1, "mode": "Hardpoint", "volume": 10, "unit": "minutes", "value": 23},
                   {"position": 2, "mode": "S&D", "volume": 11, "unit": "rounds", "value": 6}]}]}}
    row = research.for_line(None, doc)["series"][0]
    assert row["maps"] == ["Hardpoint", "S&D"] and row["values"] == [23, 6] and "rounds" not in row
    assert row["modes"] == ["Hardpoint", "S&D"] and row["map_details"][1]["mode"] == "S&D"
    doc["history"]["series"][0]["splits"][1]["value"] = 5
    assert "maps" not in research.for_line(None, doc)["series"][0]


def test_tennis_other_markets_only_join_exact_identity_scope_and_game(monkeypatch):
    r = record("tennis", "sets_played", "full_game")
    r["event"]["start_utc"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    rows = [{"event_id": "past", "date": "2026-04-12", "opponent": "Rival", "value": 3, "best_of": 3, "surface": "Clay"}]
    doc = {"record": r, "history": {"series": rows, "scope": "full_game"}}
    other = deepcopy(r)
    other["market"]["stat"] = "sets_won"
    other["offer"]["offer_id"] = "second"
    snap = {"index": {}, "props": {}}
    for rec, value in ((r, 3), (other, 2)):
        k = ("underdog", rec["offer"]["offer_id"])
        snap["index"][k] = {"rec": rec, "offer": {"sport": "tennis", "start": r["event"]["start_utc"],
                            "observed_at": datetime.now(timezone.utc).isoformat()},
                            "research": {"scope": "full_game", "context": {"surface": "Hard"},
                                         "games": [dict(rows[0], value=value)]}}
        snap["props"]["next", "ace", rec["market"]["stat"], "full_game"] = [k]
    monkeypatch.setitem(workspace_expansion._SNAP, "tennis", snap)
    out = research.for_line(None, doc)
    assert out["series"][0]["result"] == "W"
    assert out["series"][0]["surface"] == "Clay" and out["tonight"]["surface"] == "Hard"
    snap["index"]["underdog", "second"]["research"]["games"][0]["event_id"] = "same-day-rematch"
    assert "result" not in research.for_line(None, doc)["series"][0]
    changed = deepcopy(doc)
    changed["record"]["offer"]["revision"] = "different"
    assert "surface" not in research.for_line(None, changed)["tonight"]


def test_verified_series_ids_disambiguate_doubleheaders_and_skip_ambiguous_cards(monkeypatch):
    r = record("tennis", "sets_played", "full_game")
    r["event"]["start_utc"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    k = ("underdog", "row")
    games = [dict(event_id="atp:espn:atp:45:" + n, date="2026-04-12", opponent="Rival", value=3)
             for n in ("12", "11")]
    doc = {"record": r, "history": {"series": deepcopy(games), "scope": "full_game"}}
    snap = {"index": {k: {"rec": r, "offer": {"sport": "tennis", "start": r["event"]["start_utc"],
                           "observed_at": datetime.now(timezone.utc).isoformat()},
                           "research": {"scope": "full_game", "games": games}}}, "props": {}}
    monkeypatch.setitem(workspace_expansion._SNAP, "tennis", snap)
    def ids():
        return [row.get("series_id") for row in research.for_line(None, doc)["series"]]
    assert ids() == [g["event_id"] for g in games]
    games.reverse()  # same player, day, opponent and value, but the snapshot order changed
    assert ids() == [None, None]
    for item in doc["history"]["series"]:
        item.pop("event_id")
    assert ids() == [None, None]
    games[1]["event_id"] = games[0]["event_id"]
    doc["history"]["series"] = deepcopy(games)
    assert ids() == [None, None]


def test_past_calls_do_not_trust_arbitrary_receipt_values_or_reused_game_ids():
    for sport, unsafe in (("cs2", "hltv:12"), ("cs2", True), ("dota", -1),
                          ("nba", "nfl:espn:6"), ("mlb", "mlb:mlb:7?owner"),
                          ("tennis", "atp:player:espn:1"), ("soccer", "soccer:espn:eng.1:1:9\n")):
        assert research._series_id(sport, unsafe) is None
    first = dict(start_utc="2026-04-12T14:00:00Z", event_id="nba:espn:1", played=True, values={"points": 12})
    second = dict(first, start_utc="2026-04-12T17:00:00Z", event_id="nba:espn:2")
    rows = research._boxes([first, second], "points", "full_game", "nba", {})
    assert [g["series_id"] for g in rows] == [second["event_id"], first["event_id"]]
    rows = research._boxes([first, first, second], "points", "full_game", "nba", {"id": second["event_id"]})
    assert len(rows) == 1 and "series_id" not in rows[0]
    g = dict(event_id="nba:espn:1", series_id="1", date="2026-04-12", value=12)
    assert "series_id" not in research._card_row(g, "nba")


def test_dota_uses_only_available_scoped_maps_and_confirmed_full_boards(monkeypatch):
    import dota_history
    import dota_player_data
    from tests.test_dota_player_data import row
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    r = record("dota", "Kills", "Maps 1-2")
    data = {"id": 7, "role": 2, "team_id": 1, "rows": [row(1, n, NOW - timedelta(days=1), kills=k)
                                                          for n, k in ((1, 10), (2, 5), (3, 22))]}
    saved = {"ace": data}
    games = dota_history.attach(r, saved)
    doc = {"record": r, "history": {"series": games}, "player_data": dota_player_data.card(r, data, [1, 2])}
    key = ("underdog", "row")
    monkeypatch.setattr(workspace_dota, "_SNAP", {"index": {key: r}, "player_src": {key: saved}})
    first = research.for_line(None, doc)["series"][0]
    assert first["series_id"] == "1"
    assert first["values"] == [10, 5] and first["stats"]["kills"] == 15 and first["share_pct"] == 25
    assert [m["share_pct"] for m in first["map_details"]] == [33.333, 16.667]
    assert all(m["team_kills"] == 30 and "finish" not in m and "won" not in m for m in first["map_details"])
    assert first["stats"]["kill_spread"] == 10 and "result" not in first
    data["rows"][1] = row(1, 2, NOW - timedelta(days=1), kills=5, full=False)
    assert "share_pct" not in research.for_line(None, doc)["series"][0]
    doc["player_data"] = None
    assert "map_details" not in research.for_line(None, doc)["series"][0]


def _game():
    days = "2026-12-11"
    scores = [(13, 11), (5, 13), (13, 8)]
    names = ("Mirage", "Dust 2", "Nuke", "Ancient", "Inferno", "Train", "Anubis")
    info, boxes = [], []
    for n, (a, b) in enumerate(scores, 1):
        info.append((123, days, "Finals", False, "bo3", n, n, names[n-1], 7, 9, "Alpha", "Bravo",
                     a, b, 2, 1, a+b, 11, 15))
        for pid in range(1, 11):
            tid, oid = (7, 9) if pid <= 5 else (9, 7)
            own, opp = (a, b) if tid == 7 else (b, a)
            kills = (8, 13, 19, 8, 12)[(pid-1) % 5]
            boxes.append((n, 123, pid, "Ace" if pid == 1 else f"Mate {pid}", tid, kills,
                          8, 72.3, 80, 1.24, 4, 6, None, None, None, None, None, None, own, opp, oid))
    g = cs._games(info)
    cs._boards(g, boxes)
    g[123]["veto"] = [(i, team, act, name) for i, (team, act, name) in enumerate([
        (7, "removed", names[3]), (9, "removed", names[4]), (7, "picked", names[0]), (9, "picked", names[1]),
        (7, "removed", names[5]), (9, "removed", names[6]), (None, "leftover", names[2])], 1)]
    return g, info, boxes


def test_cs2_verified_positions_and_team_scores_are_not_mixed(monkeypatch):
    g, _, _ = _game()
    monkeypatch.setattr(cs, "_load", lambda *args: (g, (7, 9), ([123], [123], [123])))
    r = record("cs2", "kills", "maps12")
    doc = {"record": r, "history": {}, "cs2_card": {"context": {"environment": {"tonight": "lan"},
           "opp_ranking": {"rank": 12, "rank_4w_ago": 10}}}, "map_chances": {
           "maps": [{"name": "Nuke", "pct": 20}, {"name": "Mirage", "pct": 75}, {"name": "Dust 2", "pct": 60}]}}
    original = deepcopy(doc)
    out = research.for_line(None, doc)
    row = out["series"][0]
    assert row["series_id"] == "123"
    assert out["source"] == "HLTV" and out["tonight"]["maps"] == ["Mirage", "Dust 2"]
    assert row["values"] == [8, 8] and row["maps"] == ["Mirage", "Dust 2"] and row["value"] == 16
    assert row["maps_won"] == 1 and row["maps_played"] == 2 and row["result"] == "W"
    assert row["rounds"] == 42 and row["high_round"] and row["blowout"] and row["lan"] is False
    assert row["opponent_rank"] == 15 and out["tonight"]["opponent_rank"] == 12 and out["tonight"]["lan"]
    assert row["stats"]["kills"] == 16 and row["stats"]["hs"] == 8 and row["stats"]["hs_pct"] == 50
    assert row["stats"]["team_kills"] == 120 and row["finish"] == 4
    assert [(m["finish"], m["team_kills"], m["share_pct"], m["won"]) for m in row["map_details"]] == [
        (4, 60, 13.333, True), (4, 60, 13.333, False)]
    assert row["share_pct"] == 13.333 and len(out["teammates"]) == 5
    assert sum(t["share_pct"] for t in out["teammates"]) == pytest.approx(100, abs=.003)
    assert len(out["matchup"]["similar"]) == 4 and all(v["name"] != "Ace" for v in out["matchup"]["similar"])
    assert out["matchup"]["form"][1]["games"][0]["result"] == "L"
    assert out["matchup"]["form"][1]["games"][0]["best_of"] == 3
    assert out["matchup"]["form"][1]["games"][0]["lan"] is False
    assert out["matchup"]["form"][1]["previous_rank"] == 10
    assert out["matchup"]["defense"][0] == {"stat": "kills", "team": "Bravo", "per_player": 24, "players": 5, "games": 1}
    pick = next(v for v in out["matchup"]["maps"] if v["team"] == "Alpha" and v["name"] == "Mirage")
    assert pick["pick_pct"] == 100 and pick["win_pct"] == 100
    assert doc == original and "hltv-" not in json.dumps(out, allow_nan=False)
    g[123]["maps"][0]["players"].pop(5)
    row = research.for_line(None, doc)["series"][0]
    assert "finish" not in row and "share_pct" not in row
    r["player"]["name"] = "Other athlete"
    assert not research.for_line(None, doc)["series"]


def test_cs2_reject_partial_duplicate_missing_stats_and_scope_mismatch():
    games, info, boxes = _game()
    assert not cs._games(info[:-1]) and not cs._games(info + info[-1:])
    assert not cs._games([(*info[0][:16], 10, *info[0][17:]), *info[1:]])
    assert cs._athlete(games[123], 1, 3, "hs")[0]["values"] == [4, 4, 4]
    sliced = cs._games(info)
    cs._boards(sliced, boxes + [boxes[0]])
    assert cs._athlete(sliced[123], 1, 1, "kills") is None
    games[123]["maps"][1]["players"][1]["hs"] = None
    assert cs._athlete(games[123], 1, 2, "hs") is None
    assert cs._athlete(games[123], 1, 1, "hs")[0]["value"] == 4


def test_cs2_real_saved_hltv_extract_respects_completeness_and_positions():
    doc = json.loads((ROOT / "tests/fixtures/tmh_hltv_rows_284.json").read_bytes())
    by_game = {}
    pid = doc["hltv_id"]
    for row in doc["rows"]:
        by_game.setdefault(row[0], []).append(row)
    used = 0
    for mid, rows in by_game.items():
        # This extract only has a single player's own numbers. Never derive team shares from that.
        data = [(mid, d, None, None, fmt, n, n, name, 1, 2, "Team", opp, a, b, s1, s2, 0, None, None)
                for _, d, n, name, k, deaths, hs, a, b, opp, s1, s2, fmt, ff, *_ in rows if ff == 0 and n]
        games = cs._games(data)
        if not games:
            continue
        boxes = [(n, mid, pid, "Player", 1, k, deaths, None, None, None, hs, None, None, None, None, None, None, None, a, b, 2)
                 for _, d, n, name, k, deaths, hs, a, b, *_ in rows]
        cs._boards(games, boxes)
        if result := cs._athlete(games[mid], pid, 2, "kills"):
            row, lineup = result
            assert row["value"] == rows[0][4] + rows[1][4]
            assert row["rounds"] == sum(r[7] + r[8] for r in rows[:2])
            assert not lineup and "finish" not in row and "share_pct" not in row
            used += 1
    assert used >= 50


def test_board_prices_only_exact_teams_and_pregame_inputs(monkeypatch, tmp_path):
    db = tmp_path / "price #1.db"
    assert not cs._market_rows(db, (123,)) and not db.exists()
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""CREATE TABLE picks(match_slug,team,opponent,match_start,logged_at,factors,market,player_id,
              player,prop,scope,book,line_type,line,actual,test,status,on_board);
              CREATE INDEX picks_match ON picks(match_slug);""")
        def add(p, opp="Bravo", at="10", on_board=1, test=2):
            con.execute("INSERT INTO picks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("hltv-123", "Alpha", opp, "2026-12-11T12:00:00Z", f"2026-12-11T{at}:00:00Z",
                         json.dumps({"p_team_market": p, "private": "should not return"}), "HARD", 1, "Ace",
                         "kills", "12", "underdog", "standard", 15.5, 16, test, "settled", on_board))
        add(.64)
        add(.31, at="13")
        add(.22, at="11", opp="Unrelated")
        add(.45, at="11", on_board=0, test=0)
        add(.73, at="11", test=1)
        con.commit()
    g, _, _ = _game()
    srv = SimpleNamespace(picklog=SimpleNamespace(DB=db))
    prices, lines = cs._markets(srv, g)
    assert prices == {(123, 7): 64} and lines == {(123, 1, "kills", "12", "underdog", 16): 15.5}
    assert "private" not in str(cs._market_rows(db, (123,)))


def test_exact_logged_exchange_only_over_candidate_and_post_start(monkeypatch, tmp_path):
    import moneyline
    path = tmp_path / "historical market #1.db"
    monkeypatch.setattr(moneyline, "db_path", lambda: path)
    assert not cs._moneyline_rows(path, (123,)) and not path.exists()
    with closing(sqlite3.connect(path)) as con, con:
        con.executescript(moneyline._SCHEMA)

        def add(version, value, hour, *, kickoff="2026-12-11T12:00:00Z", left="Bravo", mid="hltv:123",
                available=1):
            con.execute("""INSERT INTO ml_forecasts
                (match_id,model_version,logged_ts,platform,prob_a,team_a,team_b,start,available)
                VALUES(?,?,?,'kalshi',?,?,'Alpha',?,?)""",
                        (mid, version, f"2026-12-11T{hour}:00:00Z", value, left, kickoff, available))
        add("ml-candidate-1", .93, "11")
        add("ml-baseline-1", .47, "09")
        add("ml-sides-2", .38, "09")
        add("ml-sides-2", .88, "10", available=0)
        add("ml-sides-2", .77, "11", kickoff=None)
        add("ml-sides-2", .99, "12")
        add("ml-sides-2", .95, "13")
        add("ml-sides-2", .98, "11", mid="hltv:999")
    games, _, _ = _game()
    assert cs._markets(None, games) == ({(123, 7): 62, (123, 9): 38}, {})
    games[123]["names"] = ["Unrelated", "Bravo"]
    assert cs._markets(None, games) == ({}, {})
    games[123]["names"], games[123]["best_of"] = ["Alpha", "Bravo"], 2
    assert cs._markets(None, games) == ({}, {})


def test_saved_league_team_roles_and_pregame_market(monkeypatch, tmp_path):
    r = record("lol", "kills", "maps12")
    before = datetime.now(timezone.utc) - timedelta(days=3)
    r["event"]["start_utc"] = (before + timedelta(days=6)).isoformat()
    r["event"]["id"] = "lol-" + workspace_lol._hash("next")
    with closing(sqlite3.connect(tmp_path / "lol.db")) as con:
        con.executescript(lol_schema())
        con.execute("""INSERT INTO c_series(sid,best_of,status,ff,team1,team2,team1_name,team2_name,score1,score2,tournament)
                       VALUES ('old',3,'complete',0,'a','b','Alpha','Bravo',2,0,'Spring')""")
        con.execute("UPDATE c_series SET scheduled_utc=? WHERE sid='old'", (before.isoformat(),))
        con.execute("""INSERT INTO c_series(sid,best_of,status,team1,team2,team1_name,team2_name,scheduled_utc)
                       VALUES ('next',3,'scheduled','b','a','Bravo','Alpha',?)""", (r["event"]["start_utc"],))
        con.execute("INSERT INTO entities(eid,kind,label,created_at) VALUES('b','team','Bravo',?)", (before.isoformat(),))
        for n in (1, 2):
            con.execute("""INSERT INTO c_games(gid,sid,game_n,team1,team2,winner_tid,team1_kills,team2_kills)
                        VALUES (?,'old',?,'a','b','a',15,10)""", (str(n), n))
            for k in range(1, 6):
                con.execute("""INSERT INTO c_player_games(gid,pid,sid,game_n,start_utc,kills,deaths,assists,cs,opp_tid,tid,
                            champion,role,name_shown,damage,team_kills) VALUES (?,?,'old',?,?,?,2,3,200,'b','a',?,'Top',?,15000,15)""",
                            (str(n), str(k), n, before.isoformat(), k, f"Champ {n}", f"Player {k}"))
        at = (before - timedelta(minutes=3)).isoformat()
        con.execute("UPDATE c_player_games SET side=CASE WHEN game_n=1 THEN 'Blue' ELSE 'Red' END")
        info = json.dumps({"team_win": {"market": {"p": .71, "found": True, "retrieved_at": at}, "elo": .85}})
        con.execute("""INSERT INTO lol_forecasts(forecast_at,sid,tid,opp_tid,series_start,inputs)
                       VALUES (?,'old','a','b',?,?)""", (at, before.isoformat(), info))
        con.commit()
        con.row_factory = sqlite3.Row
        history = workspace_lol.read_series(con, ["1"])
    x = dict(rec=json.dumps(r), pid="1", scope="Maps 1-2", stat="kills", sid="next")
    monkeypatch.setattr(workspace_lol, "_SNAP", {"index": {("underdog", "row"): x}, "series": history})
    srv = SimpleNamespace(LOL_CENTER=tmp_path)
    out = research.for_line(srv, {"record": r, "history": {}})
    row = out["series"][0]
    assert row["series_id"] == "lol-" + workspace_lol._hash("old")
    a, b = out["matchup"]["form"]
    assert a["team"] == "Alpha" and b["team"] == "Bravo"
    assert a["games"][0]["score"] == 2 and a["games"][0]["result"] == "W"
    assert b["games"][0]["against"] == 2 and b["games"][0]["result"] == "L"
    assert b["games"][0]["opponent"] == "Alpha" and b["games"][0]["best_of"] == 3
    assert "lan" not in a["games"][0] and "roster" not in b["games"][0]
    assert '"old"' not in json.dumps(out)
    assert row["stats"]["kills"] == 2 and row["stats"]["damage"] == 30000
    assert [m["damage"] for m in row["map_details"]] == [15000, 15000]
    assert row["map_sides"] == ["Blue", "Red"] and "map_side" not in row
    assert [m["side"] for m in row["map_details"]] == ["Blue", "Red"]
    assert all((m["finish"], m["team_kills"], m["share_pct"]) == (5, 15, 6.667) for m in row["map_details"])
    assert all("vision" not in m and "healing" not in m for m in row["map_details"])
    with closing(sqlite3.connect(tmp_path / "lol.db")) as con, con:
        con.execute("UPDATE c_player_games SET damage=NULL WHERE game_n=1")
        con.execute("UPDATE c_player_games SET side='Unknown' WHERE game_n=1")
        con.execute("UPDATE c_series SET team1_name='Different' WHERE sid='next'")
    changed = research.for_line(srv, {"record": r, "history": {}})["series"][0]
    assert "damage" not in changed["stats"] and "damage" not in changed["map_details"][0]
    assert "form" not in research.for_line(srv, {"record": r, "history": {}})["matchup"]
    assert changed["map_details"][1]["damage"] == 15000
    assert "map_sides" not in changed and "map_side" not in changed and "side" not in changed["map_details"][0]
    assert changed["map_details"][1]["side"] == "Red"
    assert row["finish"] == 5 and row["win_pct"] == 71 and row["maps_won"] == 2
    assert row["team"] == "Alpha" and row["event"] == "Spring" and row["result"] == "W"
    assert row["champs"] == ["Champ 1", "Champ 2"] and len(out["teammates"]) == 5
    assert "elo" not in json.dumps(out, allow_nan=False)
    history["1"].append(deepcopy(history["1"][0]))
    repeated = research.for_line(srv, {"record": r, "history": {}})["series"]
    assert len(repeated) == 2 and all("series_id" not in g and "win_pct" not in g for g in repeated)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    from sports import player_research_boxes as boxes
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(boxes.config, "DATA_DIR", tmp_path)
    target = tmp_path / "model/fwd/history.db"
    target.parent.mkdir(parents=True)
    with gzip.open(ROOT / "sports/model/artifacts/history_ds1_2026-10-23.db.gz", "rb") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    return target


def test_real_saved_nba_box_and_injury_list_keep_missing_rows_unknown(archive, monkeypatch):
    from sports import player_research_boxes as boxes
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as con:
        pid, teammate, absent, eid, pts = con.execute("""
            SELECT p.player_id, m.player_id, a.player_id, p.game_id, p.pts FROM nba_pg p
            JOIN games g ON g.game_id=p.game_id AND g.league='nba' AND g.status='final'
            JOIN nba_pg m ON m.game_id=p.game_id AND m.team=p.team AND m.player_id<>p.player_id AND m.played=1
            JOIN nba_pg a ON a.game_id=p.game_id AND a.team=p.team AND a.played=0
            WHERE p.played=1 AND p.min>=20 AND g.spread_home IS NOT NULL AND p.pts IS NOT NULL
            ORDER BY g.start_utc DESC LIMIT 1""").fetchone()
    original = archive.stat().st_mtime_ns
    rows = boxes.read("nba", [pid, teammate, absent], NOW)
    r = rows[pid, eid]
    base = dict(event_id=eid, participation="played", start_utc=r["start_utc"], home=bool(r["at_home"]),
                team={"abbr": r["team"]}, opponent={"abbr": r["opp"]}, values={"points": pts})
    injured = [{"player_id": teammate, "player": "Active"}, {"player_id": absent, "player": "DNP"},
               {"player_id": "unknown", "player": "Unlisted"}]
    out = boxes.block("nba", pid, [base], injured, rows)
    exact = out["research_boxes"][eid]
    assert exact["with_teammates"] == ["Active"] and exact["without_teammates"] == ["DNP"]
    assert 0 <= exact["stats"]["usage_pct"] <= 100 and exact["stats"]["shot_attempts"] == r["fga"]
    assert exact["stats"]["spread"] == (r["spread_home"] if r["at_home"] else -r["spread_home"])
    doc = workspace_sports.trim(dict(family="basketball", games=[base], **out))
    row = research._boxes(doc["games"], "points", "full_game", "nba", {})[0]
    assert row["series_id"] == eid
    assert row["value"] == pts and row["result"] == exact["result"] and row["with_teammates"] == ["Active"]
    assert not boxes.block("nba", pid, [dict(base, team={"abbr": "OTHER"})], injured, rows)
    assert not boxes.block("nba", pid, [dict(base, participation="did_not_play")], injured, rows)
    assert not boxes.read("nba", [pid], "2000-01-01T00:00:00Z")
    # Keep already validated complete players when the next isolated fetch
    # runs out of worker time. Never keep a partial player, or hide a DB error.
    clock, connect = [0.], sqlite3.connect
    class Slow(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == boxes._NBA and parameters[0] == teammate:
                clock[0] += boxes.MAX_SECONDS + 1
                exc = sqlite3.OperationalError("interrupted")
                exc.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
                raise exc
            return super().execute(sql, parameters)
    with monkeypatch.context() as patch:
        patch.setattr(boxes, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        patch.setattr(boxes.sqlite3, "connect", lambda *a, **kw: connect(*a, **kw, factory=Slow))
        kept = boxes.read("nba", [pid, teammate, absent], NOW)
        assert kept and set(p for p, game in kept) == {pid}
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert not boxes.read("nba", [pid], NOW) and archive.stat().st_mtime_ns == original


def test_real_saved_nfl_roster_weather_and_red_zone_stats(archive):
    from sports import player_research_boxes as boxes
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as con:
        pid, eid, wind, red, total = con.execute("""SELECT 'nfl:player:espn:'||p.espn_id,'nfl:espn:'||g.espn_id,
                    g.wind,p.rz_targets,g.home_score+g.away_score FROM games g JOIN nfl_pg p ON g.game_id=p.game_id
                    WHERE g.league='nfl' AND g.status='final' AND g.wind IS NOT NULL AND p.espn_id IS NOT NULL
                    AND p.rz_targets>0 ORDER BY g.start_utc DESC LIMIT 1""").fetchone()
    rows = boxes.read("nfl", [pid], NOW)
    game = {"event_id": eid, "participation": "played"}
    result = boxes.block("nfl", pid, [game], [], rows)["research_boxes"][eid]
    assert result["stats"]["wind_mph"] == wind and result["stats"]["red_zone_targets"] == red
    assert result["stats"]["final_total"] == total
    assert not boxes.block("nfl", "nfl:player:prov:placeholder", [game], [], rows)


def test_saved_receipts_keep_their_exposure_and_omit_private_model_data():
    from sports.new_sports.member import history_of
    with gzip.open(ROOT / "sports/tests/fixtures/ns_base2_forecasts_1211.json.gz") as src:
        data = json.load(src)
    counts = {}
    for receipt in data["forecasts"].values():
        sport = receipt["sport"]
        games, _ = history_of(receipt, receipt["line"])
        for raw in games:
            row = research._card_row(dict(raw, date=raw["start"]), sport)
            assert row and row["value"] == raw["value"] and "event_id" not in row
            if raw.get("splits"):
                assert row["values"] == [v["value"] for v in raw["splits"]]
            if raw.get("unit") in ("min", "minutes"):
                assert row["stats"]["minutes"] == raw["volume"]
            counts[sport] = counts.get(sport, 0) + 1
    assert counts == {"wnba": 3348}


@pytest.mark.parametrize("sport,unit", [
    ("wnba", "min"), ("cbb", "min"), ("nhl", "minutes"), ("mlb", "plate_appearances"),
    ("cfb", "pass_att"), ("cod", "minutes"), ("valorant", "rounds")])
def test_other_sport_receipts_keep_their_own_unit(sport, unit):
    from sports.new_sports.member import history_of
    from sports.tests.test_new_sports_member_1211 import offer, receipt
    scope = "maps1_2" if sport in ("cod", "valorant") else "full_game"
    doc = receipt(offer(sport=sport, scope=scope), prior=[{"exposure_field": unit}])
    raw, _ = history_of(doc, doc["line"])
    row = research._card_row(dict(raw[0], date=raw[0]["start"]), sport)
    if scope == "full_game":
        assert row["stats"]["minutes" if unit == "min" else unit] == 30
    else:
        assert row["maps_played"] == 2 and row["value"] == 33
        assert row["map_details"][0][unit] == 24

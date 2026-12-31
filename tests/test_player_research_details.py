"""Private member-panel shaping. Only in-memory lookup stubs and public match data."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import threading
import time

import pytest

import player_research as research
import player_research_details as panels
import workspace_expansion as exp
import workspace_sports as sports


NOW = datetime(2026, 12, 20, 12, 30, tzinfo=timezone.utc)
START = NOW + timedelta(minutes=45)
SEEN = NOW - timedelta(minutes=1)


def _rec(sport, pid="p", key="row", name="Player"):
    return {"sport": sport, "event": {"id": sport + ":espn:123", "teams": ["ABC", "BEE"],
            "start_utc": START.isoformat()}, "player": {"id": pid, "name": name, "key": pid,
            "team": "ABC", "opponent": "BEE"}, "offer": {"platform": "underdog", "offer_id": key,
            "revision": "one"}, "market": {"stat": "shots", "period": "full_game"}}


def _attach(snap, rec, events=(), **attrs):
    k = rec["offer"]["platform"], rec["offer"]["offer_id"]
    i = research.identity(rec)
    rk = (i["event_id"], i["player"], i["stat"], i["period"])
    snap["props"].setdefault(rk, []).append(k)
    snap["index"][k] = x = {"rec": deepcopy(rec), "events": events, "offer": {"sport": rec["sport"],
        "start": START.isoformat(), "observed_at": SEEN.isoformat()}, "research": {
        "identity": {"event_id": i["event_id"], "player_id": i["player"]}, "scope": "full_game", **attrs}}
    return x


def _read(rec, srv=None, now=NOW):
    return panels.for_line(srv, rec, research.identity(rec), now)


def test_profiles_same_pregame_single_match_in_provider_order(monkeypatch):
    snap = {"props": {}, "index": {}}
    monkeypatch.setitem(exp._SNAP, "tennis", snap)
    r = _rec("tennis")
    base = {"source": "thescore", "group": "Match context", "known_at": SEEN.isoformat()}
    rows = [dict(base, label=label, value=v) for label, v in [
        ("Court", "Centre"), ("Round", "QF"), ("A · WTA rank", "10 (1200 pts)"),
        ("A · Seed", "2"), ("A · H2H", "2-1"), ("A · H2H (clay)", "0-1"), ("A · Streak", "W2"),
        ("B · Last 10", "8-2"), ("B · Season W-L", "31-19"), ("B · Season W-L (hard)", "25-13"),
        ("A · Handedness", "Right"), ("Ignored", "secret")]]
    rows.extend([dict(base, label="A · Last 10", value="10-0", known_at=START.isoformat()),
                 dict(base, label="A · H2H", value="9-9", source="unknown")])
    x = _attach(snap, r, rows, context={"surface": "Hard"}, format_rule={"best_of": 3, "known_at": SEEN.isoformat()})
    d = _read(r)["tennis"]
    assert d["best_of"] == 3 and d["surface"] == "Hard" and d["round"] == "QF" and d["court"] == "Centre"
    assert d["players"] == [{"name": "A", "rank": 10, "points": 1200, "seed": 2, "h2h": "2-1",
                              "h2h_surface": "0-1", "surface": "clay", "streak": "W2"},
                             {"name": "B", "last10": "8-2", "season": "31-19",
                              "season_surface": "25-13", "surface": "hard"}]
    assert "secret" not in json.dumps(d)
    assert not _read(r, now=START)
    assert not _read(r, now=NOW+timedelta(minutes=5))
    r["offer"]["revision"] = "two"
    assert not _read(r)
    r["offer"]["revision"] = "one"
    x["research"]["identity"]["event_id"] = "rematch"
    assert not _read(r)


def test_soccer_full_and_partial_lineups_conflicting_active_status_and_form(monkeypatch):
    snap = {"props": {}, "index": {}}
    monkeypatch.setitem(exp._SNAP, "soccer", snap)
    r = _rec("soccer")
    base = {"group": "Team form (football-data)", "source": "football-data", "known_at": SEEN.isoformat()}
    form = dict(base, label="ABC · Shots for / against · last 5", value="10.2 / 7.8")
    status = {"source": "espn", "known_at": SEEN.isoformat(), "label": "Starting lineup", "value": "Confirmed starter"}
    xi = {"source": "espn", "seen": int(SEEN.timestamp()), "start": int(START.timestamp()),
          "xi": [["Team A", [[f"Player {i}", "Midfielder", int(i < 11)] for i in range(12)]]]}
    events = [xi, form, dict(form, value="user"), dict(form, label="ABC · Past closing price (market average)")]
    _attach(snap, r, events, context_rows=[status])
    _attach(snap, _rec("soccer", "p2", "two", "Other"), context_rows=[dict(status, value="Listed substitute")])
    _attach(snap, _rec("soccer", "p2", "alt", "Other"), context_rows=[dict(status, value="Listed substitute")])
    _attach(snap, _rec("soccer", "p3", "future"), context_rows=[dict(status, known_at=START.isoformat())])
    d = _read(r)["soccer"]
    assert d["team_form"] == [{"label": form["label"], "value": form["value"]}]
    assert len(d["lineup"]) == 12 and sum(p["starter"] for p in d["lineup"]) == 11
    assert d["lineup"][0]["role"] == "Midfielder" and "user" not in json.dumps(d)
    assert len(exp._event_rows(events, NOW.timestamp())) == 3  # roster is invisible to the ordinary card
    xi["xi"][0][1].pop(0)  # Never show a broken XI as a complete roster
    assert _read(r)["soccer"]["lineup"] == [{"name": "Player", "team": "ABC", "starter": True},
                                            {"name": "Other", "team": "ABC", "starter": False}]
    _attach(snap, _rec("soccer", "p2", "conflict", "Other"), context_rows=[status])
    assert _read(r)["soccer"]["lineup"] == [{"name": "Player", "team": "ABC", "starter": True}]


@pytest.mark.parametrize("kind,prices,draw", [("american", [200, -120], 250), ("decimal", [2.5, 1.8], 3.6),
                                                ("chance", [.3, .45], .24)])
def test_quotes_use_actual_prices_in_player_order(monkeypatch, kind, prices, draw):
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    rec = _rec("soccer")
    data = {"teams": ["BEE", "ABC"], "prices": prices, "draw": draw, "source": "Book", "kind": kind,
            "expires_at": (NOW+timedelta(seconds=30)).isoformat(), "seen_at": SEEN.isoformat()}
    monkeypatch.setattr(research, "peek", lambda *_: {"sport": "soccer", "events": {rec["event"]["id"]: data}})
    odds = research._odds(None, rec, NOW)
    assert odds["market_quotes"] == {"team": prices[1], "opponent": prices[0], "draw": draw}
    if kind == "chance":
        assert odds["opponent_pct"] == 30 and odds["win_pct"] == 45 and odds["draw_pct"] == 24
    else:
        assert sum(odds[k] for k in ("opponent_pct", "win_pct", "draw_pct")) == pytest.approx(100, abs=.002)
    data.pop("draw")
    assert "market_quotes" not in research._odds(None, rec, NOW)


def _history(sport, **data):
    pid = sport + ":player:espn:1"
    r = _rec(sport, pid)
    history = {"games": [], "player_id": pid, "family": "basketball" if sport == "nba" else "football",
               "research_context": {"event_id": r["event"]["id"], "start_utc": START.isoformat(), **data}}
    key = "ws_sp_file", "/api/sports/history", sport, pid
    value = sports.trim(history, sport)
    return r, value, SimpleNamespace(_RG=threading.Lock(), _RESULTS={key: (time.time(), 200, value, time.time()+90)})


def test_weather_current_forecast_only_omit_wrong_hour_indoor_outdoor_and_bad_numbers():
    data = {"as_of": SEEN.isoformat(), "forecast_for": START.replace(minute=0).isoformat(),
            "temperature_f": 0, "wind_mph": -1, "precipitation_pct": 0, "indoor": False,
            "private": "hidden", "sky": "Clear"}
    r, cache, srv = _history("nfl", weather=data)
    out = _read(r, srv)["weather"]
    assert out["temperature_f"] == 0 and "wind_mph" not in out and out["precipitation_pct"] == 0
    assert "hidden" not in json.dumps(out)
    data["forecast_for"] = NOW.replace(minute=0).isoformat()
    assert not _read(r, srv)
    data["indoor"] = True
    assert _read(r, srv)["weather"] == {"source": "Venue records", "indoor": True, "as_of": SEEN.isoformat()}
    data["as_of"] = (NOW-timedelta(days=2)).isoformat()
    assert not _read(r, srv)
    data["as_of"] = SEEN.isoformat()
    cache["research_context"]["event_id"] = "wrong"
    assert not _read(r, srv)


def test_shots_verify_identity_sample_rank_and_omit_unknowns():
    data = {"games": 8, "days": 120, "as_of": SEEN.isoformat(),
            "zones": [{"name": "At rim", "made": 0, "attempts": 10, "opp_attempts": 30, "opp_allowed_pct": 50,
                       "opp_rank": 2, "teams": 6}, {"name": "Unknown", "made": 2, "attempts": 4},
                      {"name": "Corner three", "made": 5, "attempts": 2}],
            "tracking": [{"label": "Pull-up attempts", "n": 6, "value": 2.5},
                         {"label": "Own live misses on court", "n": 8, "value": 21},
                         {"label": "Private", "n": 8, "value": 3}]}
    r, cache, srv = _history("nba", shooting=data, opponent="BEE")
    shots = _read(r, srv)["shooting"]
    assert shots["zones"] == [dict(data["zones"][0], fg_pct=0)]
    assert shots["tracking"] == [dict(data["tracking"][0], unit="per game"),
                                 {"label": "Team misses while on court", "n": 8, "value": 21, "unit": "per game"}]
    assert not _read(r)
    r["player"]["opponent"] = "BBB"
    assert not _read(r, srv)
    r["player"]["opponent"] = "BEE"
    cache["player_id"] = "nba:player:espn:2"
    assert not _read(r, srv)


def test_cfb_calendar_to_checked_member_research_without_consuming_offer_budget(tmp_path, monkeypatch):
    import workspace_newsports as news
    from sports.new_sports import member
    from sports.tests.test_cfb_usage_1217 import T, build

    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    build(tmp_path, monkeypatch, dual=True)
    file = tmp_path / "cfb/calendar/today.json"
    cal = json.loads(file.read_bytes())
    event = cal["events"][0]
    event["id"] = "cfb:espn:1000"
    event["context"] = {"venue": {"fullName": "Field", "address": {"city": "City"}, "grass": True},
                        "weather": {"displayValue": "Light rain", "temperature": 23,  # no units
                                    "windSpeed": 8, "windSpeedUnit": "mph", "precipitationProbability": 70,
                                    "url": "secret"}}
    file.write_text(json.dumps(cal))
    doc = member.build(tmp_path, "cfb", now=T)
    assert len(doc["rows"]) == 2
    data = doc.get("research_weather")
    assert data and set(data) == {event["id"]}
    assert not any(k in data[event["id"]] for k in ("temperature_f", "precipitation_pct", "indoor"))
    assert "secret" not in json.dumps(data)
    snap = {"research_weather": data, "index": {}}
    monkeypatch.setitem(news._SNAP, "cfb", snap)
    for row in doc["rows"]:
        assert news._row_problem(row, "cfb", T.timestamp()) is None
        r = news._record(row, "cfb")
        snap["index"][r["offer"]["platform"], r["offer"]["offer_id"]] = {"rec": r, "row": row}
        w = _read(r, now=T)["weather"]
        assert w["sky"] == "Light rain" and w["wind_mph"] == 8 and w["source"] == "ESPN scoreboard"
        assert w["venue"] == "Field" and w["surface"] == "Grass"
    data[event["id"]]["start"] = (T + timedelta(hours=2)).isoformat()
    assert not _read(r, now=T)
    # Compare to the identical worker path with research enrichment disabled.
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    off = member.build(tmp_path, "cfb", now=T)
    assert "research_weather" not in off and off["rows"] == doc["rows"]
    original = deepcopy(off)
    member.add_weather(off, data, len(member._canon(off).encode()) + 32)
    assert off == original


def test_soccer_actual_regulation_possession_percentage_and_appearance_recheck(tmp_path, monkeypatch):
    from sports import expansion_board, player_research_lineups as xi, soccer_team_boxes as boxes
    from sports.tests.test_soccer_team_1215 import game, set_stat, PID, TARGET
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    for key in ("SCOUT_SOCCER_TEAM_TRIAL", "SCOUT_RESEARCH_1220", "SCOUT_SETTLED_FEEDBACK", "SCOUT_OPPORTUNITY_TRIALS"):
        monkeypatch.setenv(key, "1")
    root = expansion_board.root("soccer")
    root.mkdir(exist_ok=True)
    summary, match = game(6)
    set_stat(summary, 0, "possessionPct", 62.2)
    set_stat(summary, 1, "possessionPct", 37.8)
    body = boxes.final(summary, match)
    import sqlite3
    from contextlib import closing
    db = root / boxes.FILE
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("""CREATE TABLE boxes(id INTEGER PRIMARY KEY,event TEXT,home TEXT,away TEXT,start REAL,
                            known REAL,saved REAL,body BLOB); CREATE INDEX by_event ON boxes(event,id DESC);""")
        for i, stamp in enumerate((SEEN.timestamp(), START.timestamp())):
            raw = deepcopy(body)
            if i:
                raw["teams"][raw["home"]]["possession"] = .4
                raw["teams"][raw["away"]]["possession"] = .6
            con.execute("INSERT INTO boxes VALUES(?,?,?,?,?,?,?,?)",
                        (i, body["event"], body["home"], body["away"], body["start"], stamp, stamp, json.dumps(raw)))
    r = _rec("soccer", PID)
    r["event"]["id"] = TARGET
    snap = {"props": {}, "index": {}}
    monkeypatch.setitem(exp._SNAP, "soccer", snap)
    past = {"event_id": body["event"], "date": match["start"], "opponent": "Rival", "match": "Home vs Rival",
            "source": "espn", "value": 2}
    x = _attach(snap, r, scope="regulation", games=[past], event={"event_id": TARGET, "start": START.isoformat()})
    doc = {"at": NOW.isoformat(), "players": {"a": x["research"]}}
    before = db.read_bytes()
    def append():
        xi.possession(doc, doc["players"], {"a"}, root, 4_000_000, 350_000, time.monotonic()+1)
    append()
    assert before == db.read_bytes()
    x["events"] = doc["events"][TARGET]
    monkeypatch.setattr(research.time, "time", NOW.timestamp)
    result = research.for_line(None, {"record": r, "history": {"scope": "regulation", "series": [past]}})
    row = result["series"][0]
    assert row["stats"] == {"shots": 2, "possession": 62.2, "opponent_possession": 37.8}
    assert row["team"] == "Home" and row["home"] is True and not result["comparable"]
    past["date"] = (datetime.fromisoformat(match["start"].replace("Z", "+00:00")) + timedelta(minutes=10)).isoformat()
    result = research.for_line(None, {"record": r, "history": {"scope": "regulation", "series": [past]}})
    assert "possession" not in result["series"][0]["stats"]
    for bad in ("full_game", "first_half"):
        doc.pop("events", None)
        x["research"].update(scope=bad)
        append()
        assert "events" not in doc
    x["research"].update(scope="regulation", identity={"event_id": TARGET, "player_id": boxes.PLAYER + "999"})
    past["date"] = match["start"]
    append()
    assert "events" not in doc

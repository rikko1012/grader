from datetime import datetime, timezone
from copy import deepcopy

import pytest
import role_context as rc

NOW = 1782000000


def iso(age=0):
    return datetime.fromtimestamp(NOW - age, timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def cache(monkeypatch):
    monkeypatch.setattr(rc, "_CACHE", {})
    monkeypatch.setattr(rc.time, "time", lambda: NOW)
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")


def card(sp):
    role = "IGL" if sp == "cs2" else "Guard"
    period = "maps12" if sp in rc.ESPORTS else "full_game"
    p = dict(id="abc", role=role, source_id="d1", name="Player")
    pid = {"cs2": "player", "dota": "d1"}.get(sp, "abc")
    market = dict(stat="kills", period=period)
    if sp == "dota":
        market.update(period="Maps 1-2", stat="MAPS 1-2 Kills", stat_label="Kills")
    event = dict(competition="league", best_of=3)
    if sp == "soccer":
        period = "regulation"
    rec = dict(sport=sp, player=p, event=event, market=market, scout=dict(units=0))
    games = [dict(value=i, date=iso(i * 86400)[:10]) for i in range(12)]
    doc = dict(record=rec, history=dict(series=games))
    group = dict(label=role, kind="role", markets={"kills|" + period: dict(avg=6.5, players=4, games=31)})
    tab = dict(players={pid: role}, cohorts={role: group}, as_of=iso())
    if sp == "mlb":
        tab.update(players_by_market={pid: {"kills": role}})
    if sp in ("soccer", "tennis"):
        if sp == "tennis":
            tab["contexts"] = {"bo3": deepcopy(tab)}
        tab = dict(competitions={"league": tab}, as_of=iso())
    rc._CACHE[sp] = dict(tab, sport=sp)
    return doc


@pytest.mark.parametrize("sport", rc.SPORTS)
def test_exact_card(sport):
    original = card(sport)
    saved = deepcopy(original)
    view = rc.enrich(original)
    assert view["record"] is original["record"] and original == saved
    data = view["role_context"]
    assert data["peer_avg"] == 6.5 and data["peers"] == 4 and data["peer_games"] == 31
    assert data["player_avg"] == 4.5 and data["games"] == 10
    assert data["recent_avg"] == 2 and data["previous_avg"] == 7
    if sport == "soccer":
        assert "Regulation" in data["unit"]
    original["record"]["market"]["period"] = "map1"
    assert rc.enrich(original) is original


def test_stale_or_incomplete(monkeypatch):
    d = card("soccer")
    rc._CACHE["soccer"]["competitions"]["league"]["as_of"] = iso(rc.DAY)
    assert rc.enrich(d) is d
    d = card("nba")
    c = rc._CACHE["nba"]["cohorts"]["Guard"]["markets"]["kills|full_game"]
    c["players"] = 1
    assert rc.enrich(d) is d
    c.update(players=4, avg=float("nan"))
    assert rc.enrich(d) is d
    c["avg"] = 5
    d.pop("history")
    assert "player_avg" not in rc.enrich(d)["role_context"]
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "0")
    assert rc.enrich(d) is d


def test_tennis_format_and_surface():
    d = card("tennis")
    tab = rc._CACHE["tennis"]["competitions"]["league"]
    hard = deepcopy(tab["contexts"]["bo3"])
    hard["cohorts"]["Guard"]["label"] = "WTA · BO3 · HARD"
    tab["contexts"]["bo3|hard"] = hard
    d["context"] = dict(rows=[dict(group="Match", label="Surface", value="Hard")])
    assert rc.enrich(d)["role_context"]["label"] == "WTA · BO3 · HARD"
    d["record"]["event"]["best_of"] = 5
    assert rc.enrich(d) is d


def test_cs2_role_and_id():
    d = card("cs2")
    d["record"]["player"].update(role="IGL · Support")
    assert rc.enrich(d)["role_context"]["label"] == "IGL"
    d["record"]["player"]["role"] = "AWPer"
    assert rc.enrich(d) is d
    d = card("dota")
    del d["record"]["player"]["source_id"]
    assert rc.enrich(d) is d

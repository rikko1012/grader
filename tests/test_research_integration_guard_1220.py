"""Offline contracts for the A2 research integration. No live providers or account storage."""
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import research_api as api
import research_cache as cache
import research_cs2 as cs
import research_lol as lol
from research_capacity import archive_slot


@pytest.fixture(autouse=True)
def reset_cache():
    cache.clear()
    yield
    cache.clear()


def test_busy_directory_keeps_the_previous_league_and_retries_soon(monkeypatch):
    old = {"defense": {"teams": {"test": {}}}}
    memo = dict(running=True, doc=old, at=5, tried=time.time())
    monkeypatch.setattr(cs, "_LEAGUE", memo)
    monkeypatch.setattr(cs, "LEAGUE_LOADER", lambda *a: pytest.fail("archive lock bypassed"))
    with archive_slot() as acquired:
        assert acquired
        cs._league_refresh()
    assert memo["doc"] is old and not memo["running"]
    assert 55 <= memo["tried"] + cs.LEAGUE_RETRY - time.time() <= 61


def test_held_only_for_background_read_and_released_on_error(monkeypatch):
    state = dict(running=True, doc=None, at=0, tried=time.time())
    monkeypatch.setattr(cs, "_LEAGUE", state)
    def loader(*args):
        with archive_slot() as second:
            state["shared"] = not second
        raise RuntimeError("test failure")
    monkeypatch.setattr(cs, "LEAGUE_LOADER", loader)
    cs._league_refresh()
    assert state.get("shared") and not state["running"]
    with archive_slot() as acquired:
        assert acquired


def test_archive_refresh_yields_under_pool_pressure(monkeypatch):
    state = dict(running=True, doc={"last": 1}, at=1, tried=time.time())
    monkeypatch.setattr(cs, "_LEAGUE", state)
    monkeypatch.setattr(cs, "LEAGUE_LOADER", None)
    pool = SimpleNamespace(stats=lambda: {"max": 8, "open": 7, "idle": 1})
    monkeypatch.setitem(sys.modules, "hltv", SimpleNamespace(_CONNS=pool, dsn=lambda: "fixture"))
    monkeypatch.setattr(cs, "_load_league", lambda *_: pytest.fail("pool is already busy"))
    cs._league_refresh()
    assert state["doc"] == {"last": 1} and not state["running"]
    assert 55 <= state["tried"] + cs.LEAGUE_RETRY - time.time() <= 61


def test_bounded_waits():
    def shared(key, compute, *, ttl, wait):
        assert 0 < wait <= 1.25
        return 200, b"{}"
    h = SimpleNamespace(send=lambda code, data, **kw: code)
    assert api._send(h, SimpleNamespace(shared=shared), "test", lambda: None, 60) == 200
    assert 0 < cache.WAIT <= 1.25 and 0 < cs.SLOT_WAIT <= .25


def test_price_and_slate_changes_invalidate_the_cache_and_expired_responses():
    keys = []
    def shared(key, compute, **kw):
        keys.append(key)
        return 200, b"{}"
    h, srv = SimpleNamespace(send=lambda code, data, **kw: code), SimpleNamespace(shared=shared)
    price = {"p_team": .53, "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    assert api._send(h, srv, ("a",), None, 60, price) == 200
    assert api._send(h, srv, ("a",), None, 60, dict(price, p_team=.54)) == 200
    assert len(set(keys)) == 2
    assert api._send(h, srv, ("a",), None, 60, dict(price, expires_at="2020-01-01T00:00:00Z")) == 503
    obj = dict(player_id=6, match_id="hltv-1", opponent="North", scope="1", start="2026-01-01T17:00:00Z")
    for edit in (dict(player_id=7), dict(match_id="hltv-2"), dict(settle_slug="hltv-3"), dict(match_slug="hltv-4"),
                 dict(opponent="East"), dict(scope="12"), dict(start="later")):
        assert api._cs2_identity(obj) != api._cs2_identity(dict(obj, **edit))


def test_maps_need_exact_positions():
    maps = [[1, "dust2", 20], [1, "nuke", 30], [2, "inferno", 14]]
    assert cs.scope_value(maps, "kills", "12") is None
    assert cs.scope_value(maps[1:], "kills", "12") == 44


def test_lol_prevents_missing_first_duplicate_and_text_bo5():
    rows = [{"n": n, "kills": 1} for n in (1, 1, 2, 3)]
    assert lol.scope_value(rows[:2], "kills", "12") is None
    assert lol.scope_value(rows[2:], "kills", "123", 3, 3) is None
    assert lol.scope_value(rows[1:3], "kills", "123", 3, "5") is None
    assert lol.scope_value(rows[1:3], "kills", "123", 3, 3) == 2


def test_opp_sample_rejects_duplicate_or_incomplete_maps(monkeypatch):
    date = "2025-12-12"
    def row(mid, n, map_, a, b):
        return (mid, date, n, map_, 7, "One", 19, "Blue", 14, 11, 8, 6, a, b, 2, 0)
    data = [row(1, 1, "Dust2", 13, 11), row(1, 2, "Mirage", 13, 10),
            row(2, 1, "Dust2", 13, 11), row(2, 2, "Mirage", 11, 8),
            row(3, 1, "Dust2", 13, 11), row(3, 1, "Nuke", 13, 9), row(3, 2, "Mirage", 13, 7)]
    monkeypatch.setattr(cs, "OPP_LOADER", lambda *_: (101, data))
    entries = cs.opponent_rows("Red")["series"]
    assert [r["id"] for r in entries if cs.scope_value(r["maps"], "kills", "12") is not None] == [1]
    sql = "".join(cs._OPP_SQL.lower().split())
    assert "mo.source='hltv'" in sql and "mo.forfeited_maps=0" in sql and "status='done'" in sql


def test_fresh_cs2_price_needs_both_sides_and_active_event(monkeypatch):
    now = datetime.now(timezone.utc)
    def ts(n):
        return (now + timedelta(seconds=n)).isoformat()
    monkeypatch.setitem(sys.modules, "workspace_api", SimpleNamespace(event_id=lambda x: ("id", None)))
    item = dict(source="exchange", prices=[.57, .46], teams=["Red", "Blue"], seen_at=ts(-5), expires_at=ts(50), kind="chance")
    monkeypatch.setattr(api, "_odds_doc", lambda s: {"events": {"id": item}})
    x = dict(team="Red", opponent="Blue", start=ts(60))
    assert api._cs2_tonight(None, x)["p_team"] > .5
    assert not api._cs2_tonight(None, dict(x, opponent="Wrong"))
    assert not api._cs2_tonight(None, dict(x, lock_at=ts(-2)))
    for change in (dict(expires_at=ts(-1)), dict(seen_at=ts(5)), dict(source=""), dict(kind="unverified")):
        before = item.copy()
        item.update(change)
        assert not api._cs2_tonight(None, x)
        item.update(before)


def test_cs2_similar_joins_only_verified_calls(monkeypatch):
    import research_focus as focus
    monkeypatch.setattr(api, "datetime", SimpleNamespace(now=lambda tz: datetime(2026,12,20,tzinfo=tz)))
    monkeypatch.setitem(sys.modules, "workspace_api", SimpleNamespace(_nick=lambda x: x["player"]))
    monkeypatch.setitem(sys.modules, "cs2_roles", SimpleNamespace(card_role=lambda *a, **k: None))
    monkeypatch.setattr(api, "_cs2_tonight", lambda *a: None)
    monkeypatch.setattr(api, "_cs2_base", lambda *a: {})
    monkeypatch.setattr(cs, "league", lambda: {})
    monkeypatch.setattr(cs, "prices", lambda: {})
    past = {"id": 5001, "player_id": 17, "player": "A", "team": "Blue", "date": "2026-12-10",
            "maps": [[1, "dust2", 18], [2, "inferno", 12]], "won": 2, "lost": 0}
    monkeypatch.setattr(cs, "opponent_rows", lambda *a: {"series": [past]})
    good = {"id": 1, "match_slug": "hltv-5001", "player_id": 17, "player": "A", "team": "Blue", "opponent": "Red",
            "match_start": "2026-12-10T14:00:00Z", "logged_at": "2026-12-10T12:00:00Z", "line_type": "standard",
            "test": 2, "on_board": 1, "result": json.dumps(dict(source="hltv", identity="hltv id", hltv_match=5001,
                                                             maps_used=[1,2], per_map=[[18,7],[12,4]])),
            "line": 28.5, "lambda": 29., "actual": 30., "book": "underdog", "status": "settled", "prop": "kills", "scope": "12"}
    picks = [dict(good, player_id=7, line=40), dict(good, actual=20, line=41), dict(good, logged_at="2026-12-10T15:00:00Z", line=42),
             dict(good, test=0, on_board=0, line=43), dict(good, result=None, line=44)]
    monkeypatch.setattr(cs, "PICKS_LOADER", lambda keys: picks)
    monkeypatch.setattr(focus, "_picks", lambda keys, **kwargs: picks)
    x = {"prop": "kills", "scope": "12", "team": "Blue", "opponent": "Red", "player": "B", "line": 19.5}
    assert api._cs2_tab(None, x, "similar")["rows"][0]["line"] is None
    picks.append(good)
    row = api._cs2_tab(None, x, "similar")["rows"][0]
    assert (row["line"], row["book"], row["at"]) == (28.5, "underdog", good["logged_at"])


def test_lol_current_teams_override_former_affiliations(monkeypatch):
    item = dict(team1="t1", team2="t2", team1_name="North", team2_name="South")
    monkeypatch.setattr(cache, "fetch", lambda *a: item)
    fixture = {"sid": "s1", "team": "South", "member": {"opponent": "North"}}
    base = {"series": [{"team_id": "t1"}]}
    assert lol.tonight_teams(None, fixture, base) == ("t2", "t1")
    assert lol.tonight_teams(None, dict(fixture, team="Else"), base) == (None, None)
    assert lol.tonight_teams(None, dict(fixture, member={"opponent": "Other"}), base) == (None, None)


def test_lol_no_future_calls_and_no_uncited_price_or_crossed_team():
    def row(start, at, line, p=.55, tid="t1"):
        return ("s1", tid, "p", "kills", "Maps 1-2", line, "standard", 11., start, at, p, None, "underdog", "2026-12-01T11:00:00Z")
    start = "2026-12-01T12:00:00Z"
    at = "2026-12-01T10:30:00Z"
    rows = [row(start, at, 10.5), row(start, "2026-12-01T09:00:00Z", 8.5, .3),
            row(start, "2026-12-01T11:02:00Z", 14.5, .6), row(start, "2026-12-01T16:00:00Z", 16.5, .65),
            row(start, "bad", 20.5), row(start, "2026-12-01T10:45:00", 12.5)]
    today = date(2026, 12, 20)
    lg = lol.build_league([], rows, {}, today=today)
    assert lg["win_ps"] == {"s1": {"t1": .55}}
    opponent = {"id": "s1", "date": "2026-12-01", "player": "One", "player_id": "p", "team_id": "t1",
                "games": [{"n": 1, "kills": 7}, {"n": 2, "kills": 5}], "won": 2, "lost": 0, "bo": 3}
    x = {"stat": "kills", "scope": "Maps 1-2"}
    sample = lol.similar(x, [opponent], lg, lg["win_ps"])["rows"][0]
    assert (sample["line"], sample["book"], sample["at"], sample["value"]) == (10.5, "underdog", at, 12)
    assert lol.similar(x, [dict(opponent, team_id="t2")], lg, lg["win_ps"])["rows"][0]["line"] is None
    assert not lol.build_league([], [row(start, at, 10.5, .99), row(start, at, 12.5, .13)], {}, today=today)["win_ps"]


def test_lol_unverified_legacy_forecasts_excluded():
    row = ("s1", "t1", "p", "kills", "Maps 1-2", 10.5, "standard", 11.,
           "2025-01-01T12:00:00Z", "2025-01-01T13:00:00Z", .7, None)
    lg = lol.build_league([], [row], {})
    assert not lg["win_ps"] and not lg["forecasts"]


def test_lol_ignores_poststart_prices_and_former_team(monkeypatch):
    x = dict(team="North", at="2025-01-01T12:00:00Z", start="2025-01-01T13:00:00Z",
             member={"team_win": {"market": {"p": .53, "found": True}}})
    assert lol.tonight_of(x)[0] == .53
    assert lol.tonight_of(dict(x, at=x["start"]))[0] is None
    assert lol.tonight_of(dict(x, member={"team_win": {"market": {"p": .53}}}))[0] is None
    monkeypatch.setattr(lol, "series_rows", lambda *_: [{"team": "North"}, {"team": "Former"}])
    monkeypatch.setattr(lol.rc, "odds_record", lambda rows, p: rows)
    assert lol.matchup(x, {}, .53, None, {})["record_at_odds"] == [{"team": "North"}]


def test_lol_wire_hides_worker_ids_and_keeps_book_reference():
    doc = {"sport": "lol", "team_id": "lol:team:private", "teams": [{"team_id": "lol:team:other"}],
           "series": [{"id": "lol:series:internal", "opp_id": "lol:team:other"}],
           "softest_tonight": [{"id": "book-ref", "book": "underdog"}]}
    wire = api._bytes(doc)
    assert b"lol:" not in wire and b"book-ref" in wire
    assert doc["series"][0]["id"] == "lol:series:internal"

"""tm-1 /api/upgrade/player-series (two_map_history.py) on the real Handler, fixture data only.

- v3 + SCOUT_TWO_MAP_HISTORY only: either off = the unknown-route answer, byte for byte; flag off, the player-maps answer carries no
  tmh field (the card then makes no request); flag on, player-maps says tmh = 1;
- members only; the player is the board row's own (never the request's);
- HLTV down = 503, never data;
- 700 concurrent members on one player = one HLTV read and one identical answer; 700 members over 7 board rows of one player = one
  read (the cache is per player, not per row or per map pair)."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import hltv
import hltv_maps
import two_map_history as T
from tests import hltv_maps_fixture as HF
from tests.test_two_map_history import REAL
from tests.test_ui_v3_two_map_history_browser import loader as _loader   # rows dated relative to today (never ages out)
from tests.test_v3_player_maps import _get, _cs2_row
from tests.test_upgrade_browser import env  # noqa: F401


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(hltv, "_CACHE", {})
    monkeypatch.setattr(hltv, "_META", {})
    monkeypatch.setattr(hltv, "_FLIGHTS", {})
    import hltv_store
    monkeypatch.setattr(hltv_store, "save", lambda *a, **k: None)
    monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    monkeypatch.setattr(hltv_maps, "LOADER", HF.loader)
    monkeypatch.setattr(T, "LOADER", _loader)


@pytest.mark.parametrize("v3,flag", [("0", "1"), ("1", "0"), ("1", None)])
def test_off_is_the_unknown_route_answer_byte_for_byte(env, monkeypatch, v3, flag):
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    if flag is None:
        monkeypatch.delenv("SCOUT_TWO_MAP_HISTORY", raising=False)
    else:
        monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", flag)
    book, rid = _cs2_row(env)
    a = _get(env, f"/api/upgrade/player-series?sport=cs2&book={book}&id={rid}")
    b = _get(env, f"/api/upgrade/no-such-route?sport=cs2&book={book}&id={rid}")
    assert a == b and a[0] == 404


def test_player_maps_carries_tmh_only_when_the_flag_is_on(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/player-maps?sport=cs2&book={book}&id={rid}"
    monkeypatch.delenv("SCOUT_TWO_MAP_HISTORY", raising=False)
    st, off = _get(env, path)
    assert st == 200 and "tmh" not in json.loads(off)
    import server
    server._RESULTS.clear()                                         # the 120 s shared answer of the first call
    monkeypatch.setattr(hltv, "_CACHE", {})
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    st, on = _get(env, path)
    doc = json.loads(on)
    assert st == 200 and doc["tmh"] == 1
    doc.pop("tmh")
    assert doc == json.loads(off)                                   # nothing else in the answer moves


def test_on_members_only_board_row_player(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    seen = []

    def loader(nick, team, since):
        seen.append((nick, team))
        return _loader(nick, team, since)
    monkeypatch.setattr(T, "LOADER", loader)
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/player-series?sport=cs2&book={book}&id={rid}&nick=s1mple&team=NAVI"
    st, _ = _get(env, path, cookie=False)
    assert st in (401, 404) and not seen
    st, body = _get(env, path)
    assert st == 200, body
    doc = json.loads(body)
    assert seen and seen[0][0] == "vargo" and "s1mple" not in json.dumps(seen)
    assert doc["state"] == "ok" and doc["source"] == "HLTV" and doc["series"] and doc["months"] == 12
    base = {"id", "date", "opp", "won", "lost", "result", "maps"}
    assert all(set(s) == base or set(s) == base | {"ff"} for s in doc["series"])      # r5: "ff" = the named forfeited maps
    assert any(s.get("ff") for s in doc["series"]) and doc["v"] == 2 and "excluded" in doc
    assert _get(env, f"/api/upgrade/player-series?sport=cs2&book={book}&id=pp:nope")[0] == 404
    assert _get(env, f"/api/upgrade/player-series?sport=lol&book={book}&id={rid}")[0] == 404


def test_hltv_down_is_503_never_data(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")

    def down(*a):
        raise TimeoutError("timed out")
    monkeypatch.setattr(T, "LOADER", down)
    book, rid = _cs2_row(env)
    st, body = _get(env, f"/api/upgrade/player-series?sport=cs2&book={book}&id={rid}")
    assert st == 503 and b"hltv_unavailable" in body


def test_700_concurrent_members_one_read(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    calls = []

    def loader(nick, team, since):
        calls.append(1)
        time.sleep(0.4)
        return _loader(nick, team, since)
    monkeypatch.setattr(T, "LOADER", loader)
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/player-series?sport=cs2&book={book}&id={rid}"
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda _: _get(env, path), range(700)))
    took = time.time() - t0
    bad = [s for s, _ in res if s != 200]
    assert not bad, bad[:5]
    assert len(calls) == 1, len(calls)
    assert len({b for _, b in res}) == 1
    print(f"700 members: {took:.2f}s, answer {len(res[0][1])} bytes")


def test_700_members_over_every_row_of_one_player_one_read(env, monkeypatch):
    """vargo has several board rows (standard / goblin / demon): the HLTV read is per player, never per row or per pair"""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    calls = []

    def loader(nick, team, since):
        calls.append(nick)
        time.sleep(0.2)
        return _loader(nick, team, since)
    monkeypatch.setattr(T, "LOADER", loader)
    rows = [r for r in env.rows if (r.get("nick") or r.get("player")) == "vargo"]
    assert len(rows) >= 2
    paths = [f"/api/upgrade/player-series?sport=cs2&book={r.get('book') or r.get('platform') or 'prizepicks'}&id={r['id']}" for r in rows]
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    assert all(s == 200 for s, _ in res)
    assert calls == ["vargo"], calls

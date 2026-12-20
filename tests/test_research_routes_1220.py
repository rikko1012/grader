"""research-1220 routes on the real member server (tests/test_upgrade_browser env fixture, which needs playwright: CI runs this
file where playwright is installed; the pure tests live in test_research_cs2_1220.py / test_research_lol_1220.py /
test_research_dota_1220.py and need nothing extra).

- flag off = the unknown-route answer byte for byte; members only; the board row's own player; every tab answers;
- HLTV down = 503, never data; /line bytes unchanged by the flag;
- the split chance reads the grade's distribution where workspace_books does (srv.BOARD) and a role-held line shows none;
- 700 concurrent members = one HLTV read (CS2) / one lol.db read (LoL)."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

import research_cache
import research_cs2 as R
import research_lol as L
from tests.test_research_cs2_1220 import AS_OF, FX, _x
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_v3_player_maps import _get, _cs2_row

# ---------------------------------------------------------------------------------------------------------- routes (real Handler)

def _shift(rows, idx, days):
    out = []
    for r in rows:
        r = list(r)
        r[idx] = (date.fromisoformat(str(r[idx])[:10]) + timedelta(days=days)).isoformat()
        out.append(r)
    return out


DELTA = (date.today() - timedelta(days=2) - AS_OF).days


def _loader(nick, team, since):
    return FX["pid"], _shift(FX["rows"], 1, DELTA), FX["mates"], _shift(FX["ranks"], 1, DELTA)


@pytest.fixture
def routes(monkeypatch, tmp_path):
    research_cache.clear()
    R.league_reset()
    monkeypatch.setattr(R, "LOADER", _loader)
    monkeypatch.setattr(R, "LEAGUE_LOADER", lambda a, b: (FX["league"]["def"], _shift(FX["league"]["events"], 1, DELTA),
                                                          _shift(FX["league"]["ranks"], 1, DELTA)))
    monkeypatch.setattr(R, "OPP_LOADER", lambda o, s: (FX["opp"]["id"], _shift(FX["opp"]["rows"], 1, DELTA)))
    monkeypatch.setattr(R, "PRICES_LOADER", lambda: [])
    monkeypatch.setattr(R, "PICKS_LOADER", lambda slugs: [])
    monkeypatch.setattr(R, "_league_path", lambda: str(tmp_path / "league" / "league.json"))
    monkeypatch.setattr(R, "FORM_LOADER", lambda team: {"team_id": 1, "series": [], "roster": [], "lineup": []})
    yield
    research_cache.clear()
    R.league_reset()




def _graded(env, monkeypatch=None):
    """Board rows carry model_outcomes / p / side; the distribution itself lives only in srv.BOARD (server.py board_payload
    copies no "dist"), exactly where workspace_books reads it."""
    import server
    book, rid = _cs2_row(env)
    row = next(r for r in env.rows if r["id"] == rid)
    x = _x(line=row["line"], lam=40.2)
    row.update(model_outcomes=x["model_outcomes"], p=x["p"], side=x["side"])
    row.pop("dist", None)
    row.pop("perf_on", None)
    if monkeypatch is not None:
        monkeypatch.setitem(server.BOARD, rid, dict(server.BOARD.get(rid) or {}, dist=x["dist"], perf_on=True))
    else:
        server.BOARD[rid] = dict(server.BOARD.get(rid) or {}, dist=x["dist"], perf_on=True)
    return book, rid


TABS = ("gamelog", "role", "defense", "form", "similar", "odds", "matchup", "maps")


def test_flag_off_is_the_unknown_route_byte_for_byte(env, routes, monkeypatch):
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    book, rid = _graded(env, monkeypatch)
    b = _get(env, f"/api/upgrade/no-such-route?sport=cs2&book={book}&id={rid}")
    for path in ("research", "research-split", "defense-rankings"):
        assert _get(env, f"/api/upgrade/{path}?sport=cs2&book={book}&id={rid}&tab=gamelog") == b


def test_routes_members_only_board_row_and_every_tab(env, routes, monkeypatch):
    monkeypatch.delenv("RESEARCH_TABS_1220", raising=False)
    seen = []

    def loader(nick, team, since):
        seen.append(nick)
        return _loader(nick, team, since)
    monkeypatch.setattr(R, "LOADER", loader)
    book, rid = _graded(env, monkeypatch)
    R.league(block=True)
    path = f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=gamelog&nick=s1mple"
    assert _get(env, path, cookie=False)[0] in (401, 404) and not seen
    st, body = _get(env, path)
    assert st == 200, body
    assert seen == ["vargo"]
    for tab in TABS:
        st, body = _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab={tab}")
        assert st == 200, (tab, body[:300])
        assert "hit rate" not in body.decode().lower()
    assert _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id=pp:nope&tab=role")[0] == 404
    assert _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=nope")[0] == 404
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}")
    sp = json.loads(body)
    assert st == 200 and sp["split_chance"]["available"] and sp["split_chance"]["p_side"] == sp["split_chance"]["official"]["p_side"]
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}&env=lan&last=10")
    assert st == 200 and json.loads(body)["n"] <= 10
    st, body = _get(env, "/api/upgrade/defense-rankings?sport=cs2&stat=kills")
    dr = json.loads(body)
    assert st == 200 and dr["teams"] and "softest_tonight" in dr
    assert _get(env, "/api/upgrade/defense-rankings?sport=cs2&stat=evil")[0] == 404


def test_hltv_down_is_503_never_data(env, routes, monkeypatch):
    def down(*a):
        raise TimeoutError("timed out")
    monkeypatch.setattr(R, "LOADER", down)
    book, rid = _graded(env, monkeypatch)
    st, body = _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=gamelog")
    assert st == 503 and b"research_unavailable" in body


def test_line_doc_bytes_unchanged_by_the_flag(env, routes, monkeypatch):
    import server
    book, rid = _graded(env, monkeypatch)
    path = f"/api/upgrade/line?sport=cs2&book={book}&id={rid}"
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    off = _get(env, path)
    server._RESULTS.clear()
    monkeypatch.setenv("RESEARCH_TABS_1220", "1")
    on = _get(env, path)
    assert off[0] == on[0] == 200 and json.loads(off[1]) == json.loads(on[1])


def test_700_concurrent_members_one_read(env, routes, monkeypatch):
    calls = []

    def loader(nick, team, since):
        calls.append(1)
        time.sleep(0.4)
        return _loader(nick, team, since)
    monkeypatch.setattr(R, "LOADER", loader)
    book, rid = _graded(env, monkeypatch)
    paths = [f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab={t}" for t in ("gamelog", "role", "odds", "matchup")]
    # (the split route is rate-limited per member - SPLIT_PER_MIN - and this test's 700 requests share one member cookie)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    took = time.time() - t0
    bad = [s for s, _ in res if s != 200]
    assert len(bad) <= 0, bad[:5]
    assert len(calls) == 1, len(calls)
    print(f"700 members over 4 research tabs: {took:.2f}s, one HLTV read")


def test_split_chance_reads_the_board_grade_and_honours_the_role_hold(env, routes, monkeypatch):
    import server
    book, rid = _graded(env, monkeypatch)
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}")
    assert st == 200 and json.loads(body)["split_chance"]["available"] is True
    monkeypatch.setitem(server.BOARD, rid, {k: v for k, v in server.BOARD[rid].items() if k != "dist"})
    research_cache.clear()
    server._RESULTS.clear()
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}&last=all")
    assert st == 200 and json.loads(body)["split_chance"]["available"] is False
    import research_api
    import workspace_api as wa
    x = dict(next(r for r in env.rows if r["id"] == rid), prop="hs", awp_src=wa.ROLE_CHANGE_SHORT + " (test)")
    assert research_api._cs2_graded(server, x)["dist"] is None


# ---------------------------------------------------------------------------------------------------------- LoL routes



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


def test_no_board_read_is_503_never_not_found(env, routes, monkeypatch):
    """Review finding 11: a board snapshot that could not be read answered 404; it is a retry (503 + Retry-After)."""
    import workspace_api as wa
    book, rid = _graded(env, monkeypatch)
    R.league(block=True)                               # the league is ready: only the board read is missing
    monkeypatch.setattr(wa, "snapshot", lambda srv: None)
    for path in (f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=gamelog",
                 f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}",
                 "/api/upgrade/defense-rankings?sport=cs2&stat=kills"):
        st, body = _get(env, path)
        assert st == 503 and b"research_unavailable" in body, (path, st, body[:200])


def test_a_regrade_at_the_same_line_is_a_new_answer(env, routes, monkeypatch):
    """Review finding 10: the split key carries the grade's identity, so a regrade never serves the old distribution."""
    import server
    book, rid = _graded(env, monkeypatch)
    path = f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}"
    first = json.loads(_get(env, path)[1])["split_chance"]
    x2 = _x(line=first["line"], lam=44.0)
    monkeypatch.setitem(server.BOARD, rid, dict(server.BOARD[rid], dist=x2["dist"], graded_at="2026-12-20T12:00:00+00:00"))
    row = next(r for r in env.rows if r["id"] == rid)
    row.update(model_outcomes=x2["model_outcomes"], p=x2["p"], side=x2["side"])
    second = json.loads(_get(env, path)[1])["split_chance"]
    assert first["available"] and second.get("projection") != first["projection"]      # never the old answer

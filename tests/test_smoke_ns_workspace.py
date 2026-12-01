"""The owner's live smoke-test namespace (smoke_ns, 2026-12-01) over real HTTP with server.Handler on the workspace fixture:
X-Load-Test (admin token) + X-Test-Member keeps member state, receipts and slips in <data>/test_ns/, appends nothing to the
production logs, never shares a logged build with members, and POST /admin/test_ns/purge removes it all. A plain load test, a
forged X-Test-Member and every member request are unchanged. Fixture board, feeds and pick log only."""
import hashlib
import http.client
import json
import sqlite3
import time
from urllib.parse import urlencode

import pytest

import autobuild_log
import picklog
import server
import smoke_ns
import workspace_api
import workspace_ev_log
from tests.test_workspace_api import ADMIN, API, call, env, fresh, get, idem, pair, post, records  # noqa: F401  (env is the fixture)
from tests.workspace_fixture import leg_of

SMOKE = {"X-Load-Test": ADMIN, "X-Test-Member": "smoke1"}


def raw(fx, method, path, body=None, headers=None, user=None):
    """(status, headers, doc) - the header is what the smoke script checks before it writes anything."""
    c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=30)
    h = dict(headers or {})
    if user:
        h["Cookie"] = f"{server.whop_auth.COOKIE}=good-{user}"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    hdr = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    try:
        doc = json.loads(data) if data else None
    except ValueError:
        doc = data
    return r.status, hdr, doc


def sget(fx, name, **kw):
    return get(fx, name, user=None, headers=dict(SMOKE, **kw.pop("headers", {})), **kw)


def spost(fx, name, body, **kw):
    return post(fx, name, body, user=None, headers=dict(SMOKE, **kw.pop("headers", {})), **kw)


def purge(fx, token=ADMIN):
    return raw(fx, "POST", "/admin/test_ns/purge", headers={"X-Admin-Token": token} if token else {})


def prod_rows(tmp):
    """Row counts of the members' workspace.db (absent = nothing written)."""
    p = tmp / "workspace.db"
    if not p.exists():
        return {}
    con = sqlite3.connect(p)
    try:
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("member_state", "member_rev", "slips", "receipts")}
    finally:
        con.close()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


@pytest.fixture
def tmp(env, tmp_path):
    return tmp_path


# ---------------------------------------------------------------- who is in the namespace
def test_header_only_for_admin_load_test_with_a_test_member(env):
    st, h, _ = raw(env, "GET", API + "state", headers=SMOKE)
    assert st == 200 and h.get("x-test-namespace") == "1"
    for hdr, user in (({"X-Load-Test": ADMIN}, None),                              # the 700 load tests: unchanged
                      ({"X-Test-Member": "smoke1"}, "u1"),                          # a member forging the member header
                      ({"X-Load-Test": "x" * 40, "X-Test-Member": "smoke1"}, "u1"),  # a wrong token
                      ({"X-Load-Test": ADMIN, "X-Test-Member": "!!!"}, None)):       # nothing left after cleaning
        st, h, _ = raw(env, "GET", API + "state", headers=hdr, user=user)
        assert st == 200 and "x-test-namespace" not in h, hdr
    st, h, _ = raw(env, "GET", API + "state", headers={"X-Load-Test": "x" * 40, "X-Test-Member": "smoke1"})
    assert st in (401, 404) and "x-test-namespace" not in h                      # a wrong token is not a member at all
    assert not smoke_ns.active()                                                  # the request's namespace never leaks to this thread


def test_forged_member_header_writes_to_the_members_store(env, tmp):
    assert post(env, "state", {"rev": 0, "prefs": {"a": 1}}, headers={"X-Test-Member": "smoke1"})[0] == 200
    assert prod_rows(tmp)["member_state"] == 1 and not (tmp / smoke_ns.DIR).exists()


# ---------------------------------------------------------------- saved slip: save / restore / purge
def test_saved_slip_lives_in_the_test_store_and_purge_removes_it(env, tmp):
    studio = {"version": 1, "built_at": "2026-12-01T10:00:00+00:00", "slips": [{"legs": [{"id": "a", "start_utc": "2026-12-01T12:00:00Z"},
                                                                                       {"id": "b", "start_utc": "2026-12-01T12:00:00Z"}]}]}
    assert post(env, "state", {"rev": 0, "prefs": {"sort": "chance"}})[0] == 200      # a real member's saved state
    real = prod_rows(tmp)
    st, d = sget(env, "state")
    assert st == 200 and d["rev"] == 0
    assert spost(env, "state", {"rev": 0, "studio": studio})[0] == 200
    st, d = sget(env, "state")
    assert st == 200 and d["rev"] == 1 and d["studio"] == studio                      # restored on reload
    assert prod_rows(tmp) == real                                                     # nothing in the members' file
    assert get(env, "state")[1]["studio"] is None                                     # the member never sees it
    st, _, p = purge(env)
    assert st == 200 and p["ok"] and p["before"]["workspace"]["rows"]["member_state"] == 1
    assert p["after"]["workspace"]["files"] == [] and "workspace/workspace.db" in p["removed"]
    st, _, p2 = purge(env)                                                            # a second purge finds nothing
    assert st == 200 and p2["ok"] and p2["removed"] == [] and p2["before"]["workspace"] == p2["after"]["workspace"]
    st, d = sget(env, "state")
    assert st == 200 and d["rev"] == 0 and d["studio"] is None                        # no cached copy outlives the purge
    assert get(env, "state")[1]["prefs"] == {"sort": "chance"} and prod_rows(tmp) == real


def test_purge_is_admin_header_only(env):
    assert purge(env, token=None)[0] == 403
    assert purge(env, token="y" * 40)[0] == 403
    assert raw(env, "POST", "/admin/test_ns/purge", headers={"X-Load-Test": ADMIN, "X-Test-Member": "smoke1"})[0] == 403
    st, _, d = raw(env, "GET", "/admin/test_ns.json", headers={"X-Admin-Token": ADMIN})
    assert st == 200 and d["header"] == smoke_ns.HEADER and d["workspace"]["files"] == []
    assert raw(env, "GET", "/admin/test_ns.json", headers=SMOKE)[0] != 200


def test_session_cookie_plus_test_headers_never_writes_under_the_member(env, tmp):
    assert raw(env, "POST", API + "state", {"rev": 0, "prefs": {"x": 1}}, headers=SMOKE, user="u1")[0] == 200
    assert prod_rows(tmp).get("member_state", 0) == 0 and get(env, "state")[1]["prefs"] is None


# ---------------------------------------------------------------- My Picks: track / moved line / view
def test_track_and_my_picks_stay_in_the_test_store(env, tmp):
    before_picks = sqlite3.connect(picklog.DB).execute("SELECT COUNT(*), SUM(id) FROM picks").fetchone()
    legs = pair(env)
    st, d = spost(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs})
    assert st == 200 and d["ok"] and len(d["receipts"]) == 2
    st, m = sget(env, "mine")
    assert st == 200 and m["record"]["pending"] == 2 and {r["status"] for r in m["receipts"]} == {"pending"}
    assert prod_rows(tmp).get("receipts", 0) == 0 and get(env, "mine")[1]["record"]["picks"] == 0
    assert prod_rows(tmp).get("slips", 0) == 0                                        # the public record reads this file only
    con = sqlite3.connect(workspace_api.test_store_path())
    assert con.execute("SELECT COUNT(*), MIN(scratch) FROM receipts").fetchone() == (2, 1)
    con.close()
    assert sqlite3.connect(picklog.DB).execute("SELECT COUNT(*), SUM(id) FROM picks").fetchone() == before_picks
    # a real member's receipts survive the purge
    assert post(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs})[0] == 200
    st, _, p = purge(env)
    assert st == 200 and p["ok"] and p["before"]["workspace"]["rows"]["receipts"] == 2
    assert prod_rows(tmp)["receipts"] == 2 and get(env, "mine")[1]["record"]["picks"] == 2
    st, m = sget(env, "mine")
    assert st == 200 and m["receipts"] == [] and m["record"]["picks"] == 0


def test_a_moved_line_is_refused_with_409_and_writes_nothing(env, tmp):
    r = records(env)
    legs = [leg_of(r[("vargo", "underdog")]), leg_of(r[("orlo", "underdog")])]
    legs[0] = dict(legs[0], line=legs[0]["line"] + 5)
    st, d = spost(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs})
    assert st == 409 and d["error"] == "refused" and "moved" in [p["code"] for p in d["legs"][legs[0]["id"]]["problems"]]
    assert sget(env, "mine")[1]["receipts"] == [] and prod_rows(tmp).get("receipts", 0) == 0


# ---------------------------------------------------------------- Auto-build: never logged, never the members' cached build
def test_autobuild_in_the_namespace_never_logs_and_never_shares_the_members_build(env, tmp, monkeypatch):
    from collections import OrderedDict
    monkeypatch.setattr(autobuild_log, "_SEEN", OrderedDict())
    monkeypatch.setattr(autobuild_log, "_SEEDED", set())
    log = tmp / autobuild_log.NAME
    q = "generate?platform=prizepicks&type=power&slips=2&picks=2&sports=cs2"
    st, d = sget(env, q)
    assert st == 200 and d["slips"] and digest(log) is None                          # the test build appended nothing
    st, m = get(env, q)                                                               # the member right after: a build of its own, logged
    assert st == 200 and m["slips"] and log.exists()
    lines = log.read_text().splitlines()
    assert len(lines) == len(m["slips"])
    keys = [k for k in server._RESULTS if isinstance(k, tuple) and "ws_gen" in k]
    assert any(k[0] == "test_ns" for k in keys) and any(k[0] == "ws_gen" for k in keys)
    before = digest(log)
    st, d2 = sget(env, q + "&repeats=none")                                           # and the other way round
    assert st == 200 and digest(log) == before
    # no-repeat batches: a second batch leaving out the first batch's legs repeats none of them
    used = {f"{l['book']}|{l['row_id']}|{l['side']}" for s in d["slips"] for l in s["legs"]}
    st, d3 = sget(env, q + "&repeats=none&exclude=" + ",".join(sorted(used)))
    assert st == 200 and digest(log) == before
    again = {f"{l['book']}|{l['row_id']}|{l['side']}" for s in d3["slips"] for l in s["legs"]}
    assert not again & used and (d3["slips"] or d3["shortage"])


# ---------------------------------------------------------------- EV / arbitrage draft recheck: never logged
def test_market_draft_in_the_namespace_is_not_on_the_record(env, monkeypatch):
    from tests.test_price_slips import market
    import workspace_markets as wm
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    from collections import OrderedDict
    monkeypatch.setattr(workspace_ev_log, "_SEEN", OrderedDict())
    got, real = [], workspace_ev_log.record

    def rec(*a, **k):                                     # the real record (its own namespace check), counted
        n = real(*a, **k)
        got.append((a[0], n))
        return n
    monkeypatch.setattr(workspace_ev_log, "record", rec)
    d, r = market()
    r["sport"] = "cs2"
    d["sports"] = {"cs2": d["sports"]["nba"]}
    from workspace_books import _iso
    for l in r["legs"]:
        l["seen_at"] = _iso(time.time())
    monkeypatch.setattr(wm, "shared", lambda *a: (200, json.dumps(d).encode()))
    qs = lambda quote: "market-slips?" + urlencode(dict(mode="arb", leg=r["leg_id"], books="fanduel,betrivers", stake="100", quote=json.dumps(quote)))
    st, out = sget(env, qs([[l["book"], l["side"], l["odds"]] for l in r["legs"]]))
    assert st == 200 and len(out["slips"]) == 2 and got == [("arb", 0)]               # drafted, nothing queued
    st, out = sget(env, qs([["fanduel", "over", 2.2], ["betrivers", "under", 2.1]]))
    assert st == 409 and out["reason"] == "price_changed" and got == [("arb", 0)]
    st, out = get(env, qs([[l["book"], l["side"], l["odds"]] for l in r["legs"]]))
    assert st == 200 and got[-1][0] == "arb" and got[-1][1] >= 1                      # a member's draft still is
    workspace_ev_log.flush()                                                          # its row is written inside this test's data dir


def test_logged_builds_get_their_own_key_and_the_ev_log_queues_nothing(monkeypatch):
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    runs = []

    def compute(tag):
        return lambda: (runs.append(tag) or 200, json.dumps({"by": tag}).encode())
    for key in (("ws_market_sheet",), ("ws_gen", "x"), ("ws_ev_slips", "h", "o"), ("ws_pickem_ev", "p", 1)):
        runs.clear()
        with smoke_ns.scope("s1"):
            assert json.loads(server.shared(key, compute("test"))[1]) == {"by": "test"}
        assert json.loads(server.shared(key, compute("member"))[1]) == {"by": "member"}     # the member never rides the test build
        with smoke_ns.scope("s1"):
            assert json.loads(server.shared(key, compute("test2"))[1]) == {"by": "test"}    # nor the test the member's
        assert runs == ["test", "member"]
    runs.clear()
    with smoke_ns.scope("s1"):
        server.shared(("board", "x"), compute("test"))
    server.shared(("board", "x"), compute("member"))
    assert runs == ["test"]                                                           # every other shared build stays one for all
    with smoke_ns.scope("s1"):
        assert workspace_ev_log.record("price", [{"id": "a|b|over"}]) == 0
    assert not smoke_ns.active()


# ---------------------------------------------------------------- writes the namespace refuses outright
def test_alerts_genie_and_reviews_are_refused_in_the_namespace(env, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    for name in ("alert-delivery", "genie"):
        st, h, d = raw(env, "POST", API + name, {"enabled": False}, headers=SMOKE)
        assert st == 403 and d == {"error": "not in the test namespace"} and h.get("x-test-namespace") == "1", name
    import reviews
    assert reviews.handles_post("/api/reviews")
    st, _, d = raw(env, "POST", "/api/reviews", {"x": 1}, headers=SMOKE)
    assert st == 403 and d == {"error": "not in the test namespace"}


def test_copy_slip_is_checked_but_never_logged(env, monkeypatch):
    import slips
    calls = []
    monkeypatch.setattr(server, "slip_check", lambda d, link=False: {"ok": True, "legs": [], "problems": []})
    monkeypatch.setattr(slips, "log_loaded", lambda d: calls.append(d) or True)
    body = {"book": "underdog", "legs": [{"nick": "a"}, {"nick": "b"}]}
    st, h, d = raw(env, "POST", "/api/slip_log", body, headers=SMOKE)
    assert st == 200 and d["ok"] and d["logged"] is False and calls == [] and h.get("x-test-namespace") == "1"
    st, _, d = raw(env, "POST", "/api/slip_log", body, headers={"X-Load-Test": ADMIN})
    assert st == 200 and d["ok"] and len(calls) == 1                                  # a plain load test: as before

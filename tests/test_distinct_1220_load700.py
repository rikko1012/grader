"""distinct-1220: 700 members at once on the routes this track adds (pick-events, my-review, slip-explain). Every answer is 200
(a 503 + Retry-After is allowed on a cold wave and is retried once, as the page does); each member's receipts are read at most once
per revision; the second wave is served from memory with no receipt read; 700 members explaining the same slip cost one build.
Fixture board records only (no network, no production data)."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import distinct_api
import whop_auth
import workspace_api
from tests.test_distinct_1220 import NOW, iso, leg, rec, srv, wire  # noqa: F401

N = 700


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def seed_all(n, r):
    st = workspace_api.store()

    def op(con):
        for i in range(n):
            m = workspace_api.member_key(f"whop:m{i}")
            sid, rid = f"sl-{i}", f"rc-{i}"
            con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                        "VALUES(?,?,?,?,?,?,?,?,?,0)", (sid, m, iso(NOW - 600), "prizepicks", "power", '["cs2"]', 1, "r1", "null"))
            payload = {"player": r["player"]["name"], "stat_label": "Kills", "period_label": "Maps 1-2", "matchup": r["event"]["label"],
                       "scout_side": "under", "displayed_p": 0.6}
            con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                        "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                        "VALUES(?,?,?,0,?,'cs2','prizepicks',?,'r1','under',25.5,'standard',?,'f','ms',NULL,'mk1','ann','kills','12',?,'perf',0,?,NULL)",
                        (rid, m, sid, iso(NOW - 600), str(r["offer"]["offer_id"]), 20_000 + i, iso(NOW + 3600), json.dumps(payload)))
            # one started receipt of each kind the close reads (CS2 closing_lines, LoL and NBA line moves), same markets for all
            for k, sport in enumerate(("cs2", "lol", "nba")):
                con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                            "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                            "VALUES(?,?,?,?,?,?,'prizepicks',?,'r1','over',20.5,'standard',?,'f','ms',NULL,'mk0','ann','kills','12',?,'perf',0,?,?)",
                            (f"rs-{i}-{k}", m, sid, k + 1, iso(NOW - 9000), sport, f"old-{k}", 90_000 + i * 3 + k, iso(NOW - 3600),
                             json.dumps({"player": "Ann", "stat_label": "Kills", "period_label": "Maps 1-2", "scout_side": "over"}), f"sk-{sport}"))
            st._bump(con, m)
    st.submit(op, wait=120)


class Adapter:
    """An upstream hop for the close reads: every call waits 20 ms, as a short sports-API / lol.db read would."""

    def __init__(self, calls, lock):
        self.calls, self.lock = calls, lock

    def line_moves(self, srv, keys):
        time.sleep(0.02)
        with self.lock:
            self.calls[0] += 1
        return {(tuple(k[:2]) if len(k) == 3 else k): (20.5, 21.5) for k in keys}     # NBA / NFL keys carry the start; the answer does not


_CONNS = {}


def _conn(port, i, fresh=False):
    """One kept-alive connection per member for every wave (Windows runs out of client ports with 700 x 5 new connections)."""
    c = _CONNS.get(i)
    if c is None or fresh:
        if c is not None:
            c.close()
        c = _CONNS[i] = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    return c


def wave(port, path, body=None):
    def one(i):
        for attempt in range(3):
            c = _conn(port, i, fresh=attempt > 0)
            h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Origin": f"http://127.0.0.1:{port}"}
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
            try:
                c.request("POST" if body is not None else "GET", "/api/upgrade/" + path, body=data, headers=h)
                r = c.getresponse()
                raw = r.read()
            except (http.client.HTTPException, OSError):
                time.sleep(0.5)
                continue
            if r.status == 503 and attempt == 0:
                time.sleep(2)
                continue
            return i, r.status, json.loads(raw)
        return i, 0, None
    with ThreadPoolExecutor(N) as ex:
        return list(ex.map(one, range(N)))


def test_700_members_on_the_distinct_routes(big_queue, srv, monkeypatch):    # noqa: F811
    a = rec("1", "Ann", "under", 24.5, p_under=0.661)
    b = rec("2", "Bo", "under", 20.5)
    srv["board"]["recs"] = [a, b]
    seed_all(N, a)
    monkeypatch.setattr(distinct_api, "EVENTS_TTL", 3600)                    # one slot for the whole test (no slot edge mid-test)
    monkeypatch.setattr(distinct_api, "REVIEW_TTL", 3600)
    reads, lock = {"events": 0, "review": 0, "explain": 0}, threading.Lock()
    real_ev, real_rv, real_fx = distinct_api.events_for, distinct_api.review_for, distinct_api._facts

    def counted(name, fn):
        def run(*x, **k):
            out = fn(*x, **k)
            with lock:
                reads[name] += 1
            return out
        return run
    monkeypatch.setattr(distinct_api, "events_for", counted("events", real_ev))
    monkeypatch.setattr(distinct_api, "review_for", counted("review", real_rv))
    monkeypatch.setattr(distinct_api, "_facts", counted("explain", real_fx))

    t0 = time.time()
    first = wave(srv["port"], "pick-events")
    took = time.time() - t0
    assert all(st == 200 for _, st, _ in first), sorted({st for _, st, _ in first})
    assert all([e["kind"] for e in d["events"]] == ["line_moved"] for _, _, d in first)
    assert reads["events"] <= N + 5                                        # one receipt read per member (a board change adds one)
    print(f"\npick-events 700 cold: {took:.1f} s, {reads['events']} reads")

    def boom(*x, **k):
        raise AssertionError("receipt read on a kept answer")
    monkeypatch.setattr(distinct_api, "events_for", boom)
    t0 = time.time()
    again = wave(srv["port"], "pick-events")
    assert all(st == 200 for _, st, _ in again)
    print(f"pick-events 700 warm: {time.time() - t0:.1f} s, 0 reads")

    import closing_lines as cl
    hops, hl = [0], threading.Lock()
    monkeypatch.setattr(cl, "enabled", lambda: True)
    monkeypatch.setattr(cl, "is_stale", lambda row: False)

    def lookup(idents, **k):
        time.sleep(0.02)
        with hl:
            hops[0] += 1
        return {i: {"open_line": 20.5, "line": 21.5} for i in idents}
    monkeypatch.setattr(cl, "lookup_idents", lookup)
    monkeypatch.setattr(workspace_api, "_receipt_ident", lambda r, mk: "cs2|" + str(mk))
    monkeypatch.setattr(workspace_api, "_lol_unit", lambda sk: ("prizepicks", "m1") if sk == "sk-lol" else None)
    monkeypatch.setattr(workspace_api, "_sports_offer", lambda r, sk: ("prizepicks", "o1") if sk == "sk-nba" else None)
    monkeypatch.setattr(workspace_api, "_adapter", lambda sport: Adapter(hops, hl))
    t0 = time.time()
    rv = wave(srv["port"], "my-review")
    assert all(st == 200 for _, st, d in rv), sorted({st for _, st, _ in rv})
    bad = [(d["tendencies"]["picks"], d["close"], d["close_summary"]) for _, _, d in rv
           if not (d["tendencies"]["picks"] == 4 and len(d["close"]) == 3 and d["close_summary"]["better"] == 3)]
    assert not bad, (len(bad), bad[:2])
    print(f"my-review 700 cold with started CS2 / LoL / NBA receipts: {time.time() - t0:.1f} s, {reads['review']} reads, {hops[0]} close hops (20 ms each)")

    legs = [wire(leg(a, "under", 25.5), 0), wire(leg(b, "under"), 1)]
    t0 = time.time()
    ex = wave(srv["port"], "slip-explain", {"legs": legs})
    assert all(st == 200 and d["rechecks"][0]["state"] == "moved" for _, st, d in ex), sorted({st for _, st, _ in ex})
    assert reads["explain"] <= 3                                           # one build per (slip, board) for every member
    print(f"slip-explain 700 same slip: {time.time() - t0:.1f} s, {reads['explain']} builds")
    for c in _CONNS.values():
        c.close()
    _CONNS.clear()

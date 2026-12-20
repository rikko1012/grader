"""700 members at once on the two member routes A3 coverage adds (review M4), every flag on: the CS2 Thunderpick tab
(tp-props-1: book-board?sport=cs2&book=thunderpick) and the NBA Prediction Markets / fair % payload (mcol-1: market-column?sport=nba).
No 5xx, one shared build per key per window (single flight), no provider / Thunderpick / exchange request from any member, and the
changed code ran on what the members read (a priced Thunderpick row with its own payout block; a Kalshi rung and a two-family
fair %). Fixture data only."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import book_providers as bp
import market_column as mc
import tp_props
import workspace_books as wb
import workspace_sports
from tests.test_market_edge_load700 import _send
from tests.test_tp_props_1220 import EVENT, FakePoller, _board_rec
from tests.test_workspace_api import env, API  # noqa: F401


def _get(port, path, cookie):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        c.request("GET", API + path, headers={"Cookie": cookie})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        c.close()


def _nba_snap(now):
    seen = wb._iso(now - 30)
    rec = {"key": "nba.e1.p1.points.game.20.5", "offer": {"line": 20.5},
           "scout": {"side": "over", "p_side": 0.6, "p_over": 0.6, "p_under": 0.4, "p_push": 0.0}}
    books = [{"platform": "kalshi", "line": 20.5, "chance": 0.55, "in_consensus": True, "over": "0.54 / 0.56", "kind": "mid", "seen_at": seen},
             {"platform": "fanduel", "line": 20.5, "chance": 0.52, "in_consensus": True, "over": 1.9, "kind": "devig", "seen_at": seen},
             {"platform": "draftkings", "line": 20.5, "chance": 0.52, "in_consensus": True, "over": 1.9, "kind": "devig", "seen_at": seen}]
    return {"body": b"{}", "index": {("prizepicks", "r1"): {"rec": json.dumps(rec).encode(), "books": (books, [])}}}


def test_700_members_at_once(env, monkeypatch):
    import whop_auth
    import thunderpick
    for k in ("SCOUT_BOOK_THUNDERPICK", "SCOUT_MARKET_COLUMN", "SCOUT_PAYOUT_MODIFIERS", "SCOUT_WORKSPACE_V2"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: True)
    monkeypatch.setattr(bp, "start", lambda d: False)
    bp.reset(); wb.reset(); tp_props.reset()
    calls = []
    monkeypatch.setattr(bp, "http_get", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no member request may reach a provider")))
    poller = FakePoller([EVENT], {"hltv:1": {"event": dict(EVENT), "hltv_start": "2099-01-15T18:00:00+00:00"}})
    poller.clock = time.time
    poller.data["csgo"]["at"] = time.time() - 60
    poller.fetch = poller.request = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no Thunderpick request"))
    monkeypatch.setattr(thunderpick, "POLLER", poller)
    cs2 = [_board_rec("hltv:1", "ZywOo")]
    for r in cs2:
        r["event"]["start_utc"] = "2099-01-15T18:00:00+00:00"
    now = time.time()
    nba = _nba_snap(now)
    real_records, real_snap = wb.records, wb.snap
    monkeypatch.setattr(wb, "records", lambda srv, sport: (cs2, {"body": b"{}"}) if sport == "cs2" else real_records(srv, sport))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s_: (lambda base, line: (None, None)))
    monkeypatch.setattr(wb, "snap", lambda srv, sport: nba if sport == "nba" else real_snap(srv, sport))
    per_key, lock = {}, threading.Lock()
    real_b, real_m = wb.build, mc.build

    def count(name, fn):
        def run(*a, **k):
            with lock:
                per_key[(name,) + tuple(a[1:])] = per_key.get((name,) + tuple(a[1:]), 0) + 1
            time.sleep(0.05)
            return fn(*a, **k)
        return run
    monkeypatch.setattr(wb, "build", count("books", real_b))
    monkeypatch.setattr(mc, "build", count("column", real_m))
    paths = ["book-board?sport=cs2&book=thunderpick", "market-column?sport=nba"]
    codes = []

    def member(i):
        return [_send(env.port, API + p, f"{whop_auth.COOKIE}=good-m{i}") for p in paths]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for r in ex.map(member, range(700)):
            codes.extend(r)
    took = time.time() - t0
    assert codes.count(200) == len(codes), {c: codes.count(c) for c in set(codes)}
    assert per_key and max(per_key.values()) <= 2, per_key                             # one shared build per key per window
    assert not calls
    assert took < 120, took
    me = f"{whop_auth.COOKIE}=good-m1"
    st, tp = _get(env.port, "book-board?sport=cs2&book=thunderpick", me)
    assert st == 200 and tp["feed"]["state"] == "ok" and len(tp["records"]) == 1, tp.get("coverage")
    row = tp["records"][0]
    assert row["offer"]["platform"] == "thunderpick" and row["offer"]["slip"] is False and row["scout"]["units"] is None
    assert row["payout"]["modifier"] == "price" and row["payout"]["break_even"]["over"] == round(1 / 1.85, 4)
    st, col = _get(env.port, "market-column?sport=nba", me)
    assert st == 200 and col["version"] == "mcol-1"
    got = col["rows"]["nba.e1.p1.points.game.20.5"]
    assert got["pm"][0]["platform"] == "kalshi" and got["fair"]["families"] == 3

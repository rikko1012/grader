"""lc-3 (owner 2026-11-29, items 5 + 6): 700 members at once on what this change touches - the card script, the hub script, both
designs' styles and an NBA card whose doc carries a usual-line block (card_grade_inputs.attach_line_vs_usual runs on the card
path: pure, no read of its own). No 5xx; every card gets the same member-safe item (comparison "usual_line", "usual_as_of" = the
latest prior game, weight 0); the sports service sees at most a couple of shared player-file reads, never one per member; the
served scripts carry the context label. Fixture upstreams only (no network)."""
import gzip
import http.client
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import line_usual as lu
import server
import whop_auth
import workspace_api
import workspace_sports
from tests.test_workspace_all_sports import env, API  # noqa: F401

STATIC = ("/upgrade/cards.js", "/upgrade/hub.js", "/upgrade/hub-plus.css", "/upgrade/next-base.css")
LABEL = "Context only—not used in your grade"


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _block(line):
    prior = [{"event": f"e{i}", "start": f"2026-11-{10 + i:02d}T18:00:00Z", "line": line - 3.0} for i in range(6)]
    b = lu.block(float(line), lu.usual(prior, now="2026-11-29T00:00:00Z"), [], basis="prizepicks closing lines")
    b["headline"] = lu.headline(b)
    return b


def _body(x):
    raw = x.read()
    return gzip.decompress(raw) if x.getheader("Content-Encoding") == "gzip" else raw


def test_700_members_on_the_context_only_usual_line_card(big_queue, env, monkeypatch):
    for f in ("SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_BOARD_H2H", "SCOUT_WORKSPACE_V2", "SCOUT_LINE_USUAL"):
        monkeypatch.setenv(f, "1")
    workspace_api.reset(); workspace_sports.reset()
    seen = []
    monkeypatch.setattr(workspace_sports, "line_vs_usual", lambda x, player: seen.append(1) or _block(x["l"]))
    c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=60)
    c.request("GET", API + "board?sport=nba", headers={"Cookie": f"{whop_auth.COOKIE}=good-owner"})
    r = c.getresponse(); doc = json.loads(r.read()); c.close()
    assert r.status == 200 and doc["records"], doc
    rec = next(x for x in doc["records"] if x["offer"].get("line") is not None)
    path = f"line?sport=nba&book={rec['offer']['platform']}&id={rec['offer']['offer_id']}"
    env.sports.calls.clear()
    workspace_api.reset()                             # cold again: the card is rebuilt under the crowd
    server._RESULTS.clear()

    def member(i):
        out, cards, static = [], [], {}
        h = http.client.HTTPConnection("127.0.0.1", env.port, timeout=90)
        cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"}
        try:
            for p in STATIC:
                h.request("GET", p, headers=cookie)
                x = h.getresponse(); b = _body(x); out.append(x.status)
                if i == 0:
                    static[p] = b.decode("utf-8")
            h.request("GET", API + path, headers=cookie)
            x = h.getresponse(); b = _body(x); out.append(x.status)
            if x.status == 200:
                cards.append(json.loads(b))
        finally:
            h.close()
        return out, cards, static
    t0 = time.time()
    codes, cards, static = [], [], {}
    with ThreadPoolExecutor(max_workers=700) as ex:
        for out, cs, st in ex.map(member, range(700)):
            codes.extend(out); cards.extend(cs); static.update(st)
    took = time.time() - t0
    assert codes.count(200) == len(codes) == 700 * (len(STATIC) + 1), {k: codes.count(k) for k in set(codes)}
    items = [(d.get("grade_inputs") or {}).get("line_vs_usual") or d.get("line_vs_usual") for d in cards]
    assert len(items) == 700 and all(it == items[0] for it in items), items[:2]
    it = items[0]
    assert it["comparison"] == "usual_line" and it["usual_as_of"] == "2026-11-15" and it["weight"] == 0 and it["n"] == 6
    assert "closing_comparison" not in json.dumps(cards[0])
    assert f"const LVU_LABEL = '{LABEL}';" in static["/upgrade/cards.js"] and "h-gi-lvu-more" in static["/upgrade/cards.js"]
    assert "h-why-lvu-ctx" in static["/upgrade/hub.js"]
    assert ".h-gi-lvu-more" in static["/upgrade/hub-plus.css"] and ".h-gi-lvu-more" in static["/upgrade/next-base.css"]
    assert env.sports.calls.get("/api/sports/player", 0) <= 2, env.sports.calls          # shared, never per member
    assert env.sports.calls.get("/api/sports/history", 0) <= 2, env.sports.calls
    assert len(seen) <= 4, len(seen)                                                    # the card doc is built once, then shared
    assert took < 150, took

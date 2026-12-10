"""potd-1: 700 members at once on the Pick of the Day route (/api/upgrade/potd) and on the CS2 page that carries its script. Every
answer is 200 and byte-identical, gzip on request; the POTD body is built ONCE (the route only reads the frozen store through one
shared body, never a board scan per request) and the page with the script is built once. Fixture upstreams only (no network)."""
import gzip
import hashlib
import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import potd
import server
import whop_auth
from tests.test_workspace_all_sports import env  # noqa: F401

N = 700


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def seed():
    """One frozen pick for today and one settled pick for yesterday (Central time), as the background pass writes them."""
    now = datetime.now(timezone.utc)
    today, yday = potd.ct_day(now), potd.ct_day(now - timedelta(days=1))
    base = {"v": potd.VERSION, "platform": "prizepicks", "player": "vargo", "player_id": 545, "team": "Halcyon", "opponent": "Norrland",
            "matchup": "Halcyon vs Norrland", "competition": "Meridian Cup", "stat": "kills", "stat_label": "Kills", "period": "maps12",
            "period_label": "Maps 1-2", "line": 38.5, "side": "over", "grade": "B", "p": 0.608, "projection": 40.0, "read": "Projection 40 against the 38.5 line.",
            "maps": None, "settle": {"kind": "picklog", "pick_id": 1}}
    potd.freeze("cs2", dict(base, day=yday, start_utc=(now - timedelta(days=1)).isoformat(), result="hit", actual=41, post="x"))
    potd.freeze("cs2", dict(base, day=today, start_utc=(now + timedelta(hours=2)).isoformat(), result=None, actual=None, post="POTD: vargo"))


def test_700_members_get_the_potd_route_built_once(big_queue, env, monkeypatch):    # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_POTD", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    potd.reset()
    seed()
    builds = [0]
    lock = threading.Lock()
    real = potd.body

    def counted(*a, **k):
        with lock:
            builds[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(potd, "body", counted)
    server._RESULTS.clear()

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            c.request("GET", "/api/upgrade/potd", headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            return r.status, r.getheader("Content-Encoding"), hashlib.sha256(raw).hexdigest(), raw if i == 0 else None
        finally:
            c.close()

    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(member, range(N)))
    assert all(s == 200 for s, _, _, _ in res), sorted({s for s, _, _, _ in res})
    assert {e for _, e, _, _ in res} == {"gzip"}
    assert len({h for _, _, h, _ in res}) == 1                                  # every member got the same bytes
    doc = json.loads(gzip.decompress(res[0][3]))
    cs2 = next(s for s in doc["sports"] if s["sport"] == "cs2")
    assert cs2["today"]["player"] == "vargo" and "post" not in cs2["today"]      # members never get the X text
    assert [r["result"] for r in cs2["recent"]] == ["W"]
    assert builds[0] == 1, builds[0]                                             # built once for 700 members
    potd.reset()


def test_700_members_get_the_page_with_the_potd_script_built_once(big_queue, env, monkeypatch):    # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_POTD", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    sets = [0]
    lock = threading.Lock()

    class Memo(dict):
        def __setitem__(self, k, v):
            with lock:
                sets[0] += 1
            super().__setitem__(k, v)
    monkeypatch.setattr(server, "_POTD_MEMO", Memo())

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            c.request("GET", "/", headers={"Cookie": f"{whop_auth.COOKIE}=good-p{i}", "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            return r.status, hashlib.sha256(raw).hexdigest(), raw if i == 0 else None
        finally:
            c.close()

    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(member, range(N)))
    assert all(s == 200 for s, _, _ in res), sorted({s for s, _, _ in res})
    assert len({h for _, h, _ in res}) == 1
    assert gzip.decompress(res[0][2]).count(b'<script src="/upgrade/potd.js" defer></script>') == 1
    assert sets[0] == 1, sets[0]


def test_700_members_get_the_next_pick_time_built_once(big_queue, env, monkeypatch):    # noqa: F811
    """qa-1210 tools-9: a sport with no pick on screen carries next_pick_at (the first start the background pass recorded for the
    next open Central day, less 2 h) - read from the store inside the one shared body, never a board scan or a store write per member."""
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_POTD", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    potd.reset()
    seed()                                                                       # CS2 has today's pick: no next time for it
    now = datetime.now(timezone.utc)
    tomorrow = (datetime.fromisoformat(potd.ct_day(now)) + timedelta(days=1)).date()
    first = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 12, 0, tzinfo=potd._tz()).astimezone(timezone.utc)   # noon CT
    with potd._LOCK:
        doc = potd._copy(potd._load())
        doc["first"]["nba"] = {tomorrow.isoformat(): first.isoformat()}
        potd._save(doc)
    builds, writes = [0], [0]
    lock = threading.Lock()
    real_body, real_save = potd.body, potd._save

    def counted(*a, **k):
        with lock:
            builds[0] += 1
        return real_body(*a, **k)

    def saved(*a, **k):
        with lock:
            writes[0] += 1
        return real_save(*a, **k)
    monkeypatch.setattr(potd, "body", counted)
    monkeypatch.setattr(potd, "_save", saved)
    server._RESULTS.clear()

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            c.request("GET", "/api/upgrade/potd", headers={"Cookie": f"{whop_auth.COOKIE}=good-n{i}", "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            return r.status, hashlib.sha256(raw).hexdigest(), raw if i == 0 else None
        finally:
            c.close()

    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(member, range(N)))
    assert all(s == 200 for s, _, _ in res), sorted({s for s, _, _ in res})
    assert len({h for _, h, _ in res}) == 1
    by = {s["sport"]: s for s in json.loads(gzip.decompress(res[0][2]))["sports"]}
    assert by["nba"]["today"] is None
    assert by["nba"]["next_pick_at"] == (first - timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z")
    assert "next_pick_at" not in by["cs2"]                                       # a sport with a pick on screen: none
    assert "next_pick_at" not in by["nfl"]                                       # no first start recorded: the rule alone
    assert builds[0] == 1, builds[0]
    assert writes[0] == 0, writes[0]                                             # members never write the store
    potd.reset()

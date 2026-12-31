"""700 members at once with the running server's DEFAULT_ON applied (owner 2026-11-05 "Turn everything on": parity board fixes,
Kelly % prefs, line history, +EV board, slip header v2) and letter containment left OFF: each member opens /me, the CS2 board, the
+EV board, a card with its line history (line?book=...), Slip Studio's generate (PrizePicks and Underdog, CS2 and LoL), the slip
adder, a PrizePicks slip recheck and a dfs-2 / hs-1 board tab (Splash, EPICK or HotStreak, all default ON, fed fixture offers: the poller never runs
here, so a live-looking feed is put in its state). No 5xx, one shared board build per window, one shared generate build per option set, PrizePicks
payouts on the verified table, CS2 letters exactly as the grader wrote them. Fixture upstreams only.

A refused connect (Windows WinError 10061 when the accept backlog is momentarily full) is retried a few times: it is the client OS
refusing before the server sees the request, never a server answer. Every answer the server does send is counted."""
import gzip
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import server
import whop_auth
import workspace_api
import workspace_ev as we
import workspace_books as wb
import workspace_linehist as lh
from tests.test_workspace_api import env, API, records, pair, idem  # noqa: F401
from tests.workspace_fixture import leg_of
from tests.test_dfs_more_1209 import _cs2_offer, _cs2_on

DFS2 = ("splash", "epick", "hotstreak")

GEN = [
    "generate?platform=prizepicks&type=power&picks=2&slips=8&sports=cs2",
    "generate?platform=underdog&type=standard&picks=2&slips=8&sports=cs2",
    "generate?platform=prizepicks&type=flex&picks=3&slips=4&sports=cs2,lol",
    "generate?platform=underdog&type=flex&picks=3&slips=4&sports=cs2",     # (a LoL-only ask is refused for fixture members without LoL access)
]


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


@pytest.fixture
def default_on(monkeypatch):
    env = {}
    server.apply_default_flags(env)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    for k in ("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH", "SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK",   # dfs-2: production ships these ON
              "SCOUT_BOOK_HOTSTREAK", "SCOUT_DFS_HOTSTREAK"):                                 # hs-1 too
        assert env.get(k) == "1", k
    monkeypatch.delenv("SCOUT_LETTER_CONTAINMENT", raising=False)
    workspace_api.reset(); wb.reset(); we._FAIR.clear(); we._LEGS.clear(); lh.reset()
    bp.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)                      # never a provider request from a test
    now = time.time()
    for pid in DFS2:                     # the fixture board is CS2 only: let both list CS2 and give each a fresh one-line feed
        _cs2_on(monkeypatch, pid)
    bp.state("splash").update(at=now, offers=_cs2_offer("splash", 38.5, 0.52, 0.48, now))
    bp.state("epick").update(at=now, offers=_cs2_offer("epick", 38.5, 1.9, 1.9, now))
    hs = _cs2_offer("hotstreak", 38.5, None, None, now)                     # HotStreak: its multiplier 1 / p on each side
    hs[0].update(over=bp.hotstreak_side(0.58, False), under=bp.hotstreak_side(0.58, False))
    bp.state("hotstreak").update(at=now, offers=hs)
    yield
    bp.reset()


def _send(port, method, path, headers, body=None, tries=6):
    """One request on a fresh connection; a refused connect is retried (client-side refusal, the server never saw it)."""
    for k in range(tries):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            c.request(method, path, body=body, headers=headers)
            r = c.getresponse()
            raw = r.read()
            if r.getheader("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, raw
        except ConnectionRefusedError:
            if k == tries - 1:
                raise
            time.sleep(0.2 * (k + 1))
        finally:
            c.close()


def test_700_members_at_once_with_everything_on(big_queue, env, default_on, monkeypatch):
    assert server.os.environ.get("CS2_MAP_WEIGHTED", "0") in ("", "0")                  # map-weighted projection stays shadow-only
    recs = records(env)
    v = recs[("vargo", "underdog")]
    assert "parity" in v and v["scout"]["grade"] == env.by("vargo")["grade"]          # letters unchanged (containment off)
    assert not any(x["scout"].get("letter_held") for x in recs.values())
    pp_pair = pair(env, "prizepicks")
    by = {(r["player"]["name"], r["offer"]["platform"]): r for r in recs.values()}
    adv_legs = [dict(leg_of(r), stat=r["market"]["stat"], period=r["market"]["period"], player_key=r["player"]["key"],
                     player=r["player"]["name"], team=r["player"]["team"], event=r["event"]["id"])
                for r in (by[("vargo", "prizepicks")], by[("brandr", "prizepicks")])]
    cards = [r["id"] for r in env.rows if r["book"] == "underdog"][:4]
    builds, gens = [0], {}
    lock = threading.Lock()
    real, real_gen = workspace_api._build, workspace_api._generate

    def counted(srv):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(srv)

    def counted_gen(srv, o):
        k = (o["platform"], o["entry_type"], o["size"], o["count"], o["sports"])
        with lock:
            gens[k] = gens.get(k, 0) + 1
        time.sleep(0.05)
        return real_gen(srv, o)
    monkeypatch.setattr(workspace_api, "_build", counted)
    monkeypatch.setattr(workspace_api, "_generate", counted_gen)
    xbuilds, real_xb = {}, wb.build

    def counted_xb(srv, sport, pid):
        with lock:
            xbuilds[(sport, pid)] = xbuilds.get((sport, pid), 0) + 1
        return real_xb(srv, sport, pid)
    monkeypatch.setattr(wb, "build", counted_xb)

    xdocs = {}

    def member(i):
        out, ev, gen = [], None, None
        cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"}
        js = dict(cookie, **{"Content-Type": "application/json"})
        for p in ("me", "board", "pickem-ev", f"line?book=underdog&id={cards[i % len(cards)]}"):
            st, _ = _send(env.port, "GET", API + p, cookie)
            out.append(st)
        pid = DFS2[i % len(DFS2)]                                                  # dfs-2 / hs-1 board tab, every platform
        st, raw = _send(env.port, "GET", API + f"book-board?sport=cs2&book={pid}", cookie)
        out.append(st)
        if st == 200 and i < len(DFS2):
            xdocs[pid] = json.loads(raw)
        st, raw = _send(env.port, "GET", API + GEN[i % len(GEN)], cookie)
        out.append(st)
        if st == 200 and i < len(GEN):
            gen = (i, json.loads(raw))
        st, _ = _send(env.port, "POST", API + "slip-advice",
                      js, json.dumps({"legs": adv_legs, "entry_types": {"prizepicks": "power"}}).encode())
        out.append(st)
        st, raw = _send(env.port, "POST", API + "recheck", js,
                        json.dumps({"idem": f"load-{i}-{idem()}", "legs": pp_pair, "entry_types": {}}).encode())
        out.append(st)
        if st == 200 and i % 50 == 0:
            ev = json.loads(raw)["entries"]["prizepicks"]["ev"]
        return out, ev, gen
    t0 = time.time()
    codes, evs, docs = [], [], {}
    with ThreadPoolExecutor(max_workers=700) as ex:
        for r, ev, gen in ex.map(member, range(700)):
            codes.extend(r)
            if ev is not None:
                evs.append(ev)
            if gen:
                docs[gen[0]] = gen[1]
    took = time.time() - t0
    assert codes.count(200) == len(codes) == 700 * 8, {c: codes.count(c) for c in set(codes)}
    assert builds[0] <= 2, builds
    for pid in DFS2:                     # one shared build per (sport, platform) per TTL window, never one per member
        assert 1 <= xbuilds.get(("cs2", pid), 0) <= int(took // wb.TTL) + 2, (pid, xbuilds, took)
        d = xdocs[pid]
        assert d["platforms"][pid]["graded"] is True and d["records"] and all(r["offer"]["slip"] is False for r in d["records"])
        got = d["records"][0]["scout"]
        want = {recs[("vargo", b)]["scout"]["grade"] for b in ("underdog", "prizepicks")}                    # a board row's own letter,
        assert got["grade"] in want or got.get("pays_less") and want == {"B"} and got["grade"] == "B-", (pid, got)     # one step lower where the side pays less
    assert len(gens) == len(GEN) and all(n == 1 for n in gens.values()), gens                # one shared generate build per option set
    assert evs and all((e.get("payout") or {}).get("multiple") == 3.0 for e in evs), evs[:2]     # verified PrizePicks table
    pp2 = docs[0]
    # the fixture's PrizePicks lines of the second match stand under a 2-pick's break-even (0U): no slip there, two matches on Underdog
    assert all(s["payout"]["multiple"] == 3.0 for s in pp2["slips"]) and any(d["slips"] for d in docs.values()), docs
    letter = {r["offer"]["offer_id"]: r["scout"]["grade"] for r in recs.values()}                         # a leg names its board row
    for d in docs.values():                                                               # containment off: lettered legs only
        assert all(not l.get("chance") and letter[l["row_id"]] in ("A+", "A", "A-", "B+", "B") for s in d["slips"] for l in s["legs"])
    assert took < 150, took

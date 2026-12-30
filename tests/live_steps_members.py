"""The members of tests/test_live_steps_1230_load700.py: 700 pages with a card open, each a thread that asks what the page asks, when the page
asks it (pollBoards, load() and cardRead in web/upgrade-hub.js, loadHits in web/upgrade.js, web/v3/live-lines.js, web/v3/book-lines.js)."""
import gzip
import heapq
import http.client
import json
import random
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote

import brotli

import whop_auth

LOST = ConnectionError, TimeoutError, http.client.HTTPException, OSError
EVERY, WHOLE = 15, 60                                                      # live-lines.js


def text(body, code):
    return brotli.decompress(body) if code == "br" else gzip.decompress(body) if code == "gzip" else body


def own(body, oid):
    """This page's row in a whole board, without reading the other rows."""
    k = body.find(b'"offer_id":"' + oid.encode() + b'"')
    if k < 0:
        return None
    return json.JSONDecoder().raw_decode(body[body.rfind(b'{"sport":"', 0, k):k + 60000].decode("utf-8", "ignore"))[0]


def member(n, plan, rows, seen):
    rng, t0, end, on, sport = random.Random(n), plan["t0"], plan["end"], plan["on"], plan["sport"]
    card, poll = plan["cards"][n // 2 % (plan["popular"] if n % 2 else len(plan["cards"]))], plan["poll"]
    tag, conn, now = plan["etag"], None, lambda: time.time() - t0
    v, rev, todo, k = re.search("[0-9a-f]{24}", tag).group(0), card["rev"], [], 0
    polled = whole = -rng.random() * poll
    fails, parked, hits_at, edge_at, line = 0, None, -rng.random() * 45, -rng.random() * 60, card["line"]
    cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{n}", "Accept-Encoding": "br, gzip"}
    here = f"sport={sport}&book={card['book']}&id={quote(card['id'])}"

    def later(at, what, *a):
        nonlocal k
        k += 1
        heapq.heappush(todo, (at, k, what, a))

    def get(kind, path, **head):
        nonlocal conn
        at, t, st, body, etag, code = now(), time.perf_counter(), 0, b"", None, None
        for _ in (0, 1):
            old = conn is not None
            try:
                conn = conn or http.client.HTTPConnection("127.0.0.1", plan["port"], timeout=30)
                conn.request("GET", path, headers={**cookie, **head})
                r = conn.getresponse()
                body, st, etag, code = r.read(), r.status, r.headers.get("ETag"), r.headers.get("Content-Encoding")
                break
            except LOST as e:
                conn, st = None, type(e).__name__
                if not old:                                                # a connection kept from before may have ended: a browser opens another
                    break
        rows.append([kind, round(at, 3), round(time.perf_counter() - t, 4), st, len(body), n])
        return st, body, etag, code

    def drawn(r):
        """load(): the hits when they are due, and the open card's document when its row is another one"""
        nonlocal rev, line, hits_at
        if sport == "cs2" and now() - hits_at >= 45:
            hits_at = now()
            later(now(), "hits")
        if not r:
            return
        if r["offer"]["line"] != line:
            line = r["offer"]["line"]
            seen.append(round(now(), 2))
        new = f"{r['offer']['revision']}|{r['scout'].get('read_rev')}"
        if new != rev:
            rev = new
            later(now(), "card", 0, new)

    later(rng.random() * 30, "poll")
    later(rng.random() * 60, "books")
    if on:
        later(rng.random() * EVERY * 4 / 3, "ask")
    while todo:
        at, _, what, a = heapq.heappop(todo)
        if at >= end:
            break
        time.sleep(max(0, at - now()))
        if what == "ask":
            wait = EVERY
            if v != parked:
                st, body, _, code = get("step", f"/api/upgrade/live?board={sport}&since={v}")
                fails = 0 if st == 200 else fails + 1
                d = json.loads(text(body, code)) if st == 200 else {}
                if d.get("steps"):
                    v, r = d["to"], None
                    tag = f'"{v}"'
                    for s in d["steps"]:
                        part = s.get("lists", {}).get("records", {})
                        for x in [p[1] for p in part.get("put", ())] + [y for p in part.get("add", ()) for y in p[1] if isinstance(y, dict)]:
                            if x["offer"]["offer_id"] == card["id"]:
                                r = x
                    polled = min(now(), whole + WHOLE)
                    drawn(r)
                elif d.get("full") and not d.get("wait"):
                    parked = v
                wait = min(120, EVERY * 2 ** fails)
            later(now() + wait * (1 + rng.random() / 3), "ask")
        elif what == "poll":                                               # every 30 s: is this board due?
            later(at + 30, "poll")
            if now() - polled < poll - 1.5:
                continue
            st, body, etag, code = get("board", f"/api/upgrade/board?sport={sport}", **{"If-None-Match": tag})
            polled = now()
            if st in (200, 304):
                whole = now()
            if st == 200 and etag:
                v, tag = re.search("[0-9a-f]{24}", etag).group(0), etag
                drawn(own(text(body, code), card["id"]))
            else:
                drawn(None)
            if now() - edge_at > 60 and sport != "cs2":
                edge_at = now()
                get("edge", f"/api/upgrade/market-edge?sport={sport}")
        elif what == "hits":
            get("hits", "/api/upgrade/hits")
        elif what == "card":
            if a[1] != rev:
                continue
            st, _, _, _ = get("line", f"/api/upgrade/line?{here}")
            if st == 200:
                get("research", f"/api/upgrade/player-research?{here}&rev={quote(rev.split('|')[0])}")
            elif a[0] < 4 and st in (502, 504, "TimeoutError", "ConnectionRefusedError", "ConnectionResetError", "RemoteDisconnected"):
                later(now() + (.45, 3, 7, 12)[a[0]] * (1 + rng.random() * .4), "card", a[0] + 1, rev)
        elif what == "books":
            later(now() + 60, "books")
            get("books", f"/api/upgrade/card-lines?sport={sport}&prop=" + quote(card["prop"], safe=""))


def main(path, part):
    plan, rows, seen = json.loads(Path(path).read_text()), [], []
    threading.stack_size(512 * 1024)
    crowd = [threading.Thread(target=member, args=(n, plan, rows, seen), daemon=True) for n in range(part, plan["members"], plan["procs"])]
    time.sleep(max(0, plan["t0"] - time.time()))
    [t.start() for t in crowd]
    for t in crowd:
        t.join(max(0, plan["t0"] + plan["end"] + 60 - time.time()))
    print(json.dumps({"rows": rows, "seen": seen}), flush=True)

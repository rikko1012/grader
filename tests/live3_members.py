"""The members of tests/test_live3_1225_load700.py: 700 pages with a card open, each a thread that asks what the page asks, when the page asks it
(web/v3/live-lines.js, load() and cardRead in web/upgrade-hub.js, web/v3/book-lines.js). Runs in processes of its own."""
import gzip
import heapq
import http.client
import json
import random
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import brotli

import whop_auth

LOST = ConnectionError, TimeoutError, http.client.HTTPException, OSError


def member(n, plan, rows, seen):
    rng, t0, end, on = random.Random(n), plan["t0"], plan["end"], plan["on"]
    card, wide = plan["cards"][n % len(plan["cards"])], 1 if plan["spread"] else 0
    v, etag, conn, now = re.search("[0-9a-f]{24}", plan["etag"]).group(0), plan["etag"], None, lambda: time.time() - t0
    todo, k, fails, stuck, told, busy = [], 0, 0, None, False, 0
    due = -1
    fresh, read = 30 if on else 60, {"books": -rng.random() * 60, "edge": -rng.random() * 60}      # book-lines.js FRESH; when each was read last
    cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{n}", "Accept-Encoding": "br, gzip"}

    def later(at, what, *a):
        nonlocal k
        k += 1
        heapq.heappush(todo, (at, k, what, a))

    def get(kind, path, **head):
        nonlocal conn
        at, t, st, body, tag, code = now(), time.perf_counter(), 0, b"", None, None
        for again in (0, 1):
            kept = conn is not None
            try:
                conn = conn or http.client.HTTPConnection("127.0.0.1", plan["port"], timeout=30)
                conn.request("GET", path, headers={**cookie, **head})
                r = conn.getresponse()
                body, st, tag, code = r.read(), r.status, r.headers.get("ETag"), r.headers.get("Content-Encoding")
                break
            except LOST as e:
                conn, st = None, type(e).__name__
                if not kept:                                     # a connection kept from before may have ended: a browser opens another
                    break
        rows.append([kind, round(at, 3), round(time.perf_counter() - t, 4), st, len(body), n])
        if kind != "board" and body[:1] not in (b"{", b""):              # (the board itself is only counted)
            body = gzip.decompress(body) if code == "gzip" else brotli.decompress(body)
        return st, body, tag

    def news(mine=True):
        """the board on this page is a newer one; mine: the open card's own row is among those that changed, and its document is read again"""
        if on and now() - read["edge"] > 60:                             # edgeIfStale, with news on the board
            later(now(), "edge")
        if mine and now() > plan["regrade"] and not told:
            nonlocal due
            if due <= now():                                             # one moment for one card (cardMoment), whatever comes until then
                due = now() + rng.random() * plan["spread"] * on
                later(due, "card", 0)
            if on:
                later(now() + rng.random() * 3 * wide, "books")

    later(rng.random() * 6.5, "ask") if on else None
    later(rng.random() * 120, "board")                                   # every 2 minutes (POLL_MS); pages were opened at any time
    later(rng.random() * fresh, "books", 1)                              # every book's line on the open card, on its own clock
    while todo:
        at, _, what, a = heapq.heappop(todo)
        if at >= end:
            break
        time.sleep(max(0, at - now()))
        if what == "ask":                                               # live-lines.js tick
            st, body, _ = get("stamp", "/api/upgrade/live?on=nba")
            fails = 0 if st == 200 else fails + 1
            b = json.loads(body)["b"].get("nba") if st == 200 else None
            if b and b["v"] != v and stuck != v and now() >= busy:
                st, body, _ = get("changes", f"/api/upgrade/live?board=nba&since={v}")
                if st != 200 or b'"wait"' in body[:60]:
                    busy = now() + 5 + rng.random() * 4
                elif b'"full"' in body[:60]:
                    stuck = v                                            # until the page's own timed read
                elif b'"same"' not in body[:60]:
                    v = b["v"]                                           # (a version newer than the stamp's is found at the next question)
                    etag = f'"{v}"'
                    news(card["line"].split("id=")[1].encode() in body)
            later(now() + (min(60, 5 * 2 ** fails) * (1 + rng.random() * .3)), "ask")
        elif what == "board":
            st, body, tag = get("board", "/api/upgrade/board?sport=nba", **{"If-None-Match": etag})
            if st == 200 and tag:
                v, etag = re.search("[0-9a-f]{24}", tag).group(0), tag
                news()
            if now() - read["edge"] > 60:
                later(now(), "edge")
            later(now() + (120 if st in (200, 304) else 30), "board")
        elif what == "edge":
            read["edge"] = now()
            get("edge", "/api/upgrade/market-edge?sport=nba")
        elif what == "card":
            st, body, _ = get("line", card["line"])
            if st == 200:
                rec = json.loads(body)["record"]
                if abs((rec["scout"]["p_over"] or 0) - plan["new"]) < 1e-6 and not told:
                    told = True
                    seen.append(round(now(), 2))
                # beside the document, as in the release before and for a moved line; with live lines a new number's research is the same (stillOn), and
                # is read again only when it is older than ten minutes, at a moment of the next five: here every card is open that long
                if on and plan["what"] != "lines":
                    later(now() + rng.random() * 300, "research", rec["offer"]["revision"])
                else:
                    get("research", f"/api/upgrade/player-research?sport=nba&book={card['line'].split('book=')[1].split('&')[0]}&id={card['line'].split('id=')[1]}&rev={quote(rec['offer']['revision'])}")
            elif a[0] < 4 and st in (502, 503, 504, "TimeoutError", "ConnectionRefusedError", "ConnectionResetError", "RemoteDisconnected"):
                later(now() + (.45, 3, 7, 12)[a[0]] * (1 + rng.random() * .4), "card", a[0] + 1)
        elif what == "research":
            get("research", f"/api/upgrade/player-research?sport=nba&book={card['line'].split('book=')[1].split('&')[0]}&id={card['line'].split('id=')[1]}&rev={quote(a[0])}")
        elif what == "books":
            if not a:                                                    # news: only when its answer is not a new one
                if now() - read["books"] < fresh:
                    continue
            else:
                later(now() + fresh, "books", 1)
            read["books"] = now()
            get("books", "/api/upgrade/card-lines?sport=nba&prop=" + quote(card["prop"], safe=""))


def main(path, part):
    plan = json.loads(Path(path).read_text())
    rows, seen = [], []
    threading.stack_size(512 * 1024)
    crowd = [threading.Thread(target=member, args=(n, plan, rows, seen), daemon=True) for n in range(part, plan["members"], plan["procs"])]
    time.sleep(max(0, plan["t0"] - time.time()))
    [t.start() for t in crowd]
    for t in crowd:
        t.join(max(0, plan["t0"] + plan["end"] + 60 - time.time()))
    print(json.dumps({"rows": rows, "seen": seen}), flush=True)
    sys.stdout.flush()

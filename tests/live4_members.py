"""Live lines (from the independent check of Dec 25, 2026): members that do what the page does with an open card, also after a failed reading
and on the CS2 board. Past games answered "busy" are asked again as web/v3/splits.js load() does.
Rules read from web/upgrade-hub.js (load, cardMoment, lineMoment, cardRead, hitsSoon, pollHits), web/upgrade.js (loadHits) and web/v3/splits.js."""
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


def member(n, plan, rows, ends):
    rng, t0, end, sport = random.Random(n), plan["t0"], plan["end"], plan["sport"]
    card = plan["cards"][n % len(plan["cards"])]
    v = re.search("[0-9a-f]{24}", plan["etag"]).group(0)
    etag, conn, now = plan["etag"], None, lambda: time.time() - t0
    todo, k = [], 0
    kept, due, held, stuck, fails, busy, research = False, -1, card["rev"], None, 0, 0, True
    hits_at, hits_whole, hits_next, polls = -rng.random() * 45, True, False, False
    poll = plan["poll"]
    books_at = -rng.random() * 30
    news_at, turn = None, 0
    cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{n}", "Accept-Encoding": "br, gzip"}

    def later(at, what, *a):
        nonlocal k
        k += 1
        heapq.heappush(todo, (at, k, what, a))

    def get(kind, path, **head):
        nonlocal conn
        at, t, st, body, tag, code = now(), time.perf_counter(), 0, b"", None, None
        for _ in (0, 1):
            old = conn is not None
            try:
                conn = conn or http.client.HTTPConnection("127.0.0.1", plan["port"], timeout=30)
                conn.request("GET", path, headers={**cookie, **head})
                r = conn.getresponse()
                body, st, tag, code = r.read(), r.status, r.headers.get("ETag"), r.headers.get("Content-Encoding")
                break
            except LOST as e:
                conn, st = None, type(e).__name__
                if not old:
                    break
        rows.append([kind, round(at, 3), round(time.perf_counter() - t, 4), st, len(body), n])
        if kind != "board" and body[:1] not in (b"{", b""):
            body = gzip.decompress(body) if code == "gzip" else brotli.decompress(body)
        return st, body, tag

    def moment(most):                                                     # cardMoment
        nonlocal due
        if due <= now():
            due = now() + rng.random() * most
            later(due, "card", 0)
        else:
            due_new = now() + most
            if due_new < due:
                due = due_new
                later(due, "card", 0)

    def changed(body, live):
        """the board of this page is a newer one"""
        nonlocal news_at, hits_next
        mine = card["id"].encode() in body if live else True
        moved = live and body.count(b'"moved":true') or 0
        if mine and now() > plan["move"] - 1:
            if live:
                if news_at is None:
                    news_at = now()
                moment(plan["line_ms"])
                later(now() + rng.random() * 3, "books")
            else:
                if not on and news_at is None:
                    news_at = now()
                later(now(), "card", 0)
        elif kept:
            moment(30) if live else later(now(), "card", 0)
        if sport == "cs2" and live and (moved or b'"put"' in body) and not hits_next:
            hits_next = True
            later(now() + max(1.5, hits_at + 30 - now()) + rng.random() * 4, "hits", 1)

    on = plan.get("on", True)                                             # False: the released page, only its timed reads
    if on:
        later(rng.random() * 6.5, "ask")
    later(rng.random() * poll, "board")
    later(rng.random() * 30, "books", 1)
    line = f"/api/upgrade/line?sport={sport}&book={card['book']}&id={quote(card['id'])}"
    while todo:
        at, _, what, a = heapq.heappop(todo)
        if at >= end:
            break
        time.sleep(max(0, at - now()))
        if what == "ask":
            st, body, _ = get("stamp", f"/api/upgrade/live?on={sport}")
            fails = 0 if st == 200 else fails + 1
            b = json.loads(body)["b"].get(sport) if st == 200 else None
            if b and b["v"] != v and stuck != v and now() >= busy:
                st, body, _ = get("changes", f"/api/upgrade/live?board={sport}&since={v}")
                if st != 200 or b'"wait"' in body[:60]:
                    busy = now() + 5 + rng.random() * 4
                elif b'"full"' in body[:60]:
                    stuck = v
                elif b'"same"' not in body[:60]:
                    v = json.loads(body)["to"]
                    etag = f'"{v}"'
                    changed(body, True)
            later(now() + min(60, 5 * 2 ** fails) * (1 + rng.random() * .3), "ask")
        elif what == "board":
            st, body, tag = get("board", f"/api/upgrade/board?sport={sport}", **{"If-None-Match": etag})
            if st == 200 and tag:
                v, etag = re.search("[0-9a-f]{24}", tag).group(0), tag
                changed(b"", False)
            elif kept:                                                    # load() with an open card that is still to be read
                later(now(), "card", 0)
            if sport == "cs2" and now() - hits_at >= (45 if hits_whole else 10):
                later(now(), "hits", 0)
            later(now() + (poll if st in (200, 304) else 30), "board")
        elif what == "hits":
            if a[0]:
                hits_next = False
            if now() - hits_at < ((30 if a[0] else 45) if hits_whole else 10):
                continue
            hits_at = now()
            st, body, _ = get("hits", "/api/upgrade/hits")
            if st == 200:
                d = json.loads(body)
                hits_whole = d["complete"] is not False
            if not hits_whole and not polls:
                polls = True
                later(now() + 10.5, "poll")
        elif what == "poll":
            polls = False
            later(now(), "hits", 0)
        elif what == "card":
            if research is None:
                research = False
            st, body, _ = get("line", line)
            if st == 200:
                rec = json.loads(body)["record"]
                rev = rec["offer"]["revision"]
                kept = False
                if rev != held or research is False:
                    if rev != held and news_at is not None:
                        ends.append([n, round(news_at, 2), round(now(), 2)])
                    held = rev
                    turn += 1
                    later(now(), "research", rev, 0, turn)
            elif st in (502, 504, 408) or isinstance(st, str):
                if a[0] < 4:
                    later(now() + (.45, 3, 7, 12)[a[0]] * (1 + rng.random() * .4), "card", a[0] + 1)
                else:
                    kept = True
            else:                                                         # a 503: the card stands on its row and is asked again with the next board
                kept = True
        elif what == "research":
            rev, tried, mine = a
            if mine != turn:                                              # the card has another reading since
                continue
            st, body, _ = get("research", f"/api/upgrade/player-research?sport={sport}&book={card['book']}&id={quote(card['id'])}&rev={quote(rev)}")
            research = st == 200
            if st == 503 and b'"busy"' in body and tried < 4:
                later(now() + 2 ** (tried + 1) * (1 + rng.random()), "research", rev, tried + 1, mine)
        elif what == "books":
            if not a and now() - books_at < 30:
                continue
            if a:
                later(now() + (30 if on else 60), "books", 1)
            books_at = now()
            get("books", f"/api/upgrade/card-lines?sport={sport}&prop=" + quote(card["prop"], safe=""))
    ends.append([n, "state", held != card["rev"], research, kept])


def main(path, part):
    plan = json.loads(Path(path).read_text())
    rows, ends = [], []
    threading.stack_size(512 * 1024)
    crowd = [threading.Thread(target=member, args=(n, plan, rows, ends), daemon=True) for n in range(part, plan["members"], plan["procs"])]
    time.sleep(max(0, plan["t0"] - time.time()))
    [t.start() for t in crowd]
    for t in crowd:
        t.join(max(0, plan["t0"] + plan["end"] + 60 - time.time()))
    print(json.dumps({"rows": rows, "ends": ends}), flush=True)

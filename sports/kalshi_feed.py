"""Kalshi's live price stream for the player props we show (owner, Dec 30, 2026: "Add kalshi").

Kalshi: poll REST only to find markets; read current prices from the WebSocket. One connection, one small child process of the sports
service, public market channels only. It needs a key (SPORTS_KALSHI_KEY_ID + SPORTS_KALSHI_PRIVATE_KEY, a READ ONLY one). Without
both, or with SPORTS_KALSHI_FEED=0, nothing here runs and every reader works as before.

What it may do is a closed list: COMMANDS on CHANNELS over the socket, and the one unsigned REST read this service already makes
(kalshi._events, through the shared kalshi_pace gate). The key signs the handshake and nothing else. There is no order, account or
portfolio call here, and send() refuses anything off the list. A key never enters a log line, an error text, the status or the store.

Prices: a market's `seen` is the moment its OWN message arrived. An open connection never makes a price younger; a quiet market is
asked for again (delete + add with an initial snapshot) and otherwise ages out by the readers' own limits, unchanged. The names, lines
and rules come from REST or the lifecycle channel; every reader puts the market through the parser it already has.

Store: kalshi_feed.db, the newest price per market, written in batches. Read it with read(). It is not the offers store: drain() copies
into that one only with SPORTS_KALSHI_FEED_GRADES=1 (default off), because those prices take part in NBA and NFL letters.
"""
from __future__ import annotations

import base64
import json
import math
import os
import queue
import random
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta, timezone

from . import cache, config, kalshi, net

PATH = "/trade-api/ws/v2"
URL = "wss://external-api-ws.kalshi.com" + PATH
KEY_ID, PRIVATE_KEY = SECRETS = ("SPORTS_KALSHI_KEY_ID", "SPORTS_KALSHI_PRIVATE_KEY")
COMMANDS = frozenset({"subscribe", "update_subscription"})
CHANNELS = frozenset({"ticker", "market_lifecycle_v2"})
ACTIONS = frozenset({"add_markets", "delete_markets"})
# the series whose stat, period and settlement the existing readers already checked. Nothing is added by its name alone.
# NHL and MLB: sports/supplemental_exchanges.SERIES (a test keeps the two equal; that module is too heavy for this process)
SERIES = {**{s: lg for lg in ("nba", "nfl", "wnba") for s in kalshi.SERIES[lg]},
          **dict.fromkeys(("KXNHLPTS", "KXNHLAST", "KXNHLGOAL", "KXNHLSAVE"), "nhl"),
          **dict.fromkeys(("KXMLBKS", "KXMLBHIT", "KXMLBHR", "KXMLBRBI", "KXMLBTB"), "mlb")}
MAX_MARKETS, BATCH = 12000, 250
SEND_GAP_S, FLUSH_S, SCAN_S = .3, 5., 5.
SILENT_S = 30.                          # Kalshi pings every 10 s: neither a message nor a ping in 30 s is a dead connection
REPLY_S = 20.                           # an unanswered subscribe
QUIET_S = 300.                          # a market with no message in this long is asked for again (the board shows 15 minutes)
KEEP_S = 86400.
RECHECK_S, AFTER_BREAK_S, EMPTY_S = 6 * 3600., 1800., 86400.
FIND_GAP_S = 20.                        # at most three discovery reads a minute, behind the shared gate
WAIT = {"limited": (30., 900.), "key": (900., 3600.), "other": (2., 300.)}
SPOOL, CATALOGUE = "kalshi_feed.db", "kalshi_series.json"
STATE_FRESH_S = 60.
_WANTED = re.compile(r'"(?:market_ticker|event_ticker|series_ticker)"\s*:\s*"(KX[A-Z0-9]+)')
_HEAD = re.compile(r'"(type|sid|seq|id)"\s*:\s*("?)([A-Za-z0-9_]+)\2')
_NUM = re.compile(r"\d{1,12}(\.\d{1,6})?")
KEEP = ("ticker", "event_ticker", "yes_sub_title", "floor_strike", "strike_type", "market_type", "status", "open_time", "close_time",
        "occurrence_datetime", "expected_expiration_time", "result", "volume_fp", "volume_24h_fp", "open_interest_fp")


class Refused(RuntimeError):
    """Off the closed list."""


class Broken(RuntimeError):
    """This connection is over. The label is one of ours, never the source's text."""
    def __init__(self, label, kind="other", wait=None):
        super().__init__(label)
        self.label, self.kind, self.wait = label, kind, wait


def on(env=None):
    return (os.environ if env is None else env).get("SPORTS_KALSHI_FEED", "1").strip().lower() not in ("0", "false", "off", "no")


def has_key(env=None):
    env = os.environ if env is None else env
    return all((env.get(k) or "").strip() for k in SECRETS)


def grades_on(env=None):
    """Fresher Kalshi prices in the offers store: they move NBA and NFL letters, so this is the owner's switch, off by default."""
    return (os.environ if env is None else env).get("SPORTS_KALSHI_FEED_GRADES") == "1"


# ------------------------------------------------------------------------------------------------------------- the key
class Signer:
    """Signs `<ms>GET/trade-api/ws/v2`, the handshake, and has no way to sign anything else. Ed25519 or RSA-PSS, by the key itself."""
    __slots__ = ("_id", "_sign")

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self._id = (env.get(KEY_ID) or "").strip()
        pem = (env.get(PRIVATE_KEY) or "").strip().strip("\"'").replace("\\r", "").replace("\\n", "\n").strip()
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
            if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", self._id):
                raise ValueError
            key = serialization.load_pem_private_key((pem + "\n").encode("ascii"), password=None)
            if isinstance(key, ed25519.Ed25519PrivateKey):
                self._sign = key.sign
            elif isinstance(key, rsa.RSAPrivateKey):
                pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH)
                self._sign = lambda raw: key.sign(raw, pss, hashes.SHA256())
            else:
                raise ValueError
        except Exception:                               # noqa: BLE001 - the parser's own text can quote the input
            raise Broken("the key cannot be read", "key") from None

    def __repr__(self):
        return "<kalshi key>"

    def headers(self, now=None):
        stamp = str(int((time.time() if now is None else now) * 1000))
        return [f"KALSHI-ACCESS-KEY: {self._id}", f"KALSHI-ACCESS-TIMESTAMP: {stamp}",
                "KALSHI-ACCESS-SIGNATURE: " + base64.b64encode(self._sign((stamp + "GET" + PATH).encode())).decode()]


# ----------------------------------------------------------------------------------------------------------- the store
def _path():
    return config.DATA_DIR / SPOOL


def _open(path=None):
    path = path or _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=OFF")               # a cache: a crash costs one refresh
    con.execute("CREATE TABLE IF NOT EXISTS market(ticker TEXT PRIMARY KEY, league TEXT NOT NULL, series TEXT NOT NULL, doc TEXT NOT NULL, "
                "bid TEXT, ask TEXT, bid_size TEXT, ask_size TEXT, seen REAL) WITHOUT ROWID")
    con.execute("CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1), doc TEXT NOT NULL)")
    return con


def status(now=None):
    """Counts, ages and our own fixed words. {} while the feed has never run."""
    out = {"on": on(), "key": has_key(), "grades": grades_on()}
    try:
        if not _path().exists():
            return out
        with closing(sqlite3.connect(_path().resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
            row = con.execute("SELECT doc FROM state WHERE id=1").fetchone()
        doc = json.loads(row[0]) if row else {}
    except (sqlite3.Error, OSError, ValueError):
        return dict(out, state="unreadable")
    now = time.time() if now is None else now
    age = now - (doc.get("at") or 0)
    if not out["on"]:
        doc["state"] = "off"
    elif not -5 <= age <= STATE_FRESH_S:                # the key itself is only in the service and its one child: other jobs go by the age
        doc["state"] = "stopped"
    return {**out, **doc, "written_age_s": round(age)}


def read(leagues, now=None, max_age=900.):
    """-> (state, [market in REST's own field names + league, series, seen]) priced within max_age. A stopped feed's prices leave by age."""
    now = time.time() if now is None else now
    st = status(now)
    if st.get("state") in (None, "off", "unreadable"):
        return st.get("state") or "off", []
    out = []
    try:
        with closing(sqlite3.connect(_path().resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
            q = con.execute(f"SELECT league, series, doc, bid, ask, bid_size, ask_size, seen FROM market WHERE seen > ? AND seen <= ? AND league IN "
                            f"({','.join('?' * len(leagues))}) LIMIT {MAX_MARKETS}", (now - max_age, now + 1, *leagues))
            for lg, series, doc, bid, ask, bs, as_, seen in q:
                b, a = float(bid), float(ask)
                out.append(dict(json.loads(doc), league=lg, series=series, seen=min(seen, now), yes_bid_dollars=f"{b:.4f}", yes_ask_dollars=f"{a:.4f}",
                                no_ask_dollars=f"{1 - b:.4f}", no_bid_dollars=f"{1 - a:.4f}",   # one book: buying NO is the other side of YES
                                yes_bid_size_fp=bs, yes_ask_size_fp=as_, no_ask_size_fp=bs, no_bid_size_fp=as_))
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return "unreadable", []
    return st["state"], out


_BODY, _BODY_LOCK = {"at": 0., "made": b""}, threading.Lock()


def live_body(now=None):
    """The NBA and NFL prices for the web service's Kalshi tab, made at most once in 20 seconds however often it is asked."""
    now = time.time() if now is None else now
    with _BODY_LOCK:
        if not 0 <= now - _BODY["at"] < 20:
            state, rows = read(("nba", "nfl"), now)
            keep = ("league", "series", "ticker", "event_ticker", "yes_sub_title", "floor_strike", "status", "yes_ask_dollars", "no_ask_dollars",
                    "occurrence_datetime", "expected_expiration_time", "seen")
            doc = {"at": now, "state": state, "markets": [{k: m[k] for k in keep if m.get(k) is not None} for m in rows]}
            _BODY.update(at=now, made=json.dumps(doc, separators=(",", ":")).encode())
        return _BODY["made"]


def events(markets):
    """The same markets as REST's events with nested markets, the shape of the existing parsers."""
    out = {}
    for m in markets:
        ev = out.setdefault(m["event_ticker"], {"event_ticker": m["event_ticker"], "series_ticker": m["series"], "sub_title": m.get("sub_title"), "markets": []})
        ev["markets"].append(m)
    return list(out.values())


# ------------------------------------------------------------------------------------------------------------ one market
class Market:
    __slots__ = ("series", "league", "doc", "bid", "ask", "bid_size", "ask_size", "seen", "ts", "asked", "added", "saved", "told", "changed")

    def __init__(self, series, doc, added):
        self.series, self.league, self.doc, self.added = series, SERIES[series], doc, added
        self.bid = self.ask = self.bid_size = self.ask_size = self.told = None
        self.seen = self.ts = self.asked = self.saved = self.changed = 0.

    def forget(self):
        self.bid = self.ask = self.bid_size = self.ask_size = None
        self.seen = 0.


def _iso(ts):
    ts = ts / 1000 if type(ts) in (int, float) and ts > 1e11 else ts        # seconds in the docs; milliseconds read the same
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if type(ts) in (int, float) and 0 < ts < 4e9 else None


def _price(v):
    """'0.0000' (nobody bids) to '1.0000' (nobody offers); None = not a price."""
    v = str(v) if type(v) in (str, int, float) else ""
    return v if _NUM.fullmatch(v) and float(v) <= 1 else None


def _size(v):
    v = str(v) if type(v) in (str, int, float) else ""
    return v if _NUM.fullmatch(v) else None


class Feed:
    """The state behind one connection. No network in here but send(), so every rule can be tested by handing it messages."""

    def __init__(self, path=None, clock=time.time):
        self.clock, self.path = clock, path
        self.book, self.dirty, self.gone = {}, set(), set()
        self.read_at, self.titles = {}, {}              # series -> its last complete REST read; event -> "AAA vs BBB"
        self.due = {}                                   # series -> when to read it again
        self.pending, self.live = deque(), set()        # to subscribe; subscribed
        self.sid, self.seq, self.sent, self.out, self.parts, self.refused = None, {}, {}, deque(), deque(), 0
        self.ws, self.next_id, self.last_send, self.last_frame = None, 0, 0., 0.
        self.n = dict.fromkeys(("messages", "prices", "unknown", "malformed", "older", "gaps", "connections", "asked_again", "writes"), 0)
        self.state, self.error, self.since, self.broke_at, self.up_at = "starting", None, clock(), clock(), 0.
        self.flushed, self.scanned, self.no_lifecycle = 0., 0., False

    # ---- markets
    def load(self):
        """The markets of the last run: after a restart the socket is asked at once and REST only when a series is due."""
        now = self.clock()
        with closing(_open(self.path)) as con, con:
            for t, series, doc in con.execute("SELECT ticker, series, doc FROM market"):
                if series in SERIES:
                    m = self.book[t] = Market(series, json.loads(doc), 0.)
                    self.titles[m.doc["event_ticker"]] = m.doc.get("sub_title")
            row = con.execute("SELECT doc FROM state WHERE id=1").fetchone()
        old = json.loads(row[0]) if row else {}
        self.read_at = {s: t for s, t in (old.get("series") or {}).items() if s in SERIES and 0 < t <= now}
        self.prune(now)

    def prune(self, now):
        floor = (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=1)).date().isoformat()
        for t in [t for t, m in self.book.items() if (kalshi.event_date(m.doc["event_ticker"]) or "") < floor]:
            self.drop(t)

    def drop(self, ticker):
        if self.book.pop(ticker, None):
            self.gone.add(ticker)
            self.dirty.discard(ticker)
            if ticker in self.live:
                self.live.discard(ticker)
                self.out.append(("delete_markets", [ticker]))

    def put(self, series, raw, title, now, at=math.inf):
        """One market's description, from REST or the lifecycle channel. A changed line, name or game drops the price read under the old one."""
        ticker, event = raw.get("ticker"), raw.get("event_ticker")
        if (not isinstance(ticker, str) or not isinstance(event, str) or not ticker.startswith(event + "-") or not event.startswith(series + "-")
                or len(ticker) > 96 or not kalshi.event_date(event)):
            self.n["malformed"] += 1
            return
        doc = {k: raw[k] for k in KEEP if raw.get(k) is not None}
        doc["sub_title"] = title
        m = self.book.get(ticker)
        if m is None:
            if len(self.book) >= MAX_MARKETS:
                self.n["over_cap"] = self.n.get("over_cap", 0) + 1
                return
            m = self.book[ticker] = Market(series, doc, now)
            self.gone.discard(ticker)
            self.pending.append(ticker)
        elif m.changed > at:
            return                                      # the list is older than what the lifecycle channel said since
        elif m.doc != doc:
            same = all(m.doc.get(k) == doc.get(k) for k in ("yes_sub_title", "floor_strike", "strike_type", "event_ticker", "status"))
            m.doc = doc
            if not same:
                m.forget()
                self.ask_again([ticker])
        else:
            return
        self.dirty.add(ticker)

    def found(self, series, evs, at):
        """A complete REST list of one series: new markets come in, those it no longer lists leave (unless they are newer than the list)."""
        now, listed = self.clock(), set()
        for ev in evs:
            title = ev.get("sub_title") if isinstance(ev.get("sub_title"), str) else None
            if title:
                self.titles[ev.get("event_ticker")] = title
            for m in ev["markets"]:
                if kalshi.same_event(ev, m) and m.get("status") in ("active", "inactive", "initialized"):
                    listed.add(m.get("ticker"))
                    self.put(series, dict(m, event_ticker=ev.get("event_ticker")), title, now, at)
        for t in [t for t, m in self.book.items() if m.series == series and t not in listed and m.added <= at]:
            self.drop(t)
        self.read_at[series] = at
        self.due[series] = at + (EMPTY_S if not listed else 3600. if self.no_lifecycle else RECHECK_S)
        self.prune(now)

    def next_read(self):
        """The series to read over REST now, or None. After a break the lifecycle messages in between are unknown: 30 minutes, not 6 hours."""
        now = self.clock()
        s = min(SERIES, key=lambda s: self.due.get(s, self.read_at.get(s, 0) + RECHECK_S if s in self.read_at else 0))
        return s if self.due.get(s, self.read_at.get(s, 0) + RECHECK_S if s in self.read_at else 0) <= now else None

    def recheck(self, series=None):
        for s in [series] if series else list(self.read_at):
            soon = self.read_at.get(s, 0) + AFTER_BREAK_S
            self.due[s] = min(self.due.get(s, soon), soon)

    # ---- the socket's side
    def connected(self, ws):
        now = self.clock()
        if now - self.broke_at > 60:
            self.recheck()
        self.ws, self.sid, self.seq, self.sent, self.out, self.parts, self.refused = ws, None, {}, {}, deque(), deque(), 0
        self.live.clear()
        self.pending = deque(sorted(self.book, key=lambda t: kalshi.event_date(self.book[t].doc["event_ticker"])))
        self.state, self.error, self.since, self.last_frame, self.up_at = "connecting", None, now, now, now
        self.n["connections"] += 1
        self.send("subscribe", {"channels": ["market_lifecycle_v2"]})

    def disconnected(self, label, state="waiting"):
        if self.ws is not None:
            self.broke_at = self.clock()
        self.ws, self.sid = None, None
        self.live.clear()
        self.state, self.error, self.since = state, label, self.clock()

    def send(self, cmd, params):
        """The only way out. Public price channels, by name; for prices always with the markets named (without them: the whole exchange)."""
        channels, action = params.get("channels"), params.get("action")
        if (cmd not in COMMANDS or set(params) - {"channels", "market_tickers", "send_initial_snapshot", "skip_ticker_ack", "sid", "action"}
                or (cmd == "subscribe" and (not channels or set(channels) - CHANNELS or ("ticker" in channels and not params.get("market_tickers"))))
                or (cmd == "update_subscription" and (action not in ACTIONS or not params.get("market_tickers") or "channels" in params))):
            raise Refused("not on the list of public price commands")
        self.next_id += 1
        self.sent[self.next_id] = (cmd, self.clock(), action, params.get("market_tickers"))
        self.last_send = self.clock()
        self.ws.send(json.dumps({"id": self.next_id, "cmd": cmd, "params": params}, separators=(",", ":")))

    def ask_again(self, tickers):
        """A fresh snapshot of markets already subscribed: Kalshi sends a price only when it changes."""
        t = [t for t in tickers if t in self.live]
        if t:
            now = self.clock()
            for x in t:
                self.book[x].asked = now
            self.n["asked_again"] += len(t)
            self.out.append(("delete_markets", t))
            self.out.append(("add_markets", t))

    def pump(self):
        """At most one command per turn. The first names the subscription; the rest join it."""
        now = self.clock()
        if self.ws is None or now - self.last_send < SEND_GAP_S:
            return
        for i, (cmd, at, _, tickers) in list(self.sent.items()):
            if now - at > REPLY_S:
                if cmd == "subscribe" and tickers:
                    raise Broken("a subscription was not answered")
                self.no_lifecycle = self.no_lifecycle or cmd == "subscribe"
                del self.sent[i]                        # an update may stay unanswered: the prices themselves show that it worked
        if self.sid == 0:
            return                                      # asked; the reply gives the subscription's number
        if self.sid and self.out:
            action, tickers = self.out.popleft()
            tickers = [t for t in tickers if action == "delete_markets" or t in self.book]
            if tickers:
                self.send("update_subscription", {"sid": self.sid, "market_tickers": tickers, "action": action,
                                                  **({"send_initial_snapshot": True} if action == "add_markets" else {})})
            return
        batch = [t for t in self.parts.popleft() if t in self.book] if self.parts else []
        while not batch and self.pending:
            while self.pending and len(batch) < BATCH:
                t = self.pending.popleft()
                if t in self.book and t not in self.live:
                    batch.append(t)
        if not batch:
            return
        self.live.update(batch)
        for t in batch:
            self.book[t].asked = now
        if self.sid is None:
            self.send("subscribe", {"channels": ["ticker"], "market_tickers": batch, "send_initial_snapshot": True, "skip_ticker_ack": True})
            self.sid = 0
        else:
            self.send("update_subscription", {"sid": self.sid, "market_tickers": batch, "action": "add_markets", "send_initial_snapshot": True})

    def _no(self, cmd, action, tickers, code):
        """A refused command. One market Kalshi no longer knows refuses its whole batch: the halves are tried until it is alone."""
        self.refused += 1
        self.n["refused"] = self.n.get("refused", 0) + 1
        self.error = f"Kalshi refused a command (code {code})"
        if self.refused > 40:
            raise Broken(self.error)
        if cmd == "subscribe" and not tickers:
            self.no_lifecycle = True                    # without the markets' own news the lists are read hourly
        elif cmd is None:
            raise Broken(self.error)
        elif action != "delete_markets":
            if cmd == "subscribe":
                self.sid = None
            self.live.difference_update(tickers)
            half = len(tickers) // 2
            self.parts.extend(x for x in (tickers[:half], tickers[half:]) if x and half)

    def message(self, raw):
        """One text frame."""
        now = self.last_frame = self.clock()
        self.n["messages"] += 1
        head = {}
        for k, _, v in _HEAD.findall(raw[:200]):
            head.setdefault(k, v)
        kind = head.get("type")
        if kind in ("market_lifecycle_v2", "event_lifecycle"):
            hit = _WANTED.search(raw)                   # the channel carries the whole exchange: ours are picked before parsing
            if not hit or hit[1] not in SERIES:
                self._sequence(head.get("sid"), head.get("seq"), None)
                return
        if kind == "ok":                                # it lists every market of the subscription; nothing in it is needed
            self.sent.pop(int(head["id"]) if head.get("id", "").isdigit() else None, None)
            self._sequence(head.get("sid"), head.get("seq"), None)
            return
        try:
            doc = json.loads(raw)
            msg = doc.get("msg")
            kind = doc.get("type")
        except (ValueError, AttributeError, RecursionError):
            self.n["malformed"] += 1
            return
        if kind == "error":
            cmd, _, action, tickers = self.sent.pop(doc.get("id"), (None, 0., None, None))
            code = msg.get("code") if isinstance(msg, dict) and type(msg.get("code")) is int else 0
            return self._no(cmd, action, tickers, code)
        if not isinstance(msg, dict):
            self.n["malformed"] += 1
        elif kind == "subscribed":
            self.sent.pop(doc.get("id"), None)
            if msg.get("channel") == "ticker" and type(msg.get("sid")) is int:
                self.sid, self.state, self.since = msg["sid"], "live", now
        else:
            self._sequence(doc.get("sid"), doc.get("seq"), kind)
            if kind == "ticker":
                if not self.sid and type(doc.get("sid")) is int:        # the price names its subscription even if the reply did not come
                    self.sid, self.state, self.since = doc["sid"], "live", now
                    self.sent = {i: c for i, c in self.sent.items() if not (c[0] == "subscribe" and c[3])}
                self._ticker(msg, now)
            elif kind == "market_lifecycle_v2":
                self._lifecycle(msg, now)
            elif kind == "event_lifecycle" and isinstance(msg.get("event_ticker"), str) and isinstance(msg.get("subtitle"), str):
                self.titles[msg["event_ticker"]] = msg["subtitle"]

    def _sequence(self, sid, seq, _kind):
        """A skipped number is a missed message: ask every price again; the markets' own changes are read again from REST."""
        try:
            sid, seq = int(sid), int(seq)
        except (TypeError, ValueError):
            return                                      # the ticker page shows no number: nothing to compare
        last, self.seq[sid] = self.seq.get(sid), seq
        if last is None or seq == last + 1:
            return
        self.n["gaps"] += 1
        if sid == self.sid:
            live = sorted(self.live)
            for i in range(0, len(live), BATCH):
                self.ask_again(live[i:i + BATCH])
        else:
            self.recheck()

    def _ticker(self, msg, now):
        m = self.book.get(msg.get("market_ticker"))
        if m is None:
            self.n["unknown"] += 1
            return
        bid, ask = _price(msg.get("yes_bid_dollars")), _price(msg.get("yes_ask_dollars"))
        if bid is None or ask is None:
            self.n["malformed"] += 1
            return
        ts = msg.get("ts_ms")
        ts = ts / 1000 if type(ts) in (int, float) and math.isfinite(ts) else 0.
        if ts and ts < m.ts:
            self.n["older"] += 1
            return
        m.ts = max(m.ts, ts)
        m.bid, m.ask, m.bid_size, m.ask_size, m.seen = bid, ask, _size(msg.get("yes_bid_size_fp")), _size(msg.get("yes_ask_size_fp")), now
        self.n["prices"] += 1
        # both sums are counted twice on this channel against REST (docs): the store keeps REST's number
        for k in ("volume_fp", "open_interest_fp"):
            v = _size(msg.get(k))
            if v is not None:
                m.doc[k] = f"{float(v) / 2:.2f}"
        self.dirty.add(msg["market_ticker"])

    def _lifecycle(self, msg, now):
        ticker, what = msg.get("market_ticker"), msg.get("event_type")
        if not isinstance(ticker, str):
            return
        series = ticker.split("-", 1)[0]
        if series not in SERIES:
            return
        m = self.book.get(ticker)
        if what in ("determined", "settled"):
            self.drop(ticker)
        elif what == "created":
            x = msg.get("additional_metadata") if isinstance(msg.get("additional_metadata"), dict) else {}
            event = x.get("event_ticker") or ticker.rsplit("-", 2)[0]
            if m is None:
                opened = msg.get("open_ts")
                opened = opened / 1000 if type(opened) in (int, float) and opened > 1e11 else opened
                self.put(series, dict({k: x.get(k) for k in ("yes_sub_title", "floor_strike", "strike_type")}, ticker=ticker, event_ticker=event, market_type="binary",
                                      status="active" if type(opened) in (int, float) and opened <= now else "initialized", open_time=_iso(opened),
                                      close_time=_iso(msg.get("close_ts")), expected_expiration_time=_iso(x.get("expected_expiration_ts"))), self.titles.get(event), now)
                if not self.titles.get(event):
                    self.recheck(series)                # its two teams are only on the event
        elif m is None:
            self.recheck(series)                        # ours, and unknown: the next REST list settles it
        elif what in ("activated", "deactivated"):
            self.put(series, dict(m.doc, status="active" if what == "activated" else "inactive"), m.doc.get("sub_title"), now)
            m.changed = now
        elif what == "close_date_updated" and _iso(msg.get("close_ts")):
            self.put(series, dict(m.doc, close_time=_iso(msg["close_ts"])), m.doc.get("sub_title"), now)
            m.changed = now
        elif what == "metadata_updated":
            x = {k: v for k, v in {**(msg.get("additional_metadata") or {}), **msg}.items() if k in ("yes_sub_title", "floor_strike", "strike_type") and v is not None}
            self.put(series, {**m.doc, **x}, m.doc.get("sub_title"), now)
            m.changed = now

    def tick(self):
        now = self.clock()
        if self.ws is not None:
            if now - self.last_frame > SILENT_S:
                raise Broken("no message and no ping in 30 seconds")
            if now - self.scanned >= SCAN_S and self.sid:
                self.scanned = now
                if not self.out:
                    old = sorted((max(m.seen, m.asked), t) for t, m in self.book.items() if t in self.live and now - max(m.seen, m.asked) > QUIET_S)
                    self.ask_again([t for _, t in old[:BATCH]])
            self.pump()
        if now - self.flushed >= FLUSH_S:
            self.flush()

    # ---- the store's side
    def flush(self):
        now = self.flushed = self.clock()
        rows = []
        for t in self.dirty:
            m = self.book[t]
            told = (m.bid, m.ask, m.bid_size, m.ask_size, m.doc.get("status"), m.doc.get("floor_strike"), m.doc.get("yes_sub_title"), m.doc.get("close_time"), m.doc.get("sub_title"))
            if told != m.told or m.seen - m.saved >= 60:    # the same price again: its new time once a minute
                m.told, m.saved = told, m.seen
                rows.append((t, m.league, m.series, json.dumps(m.doc, separators=(",", ":")), m.bid, m.ask, m.bid_size, m.ask_size, m.seen or None))
        try:
            with closing(_open(self.path)) as con, con:
                con.executemany("INSERT OR REPLACE INTO market VALUES(?,?,?,?,?,?,?,?,?)", rows)
                con.executemany("DELETE FROM market WHERE ticker=?", [(t,) for t in self.gone])
                con.execute("INSERT OR REPLACE INTO state VALUES(1,?)", (json.dumps(self.summary(now)),))
        except (sqlite3.Error, OSError):
            for t, *_ in rows:                          # tried again with the next batch
                self.book[t].told = None
            self.n["write_errors"] = self.n.get("write_errors", 0) + 1
            return
        self.n["writes"] += len(rows)
        self.dirty.clear()
        self.gone.clear()

    def summary(self, now):
        leagues = {}
        for m in self.book.values():
            row = leagues.setdefault(m.league, {"markets": 0, "priced_15m": 0})
            row["markets"] += 1
            row["priced_15m"] += now - m.seen <= 900
        return {"at": round(now, 1), "state": self.state, "since": round(self.since), "error": self.error, "leagues": leagues, "subscribed": len(self.live),
                "waiting": len(self.pending), "last_message_age_s": round(now - self.last_frame) if self.last_frame else None, "counts": dict(self.n),
                "series": {s: round(t) for s, t in self.read_at.items()}}


# ---------------------------------------------------------------------------------------------------------- the network
def dial(url, headers):
    """One handshake. No redirect (it would carry the key elsewhere), no proxy guesswork, and only Kalshi's own host or this machine."""
    import websocket
    if url != URL and not re.fullmatch(r"ws://127\.0\.0\.1:\d+" + re.escape(PATH), url):
        raise Refused("not Kalshi's price stream")
    try:
        ws = websocket.create_connection(url, header=headers, timeout=15, redirect_limit=0, suppress_origin=True, enable_multithread=False)
        if ws.getstatus() != 101:
            ws.close(timeout=1)
            raise Broken("no price stream at that address")
        ws.settimeout(.3)
        return ws
    except websocket.WebSocketBadStatusException as e:
        code = e.status_code
        after = net.retry_after_s({str(k).lower(): v for k, v in (e.resp_headers or {}).items()}.get("retry-after"))
        if code in (401, 403):
            raise Broken("Kalshi refused the key", "key") from None
        raise Broken(f"no connection (HTTP {code})" if code != 429 else "too many connection attempts", "limited" if code == 429 else "other", after) from None
    except (websocket.WebSocketException, OSError, ValueError):
        raise Broken("no connection") from None


def pause(kind, failures, asked=None, rand=random.random):
    """Doubling waits with jitter. Kalshi's own Retry-After is a floor, never shortened."""
    low, high = WAIT[kind]
    return max(asked or 0., min(high, low * 2 ** min(failures, 12)) * (.75 + .5 * rand()))


def catalogue_due(now=None):
    try:
        return (time.time() if now is None else now) - (config.DATA_DIR / CATALOGUE).stat().st_mtime > 86400
    except OSError:
        return True


def save_catalogue():
    """Once a day: which sports series exist, by ticker and title. For people to read (admin route) - a new one is shown only after its
    rules were compared with our stat and it was added to SERIES by hand. -> seconds to rest."""
    path = config.DATA_DIR / CATALOGUE
    try:
        rows = net.get_json(f"{kalshi.API}/series", params={"category": "Sports"}, tries=1)["series"]
        doc = [{"ticker": str(r["ticker"])[:40], "title": str(r.get("title") or "")[:120], "tags": [str(t)[:30] for t in (r.get("tags") or [])[:4]],
                "used": r["ticker"] in SERIES} for r in rows[:20000]]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"at": round(time.time()), "series": doc}, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
        return FIND_GAP_S
    except net.HttpError as e:
        return max(600., min(3600., (e.not_before or 0) - time.time() + 30))
    except Exception:                                   # noqa: BLE001 - only a list for people
        return 3600.


def catalogue():
    try:
        return json.loads((config.DATA_DIR / CATALOGUE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"at": None, "series": []}


def _my_turn(oldest, now=None):
    """The props job reads the prices behind today's letters through the same gate: this one goes after it. Not within ten minutes of a 429,
    not while that job waits for its turn; a list more than two hours late waits for the hold only."""
    from . import kalshi_pace, kalshi_window
    now = time.time() if now is None else now
    gate = kalshi_pace.status()
    last = gate.get("last_limit")
    if gate.get("state") != "observed" or gate.get("hold_s") or type(last) not in (int, float):
        return False
    return now - oldest > RECHECK_S + 7200 or (now - last >= 600 and not kalshi_window.waiting({}, now))


def _find(wanted, done, stop):
    """The REST side, in its own thread so that a waiting gate never stops the socket. One series a turn. What the props job read
    lately is used as it is. A hold or a refusal is waited out before the next series is asked."""
    began = time.time()
    while not stop.is_set():
        try:
            series, oldest = wanted.get(timeout=1)
        except queue.Empty:
            if catalogue_due() and _my_turn(began):
                stop.wait(save_catalogue())
            continue
        rest = .1
        try:
            at = cache.saved_at("kalshi:events", series)
            evs = cache.get("kalshi:events", series) if at and at >= oldest else None
            if evs is None and not _my_turn(oldest if oldest > 1 else began):
                done.put((series, None, None, 60.))
                stop.wait(FIND_GAP_S)
                continue
            if evs is None:
                at, rest = time.time(), FIND_GAP_S
                evs = kalshi._events(series)
                cache.put("kalshi:events", series, evs)
            done.put((series, evs, at, None))
        except net.HttpError as e:
            rest = max(120., min(3600., (e.not_before or 0) - time.time() + 30))
            done.put((series, None, None, rest))
        except Exception:                               # noqa: BLE001 - an unreadable list changes nothing and is asked again later
            done.put((series, None, None, 1800.))
        stop.wait(rest)


def run(url=URL, env=None, stop=None, feed=None, find=True):
    """Until stop: connect, read, write, and on any break wait longer each time."""
    import websocket
    stop, feed = stop or threading.Event(), feed or Feed()
    feed.load()
    wanted, done, asked = queue.Queue(1), queue.Queue(), None
    if find:
        threading.Thread(target=_find, args=(wanted, done, stop), daemon=True, name="kalshi-find").start()
    failures, again = 0, 0.

    def aside():
        nonlocal asked
        while not done.empty():
            series, evs, at, wait = done.get()
            asked = None
            if evs is None:
                feed.due[series] = time.time() + wait
            else:
                feed.found(series, evs, at)
        if find and asked is None and (asked := feed.next_read()):
            wanted.put((asked, feed.read_at.get(asked, 0) + 1))

    while not stop.is_set():
        aside()
        if time.time() < again:
            feed.tick()
            stop.wait(min(1., max(.02, again - time.time())))
            continue
        ws = None
        try:
            ws = dial(url, Signer(env).headers())
            feed.connected(ws)
            while not stop.is_set():
                aside()
                feed.tick()
                try:
                    op, frame = ws.recv_data_frame(control_frame=True)   # a ping is answered inside
                except websocket.WebSocketTimeoutException:
                    continue
                if op == websocket.ABNF.OPCODE_CLOSE:
                    raise Broken("Kalshi closed the connection")
                feed.last_frame = time.time()
                if op == websocket.ABNF.OPCODE_TEXT:
                    feed.message(frame.data.decode("utf-8", "replace"))
        except Broken as e:
            label, kind, wait = e.label, e.kind, e.wait
        except (websocket.WebSocketException, OSError):
            label, kind, wait = "the connection broke", "other", None
        finally:
            if ws is not None:
                try:
                    ws.close(timeout=1)
                except Exception:                       # noqa: BLE001 - it is over either way
                    pass
        if stop.is_set():
            break
        lasted = feed.ws is not None and time.time() - feed.up_at > 300
        failures = 0 if lasted else failures
        again = time.time() + pause(kind, failures, wait)
        failures += 1
        feed.disconnected(label, "key refused" if kind == "key" else "waiting")
        feed.flush()
    feed.disconnected(None, "stopped")
    feed.flush()


# ---------------------------------------------------------------------------------------------------- the service's side
def supervise(stop, env=None, argv=None, cap_mb=160., every=10.):
    """The service's thread: one low-priority child while the switch and the key are there. It is started again after an exit, later each time."""
    import subprocess
    from . import scheduler
    env = os.environ if env is None else env
    p, started, failures, again = None, 0., 0, 0.
    try:
        while True:
            now = time.time()
            if p is not None and p.poll() is not None:
                failures = 0 if now - started > 3600 else failures + 1
                p, again = None, now + min(1800, 30 * 2 ** min(failures, 6))
            if p is not None and (scheduler.rss_mb(p.pid) or 0) > cap_mb:
                print("kalshi feed: over its memory limit, started again", file=sys.stderr, flush=True)
                p.terminate()
            elif p is None and now >= again and on(env) and has_key(env):
                kw = {"preexec_fn": scheduler._posix_child_setup} if os.name == "posix" else {}
                p, started = subprocess.Popen(argv or [sys.executable, "-m", "sports.kalshi_feed"], stdin=subprocess.DEVNULL,
                                              env=dict(env, OPENBLAS_NUM_THREADS="1", MALLOC_ARENA_MAX="2"), **kw), now
            if stop.wait(every):
                return
    finally:
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


def main():
    import signal
    if not (on() and has_key()):
        return 0
    stop, parent = threading.Event(), os.getppid()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    def orphan():
        while not stop.wait(15):
            if os.getppid() != parent:
                stop.set()
    threading.Thread(target=orphan, daemon=True).start()
    try:
        run(stop=stop)
    except Exception as e:                              # noqa: BLE001 - the type alone: a text could hold a header
        print(f"kalshi feed stopped: {type(e).__name__}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

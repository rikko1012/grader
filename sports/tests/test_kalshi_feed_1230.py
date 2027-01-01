"""Kalshi's live price stream (sports/kalshi_feed.py) against a fake server on this machine. Every name, ticker, id and key is made up."""
import base64
import io
import asyncio
import json
import logging
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
import tracemalloc
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from sports import cache, config, kalshi, kalshi_feed as kf, net, scheduler
from sports.tests.kalshi_fake_server import KEY, FakeKalshi, event, tickers

DAY = datetime.now(timezone.utc) + timedelta(days=1)
GAME = DAY.strftime("%y%b%d").upper() + "NYKBOS"


class Plain:
    """Stands for the signature where the test is about something else."""
    def __init__(self, env=None):
        pass

    def headers(self, now=None):
        return ["KALSHI-ACCESS-KEY: " + KEY, "KALSHI-ACCESS-TIMESTAMP: 1", "KALSHI-ACCESS-SIGNATURE: x"]


@pytest.fixture
def store(tmp_path, monkeypatch):
    AT[0] = None
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CACHE_DB", tmp_path / "cache.db")
    for k in ("SPORTS_KALSHI_FEED", "SPORTS_KALSHI_FEED_GRADES", *kf.SECRETS):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(kf.KEYED, "1")           # a worker: no key, but the service's yes (without it: test_kalshi_key_removed_1231)
    return tmp_path


def feed(clock=time.time, n=4, series="KXNBAPTS"):
    f = kf.Feed(clock=clock)
    f.found(series, [event(series, GAME, n)], clock())
    return f


class Wire:
    def __init__(self):
        self.sent = []

    def send(self, raw):
        self.sent.append(json.loads(raw))


AT = [None]                                     # the last clock a test made: the exchange's clock runs with it


def tick(ticker, bid="0.4400", ask="0.4600", **more):
    return json.dumps({"type": "ticker", **{k: more.pop(k, d) for k, d in (("sid", 7), ("seq", None), ("sending_ts_ms", None))},
                       "msg": dict({"market_ticker": ticker, "yes_bid_dollars": bid, "yes_ask_dollars": ask, "yes_bid_size_fp": "10.00",
                                    "yes_ask_size_fp": "12.00", "volume_fp": "40.00", "open_interest_fp": "20.00", "ts_ms": int((AT[0] or time.time()) * 1000)}, **more)})


def news(ticker, what, **more):
    return json.dumps({"type": "market_lifecycle_v2", "sid": 3, "msg": dict({"market_ticker": ticker, "event_type": what}, **more)})


def joined(clock=None, n=4, series="KXNBAPTS"):
    """A feed whose subscription is confirmed, without a socket."""
    now = clock or Clock()
    f, w = feed(now, n, series), Wire()
    f.connected(w)
    now.t += 1
    f.pump()
    f.message(json.dumps({"id": w.sent[0]["id"], "type": "subscribed", "msg": {"channel": "market_lifecycle_v2", "sid": 3}}))
    f.message(json.dumps({"id": w.sent[1]["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 7}}))
    return f, w, now


class Clock:
    def __init__(self):
        self.t = time.time()

    @property
    def t(self):
        return AT[0]

    @t.setter
    def t(self, value):
        AT[0] = value

    def __call__(self):
        return self.t


# ------------------------------------------------------------------------------------------------ what it may send, and the key
def test_only_public_price_commands_can_leave():
    f, w, _ = joined()
    sent = len(w.sent)
    for cmd, p in (("create_order", {}), ("subscribe", {"channels": ["fill"]}), ("subscribe", {"channels": ["ticker", "user_orders"], "market_tickers": ["A"]}),
                   ("subscribe", {"channels": ["ticker"]}), ("subscribe", {}), ("subscribe", {"channels": ["market_positions"]}),
                   ("subscribe", {"channels": ["ticker"], "market_tickers": ["A"], "price": 1}), ("update_subscription", {"action": "add_markets"}),
                   ("update_subscription", {"action": "buy", "market_tickers": ["A"]}), ("unsubscribe", {"sids": [1]})):
        with pytest.raises(kf.Refused):
            f.send(cmd, p)
    assert len(w.sent) == sent
    assert {c["cmd"] for c in w.sent} == {"subscribe"} and {x for c in w.sent for x in c["params"].get("channels", [])} == {"ticker", "market_lifecycle_v2"}
    code = (kf.config.PKG_DIR / "kalshi_feed.py").read_text(encoding="utf-8")
    assert not re.search(r"/portfolio|/orders|/account|/api_keys|requests\.(post|put|delete)|net\.post|\.post\(", code)
    assert re.findall(r"net\.(get\w*)\(", code) == ["get_json"] and code.count(".send(json.dumps(") == 1


def test_it_dials_kalshi_or_this_machine_only():
    for url in ("wss://example.com" + kf.PATH, "ws://127.0.0.1.example.com:1" + kf.PATH, "ws://127.0.0.1:80/other", kf.URL + "?x", kf.URL.replace("wss", "ws")):
        with pytest.raises(kf.Refused):
            kf.dial(url, [])


def test_signature_of_both_key_kinds_and_a_pem_with_written_out_line_breaks():
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import hashes, serialization as s
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
    for key, fmt in ((ed25519.Ed25519PrivateKey.generate(), s.PrivateFormat.PKCS8), (rsa.generate_private_key(65537, 2048), s.PrivateFormat.PKCS8),
                     (rsa.generate_private_key(65537, 2048), s.PrivateFormat.TraditionalOpenSSL)):
        pem = key.private_bytes(s.Encoding.PEM, fmt, s.NoEncryption()).decode()
        for text in (pem, pem.strip().replace("\n", "\\n"), '"' + pem.replace("\n", "\\n") + '"'):
            h = dict(x.split(": ", 1) for x in kf.Signer({kf.KEY_ID: KEY, kf.PRIVATE_KEY: text}).headers(1700000000.123))
            assert h["KALSHI-ACCESS-KEY"] == KEY and h["KALSHI-ACCESS-TIMESTAMP"] == "1700000000123"
            raw, sig = b"1700000000123GET/trade-api/ws/v2", base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"])
            if isinstance(key, ed25519.Ed25519PrivateKey):
                key.public_key().verify(sig, raw)
            else:
                key.public_key().verify(sig, raw, padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())


SENTINEL = "SENTINELdoNotShowMe0123456789"


def test_the_key_is_in_no_error_status_store_log_or_other_child(store, monkeypatch, capfd):
    log = io.StringIO()
    logging.getLogger().addHandler(h := logging.StreamHandler(log))
    monkeypatch.setenv(kf.KEY_ID, SENTINEL + "-id")
    monkeypatch.setenv(kf.PRIVATE_KEY, "-----BEGIN PRIVATE KEY-----\n" + SENTINEL + "\n-----END PRIVATE KEY-----")
    try:
        with pytest.raises(kf.Broken) as e:
            kf.Signer()
        assert SENTINEL not in repr(e.value) and e.value.__cause__ is None
        stop, f = threading.Event(), kf.Feed()
        t = threading.Thread(target=kf.run, kwargs=dict(url="ws://127.0.0.1:9" + kf.PATH, stop=stop, feed=f, find=False))
        t.start()
        wait(lambda: kf.status().get("state") == "key refused")
        stop.set()
        t.join(5)
    finally:
        logging.getLogger().removeHandler(h)
    out = capfd.readouterr()
    everything = json.dumps(kf.status()) + log.getvalue() + out.out + out.err + "".join(p.read_bytes().decode("latin-1") for p in store.rglob("*") if p.is_file())
    assert SENTINEL not in everything and kf.status()["key"] is True
    assert not set(kf.SECRETS) & set(scheduler._child_env({"argv": ["x"]}))
    own = scheduler._child_env({"argv": ["x"], "env": {**{k: SENTINEL for k in kf.SECRETS}, "SOME_SETTING": "1"}})      # a job's own list brings neither back
    assert not set(kf.SECRETS) & set(own) and own["SOME_SETTING"] == "1" and SENTINEL not in json.dumps(own)
    assert SENTINEL not in json.dumps(scheduler._child_env({"argv": ["x"]}))


def test_without_a_key_or_with_the_switch_off_nothing_starts(store, monkeypatch):
    from sports import service
    monkeypatch.setattr(kf, "supervise", lambda *a, **k: pytest.fail("started"))
    service.start_kalshi_feed()
    monkeypatch.setenv(kf.KEY_ID, "x")
    service.start_kalshi_feed()
    monkeypatch.setenv(kf.PRIVATE_KEY, "y")
    monkeypatch.setenv("SPORTS_KALSHI_FEED", "0")
    service.start_kalshi_feed()
    assert kf.main() == 0 and kf.read(("nba",)) == ("off", []) and kf.status()["state" if "state" in kf.status() else "on"] is False
    assert not (store / kf.SPOOL).exists()


# ------------------------------------------------------------------------------------------------------- prices and markets
def test_a_price_is_stored_with_its_own_time_and_reads_like_rest(store):
    f, w, now = joined()
    a, b = tickers("KXNBAPTS", GAME, 2)
    f.message(tick(a))
    f.flush()
    state, (m,) = kf.read(("nba",), now.t + 5)
    assert state == "live" and (m["ticker"], m["seen"], m["yes_bid_dollars"], m["yes_ask_dollars"], m["no_ask_dollars"], m["no_bid_dollars"]) == (
        a, pytest.approx(now.t, abs=.001), "0.4400", "0.4600", "0.5600", "0.5400")
    assert m["volume_fp"] == "20.00" and m["no_ask_size_fp"] == "10.00"       # the channel counts both sides
    q, = kalshi.parse(kf.events([m]), "nba", "points")
    assert (q["player"], q["line"], q["bid"], q["ask"]) == ("Mae Upton", 9.5, .44, .46)
    now.t += 899
    f.flush()                                                                 # the connection lives; the price does not get younger
    assert len(kf.read(("nba",), now.t)[1]) == 1 and kf.read(("nba",), now.t + 2)[1] == []
    assert kf.read(("nfl",), now.t)[1] == []


def test_the_mirror_of_yes_is_what_rest_sends_as_no():
    ms = [m for e in json.load(open(config.PKG_DIR / "tests/fixtures/kalshi_nbapts.json", encoding="utf-8"))["events"] for m in e["markets"]]
    assert ms and all(f"{1 - float(m['yes_bid_dollars']):.4f}" == m["no_ask_dollars"] and f"{1 - float(m['yes_ask_dollars']):.4f}" == m["no_bid_dollars"] for m in ms)


@pytest.mark.parametrize("bad", [{"bid": None}, {"ask": "1.2000"}, {"bid": "x"}, {"bid": True}, {"ask": "nan"}, {"ts_ms": 999}, {"ts_ms": None}, {"ts_ms": "x"}, {"ts_ms": True}])
def test_an_unreadable_or_older_message_is_not_a_price(store, bad):
    f, _, now = joined()
    a = tickers("KXNBAPTS", GAME, 1)[0]
    f.message(tick(a))
    before = now.t
    now.t += 10
    f.message(tick(a, **bad))
    assert (f.book[a].bid, f.book[a].seen) == ("0.4400", pytest.approx(before, abs=.001))


def test_a_closed_or_changed_market_never_keeps_its_price(store):
    f, w, now = joined()
    a, b, c, d = tickers("KXNBAPTS", GAME, 4)
    for t in (a, b, c, d):
        f.message(tick(t))
    f.message(news(a, "determined", result="yes"))
    f.message(news(b, "deactivated", is_deactivated=True))
    f.message(news(c, "metadata_updated", additional_metadata={"floor_strike": 21.5}))
    f.flush()
    live = kf.read(("nba",), now.t)[1]
    assert [m["ticker"] for m in live] == [d] and a not in f.book
    now.t += 1
    f.pump()
    assert w.sent[-1]["params"] == {"sid": 7, "market_tickers": [a], "action": "delete_markets"}
    f.message(news(b, "activated"))
    assert f.book[b].bid is None                                              # open again: only a new message prices it
    f.message(tick(b))
    f.message(tick(c))
    f.flush()
    rows = {m["ticker"]: m for m in kf.read(("nba",), now.t)[1]}
    assert set(rows) == {b, c, d} and rows[c]["floor_strike"] == 21.5
    assert kalshi.parse(kf.events([rows[c]]), "nba", "points") == []          # "20+" with line 21.5 is not a market the parser takes


def test_a_new_line_arrives_by_the_lifecycle_channel_and_other_markets_are_ignored(store):
    f, w, now = joined()
    new = f"KXNBAPTS-{GAME}-NYKMUPTON7-45"
    f.message(news(new, "created", open_ts=now.t - 5, close_ts=now.t + 9e4, additional_metadata={
        "event_ticker": f"KXNBAPTS-{GAME}", "yes_sub_title": "Mae Upton: 45+", "floor_strike": 44.5, "strike_type": "greater", "expected_expiration_ts": now.t + 9e4}))
    before = dict(f.n)
    f.message(news("KXBTCD-26DEC31-T9", "created"))
    f.message(news("KXNBAGAME-26DEC31NYKBOS-NYK", "created"))
    assert f.n["malformed"] == before["malformed"] and new in f.book and len(f.book) == 5
    now.t += 1
    f.pump()
    assert w.sent[-1]["params"]["market_tickers"] == [new] and w.sent[-1]["params"]["action"] == "add_markets" and w.sent[-1]["params"]["send_initial_snapshot"] is True
    f.message(tick(new, bid="0.05", ask="0.08"))
    f.flush()
    (m,) = [m for m in kf.read(("nba",), now.t)[1] if m["ticker"] == new]
    assert kalshi.parse(kf.events([m]), "nba", "points")[0]["line"] == 44.5 and m["sub_title"] == "NYK vs BOS"


def test_an_older_rest_list_does_not_undo_newer_news(store):
    f, _, now = joined()
    a = tickers("KXNBAPTS", GAME, 1)[0]
    listed = now.t
    now.t += 60
    f.message(news(a, "deactivated"))
    f.found("KXNBAPTS", [event("KXNBAPTS", GAME, 2)], listed)
    assert f.book[a].doc["status"] == "inactive" and len(f.book) == 2         # the two it no longer lists have left
    f.found("KXNBAPTS", [event("KXNBAPTS", GAME, 2)], now.t + 1)
    assert f.book[a].doc["status"] == "active"


def test_a_skipped_number_asks_every_price_again(store):
    f, w, now = joined()
    a, b, *_ = tickers("KXNBAPTS", GAME, 4)
    f.message(tick(a, seq=1))
    f.message(tick(b, seq=2))
    assert not f.out and f.n["gaps"] == 0
    f.message(tick(a, seq=5))
    assert f.n["gaps"] == 1 and [x[0] for x in f.out] == ["delete_markets", "add_markets"] and len(f.out[1][1]) == 4
    now.t += 1
    f.pump()                                                                  # all of them: never deleted one after the other, but as a whole
    assert w.sent[-1]["cmd"] == "unsubscribe" and w.sent[-1]["params"] == {"sids": [7]}
    f.message(json.dumps({"id": w.sent[-1]["id"], "sid": 7, "type": "unsubscribed"}))
    now.t += 1
    f.pump()
    assert w.sent[-1]["cmd"] == "subscribe" and len(w.sent[-1]["params"]["market_tickers"]) == 4
    f.message(json.dumps({"id": w.sent[-1]["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 8}}))
    f.message(tick(b, sid=7, ask="0.90"))                                     # a late price of the subscription that ended
    f.message(tick(a, sid=8, ask="0.47"))
    assert f.book[b].ask == "0.4600" and f.book[a].ask == "0.47"
    due = f.due.get("KXNBAPTS", 9e9)
    f.message(json.dumps({"type": "market_lifecycle_v2", "sid": 3, "seq": 1, "msg": {"market_ticker": "KXBTC-1", "event_type": "created"}}))
    f.message(json.dumps({"type": "market_lifecycle_v2", "sid": 3, "seq": 9, "msg": {"market_ticker": "KXBTC-1", "event_type": "created"}}))
    assert f.n["gaps"] == 2 and f.due["KXNBAPTS"] < due                        # missed market news: its list is read again sooner


def test_thousands_of_skipped_numbers_ask_once_and_then_connect_anew(store):
    """A storm of gaps on 1,000 markets: what waits to be sent stays bounded, and after three refreshes the connection ends."""
    f, w, now = joined(n=1000)
    names, start = tickers("KXNBAPTS", GAME, 1000), now.t
    while f.pending or f.parts:
        now.t += 1
        f.pump()
    round_, seq, longest = 2 * (-(-1000 // kf.BATCH)), 1, 0
    tracemalloc.start()
    try:
        with pytest.raises(kf.Broken, match="messages kept going missing"):
            for i in range(20000):
                seq += 2                                                      # every single one was preceded by a missed one
                f.message(tick(names[i % 1000], sid=f.sid, seq=seq, bid=f"0.{40 + i % 5}00"))
                assert len(f.out) <= round_ and len(f.waiting) <= 1000
                longest = max(longest, len(f.out))
                if i % 50 == 0:
                    now.t += 1
                    f.tick()
                    if w.sent[-1]["cmd"] == "unsubscribe" and f.leaving:
                        f.message(json.dumps({"id": w.sent[-1]["id"], "sid": f.sid, "type": "unsubscribed"}))
                    elif w.sent[-1]["cmd"] == "subscribe" and f.sid == 0:
                        f.message(json.dumps({"id": w.sent[-1]["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 100 + i}}))
        assert tracemalloc.get_traced_memory()[1] < 8e6
    finally:
        tracemalloc.stop()
    assert longest == round_ and f.n["gaps"] > 100 and f.n["asked_again"] <= kf.GAPS * 1000 and now.t - start < kf.GAPS_S
    f.disconnected("messages kept going missing")                             # what run() does then; the prices keep their own times
    f.flush()
    assert not f.out and not f.again and not f.waiting
    w2 = Wire()
    f.connected(w2)
    now.t += 1
    f.pump()
    f.message(json.dumps({"id": w2.sent[-1]["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 9}}))
    while f.pending or f.parts:
        now.t += 1
        f.pump()
    asked = {t for c in w2.sent for t in c["params"].get("market_tickers", [])}
    assert asked == set(names) and not f.rounds
    for k, t in enumerate(names[:900], 1):                                    # 100 stay silent
        f.message(tick(t, sid=9, seq=k, bid="0.3100"))
    f.flush()
    got = {m["ticker"]: m for m in kf.read(("nba",), now.t)[1]}
    assert all(got[t]["yes_bid_dollars"] == "0.3100" for t in names[:900])
    now.t += 899
    assert {m["ticker"] for m in kf.read(("nba",), now.t)[1]} == set(names[:900])
    now.t += 2
    assert kf.read(("nba",), now.t)[1] == []                                  # nobody sees a price older than its rule


def test_a_gap_during_a_refresh_brings_one_more_after_it(store):
    f, w, now = joined(n=2 * kf.BATCH)
    while f.pending or f.parts:
        now.t += 1
        f.pump()
    a, *_ = tickers("KXNBAPTS", GAME, 1)
    now.t += 1
    f.message(tick(a, seq=1))
    f.message(tick(a, seq=9))
    assert len(f.out) == 4
    now.t += 1
    f.pump()                                                                  # the first half is being asked
    for seq in range(20, 200, 2):
        f.message(tick(a, seq=seq))
    assert f.again and len(f.out) <= 4 and len(f.rounds) <= 2


def test_changes_to_single_markets_join_and_have_a_limit(store, monkeypatch):
    f, w, now = joined(n=400)
    while f.pending or f.parts:
        now.t += 1
        f.pump()
    names = sorted(f.live)
    for _ in range(50):
        for t in names[:100]:
            f.ask_again([t])                                                  # the same ones again and again
    assert [(x[0], len(x[1])) for x in f.out] == [("delete_markets", 100), ("add_markets", 100)]
    for t in names[200:300]:
        f.drop(t)
    assert [(x[0], len(x[1])) for x in f.out][2:] == [("delete_markets", 100)] and names[250] not in f.live
    monkeypatch.setattr(kf, "MAX_OUT", 2)
    now.t += 1
    with pytest.raises(kf.Broken, match="too many changes"):
        f.pump()


def test_a_quiet_market_is_asked_again_and_otherwise_ages_out(store):
    f, w, now = joined()
    a, b, c, d = tickers("KXNBAPTS", GAME, 4)
    f.message(tick(a))
    now.t += 200
    f.message(tick(d))
    now.t += 101
    f.last_frame = now.t
    f.tick()
    assert [x[0] for x in f.out] + [w.sent[-1]["params"]["action"]] == ["add_markets", "delete_markets"] and f.n["asked_again"] == 3
    asked = f.n["asked_again"]
    now.t += 30
    f.last_frame = now.t
    f.tick()
    assert f.n["asked_again"] == asked and f.book[a].seen == pytest.approx(now.t - 331, abs=.001)


def test_one_refused_market_does_not_cost_the_others(store):
    f, w, now = Clock(), None, None
    now = f
    f = feed(now, 4)
    w, bad = Wire(), tickers("KXNBAPTS", GAME, 4)[2]
    f.connected(w)
    joined_, sid = set(), None
    for _ in range(12):
        now.t += 1
        n = len(w.sent)
        f.pump()
        for c in w.sent[n:]:
            t = c["params"].get("market_tickers", [])
            if bad in t:
                f.message(json.dumps({"id": c["id"], "type": "error", "msg": {"code": 6, "msg": "made up"}}))
            else:
                joined_ |= set(t)
                f.message(json.dumps({"id": c["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 7}} if c["cmd"] == "subscribe" else {"id": c["id"], "sid": 7, "type": "ok"}))
    assert joined_ == set(f.book) - {bad} and f.live == joined_ and "made up" not in (f.error or "")


def test_bounds(store, monkeypatch):
    monkeypatch.setattr(kf, "MAX_MARKETS", 3)
    f = feed(n=5)
    assert len(f.book) == 3 and f.n["over_cap"] == 2
    f.put("KXNBAPTS", {"ticker": f"KXNBAREB-{GAME}-X-1", "event_ticker": f"KXNBAREB-{GAME}"}, None, 0)
    assert len(f.book) == 3 and f.n["malformed"] == 1


def test_restart_starts_from_the_saved_markets_without_rest(store):
    f, _, now = joined()
    f.message(tick(tickers("KXNBAPTS", GAME, 1)[0]))
    f.flush()
    g = kf.Feed(clock=now)
    g.load()
    assert set(g.book) == set(f.book) and all(m.bid is None for m in g.book.values()) and g.read_at["KXNBAPTS"] <= now.t
    assert g.next_read() != "KXNBAPTS"


def test_what_the_props_job_read_lately_is_used_instead_of_a_new_request(store, monkeypatch):
    cache.put("kalshi:events", "KXNBAPTS", [event("KXNBAPTS", GAME, 1)])
    asked = []
    monkeypatch.setattr(kalshi, "_events", lambda s: asked.append(s) or [])
    monkeypatch.setattr(kf, "FIND_GAP_S", .01)
    monkeypatch.setattr(kf, "catalogue_due", lambda: False)
    monkeypatch.setattr(kf, "_my_turn", lambda *a: True)
    wanted, done, stop = queue.Queue(), queue.Queue(), threading.Event()
    t = threading.Thread(target=kf._find, args=(wanted, done, stop))
    t.start()
    wanted.put(("KXNBAPTS", 1))
    assert done.get(timeout=5)[1][0]["event_ticker"] == f"KXNBAPTS-{GAME}" and asked == []
    wanted.put(("KXNBAPTS", time.time() + 1))
    assert done.get(timeout=5)[1] == [] and asked == ["KXNBAPTS"]

    def held(_):
        raise net.HttpError(429, "x", not_before=time.time() + 500, held=True)
    monkeypatch.setattr(kalshi, "_events", held)
    wanted.put(("KXNBAREB", 1))
    series, evs, _, rest = done.get(timeout=5)
    assert evs is None and 500 < rest <= 531                                   # waited out, no other series is asked meanwhile
    stop.set()
    t.join(5)


def test_the_shared_store_is_only_read(store, monkeypatch):
    """What the props job saved decides that job's own turns (kalshi_window.listed): with the switches off nothing there may change."""
    cache.put("kalshi:events", "KXNBAPTS", [event("KXNBAPTS", GAME, 1)])
    cache.put("kalshi:events", "KXNBAREB", [event("KXNBAREB", GAME, 1)])
    cache.put("something", "else", {"a": 1})

    def rows():
        with closing(sqlite3.connect(config.CACHE_DB)) as c:
            return {t: c.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    before = rows()
    assert len(before["kv"]) == 3
    monkeypatch.setattr(cache, "put", lambda *a: pytest.fail("the feed wrote to the shared store"))
    monkeypatch.setattr(kalshi, "_events", lambda s: [event(s, GAME, 2)])
    monkeypatch.setattr(kf, "FIND_GAP_S", .01)
    monkeypatch.setattr(kf, "catalogue_due", lambda: False)
    monkeypatch.setattr(kf, "_my_turn", lambda *a: True)
    monkeypatch.setattr(kf, "Signer", Plain)
    monkeypatch.setattr(kf, "dial", lambda *a: (_ for _ in ()).throw(OSError("no socket here")))
    stop, f = threading.Event(), kf.Feed()
    t = threading.Thread(target=kf.run, kwargs=dict(stop=stop, feed=f))
    t.start()
    try:
        wait(lambda: len(f.read_at) == len(kf.SERIES), 60)
    finally:
        stop.set()
        t.join(10)
    assert rows() == before and len(f.book) > len(kf.SERIES)
    again = kf.Feed()                                                         # its own list is in its own store
    again.load()
    assert set(again.book) == set(f.book) and again.read_at.keys() == f.read_at.keys()


def test_it_goes_after_the_props_job_at_the_shared_gate(monkeypatch):
    from sports import kalshi_pace, kalshi_window
    gate, waiting = {"state": "observed", "hold_s": 0, "last_limit": 0}, []
    monkeypatch.setattr(kalshi_pace, "status", lambda: gate)
    monkeypatch.setattr(kalshi_window, "waiting", lambda *a: waiting)
    now = 1e9
    assert kf._my_turn(now, now)
    gate["last_limit"] = now - 599
    assert not kf._my_turn(now, now) and kf._my_turn(now - 9 * 3600, now)      # hours late: the hold alone counts
    gate.update(last_limit=now - 601)
    waiting.append("nba")
    assert not kf._my_turn(now, now)
    gate["hold_s"] = 5
    assert not kf._my_turn(now - 9 * 3600, now)
    gate.clear()
    assert not kf._my_turn(now - 9 * 3600, now)


def test_a_missing_reply_does_not_stop_the_prices(store):
    now = Clock()
    f, w = feed(now, 4), Wire()
    f.connected(w)
    now.t += 1
    f.pump()
    assert f.sid == 0
    f.message(tick(tickers("KXNBAPTS", GAME, 1)[0]))
    assert (f.sid, f.state) == (7, "live")
    now.t += 25
    f.last_frame = now.t
    f.tick()                                                                   # neither subscription was ever answered: no break
    assert f.ws is w and f.no_lifecycle


def test_times_in_milliseconds_read_like_seconds():
    assert kf._iso(1.8e9) == kf._iso(1.8e12) and kf._iso(None) is None and kf._iso(True) is None


def test_series_are_the_ones_the_readers_already_checked():
    from sports import supplemental_exchanges as se
    assert {s for s, lg in kf.SERIES.items() if lg in ("nhl", "mlb", "wnba")} == {s for x in se.SERIES.values() for s in x}
    assert {s for s, lg in kf.SERIES.items() if lg in ("nba", "nfl")} == {*kalshi.SERIES["nba"], *kalshi.SERIES["nfl"]}


# ---------------------------------------------------------------------------------- never the whole exchange, never a stranger's price
def answer(f, w, sid):
    """Kalshi's reply to the last command."""
    c = w.sent[-1]
    kind = {"subscribe": "subscribed", "unsubscribe": "unsubscribed"}.get(c["cmd"], "ok")
    f.message(json.dumps({"id": c["id"], "type": kind, **({"msg": {"channel": "ticker", "sid": sid}} if kind == "subscribed" else {"sid": sid})}))


def turn(f, now, n=1):
    for _ in range(n):
        now.t += 1
        f.pump()


def test_the_last_market_is_never_deleted_the_subscription_ends_instead(store):
    f, w, now = joined(n=2)
    a, b = tickers("KXNBAPTS", GAME, 2)
    f.message(tick(a))
    f.message(tick(b))
    f.message(news(a, "settled"))
    turn(f, now)
    assert w.sent[-1]["params"]["action"] == "delete_markets"                  # one is left, and we heard from it
    answer(f, w, 7)
    with pytest.raises(kf.Refused):
        f.send("update_subscription", {"sid": 7, "market_tickers": [b], "action": "delete_markets"})
    f.message(news(b, "settled"))
    turn(f, now)
    assert w.sent[-1]["cmd"] == "unsubscribe" and w.sent[-1]["params"] == {"sids": [7]}
    n = len(w.sent)
    turn(f, now, 5)
    assert len(w.sent) == n                                                    # nothing until it is confirmed
    answer(f, w, 7)
    turn(f, now, 5)
    assert len(w.sent) == n and f.sid is None and f.state == "live"            # an empty list: no subscription, and none without names
    f.found("KXNBAREB", [event("KXNBAREB", GAME, 1)], now.t)
    turn(f, now)
    assert w.sent[-1]["cmd"] == "subscribe" and w.sent[-1]["params"]["market_tickers"] == tickers("KXNBAREB", GAME, 1)
    assert not [c for c in w.sent if c["cmd"] == "subscribe" and "ticker" in c["params"]["channels"] and not c["params"].get("market_tickers")]


def test_a_market_kalshi_never_answered_for_does_not_count_as_the_one_that_stays(store):
    f, w, now = joined(n=2)
    a, b = tickers("KXNBAPTS", GAME, 2)
    f.message(tick(a))                                                         # b may not be in Kalshi's filter at all
    f.message(news(a, "settled"))
    turn(f, now)
    assert w.sent[-1]["cmd"] == "unsubscribe"
    answer(f, w, 7)
    turn(f, now)
    assert w.sent[-1]["params"]["market_tickers"] == [b]


def test_a_list_replaced_completely(store):
    f, w, now = joined(n=3)
    old = tickers("KXNBAPTS", GAME, 3)
    for t in old:
        f.message(tick(t))
    other = "26DEC31MIABOS"
    f.found("KXNBAPTS", [event("KXNBAPTS", other, 2)], now.t + 1)
    turn(f, now, 8)
    assert w.sent[-1]["cmd"] == "unsubscribe" or w.sent[-1]["params"].get("action") == "add_markets" or f.leaving
    for _ in range(6):
        if w.sent[-1]["cmd"] == "unsubscribe" and f.leaving:
            answer(f, w, 7)
        turn(f, now)
    named = [c["params"]["market_tickers"] for c in w.sent if c["params"].get("market_tickers")]
    assert set(named[-1]) == set(tickers("KXNBAPTS", other, 2)) and f.named == set(named[-1])


def test_a_reconnect_with_an_empty_list_asks_for_nothing(store):
    f, w, now = joined(n=1)
    f.message(tick(*f.book))
    f.message(news(*f.book, "settled"))
    f.disconnected("no connection")
    w = Wire()
    f.connected(w)
    turn(f, now, 5)
    assert [c["params"]["channels"] for c in w.sent] == [["market_lifecycle_v2"]]
    f.message(json.dumps({"id": w.sent[0]["id"], "type": "subscribed", "msg": {"channel": "market_lifecycle_v2", "sid": 1}}))
    assert f.state == "live" and not f.named


def test_prices_nobody_asked_for_are_dropped_and_many_of_them_end_the_connection(store):
    f, w, now = joined(n=2)
    a, b = tickers("KXNBAPTS", GAME, 2)
    f.message(tick(b))
    f.message(tick(a))
    f.message(news(a, "settled"))
    turn(f, now)
    for _ in range(300):
        f.message(tick(a))                                                     # on its way while we took it off
    assert f.n["unasked"] == 300 and not f.strays
    f.message(tick("KXBTCD-26DEC31-T9"))
    now.t += 11
    for i in range(kf.FLOOD - 1):
        f.message(tick(f"KXBTCD-26DEC31-T{i}"))
    assert set(f.book) == {b} and f.n["unasked"] == 300 + kf.FLOOD
    with pytest.raises(kf.Broken):
        f.message(tick("KXBTCD-26DEC31-T9"))


def test_a_prices_age_is_kalshis_own_bounded_by_our_clock(store):
    f, _, now = joined()
    a, b, c, d = tickers("KXNBAPTS", GAME, 4)
    ms = lambda s: int((now.t + s) * 1000)
    f.message(tick(a, ts_ms=ms(-3600)))                                        # an hour late: not a price of now
    f.message(tick(b, ts_ms=ms(-3600), sending_ts_ms=ms(-5)))                  # an old price sent now: it stands now
    f.message(tick(c, ts_ms=ms(3600)))
    f.message(tick(d, sending_ts_ms=ms(3600)))
    f.flush()
    assert (f.book[a].seen, f.book[b].seen, f.n["clock"]) == (pytest.approx(now.t - 3600, abs=.01), pytest.approx(now.t - 5, abs=.01), 2)
    assert [m["ticker"] for m in kf.read(("nba",), now.t)[1]] == [b] and f.book[c].bid is None and f.book[d].bid is None
    f.message(tick(c, ts_ms=ms(20)))
    assert f.book[c].seen == now.t                                             # a clock a little ahead never makes a price of the future


# ------------------------------------------------------------------------------------------------- what the other surfaces may take from it
def test_closed_markets_are_remembered_an_hour_and_a_restart_or_a_failed_read_closes_nothing(store):
    f, _, now = joined()
    a, b, c, d = tickers("KXNBAPTS", GAME, 4)
    for t in (a, b, c, d):
        f.message(tick(t))
    now.t += 5
    f.message(news(a, "settled"))
    f.message(news(b, "metadata_updated", additional_metadata={"floor_strike": 99.5}))
    f.found("KXNBAPTS", [event("KXNBAPTS", GAME, 3)], now.t + 1)               # d is on the list no more
    f.flush()
    assert set(kf.closed(now.t)) >= {a, b, d} and c not in kf.closed(now.t)
    g = kf.Feed(clock=now)
    g.load()
    g.connected(Wire())
    g.disconnected("no connection")
    g.flush()
    assert c not in kf.closed(now.t) and a in kf.closed(now.t) and kf.closed(now.t + 3601) == {}


def test_the_answer_for_the_web_service_names_what_closed_and_leaves_out_what_contradicts_itself(store, monkeypatch):
    monkeypatch.setitem(kf._BODY, "at", 0.)
    f, _, now = joined()
    a, b, c, d = tickers("KXNBAPTS", GAME, 4)
    f.message(tick(a))
    f.message(tick(b, bid="0.4000", ask="0.4000"))                             # crossed
    f.message(tick(c, yes_ask_size_fp="0.00"))                                 # a price with nothing for sale
    f.message(tick(d))
    now.t += 1
    f.message(news(d, "settled"))
    f.flush()
    doc = json.loads(kf.live_body(now.t))
    assert [m["ticker"] for m in doc["markets"]] == [a] and set(doc["closed"]) == {b, c, d} and doc["grades"] is False
    assert {"title", "strike_type", "close_time", "yes_ask_size_fp"} <= set(doc["markets"][0])


# ----------------------------------------------------------------------------------------------------- with a server that answers
def wait(test, s=12):
    end = time.time() + s
    while time.time() < end:
        if test():
            return True
        time.sleep(.02)
    raise AssertionError("not in time")


@pytest.fixture
def server():
    pytest.importorskip("aiohttp")
    with FakeKalshi() as s:
        yield s


@pytest.fixture
def running(store, server, monkeypatch):
    monkeypatch.setattr(kf, "Signer", Plain)
    monkeypatch.setattr(kf, "FLUSH_S", .05)
    monkeypatch.setattr(kf, "SEND_GAP_S", .01)
    monkeypatch.setitem(kf.WAIT, "other", (.05, .2))
    stop, f = threading.Event(), feed()
    f.flush()
    t = threading.Thread(target=kf.run, kwargs=dict(url=server.url, stop=stop, feed=f, find=False))
    t.start()
    yield f
    stop.set()
    t.join(10)
    assert not t.is_alive()


def test_connects_reads_and_reconnects_after_a_break(server, running):
    wait(lambda: len(kf.read(("nba",))[1]) == 4)
    assert kf.status()["state"] == "live" and server.seen[0]["channels"] == ["market_lifecycle_v2"]
    before = {t: m.seen for t, m in running.book.items()}
    server.drop()
    wait(lambda: server.connections == 2 and running.state == "live")
    wait(lambda: all(m.seen > before[t] for t, m in running.book.items()))
    assert running.n["connections"] == 2


def test_a_list_that_shrinks_to_nothing_never_asks_for_the_whole_exchange(server, running):
    wait(lambda: running.state == "live" and all(m.bid for m in running.book.values()))
    everything = lambda what: json.dumps({"type": "market_lifecycle_v2", "sid": 1, "msg": {"market_ticker": what, "event_type": "settled"}})
    for t in list(running.book):
        asyncio.run_coroutine_threadsafe(server.live[0].send_str(everything(t)), server.loop).result(5)
        time.sleep(.05)
    wait(lambda: not running.book and running.sid is None and not running.leaving)
    server.drop()
    wait(lambda: server.connections == 2 and running.state == "live")
    time.sleep(.3)
    assert server.whole == 0 and server.seen[-1]["channels"] == ["market_lifecycle_v2"]


def test_a_flood_of_other_markets_ends_the_connection(server, running):
    wait(lambda: running.state == "live")
    for i in range(kf.FLOOD):
        asyncio.run_coroutine_threadsafe(server.live[0].send_str(server.price(f"KXBTCD-26DEC31-T{i}", None)), server.loop).result(5)
    wait(lambda: running.n["connections"] == 2)
    assert len(running.book) == 4


def test_a_storm_of_gaps_connects_anew_and_the_prices_are_right_again(server, running, monkeypatch):
    monkeypatch.setattr(kf, "FLUSH_S", 1.)                                    # the feed does not read while it writes; .05 is a busy disk's whole time
    wait(lambda: running.state == "live")
    a, b, *_ = tickers("KXNBAPTS", GAME, 4)
    seq, longest = 1000, 0
    end = time.time() + 40
    first = server.live[0]
    while running.n["connections"] < 2 and time.time() < end:
        if running.state == "live" and running.sid:
            seq += 2
            try:
                asyncio.run_coroutine_threadsafe(first.send_str(server.price(a, seq)), server.loop).result(5)
            except Exception:                                                 # it closed meanwhile
                pass
        longest = max(longest, len(running.out))
        time.sleep(.005)                                                      # the feed and the server run in this same process
    assert running.n["gaps"] >= kf.GAPS and longest <= 2
    wait(lambda: running.n["connections"] >= 2 and running.state == "live")
    before = running.n["connections"]
    wait(lambda: len(kf.read(("nba",))[1]) == 4)
    time.sleep(.5)
    assert running.n["connections"] == before and not running.out and not running.again


def test_too_many_attempts_waits_and_keeps_the_rest_hold_out_of_it(server, running, monkeypatch):
    wait(lambda: running.state == "live")
    monkeypatch.setattr(net, "hold", lambda *a: pytest.fail("the REST readers were stopped"))
    server.answer = 429
    monkeypatch.setitem(kf.WAIT, "limited", (.3, .6))
    server.drop()
    wait(lambda: running.error == "too many connection attempts")
    n = server.attempts
    time.sleep(1)
    assert n <= server.attempts <= n + 4
    server.answer = 101
    wait(lambda: running.state == "live")


def test_wrong_key_waits_long_and_says_so(server, running, monkeypatch):
    wait(lambda: running.state == "live")
    server.answer = 401
    server.drop()
    wait(lambda: running.state == "key refused")
    n = server.attempts
    time.sleep(1)
    assert server.attempts == n and kf.status()["error"] == "Kalshi refused the key"


def test_a_redirect_is_not_followed(server, running):
    wait(lambda: running.state == "live")
    server.answer = 302
    server.drop()
    wait(lambda: running.error == "no connection")
    assert server.elsewhere == 0


def test_a_silent_connection_is_given_up_and_a_ping_keeps_it(server, running, monkeypatch):
    wait(lambda: running.state == "live")
    monkeypatch.setattr(kf, "SILENT_S", 1.)
    server.ping_every = .2
    time.sleep(2)
    assert running.n["connections"] == 1 and server.pongs > 3
    server.ping_every = None
    wait(lambda: running.n["connections"] >= 2)


def test_waits_double_and_never_undercut_the_answer():
    assert [round(kf.pause("other", n, rand=lambda: .5)) for n in range(9)] == [2, 4, 8, 16, 32, 64, 128, 256, 300]
    assert kf.pause("limited", 0, 700, rand=lambda: .5) == 700 and kf.pause("key", 0, rand=lambda: 0) >= 675


def test_supervisor_starts_one_child_and_stops_it(store, monkeypatch):
    import sys
    env = dict(__import__("os").environ, **{kf.KEY_ID: "x", kf.PRIVATE_KEY: "y"})
    made, stop = [], threading.Event()
    import subprocess
    real = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    t = threading.Thread(target=kf.supervise, args=(stop, env, [sys.executable, "-c", "import time;time.sleep(60)"]), kwargs=dict(every=.05))
    t.start()
    wait(lambda: made)
    time.sleep(.5)
    assert len(made) == 1 and made[0].poll() is None
    stop.set()
    t.join(10)
    assert made[0].poll() is not None


def test_the_feeds_process_gets_no_secret_but_its_own_key(store, monkeypatch):
    secret = ("ADMIN_TOKEN", "SPORTS_TOKEN", "DATABASE_URL", "HLTV_DATABASE_URL", "ODDS_API_KEY", "WHOP_API_KEY", "WHOP_CLIENT_SECRET", "SESSION_SECRET", "RENDER_API_KEY",
              "AWS_SECRET_ACCESS_KEY", "SENTRY_DSN", "HTTPS_PROXY", "KALSHI_PASSWORD", "SPORTS_KALSHI_OTHER", "FEEDGATE_TOKEN", "MY_PATH", "GITHUB_TOKEN")
    kept = {kf.KEY_ID: "id-1", kf.PRIVATE_KEY: "pem-1", "SPORTS_KALSHI_FEED": "1", "SPORTS_DATA_DIR": str(store), "LC_ALL": "C", "SSL_CERT_FILE": "c.pem",
            "PYTHONUTF8": "1", "FEEDGATE_GAP_KALSHI": "2", "SPORTS_KALSHI_SHARED_PACE": "1"}
    env = {**os.environ, **{k: SENTINEL + k for k in secret}, **kept}
    out, made, stop = store / "seen.json", [], threading.Event()
    code = f"import json,os,time;open({str(out)!r}+'.t','w').write(json.dumps(dict(os.environ)));os.replace({str(out)!r}+'.t',{str(out)!r});time.sleep(60)"
    real = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    t = threading.Thread(target=kf.supervise, args=(stop, env, [sys.executable, "-c", code]), kwargs=dict(every=.05))
    t.start()
    try:
        wait(out.exists, 30)
    finally:
        stop.set()
        t.join(15)
    seen = json.loads(out.read_text())
    assert SENTINEL not in json.dumps(seen) and not set(secret) & set(seen) and kept.items() <= seen.items() and "PATH" in {k.upper() for k in seen}
    own = {"OPENBLAS_NUM_THREADS", "MALLOC_ARENA_MAX"}
    odd = {k.upper() for k in seen} - kf.RUNTIME - own - {k for k in map(str.upper, seen) if k.startswith(("PYTHON", "LC_", "FEEDGATE_GAP_", "FEEDGATE_BUDGET_"))}
    assert not odd & {k.upper() for k in env}, odd                            # the system may add its own (Windows, macOS); nothing of ours


class Stuck:
    """A child that hangs: it ends when it is killed, or not even then."""
    pid = 0

    def __init__(self, dies=True):
        self.did, self.dies, self.dead = [], dies, False

    def poll(self):
        return 1 if self.dead else None

    def terminate(self):
        self.did.append("terminate")

    def kill(self):
        self.did.append("kill")
        self.dead = self.dies

    def wait(self, timeout):
        self.did.append(timeout)
        if not self.dead:
            time.sleep(min(timeout, .05))
            raise subprocess.TimeoutExpired("x", timeout)


def test_a_child_that_hangs_is_killed_after_a_short_wait(store, monkeypatch):
    for dies in (True, False):
        p = Stuck(dies)
        kf._end(p)
        assert p.did == ["terminate", 5., "kill", 5.]
    gone = Stuck()
    gone.dead = True
    kf._end(gone)
    assert gone.did == []
    env = {kf.KEY_ID: "x", kf.PRIVATE_KEY: "y"}
    for rss, stop_first in ((0, True), (999, False)):                         # at the end of the service, and over its memory limit
        made, stop = [], threading.Event()
        monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: made.append(Stuck()) or made[-1])
        monkeypatch.setattr(scheduler, "rss_mb", lambda pid, rss=rss: rss)
        t = threading.Thread(target=kf.supervise, args=(stop, env, ["x"]), kwargs=dict(every=.02))
        t.start()
        wait(lambda: made and (stop_first or made[0].dead))
        stop.set()
        t.join(5)
        assert not t.is_alive() and len(made) == 1 and made[0].did == ["terminate", 5., "kill", 5.]


@pytest.mark.skipif(os.name != "posix", reason="Windows has no signal to ignore: terminate() ends the process there")
def test_a_real_child_that_ignores_the_signal_is_gone_in_time():
    p = subprocess.Popen([sys.executable, "-c", "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);print('up',flush=True);time.sleep(60)"], stdout=subprocess.PIPE)
    p.stdout.readline()
    t0 = time.time()
    kf._end(p, 1.)
    assert p.poll() == -9 and time.time() - t0 < 5


def test_the_process_ends_itself_when_it_hangs_after_the_word_to_stop(store):
    code = ("import time, sports.kalshi_feed as kf\nkf.END_S = .3\n"
            "def hang(stop):\n    stop.set()\n    time.sleep(60)\nkf.run = hang\nkf.main()")
    t0 = time.time()
    p = subprocess.run([sys.executable, "-c", code], timeout=50, cwd=str(kf.config.PKG_DIR.parent),
                       env=dict(os.environ, SPORTS_DATA_DIR=str(store), **{kf.KEY_ID: "x", kf.PRIVATE_KEY: "y"}))
    assert p.returncode == 1 and time.time() - t0 < 50


def test_the_service_waits_for_the_feeds_end_but_not_for_ever(monkeypatch):
    from sports import service
    ended, stop = [], threading.Event()
    good = threading.Thread(target=lambda: (stop.wait(5), time.sleep(.2), ended.append(1)), daemon=True)
    monkeypatch.setattr(service, "_KALSHI_FEED", {"stop": stop, "thread": good})
    monkeypatch.setattr(service, "_SCHED", {})
    good.start()
    service._stop_children(5)
    assert ended == [1]
    never = threading.Event()
    bad = threading.Thread(target=never.wait, daemon=True)
    monkeypatch.setattr(service, "_KALSHI_FEED", {"stop": threading.Event(), "thread": bad})
    bad.start()
    t0 = time.time()
    service._stop_children(.3)
    never.set()
    assert time.time() - t0 < 3


# ------------------------------------------------------------------------------------------------------------------ the readers
def test_nhl_rows_come_from_the_stream_with_the_same_rules(store, monkeypatch):
    from sports import supplemental_exchanges as se
    f, _, clock = joined(n=2, series="KXNHLPTS")
    now = clock.t
    saved = [{"source_id": "old", "seen": now - 800}, {"source_id": "both", "seen": now - 800}]
    monkeypatch.setattr(se, "_STREAM", {})
    monkeypatch.setattr(se, "_catalog", lambda sport, n: ({GAME: [("e", "a", "b", "NYK", "BOS")]}, {}))
    monkeypatch.setattr(se, "_quote", lambda m, parent, game, people, series, seen: {"source_id": "both" if m["ticker"].endswith("-10") else m["ticker"], "seen": seen, "expires": seen + 900})
    for t in tickers("KXNHLPTS", GAME, 2):
        f.message(tick(t))
    f.flush()
    # without the owner's switch a streamed price only stands where nothing else is current, and is marked: no letter may use it
    rows = {r["source_id"]: r for r in se._streamed("nhl", now, saved)}
    assert set(rows) == {"old", "both", tickers("KXNHLPTS", GAME, 2)[1]} and rows["old"]["seen"] == now - 800
    assert [k for k, r in rows.items() if r.get("price_only")] and all(r.get("price_only") for k, r in rows.items() if r["seen"] != now - 800)
    monkeypatch.setattr(se, "_verified", lambda r, *a: True)
    rows = {r["source_id"]: r for r in se._streamed("nhl", now, saved)}
    assert rows["both"]["seen"] == now - 800                                  # a current saved row is never replaced
    with monkeypatch.context() as c:                                          # nor removed: it can carry a letter. Only the owner's switch does that
        c.setattr(kf, "closed", lambda n=None: {"old": now, "both": now})
        for grades, left in (("0", {"old", "both"}), ("1", set())):
            c.setattr(se, "_STREAM", {})
            c.setenv("SPORTS_KALSHI_FEED_GRADES", grades)
            assert {r["source_id"] for r in se._streamed("nhl", now, [dict(r, book="kalshi") for r in saved]) if r["seen"] == now - 800} == left
    monkeypatch.setattr(se, "_STREAM", {})
    monkeypatch.setenv("SPORTS_KALSHI_FEED_GRADES", "1")                      # the owner's switch: the newer reading of a contract
    rows = {r["source_id"]: r for r in se._streamed("nhl", now, saved)}
    assert set(rows) == {"old", "both", tickers("KXNHLPTS", GAME, 2)[1]} and rows["both"]["seen"] == pytest.approx(now, abs=.05) and rows["old"]["seen"] == now - 800
    monkeypatch.setenv("SPORTS_KALSHI_FEED", "0")
    assert se._streamed("nhl", now, saved) is saved
    monkeypatch.setattr(se, "_streamed", lambda *a: 1 / 0)
    monkeypatch.setattr(se, "_on", lambda: True)
    monkeypatch.setattr(se.member, "member_on", lambda s: True)
    monkeypatch.setattr(se.member, "_default_root", lambda: store)
    monkeypatch.setattr(se, "_file", lambda p: {"rows": saved})
    monkeypatch.setattr(se, "_verified", lambda *a: True)
    assert se.offers("nhl", now) == saved                                      # a broken stream costs its own rows only


def test_the_route_for_the_web_service_needs_a_token_and_says_no_more_than_prices(store, monkeypatch):
    import http.client
    from sports import authtoken, service
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv(kf.KEY_ID, SENTINEL)
    monkeypatch.setitem(kf._BODY, "at", 0.)
    f, _, now = joined(n=2)
    for t in f.book:
        f.message(tick(t))
    f.flush()
    srv = service.Server(("127.0.0.1", 0))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(path, **head):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        c.request("GET", path, headers=head)
        r = c.getresponse()
        return r.status, r.read().decode()
    try:
        assert get("/api/sports/kalshi/live")[0] == 401
        token = "Bearer " + authtoken.mint("someone", "member")["token"]
        status, body = get("/api/sports/kalshi/live", Authorization=token)
        doc = json.loads(body)
        assert status == 200 and doc["state"] == "live" and len(doc["markets"]) == 2 and SENTINEL not in body
        assert {"ticker", "seen", "yes_ask_dollars", "no_ask_dollars"} <= set(doc["markets"][0])
        assert get("/api/sports/admin/kalshi_series", Authorization=token)[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_ops_says_when_the_stream_is_down():
    from sports import service
    say = lambda **f: [a["detail"] for a in service.kalshi_alerts({"kalshi_feed": {"on": True, "key": True, **f}}, {}, now=10000)]
    assert say(state="key refused", error="Kalshi refused the key") == [{"state": "key refused", "error": "Kalshi refused the key"}]
    assert say(state="waiting", since=9000) and not say(state="waiting", since=9900) and not say(state="live", since=1)
    assert not say(state="stopped", key=False) and not say(state="stopped", on=False)


def test_the_offers_store_is_untouched_until_the_owner_says_so(store, monkeypatch):
    from sports import worker
    stored = []
    monkeypatch.setattr(worker, "_store_offers", lambda con, book, lg, batch, at, ok: stored.append((at, len(batch.records), ok)) or {"inserted": len(batch.records), "quarantine_reasons": {}})
    f, _, now = joined()
    a, b, *_ = tickers("KXNBAPTS", GAME, 4)
    f.message(tick(a))
    now.t += 120
    f.message(tick(b))
    f.flush()
    monkeypatch.setattr(kf.time, "time", lambda: now.t)
    lg = config.league("nba")
    assert worker._store_stream(None, lg, None) is None and stored == []
    monkeypatch.setenv("SPORTS_KALSHI_FEED_GRADES", "1")
    out = worker._store_stream(None, lg, None)
    assert out["inserted"] == 2 and [x[1:] for x in stored] == [(1, False), (1, False)]
    assert all(at <= datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for (at, *_), t in zip(stored, (now.t - 120, now.t)))
    f.disconnected("x")
    f.flush()
    assert worker._store_stream(None, lg, None) is None                        # no live stream: this pass reads REST as before

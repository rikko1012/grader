"""Kalshi's live price stream (sports/kalshi_feed.py) against a fake server on this machine. Every name, ticker, id and key is made up."""
import base64
import io
import json
import logging
import queue
import re
import threading
import time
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
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CACHE_DB", tmp_path / "cache.db")
    for k in ("SPORTS_KALSHI_FEED", "SPORTS_KALSHI_FEED_GRADES", *kf.SECRETS):
        monkeypatch.delenv(k, raising=False)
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


def tick(ticker, bid="0.4400", ask="0.4600", **more):
    return json.dumps({"type": "ticker", "sid": 7, **{k: more.pop(k) for k in ("seq",) if k in more},
                       "msg": dict({"market_ticker": ticker, "yes_bid_dollars": bid, "yes_ask_dollars": ask, "yes_bid_size_fp": "10.00",
                                    "yes_ask_size_fp": "12.00", "volume_fp": "40.00", "open_interest_fp": "20.00", "ts_ms": 1000}, **more)})


def news(ticker, what, **more):
    return json.dumps({"type": "market_lifecycle_v2", "sid": 3, "msg": dict({"market_ticker": ticker, "event_type": what}, **more)})


def joined(clock=None, n=4):
    """A feed whose subscription is confirmed, without a socket."""
    now = clock or Clock()
    f, w = feed(now, n), Wire()
    f.connected(w)
    now.t += 1
    f.pump()
    f.message(json.dumps({"id": w.sent[0]["id"], "type": "subscribed", "msg": {"channel": "market_lifecycle_v2", "sid": 3}}))
    f.message(json.dumps({"id": w.sent[1]["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": 7}}))
    return f, w, now


class Clock:
    def __init__(self):
        self.t = time.time()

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
        a, now.t, "0.4400", "0.4600", "0.5600", "0.5400")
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


@pytest.mark.parametrize("bad", [{"bid": None}, {"ask": "1.2000"}, {"bid": "x"}, {"bid": True}, {"ask": "nan"}, {"ts_ms": 999}])
def test_an_unreadable_or_older_message_is_not_a_price(store, bad):
    f, _, now = joined()
    a = tickers("KXNBAPTS", GAME, 1)[0]
    f.message(tick(a))
    before = now.t
    now.t += 10
    f.message(tick(a, **bad))
    assert (f.book[a].bid, f.book[a].seen) == ("0.4400", before)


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
    f.message(tick(b, ts_ms=2000))
    f.message(tick(c, ts_ms=2000))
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
    f.message(tick(a, seq=5, ts_ms=1001))
    assert f.n["gaps"] == 1 and [x[0] for x in f.out] == ["delete_markets", "add_markets"] and len(f.out[1][1]) == 4
    for _ in range(2):
        now.t += 1
        f.pump()
    assert [x["params"]["action"] for x in w.sent[-2:]] == ["delete_markets", "add_markets"]
    due = f.due.get("KXNBAPTS", 9e9)
    f.message(json.dumps({"type": "market_lifecycle_v2", "sid": 3, "seq": 1, "msg": {"market_ticker": "KXBTC-1", "event_type": "created"}}))
    f.message(json.dumps({"type": "market_lifecycle_v2", "sid": 3, "seq": 9, "msg": {"market_ticker": "KXBTC-1", "event_type": "created"}}))
    assert f.n["gaps"] == 2 and f.due["KXNBAPTS"] < due                        # missed market news: its list is read again sooner


def test_a_quiet_market_is_asked_again_and_otherwise_ages_out(store):
    f, w, now = joined()
    a, *_ = tickers("KXNBAPTS", GAME, 4)
    f.message(tick(a))
    now.t += 301
    f.last_frame = now.t
    f.tick()
    assert [x[0] for x in f.out] + [w.sent[-1]["params"]["action"]] == ["add_markets", "delete_markets"] and f.n["asked_again"] == 4
    asked = f.n["asked_again"]
    now.t += 30
    f.last_frame = now.t
    f.tick()
    assert f.n["asked_again"] == asked and f.book[a].seen == now.t - 331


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


# ------------------------------------------------------------------------------------------------------------------ the readers
def test_nhl_rows_come_from_the_stream_with_the_same_rules(store, monkeypatch):
    from sports import supplemental_exchanges as se
    now = time.time()
    saved = [{"source_id": "old", "seen": now - 800}, {"source_id": "both", "seen": now - 800}]
    monkeypatch.setattr(se, "_STREAM", {})
    monkeypatch.setattr(se, "_catalog", lambda sport, n: ({GAME: [("e", "a", "b", "NYK", "BOS")]}, {}))
    monkeypatch.setattr(se, "_quote", lambda m, parent, game, people, series, seen: {"source_id": "both" if m["ticker"].endswith("-10") else m["ticker"], "seen": seen})
    f = feed(lambda: now, 2, "KXNHLPTS")
    f.connected(Wire())
    for t in tickers("KXNHLPTS", GAME, 2):
        f.message(tick(t))
    f.state = "live"
    f.flush()
    rows = {r["source_id"]: r for r in se._streamed("nhl", now, saved)}
    assert set(rows) == {"old", "both", tickers("KXNHLPTS", GAME, 2)[1]} and rows["both"]["seen"] == now and rows["old"]["seen"] == now - 800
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


@pytest.mark.parametrize("mode", ["service", "proxy"])
def test_the_web_service_reaches_it_the_way_it_reads_the_boards(store, monkeypatch, mode):
    """server.Handler._sports_route -> gateway -> this service, with the real token: the path book_providers.KALSHI_LIVE takes."""
    import book_providers as bp
    import server
    import workspace_sports as ws
    from sports import gateway, service
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_API_MODE", mode)
    monkeypatch.setenv("SPORTS_API_INTERNAL", "0")
    for k in ("SCOUT_BOOK_KALSHI_PROPS", "SCOUT_DFS_KALSHI_PROPS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setitem(kf._BODY, "at", 0.)
    monkeypatch.setattr(ws, "_TOKEN", {"token": None, "exp": 0.0, "base": ""})
    f, _, now = joined(n=2)
    for t in f.book:
        f.message(tick(t))
    f.flush()
    srv = service.Server(("127.0.0.1", 0))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    at = f"127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("SPORTS_API_BASE", "http://" + at)
    monkeypatch.setenv("SPORTS_UPSTREAM", at)
    if hasattr(gateway, "_PROXY"):
        monkeypatch.setattr(gateway, "_PROXY", type(gateway._PROXY)())
    try:
        doc = ws.call(server, "/api/sports/kalshi/live")[0]
        assert doc["state"] == "live" and len(doc["markets"]) == 2
        monkeypatch.setattr(bp, "_STATE", {})
        monkeypatch.setattr(bp, "KALSHI_LIVE", lambda: ws.call(server, "/api/sports/kalshi/live")[0])
        bp.poll_kalshi_props(None, fetch=lambda url, **k: (200, b'{"markets": []}', None))
        rows = bp.offers("kalshi_props", "nba")
        assert {(o["player"], o["team"], o["line"], o["over"]["price"], o["under"]["price"]) for o in rows} == {
            ("Mae Upton", "NYK", 9.5, .46, .56), ("Lou Garner", "BOS", 14.5, .46, .56)}
        assert all(abs(o["observed_at"] - now.t) < 2 for o in rows)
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

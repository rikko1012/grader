"""A made-up exchange on 127.0.0.1 for the tests and the load script. Nothing here talks to Kalshi."""
import asyncio
import json
import threading
import time

KEY = "made-up-key-0001"
NAMES = (("Mae Upton", "NYKMUPTON7"), ("Lou Garner", "BOSLGARNER11"))


def tickers(series, game, n):
    return [m["ticker"] for m in event(series, game, n)["markets"]]


def event(series, game, n, names=NAMES):
    """One game's markets as REST lists them: n lines (10+, 15+, ...), players in turn."""
    ev, out = f"{series}-{game}", []
    for i in range(n):
        (name, code), line = names[i % len(names)], 10 + 5 * (i // len(names) if n > 4 else i)
        out.append({"ticker": f"{ev}-{code}-{line}", "event_ticker": ev, "yes_sub_title": f"{name}: {line}+", "title": f"{name}: {line}+ points", "floor_strike": line - .5,
                    "strike_type": "greater", "market_type": "binary", "status": "active", "open_time": "2026-10-01T00:00:00Z", "close_time": "2027-12-31T00:00:00Z",
                    "occurrence_datetime": "2027-12-31T00:00:00Z", "volume_fp": "10.00", "open_interest_fp": "5.00"})
    return {"event_ticker": ev, "series_ticker": series, "sub_title": f"{game[7:10]} vs {game[10:13]}", "markets": out}


class FakeKalshi:
    def __init__(self):
        self.answer, self.ping_every = 101, None
        self.attempts = self.connections = self.pongs = self.elsewhere = 0
        self.sid, self.whole = 1, 0                     # whole: how often a client asked for the entire exchange, by leaving out or deleting every name
        self.seen, self.live, self.loop, self.ready = [], [], asyncio.new_event_loop(), threading.Event()

    def __enter__(self):
        threading.Thread(target=self._serve, daemon=True).start()
        assert self.ready.wait(10)
        return self

    def __exit__(self, *_):
        self.drop()
        self.loop.call_soon_threadsafe(self.loop.stop)

    def _serve(self):
        from aiohttp import web
        asyncio.set_event_loop(self.loop)
        app = web.Application()
        app.router.add_get("/trade-api/ws/v2", self._ws)
        app.router.add_get("/elsewhere", self._elsewhere)
        runner = web.AppRunner(app)
        self.loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, "127.0.0.1", 0)
        self.loop.run_until_complete(site.start())
        self.port = site._server.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{self.port}/trade-api/ws/v2"
        self.ready.set()
        self.loop.run_forever()

    def drop(self):
        def cut():
            for ws in self.live:
                if ws._req is not None and ws._req.transport is not None:
                    ws._req.transport.abort()
        self.loop.call_soon_threadsafe(cut)

    async def _elsewhere(self, _):
        from aiohttp import web
        self.elsewhere += 1
        return web.Response()

    async def _ws(self, req):
        from aiohttp import WSMsgType, web
        self.attempts += 1
        if self.answer != 101:
            return web.Response(status=self.answer, headers={"Location": f"ws://127.0.0.1:{self.port}/elsewhere"} if self.answer == 302 else {}, text="{}")
        if req.headers.get("KALSHI-ACCESS-KEY") != KEY:
            return web.Response(status=401)
        ws = web.WebSocketResponse(autoping=False)
        await ws.prepare(req)
        self.connections += 1
        self.live = [ws]
        mine, seq, sid = [], 0, None
        pinger = asyncio.ensure_future(self._ping(ws))
        try:
            async for m in ws:
                if m.type == WSMsgType.PONG:
                    self.pongs += 1
                if m.type != WSMsgType.TEXT:
                    continue
                c = json.loads(m.data)
                p = c["params"]
                self.seen.append(p)
                if p.get("channels") == ["market_lifecycle_v2"]:
                    await ws.send_json({"id": c["id"], "type": "subscribed", "msg": {"channel": "market_lifecycle_v2", "sid": 1}})
                    continue
                if c["cmd"] == "unsubscribe":
                    assert p["sids"] == [sid]
                    await ws.send_json({"id": c["id"], "sid": sid, "type": "unsubscribed"})
                    mine, sid = [], None
                    continue
                if c["cmd"] == "subscribe":
                    self.sid += 1
                    sid = self.sid
                    await ws.send_json({"id": c["id"], "type": "subscribed", "msg": {"channel": "ticker", "sid": sid}})
                if p.get("action") == "delete_markets":
                    gone = set(p["market_tickers"])
                    mine = [t for t in mine if t not in gone]
                    self.whole += not mine
                else:
                    mine += p["market_tickers"]
                if c["cmd"] != "subscribe":
                    seq += 1
                    await ws.send_json({"id": c["id"], "sid": sid, "seq": seq, "type": "ok", "msg": {"market_tickers": mine}})
                if p.get("send_initial_snapshot"):
                    for t in p["market_tickers"]:
                        seq += 1
                        await ws.send_str(self.price(t, seq))
        except ConnectionError:
            pass
        finally:
            pinger.cancel()
        return ws

    def price(self, ticker, seq, bid=44):
        return json.dumps({"type": "ticker", "sid": self.sid, "sending_ts_ms": int(time.time() * 1000), **({"seq": seq} if seq is not None else {}), "msg": {
            "market_ticker": ticker, "market_id": "0" * 36, "price_dollars": f"0.{bid}00", "yes_bid_dollars": f"0.{bid}00", "yes_ask_dollars": f"0.{bid + 2}00",
            "volume_fp": "40.00", "open_interest_fp": "20.00", "yes_bid_size_fp": "10.00", "yes_ask_size_fp": "12.00", "ts": int(time.time()), "ts_ms": int(time.time() * 1000)}})

    async def _ping(self, ws):
        while True:
            await asyncio.sleep(self.ping_every or .1)
            if self.ping_every:
                await ws.ping(b"heartbeat")

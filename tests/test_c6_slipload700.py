"""Independent checker 6 (throwaway): 700 members, each with a slip of three picks of their own, when every chance on the CS2 board moves a little: what
the slip check and the swap advice ask again (web/v3/distinct.js outdated, web/upgrade.js adviceMoved) costs, at the page's own spread, beside the live questions."""
import http.client, json, os, random, threading, time, warnings
import pytest
import whop_auth
import tests.test_live4_1225_load700 as L4

N = 700


@pytest.mark.parametrize("rows", [1400, 5000])
@pytest.mark.parametrize("ask", [True, False])
def test_load(rows, ask, monkeypatch):
    pytest.importorskip("brotli")
    monkeypatch.setenv("CHK_ROWS", str(rows))
    for k in ("SCOUT_WB_SLIP_CHECK", "SCOUT_WB_GENIE_SLIP", "SCOUT_GENIE"):
        monkeypatch.setenv(k, "1")
    site = L4.Cs2(.02)
    try:
        recs = json.loads(site.get("/api/upgrade/board?sport=cs2")[1])["records"]
        pp = [r for r in recs if r["offer"]["platform"] == "prizepicks"]
        rng, slips = random.Random(7), []
        for i in range(N):
            out = []
            for n, r in enumerate(rng.sample(pp, 3)):
                o, m = r["offer"], r["market"]
                out.append({"id": f"l{n}", "sport": "cs2", "book": o["platform"], "row_id": o["offer_id"], "rev": o["revision"], "read_rev": r["scout"]["read_rev"], "side": r["scout"]["side"] or "over", "line": o["line"],
                            "event_id": r["event"]["id"], "player": r["player"]["name"], "team": r["player"].get("team") or "", "player_key": r["player"]["key"], "stat": m["stat"], "period": m["period"], "stat_label": m.get("stat_label") or "Kills"})
            slips.append(out)
        rows_, lock, stop = [], threading.Lock(), [0]

        def call(i, c, how, path, body=None):
            h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Origin": f"http://127.0.0.1:{site.port}", "Accept-Encoding": "gzip"}
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
            t = time.time()
            for k in range(3):
                try:
                    c[0].request("POST" if data else "GET", "/api/upgrade/" + path, body=data, headers=h)
                    r = c[0].getresponse()
                    raw = r.read()
                    st = r.status
                    break
                except (OSError, http.client.HTTPException):
                    c[0].close()
                    c[0] = http.client.HTTPConnection("127.0.0.1", site.port, timeout=90)
                    st, raw = 0, b""
            with lock:
                rows_.append((how, round(t - t0, 2), round((time.time() - t) * 1000), st, raw[:160] if st != 200 else b""))

        def member(i):
            r = random.Random(i)
            c = [http.client.HTTPConnection("127.0.0.1", site.port, timeout=90)]
            plan = [(x, "live", "live?on=cs2", None) for x in [r.random() * 5 + 6 * k for k in range(8)]]
            if ask:
                plan += [(10 + 1 + 1.5 + r.random() * 18.5, "explain", "slip-explain", {"legs": slips[i]}), (10 + 1 + 2 + r.random() * 20, "advice", "slip-advice", {"legs": slips[i], "entry_types": {"prizepicks": "power"}})]
            for at, how, path, body in sorted(plan, key=lambda x: x[0]):
                time.sleep(max(0, t0 + at - time.time()))
                call(i, c, how, path, body)
        for i in range(3):                                # one each before: the shared indexes are warm, as on a site in use
            t0 = time.time()
            call(i, [http.client.HTTPConnection("127.0.0.1", site.port, timeout=90)], "warm", "slip-explain", {"legs": slips[i]})
            call(i, [http.client.HTTPConnection("127.0.0.1", site.port, timeout=90)], "warm", "slip-advice", {"legs": slips[i], "entry_types": {"prizepicks": "power"}})
        print("warm", rows_)
        warm = list(rows_)
        rows_.clear()
        t0 = time.time() + 2
        ts = [threading.Thread(target=member, args=(i,), daemon=True) for i in range(N)]
        [t.start() for t in ts]
        time.sleep(max(0, t0 + 10 - time.time()))
        a = site.state()
        site.get("/__move?all=1")
        [t.join(150) for t in ts]
        b = site.state()
        out = {}
        for how in ("live", "explain", "advice"):
            v = sorted(x[2] for x in rows_ if x[0] == how and (how != "live" or x[1] >= 10))
            if v:
                out[how] = {"n": len(v), "p50": v[len(v) // 2], "p95": v[int(len(v) * .95)], "max": v[-1], "bad": sorted({(x[3], x[4]) for x in rows_ if x[0] == how and x[3] != 200}, key=str)[:3], "nbad": sum(x[3] != 200 for x in rows_ if x[0] == how)}
        warnings.warn("LOAD " + json.dumps({"rows": len(recs), "ask": ask, "cpu s": round(b["cpu"] - a["cpu"], 1), "warm": [[w[0], w[2], w[3], str(w[4])] for w in warm], **out}, default=str), stacklevel=1)
    finally:
        site.close()

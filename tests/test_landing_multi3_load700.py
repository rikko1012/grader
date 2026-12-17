"""landing-multi3-1217: 700 signed-out visitors at once on "/" get one body and one ETag (the prebuilt
bytes object; the request path builds nothing and reads no board), and a conditional request answers 304. Fixture reviews only."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import landing_v3
import server
import workspace_api
from tests.test_landing_multi3 import page  # noqa: F401
from tests.test_landing_v3 import get, srv  # noqa: F401


def test_700_visitors_get_one_third_pass_page(page, monkeypatch):
    for k in ("CBB", "CFB", "NHL", "VALORANT", "COD"):
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k}", "1")
    landing_v3.reset()
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    builds, reads, real = [], [], landing_v3.build

    def counted(*a, **k):
        builds.append(1)
        return real(*a, **k)
    monkeypatch.setattr(landing_v3, "build", counted)
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: reads.append(1) or {"body": None})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        want = get(port, "/")[2]
        assert b'<body class="m3">' in want and b"One graded board." in want and b'id="sp-p-nhl"' in want
        for _ in range(100):
            if not landing_v3._BUILDER["busy"]:
                break
            time.sleep(0.05)
        n0 = len(builds)

        def one(_):
            for attempt in range(3):
                try:
                    return get(port, "/")
                except OSError:
                    time.sleep(0.2 * (attempt + 1))
            return get(port, "/")

        with ThreadPoolExecutor(max_workers=700) as pool:
            out = list(pool.map(one, range(700)))
        assert all(st == 200 for st, _h, _b in out)
        assert len({b for _s, _h, b in out}) == 1 and len({h["etag"] for _s, h, _b in out}) == 1
        assert len(builds) == n0                                    # 700 requests built nothing
        assert reads == []                                          # and nothing read the board
        assert get(port, "/", {"If-None-Match": out[0][1]["etag"]})[0] == 304
        for pic in ("laptop", "build"):                   # the new pictures are public, cacheable landing images
            st, h, body = get(port, f"/landing/multi3-{pic}.webp")
            assert st == 200 and body[:4] == b"RIFF" and "max-age" in h.get("cache-control", "")
        for font in ("inter-latin", "manrope-latin"):               # and the page's two fonts, with no sign-in
            st, h, body = get(port, f"/v3/font/{font}.woff2")
            assert st == 200 and body[:4] == b"wOF2" and h.get("etag")
    finally:
        httpd.shutdown()

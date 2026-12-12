"""landing-multi-1210: 700 signed-out visitors at once on "/" with SCOUT_LANDING_MULTI on get one body and one ETag (the prebuilt
bytes object; the request path builds nothing), and a conditional request answers 304. Fixture reviews only, no board read."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import landing_v3
import server
from tests.test_landing_multi import page  # noqa: F401
from tests.test_landing_v3 import get, srv  # noqa: F401


def test_700_visitors_get_one_multi_sport_page(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    builds, real = [], landing_v3.build

    def counted(*a, **k):
        builds.append(1)
        return real(*a, **k)
    monkeypatch.setattr(landing_v3, "build", counted)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        want = get(port, "/")[2]
        assert b'class="hx-page pro multi"' in want and b"See the grade." in want and b'id="preview"' in want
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
        assert get(port, "/", {"If-None-Match": out[0][1]["etag"]})[0] == 304
    finally:
        httpd.shutdown()

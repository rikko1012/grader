"""start-1219 (owner 2026-12-19, landing research): /start, the ad-entry page. One easy question first (which sport), that sport's
rows from the member board, price and terms beside the button, what happens after joining, a sticky Join bar on phones.
Research-tool wording only, no player, app or book names, nothing the live model holds at Lean shown with a letter, Join stays a
plain checkout link, never indexed, SCOUT_START_PAGE=0 = unknown route. 700 visitors at once get one body and build nothing."""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import landing_multi3 as m3
import landing_v3
import seo
import server
import workspace_api
from tests.test_ad_page_1218 import JOIN, WORDS, text
from tests.test_landing_v3 import get, srv  # noqa: F401


def build(rv=(15, 5.0)):
    return seo._build_start(JOIN, rv)


def test_copy_is_research_wording_with_plain_join_links(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    body = build()
    s, t = body.decode(), text(body)
    assert "{{" not in s and not WORDS.search(t), WORDS.search(t)
    assert s.count(f'href="{JOIN}"') == 4                                       # header, hero, final, phone dock
    assert '<meta name="robots" content="noindex">' in s and landing_v3.PRICE_M in t and "Cancel anytime" in t
    assert "Which sport do you follow most?" in t and "A model estimate is a chance, not a promise." in t
    assert "5.0 from 15 member reviews" in re.sub(r"\s+", " ", t) and "in the free Discord" in t


def test_rows_are_saved_board_rows_without_names_or_held_groups():
    doc = m3.data()
    body = build().decode()
    for sp in seo.START_SPORTS:
        rows = seo.start_rows(doc, sp)
        assert rows and f'id="st-p-{sp}"' in body
        assert body.count('<li class="r">', body.index(f'id="st-p-{sp}"'), body.index("</ul>", body.index(f'id="st-p-{sp}"'))) == len(rows)
        assert all((sp, r["stat"]) not in seo.START_HELD for r in rows)
        for r in doc["sets"][sp]["rows"]:
            assert r["name"] not in body and doc["sets"][sp]["match"] not in body   # no athlete, team or matchup on the ad page
    labels = {x["label"] for st in doc["sets"].values() for r in st["rows"] for x in r.get("lines") or []}
    assert not any(lab in body for lab in labels)                               # no app or book names
    assert doc["screens"]["date"] in body                                       # the rows say when they were saved


def test_no_reviews_and_no_rows_still_build(monkeypatch):
    s = build(None).decode()
    assert "member review" not in s and "in the free Discord" in s
    monkeypatch.setattr(m3, "data", lambda: {})
    s = build(None).decode()
    assert "{{" not in s and 'id="demo"' not in s and "Check the numbers first." in s and s.count(f'href="{JOIN}"') == 4


def test_route_switch_pixel_and_sitemap(monkeypatch):
    monkeypatch.delenv("SCOUT_START_PAGE", raising=False)
    assert seo.handles("/start") and "/start" not in seo.public_paths() and "/start" not in seo.sitemap_xml().decode()
    monkeypatch.setenv("SCOUT_START_PAGE", "0")
    assert not seo.handles("/start")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    off = seo.start_page(JOIN, (15, 5.0))
    monkeypatch.delenv("SCOUT_WHOP_PIXEL", raising=False)
    on = seo.start_page(JOIN, (15, 5.0))
    assert on.count(landing_v3.WHOP_PIXEL.encode()) == 1 and on.replace(landing_v3.WHOP_PIXEL.encode(), b"") == off
    assert seo.start_page(JOIN, (15, 5.0)) is on


def test_700_visitors_get_one_body_and_build_nothing(srv, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_SEO", "1")                                        # on in production (the /research route rides on it)
    monkeypatch.setenv("SCOUT_START_V2", "0")                                   # this page is what /start serves with that switch off
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    builds, reads, real = [], [], seo._build_start

    def counted(*a, **k):
        builds.append(1)
        return real(*a, **k)
    monkeypatch.setattr(seo, "_build_start", counted)
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: reads.append(1) or {"body": None})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        st, h, want = get(port, "/start")
        assert st == 200 and b"Which sport do you follow most?" in want and "noindex" in h.get("x-robots-tag", "")
        n0 = len(builds)

        def one(_):
            for attempt in range(3):
                try:
                    return get(port, "/start")
                except OSError:
                    time.sleep(0.2 * (attempt + 1))
            return get(port, "/start")

        t0 = time.time()
        with ThreadPoolExecutor(max_workers=700) as pool:
            out = list(pool.map(one, range(700)))
        took = time.time() - t0
        assert all(s == 200 for s, _h, _b in out)
        assert len({b for _s, _h, b in out}) == 1
        assert len(builds) == n0 and reads == []                                # 700 requests built nothing, read no board
        assert took < 60, took
        if out[0][1].get("etag"):
            assert get(port, "/start", {"If-None-Match": out[0][1]["etag"]})[0] == 304
    finally:
        httpd.shutdown()


def test_held_groups_are_the_live_sel1_groups():
    """A saved letter never shows where the live model holds the group at Lean (sel-1: sports/grade_rules + letter_containment)."""
    import letter_containment
    from pathlib import Path
    # read the sports rule from its source: the esports side never imports the sports package (sports/tests/test_sports_isolation.py)
    src = (Path(seo.__file__).parent / "sports" / "grade_rules.py").read_text(encoding="utf-8")
    sports_sel = eval(re.search(r"^SEL_STATS = (\{.*\})$", src, re.M).group(1), {"__builtins__": {}, "frozenset": frozenset})
    key = {"Points": "points", "Receiving yards": "rec_yds", "Rush yards": "rush_yds", "Rush attempts": "rush_att", "Kills": "kills"}
    live = {(lg, k) for lg, ks in sports_sel.items() for k in ks} | {(sp, k) for sp, ks in letter_containment.SEL_STATS.items() for k in ks}
    assert {(sp, key[lab]) for sp, lab in seo.START_HELD} == live

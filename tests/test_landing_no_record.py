"""Owner 2026-11-30: "get rid of the public record from the landing page". Every landing variant a signed-out visitor can be
served carries no public-record element (no link, count, table, section, pricing bullet, FAQ claim, demo-nav label, units post or
browser /api/record fetch), checked on the rendered bytes. The /record route, SCOUT_PUBLIC_RECORD, the member nav and the saved
record itself are untouched: /record still serves, and the admin posts path keeps landing_v3.record_key / _record_compute.

Variants: the story page (hero on / hero off / feature sections off), the SCOUT_LANDING_STORY=0 rollback (web/v3/landing.html),
the classic page (web/landing.html, SCOUT_UI_V3=0) and its UI_NEXT copy, and the exception fallback of server.landing_v3_page."""
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

import landing_v3
import server
from tests.test_landing_v3 import srv, seed, board, JOIN, get, wait_builder  # noqa: F401

# Anything that reads as the public record or a result claim on a sales page. Case-insensitive, over the whole page (markup, inline
# CSS and inline JS): the word itself never appears, so no link, label, selector, comment or fetch can carry it back.
FORBIDDEN = (r"record", r"\+\s*46\s*U\b", r"OWNER_UNITS", r"graded picks", r"decided picks", r"scored in public", r"scored after", r"data-to=",
             r"losses included", r"losing days", r"cashed", r"saved before the game")

STORY_VARIANTS = (  # (SCOUT_LANDING_STORY, SCOUT_LANDING_FEATURES, SCOUT_LANDING_HERO)
    ("1", "1", "1"),  # the served default: story + feature sections + interactive hero
    ("1", "1", "0"),  # story + feature sections + the old device collage
    ("1", "0", "1"),  # story + the tabbed feature theatre (hero needs the feature sections: old hero)
    ("1", "0", "0"),  # story + the tabbed feature theatre + the old device collage
    ("0", "1", "1"),  # the rollback page web/v3/landing.html
)


def hits(body):
    s = body.decode("utf-8") if isinstance(body, bytes) else body
    return [p for p in FORBIDDEN if re.search(p, s, re.I)]


def _set(monkeypatch, story, feat, hero):
    monkeypatch.setenv("SCOUT_LANDING_STORY", story)
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", feat)
    monkeypatch.setenv("SCOUT_LANDING_HERO", hero)
    landing_v3.reset()


@pytest.mark.parametrize("story,feat,hero", STORY_VARIANTS)
def test_every_v3_landing_variant_has_no_public_record(srv, monkeypatch, story, feat, hero):
    seed(srv, monkeypatch, board())                     # the record answers ARE in the shared store: nothing may print them
    monkeypatch.setenv("SCOUT_PUBLIC_RECORD", "1")
    _set(monkeypatch, story, feat, hero)
    s = landing_v3.build(srv, JOIN, fetch=False)
    assert hits(s) == [], (story, feat, hero, hits(s))
    t = s.decode()
    assert "Every player prop" in t or "Grade every prop" in t           # the page itself still renders
    assert "{{" not in t and "<!--if:" not in t
    # every in-page link still has its section (the removed #record anchor left no dangling link)
    ids = set(re.findall(r'\bid="([^"]+)"', t))
    assert all(h in ids for h in re.findall(r'href="#([^"]+)"', t)), (story, feat, hero)


@pytest.mark.parametrize("story,feat,hero", STORY_VARIANTS)
def test_the_landing_builder_never_reads_the_public_record(srv, monkeypatch, story, feat, hero):
    """The background builder (fetch=True) neither peeks at nor computes a public_record answer, with SCOUT_PUBLIC_RECORD on."""
    seed(srv, monkeypatch, board(), recs=False)
    monkeypatch.setenv("SCOUT_PUBLIC_RECORD", "1")
    _set(monkeypatch, story, feat, hero)
    real_shared, real_peek = srv.shared, landing_v3._peek

    def shared(key, *a, **k):
        assert key[0] != "public_record", key
        return real_shared(key, *a, **k)

    def peek(s, key):
        assert key[0] != "public_record", key
        return real_peek(s, key)
    monkeypatch.setattr(srv, "shared", shared)
    monkeypatch.setattr(landing_v3, "_peek", peek)
    s = landing_v3.build(srv, JOIN, fetch=True)
    assert hits(s) == []


def test_the_classic_page_and_its_ui_next_copy_have_no_public_record(srv, monkeypatch):
    raw = server.web_file("landing.html")
    assert hits(raw) == [], hits(raw)
    assert b"/api/record" not in raw
    assert b"realslip-scout" not in raw            # its picture printed settled-result counts ("won 51.0% of 96 settled")
    server._LANDING.update(raw=None)
    monkeypatch.setattr(server, "ui_next_default", lambda: False)
    assert hits(server.landing_page()) == []
    monkeypatch.setattr(server, "ui_next_default", lambda: True)
    server._LANDING.update(raw=None)
    assert hits(server.landing_page()) == []            # landing_next(): the same page plus landing-next.css


def test_the_exception_fallback_has_no_public_record(srv, monkeypatch):
    seed(srv, monkeypatch, board())
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    landing_v3.reset()
    monkeypatch.setattr(landing_v3, "page", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    body = server.landing_v3_page()
    assert hits(body) == [], hits(body)


def test_the_record_route_and_member_nav_stay(srv, monkeypatch):
    """Only the landing changed: /record still serves to anyone, and the member nav still links it."""
    seed(srv, monkeypatch, board())
    monkeypatch.setenv("SCOUT_PUBLIC_RECORD", "1")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        st, _h, body = get(httpd.server_port, "/record")
        assert st == 200 and b"record" in body.lower()
        st, _h, body = get(httpd.server_port, "/")
        assert st == 200 and hits(body) == []
    finally:
        httpd.shutdown()
        wait_builder()
    assert callable(landing_v3.record_key) and callable(landing_v3._record_compute)     # /admin/post_drafts.json reads through them
    shell = (server.WEB / "v3" / "shell.js").read_text(encoding="utf-8")
    hub = server.web_file("upgrade-hub.js").decode("utf-8")
    assert "Record" in hub and "['record', 'Public Record', 'record', '#/record']" in shell


def test_a_landing_v3_failure_serves_the_last_good_v3_page(srv, monkeypatch):
    """The exception path never falls back to the classic page while a good v3 page exists (W7): same bytes object."""
    seed(srv, monkeypatch, board())
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    landing_v3.reset()
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    good = server.landing_v3_page()
    assert b'class="hx-page' in good and hits(good) == []
    monkeypatch.setattr(landing_v3, "page", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert server.landing_v3_page() is good


def test_the_fallback_overlay_files_carry_no_record_and_style_the_new_box():
    """The classic page's v3 overlay (/v3/landing.css + /v3/landing.js, served beside web/landing.html) names no record and styles
    the box that replaced the record box (.howend), so the fallback keeps its v3 shape. shell.js (shared with member pages, where
    the member nav keeps Record) builds no nav on the landing (MEMBER pages only) and is not checked here."""
    css = (server.WEB / "v3" / "landing.css").read_text(encoding="utf-8")
    js = (server.WEB / "v3" / "landing.js").read_text(encoding="utf-8")
    assert hits(css) == [] and hits(js) == []
    assert "html[data-ui-v3] .howend{" in css and "html[data-ui-v3] .howend p," in css
    assert "if (!MEMBER[PAGE]) return;" in (server.WEB / "v3" / "shell.js").read_text(encoding="utf-8")

"""app-native-1223: the iPhone app's own copy of the member page (ui_v3.page(app=True)), as the real Handler sends it. No browser."""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import iphone_welcome
import server
import ui_v3
from tests.test_ui_v3_gate import env, get, v3env  # noqa: F401

APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
OPEN = b"window.scoutAppPlace = p"


def ask(base, ua, path="/", extra=None):
    return get(base, path, "good-u1", {"User-Agent": ua, **(extra or {})})


def test_the_app_is_told_apart_by_the_name_the_iphone_shell_sends():
    assert ui_v3.APP_UA.pattern == iphone_welcome.APP_UA.pattern
    assert ui_v3.for_app("cs2", APP) and not ui_v3.for_app("cs2", SAFARI) and not ui_v3.for_app("cs2", None)
    assert not ui_v3.for_app("cs2", "x" * 1100 + " PropGraderApp/1.0") and not ui_v3.for_app("cs2", "MyPropGraderApp/1.0")
    assert not ui_v3.for_app("lol", APP) and not ui_v3.for_app("landing", APP)


def test_only_the_app_gets_the_copy_and_the_switch_takes_it_back(v3env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_APP_FEEL", "1")
    tab, app = ask(v3env.base, SAFARI)[1], ask(v3env.base, APP)[1]
    assert OPEN not in tab and app.count(OPEN) == 1
    # a browser tab's page is what the page builder sent before the copy existed
    assert tab == ask(v3env.base, "Mozilla/5.0 (Windows NT 10.0) Chrome/140")[1]
    # the place is in the address before anything asks for a board or a script
    assert app.index(OPEN) < app.index(b"<link") and app.index(OPEN) < app.index(b"/api/upgrade/")
    assert b"</script" not in ui_v3._script("app-open.js")[8:-9]
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert ask(v3env.base, APP)[1] == ask(v3env.base, SAFARI)[1] and OPEN not in ask(v3env.base, APP)[1]


def test_the_app_shows_its_page_at_three_quarters_and_the_site_never_does(v3env, monkeypatch):
    """app-size-1224 (owner 2026-12-24, a picture of the site in Safari at 75 %: "Make the in app feel & look like this")"""
    for k in ("SCOUT_UI_V3", "SCOUT_UPGRADE", "SCOUT_APP_FEEL"):
        monkeypatch.setenv(k, "1")
    said = lambda ua: re.findall(rb'<meta name="viewport" content="([^"]*)"', ask(v3env.base, ua)[1])  # noqa: E731
    monkeypatch.setenv("SCOUT_APP_SCALE", "1")
    before, site = said(APP), said(SAFARI)
    monkeypatch.delenv("SCOUT_APP_SCALE")
    assert said(APP) == [b"width=device-width, initial-scale=0.75, minimum-scale=0.75, maximum-scale=0.75, user-scalable=no"]
    assert said(SAFARI) == site == before and len(site) == 1 and b"0.75" not in site[0]
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.85")                       # read per request: another size needs no release
    assert b"initial-scale=0.85" in said(APP)[0]
    for raw, size in (("nonsense", 0.75), ("3", 1.0), ("0.1", 1.0), ("nan", 1.0), ("", 0.75), ("off", 1.0), ("No", 1.0), ("0.7", 1.0)):
        monkeypatch.setenv("SCOUT_APP_SCALE", raw)
        assert ui_v3.app_scale() == size


def test_no_style_sheet_script_or_answer_holds_up_the_apps_first_paint(v3env, monkeypatch):
    """The first frame (app-first.html) is the first thing in the body, and nothing before it blocks: every sheet of the head is fetched
    at once and switched on when it is in, in its old place; the three sheets server.upgrade_page's script adds are too."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_APP_FEEL", "1")
    tab, app = ask(v3env.base, SAFARI)[1], ask(v3env.base, APP)[1]
    top = app[:app.index(b'id="af-first"')]
    assert re.search(rb'<body[^>]*>\s*<style>[^<]*</style>\s*<div $', top) and b'af-first' not in tab
    sheets = re.findall(rb'<link\b[^>]*rel="stylesheet"[^>]*>', top)
    assert len(sheets) == len(re.findall(rb'<link\b[^>]*rel="stylesheet"', tab[:tab.index(b"</head>")])) >= 3
    ours = [h.decode() for t in sheets for h in re.findall(rb'href="(/[^"/][^"]*)"', t)]
    assert all(b'media="print"' in t and b"this.media='all'" in t for t in sheets) and any(h.startswith("/v3/member.css?v=") for h in ours)
    assert all(b"data-af-css" in t and b"onerror=" in t for t in sheets if b'href="/' in t)
    assert ui_v3.UPGRADE_LINK in tab and ui_v3.UPGRADE_LINK not in app and app.count(ui_v3.UPGRADE_LATE) == 1      # the literal server.py writes
    asked = re.findall(rb'<link rel="preload" href="([^"]+)" as="style">', app)
    named = lambda xs: {re.sub(r"\?v=.*", "", x) for x in xs}                 # speed-1222: a file is named with the hash of its bytes
    assert named(a.decode() for a in asked) == named(ours) | {"/upgrade/upgrade.css", "/upgrade/hub.css", "/upgrade/hub-plus.css"}
    late = re.search(rb"link\.href=\((\{[^)]*\})\)\[href\]", app)            # each sheet is fetched ahead by the very name it is then loaded by
    assert {a.decode() for a in asked} == set(ours) | set(json.loads(late.group(1)).values())
    assert not re.search(rb"<script[^>]+src=", top)                          # no script file before the first frame either
    # the app's last place, then the member's first sport, then the asks: each reads the address the one before it wrote
    order = [app.index(x) for x in (b"scout-app-place", server.MY_SPORTS_HEAD, b"window.scoutEarly=")]
    assert order == sorted(order) and app.count(server.MY_SPORTS_HEAD) == 1 and ui_v3.PLAIN_OPEN in server.MY_SPORTS_HEAD
    # the order of the rules is the page's own
    order = lambda b: re.findall(rb'rel="stylesheet"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*rel="stylesheet"', b[:b.index(b"</head>")])  # noqa: E731
    assert order(app) == order(tab)
    # the literal of upgrade_page that names those three sheets still says the same three
    assert all(h in tab for h in ui_v3.UPGRADE_SHEETS)


@pytest.fixture
def _launch_queue(monkeypatch):
    # server.main starts the HTTP server with this backlog. The default
    # of five drops connections before the handler sees them on Windows.
    monkeypatch.setattr(server.ThreadingHTTPServer, "request_queue_size", 2048)


@pytest.mark.usefixtures("_launch_queue")
def test_seven_hundred_at_once_share_two_copies(v3env, monkeypatch):
    """Both kinds of phone at the same moment on a cold page: each copy is built once, each has its own ETag, and neither is ever
    answered 'not changed' for the other's."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    built, real = [], ui_v3._build
    monkeypatch.setattr(ui_v3, "_build", lambda body, name: built.append(name) or real(body, name))
    ui_v3._PAGE.clear()
    workers, reads = 40, 700
    out, gate = {APP: set(), SAFARI: set()}, threading.Barrier(workers)

    def one(worker):
        ua = APP if worker % 2 else SAFARI
        answers = []
        gate.wait(timeout=20)
        for _ in range(worker, reads, workers):
            code, body, hdrs = ask(v3env.base, ua)[:3]
            assert code == 200 and body
            answers.append((code, hash(body), {k.lower(): v for k, v in dict(hdrs).items()}.get("etag")))
        return ua, answers

    # A worker's exception must fail the test, even if another worker got a page.
    totals = {APP: 0, SAFARI: 0}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for ua, answers in pool.map(one, range(workers)):
            totals[ua] += len(answers)
            out[ua].update(answers)
    assert totals == {APP: 350, SAFARI: 350}
    assert len(out[APP]) == len(out[SAFARI]) == 1 and not out[APP] & out[SAFARI]
    assert built.count("cs2") == 2
    (_, _, app_tag), (_, _, tab_tag) = list(out[APP])[0], list(out[SAFARI])[0]
    assert app_tag and tab_tag and app_tag != tab_tag
    assert ask(v3env.base, APP, extra={"If-None-Match": app_tag})[0] == 304
    assert ask(v3env.base, APP, extra={"If-None-Match": tab_tag})[0] == 200 and ask(v3env.base, SAFARI, extra={"If-None-Match": app_tag})[0] == 200

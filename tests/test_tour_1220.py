"""tour-1220: the member walkthrough + "What everything does" guide (web/v3/tour.js, tour.css), the last parts of the member bundles.

- SCOUT_TOUR on (the default): /v3/member.js and /v3/member.css carry them, served and cached exactly like the rest of the bundle
  (private, no-cache, ETag, 304). They have no route of their own and no page tag.
- SCOUT_TOUR=0: the bundles are the bundle bytes without them (the parts list as before), and the member page is byte-identical.
- The tour makes no request of its own, says nothing a member page must not say, and its More rows are built like the shell's.
The browser behaviour (steps, skips, focus, once per device, More, guide, phone taps) is tests/test_tour_1220_browser.py."""
import re

import pytest

import ui_v3
from tests.test_upgrade_gate import ROOT, env, get  # noqa: F401

TOUR_JS = (ROOT / "web" / "v3" / "tour.js").read_text(encoding="utf-8")
TOUR_CSS = (ROOT / "web" / "v3" / "tour.css").read_text(encoding="utf-8")


@pytest.fixture
def v3env(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    return env


CC = "public, max-age=120, stale-while-revalidate=86400"             # zero-lag (4a578bdf6): the bundle opens from the phone's own copy


def without_tour(name):
    parts = tuple(p for p in ui_v3.BUNDLES[name] if p not in ui_v3.TOUR_PARTS)
    sep = b"\n;\n" if name.endswith(".js") else b"\n"
    return sep.join(b"/* ---- web/v3/" + p.encode() + b" */\n" + (ui_v3.V3 / p).read_bytes() for p in parts)


@pytest.mark.parametrize("raw, on", [(None, True), ("1", True), ("0", False), ("false", False), ("off", False), ("no", False), (" OFF ", False)])
def test_flag_default_on_and_off_words(monkeypatch, raw, on):
    if raw is None:
        monkeypatch.delenv("SCOUT_TOUR", raising=False)
    else:
        monkeypatch.setenv("SCOUT_TOUR", raw)
    assert ui_v3.tour_on() is on


def test_tour_is_the_last_part_of_the_member_bundles_only():
    assert ui_v3.BUNDLES["member.js"][-1] == "tour.js" and ui_v3.BUNDLES["member.css"][-1] == "tour.css"
    for name, parts in ui_v3.BUNDLES.items():
        if not name.startswith("member."):
            assert not set(parts) & set(ui_v3.TOUR_PARTS), name


@pytest.mark.parametrize("name", ["member.js", "member.css"])
def test_flag_off_bundle_is_the_bundle_without_the_tour(monkeypatch, name):
    monkeypatch.setattr(ui_v3, "_distinct_on", lambda: False)        # int-1220g: distinct-1220 / changelog-bell-1220 parts follow the
    monkeypatch.setenv("SCOUT_WB_POLISH", "0")                         # tour in the bundle; this test compares the tour alone
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")                    # bl-1222: the book-lines part follows the tour too
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")                        # live-1223: and so does the live-lines part
    monkeypatch.setenv("SCOUT_CARDS_1223", "0")                        # cards-1223: the phone card's sheet follows it as well
    monkeypatch.setenv("SCOUT_QOL_1223", "0")                          # qol-1223: so do the small helps
    monkeypatch.setenv("SCOUT_MY_SPORTS", "0")                         # my-sports-1223: and the sports sheet
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")                         # tools-new-1224: and the door to Sheets and Compare
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")                    # delacct-1224: and the row "Delete account"
    monkeypatch.setenv("SCOUT_NOTIFY", "0")                            # notify-1227: and the notifications
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")                 # genie-everywhere-1225: and the Genie on the board and in Auto-build
    monkeypatch.setenv("SCOUT_NOTIFY", "0")                            # notify-1227: and the notification settings
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")                          # app-feel-1222: the installed app's parts come last
    monkeypatch.setenv("SCOUT_TOUR", "1")
    on = ui_v3.bundle(name)
    assert b"/* ---- web/v3/tour." in on and on.startswith(without_tour(name))
    monkeypatch.setenv("SCOUT_TOUR", "0")
    off = ui_v3.bundle(name)
    assert off == without_tour(name) and b"sc-tour" not in off and b"scout-tour" not in off and b"web/v3/tour." not in off
    assert ui_v3.bundle(name) is off                                            # still memoised per flag state
    monkeypatch.setenv("SCOUT_TOUR", "1")
    assert ui_v3.bundle(name) == on


def test_assets_cached_like_the_rest_of_the_bundle_and_no_route_of_their_own(v3env, monkeypatch):
    unknown = get(v3env.base, "/no/such/route", "good-u1")[:2]
    for path in ("/v3/tour.js", "/v3/tour.css", "/v3/guide", "/v3/member.tour.js"):
        assert get(v3env.base, path, "good-u1")[:2] == unknown, path
    seen = {}
    for flag in ("1", "0"):
        monkeypatch.setenv("SCOUT_TOUR", flag)
        for path, ctype in (("/v3/member.js", "javascript"), ("/v3/member.css", "text/css")):
            st, body, hdr = get(v3env.base, path, "good-u1")
            assert st == 200 and ctype in hdr["Content-Type"] and hdr["Cache-Control"] == CC and hdr["ETag"], (path, flag, hdr)
            assert (b"web/v3/tour." in body) is (flag == "1"), (path, flag)
            assert get(v3env.base, path, "good-u1", {"If-None-Match": hdr["ETag"]})[0] == 304
            seen[(path, flag)] = hdr["ETag"]
    assert seen[("/v3/member.js", "1")] != seen[("/v3/member.js", "0")]           # the flag changes the bytes, so the ETag
    assert seen[("/v3/member.css", "1")] != seen[("/v3/member.css", "0")]


def test_member_pages_are_byte_identical_with_the_flag_on_or_off(v3env, monkeypatch):
    for path in ("/", "/lol", "/sports"):
        monkeypatch.setenv("SCOUT_TOUR", "1")
        on = get(v3env.base, path, "good-u1")
        monkeypatch.setenv("SCOUT_TOUR", "0")
        off = get(v3env.base, path, "good-u1")
        assert on[0] == off[0] and on[1] == off[1] and on[2].get("ETag") == off[2].get("ETag"), path
        assert b"sc-tour" not in on[1] and b"scout-tour" not in on[1] and b"tour.js" not in on[1], path
    for path in ("/", "/record"):                                                # signed-out pages never load it
        monkeypatch.setenv("SCOUT_TOUR", "1")
        body = get(v3env.base, path)[1]
        assert b"/v3/member.js" not in body, path


def test_no_request_of_its_own():
    code = re.sub(r"/\*.*?\*/", "", TOUR_JS, flags=re.S)
    for bad in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "import(", "/api/"):
        assert bad not in code, bad
    assert "window.GraderMe" in code                                              # features come from the /me the hub already read


def test_hub_getter_is_read_only_and_carries_no_v3_code():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    line = [x for x in hub.splitlines() if "window.GraderMe=" in x]
    assert len(line) == 1 and line[0].lstrip().startswith("if(R.me?.features?.tour===true)window.GraderMe=")   # none with the flag off
    assert "JSON.parse(JSON.stringify(R.me?.features" in line[0]
    assert "/v3/" not in line[0] and "ScoutV3" not in line[0] and "fetch" not in line[0]


def test_me_says_tour_only_when_the_flag_is_on(v3env, monkeypatch):
    import json
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_TOUR", "1")
    assert json.loads(get(v3env.base, "/api/upgrade/me", "good-u1")[1])["features"].get("tour") is True
    monkeypatch.setenv("SCOUT_TOUR", "0")
    assert "tour" not in json.loads(get(v3env.base, "/api/upgrade/me", "good-u1")[1])["features"]       # /me as before the tour


def test_more_rows_are_built_like_the_shells_rows():
    shell = (ROOT / "web" / "v3" / "shell.js").read_text(encoding="utf-8")
    assert '<div class="sc-more__g" role="group" aria-label="' in shell and '<div class="sc-more__h" aria-hidden="true">' in shell
    assert '<div class="sc-more__g" role="group" aria-label="Help" data-v3-tour-group><div class="sc-more__h" aria-hidden="true">Help</div><div class="sc-more__list">' in TOUR_JS
    for what, text in (("tour", "Take the tour"), ("guide", "What everything does")):
        assert re.search(r'<button type="button" class="sc-more__a" data-v3-tour="' + what + r'">\' \+ ICON_\w+ \+ \'<span>' + text + "</span></button>", TOUR_JS), what
    assert "sheet.insertBefore(tmp.firstChild, legal || null)" in TOUR_JS            # a group of its own, before Legal


def test_member_text_rules():
    text = TOUR_JS + TOUR_CSS
    assert not re.search(r"hit\s*rate", text, re.I)
    for bad in (r"\bwins? more\b", r"\bprofit", r"\bguaranteed?\b", r"\bwin either way\b", r"\bNo bet\b", r"\bunsure\b", r"\bupdating\b"):
        assert not re.search(bad, TOUR_JS, re.I), bad
    assert "Lean Over" in TOUR_JS and "Lean Under" in TOUR_JS
    assert not re.search(r"#(?:d4af37|ffd700|c9a227|b8860b)\b", TOUR_CSS, re.I)     # no gold
    assert "var(--sc-" in TOUR_CSS and "min-height:44px" in TOUR_CSS and "prefers-reduced-motion" in TOUR_CSS


def test_versioned_once_per_device_key_and_guide_route():
    assert "var KEY = 'scout-tour-v1';" in TOUR_JS
    assert "var GUIDE_HASH = '#/tools?v3=guide';" in TOUR_JS

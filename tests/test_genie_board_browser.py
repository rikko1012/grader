"""genieall: a typed request in the board's own search field, in a real browser against the real server (the server reads the words by our own
rules; Google is the counted stand-in of tests/genie_stub.py), and window.GraderGenie, the bridge Auto-build uses."""
import json
import os

import pytest

import genie_ai
import whop_auth
import workspace_genie as genie
from tests.genie_stub import Stub, http_bytes, said, wait_free
from tests.test_app_feel_1222_browser import APP
from tests.test_build_modes_browser import WIDE, fx, studio  # noqa: F401
from tests.test_every_track_1223_browser import env, find  # noqa: F401
from tests.test_launch_board_browser import FLAGS, ROW
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_upgrade_browser import OWNER
from tests.test_upgrade_browser import env as page_env  # noqa: F401

SHOTS = os.environ.get("GENIE_SHOTS")
BOX, LINE = "#hub-genie", "#hub-genie .h-gq-line"
STATE = """() => ({sport: document.querySelector('#hub-sports [aria-pressed=true]')?.dataset.id, side: document.querySelector('#hub-side').value, grade: document.querySelector('#hub-minGrade').value,
  sort: document.querySelector('#hub-sort').value, q: document.querySelector('#hub-q').value, rows: [...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => r.dataset.record)})"""


@pytest.fixture
def board(engines, env, monkeypatch):  # noqa: F811
    """board(sport, width, height, theme, app) -> a member's board; p.asked = the bodies sent to genie-ask"""
    genie.reset()
    google = Stub().install(monkeypatch)
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    made = []

    def open_(sport="nba", w=1280, h=900, theme="dark", app=False, engine="chromium"):
        phone = w < 900
        c = engines(engine).new_context(viewport={"width": w, "height": h}, color_scheme=theme, device_scale_factor=2 if phone else 1,
                                        **({"has_touch": True, "is_mobile": True} if phone else {}), **({"user_agent": APP} if app else {}))
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}'); }} catch (e) {{}}")
        p = c.new_page()
        p.set_default_timeout(20000)
        p.errors, p.asked, p.google = [], [], google
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.on("request", lambda r: p.asked.append(json.loads(r.post_data)) if r.url.endswith("/api/upgrade/genie-ask") else None)
        made.append((c, p))
        p.goto(env.url + f"/#/board?sport={sport}")
        p.wait_for_selector(ROW, timeout=30000)
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    google.close()
    wait_free()
    genie_ai.reset()
    genie.reset()
    assert not errors, errors


def state(p):
    return p.evaluate(STATE)


def ask(p, text):
    find(p, text)
    p.locator("#hub-q").press("Enter")
    p.wait_for_function("() => { const e = document.querySelector('#hub-genie'); return e && !e.hidden && !/Reading/.test(e.innerText) && !e.querySelector('.h-gq-ask'); }")


def shot(p, name):
    if SHOTS:
        p.screenshot(path=os.path.join(SHOTS, name + ".png"))


def records(p, sport):
    return p.evaluate("s => fetch('/api/upgrade/board?sport=' + s).then(r => r.json()).then(d => d.records.map(r => [r.player.name, r.player.team, r.player.opponent, r.market.stat, r.scout.side, r.scout.grade, r.offer.platform, r.event.label]))", sport)


def names_of(p):
    """(name, team, side, stat) of the lines on screen, from the board's own answer"""
    return p.evaluate("""async () => { const sport = document.querySelector('#hub-sports [aria-pressed=true]').dataset.id, all = {};
      for (const s of sport === 'all' ? ['cs2', 'lol', 'nba', 'nfl'] : [sport]) for (const r of (await (await fetch('/api/upgrade/board?sport=' + s)).json()).records || []) all[[r.sport, r.offer.platform, r.offer.offer_id].join('|')] = r;
      return [...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t => all[t.dataset.record]).map(r => [r.player.name, r.player.team, r.scout.side, r.market.stat, r.offer.platform]); }""")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_request_on_a_phone_is_understood_in_one_line_and_undone_with_one_tap(board, theme):
    p = board("nba", 402, 778, theme, app=True)
    before = state(p)
    find(p, "nba unders")
    p.wait_for_selector(".h-gq-ask")
    assert state(p)["rows"] == before["rows"]                                 # the board stands still under a half-typed request
    shot(p, f"typed-{theme}")
    p.locator(".h-gq-ask").tap()
    p.wait_for_selector(".h-gq-undo")
    now = state(p)
    assert (now["sport"], now["side"], now["q"]) == ("nba", "under", "") and p.locator(LINE).inner_text() == "NBA · Under"
    assert p.locator("#hub-chips").inner_text() == "" and p.locator("#hub-clear").is_hidden()        # said once
    assert p.asked == [{"surface": "board", "text": "nba unders"}] and not p.google.requests
    size = p.locator(BOX).evaluate("""e => [...e.querySelectorAll('button,p')].map(x => [x.tagName, x.getBoundingClientRect().height, parseFloat(getComputedStyle(x).fontSize)])""")
    assert all(f >= 15 for _, _, f in size) and all(h >= 59 for t, h, _ in size if t == "BUTTON"), size
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shot(p, f"on-{theme}")
    p.locator(".h-gq-undo").tap()
    p.wait_for_function("document.querySelector('#hub-genie').hidden")
    assert state(p) == before


def test_names_stats_apps_and_grades_set_the_boards_own_filters(board):
    p = board("nba")
    ask(p, "knicks points on prizepicks")                                     # a team by its last name, never its opponent's players
    assert names_of(p) == [["Karl Anders", "NYK", "under", "points", "prizepicks"]], names_of(p)
    assert p.locator(LINE).inner_text() == "NBA · New York Knicks · points · PrizePicks"
    ask(p, "nba no knicks")                                                   # the next request starts clean
    assert {r[1] for r in names_of(p)} == {"BOS", "CHI", "MIA"} and p.locator(LINE).inner_text() == "NBA · without New York Knicks"
    ask(p, "nba assists B or better highest chance")
    assert {r[0] for r in names_of(p)} == {"Reed Lean"} and state(p)["sort"] == "chance"
    p.locator(".h-gq-undo").click()                                           # back to before the first of them
    now = state(p)
    assert (now["side"], now["grade"], now["sort"]) == ("all", "all", "edge") and len({r[0] for r in names_of(p)}) == 4
    ask(p, "anders under")
    assert {r[0] for r in names_of(p)} == {"Karl Anders"}
    p.locator("#hub-sports [data-id=nfl]").click()                            # another sport: the names stay behind, the plain filters show as chips
    p.wait_for_function("document.querySelector('#hub-genie').hidden")
    assert p.locator("#hub-chips [data-id=side]").count() == 1
    assert not p.google.requests and all("names_ok" not in b for b in p.asked)


def test_a_plain_name_searches_as_before_and_asks_nothing(board):
    p = board("nba")
    for text, want in (("anders", {"Karl Anders"}), ("Jay Brown", {"Jay Brown"}), ("points", {"Karl Anders", "Jay Brown"})):
        find(p, text)
        assert p.locator(BOX).is_hidden() and state(p)["q"] == text
        assert {r[0] for r in names_of(p)} >= want
        p.locator("#hub-q").press("Enter")
    assert not p.asked


def test_an_unknown_name_asks_first_and_is_never_guessed(board):
    p = board("nba", 402, 778, app=True)
    before = state(p)["rows"]
    ask(p, "nba unders no wombats")
    panel = p.locator(f"{BOX} .h-gem")
    assert "Let Google’s Gemini read your questions?" in panel.inner_text() and not p.google.requests
    shot(p, "panel")
    assert all(b >= 59 for b in panel.locator("button").evaluate_all("e => e.map(x => x.getBoundingClientRect().height)"))
    p.wait_for_timeout(750)
    panel.get_by_text("Not now").tap()
    p.wait_for_selector(".h-gq-b")
    assert "Not on the board right now: “wombats”" in p.locator(LINE).inner_text() and state(p)["rows"] == before
    shot(p, "missing")
    assert p.locator(".h-gq-b").count() == 3 and not p.google.requests
    p.locator(".h-gq-b").last.tap()                                           # an example works
    p.wait_for_selector(".h-gq-undo")
    assert p.locator(LINE).inner_text().endswith("starting within the hour")


def test_allow_sends_only_the_typed_words_and_the_answer_is_ours(board):
    p = board("nba")
    p.google.reply = lambda c, r: c.sendall(http_bytes(said(json.dumps({"sports": ["nba"], "side": "under"}))))
    ask(p, "nba unders no wombats")
    p.wait_for_timeout(750)
    p.locator(f"{BOX} .h-gem button", has_text="Allow").click()
    p.wait_for_function("() => /\\w/.test(document.querySelector('#hub-genie').innerText) && !/Reading/.test(document.querySelector('#hub-genie').innerText)")
    assert p.google.requests and p.asked[-1] == {"surface": "board", "text": "nba unders no wombats", "names_ok": False, "ai_permission": True}
    assert "wombats" in p.locator(LINE).inner_text()                          # left out by nobody: said, not dropped


def test_a_slip_request_on_the_board_is_offered_in_auto_build(board):
    p = board("nba")
    ask(p, "safest 2 pick nba slip")
    assert "2 picks" in p.locator(LINE).inner_text() and not p.google.requests
    p.locator("[data-hub=genie-build]").click()
    p.wait_for_function("document.querySelector('#hub-studio-section') && !document.querySelector('#hub-studio-section').hidden")
    p.wait_for_function("() => !document.querySelector('#hub-generate').disabled && /\\w/.test(document.querySelector('#hub-generation-status').textContent)")
    assert p.locator("#hub-generation-count").input_value() == "2"


def test_part_off_is_the_page_as_it_was(board, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")
    p = board("nba")
    find(p, "best nba unders")
    p.locator("#hub-q").press("Enter")
    assert p.locator(BOX).count() == 0 and not p.asked and p.evaluate("window.GraderGenie === undefined") and state(p)["rows"] == []
    css = p.evaluate("fetch('/v3/member.css').then(r => r.text())")
    assert "genie-board.css" not in css


BUILD = "([c, names]) => { const f = GraderGenie.names(names, c.sports); return GraderGenie.build(c, f.found).then(x => ({...x, missing: f.missing, words: GraderGenie.words(c, f.found)})); }"


def test_build_sets_the_forms_own_controls_and_narrows_the_pool(engines, fx, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    c, p = studio(engines("chromium"), fx, monkeypatch, WIDE)
    sent = []
    p.on("request", lambda r: sent.append((r.url.split("/api/upgrade/")[1].split("?")[0], r.url, r.post_data)) if "/api/upgrade/generate" in r.url else None)
    val = lambda k: p.locator(f"#hub-generation-{k}").input_value()  # noqa: E731
    legs = lambda: p.evaluate("() => [...document.querySelectorAll('#hub-generated .h-generated-card')].map(c => [...c.querySelectorAll('li strong')].map(x => x.textContent))")  # noqa: E731
    try:
        out = p.evaluate(BUILD, [{"sports": ["cs2"], "picks": 3, "slips": 3, "entry": "flex", "book": "prizepicks"}, []])
        assert out["ok"], out
        assert (val("count"), val("slips"), val("type"), val("book")) == ("3", "3", "flex", "prizepicks") and [s[0] for s in sent] == ["generate"]
        assert len(legs()) == 3 and all(len(s) == 3 for s in legs())
        assert p.locator(".sb-seg[data-for=hub-generation-slips] button[aria-pressed=true]").get_attribute("data-v") == "3"      # the control members see
        gone = legs()[0][0]
        sent.clear()
        out = p.evaluate(BUILD, [{"sports": ["cs2"], "picks": 2, "slips": 1, "entry": "power"}, [{"text": gone.lower(), "out": True}]])
        assert out["ok"] and f"Left out: {gone}." in out["said"] and [s[0] for s in sent] == ["generate-view"], out
        assert gone not in [n for s in legs() for n in s] and len(legs()) == 1
        assert f"Left out: {gone}." in p.locator("#hub-generated").inner_text()
        sent.clear()                                                          # the saved batch built again keeps what it left out
        p.evaluate("document.querySelector('#hub-generated').insertAdjacentHTML('beforeend', '<button class=t-fresh data-hub=\"fresh-batch\">x</button>'); document.querySelector('.t-fresh').click()")
        p.wait_for_function("() => !document.querySelector('#hub-generate').disabled && /Left out/.test(document.querySelector('#hub-generation-status').textContent) && !document.querySelector('.t-fresh')")
        assert [s[0] for s in sent] == ["generate-view"] and gone not in [n for s in legs() for n in s]
        sent.clear()
        out = p.evaluate(BUILD, [{"sports": ["cs2"], "picks": 2, "slips": 1, "chance_first": True}, []])
        assert out["ok"] and "Highest chance first." in out["said"] and out["words"].endswith("highest chance first"), out
        best = p.evaluate("""() => fetch('/api/upgrade/board').then(r => r.json()).then(d => d.records.filter(r => r.offer.platform === 'prizepicks' && r.scout.p_side && r.market.line_type === 'standard')
          .sort((a, b) => b.scout.p_side - a.scout.p_side).slice(0, 8).map(r => r.player.name))""")
        assert set(legs()[0]) <= set(best), (legs(), best)
        for cmd, why in (({"picks": 2, "entry": "flex", "book": "underdog"}, "Underdog Flex needs at least 3 picks."), ({"sports": ["cs2", "nba"], "book": "underdog"}, "Underdog does not publish mixed-sport entries."),
                         ({"book": "fanduel"}, "Auto-build makes slips for PrizePicks and Underdog"), ({"sports": ["cs2"], "stats": ["rebounds"]}, "No rebounds lines for CS2")):
            was, n = {k: val(k) for k in ("count", "type", "book", "side")}, len(sent)
            out = p.evaluate(BUILD, [cmd, []])
            assert not out["ok"] and why in out["said"] and {k: val(k) for k in was} == was and len(sent) == n, (cmd, out)
        p.evaluate("() => document.querySelectorAll('#hub-generation-sports input').forEach(x => { x.checked = true; x.dispatchEvent(new Event('change', {bubbles: true})); })")
        out = p.evaluate("() => GraderGenie.read('build', 'safest 2 pick').then(d => GraderGenie.build(d.command, d.found))")
        assert out["ok"] and "Highest chance first." in out["said"], out                              # the owner's example with every box ticked
        out = p.evaluate(BUILD, [{"sports": ["cs2"]}, [{"text": "nobody here"}]])
        assert out["missing"] == ["nobody here"]
        assert not p.errors, p.errors
    finally:
        c.close()


def test_the_app_named_is_looked_for_in_the_sport_named(board):
    p = board("cs2")
    ask(p, "nba points overs on prizepicks")
    assert p.locator(LINE).inner_text() == "NBA · points · Over · PrizePicks"
    p.wait_for_timeout(50)
    assert names_of(p) == [["Jay Brown", "BOS", "over", "points", "prizepicks"]] and state(p)["sport"] == "nba"
    shot(p, "desktop")
    ask(p, "nba unders on fanduel no wombats")
    p.wait_for_selector(f"{BOX} .h-gem")
    p.locator("#hub-q").fill("anders")                                        # a new search puts the open question away
    p.wait_for_function("document.querySelector('#hub-genie').hidden")
    assert not p.google.requests


def test_the_line_stands_in_order_with_the_boards_tools_open(board):
    p = board("nba", 402, 778, "light", app=True)
    find(p, "nba unders")
    p.wait_for_selector(".h-gq-ask")
    shot(p, "tools-typed-light")
    p.locator(".h-gq-ask").tap()
    p.wait_for_selector(".h-gq-undo")
    p.locator(".pg-board-tools").tap()
    p.wait_for_selector("#hub-board-section[data-pg-tools=open]")
    shot(p, "tools-on-light")
    a, b = (p.locator(s).first.bounding_box() for s in (BOX, ROW))
    assert a["height"] > 0 and a["y"] + a["height"] <= b["y"] and p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    ask(p, "nba unders no wombats")
    shot(p, "panel-light")


def test_a_name_with_an_everyday_word_in_it_is_searched(board):
    """Dec 25 2026: "top" and "no" are words of a request and of names (Top Esports). Alone they never stop the search: the board says that
    nothing matches, and the row under the field still offers the question."""
    p = board("nba", 402, 778, "dark", app=True)
    for text in ("top esports", "zzzz-no-such-player"):
        find(p, text)
        p.wait_for_selector("#hub-empty:not([hidden]) .h-empty-title")
        assert text in p.locator("#hub-empty").inner_text() and p.locator(".h-gq-ask").is_visible()
    for text in ("top picks", "best unders", "show overs"):                   # requests still wait for the tap
        find(p, text)
        p.wait_for_selector(ROW)
        assert p.locator(".h-gq-ask").is_visible() and p.locator("#hub-empty").is_hidden(), text

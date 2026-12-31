"""Audit 2026-12-31, making a slip with fewer dead ends: Slips opened first, "Add 1 more pick" after a search, "Check a slip you have" on
every board, the Auto-build setup kept on the device, one repeat when lines moved, no second read of a board just read, and a wrong phone
clock. Real server, fixture boards, made-up players only."""
import json
import re

import pytest

import whop_auth
from tests.test_autobuild_saved_status_browser import iso, state
from tests.test_build_modes_browser import PHONE as SMALL, WIDE, button, done, fx, names, pick, studio  # noqa: F401
from tests.test_journey_share_browser import ROW, board, page, site  # noqa: F401
from tests.test_qol_1223_browser import tab, wait_count  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_workspace_api import fresh

BOX = "document.querySelector('#hub-generation-sports input[value=%s]')"
SHOWN = "[...document.querySelectorAll('#hub-generation-sports > label')].filter(l => l.getClientRects().length).map(l => l.querySelector('input').value)"
SETUP = """() => ({book: document.getElementById('hub-generation-book').value, slips: document.getElementById('hub-generation-slips').value,
  count: document.getElementById('hub-generation-count').value, on: [...document.querySelectorAll('#hub-generation-sports input:checked')].map(x => x.value).sort()})"""
KEPT = "() => Object.entries(localStorage).filter(([k]) => k.startsWith('scout-build-setup:')).map(([, v]) => JSON.parse(v))"
READY = "document.querySelectorAll('#hub-generation-sports input').length > 1 && !!document.querySelector('.sb-presets')"


def builder(p, site):  # noqa: F811
    p.goto(site.url + "/#/slips?tab=build")
    p.wait_for_function(READY, timeout=30000)
    p.wait_for_timeout(800)


def again(p):
    p.reload()
    p.wait_for_function(READY, timeout=30000)
    p.wait_for_timeout(800)


def light(p, books):
    """the light line check of each sport answers with these apps; -> the sports asked for"""
    asked = []

    def answer(r):
        s = re.search(r"[?&]sport=(\w+)", r.request.url).group(1)
        asked.append(s)
        got = books(s) if callable(books) else books.get(s, ["prizepicks", "underdog"])
        r.fulfill(status=503, content_type="application/json", body='{"error":"board_unavailable"}') if got is None else r.fulfill(json={"sport": s, **(got if isinstance(got, dict) else {"books": got})})
    p.route("**/api/upgrade/sport-lines?*", answer)
    return asked


# ---------------------------------------------------------------------------------------------------------------- Slips opened first
@pytest.mark.parametrize("read", ["one board", "nothing"])
def test_slips_opened_first_shows_the_sports_and_no_false_no_lines(tab, site, read):  # noqa: F811
    p = tab()
    if read == "one board":                                                                       # CS2 only, and the line checks of the others did not answer
        asked = light(p, lambda s: None)
        board(p, site, "/#/board?sport=cs2")
        p.wait_for_timeout(1200)
        p.evaluate("location.hash = '#/slips?tab=build'")
        p.wait_for_function(READY, timeout=30000)
        assert not [u for u in p.api if re.search(r"/upgrade/board\?.*sport=(nba|nfl|lol)", u)], p.api
    else:
        asked = light(p, {})
        builder(p, site)
    p.wait_for_timeout(2500)
    shown = p.evaluate(SHOWN)
    assert {"cs2", "lol", "nba", "nfl"} <= set(shown), shown
    assert "No open lines" not in p.locator(".h-generator").inner_text()
    assert not p.locator(".sb-qs-jump-n").inner_text().startswith("0 ")
    for text in p.locator(".gb-chip").all_inner_texts():
        assert re.search(r"CS2|LoL|NBA|NFL|Dota|Soccer|Tennis", text), text                       # an example names its sport
    again_and_again = lambda: [p.locator(f"[role=tab][data-hub=studio-tab][data-id={t}]").click() for t in ("slip", "build", "slip", "build")]      # noqa: E731
    if read == "one board":                                                                       # the board had asked and got no answer: Auto-build may ask once itself
        again_and_again()
        p.wait_for_timeout(700)
    n = len(asked)
    assert max(asked.count(s) for s in asked) <= (2 if read == "one board" else 1), asked
    again_and_again()
    p.wait_for_timeout(700)
    assert len(asked) == n, asked                                                                 # a tap does not ask again within the minute


@pytest.mark.parametrize("answer,seen", [([], False), (["underdog"], False), (["prizepicks"], True), ({"warming": True}, True), ({"warming": True, "books": []}, True), (None, True)],
                         ids=["none", "other-app", "this-app", "starting", "starting-empty", "failed"])
def test_a_sport_is_put_away_only_when_it_is_known_to_have_no_line_here(tab, site, answer, seen):  # noqa: F811
    p = tab()
    asked, held = light(p, lambda s: answer if s == "lol" else ["prizepicks", "underdog"]), []
    p.route(re.compile(r"/api/upgrade/board\?(.*&)?sport=lol"), lambda r: held.append(r))         # its board is still on the way
    builder(p, site)
    for _ in range(60):
        if "lol" in asked:
            break
        p.wait_for_timeout(100)
    assert "lol" in asked, asked
    p.wait_for_timeout(900)
    assert ("lol" in p.evaluate(SHOWN)) is seen
    assert "No open lines" not in p.locator(".h-generator").inner_text()
    if answer == ["underdog"]:
        p.evaluate("() => { const s = document.getElementById('hub-generation-book'); s.value = 'underdog'; s.dispatchEvent(new Event('change', {bubbles: true})); }")
        p.wait_for_function("(%s).closest('label').getClientRects().length > 0" % (BOX % "lol"))
    for r in held:
        r.abort()


def test_no_open_lines_is_said_when_every_sport_is_known_to_have_none(tab, site):  # noqa: F811
    p = tab()
    light(p, lambda s: [])
    p.route(re.compile(r"/api/upgrade/board(\?|$)"), lambda r: r.fulfill(json=dict(r.fetch().json(), records=[])))
    builder(p, site)
    p.wait_for_selector(".sb-sport-none", timeout=15000)
    assert p.evaluate("parseFloat(getComputedStyle(document.querySelector('.sb-sport-none')).fontSize)") >= 15


@pytest.mark.parametrize("feed", ["loading", "stale", "failed", "empty"])
def test_a_read_board_whose_app_feed_is_not_current_is_not_an_empty_one(tab, site, feed):  # noqa: F811
    p = tab()
    light(p, {})

    def answer(r):
        d = r.fetch().json()
        d["feeds"] = {k: dict((d.get("feeds") or {}).get(k) or {}, state=feed) for k in ("prizepicks", "underdog")}
        if feed in ("loading", "empty"):
            d["records"] = []
        r.fulfill(json=d)
    p.route(re.compile(r"/api/upgrade/board(\?|$)"), answer)
    builder(p, site)
    p.wait_for_timeout(3000)                                     # the four boards are read
    assert len([u for u in p.api if re.search(r"/api/upgrade/board(\?|$)", u)]) >= 4, p.api
    shown, words = p.evaluate(SHOWN), p.locator("#hub-generation-sports").inner_text() + p.locator("#hub-generation-summary").text_content()
    if feed == "empty":                                          # the app itself lists nothing: that is known
        assert not shown and "No open lines on this platform right now." in words
    else:
        assert {"cs2", "lol", "nba", "nfl"} <= set(shown), shown
        assert "No open lines" not in words and not re.search(r"\b0 open", words), words


def shift(p, ms):
    """both clocks of the page"""
    p.evaluate("d => { const real = Date.now; Date.now = () => real.call(Date) + d; const n = performance.now.bind(performance); performance.now = () => n() + d; }", ms)


def test_a_sport_put_away_does_not_come_back_by_itself_and_is_asked_again_on_the_next_visit(tab, site):  # noqa: F811
    p, lol, held = tab(), [[]], []
    asked = light(p, lambda s: lol[0] if s == "lol" else ["prizepicks", "underdog"])
    p.route(re.compile(r"/api/upgrade/board\?(.*&)?sport=lol"), lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"board_unavailable"}'))
    builder(p, site)
    p.wait_for_function(f"!({SHOWN}).includes('lol')", timeout=15000)
    see = lambda: [p.evaluate(SHOWN), p.locator(".sb-qs-jump-n").inner_text(), p.locator(".sb-sport-n").inner_text()]      # noqa: E731
    first, n = see(), asked.count("lol")
    shift(p, 130000)
    change(p, slips=4)
    p.wait_for_timeout(700)
    assert see() == first and asked.count("lol") == n            # a tap on a setting changes no sport and asks for nothing
    slow = lambda r: held.append(r)      # noqa: E731
    p.route("**/api/upgrade/sport-lines?sport=lol*", slow)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")      # back from another app: still away while it is asked again ...
    for _ in range(50):
        if held:
            break
        p.wait_for_timeout(100)
    p.wait_for_timeout(500)
    assert len(held) == 1 and see() == first
    held[0].fulfill(json={"sport": "lol", "books": []})
    p.wait_for_timeout(500)
    assert see() == first                                        # ... and when it still has none
    p.unroute("**/api/upgrade/sport-lines?sport=lol*", slow)
    shift(p, 130000)
    lol[0] = ["prizepicks"]
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function(f"({SHOWN}).includes('lol')", timeout=10000)
    p.wait_for_timeout(700)
    assert asked.count("lol") == n + 1 and "lol" in p.evaluate(SHOWN)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_timeout(700)
    assert asked.count("lol") == n + 1                           # at most once a minute


# ---------------------------------------------------------------------------------------------------------------- "Add 1 more pick"
@pytest.mark.parametrize("how", ["search", "typed request"])
def test_add_one_more_pick_shows_other_players_after_a(tab, site, monkeypatch, how):  # noqa: F811
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_GENIE"):
        monkeypatch.setenv(k, "1")
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    first = p.evaluate("""() => { const all = ScoutV3.boardRecs(), id = Object.keys(all).find(k => all[k].offer.platform === 'prizepicks' && document.querySelector(`#hub-rows>tr[data-record="${CSS.escape(k)}"] [data-hub=add]:not(.h-add-info)`));
      return [id, all[id].player.name]; }""")
    if how == "search":
        p.evaluate("n => { const q = document.getElementById('hub-q'); q.value = n; q.dispatchEvent(new Event('input', {bubbles: true})); }", first[1])
        p.wait_for_function(f"document.querySelectorAll('{ROW}').length < 4")
    p.locator(f'{ROW}[data-record="{first[0]}"] [data-hub=add]').first.click()
    wait_count(p, 1)
    if how != "search":                                          # a request in words narrows the board too
        p.evaluate("""n => { const q = document.getElementById('hub-q'); q.focus(); q.value = 'best ' + n + ' overs'; q.dispatchEvent(new Event('input', {bubbles: true})); }""", first[1])
        p.wait_for_selector("#hub-genie .h-gq-ask", timeout=15000)
        p.evaluate("document.getElementById('hub-q').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}))")
        p.wait_for_function("() => { const e = document.querySelector('#hub-genie'); return e && !e.hidden && !e.querySelector('.h-gq-ask') && /\\S/.test(e.innerText) && !/Reading/.test(e.innerText); }")
    p.evaluate("location.hash = '#/slips'")
    more = p.locator("#hub-studio-body .u-progress [data-hub=slip-more]")
    more.wait_for(timeout=20000)
    more.click()
    p.wait_for_function("!document.getElementById('hub-board-section').hidden")
    p.wait_for_function("""n => { const all = ScoutV3.boardRecs(); return [...document.querySelectorAll('#hub-rows>tr[data-record]')].some(r => all[r.dataset.record] && all[r.dataset.record].player.name !== n); }""", arg=first[1], timeout=10000)
    assert p.evaluate("document.getElementById('hub-q').value") == ""
    assert not p.locator("#hub-genie").count() or not p.locator("#hub-genie").inner_text().strip()
    assert p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.includes('|prizepicks|'))")


# ---------------------------------------------------------------------------------------------------------------- "Check a slip you have"
LOL = """async () => { const d = await (await fetch('/api/upgrade/board?sport=lol')).json();
  const r = (d.records || []).find(x => ['prizepicks', 'underdog'].includes(x.offer.platform) && x.market.line_type === 'standard' && x.scout && x.scout.side); return r && r.player.name; }"""


def checker(p, site):  # noqa: F811
    board(p, site, "/#/board?sport=cs2")
    name = p.evaluate(LOL)
    assert name, "fixture has no LoL line"
    p.evaluate("location.hash = '#/slips?tab=slip'")
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")
    p.evaluate("document.querySelector('[data-hub=studio-tab][data-id=slip]').click()")
    p.locator(".sb-check > summary").click()
    return name


def ask(p, words):
    p.locator(".sb-check__in").fill(words)
    p.locator(".sb-check__go").click()


def test_check_a_slip_finds_a_player_of_another_sport_and_adds_the_line(tab, site):  # noqa: F811
    p = tab()
    lol = checker(p, site)
    ask(p, lol)
    p.wait_for_selector(".sb-check__add", timeout=15000)
    p.locator(".sb-check__add").first.click()
    wait_count(p, 1)
    p.locator(".sb-check__in").fill("Zzyzx Nobody")
    p.locator(".sb-check__go").click()
    p.wait_for_function("/No open PrizePicks or Underdog line right now/.test(document.querySelector('.sb-check__out').textContent)", timeout=20000)
    assert p.evaluate("parseFloat(getComputedStyle(document.querySelector('.sb-check__none')).fontSize)") >= 15


def test_check_a_slip_without_the_other_boards_says_which_ones_it_read(tab, site):  # noqa: F811
    p = tab()
    checker(p, site)
    p.evaluate("delete window.GraderBoard")
    ask(p, "Zzyzx Nobody")
    assert "No open PrizePicks or Underdog line on the loaded boards." in p.locator(".sb-check__out").inner_text()


def test_check_a_slip_reads_two_boards_at_a_time_and_none_when_the_name_is_here(tab, site):  # noqa: F811
    p = tab()
    checker(p, site)
    p.evaluate("""() => { const f = GraderBoard; window.__now = 0; window.__most = 0; window.__n = 0;
      window.GraderBoard = {sports: () => ['a1', 'a2', 'a3', 'a4', 'a5'], load: async s => { __n++; __most = Math.max(__most, ++__now); await new Promise(r => setTimeout(r, 60)); __now--; return s !== 'a4'; }}; }""")
    here = p.evaluate("Object.values(ScoutV3.boardRecs()).find(r => r.offer.platform === 'prizepicks' && r.market.line_type === 'standard' && r.scout.side).player.name")
    ask(p, here)
    assert p.locator(".sb-check__add").count() and p.evaluate("__n") == 0
    ask(p, "Zzyzx Nobody")
    assert p.locator(".sb-check__out").inner_text().startswith("Looking")
    p.wait_for_function("/did not load/.test(document.querySelector('.sb-check__out').textContent)")
    out = p.locator(".sb-check__out").inner_text()
    assert "A4 did not load" in out and "No open" not in out, out                                 # a board that failed is named, and nothing is denied
    assert p.evaluate("[__n, __most]") == [5, 2]
    ask(p, "Zzyzx Nobody")                                                                        # an answer that comes after Clear stays away
    p.locator(".sb-check__clr").click()
    p.wait_for_timeout(600)
    assert p.locator(".sb-check__out").inner_text() == ""


# ---------------------------------------------------------------------------------------------------------------- the setup of last time
def change(p, **kw):
    for k, v in kw.items():
        pick(p, k, v)


def box(p, sport, on):
    p.evaluate("([s, on]) => { const x = document.querySelector(`#hub-generation-sports input[value=${s}]`); if (x.checked !== on) x.click(); }", [sport, on])


def test_the_auto_build_setup_is_there_after_a_reload_for_that_member_only(tab, site):  # noqa: F811
    p = tab(user="good-q1")
    light(p, {})
    builder(p, site)
    first = p.evaluate(SETUP)
    assert first["book"] == "prizepicks" and first["slips"] == "8" and first["count"] == "2" and "nba" in first["on"]
    again(p)
    assert p.evaluate(SETUP) == first and p.evaluate(KEPT) == []                                  # nothing is written by looking
    change(p, book="underdog", slips=2, count=3)
    box(p, "nba", False)
    mine = p.evaluate(SETUP)
    again(p)
    assert p.evaluate(SETUP) == mine and mine["book"] == "underdog" and "nba" not in mine["on"]
    assert p.locator('.sb-seg[data-for="hub-generation-book"] [aria-pressed=true]').first.inner_text().startswith("Underdog")
    p.context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-q2", "url": site.url}])
    again(p)
    assert p.evaluate(SETUP) == first                                                             # another member on this device
    p.context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-q1", "url": site.url}])
    again(p)
    assert p.evaluate(SETUP) == mine


def test_clear_then_one_sport_is_kept_too(tab, site):  # noqa: F811
    p = tab()
    light(p, {})
    builder(p, site)
    p.locator('.sb-sport-bar [data-sb-sports="none"]').evaluate("b => b.click()")
    assert p.evaluate(SETUP)["on"] == []
    box(p, "nfl", True)
    again(p)
    assert p.evaluate(SETUP)["on"] == ["nfl"]


def test_clear_then_all_keeps_a_sport_that_is_put_away_for_now(tab, site):  # noqa: F811
    p, lol = tab(), [[]]
    light(p, lambda s: lol[0] if s == "lol" else ["prizepicks", "underdog"])
    p.route(re.compile(r"/api/upgrade/board\?(.*&)?sport=lol"), lambda r: None)
    builder(p, site)
    p.wait_for_function(f"!({SHOWN}).includes('lol')", timeout=15000)
    first = p.evaluate(SETUP)["on"]
    assert "lol" in first
    for way in ("none", "all"):
        p.locator(f'.sb-sport-bar [data-sb-sports="{way}"]').evaluate("b => b.click()")
        p.wait_for_timeout(200)
    assert set(first) <= set(p.evaluate(SETUP)["on"])
    lol[0] = ["prizepicks"]
    again(p)
    p.wait_for_function(f"({SHOWN}).includes('lol')", timeout=15000)
    assert set(first) <= set(p.evaluate(SETUP)["on"])


def test_a_saved_sport_or_choice_that_is_not_offered_is_not_used(tab, site):  # noqa: F811
    p = tab()
    light(p, {})
    builder(p, site)
    first = p.evaluate(SETUP)
    box(p, "nba", False)
    key = p.evaluate("Object.keys(localStorage).find(k => k.startsWith('scout-build-setup:'))")
    put = lambda v: p.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, v])                # noqa: E731
    put(json.dumps({"book": "sleeper", "slips": 5000, "count": 99, "sports": {**{s: False for s in first["on"]}, "curling": True}}))
    again(p)
    assert p.evaluate(SETUP) == first and not p.locator("#hub-generation-sports input[value=curling]").count()
    for bad in ("{", "null", "[]", '"x"', '{"sports": 3, "book": {}}'):
        put(bad)
        again(p)
        assert p.evaluate(SETUP) == first, bad


def test_words_typed_to_genie_do_not_change_the_kept_setup(browser, fx, monkeypatch):  # noqa: F811
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_GENIE"):
        monkeypatch.setenv(k, "1")
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        kept = p.evaluate(KEPT)
        assert kept and kept[0]["slips"] == 4
        p.wait_for_selector("#gb-ask")
        said = lambda: p.wait_for_function("!document.querySelector('#gb-go').hasAttribute('aria-disabled') && document.querySelector('#gb-out p')", timeout=40000)      # noqa: E731
        p.locator("#gb-q").fill("one 3-pick CS2 slip on Underdog, unders only")
        p.locator("#gb-go").click()
        p.wait_for_function("document.getElementById('hub-generation-count').value === '3' && document.getElementById('hub-generation-book').value === 'underdog'", timeout=30000)
        said()
        assert p.evaluate(KEPT) == kept
        p.reload()
        p.wait_for_selector("#gb-out .gb-chip", timeout=30000)
        assert p.evaluate(SETUP)["slips"] == "4" and p.evaluate(SETUP)["book"] == "prizepicks"
        p.locator("#gb-out .gb-chip").first.click()                                              # an example
        p.wait_for_function("document.getElementById('hub-generation-count').value === '3'", timeout=30000)
        said()
        assert p.evaluate(KEPT) == kept and not p.errors, p.errors
    finally:
        c.close()


def test_a_one_tap_build_and_genie_do_not_change_the_kept_setup(browser, fx, monkeypatch):  # noqa: F811
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_GENIE"):
        monkeypatch.setenv(k, "1")
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        pick(p, "count", 2)
        kept = p.evaluate(KEPT)
        assert kept and kept[0]["slips"] == 4 and kept[0]["count"] == 2 and "book" not in kept[0]
        assert "Correlated" in done(p, lambda: button(p, "corr").click()) or names(p)
        assert p.locator("#hub-generation-book").input_value() == "underdog"                      # that build needs Underdog and set it itself
        assert p.evaluate(KEPT) == kept
        p.wait_for_function("!!window.GraderGenie")
        got = p.evaluate("() => GraderGenie.build({sports: ['cs2'], book: 'prizepicks', picks: 3, slips: 1}, [])")
        assert got.get("ok") is not False, got
        p.wait_for_function("!document.querySelector('#hub-generate').disabled", timeout=30000)
        assert p.locator("#hub-generation-count").input_value() == "3" and p.evaluate(KEPT) == kept
        box(p, "lol", True)                                                                      # the member's next own tick keeps that sport, and none of Genie's
        assert p.evaluate(KEPT)[0] == {**kept[0], "sports": {**kept[0]["sports"], "lol": True}}
        assert not p.errors, p.errors
    finally:
        c.close()


# ---------------------------------------------------------------------------------------------------------------- building
def calls(p):
    seen = []
    p.on("request", lambda r: seen.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
    return seen


def kind(seen, word):
    return [x for x in seen if x.split("?")[0] == word]


def cs2_only(p):
    for s in p.evaluate("[...document.querySelectorAll('#hub-generation-sports input:checked')].map(x => x.value)"):
        box(p, s, s == "cs2")


def test_a_second_build_within_ten_seconds_reads_no_board_and_still_checks_every_slip(browser, fx, monkeypatch):  # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        cs2_only(p)
        pick(p, "slips", 2)
        done(p, lambda: p.locator("#hub-generate").click())
        assert len(names(p)) == 2
        seen = calls(p)
        done(p, lambda: p.locator("#hub-generate").click())
        assert not kind(seen, "board") and len(kind(seen, "generate")) == 1 and len(kind(seen, "recheck")) == 2 and len(names(p)) == 2, seen
        p.evaluate("(d => { const real = Date.now; Date.now = () => real.call(Date) + d; const n = performance.now.bind(performance); performance.now = () => n() + d; })(11000)")
        seen.clear()
        done(p, lambda: p.locator("#hub-generate").click())
        assert kind(seen, "board"), seen                                                          # after ten seconds the board is read again
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_line_that_moved_between_two_quick_builds_is_never_shown_at_its_old_number(browser, fx, monkeypatch):  # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        cs2_only(p)
        pick(p, "slips", 2)
        done(p, lambda: p.locator("#hub-generate").click())
        assert len(names(p)) == 2
        for r in fx.rows:
            r["line"] = r["graded_line"] = r["line"] + 20
            fx.relog(r)
        fresh()
        done(p, lambda: p.locator("#hub-generate").click())
        p.wait_for_timeout(500)
        text = p.locator("#hub-generated").inner_text()
        lines = [float(x) for x in re.findall(r"(?:Over|Under) (\d+\.5)", text)]
        assert lines and min(lines) >= 50.5, lines
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("fails", [1, 2])
def test_lines_that_moved_are_built_once_more_without_a_tap(browser, fx, monkeypatch, fails):  # noqa: F811
    c, p = studio(browser, fx, monkeypatch, SMALL)
    try:
        cs2_only(p)
        pick(p, "slips", 2)
        asked, said = [], []

        def answer(r):
            asked.append(r.request.url)
            if len(asked) <= fails:
                r.fulfill(status=503, content_type="application/json", body='{"code":"lines_changed","error":"private-debug-label"}')
            else:
                said.append(p.locator("#hub-generation-status").text_content())
                r.continue_()
        p.route("**/api/upgrade/generate?*", answer)
        seen = calls(p)
        text = done(p, lambda: p.locator("#hub-generate").click())
        for _ in range(100):
            if p.locator("#hub-generate").is_enabled() and len(asked) == 2:
                break
            p.wait_for_timeout(100)
        text = p.locator("#hub-generation-status").inner_text()
        assert len(asked) == 2 and asked[0] == asked[1] and kind(seen, "board"), asked
        if fails == 1:
            assert len(names(p)) == 2 and "Lines changed" not in text, text
        else:
            assert "Lines changed during the final check" in text and not names(p), text
        assert "private-debug-label" not in text and not p.errors
        no_h_scroll(p)
    finally:
        c.close()


@pytest.mark.parametrize("width", [320, 402])
@pytest.mark.parametrize("app", [False, True], ids=["phone", "app"])
def test_the_presets_say_what_they_are_and_build_nothing(tab, site, width, app):  # noqa: F811
    p = tab(size={"width": width, "height": 778})
    light(p, {})
    builder(p, site)
    if app:
        p.evaluate("document.documentElement.setAttribute('data-pg-iphone', '')")
    seen = calls(p)
    h = p.locator(".sb-qs-h")
    assert h.inner_text() == "Quick setup" and h.is_visible()
    a, b = h.bounding_box(), p.locator(".sb-presets").bounding_box()
    assert 0 <= b["y"] - (a["y"] + a["height"]) <= 16 and h.evaluate("e => parseFloat(getComputedStyle(e).fontSize)") >= 15
    p.locator(".sb-preset").nth(1).click()
    p.wait_for_timeout(500)
    assert not kind(seen, "generate") and p.locator('.sb-preset[aria-pressed=true]').count() == 1
    no_h_scroll(p)


@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
def test_a_preset_sets_what_it_says_after_any_other(tab, site, app):  # noqa: F811
    p = tab()
    light(p, {})
    builder(p, site)
    change(p, book=app)
    read = lambda: p.evaluate("['count', 'type', 'slips'].map(k => document.getElementById('hub-generation-' + k).value)")      # noqa: E731
    power = "power" if app == "prizepicks" else "standard"
    want = {"2p": ["2", power, "4"], "3f": ["3", "flex", "4"], "4f": ["4", "flex", "4"], "6f": ["6", "flex", "2"]}
    for name in ("3f", "2p", "6f", "2p", "4f", "3f"):
        p.locator(f".sb-preset[data-preset='{name}']").click()
        p.wait_for_timeout(200)
        assert read() == want[name], name
        assert p.evaluate("[...document.querySelectorAll('.sb-preset[aria-pressed=true]')].map(b => b.dataset.preset)") == [name]


# ---------------------------------------------------------------------------------------------------------------- a phone whose clock is wrong
@pytest.mark.parametrize("starts,stays", [(8, True), (-1, False)], ids=["in-8-minutes", "a-minute-ago"])
def test_a_phone_clock_ten_minutes_ahead_takes_no_open_pick_off_the_slip(tab, site, starts, stays):  # noqa: F811
    from datetime import datetime, timedelta, timezone
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW} [data-hub=add]").first.click()
    wait_count(p, 1)
    for _ in range(60):
        leg = ((state(p).get("slip") or {}).get("legs") or [None])[0]
        if leg:
            break
        p.wait_for_timeout(100)
    at = iso(datetime.now(timezone.utc) + timedelta(minutes=starts))
    leg.update(id="nba|g9|p9|points|game|prizepicks|over|9.5", key="nba|g9|p9|points|game", sport="nba", book="prizepicks", row_id="pp:990099", event_id="g9", event_label="AAA @ BBB",
               player="Tamsin Vole", player_key="p9", team="AAA", stat="points", stat_label="Points", period="game", period_label="Full game", side="over", line=9.5, start_utc=at)
    code = p.evaluate("""async leg => { const s = await (await fetch('/api/upgrade/state')).json();
      return (await fetch('/api/upgrade/state', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({rev: s.rev, slip: {legs: [leg], types: {}}})})).status; }""", leg)
    assert code == 200
    p.add_init_script("""(() => { const Real = Date, ahead = 600000; window.Date = class extends Real { constructor(...a) { a.length ? super(...a) : super(Real.now() + ahead); } static now() { return Real.now() + ahead; } }; })()""")
    p.goto(site.url + "/#/slips?tab=slip")
    p.reload()
    p.wait_for_function("!!window.ScoutV3 && !!window.scoutNow && document.getElementById('hub-studio-section')?.hidden === false", timeout=30000)
    p.wait_for_timeout(2500)
    assert p.evaluate("Date.now() - scoutNow()") > 500000                                        # the page keeps the server's time
    assert p.locator("#hub-studio-body .u-leg").count() == (1 if stays else 0)
    assert len(state(p)["slip"]["legs"]) == (1 if stays else 0)

"""cards-1222 (owner 2026-12-22, from a phone: "everything should be ready soon as it loads"): a phone reads the cards on screen before
they are tapped. Real browser, real Handler, fixture data. GET lines (several cards in one answer) is put together here from the single
reads, in the shape of the agreed contract; without it the phone reads one card at a time."""
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlsplit

import pytest

from tests.test_ui_v3_card_layout3_browser import L3_ON, flags, ready3  # noqa: F401
from tests.test_ui_v3_player_browser import DESK, PHONE, setup
from tests.test_upgrade_browser import browser, context, env  # noqa: F401

CARD = re.compile(r"/api/upgrade/(line\?|lines\?|player-|team-odds)")
# what the member can see on every tab of the card (innerText leaves out what is not drawn), clocks aside
# (the minute an answer was read is printed too: the last few minutes read as NOW, any other time of day has to be the same)
FACE = """() => document.querySelector('#hub-detail').innerText
  .replace(/\\b\\d{1,2}:\\d\\d [AP]M\\b/g, t => [0, 1, 2, 3, 4].some(m => new Date(Date.now() - m * 60000)
    .toLocaleTimeString('en-US', {hour: 'numeric', minute: '2-digit'}).replace(/\\s/g, ' ') === t.replace(/\\s/g, ' ')) ? 'NOW' : t)
  .replace(/\\b(just now|\\d+ ?(s|sec|min|m|h)( ago)?)\\b/g, 'T').replace(/\\s+/g, ' ')"""


# every moment the open card says it is still loading (the "no results on file" sentences share a class with it, so by its words; the
# chart's held place alone is the slow phone's first step, which has its own test below)
LOADS = """() => { window.loads = []; new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => {
  if (n.nodeType === 1 && /Loading this player/.test(n.textContent))
    loads.push(n.className); }))).observe(document.querySelector('#hub-detail'), {childList: true, subtree: true}); }"""


class Calls(list):
    def of(self, word):
        return [u for u in self if word in u]


def batch(c, state):
    """GET lines from the single reads (no card documents of its own)"""
    def answer(route):
        state["asks"] += 1
        if state.get("status"):
            return route.fulfill(status=state["status"], json={"error": "busy"})
        items = parse_qs(urlsplit(route.request.url).query)["items"][0].split(",")
        out = {"cards": {}, "research": {}, "maps": {}, "series": {}, "busy": False, "not_ready": []}
        base = route.request.url.split("/lines?")[0]
        def get(path):
            r = c.request.get(f"{base}/{path}")
            return r.json() if r.ok else None
        for it in items:
            if it in state["making"]:
                state["making"].discard(it)
                out["not_ready"].append(it)
                continue
            sp, bk, rid = (quote(unquote(x), safe="") for x in it.split(":"))
            card = get(f"line?sport={sp}&book={bk}&id={rid}")
            if not card or not card.get("record"):
                continue
            out["cards"][it] = state["change"](card) if state.get("change") else card
            rs = get(f"player-research?sport={sp}&book={bk}&id={rid}&rev={quote(card['record']['offer']['revision'], safe='')}")
            if rs:
                out["research"][it] = rs
            if sp == "cs2" and bk in ("prizepicks", "underdog"):
                maps = get(f"player-maps?book={bk}&id={rid}")
                if maps:
                    out["maps"][it] = maps
                    if maps.get("tmh") == 1:
                        series = get(f"player-series?book={bk}&id={rid}")
                        if series:
                            out["series"][it] = series
        state["asked"] += items
        route.fulfill(json=out)
    c.route("**/api/upgrade/lines?*", answer)


def phone(browser, env, monkeypatch, size=PHONE, lines=True, path="/#all-sports", **state):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    # These slates have no winner markets. A missing route returns a 503
    # and starts the separate team-price recovery test during a ready tap.
    other = env.sports.route

    def slate(path, q):
        if path == "/api/sports/game-books" and q.get("league") in ("nba", "nfl"):
            return {"league": q["league"], "observed_at": datetime.now(timezone.utc).isoformat(), "events": []}
        return other(path, q)

    monkeypatch.setattr(env.sports, "route", slate)
    c = context(browser, env, size)
    st = {"asks": 0, "asked": [], "making": set(), **state}
    if lines:
        batch(c, st)
    p = c.new_page()
    p.errs, p.calls, p.posts, p.st = [], Calls(), [], st
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.on("request", lambda r: p.calls.append(r.url) if CARD.search(r.url) else None)
    p.on("request", lambda r: p.posts.append(r.url) if r.method != "GET" else None)
    p.goto(env.url + path)
    p.evaluate(L3_ON)
    p.evaluate("localStorage.setItem('scout-theme', 'dark')")
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def sport(p, name):
    p.locator(f"#hub-sports [data-id={name}]").click()
    p.wait_for_function("s => { const r = [...document.querySelectorAll('#hub-rows tr[data-record]')]; return r.length && r.every(x => x.dataset.record.startsWith(s)); }", arg=name)


def settle(p, quiet=1300):
    """until no card request has left for a while"""
    n, last = 0, -1
    for _ in range(60):
        p.wait_for_timeout(250)
        n = n + 250 if len(p.calls) == last else 0
        last = len(p.calls)
        if n >= quiet and last:
            return
    assert False, p.calls


def on_screen(p):
    return p.evaluate("""() => [...document.querySelectorAll('#hub-rows tr[data-record]')].filter(tr => { const b = tr.getBoundingClientRect();
      return b.height && b.bottom > 0 && b.top < innerHeight; }).map(tr => tr.dataset.record)""")


def tap(p, rid):
    p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
    ready3(p)
    p.wait_for_timeout(500)


def faces(p):
    """the card's text, tab by tab"""
    out = {}
    for t in p.evaluate("[...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b => b.dataset.v3pTab)"):
        p.evaluate("t => document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`).click()", t)
        p.wait_for_timeout(500)
        out[t] = p.evaluate(FACE)
    return out


def switched_off(c, env):  # noqa: F811
    """a page of the same member with the feature off, as the server's SCOUT_CARDS_READY=0 sends it"""
    q = c.new_page()
    def me(route):
        d = route.fetch().json()
        d.setdefault("features", {})["cards_ready"] = False
        route.fulfill(json=d)
    q.route("**/api/upgrade/me", me)
    q.goto(env.url + "/#all-sports")
    q.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    q.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return q


def item(rid):
    return ":".join(quote(x, safe="") for x in rid.split("|", 2))


@pytest.mark.parametrize("name", ["cs2", "nba", "nfl", "lol"])
def test_a_tap_after_the_board_settles_reads_nothing_and_shows_the_same_card(browser, env, monkeypatch, name):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    try:
        sport(p, name)
        settle(p)
        rid = on_screen(p)[0]
        assert item(rid) in p.st["asked"]
        assert not p.calls.of("/line?"), p.calls        # the one shared answer, no single reads beside it
        p.calls.clear()
        p.evaluate(LOADS)
        sent = []
        p.on("request", lambda r: sent.append((r.resource_type, r.url)))
        tap(p, rid)
        assert p.calls == [] and p.evaluate("loads") == []
        assert not [u for kind, u in sent if kind in ("image", "font", "script", "stylesheet")], sent
        assert p.locator("#hub-detail").get_attribute("data-id") == rid
        assert p.locator("#hub-detail .v3p-tabs3").count() == 1
        assert p.locator("#hub-detail .v3s-scroll").count() == (1 if name in ("cs2", "nba") else 0)     # the NFL / LoL rows here have no past results
        early = faces(p)
        assert len(early) >= 2
        # the same card opened the way it always was
        q = switched_off(c, env)
        sport(q, name)
        asks = p.st["asks"]
        q.wait_for_timeout(1200)
        assert p.st["asks"] == asks                      # the switch turns early loading off
        tap(q, rid)
        q.wait_for_timeout(700)
        plain = faces(q)
        for tab in plain:
            at = next((i for i, (a, b) in enumerate(zip(plain[tab], early[tab])) if a != b), min(len(plain[tab]), len(early[tab])))
            assert plain[tab] == early[tab], (tab, plain[tab][max(0, at - 80):at + 120], early[tab][max(0, at - 80):at + 120])
        assert set(plain) == set(early)
        assert not p.errs, p.errs
    finally:
        c.close()


def test_without_the_batch_route_the_cards_on_screen_are_read_one_at_a_time(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch, lines=False)
    c.route("**/api/upgrade/lines?*", lambda r: r.fulfill(status=404, json={"error": "not found"}))
    live, most = set(), [0]
    p.on("request", lambda r: (live.add(r), most.__setitem__(0, max(most[0], len(live)))) if "/line?" in r.url else None)
    for ev in ("requestfinished", "requestfailed"):
        p.on(ev, lambda r: live.discard(r))
    try:
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        sport(p, "nba")
        settle(p)
        assert most[0] == 1
        rid = on_screen(p)[0]
        assert len([u for u in p.calls.of("/line?") if rid.split("|")[2] in unquote(u)]) == 1
        p.calls.clear()
        tap(p, rid)
        assert p.calls == []
        assert not p.errs, p.errs
    finally:
        c.close()


def test_a_card_that_does_not_match_its_row_is_dropped_and_read_again(browser, env, monkeypatch):  # noqa: F811
    def change(card):
        card = json.loads(json.dumps(card))
        card["record"]["scout"]["units"] = (card["record"]["scout"].get("units") or 0) + 3
        return card
    c, p = phone(browser, env, monkeypatch, change=change)
    try:
        sport(p, "nba")
        settle(p)
        rid = on_screen(p)[0]
        assert item(rid) in p.st["asked"]
        p.calls.clear()
        tap(p, rid)
        assert len(p.calls.of("/line?")) == 1, p.calls
    finally:
        c.close()


def test_a_row_that_changed_since_drops_its_early_copy(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    try:
        sport(p, "nba")
        settle(p)
        rid = on_screen(p)[0]
        def moved(route):
            d = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}).json()
            for r in d.get("records") or []:
                if f"{r['sport']}|{r['offer']['platform']}|{r['offer']['offer_id']}" == rid:
                    r["scout"]["units"] = (r["scout"].get("units") or 0) + 3
            route.fulfill(json=d)
        c.route(re.compile(r"/api/upgrade/board\?.*sport=nba"), moved)
        p.st["status"] = 503                             # and nothing new is made ahead: the tap itself has to notice
        with p.expect_response(re.compile(r"/api/upgrade/board\?.*sport=nba"), timeout=15000):
            p.evaluate("document.querySelector('[data-hub=refresh]').click()")
        p.wait_for_timeout(1500)
        p.calls.clear()
        tap(p, rid)
        assert len(p.calls.of("/line?")) == 1, p.calls
    finally:
        c.close()


def test_scrolling_pauses_loading_and_an_open_card_too(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    keep = """() => { window.__t = setInterval(() => document.querySelector('#hub-center').dispatchEvent(new Event('scroll')), 60); }"""
    try:
        p.evaluate(keep)
        sport(p, "nba")
        p.wait_for_timeout(300)
        n = p.st["asks"]
        p.wait_for_timeout(2500)
        assert p.st["asks"] == n
        p.evaluate("clearInterval(__t)")
        settle(p)
        assert p.st["asks"] > n and item(on_screen(p)[0]) in p.st["asked"]
        p.evaluate(keep)
        sport(p, "nfl")
        rid = p.evaluate("document.querySelector('#hub-rows tr[data-record]').dataset.record")
        tap(p, rid)
        p.evaluate("clearInterval(__t)")
        n = p.st["asks"]
        p.wait_for_timeout(2000)
        assert p.st["asks"] == n                         # the card covers the board: nothing is read ahead behind it
        assert not p.errs, p.errs
    finally:
        c.close()


def test_busy_stops_and_a_card_still_being_made_is_asked_for_again(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch, status=503)
    try:
        sport(p, "nba")
        settle(p, 3000)
        assert p.st["asks"] == 1 and not p.calls.of("/line?")
        p.st["status"] = None
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        sport(p, "nfl")
        settle(p)
        rid = on_screen(p)[0]
        assert p.st["asked"].count(item(rid)) == 1
        p.reload()
        p.st["making"].add(item(rid))
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        sport(p, "nfl")
        settle(p, 3500)
        p.calls.clear()
        tap(p, rid)
        assert p.calls == [], p.calls
    finally:
        c.close()


def test_an_early_load_is_no_open_no_view_and_no_pick(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    try:
        sport(p, "nba")
        p.wait_for_timeout(100)
        before = p.evaluate("[JSON.stringify(localStorage), location.href, history.length]")
        p.posts.clear()
        settle(p)
        assert p.st["asks"] and p.posts == []            # only reads left the phone
        assert p.evaluate("[JSON.stringify(localStorage), location.href, history.length]") == before
        assert p.evaluate("document.querySelector('#hub-card').hidden && !document.querySelector('#u-hub').classList.contains('h-card-open')")
        assert p.evaluate("!document.querySelector('#hub-rows .is-expanded') && !document.querySelector('#hub-detail').childElementCount")
    finally:
        c.close()


def test_data_saver_and_a_desktop_read_nothing_ahead(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch, size=DESK)
    try:
        sport(p, "nba")
        p.mouse.move(2, 2)
        p.wait_for_timeout(2000)
        assert p.st["asks"] == 0
        p.set_viewport_size(PHONE)
        p.add_init_script("Object.defineProperty(navigator, 'connection', {value: {saveData: true, effectiveType: '4g'}})")
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        sport(p, "nba")
        p.wait_for_timeout(2000)
        assert p.st["asks"] == 0
    finally:
        c.close()


def test_a_tap_on_an_unchecked_copy_that_differs_from_its_row_reads_the_card(browser, env, monkeypatch):  # noqa: F811
    """the member taps while the shared answer is still on its way: what it brings has not been compared with the row yet"""
    def change(card):
        card = json.loads(json.dumps(card))
        card["record"]["scout"]["units"] = (card["record"]["scout"].get("units") or 0) + 3
        return card
    c, p = phone(browser, env, monkeypatch, change=change)
    hold = []
    def later(route):                                    # answered by hand, after the tap
        if route.request.url.split("items=")[1].startswith("nba"):
            hold.append(route)
        else:
            route.fallback()
    c.route("**/api/upgrade/lines?*", later)
    try:
        sport(p, "nba")
        for _ in range(40):
            if hold:
                break
            p.wait_for_timeout(100)
        rid = on_screen(p)[0]
        assert hold
        p.calls.clear()
        p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
        hold[0].fallback()
        ready3(p)
        p.wait_for_timeout(500)
        assert len(p.calls.of("/line?")) == 1, p.calls
        units = p.evaluate("id => window.ScoutV3 && document.querySelector('#hub-detail').dataset.id === id && document.querySelector('#hub-detail').innerText", rid)
        assert units and not p.errs, p.errs
    finally:
        c.close()


def test_the_off_switch_puts_every_card_back_as_it_was(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    try:
        q = switched_off(c, env)
        asks, seen = p.st["asks"], Calls()
        p.close()
        asks = p.st["asks"]
        q.on("request", lambda r: seen.append(r.url) if CARD.search(r.url) else None)
        sport(q, "nba")
        q.wait_for_timeout(2500)
        assert p.st["asks"] == asks and not seen.of("/line") and q.evaluate("window.scoutCardsReady") is False
        rid = on_screen(q)[0]
        tap(q, rid)
        assert len(seen.of("/line?")) == 1 and len(seen.of("/player-research?")) == 1, seen
    finally:
        c.close()


def test_a_slow_phone_shows_the_player_and_the_pick_first_and_nothing_above_them_moves(browser, env, monkeypatch):  # noqa: F811
    c, p = phone(browser, env, monkeypatch)
    try:
        sport(p, "nba")
        settle(p)
        rid = on_screen(p)[0]
        p.evaluate("""() => { window.steps = []; const look = () => { const d = document.querySelector('#hub-detail'), at = s => { const e = d.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top) : null; };
          if (d.querySelector('.h-card-head')) steps.push({loading: !!d.querySelector('.v3p-c2.is-loading'), tabs: !!d.querySelector('.v3p-tabs3'), head: at('.h-card-head'), lead: at('.v3p-lead'), pick: at('#hub-decision')});
          requestAnimationFrame(look); }; requestAnimationFrame(look); }""")
        cdp = c.new_cdp_session(p)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 20})
        p.calls.clear()
        p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
        p.wait_for_selector("#hub-detail .v3p-tabs3", timeout=30000)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
        p.wait_for_timeout(500)
        steps = p.evaluate("steps")
        first = steps[0]
        assert first["loading"] and not first["tabs"] and first["lead"] is not None and first["pick"] is not None, steps[:3]
        assert steps[-1]["tabs"] and not steps[-1]["loading"]
        assert [steps[-1][k] for k in ("head", "lead", "pick")] == [first[k] for k in ("head", "lead", "pick")], [(s["head"], s["lead"], s["pick"]) for s in (first, steps[-1])]
        assert p.calls == [] and not p.errs, (p.calls, p.errs)
    finally:
        c.close()


def test_a_research_read_that_fails_is_not_sent_twice(browser, env, monkeypatch):  # noqa: F811
    """the tap sends the research beside the card's own read; when the server is busy the card says so after that one request"""
    c, p = phone(browser, env, monkeypatch, status=503)
    c.route("**/api/upgrade/player-research?*", lambda r: r.fulfill(status=503, json={"error": "busy"}))
    try:
        sport(p, "nba")
        settle(p)
        rid = on_screen(p)[0]
        p.calls.clear()
        tap(p, rid)
        p.wait_for_selector('#hub-detail [data-split-action="retry"]')
        assert len(p.calls.of("/line?")) == 1 and len(p.calls.of("/player-research?")) == 1, p.calls
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("name", ["nba", "cs2"])
def test_a_held_answer_does_not_move_the_page_clock(browser, env, monkeypatch, name):  # noqa: F811
    """prices run out by the server's clock, which the page takes from each answer: an answer used ten seconds later must not set it back"""
    c, p = phone(browser, env, monkeypatch)
    try:
        sport(p, name)
        settle(p)
        rid = on_screen(p)[0]
        p.wait_for_timeout(10000)
        p.calls.clear()
        p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
        ready3(p)
        off = p.evaluate("document.querySelector('#hub-detail > .h-card-head').__v3Card.now() - Date.now()")
        assert p.calls == [] and -2100 < off <= 0, (off, p.calls)      # the Date header has whole seconds
    finally:
        c.close()


@pytest.mark.parametrize("name", ["cs2", "nba", "nfl", "lol"])
def test_the_page_and_the_servers_own_batch_route_agree(browser, env, monkeypatch, name):  # noqa: F811
    """no answer is put together here: card_ready.py makes the copies and GET lines sends them"""
    import card_ready
    import player_research_cs2
    if name == "cs2":                                    # the fixture has no HLTV database: a pair of teams with form
        monkeypatch.setattr(player_research_cs2, "enrich", lambda srv, rec, doc, result, now: result.update(matchup={"form": []}))
    c, p = phone(browser, env, monkeypatch, lines=False)
    try:
        sport(p, name)
        settle(p, 4000)                                  # "not ready" is asked for again after 2.5 s
        rid = on_screen(p)[0]
        assert [u for u in p.calls.of("/lines?") if rid.split("|")[2] in unquote(unquote(u))], p.calls
        assert not p.calls.of("/line?") and card_ready.STATS["served"], (p.calls, card_ready.STATS)
        p.calls.clear()
        tap(p, rid)
        assert p.calls == [], p.calls
        assert p.locator("#hub-detail").get_attribute("data-id") == rid and not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("name", ["nba", "cs2"])
def test_every_books_lines_are_on_the_card_as_it_opens(browser, env, monkeypatch, name):  # noqa: F811
    """the Lines block came with the early copy: no read of its own after the tap, no "Reading every book" first, the same block as ever"""
    c, p = phone(browser, env, monkeypatch, lines=False)
    try:
        sport(p, name)
        settle(p, 4000)
        rid = on_screen(p)[0]
        sent = []
        p.on("request", lambda r: sent.append(r.url) if "/card-lines" in r.url else None)
        p.evaluate("""() => { window.waits = 0; new MutationObserver(() => { if (document.querySelector('#hub-detail .bl-wait')) window.waits++; })
          .observe(document.querySelector('#hub-detail'), {childList: true, subtree: true}); }""")
        tap(p, rid)
        early = p.locator("#hub-detail .v3p-lines").inner_text()
        assert sent == [] and p.evaluate("waits") == 0 and "Lines" in early, (sent, early)
        q = switched_off(c, env)
        q.on("pageerror", lambda e: p.errs.append(str(e)))
        sport(q, name)
        q.on("request", lambda r: sent.append(r.url) if "/card-lines" in r.url else None)
        tap(q, rid)
        q.wait_for_selector("#hub-detail .v3p-lines .bl-row:not(.bl-wait)")
        clock = lambda t: re.sub(r"\b(Just now|\d+ (min|h) ago)", "T", t)
        assert len(sent) == 1 and clock(q.locator("#hub-detail .v3p-lines").inner_text()) == clock(early)
        assert not p.errs, p.errs
    finally:
        c.close()


def test_early_lines_from_an_older_index_are_shown_at_once_and_swap_for_the_newest_by_themselves(browser, env, monkeypatch):  # noqa: F811
    """ready-1223: the kept index was a few minutes old when the early copy was made ("again"): one read with the open card, not a loop"""
    c, p = phone(browser, env, monkeypatch, lines=False)
    asks = []

    def early(route):
        d = route.fetch().json()
        for b in (d.get("books") or {}).values():
            b["again"] = 2
            for x in b["lines"]:
                x["line"] = 77.5
        route.fulfill(json=d)

    def own(route):
        asks.append(1)
        d = route.fetch().json()
        d.pop("again", None)
        for x in d["lines"]:
            x["line"] = 88.5
        route.fulfill(json=d)
    c.route("**/api/upgrade/lines?*", early)
    c.route("**/api/upgrade/card-lines?*", own)
    try:
        sport(p, "nba")
        settle(p, 4000)
        p.evaluate("""() => { window.waits = 0; new MutationObserver(() => { if (document.querySelector('#hub-detail .bl-wait')) window.waits++; })
          .observe(document.querySelector('#hub-detail'), {childList: true, subtree: true}); }""")
        tap(p, on_screen(p)[0])
        box = p.locator("#hub-detail .v3p-lines")
        box.locator(".bl-row", has_text="88.5").first.wait_for(timeout=8000)
        p.wait_for_timeout(3000)
        assert len(asks) == 1 and p.evaluate("waits") == 0 and "77.5" not in box.inner_text()
        assert not p.errs, p.errs
    finally:
        c.close()


def test_team_prices_that_come_from_polymarket_wait_for_an_open_card(browser, env, monkeypatch):  # noqa: F811
    """team_odds.py: those sports are read "only while somebody has a card of that sport open" """
    import team_odds
    c, p = phone(browser, env, monkeypatch)
    try:
        settle(p)
        p.calls.clear()
        for name in team_odds.SPORTS:
            p.evaluate("s => ScoutV3.cards.odds(s)", name)
        p.wait_for_timeout(500)
        asked = {u.split("sport=")[1] for u in p.calls.of("team-odds?")}
        assert not asked & set(team_odds.POLY), asked
        assert "tennis" in asked, asked
    finally:
        c.close()

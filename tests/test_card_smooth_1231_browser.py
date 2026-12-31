"""smooth-1231: on a phone the open card lies over the whole board. A board nobody can see is not rebuilt with every read, price that ran
out, saved pick or tap on another prop: it is owed, and painted once, when the member rests or as the card closes. Counts, never times.
Made-up players and games; the page's clock stands still and is moved by the tests."""
import re
import time
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

import pytest

import server
from tests.test_app_native_1223_browser import env, phone  # noqa: F401
from tests.test_board_first_1222 import board_of
from tests.test_contract_expiry_1229_browser import tick
from tests.test_grade_donor_clock_1228_browser import sample
from tests.test_grade_every_1223 import NOW
from tests.test_launch_feel_browser import engines  # noqa: F401

GAMES, PLAYERS = 6, 60                                       # players a game
STATS = ("points", "rebounds", "assists", "steals", "blocks", "threes", "turnovers")
ROWS = "[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(n => n.dataset.record)"
PLACE = f"({{rows: {ROWS}, top: document.querySelector('#hub-center').scrollTop, focus: document.activeElement.closest('tr')?.dataset.record || null, html: document.querySelector('#hub-count').textContent}})"
SPY = """
  window.paints = 0;                                         /* every paint of the board ends with writing its filters down */
  const set = Storage.prototype.setItem;
  Storage.prototype.setItem = function (k, v) { if (String(k).startsWith('scout-board-state:')) window.paints++; return set.call(this, k, v); };
  window.scans = 0;                                          /* the whole board read from its start for one line */
  const find = Array.prototype.find;
  Array.prototype.find = function (...a) { if (this.length > 1000) window.scans++; return find.apply(this, a); };
  window.finger = () => { window.fingers = setInterval(() => document.dispatchEvent(new Event('pointerdown')), 200); };
  window.firstFrame = () => new MutationObserver((l, o) => { if (document.querySelector('#hub-card').hidden) { o.disconnect(); requestAnimationFrame(() => { window.seen = %s; }); } })
    .observe(document.querySelector('#hub-card'), {attributes: true, attributeFilter: ['hidden']});
""" % ROWS


def lines():
    out = []
    for g in range(GAMES):
        for n in range(PLAYERS):
            for k, stat in enumerate(STATS):
                i = len(out)
                r = sample(i, "underdog", round(.75 - i * .0001, 4), 7200)
                r["event"].update(id=f"nba:espn:{800 + g}", teams=[f"H{g}", f"A{g}"], label=f"A{g} at H{g}")
                r["player"].update(id=f"nba:player:espn:{g}{n:03}", key=f"made{g}x{n}", name=f"Made Up {chr(65 + g)}{n}", team=f"H{g}", opponent=f"A{g}")
                r["market"].update(stat=stat, stat_label=stat.title())
                r["offer"].update(offer_id=f"made-{i}", line=4.5 + k)
                r["key"] = f"nba.made.{i}"
                out.append(r)
    return out


@pytest.fixture
def webkit(engines):  # noqa: F811
    return engines("webkit")


@pytest.fixture
def big(phone, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, timestamp=None: "")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    book = {"rows": lines()}

    def serve(p):
        p.add_init_script("let now = %d; Date.now = () => now; window.afterDeadline = at => { now += at - window.scoutNow(); document.dispatchEvent(new Event('visibilitychange')); };"
                          % ((NOW + 10) * 1000) + SPY)

        def route(call):
            url = urlsplit(call.request.url)
            q = parse_qs(url.query)
            sport = q.get("sport", ["cs2"])[0]
            if url.hostname not in ("127.0.0.1", "localhost"):
                return call.abort()
            if url.path == "/api/upgrade/me":
                res = call.fetch()
                me = res.json()
                me["sports"] = {"nba": True}
                return call.fulfill(response=res, json=me)
            if url.path in ("/api/upgrade/board-first", "/api/upgrade/lines"):
                return call.fulfill(status=404, json={})
            if url.path == "/api/upgrade/board":
                return call.fulfill(content_type="application/json", body=board_of(book["rows"] if sport == "nba" else [], sport=sport))
            if url.path == "/api/upgrade/line":
                r = next((r for r in book["rows"] if [r["offer"]["offer_id"]] == q.get("id")), None)
                return call.fulfill(json=dict(record=r, forecast=deepcopy(r["scout"]), books=[], history=dict(series=[], scope="full_game"))) if r else call.fulfill(status=404, json={})
            if url.path.startswith("/img/"):
                return call.fulfill(json={"p": {}, "n": {}, "tn": {}})
            return call.fallback()
        p.route("**/*", route)

    def start(w=402, path="/#/board?sport=nba"):
        p = phone(path, w=w, h=860 if w > 1100 else 778, setup=serve)
        p.wait_for_timeout(2500)
        p.book = book
        return p
    return start


def open_row(p, n=0):
    row = p.locator("#hub-rows>tr[data-record]").nth(n)
    rid = row.get_attribute("data-record")
    row.evaluate("n => n.scrollIntoView({block: 'center'})")
    p.wait_for_timeout(300)
    row.evaluate("n => (n.querySelector('.h-player') || n).click()")
    p.wait_for_selector("#hub-decision")
    p.wait_for_timeout(900)
    return rid


def read_again(p):
    with p.expect_response(re.compile(r"/api/upgrade/board[?]")):
        p.evaluate("document.querySelector('[data-hub=refresh]').click()")
    p.wait_for_timeout(700)


def back(p):
    p.evaluate("firstFrame()")
    p.go_back()
    p.wait_for_function("window.seen")
    return p.evaluate("window.seen")


def test_another_prop_never_paints_the_board_and_back_is_the_same_place(big):
    p = big()
    p.locator("#hub-rows>tr[data-record]").nth(12).evaluate("n => n.scrollIntoView({block: 'center'})")
    p.wait_for_timeout(400)
    was = p.evaluate(PLACE)
    assert len(was["rows"]) >= 20 and was["top"] > 500, was
    before = p.evaluate("paints")
    rid = open_row(p, 12)
    first = p.locator("#hub-decision").inner_text()
    for _ in range(3):
        p.evaluate("(() => { const q = [...document.querySelectorAll('#hub-detail [data-hub=player-market]')], i = q.findIndex(b => b.getAttribute('aria-pressed') === 'true'); q[(i + 1) % q.length].click(); })()")
        p.wait_for_timeout(700)
    assert p.locator("#hub-decision").inner_text() != first
    p.wait_for_timeout(2000)                                                       # nothing is owed either: nothing on the board changed
    assert p.evaluate("paints") == before
    assert back(p) == was["rows"]
    p.wait_for_timeout(500)
    now = p.evaluate(PLACE)
    assert now == {**was, "focus": now["focus"]} and p.evaluate("paints") == before
    assert now["focus"] in (rid, None) and not p.locator("#hub-rows>tr.is-expanded").count()
    assert not p.errors, p.errors


def test_a_read_under_the_card_is_painted_once_as_it_closes(big):
    p = big()
    rows = p.evaluate(ROWS)
    open_row(p, 2)
    p.evaluate("finger()")                                                         # the member keeps reading the card
    top, before = p.evaluate("document.querySelector('#hub-center').scrollTop"), p.evaluate("paints")
    gone = rows[7].split("|")[2]
    p.book["rows"] = [r for r in p.book["rows"] if r["offer"]["offer_id"] != gone]
    read_again(p)
    read_again(p)
    assert p.evaluate("paints") == before and p.evaluate(ROWS) == rows              # two reads: the covered board was left alone
    seen = back(p)
    assert rows[7] not in seen and seen[:7] == rows[:7]                             # the first frame of the board is the new board
    assert p.evaluate("paints") == before + 1
    p.wait_for_timeout(2500)
    assert p.evaluate(ROWS) == seen and p.evaluate("paints") == before + 1
    assert abs(p.evaluate("document.querySelector('#hub-center').scrollTop") - top) <= 1
    assert not p.errors, p.errors


def test_add_on_the_card_is_said_at_once_with_the_board_only_owed(big):
    """the card's own line, Add and stake used to be written with the board: they are in sight, so they never wait for it"""
    p = big()
    rows = p.evaluate(ROWS)
    rid = open_row(p, 2)
    p.evaluate("finger()")
    before = p.evaluate("paints")
    said = p.evaluate("(() => { const b = document.querySelector('#hub-decision [data-hub=detail-add]'), was = b.innerText; b.click(); return [was, document.querySelector('#hub-decision [data-hub=detail-add]').innerText]; })()")
    assert "Add" in said[0] and "On slip" in said[1], said                         # in the tap itself, no wait
    undone = p.evaluate("(() => { document.querySelector('#u-toast .u-toast-undo').click(); const b = document.querySelector('#hub-decision [data-hub=detail-add]'), t = b.innerText; b.click(); return t; })()")
    assert undone.startswith("Add"), undone                                        # and Undo is a change too: the same picks as the board last drew, not as the card says
    assert p.evaluate("paints") == before
    assert back(p) == rows and p.evaluate("paints") == before + 1
    row = p.locator(f'#hub-rows>tr[data-record="{rid}"]')
    assert "On slip" in (row.inner_text() + (row.locator("[data-hub=add]").first.get_attribute("aria-label") or ""))
    assert not p.errors, p.errors


def test_the_row_he_left_stands_where_it_stood_when_lines_above_it_are_gone(big):
    p = big()
    rows = p.evaluate(ROWS)
    rid = open_row(p, 14)
    spot = f"Math.round(document.querySelector('#hub-rows>tr[data-record=\"{rid}\"]').getBoundingClientRect().top)"
    p.evaluate("finger()")
    was, before = p.evaluate(spot), p.evaluate("paints")
    gone = {rows[i].split("|")[2] for i in (3, 5)}
    p.book["rows"] = [r for r in p.book["rows"] if r["offer"]["offer_id"] not in gone]
    read_again(p)
    assert p.evaluate("paints") == before
    # the card slides away in the app: the board under it is the new one from the first step on, in the tap itself
    got = p.evaluate("(() => { document.querySelector('#hub-detail [data-hub=card-close]').click(); return " + ROWS + "; })()")
    assert rows[3] not in got and rows[5] not in got and rid in got
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_timeout(700)
    assert abs(p.evaluate(spot) - was) <= 1 and p.evaluate("paints") == before + 1
    assert not p.errors, p.errors


def test_a_resting_member_has_the_board_ready_before_back(big):
    p = big()
    rows = p.evaluate(ROWS)
    open_row(p, 2)
    before = p.evaluate("paints")
    p.book["rows"] = [r for r in p.book["rows"] if r["offer"]["offer_id"] != rows[7].split("|")[2]]
    read_again(p)
    p.wait_for_function(f"paints === {before + 1}", timeout=8000)
    assert p.locator("#hub-decision").is_visible() and rows[7] not in p.evaluate(ROWS)
    back(p)
    p.wait_for_timeout(500)
    assert p.evaluate("paints") == before + 1 and not p.errors, p.errors


def test_the_open_line_still_leaves_on_its_second(big):
    """a board price that runs out first wakes the same clock: with the board only owed, the open line's own time must still be known"""
    p = big()
    rows = p.evaluate(ROWS)
    by = {r["offer"]["offer_id"]: r for r in p.book["rows"]}
    stamp = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + s))
    by[rows[2].split("|")[2]]["offer"]["expires_at"] = stamp(900)
    by[rows[5].split("|")[2]]["offer"]["expires_at"] = stamp(400)
    read_again(p)
    assert open_row(p, 2) == rows[2]
    p.evaluate("finger()")
    p.evaluate("document.querySelector('#hub-detail').scrollTo(0, 9e3)")            # the card's own Add is out of sight: the bar is up
    p.wait_for_timeout(600)
    before = p.evaluate("(scans = 0, paints)")
    tick(p, 400)
    p.wait_for_timeout(300)
    assert p.evaluate("scans") < 60                                                 # it was one for each of the page's lines, seven a player, twice: a freeze of seconds
    assert p.locator("#hub-decision").count() == 1 and p.evaluate("paints") == before
    now = p.evaluate(ROWS)                                                          # the other line left the board under the card at its own second, without a rebuild
    assert rows[5] not in now and now == [x for x in rows if x != rows[5]]
    tick(p, 899.9)
    assert not p.evaluate("document.querySelector('#hub-card').hidden")
    tick(p, 900)
    p.wait_for_function("document.querySelector('#hub-card').hidden", timeout=4000)
    now = p.evaluate(ROWS)
    assert rows[2] not in now and rows[5] not in now and rows[3] in now
    assert "This line has expired" in p.locator("#u-toast").inner_text()
    assert not p.evaluate("document.documentElement.classList.contains('v3p-dock-up')")      # the message stands where the board has it, not above a bar that is gone
    assert not p.errors, p.errors


def test_only_a_card_opened_from_the_board_lays_out_its_lower_part_a_frame_later(big):
    """the open card drawn anew keeps its length: with its lower part away for a frame the phone moved a scrolled member up"""
    p = big()
    p.evaluate("window.late = 0; new MutationObserver(l => l.forEach(m => { if (m.target.hasAttribute('data-v3late')) window.late++; })).observe(document.querySelector('#hub-detail'), {attributes: true, attributeFilter: ['data-v3late']})")
    open_row(p, 2)
    assert p.evaluate("late") == 1 and not p.locator("#hub-detail[data-v3late]").count()
    assert p.locator("#hub-detail > .v3p-top2").is_visible()
    p.evaluate("document.querySelector('#hub-detail').scrollTo(0, 500)")
    p.wait_for_timeout(300)
    top = p.evaluate("document.querySelector('#hub-detail').scrollTop")
    assert top > 200, top
    p.evaluate("(() => { document.querySelector('#hub-detail').__card = 'someone else'; })()")      # the hub writes the whole card again
    read_again(p)
    p.evaluate("document.querySelector('#hub-decision [data-hub=history-side][aria-pressed=true]')?.click()")
    p.wait_for_timeout(600)
    assert p.evaluate("late") == 1 and abs(p.evaluate("document.querySelector('#hub-detail').scrollTop") - top) <= 2
    assert not p.errors, p.errors


def test_a_read_under_the_card_brings_its_own_deadlines(big):
    """the clock has to know the times that came with a board nobody has painted yet: a row's, and the open line's"""
    p = big()
    rows = p.evaluate(ROWS)
    open_row(p, 2)
    p.evaluate("finger()")
    before = p.evaluate("paints")
    by = {r["offer"]["offer_id"]: r for r in p.book["rows"]}
    for i, s in ((2, 300), (6, 200)):
        by[rows[i].split("|")[2]]["offer"]["expires_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + s))
    read_again(p)
    tick(p, 199.9)
    assert rows[6] in p.evaluate(ROWS)
    tick(p, 200)
    p.wait_for_timeout(200)
    assert rows[6] not in p.evaluate(ROWS) and p.evaluate("paints") == before
    assert not p.evaluate("document.querySelector('#hub-card').hidden")
    tick(p, 300)
    p.wait_for_function("document.querySelector('#hub-card').hidden", timeout=4000)
    assert rows[2] not in p.evaluate(ROWS) and not p.errors, p.errors


@pytest.mark.parametrize("w", [402, 1360])
def test_the_card_takes_the_focus_when_its_row_is_drawn_again_meanwhile(big, w):
    """a read that lands between the press and the next frame redraws the row: the focus came back to the row's new button and stayed there"""
    p = big(w)
    got = p.evaluate("""async () => {
      const b=document.querySelectorAll('#hub-rows>tr[data-record] .h-player')[1]; b.focus(); b.click();
      document.querySelector('#hub-side').dispatchEvent(new Event('change'));
      const drawn=!b.isConnected; await new Promise(r=>setTimeout(r,900));
      const a=document.activeElement; return [drawn, a.id||a.className, !document.querySelector('#hub-card').hidden]; }""")
    assert got[1:] == ["hub-card-title", True] and (got[0] or w == 402), got


def test_the_desktop_board_beside_the_card_is_painted_at_once(big):
    p = big(1360)
    rows = p.evaluate(ROWS)
    open_row(p, 2)
    p.evaluate("finger()")
    before = p.evaluate("paints")
    p.book["rows"] = [r for r in p.book["rows"] if r["offer"]["offer_id"] != rows[7].split("|")[2]]
    read_again(p)
    assert p.evaluate("paints") > before and rows[7] not in p.evaluate(ROWS)
    assert p.locator("#hub-decision").is_visible() and not p.errors, p.errors


BACK = "#hub-detail [data-hub=card-close]"
SPOT = "(s => { const r = [...document.querySelectorAll(s)].find(n => n.getClientRects().length).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })"


@pytest.mark.parametrize("w", [402, 1360])
def test_a_shared_link_leaves_the_board_on_the_players_own_row(big, w):
    """the page of the board he is on was drawn by opening the card; a card paints no board any more, so the link does"""
    r = lines()[1610]
    p = big(w, f"/?sport=nba&player={r['player']['key']}&stat={r['market']['stat']}&period={r['market']['period']}&book=underdog&line={r['offer']['line']}")
    p.wait_for_selector("#hub-decision")
    rid = p.evaluate("document.querySelector('#hub-detail').dataset.id")
    assert rid.endswith("|made-1610"), rid
    p.wait_for_timeout(1200)
    row = f"document.querySelector('#hub-rows>tr[data-record=\"{rid}\"]')"
    assert p.evaluate(f"!!{row}") and p.evaluate(ROWS)[0] != p.evaluate("(() => 'nba|underdog|made-0')()")
    if w < 1100:
        p.evaluate(f"document.querySelector('{BACK}').click()")
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        p.wait_for_timeout(700)
    y = p.evaluate(f"{row}.getBoundingClientRect().top")
    assert 0 < y < p.viewport_size["height"], y
    assert not p.errors, p.errors


class TestChromium:
    @pytest.fixture
    def webkit(self, engines):  # noqa: F811
        return engines("chromium")

    def test_the_next_card_opens_at_its_top(self, big):
        """Chromium's hidden box keeps its scroll place: the next player's card opened half-way down (WebKit's does on the phone, not here)"""
        p = big()
        seen = []
        for n in (2, 9, 2):
            p.evaluate("""(() => { window.tops = []; const d = document.querySelector('#hub-detail'), t = performance.now(), f = () => {
                if (!document.querySelector('#hub-card').hidden) tops.push(d.scrollTop); if (performance.now() - t < 1800) requestAnimationFrame(f); }; f(); })()""")
            open_row(p, n)
            p.wait_for_timeout(2000)
            seen.append(p.evaluate("tops.filter((x, i) => !i || x !== tops[i - 1])"))
            p.evaluate("document.querySelector('#hub-detail').scrollTop = 1300")
            p.wait_for_timeout(200)
            assert p.evaluate("document.querySelector('#hub-detail').scrollTop") > 300
            p.evaluate(f"document.querySelector('{BACK}').click()")
            p.wait_for_function("document.querySelector('#hub-card').hidden")
            p.wait_for_timeout(400)
        assert seen == [[0]] * 3
        assert not p.errors, p.errors


def test_the_second_half_of_a_double_tap_on_back_presses_nothing(big):
    p = big()
    open_row(p, 12)
    x, y = p.evaluate(SPOT, BACK)
    p.evaluate(f"document.querySelector('{BACK}').click()")
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_timeout(700)
    # a player's row stands exactly where Back will be
    assert p.evaluate("""([x, y]) => { const c = document.querySelector('#hub-center');
        for (let k = 0; k < 90; k++) { c.scrollTop = 600 + k * 9; const n = document.elementFromPoint(x, y)?.closest('#hub-rows [data-hub]'); if (n && ['expand', 'books'].includes(n.dataset.hub)) return true; } return false; }""", [x, y])
    p.wait_for_timeout(300)
    p.evaluate("document.querySelectorAll('#hub-rows>tr[data-record]')[12].querySelector('.h-player').click()")
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.wait_for_timeout(900)
    p.evaluate("(() => { window.opens = 0; new MutationObserver(() => { if (!document.querySelector('#hub-card').hidden) opens++; }).observe(document.querySelector('#hub-card'), {attributes: true, attributeFilter: ['hidden']}); })()")
    p.touchscreen.tap(x, y)
    p.touchscreen.tap(x, y)
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_timeout(900)
    assert p.evaluate("[document.querySelector('#hub-card').hidden, opens]") == [True, 0]
    p.touchscreen.tap(x, y)                                                          # a tap of its own is a tap
    p.wait_for_function("!document.querySelector('#hub-card').hidden")
    assert not p.errors, p.errors


def test_a_double_tap_on_add_stays_on_the_card_however_late_the_page_hears_it(big):
    p = big()
    open_row(p, 2)
    p.evaluate("document.querySelector('#hub-detail').scrollTo(0, 9e3)")
    p.wait_for_timeout(700)
    add = "#hub-detail [data-v3p=add]"
    x, y = p.evaluate(SPOT, add)
    p.touchscreen.tap(x, y)
    p.evaluate("afterDeadline(scoutNow() + 900)")                                    # the page was busy: handled 0.9 s apart, tapped at once
    p.touchscreen.tap(x, y)
    p.wait_for_timeout(300)
    assert not p.evaluate("document.querySelector('#hub-card').hidden") and "slips" not in p.url
    assert "On slip" in p.locator("#hub-decision [data-hub=detail-add]").inner_text()
    p.wait_for_timeout(800)
    p.evaluate("afterDeadline(scoutNow() + 900)")
    p.touchscreen.tap(x, y)                                                          # and a later tap shows the slip, as before
    p.wait_for_function("!document.querySelector('#hub-studio-section').hidden")
    assert not p.errors, p.errors


def test_the_pick_is_whole_in_the_first_frame_of_a_slow_phone(big):
    p = big()
    p.evaluate("""(() => { window.shown = []; const f = () => { const q = document.querySelector('#hub-detail.v3p-l3 > #hub-decision'); if (q) shown.push(!!q.querySelector(':scope > .v3p-sel3') && !!q.querySelector(':scope > .h-dec-chance.v3p-cgs')); if (shown.length < 40) requestAnimationFrame(f); }; f();
      document.addEventListener('click', () => { const t = performance.now(); while (performance.now() - t < 700); }); })()""")
    open_row(p, 2)
    seen = p.evaluate("shown")
    assert len(seen) > 10 and all(seen), seen
    assert not p.errors, p.errors


def test_a_short_tab_leaves_the_tab_bar_where_it_was_pressed(big):
    p = big()
    open_row(p, 2)
    bar = "Math.round(document.querySelector('#hub-detail > .v3p-tabs3').getBoundingClientRect().top)"
    p.evaluate(f"document.querySelector('#hub-detail').scrollTop += {bar} - document.querySelector('#hub-detail').getBoundingClientRect().top - 52")
    p.wait_for_timeout(400)
    was = p.evaluate(bar)
    for tab in ("ask", "lines", "results"):
        p.evaluate("t => document.querySelector(`#hub-detail > .v3p-tabs3 [data-v3p-tab=${t}]`).click()", tab)
        p.wait_for_timeout(500)
        assert abs(p.evaluate(bar) - was) <= 2, (tab, was, p.evaluate(bar))
    assert not p.errors, p.errors

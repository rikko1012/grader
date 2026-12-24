"""The slip for the launch (PLAN 2.11 in web/upgrade.js, 2.12) in a real browser against the real server with fixture data: the reason beside
"0 of 1 entry ready", one same-match note per match, Copy and Open with exactly the picks on screen, and the slip as a picture through the
phone's share sheet. SLIP_SHOTS=<folder> keeps the pictures and pages."""
import json
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

import whop_auth
from tests.test_upgrade_browser import OWNER, env, no_h_scroll  # noqa: F401
from tests.workspace_fixture import row

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("SLIP_SHOTS") or ""
WIDE, PHONE = {"width": 1280, "height": 900}, {"width": 402, "height": 778}
LONG = "Bartholomew Featherstonehaugh-Montgomery"
# what the canvas really draws: each text with its place on the picture; the sheet: how often it was asked, with what, and its answer
WATCH = """(() => {
  window.__drawn = []; window.__shared = []; window.__sheet = window.__sheet || 'ok'; window.__copied = [];
  const f = CanvasRenderingContext2D.prototype.fillText;
  CanvasRenderingContext2D.prototype.fillText = function (t, x, y) {
    const m = this.getTransform(), k = m.a, w = this.measureText(t).width * k, l = m.e + x * k - (this.textAlign === 'right' ? w : this.textAlign === 'center' ? w / 2 : 0);
    window.__drawn.push({t: String(t), l, r: l + w, y: y * k, px: parseFloat(/([\\d.]+)px/.exec(this.font)[1]) * k, W: this.canvas.width, H: this.canvas.height});
    return f.apply(this, arguments);
  };
})()"""
CLIP = "Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async (t) => { window.__copied.push(t); }}});"
SHEET = """(() => {
  navigator.canShare = (d) => !!(d && d.files && d.files.length);
  navigator.share = async (d) => { window.__shared.push({keys: Object.keys(d), n: d.files.length, name: d.files[0].name, type: d.files[0].type, size: d.files[0].size});
    const how = window.__sheet; if (how !== 'ok') { window.__sheet = 'ok'; throw new DOMException('x', how); } };
})()"""
READY = "document.querySelector('#hub-studio-body .u-status b')?.textContent.includes('ready')"
TOAST = "document.getElementById('u-toast').textContent"
LEGS = """() => [...document.querySelectorAll('#hub-studio-body .u-leg')].map(l => {
  const own = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.nodeValue).join('').trim(), pick = l.querySelector('.u-leg-pick').cloneNode(true);
  const kind = pick.querySelector('.u-lt')?.textContent || ''; pick.querySelectorAll('.u-lt,.sb-lock').forEach(n => n.remove());
  return {name: own(l.querySelector('.u-leg-name')), pick: pick.textContent.replace(/\\s+/g, ' ').trim(), kind,
          read: l.querySelector('.sb-src').textContent.trim(), book: l.closest('.u-entry').querySelector('.u-entry-h > span').firstChild.nodeValue}; })"""


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


def engine(kind):
    try:
        return kind.launch()
    except sync_api.Error as e:
        pytest.skip(f"browser missing: {e}")


@pytest.fixture(scope="module")
def browser(pw):
    b = engine(pw.chromium)
    yield b
    b.close()


@pytest.fixture(scope="module")
def webkit(pw):
    b = engine(pw.webkit)
    yield b
    b.close()


@pytest.fixture
def slip(browser, env, monkeypatch):  # noqa: F811
    """open(sheet, phone, engine) -> a member page on the v3 board; closed at the end, no script error on any page"""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")
    made = []

    def open_(sheet=False, touch=True, engine=None, clip=True):
        c = (engine or browser).new_context(viewport=WIDE, has_touch=touch, accept_downloads=True)
        c.route("https://fonts.*/**", lambda r: r.abort())
        c.route("https://a.espncdn.com/**", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(WATCH + (";" + CLIP if clip else "") + (";" + SHEET if sheet else ""))
        c.add_init_script(f"{{const m = window.matchMedia; window.matchMedia = q => q === '(pointer: coarse)' ? {{matches: {str(touch).lower()}}} : m.call(window, q);}}")
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("!!window.ScoutV3")
        made.append((c, p))
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


def more_rows(env, *extra):  # noqa: F811
    env.rows.extend(extra)
    env.seed(extra)


def add(p, sport, name, book="prizepicks"):
    if not p.evaluate("location.hash").startswith("#/board"):
        p.evaluate("location.hash = '/board'")
    for sel in (f"#hub-sports [data-id={sport}]", f"#hub-platform [data-id={book}]"):
        if p.locator(sel).get_attribute("aria-pressed") != "true":
            p.locator(sel).click()
    n = int(p.evaluate("document.getElementById('hub-slip-count').textContent") or 0)
    p.locator("#hub-q").fill(name)
    btn = p.locator("#hub-rows tr[data-record]", has_text=name).locator(".h-add:not([disabled]):not(.is-on):not(.h-add-info)").first
    btn.wait_for(timeout=15000)
    choose = btn.inner_text().strip() == "Side"
    btn.click()
    if choose:                                                                               # no side of ours on this line: the member picks one on the card
        p.wait_for_selector("#hub-detail [data-hub=history-side][data-id=under]", state="attached", timeout=15000)
        p.evaluate("document.querySelector('#hub-detail [data-hub=history-side][data-id=under]').click()")
        p.wait_for_selector("#hub-detail [data-hub=detail-add]:not([disabled])", state="attached", timeout=15000)
        p.evaluate("document.querySelector('#hub-detail [data-hub=detail-add]:not([disabled])').click()")
        p.wait_for_function("n => +document.getElementById('hub-slip-count').textContent === n", arg=n + 1, timeout=15000)
        for _ in range(3):                                                                   # the card goes, the board is next
            if p.locator("#hub-card").is_visible():
                p.keyboard.press("Escape")
                p.wait_for_timeout(500)
    try:
        p.wait_for_function("n => +document.getElementById('hub-slip-count').textContent === n", arg=n + 1, timeout=15000)
    except sync_api.TimeoutError:
        pytest.fail(f"{name} ({sport}, {book}) was not added: " + p.evaluate(TOAST))


def my_slip(p, size=PHONE):
    p.set_viewport_size(size)
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_selector("#hub-studio-body .u-leg .sb-src", state="attached", timeout=20000)
    try:
        p.wait_for_function(READY, timeout=30000)
    except sync_api.TimeoutError:
        pytest.fail("no check: " + p.locator("#hub-studio-body").inner_text()[:600] + str(p.evaluate(
            "fetch('/api/upgrade/state').then(r => r.json()).then(d => d.slip.legs.map(l => [l.sport, l.player, l.book, l.start_utc]))")))


def passes(shown=None):
    """a check that lets every pick through; shown = {leg id: the grade, stake, side and chance the server prints}"""
    def go(route):
        doc = route.fetch().json()
        for i in doc["legs"]:
            doc["legs"][i] = {"ok": True, "problems": [], "current": {"shown": shown[i]} if i in (shown or {}) else {}}
        for e in doc["entries"].values():
            e.update(ok=True, trackable=True, problems=[])
        route.fulfill(json=doc)
    return go


def gate(what):
    """page script: every request whose address holds these words waits until __open() is called"""
    return ("(() => { const real = window.fetch, wait = new Promise(r => { window.__open = r; }); window.fetch = (u, o) => String(u && u.url || u).includes('" + what +
            "') ? wait.then(() => real(u, o)) : real(u, o); })()")


def press(p):
    p.evaluate(f"__drawn.length = 0; {TOAST.replace('.textContent', '')}.textContent = ''; document.querySelector('[data-hub=share-card]').click()")


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


# ------------------------------------------------------------------------------------------------ 2.11
def test_without_the_mark_the_line_has_no_reason(slip, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slip")
    p = slip()
    add(p, "cs2", "vargo")
    my_slip(p)
    assert p.locator("#hub-studio-body .u-status b").inner_text() == "0 of 1 entry ready."


def test_the_reason_stands_beside_not_ready(slip):
    p = slip()
    add(p, "cs2", "vargo")
    my_slip(p)
    head = p.locator("#hub-studio-body .u-status b")
    said = p.locator("#hub-studio-body .u-progress").inner_text().strip()                                    # the same words as the card's own
    assert said.startswith("Add 1 more pick") and head.inner_text() == f"0 of 1 entry ready. {said}."
    assert re.search(r"Checked \d", p.locator("#hub-studio-body .u-status p > span").first.inner_text())     # slips.js reads the first one
    assert re.search(r"^\d", p.locator(".sb-sum--slip dd").last.text_content())
    no_h_scroll(p)
    shot(p, "reason-402")
    p.set_viewport_size({"width": 320, "height": 568})
    no_h_scroll(p)
    p.set_viewport_size(WIDE)
    add(p, "cs2", "orlo")
    my_slip(p)
    p.wait_for_function("document.querySelector('#hub-studio-body .u-status b').textContent === '1 of 1 entry ready.'", timeout=20000)


def test_a_refused_pick_is_named_in_the_reason(slip, env):  # noqa: F811
    p = slip()
    add(p, "cs2", "vargo")
    add(p, "cs2", "orlo")
    my_slip(p)
    p.wait_for_function("document.querySelector('#hub-studio-body .u-status b').textContent.startsWith('1 of 1')", timeout=20000)

    def refused(route):
        doc = route.fetch().json()
        leg = next(x["id"] for x in route.request.post_data_json["legs"] if x["player"] == "orlo")
        doc["legs"][leg].update(ok=False, problems=[{"check": 1, "code": "moved", "text": "Line moved from 34.5 to 35.5.", "swap": True}])
        for e in doc["entries"].values():
            e.update(ok=False, trackable=False)
        route.fulfill(json=doc)
    p.route("**/api/upgrade/recheck", refused)
    p.locator("#hub-studio-body [data-u=check]").first.click()
    p.wait_for_function("/^0 of 1/.test(document.querySelector('#hub-studio-body .u-status b')?.textContent || '')", timeout=20000)
    assert p.locator("#hub-studio-body .u-status b").inner_text() == "0 of 1 entry ready. orlo: Line moved from 34.5 to 35.5."
    p.locator("[data-hub=share-card]").first.click()                                   # and it never goes on a picture
    p.wait_for_function(f"{TOAST}.startsWith('orlo: Line moved from 34.5 to 35.5.')")
    assert p.evaluate("__drawn.length") == 0


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
def test_a_match_is_named_once(slip, env, monkeypatch, on):  # noqa: F811
    if not on:
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slip")
    start = env.rows[0]["start"]
    more_rows(env, row("pp:7501", "prizepicks", "lumen", "Halcyon", "Norrland", 30.5, "More", 0.62, 900, start))
    p = slip()
    for name in ("vargo", "lumen", "brandr"):
        add(p, "cs2", name)
        if name == "lumen":
            assert "Same match as vargo" in p.evaluate(TOAST)                            # said when it is added, as before
    my_slip(p)
    notes = [t for t in p.locator("#hub-studio-body .u-leg-notes p").all_inner_texts() if "Same match" in t]
    if on:
        assert len(notes) == 1 and notes[0].startswith("Same match as lumen and brandr: results can move together."), notes
        assert p.locator("#hub-studio-body .u-leg").first.locator(".u-leg-notes").count() == 1
    else:
        assert len(notes) == 6 and p.locator(".u-why").count() == 0, notes
    shot(p, f"match-{'on' if on else 'off'}")


def test_copy_equals_the_screen_twenty_times(slip, env, monkeypatch):  # noqa: F811
    """a pick replaced, the entry type changed, the page started again, the signal lost: Copy gives the picks that are on the screen"""
    import workspace_api
    for limit in ("RECHECK_PER_MIN", "STATE_PER_MIN", "MINE_PER_MIN"):                    # twenty rounds in a minute: more than a member's hand does
        monkeypatch.setattr(workspace_api, limit, 1000)
    late, names = env.rows[-1]["start"], ["vargo", "orlo", "zenith", "korda", "pellet", "quarry"]
    more_rows(env, *[row(f"pp:76{i}", "prizepicks", n, f"Team{n}", f"Other{n}", 20.5 + i, "More", 0.62, 910 + i, late) for i, n in enumerate(names[2:])])
    p = slip()
    for n in names[:3]:
        add(p, "cs2", n)
    c = p.context
    for i in range(20):
        p.set_viewport_size(WIDE)
        if i:
            out = p.evaluate("document.querySelector('#hub-studio-body .u-leg-name')?.childNodes && [...document.querySelectorAll('#hub-studio-body .u-leg')].map(l => l.querySelector('[data-u=leg-x]').dataset.id)")
            if i % 4 == 3:
                c.set_offline(True)
            p.evaluate("id => document.querySelector(`#hub-studio-body [data-u=leg-x][data-id=\"${CSS.escape(id)}\"]`).click()", out[i % 3])
            on = set(p.evaluate("[...document.querySelectorAll('#hub-studio-body .u-leg [data-u=leg-x]')].map(x => x.getAttribute('aria-label').split(' ')[1])"))
            add(p, "cs2", next(n for n in names[i % 6:] + names if n not in on))
        if i % 4 == 3:                                                                       # past the save (0.8 s) and the check, and Copy says nothing false
            p.wait_for_timeout(1500)
            p.evaluate("""() => { __copied.length = 0; document.querySelector('#hub-studio-body [data-u=copy]')?.click(); }""")
            p.wait_for_timeout(400)
            assert p.evaluate("__copied") == [], i
            c.set_offline(False)
        if i % 5 == 2:
            p.wait_for_timeout(300 if i % 2 else 1500)                                   # with and without the save having gone out
            p.reload()
            p.wait_for_function("+document.getElementById('hub-slip-count')?.textContent === 3", timeout=30000)
        my_slip(p)
        p.wait_for_selector("#hub-studio-body [data-u=copy]:not([disabled])", timeout=30000)
        if i % 3 == 1:
            p.locator("#hub-studio-body [data-u=etype]:not([aria-pressed=true])").click()
            p.wait_for_selector("#hub-studio-body [data-u=copy]:not([disabled])", timeout=30000)
        seen = p.evaluate(LEGS)
        p.evaluate("__copied.length = 0")
        p.locator("#hub-studio-body [data-u=copy]").click()
        p.wait_for_function("__copied.length === 1", timeout=20000)
        text = p.evaluate("__copied[0]").split("\n")
        assert text[0] == "PrizePicks entry" and len(text) == len(seen) + 2 == 5, (i, text)
        for k, (line, leg) in enumerate(zip(text[1:], seen)):
            assert line.startswith(f"{k + 1}. {leg['name']} {leg['pick'].replace(' · ', ', ')} ("), (i, line, leg)


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
def test_open_and_copy_drop_an_answer_for_picks_that_left_the_screen(slip, monkeypatch, on):
    import server
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    if not on:
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slip")
    p = slip()
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    for act, words in (("open-entry", "Your slip changed. Press Open again."), ("copy", "Your slip changed. Press Copy again.")):
        p.wait_for_selector(f"#hub-studio-body [data-u={act}]:not([disabled])", timeout=30000)
        p.evaluate("""act => { const real = window.fetch; let held = 0;
          window.fetch = (u, o) => /upgrade\\/recheck/.test(u) && !held++ ? new Promise(r => setTimeout(r, 900)).then(() => real(u, o)) : real(u, o);
          document.querySelector(`#hub-studio-body [data-u=${act}]`).click();
          document.querySelectorAll('#hub-studio-body [data-u=etype]:not([aria-pressed=true])')[0].click(); setTimeout(() => { window.fetch = real; }, 3000); }""", act)
        if not on:                                                                           # before: Open went on with the old picks, Copy blamed the check
            if act == "open-entry":
                p.wait_for_selector("#u-book-open[open]", timeout=10000)
                return
        p.wait_for_function(f"w => {TOAST} === w", arg=words, timeout=10000)
        assert p.locator("#u-book-open[open]").count() == 0 and p.evaluate("__copied.length") == 0
        p.wait_for_timeout(2500)


def test_the_apps_own_limit_is_not_repeated_under_the_pick(slip):
    """two opponents on PrizePicks: the reason and the entry say it, the pick's note only that the match is shared"""
    p = slip()
    for n in ("vargo", "brandr"):
        add(p, "cs2", n)
    my_slip(p)
    assert "same-match limits" in p.locator("#hub-studio-body .u-status b").inner_text()
    notes = p.locator("#hub-studio-body .u-leg-notes p").all_inner_texts()
    assert notes == ["Same match as brandr: results can move together."], notes


def test_an_older_open_keeps_quiet_once_a_newer_one_runs(slip, monkeypatch):
    import server
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    p = slip()
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    p.wait_for_selector("#hub-studio-body [data-u=open-entry]", timeout=30000)
    p.evaluate("""() => { const real = window.fetch; let held = 0; window.__said = []; window.__late = 0;
      window.fetch = (u, o) => /upgrade.recheck/.test(u) && !held++ ? new Promise(r => { window.__open = r; }).then(() => real(u, o)).finally(() => { window.__late = 1; }) : real(u, o);
      new MutationObserver(() => __said.push(document.getElementById('u-toast').textContent)).observe(document.getElementById('u-toast'), {childList: true, subtree: true, characterData: true});
      document.querySelector('#hub-studio-body [data-u=open-entry]').click();
      document.querySelectorAll('#hub-studio-body [data-u=etype]:not([aria-pressed=true])')[0].click(); }""")
    p.wait_for_selector("#hub-studio-body [data-u=open-entry]", timeout=30000)
    p.locator("#hub-studio-body [data-u=open-entry]").click()
    p.wait_for_selector("#u-book-open[open]", timeout=20000)
    p.evaluate("__open()")
    p.wait_for_function("window.__late === 1", timeout=20000)
    p.wait_for_timeout(500)
    assert not [t for t in p.evaluate("__said") if "Your slip changed" in t], p.evaluate("__said")
    assert p.locator("#u-book-open[open]").count() == 1


def test_track_sends_the_picks_on_the_screen(slip):
    p = slip()
    for n in ("vargo", "orlo", "mika7"):
        add(p, "cs2", n)
    my_slip(p)
    p.locator("#hub-studio-body [data-u=leg-x]").nth(1).click()                              # one goes just before the press
    p.wait_for_function("document.querySelectorAll('#hub-studio-body .u-leg').length === 2")
    p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])", timeout=30000)
    seen = p.evaluate(LEGS)
    with p.expect_request("**/api/upgrade/track") as req:
        p.locator("#hub-studio-body [data-u=track]").first.click()
    sent = req.value.post_data_json["legs"]
    assert [f"{x['side'].capitalize()} {x['line']}" for x in sent] == [x["pick"].split(" ")[0] + " " + x["pick"].split(" ")[1] for x in seen]
    p.wait_for_function(f"{TOAST}.includes('2 picks tracked')", timeout=20000)
    got = p.evaluate("fetch('/api/upgrade/mine').then(r => r.json())")["receipts"]
    assert len(got) == 2 and all(any(x["name"] in str(r) for r in got) for x in seen), got


def test_a_ready_slip_looks_the_same_with_and_without_the_change(slip, monkeypatch):
    """no reason to give and no shared match: the page is the page it was, to the pixel (the minute of the check and the picture button's new words aside)"""
    shots = {}
    for off in ("", "slip slippic".replace(" ", ",")):
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", off)
        p = slip()
        if not off:
            for n in ("vargo", "orlo"):
                add(p, "cs2", n)
        my_slip(p)
        p.wait_for_function("document.querySelector('#hub-studio-body .u-status b').textContent === '1 of 1 entry ready.'", timeout=20000)
        p.wait_for_function("document.querySelector('#hub-studio-sync').textContent.startsWith('Saved')", timeout=20000)
        p.wait_for_timeout(9000)                                                             # past the notes
        assert ("slippic" in (p.evaluate("document.documentElement.dataset.launch") or "")) is (not off)
        p.add_style_tag(content="*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}")
        p.evaluate("document.querySelectorAll('#hub-studio-body .u-status p > span').forEach(s => { s.textContent = 'Checked 1:00 PM.'; }); [...document.querySelector('[data-hub=share-card]').childNodes].filter(n => n.nodeType === 3).forEach(n => { n.nodeValue = 'x'; }); document.activeElement?.blur(); scrollTo(0, 0)")
        shots[off] = p.screenshot()
    a, b = shots.values()
    assert a == b


def test_copy_with_webkits_own_clipboard(slip, webkit):
    """no stand-in here: the check takes 2.5 s; the entry is copied then, or the note offers the tap that copies it"""
    p = slip(engine=webkit, clip=False)
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    p.wait_for_selector("#hub-studio-body [data-u=copy]:not([disabled])", timeout=30000)
    p.evaluate("""() => { const real = window.fetch; window.fetch = (u, o) => /upgrade.recheck/.test(u) ? new Promise(r => setTimeout(r, 2500)).then(() => real(u, o)) : real(u, o); }""")
    p.locator("#hub-studio-body [data-u=copy]").click()
    p.wait_for_function(f"/^(Copied|Your entry is checked|Copy failed)/.test({TOAST})", timeout=20000)
    first = p.evaluate(TOAST)
    print("webkit said:", first)
    if first.startswith("Your entry is checked"):
        p.locator("#u-toast .u-toast-undo").click()
        p.wait_for_function(f"/^(Copied|Copy failed)/.test({TOAST})", timeout=10000)
    assert p.evaluate(TOAST) == "Copied PrizePicks entry as text", first


def test_the_lean_rule_is_the_boards():
    """upgrade.js may not name the v3 pages, so it holds the board's rule itself: both say the same for every kind of line"""
    root = Path(__file__).resolve().parents[1] / "web"
    board, up = (root / "v3" / "board.js").read_text(encoding="utf-8"), (root / "upgrade.js").read_text(encoding="utf-8")
    fn = re.search(r"  function leanOnly\(r\) \{.*?\n  \}", board, re.S).group(0)
    mine = re.search(r"const lean = !!m && !m\[1\] \|\| (.*?);\n", up).group(1)
    js = fn + "\nconst mine = (r, l) => " + mine + """;
      const bad = []; let yes = 0, n = 0;
      for (const side of ['over', 'under', null]) for (const grade of [null, 'B']) for (const hold of [null, {short: 'No grade yet'}, {short: 'Lineup'}, 'Research estimate'])
      for (const extra of [undefined, {graded: true}]) for (const offered of [true, false, undefined]) for (const fact of [undefined, {actionable: true}, {actionable: false}]) {
        const r = {scout: {side, grade, hold, offer_fact: fact}, extra, offer: {over: {offered}, under: {offered}}};
        for (const s of ['over', 'under']) { const a = leanOnly(r) && side === s, b = mine(r, {side: s}); n++; yes += a; if (a !== b) bad.push([s, r]); } }
      console.log(JSON.stringify({n, yes, bad: bad.slice(0, 3)}));"""
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout)
    assert out["bad"] == [] and out["yes"] > 0 and out["n"] > 200, out


def test_a_late_check_copies_with_one_more_tap(slip):
    """a phone refuses the clipboard once the tap is too long ago: the note carries Copy, for these picks only"""
    p = slip()
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    for change in (False, True):
        p.wait_for_selector("#hub-studio-body [data-u=copy]:not([disabled])", timeout=30000)
        p.evaluate("""() => { const real = navigator.clipboard.writeText; __copied.length = 0; document.getElementById('u-toast').textContent = '';
          navigator.clipboard.writeText = async () => { navigator.clipboard.writeText = real; throw new DOMException('x', 'NotAllowedError'); }; }""")
        p.locator("#hub-studio-body [data-u=copy]").click()
        p.wait_for_function(f"{TOAST}.startsWith('Your entry is checked.')", timeout=20000)
        assert p.evaluate("__copied.length") == 0
        if change:                                                                           # the picks change while the note stands
            p.evaluate("""() => { document.querySelectorAll('#hub-studio-body [data-u=etype]:not([aria-pressed=true])')[0].click(); document.querySelector('#u-toast .u-toast-undo').click(); }""")
            p.wait_for_function(f"{TOAST} === 'Your slip changed. Press Copy again.'")
            assert p.evaluate("__copied.length") == 0
        else:
            p.locator("#u-toast .u-toast-undo").click()
            p.wait_for_function("__copied.length === 1")
            assert "vargo" in p.evaluate("__copied[0]") and "orlo" in p.evaluate("__copied[0]")


# ------------------------------------------------------------------------------------------------ 2.12
SETS = {2: [("cs2", "vargo"), ("cs2", "orlo")],
        4: [("cs2", LONG), ("nba", "Karl Anders"), ("nfl", "Sam Field"), ("lol", "Harky")],
        6: [("cs2", LONG), ("cs2", "vargo"), ("cs2", "orlo"), ("cs2", "mika7"), ("nba", "Karl Anders"), ("nba", "Reed Lean")]}


def picture(p, tmp_path, name):
    """press the button, the saved file -> (path, drawn texts)"""
    p.evaluate("__drawn.length = 0")
    try:
        with p.expect_download(timeout=20000) as dl:
            p.locator("[data-hub=share-card]").first.click()
    except sync_api.TimeoutError:
        pytest.fail("no picture: " + p.evaluate(TOAST))
    assert dl.value.suggested_filename == "prop-grader-slip.png"
    path = (Path(SHOTS) if SHOTS else tmp_path) / f"{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    dl.value.save_as(path)
    return path, p.evaluate("__drawn")


@pytest.mark.parametrize("n", [2, 4, 6])
def test_the_picture_says_what_the_slip_says(slip, env, tmp_path, n):  # noqa: F811
    more_rows(env, row("pp:7700", "prizepicks", LONG, "Wolverhampton Wanderers", "Brighton and Hove Albion", 28.5, "More", 0.64, 930, env.rows[-1]["start"]))
    p = slip(touch=False)
    for sport, who in SETS[n]:
        add(p, sport, who, "prizepicks" if sport != "nfl" else "underdog")
    my_slip(p)
    legs = p.evaluate(LEGS)
    assert len(legs) == n
    path, drawn = picture(p, tmp_path, f"fixture-{n}")
    w, h = struct.unpack(">II", path.read_bytes()[16:24])
    assert w == 1080 and h > 600
    words, joined = [d["t"] for d in drawn], " ".join(d["t"] for d in drawn)
    solid = joined.replace(" ", "")
    chances = [t for t in words if re.fullmatch(r"\d+\.\d%", t)]
    reads = [re.fullmatch(r"(.*?)\s*(\d+\.\d%)?", x["read"]).groups() for x in legs]
    assert chances == [c for _, c in reads if c], (words, legs)                              # the slip's own, in its order, and no other
    letters = [t for t in words if re.fullmatch(r"[A-F][+-]?", t)]
    assert letters == [m.group(1) for r, _ in reads if (m := re.match(r"([A-F][+-]?) (?:Over|Under)$", r))], (words, legs)
    assert len([t for t in words if re.fullmatch(r"Lean (Over|Under)", t)]) >= len([1 for r, _ in reads if r.startswith("Lean ")])
    for x in legs:
        assert x["name"].replace(" ", "") in solid and re.match(r"(?:Over|Under) [\d.]+", x["pick"]).group(0) in joined, (x, joined)
        assert x["book"] in words
    for sport in {s for s, _ in SETS[n]}:
        assert f"{ {'cs2': 'CS2', 'nba': 'NBA', 'nfl': 'NFL', 'lol': 'LoL'}[sport]} · " in joined, (sport, joined)
    assert not re.search(r"\d:\d\d|\bDec\b", joined)                                         # no time, no date
    assert "propsgrader.com" in words and "Prop Grader" in words and "…" not in joined and "estimate" not in joined
    assert not re.search(r"undefined|NaN|\bnull\b|payout|×|--|chance all|\bEV\b|hit rate|won|return", joined, re.I), joined
    for d in drawn:                                                                          # nothing cut, nothing on top of something else
        assert d["l"] >= 20 and d["r"] <= 1060 and 0 < d["y"] <= d["H"] and d["px"] >= 29, d
    for i, a in enumerate(drawn):
        for b in drawn[i + 1:]:
            assert not (abs(a["y"] - b["y"]) < min(a["px"], b["px"]) * .7 and a["l"] < b["r"] - 1 and b["l"] < a["r"] - 1), (a, b)
    assert p.evaluate("fetch('/api/upgrade/mine').then(r => r.json())")["receipts"] == []    # a picture never tracks
    shot(p, f"slips-{n}")


def test_a_goblin_never_carries_a_letter_and_against_grader_no_chance(slip, env, tmp_path):  # noqa: F811
    p = slip(touch=False)
    add(p, "cs2", "vargo")
    add(p, "cs2", "orlo")
    my_slip(p)
    p.wait_for_function("document.querySelector('#hub-studio-sync').textContent.startsWith('Saved')", timeout=20000)
    # the same slip as another device may have left it: one pick a goblin with an old letter, one on the side Grader does not take
    legs = p.evaluate("""async () => { const st = await fetch('/api/upgrade/state').then(r => r.json()), [a, b] = st.slip.legs;
      Object.assign(a, {line_type: 'goblin'}); Object.assign(b, {side: b.side === 'over' ? 'under' : 'over'}); b.id = b.id + '|x'; return [a, b]; }""")
    p.route("**/api/upgrade/state", lambda r: r.fulfill(json={"rev": 99, "slip": {"legs": legs, "types": {}}}))
    p.route("**/api/upgrade/recheck", passes())
    p.reload()
    p.wait_for_selector("#hub-studio-body .u-leg .sb-src", state="attached", timeout=30000)
    _, drawn = picture(p, tmp_path, "goblin")
    words = [d["t"] for d in drawn]
    assert not [t for t in words if re.fullmatch(r"[A-F][+-]?", t)], words
    assert len([t for t in words if t.endswith("%")]) == 1 and "Goblin" in " ".join(words), words


@pytest.mark.parametrize("comes", ["late", "in time"])
def test_no_picture_before_the_board_is_here(slip, comes):
    """a start on Slips with the check back before the board: the slip cannot know yet that a pick is a demon"""
    p = slip(touch=False)
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    p.wait_for_function("document.querySelector('#hub-studio-sync').textContent.startsWith('Saved')", timeout=20000)
    grade = re.match(r"[A-F][+-]?", next(x["read"] for x in p.evaluate(LEGS) if x["name"] == "orlo")).group(0)
    legs = p.evaluate("""async () => { const st = await fetch('/api/upgrade/state').then(r => r.json()), bd = await fetch('/api/upgrade/board').then(r => r.json());
      const dem = bd.records.find(r => r.market.line_type === 'demon'), [a, b] = st.slip.legs;
      return [Object.assign({}, a, {id: a.id + '|d', row_id: dem.offer.offer_id, key: dem.key, line: dem.offer.line, side: 'over', rev: dem.offer.revision, shown_p: .4455, shown_grade: 'D',
        shown_units: .1, shown_side: 'over', shown_label: 'D Over'}), b]; }""")
    p.route("**/api/upgrade/state", lambda r: r.fulfill(json={"rev": 99, "slip": {"legs": legs, "types": {}}}))
    p.route("**/api/upgrade/recheck", passes({legs[0]["id"]: {"grade": "D", "units": .1, "side": "over", "p": .4455}}))
    p.add_init_script(gate("upgrade/board"))
    p.reload()
    p.wait_for_function("document.querySelector('#hub-studio-body .u-status b')?.textContent === '1 of 1 entry ready.'", timeout=30000)
    if comes == "late":
        press(p)
        p.wait_for_function(f"{TOAST} === 'Your picks are still loading. Press again in a moment.'", timeout=10000)
        assert p.evaluate("__drawn.length") == 0
        p.evaluate("__open()")
        p.wait_for_selector("#hub-studio-body .u-leg .u-lt", state="attached", timeout=20000)
        press(p)
    else:                                                                                    # one press is enough when the board comes meanwhile
        press(p)
        p.wait_for_timeout(500)
        assert p.evaluate("__drawn.length") == 0 and p.evaluate(TOAST) == ""
        p.evaluate("__open()")
    p.wait_for_function("__drawn.length > 0", timeout=10000)
    p.wait_for_timeout(300)
    words = [d["t"].replace("\u00a0", " ") for d in p.evaluate("__drawn")]
    assert [t for t in words if re.fullmatch(r"[A-F][+-]?", t)] == [grade], words
    assert "44.5%" in words and "Demon" in " ".join(words), words
    assert words.count("·") == 2, words                                                      # the dot of a line's kind never stays behind alone at the end of a line


@pytest.mark.parametrize("check", ["refuses", "slow", "down"])
def test_no_picture_before_the_check_has_answered(slip, check):
    p = slip(touch=False)
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)

    def refused(route):
        doc = route.fetch().json()
        leg = next(x["id"] for x in route.request.post_data_json["legs"] if x["player"] == "orlo")
        doc["legs"][leg].update(ok=False, problems=[{"check": 1, "code": "moved", "text": "Line moved from 34.5 to 35.5.", "swap": True}])
        route.fulfill(json=doc)
    if check == "down":
        p.route("**/api/upgrade/recheck", lambda r: r.abort())
    else:
        p.route("**/api/upgrade/recheck", refused)
        p.evaluate(gate("upgrade/recheck"))
    p.locator("#hub-studio-body [data-u=check]").first.click()
    p.wait_for_function("!document.querySelector('#hub-studio-body .u-status b').textContent.includes('ready')", timeout=10000)
    press(p)
    if check == "refuses":                                                                   # the answer comes while the press waits for it
        p.wait_for_timeout(500)
        assert p.evaluate("__drawn.length") == 0
        p.evaluate("__open()")
    p.wait_for_function(f"{TOAST}.startsWith({json.dumps({'refuses': 'orlo: Line moved from 34.5 to 35.5.', 'slow': 'Your picks are still loading.', 'down': 'The check did not answer.'}[check])})", timeout=10000)
    assert p.evaluate("__drawn.length") == 0
    p.evaluate("window.__open && __open()")


def test_a_slip_changed_while_the_picture_waits_is_not_drawn(slip):
    p = slip(touch=False)
    for n in ("vargo", "orlo", "mika7"):
        add(p, "cs2", n)
    my_slip(p)
    p.evaluate(gate("img/index/cs2"))
    press(p)
    p.locator("#hub-studio-body [data-u=leg-x]").nth(1).click()
    p.wait_for_function("document.querySelectorAll('#hub-studio-body .u-leg').length === 2")
    p.evaluate("__open()")
    p.wait_for_function(f"{TOAST} === 'Your slip changed. Press again for its picture.'", timeout=10000)
    assert p.evaluate("__drawn.length") == 0


@pytest.mark.parametrize("answer", ["ok", "AbortError", "NotAllowedError"])
def test_the_phones_share_sheet_gets_one_picture(slip, answer):
    p = slip(sheet=True)
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    saved = []
    p.on("download", lambda d: saved.append(d.suggested_filename))
    p.evaluate(f"__sheet = '{answer}'; {TOAST.replace('.textContent', '')}.textContent = ''; const b = document.querySelector('[data-hub=share-card]'); b.click(); b.click();")
    p.wait_for_function("__shared.length > 0", timeout=20000)
    p.wait_for_timeout(700)
    got = p.evaluate("__shared")
    assert len(got) == 1 and got[0]["keys"] == ["files"] and got[0]["n"] == 1 and got[0]["name"] == "prop-grader-slip.png"
    assert got[0]["type"] == "image/png" and got[0]["size"] > 10000 and not saved
    if answer == "NotAllowedError":                                                          # the tap was too long ago: one more, no new picture
        assert p.evaluate(TOAST).startswith("Your slip picture is ready.")
        p.locator("#u-toast .u-toast-undo").click()
        p.wait_for_function("__shared.length === 2")
        assert not saved
    else:
        assert p.evaluate(TOAST) == ""                                                       # sent, or closed by the member: no error, no note


def test_without_a_sheet_a_phone_saves_the_file(slip, tmp_path):
    p = slip()
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    picture(p, tmp_path, "phone-saved")
    p.wait_for_function(f"{TOAST} === 'Slip picture saved.'")


def test_the_switch_brings_the_old_picture_back(slip, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slippic")
    p = slip()
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    p.wait_for_function("document.querySelector('#hub-studio-sync').textContent.startsWith('Saved')", timeout=20000)
    with p.expect_download(timeout=20000) as dl:
        p.locator("[data-hub=share-card]").first.click()
    assert dl.value.suggested_filename == "1Time-Grader-lineup.png"


def test_faces_come_from_our_own_pictures_by_exact_id(slip, env, tmp_path):  # noqa: F811
    """a face for the exact player id only; a list that does not answer, or a picture that fails, leaves two initials"""
    p = slip(touch=False)
    for n in ("vargo", "orlo", "mika7"):
        add(p, "cs2", n)
    my_slip(p)
    ids = p.evaluate("fetch('/api/upgrade/board').then(r => r.json()).then(d => Object.fromEntries(d.records.map(r => [r.player.name, String(r.player.id)])))")
    png = (Path(__file__).resolve().parents[1] / "web" / "icons" / "icon-192.png").read_bytes()
    asked = []
    p.route("**/img/index/cs2.json", lambda r: r.fulfill(json={"p": {ids["vargo"]: ["/img/p/cs2/a.webp", "", ""], ids["orlo"]: ["/img/p/cs2/gone.webp", "", ""],
                                                               "someone-else": ["/img/p/cs2/wrong.webp", "", ""]}, "n": {"mika7": "someone-else"}, "tn": {}}))
    p.route("**/img/p/**", lambda r: (asked.append(r.request.url), r.fulfill(body=png, content_type="image/png") if r.request.url.endswith("a.webp") else r.fulfill(status=404))[1])
    _, drawn = picture(p, tmp_path, "faces")
    words = [d["t"] for d in drawn]
    assert "OR" in words and "MI" in words and "VA" not in words, words
    p.unroute("**/img/index/cs2.json")
    p.route("**/img/index/cs2.json", lambda r: r.fulfill(status=503))
    _, drawn = picture(p, tmp_path, "no-faces")
    assert {"VA", "OR", "MI"} <= {d["t"] for d in drawn}


@pytest.mark.parametrize("slow", ["photo", "list"])
def test_one_slow_photo_costs_only_itself(slip, slow):
    """a photo, or one sport's list, that does not come in time: that pick has initials, every other face is drawn"""
    p = slip(touch=False)
    for n in ("vargo", "orlo", "mika7"):
        add(p, "cs2", n)
    if slow == "list":
        add(p, "nba", "Karl Anders")
    my_slip(p)
    ids = p.evaluate("fetch('/api/upgrade/board').then(r => r.json()).then(d => Object.fromEntries(d.records.map(r => [r.player.name, String(r.player.id)])))")
    png = (Path(__file__).resolve().parents[1] / "web" / "icons" / "icon-192.png").read_bytes()
    p.route("**/img/index/cs2.json", lambda r: r.fulfill(json={"p": {ids[n]: [f"/img/p/cs2/{n}.webp", "", ""] for n in ("vargo", "orlo", "mika7")}, "n": {}, "tn": {}}))
    p.route("**/img/p/**", lambda r: r.fulfill(body=png, content_type="image/png"))
    if slow == "list":
        p.evaluate(gate("img/index/nba"))                                                    # never opened: this list does not come
    else:
        p.evaluate("""() => { const d = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
          Object.defineProperty(HTMLImageElement.prototype, 'src', {configurable: true, get() { return d.get.call(this); }, set(v) { if (!/mika7/.test(v)) d.set.call(this, v); }}); }""")
    press(p)
    p.wait_for_function("__drawn.length > 0", timeout=15000)
    p.wait_for_timeout(300)
    words = [d["t"] for d in p.evaluate("__drawn")]
    assert [t for t in words if re.fullmatch(r"[A-Z]{2}", t)] == (["KA"] if slow == "list" else ["MI"]), words


def test_the_picture_in_webkit(slip, webkit):
    p = slip(sheet=True, engine=webkit)
    for n in ("vargo", "orlo"):
        add(p, "cs2", n)
    my_slip(p)
    p.locator("[data-hub=share-card]").first.click()
    p.wait_for_function("__shared.length === 1", timeout=20000)
    assert p.evaluate("__shared[0].size") > 10000
    assert {"propsgrader.com", "vargo", "orlo"} <= {d["t"] for d in p.evaluate("__drawn")}

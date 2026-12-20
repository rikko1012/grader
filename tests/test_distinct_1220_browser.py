"""distinct-1220 in real browsers against the real Handler with fixture data (no network: every request leaving 127.0.0.1 is refused):
390x844 WebKit with touch and real taps, and 1440x900 Chromium. Add two CS2 legs -> the Slip check shows the count facts and each leg's
Grader read; "Explain this slip" opens the pairs / since-added / strongest leg and the Genie chips answer from the same facts; Track ->
My picks shows the tendencies, a Share button on each receipt opens the card built from the saved forecast; a settled slip gets
"Review this slip". No sideways scroll, no banned words, no page errors. DISTINCT_SHOTS=<folder> keeps screenshots."""
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from playwright import sync_api

import whop_auth
import workspace_api
from tests.test_research_hub_browser import book
from tests.test_upgrade_browser import env, OWNER  # noqa: F401

SHOTS = Path(os.environ.get("DISTINCT_SHOTS") or "")
PHONE, DESK = {"width": 390, "height": 844}, {"width": 1440, "height": 900}
BANNED = re.compile(r"hit rate|win rate|profit|\bROI\b|no bet|unconfirmed|not confirmed|provisional|updating|coming soon|undefined|NaN|null|pickfinder", re.I)
FLAGS = ("SCOUT_WORKSPACE_V2", "SCOUT_GENIE", "SCOUT_PUBLIC_RECORD", "SCOUT_UI_V3")


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def open_hub(pw, env, size, engine):          # noqa: F811
    try:
        b = (pw.webkit if engine == "webkit" else pw.chromium).launch()
    except sync_api.Error as e:
        pytest.skip(f"{engine} missing: {e}")
    phone = size == PHONE
    c = b.new_context(viewport=size, has_touch=phone, is_mobile=phone and engine != "webkit" or False)
    c.route("**/*", lambda r: r.fallback() if r.request.url.startswith((env.url, "data:", "blob:")) else r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    p = c.new_page()
    p.set_default_timeout(30000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]")
    p.wait_for_function("!!window.ScoutV3 && !!window.GraderDistinct")
    return b, c, p


def press(p, sel, phone):
    loc = p.locator(sel).first
    loc.scroll_into_view_if_needed()
    if phone:
        loc.tap()
    else:
        loc.click()


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}-{p.viewport_size['width']}.png"))


def shot_el(p, sel, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.locator(sel).first.screenshot(path=str(SHOTS / f"{name}-{p.viewport_size['width']}.png"))


def no_side_scroll(p):
    assert p.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1


def clean(text):
    m = BANNED.search(text)
    assert not m, (m.group(0), text[max(0, m.start() - 80):m.end() + 80])


def settle(env):
    """Settle every tracked receipt (hit / miss alternately), as the settler writes it."""
    st = workspace_api.store()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def op(con):
        rows = con.execute("SELECT receipt_id, member, line, side FROM receipts").fetchall()
        for i, r in enumerate(rows):
            up = (i % 2 == 0) == (r[3] == "over")                    # receipt 0 goes the member's way, receipt 1 the other way
            con.execute("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,1,?,?,?)",
                        (r[0], "hit" if i % 2 == 0 else "miss", (r[2] or 0) + (3 if up else -3), now))
        for m in {r[1] for r in rows}:
            st._bump(con, m)
    st.submit(op, wait=30)


@pytest.mark.parametrize("size,engine", [(PHONE, "webkit"), (DESK, "chromium")], ids=["390-webkit", "1440-chromium"])
def test_slip_check_explain_genie_track_share_review(pw, env, size, engine):          # noqa: F811
    phone = size == PHONE
    b, c, p = open_hub(pw, env, size, engine)
    try:
        p.locator("#hub-sports [data-id=cs2]").click()
        book(p, "underdog")
        for _ in range(2):
            press(p, "#hub-rows .h-add:not([disabled]):not(.is-on):not(.selected)", phone)
            if p.locator("#hub-card").is_visible():
                press(p, "#hub-detail [data-hub=history-side][data-id=over]", phone)
                press(p, "#hub-detail [data-hub=detail-add]:not([disabled])", phone)
                press(p, "#hub-detail [data-hub=card-close]", phone)
            p.wait_for_timeout(300)
        p.wait_for_function("window.GraderDistinct.legs().length === 2")
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-body .u-leg")
        box = p.wait_for_selector("#dx-slip-studio:not([hidden]) .dx-legs li", timeout=20000)
        text = p.locator("#dx-slip-studio").inner_text()
        assert "slip check" in text.lower() and re.search(r"2 legs across [12] match", text), text
        assert p.locator("#dx-slip-studio .dx-leg").count() == 2
        assert re.search(r"\d+\.\d%", text)                                        # chances to 0.1%
        clean(text)
        no_side_scroll(p)
        p.locator("#dx-slip-studio").scroll_into_view_if_needed()
        h3 = p.evaluate("(()=>{const s=getComputedStyle(document.querySelector('#dx-slip-studio h3'));return [s.opacity, s.webkitTextFillColor || s.color, s.color]})()")
        assert h3[0] == "1" and "0, 0, 0, 0" not in h3[1], h3                     # the heading is readable
        shot(p, "slip-check")
        press(p, "#dx-slip-studio [data-dx=explain]", phone)
        p.wait_for_selector("#dx-slip-studio .dx-explain:not([hidden])")
        text = p.locator("#dx-slip-studio .dx-explain").inner_text()
        assert "how these legs go together" in text.lower() and "since you added them" in text.lower()
        clean(text)
        if p.locator("#dx-slip-studio [data-dx=genie]").count():
            press(p, "#dx-slip-studio [data-dx=genie][data-q^='Which leg']", phone)
            p.wait_for_selector("#dx-slip-studio .dx-genie-a", timeout=20000)
            ans = p.locator("#dx-slip-studio .dx-genie-a").inner_text()
            assert "Genie questions left today" in ans
            clean(ans)
        p.locator("#dx-slip-studio .dx-explain").scroll_into_view_if_needed()
        shot(p, "slip-explain")
        no_side_scroll(p)
        assert box

        # Track, then My picks: tendencies + Share
        p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])", timeout=20000)
        press(p, "#hub-studio-body [data-u=track]", phone)
        p.wait_for_selector("#hub-studio-body .u-note.good")
        p.goto(env.url + "/#/picks")
        p.wait_for_selector("#hub-picks-body .h-picks-group .u-pick")
        p.wait_for_selector("#dx-picks:not([hidden]) .dx-tend", timeout=20000)
        tend = p.locator("#dx-picks .dx-tend").inner_text()
        assert "my tendencies" in tend.lower() and "You tracked Grader's side on" in tend
        clean(p.locator("#dx-picks").inner_text())
        p.wait_for_selector("#hub-picks-body .dx-share-btn")
        p.wait_for_timeout(2500)                                                   # the hub's own repaint after Track settles
        p.evaluate("document.querySelector('#hub-picks-body .dx-share-btn').__mark = 1")
        p.wait_for_timeout(3500)                                                   # two decorate ticks: the button is kept, not rebuilt
        assert p.evaluate("(document.querySelector('#hub-picks-body .dx-share-btn')||{}).__mark") == 1
        bw = p.evaluate("document.querySelector('#hub-picks-body .dx-share-btn').getBoundingClientRect().width")
        assert bw < 140, bw                                                        # a chip, not a full-width bar
        assert p.evaluate("getComputedStyle(document.querySelector('#dx-picks .dx-tend h3')).textAlign") in ("left", "start")
        p.locator("#dx-picks").scroll_into_view_if_needed()
        shot(p, "mypicks-tendencies")
        press(p, "#hub-picks-body .dx-share-btn", phone)
        p.wait_for_selector("#dx-share[open] .dx-share-img img")
        share = p.locator("#dx-share").inner_text()
        assert "Public Record" in share and "Forecast saved" in share
        clean(share)
        w = p.evaluate("document.querySelector('#dx-share img').naturalWidth")
        assert w == 1080
        x = p.evaluate("(()=>{const b=document.querySelector('#dx-share .dx-x').getBoundingClientRect();return [b.width,b.height]})()")
        assert x[0] <= 48 and x[1] >= 40                                           # a round close button, not a bar
        shot(p, "share-card")
        press(p, "#dx-share .dx-x", phone)

        # settled: Review this slip
        settle(env)
        p.goto(env.url + "/#/board")
        p.wait_for_selector("#hub-rows tr[data-record]")
        p.goto(env.url + "/#/picks")
        p.wait_for_selector("#hub-picks-body .dx-review-btn", timeout=20000)
        press(p, "#hub-picks-body .dx-review-btn", phone)
        p.wait_for_selector("#hub-picks-body .dx-review table")
        p.wait_for_function("/Rechecked at Track/.test(document.querySelector('#hub-picks-body .dx-review').textContent)", timeout=20000)
        rv = p.locator("#hub-picks-body .dx-review").inner_text()
        assert "model estimate when tracked" in (rv + p.locator("#hub-picks-body .dx-review").evaluate("e=>[...e.querySelectorAll('[data-label]')].map(x=>x.dataset.label).join()")).lower() and "Rechecked at Track" in rv
        assert re.search(r"went your way|went the other way", rv)
        clean(rv)
        no_side_scroll(p)
        p.locator("#hub-picks-body .dx-review").scroll_into_view_if_needed()
        shot(p, "slip-review")
        assert not p.errors, p.errors
    finally:
        c.close()
        b.close()


def test_every_flag_off_leaves_the_page_as_it_was(pw, env, monkeypatch):          # noqa: F811
    for f in ("SCOUT_WB_SLIP_CHECK", "SCOUT_WB_GENIE_SLIP", "SCOUT_WB_TRACK_WATCH", "SCOUT_WB_MYPICKS", "SCOUT_WB_SHARE_CARD"):
        monkeypatch.setenv(f, "0")
    b = pw.chromium.launch()
    try:
        c = b.new_context(viewport=DESK)
        c.route("**/*", lambda r: r.fallback() if r.request.url.startswith((env.url, "data:", "blob:")) else r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden])", timeout=30000)
        p.wait_for_timeout(2000)
        assert p.locator("#dx-slip-studio, #dx-slip-aside, #dx-picks").count() == 0
        assert p.evaluate("typeof window.GraderDistinct") == "object"           # the read-only getter is inert on its own
        assert not p.errors
    finally:
        b.close()

"""swl-1204 in a real browser (Chromium, Playwright), no server: the REAL web/sports/slips.js is served from a fake origin by
page.route, the sports API answers are fixtures (a check answer that names leg 0 withheld, as sports/slips/validate.check
does). A Slip Studio draft saved with an 87.3% chance on a line held since prints no chance after the check, keeps the
line and the refusal text, the saved draft loses the chance (a reload prints none, even before the check answers), and
the unheld leg keeps its 61.0%. Every name / number here is a TEST FIXTURE."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://slips.test"
HELD = {"platform": "underdog", "offer_id": "ud:g1", "record_id": "r1", "forecast_id": "fc-1", "player": "Player G1",
        "team": "H1", "side": "over", "line": 20.5, "stat": "points", "event_ref": "A1 @ H1", "start_utc": "2099-01-01T00:00:00Z",
        "p_win": 0.873, "p_loss": 0.127, "p_push": 0.0, "research_grade": "A"}
FREE = dict(HELD, offer_id="ud:g2", record_id="r2", forecast_id="fc-2", player="Player G2", team="H2", event_ref="A2 @ H2",
            p_win=0.61, p_loss=0.39, research_grade="B")
CHECK = {"ok": False, "action": "rebuild", "mode": "load", "checked_at": "2098-12-31T00:00:00Z",
         "snapshot_at": "2098-12-31T00:00:00Z", "snapshot_id": "ps-x", "withheld": [0],
         "problems": [{"leg": 0, "code": "policy",
                       "text": "Player G1 Points 20.5: not a Grader slip pick now (chance withheld on this held line)"}],
         "current": [None, FREE], "payout": None, "payout_key": None, "joint": None, "entry_check": {"refusals": []}}
POOL = {"league": "nba", "platform": "underdog", "snapshot_at": "2098-12-31T00:00:00Z", "snapshot_id": "ps-x",
        "policy_version": "sp-2", "offers": 2, "eligible": 1, "legs": [FREE], "research_legs": 0,
        "excluded": {"chance withheld on this held line": 1}, "stale_after_s": 1800}
PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body><div id="app"></div>
<script src="/sports/slips.js"></script><script>window.SlipStudio.mount(document.getElementById('app'), {league: 'nba'});</script>
</body></html>"""


@pytest.fixture(scope="module")
def browser():
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:                               # noqa: BLE001 - no browser binary on this machine
            pytest.skip(f"chromium not available: {type(e).__name__}")
        yield b
        b.close()


def _serve(page, hold_check=None):
    js = (ROOT / "web" / "sports" / "slips.js").read_text(encoding="utf-8")

    def handle(route):
        u = route.request.url
        if u.startswith(ORIGIN + "/sports/slips.js"):
            return route.fulfill(status=200, content_type="application/javascript", body=js)
        if "/api/sports/token" in u:
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"token": "t", "exp": 4102444800, "api_base": ""}))
        if "/api/sports/slips/pool" in u:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(POOL))
        if "/api/sports/slips/validate" in u:
            if hold_check is not None:
                hold_check.append(route)                     # answered later (the first paint, before the check)
                return None
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(CHECK))
        if u.rstrip("/") == ORIGIN or u.startswith(ORIGIN + "/?") or u == ORIGIN + "/index.html":
            return route.fulfill(status=200, content_type="text/html", body=PAGE)
        return route.fulfill(status=404, body="")
    page.route("**/*", handle)


def test_held_draft_leg_prints_no_chance_in_the_browser(browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script("""(() => { if (sessionStorage.getItem('seeded')) return; sessionStorage.setItem('seeded', '1');
      localStorage.setItem('ss:ctx', JSON.stringify({league: 'nba', platform: 'underdog', entry_type: 'standard'}));
      localStorage.setItem('ss:draft:nba:underdog', JSON.stringify({legs: %s, entry_type: 'standard'})); })()""" % json.dumps([HELD, FREE]))
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _serve(page)
    page.goto(ORIGIN + "/")
    page.wait_for_selector("#ss-check .ss-problems, #ss-check [role=alert]", timeout=20000)
    page.wait_for_timeout(200)
    draft = page.locator("#ss-draft").inner_text()
    assert "87.3%" not in draft and "Grader shows no chance on this line" in draft, draft
    assert "Player G1" in draft and "20.5" in draft and "chance withheld on this held line" in draft.lower()
    assert "61.0%" in draft                                  # the unheld leg keeps its chance
    assert "All picks hit" not in page.locator("#ss-check").inner_text()   # no joint chance (the server gave none)
    saved = page.evaluate("JSON.parse(localStorage.getItem('ss:draft:nba:underdog'))")
    assert saved["legs"][0].get("chance_withheld") is True and "p_win" not in saved["legs"][0]
    assert saved["legs"][0]["line"] == 20.5 and saved["legs"][1]["p_win"] == 0.61
    # a reload paints the draft before the check answers: the saved chance is gone already
    page.unroute("**/*")
    held = []
    _serve(page, hold_check=held)
    page.reload()
    page.wait_for_selector("#ss-draft .ss-leg", timeout=20000)
    first = page.locator("#ss-draft").inner_text()
    assert "87.3%" not in first and "Grader shows no chance on this line" in first and "61.0%" in first, first
    for r in held:
        r.fulfill(status=200, content_type="application/json", body=json.dumps(CHECK))
    assert not errors, errors
    ctx.close()

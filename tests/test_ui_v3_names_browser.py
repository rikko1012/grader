"""Long player names in the ACTIVE member interface (v3: html[data-ui-v3="1"], /v3/member.css with web/v3/board.css; the legacy
web/upgrade-next.css never applied), in a real browser against the real Handler with fixture data only (no network: the web font
requests fail, as on a phone whose font download fails).

Every sport's fixture players carry long real-world names (CS2 / LoL nicks and multi-word names, NBA, NFL, soccer, tennis; see
tests/v3_names_harness.py). Each check runs on: the board rows (All and the NBA tab), the search results, the player card header (one
long name per sport), the slip legs (CS2, LoL, NBA, NFL, soccer, tennis) and My picks receipts (CS2 legs, the receipts the fixture can
track). Matrix: 320 / 360 / 390 / 414 px with the wide fallback (Verdana or DejaVu Sans widths: what Linux and many Android phones
draw) at 100%, root font size 125% and 150%; the plain fallback (fonts blocked) at 320 and 414; page zoom 125% / 150% at 320 and 390
(a 256 / 213 / 312 / 260 px CSS viewport).

Fails on: a name cut (ellipsis, clipped by its box, off screen), a name crossing other text in its row / leg / receipt / header, a
name not drawn in full, the name's tap target under 44px, or a sideways page scroll. A word broken across two lines is checked where
it no longer happens since v3names-1201 (360px and up at 100%, the card header at 100% on every width); the 320px board / slip and
zoomed narrow screens can still break the longest words ('Antetokounmpo') with the wide font, and are reported, not failed.
V3_NAMES_SHOTS=<folder> keeps a screenshot of each page."""
import os
from pathlib import Path

import pytest

import workspace_api
from tests.test_upgrade_browser import browser, env  # noqa: F401 (fixtures)
from tests.test_expansion_main_board import expansion  # noqa: F401 (fixture)
from tests.workspace_fixture import leg_of
from tests import v3_names_harness as H

SHOTS = Path(os.environ.get("V3_NAMES_SHOTS") or "")
SLIP = ("electroNic", "BrokenBlade", "Sergio Luis Hernandez Ramirez", "Giannis Antetokounmpo", "Shai Gilgeous-Alexander", "Jaxon Smith-Njigba",
        "Trent Alexander-Arnold", "Alejandro Davidovich Fokina")
PICKS = ("electroNic", "w0nderful", "headtr1ck", "Paulo Andre Saraiva Dos Santos")
CARDS = ("Paulo Andre Saraiva Dos Santos", "Sergio Luis Hernandez Ramirez", "Giannis Antetokounmpo", "Jaxon Smith-Njigba", "Trent Alexander-Arnold",
         "Alejandro Davidovich Fokina")


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(200)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


def api(p, method, path, body=None):
    return p.evaluate("""async ([m, path, body]) => { const r = await fetch('/api/upgrade/' + path, {method: m, headers: {'Content-Type': 'application/json'},
      body: body ? JSON.stringify(body) : undefined}); return [r.status, await r.json()]; }""", [method, path, body])


def seed(p, env):
    """Four tracked CS2 receipts through the real track route (two settled), and one line of every sport on the slip."""
    st, doc = api(p, "GET", "board")
    assert st == 200
    r = {(x["player"]["name"], x["offer"]["platform"]): x for x in doc["records"]}
    st, out = api(p, "POST", "track", {"idem": "idem-v3names-0001", "entry_key": "underdog", "entry_type": "standard",
                                      "legs": [leg_of(r[(n, "underdog")]) for n in PICKS]})
    assert st == 200, out
    env.settle(env.by("electroNic"), actual=41.0)
    env.settle(env.by("w0nderful"), actual=30.0)
    workspace_api.store().settle_once()
    H.add_to_slip(p, SLIP)


def check(p, surface, root, unit, expect=(), midword=True):
    m = H.measure(p, root, unit, H.ALL_NAMES)
    assert m["units"], (surface, "nothing measured")
    bad = H.problems(m, expect, midword)
    assert not bad, (surface, m["vw"], bad)
    return m


def board(p, midword, sports=("all", "nba")):
    for sport in sports:
        assert H.sport_tab(p, sport)
        check(p, f"board-{sport}", *H.BOARD, H.ALL_NAMES if sport == "all" else H.SPORT_NAMES[sport], midword)
    H.sport_tab(p, "all")


def surfaces(p, midword, slip_midword, card_midword=True, cards=CARDS):
    board(p, midword)
    H.search(p, "Alexander")
    check(p, "search", *H.BOARD, ("Shai Gilgeous-Alexander", "Nickeil Alexander-Walker", "Trent Alexander-Arnold"), midword)
    H.clear_search(p)
    p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")
    for n in cards:
        H.open_card(p, n)
        check(p, f"card {n}", *H.CARD, (n,), card_midword)
        H.close_card(p)
    p.evaluate("location.hash = '#/slips'")
    p.wait_for_selector("#hub-studio-section:not([hidden]) .u-leg", timeout=20000)
    p.wait_for_timeout(300)
    check(p, "slip", *H.SLIP, SLIP, slip_midword)
    p.evaluate("location.hash = '#/picks'")
    p.wait_for_selector("#hub-picks-section:not([hidden]) #hub-picks-body .u-pick", timeout=20000)
    check(p, "picks", *H.PICKS, PICKS, midword)
    p.evaluate("location.hash = '#/board'")
    p.wait_for_selector("#hub-board-section:not([hidden])", timeout=20000)
    H.board_ready(p)


def opened(browser, env, expansion, monkeypatch, width, font):
    H.rename(env, expansion)
    c, p = H.open_member(browser, env, monkeypatch, {"width": width, "height": 844}, font)
    H.assert_v3(p)
    f = p.evaluate(H.FONT_PROOF)
    if font == "wide":                                          # Verdana / DejaVu Sans letters for every v3 face (an aliased Outfit loads)
        assert f["family"].startswith("Verdana"), f
    else:
        assert f["outfit_loaded"] == 0, f                       # no network: the web font never loads, the system font draws
    seed(p, env)
    return c, p


@pytest.mark.parametrize("font,width", [("wide", 320), ("wide", 360), ("wide", 390), ("wide", 414), ("blocked", 320), ("blocked", 414)],
                         ids=lambda v: str(v))
def test_v3_long_names_read_whole_on_phones(browser, env, expansion, monkeypatch, font, width):
    """real bugs (v3names-1201, measured on origin/main 93950673 before the fix): at 320px with the wide font the board gave
    'Giannis Antetokounmpo' a 55px column (five lines, broken inside words); the slip cut every long name with an ellipsis
    ('Giannis A…', 'Jaxon Smith-Nj…'); the card header cut 'Antetokounmpo' at the screen edge under the watch star; the name's
    tap target was 20-39px tall."""
    c, p = opened(browser, env, expansion, monkeypatch, width, font)
    try:
        wide_ok = width >= 360
        surfaces(p, midword=wide_ok, slip_midword=width >= 390)
        shot(p, f"{font}-{width}")
        if font == "wide":
            for text in ("root125", "root150"):                 # the root font size: v3 sizes names in px, so nothing may change
                H.set_text(p, text)
                H.assert_v3(p)
                board(p, wide_ok, sports=("all",))
            H.set_text(p, "100")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width,zoom", [(320, 1.25), (320, 1.5), (390, 1.25), (390, 1.5)], ids=lambda v: str(v))
def test_v3_long_names_under_page_zoom(browser, env, expansion, monkeypatch, width, zoom):
    """Page zoom (Chrome / Safari text size) narrows the CSS viewport: a 320px phone at 150% lays out at 213px. Nothing is cut, crosses
    other text or scrolls sideways; long words may break inside themselves on these widths (reported by the local matrix)."""
    c, p = opened(browser, env, expansion, monkeypatch, round(width / zoom), "wide")
    try:
        surfaces(p, midword=False, slip_midword=False, card_midword=False, cards=("Giannis Antetokounmpo", "Trent Alexander-Arnold"))
        assert not p.errors, p.errors
    finally:
        c.close()

"""Long player names in the ACTIVE member interface (v3: html[data-ui-v3="1"], /v3/member.css with web/v3/board.css; the legacy
web/upgrade-next.css never applied), in a real browser (Playwright Chromium) against the real Handler with fixture data only.

Every sport's fixture players carry long real-world names (CS2 / LoL nicks and multi-word names, NBA, NFL, soccer, tennis; see
tests/v3_names_harness.py). Matrix: three font modes x four phone widths (320 / 360 / 390 / 414 CSS px), one page per cell
(CI runs 8 of the 12 cells, V3_NAMES_FULL=1 all 12):
  webfont  the real self-hosted Manrope face, with a check it loaded
  blocked  font requests fail (a phone whose font download fails): the system fallback draws
  wide     blocked + Verdana / DejaVu Sans widths for every v3 face (what Linux and many Android phones draw)
and in every cell three text sizes: 100%, then 125% and 150% (page zoom: Chrome / Safari text size lays the page out on a narrower
CSS viewport, 320px at 150% = 213px). The root font size (a desktop browser's font-size setting) at 125% / 150% is checked on the
board too (v3 sizes names in px, so nothing may change).

Surfaces: the board rows (All and the NBA tab), the search results, the player card header (one long name per sport; two under
zoom), the slip legs (CS2, LoL, NBA, NFL, soccer, tennis) and My picks receipts (CS2 legs through the real track route).

Fails on: a name cut (ellipsis, clipped by its box, off screen), a name crossing other text in its row / leg / receipt / header, a
name not drawn in full, the name's tap target under 44px, a sideways page scroll, or a page error. A word broken across two lines
('Antetok' / 'ounmpo': nothing hidden, but it does not read whole) fails at 360px and up at 100% (slip legs: 390px and up) and on the
card header at 100% on every width; at 320px and under page zoom it is reported (V3_NAMES_REPORT=<file> writes every one), not failed.

real bugs (v3names-1201, measured on origin/main 93950673 before the fix): at 320px with the wide font the board gave 'Giannis
Antetokounmpo' a 55px column (five lines, broken inside words); the slip cut every long name with an ellipsis ('Giannis A...', 'Jaxon
Smith-Nj...'); the card header cut 'Antetokounmpo' at the screen edge under the watch star; the name's tap target was 20-39px tall.
V3_NAMES_SHOTS=<folder> keeps a screenshot of each page."""
import json
import os
from pathlib import Path

import pytest

import workspace_api
from tests.test_upgrade_browser import browser, env  # noqa: F401 (fixtures)
from tests.test_expansion_main_board import expansion  # noqa: F401 (fixture)
from tests.workspace_fixture import leg_of
from tests import v3_names_harness as H

SHOTS = Path(os.environ.get("V3_NAMES_SHOTS") or "")
REPORT = os.environ.get("V3_NAMES_REPORT") or ""
SLIP = ("electroNic", "BrokenBlade", "Sergio Luis Hernandez Ramirez", "Giannis Antetokounmpo", "Shai Gilgeous-Alexander", "Jaxon Smith-Njigba",
        "Trent Alexander-Arnold", "Alejandro Davidovich Fokina")
PICKS = ("electroNic", "w0nderful", "headtr1ck", "Paulo Andre Saraiva Dos Santos")
CARDS = ("Paulo Andre Saraiva Dos Santos", "Sergio Luis Hernandez Ramirez", "Giannis Antetokounmpo", "Jaxon Smith-Njigba", "Trent Alexander-Arnold",
         "Alejandro Davidovich Fokina")
ZOOM_CARDS = ("Giannis Antetokounmpo", "Trent Alexander-Arnold")
FONTS = ("webfont", "blocked", "wide")
WIDTHS = (320, 360, 390, 414)
# CI (member-browser-tests, 20-minute limit) runs 8 of the 12 cells: every font at 320 / 390, the wide font at 360 / 414 too (about 4 min).
# V3_NAMES_FULL=1 runs all 12 (about 6 min locally).
CELLS = ([(f, w) for f in FONTS for w in WIDTHS] if os.environ.get("V3_NAMES_FULL") == "1"
         else [(f, w) for f in FONTS for w in (320, 390)] + [("wide", 360), ("wide", 414)])
ZOOMS = (1.25, 1.5)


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


class Cell:
    """One font x width cell: every measurement, failures asserted at the end of the cell, broken words kept for the report."""

    def __init__(self, font, width):
        self.font, self.width, self.text = font, width, "100"
        self.checks, self.fails, self.midword = 0, [], []

    def check(self, p, surface, root, unit, expect=(), midword=True):
        m = H.measure(p, root, unit, H.ALL_NAMES)
        where = (self.font, self.width, self.text, surface, m["vw"])
        self.checks += 1
        if not m["units"]:
            self.fails.append((where, ["nothing measured"]))
            return
        bad = H.problems(m, expect, midword)
        if bad:
            self.fails.append((where, bad))
        if not midword:
            self.midword += [(where, b) for b in H.problems(m) if " midword:" in b]


def board(p, cell, midword, sports=("all", "nba")):
    for sport in sports:
        assert H.sport_tab(p, sport)
        cell.check(p, f"board-{sport}", *H.BOARD, H.ALL_NAMES if sport == "all" else H.SPORT_NAMES[sport], midword)
    H.sport_tab(p, "all")


def surfaces(p, cell, midword, slip_midword, card_midword, cards):
    board(p, cell, midword)
    H.search(p, "Alexander")
    cell.check(p, "search", *H.BOARD, ("Shai Gilgeous-Alexander", "Nickeil Alexander-Walker", "Trent Alexander-Arnold"), midword)
    H.clear_search(p)
    p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")
    for n in cards:
        H.open_card(p, n)
        cell.check(p, f"card {n}", *H.CARD, (n,), card_midword)
        H.close_card(p)
    p.evaluate("location.hash = '#/slips'")
    p.wait_for_selector("#hub-studio-section:not([hidden]) .u-leg", timeout=20000)
    p.wait_for_timeout(300)
    cell.check(p, "slip", *H.SLIP, SLIP, slip_midword)
    p.evaluate("location.hash = '#/picks'")
    p.wait_for_selector("#hub-picks-section:not([hidden]) #hub-picks-body .u-pick", timeout=20000)
    cell.check(p, "picks", *H.PICKS, PICKS, midword)
    p.evaluate("location.hash = '#/board'")
    p.wait_for_selector("#hub-board-section:not([hidden])", timeout=20000)
    H.board_ready(p)


def write_report(cell):
    if not REPORT:
        return
    with open(REPORT, "a", encoding="utf-8") as f:
        f.write(json.dumps({"font": cell.font, "width": cell.width, "checks": cell.checks, "fails": cell.fails, "midword": cell.midword}) + "\n")


@pytest.mark.parametrize("font,width", CELLS, ids=[f"{f}-w{w}" for f, w in CELLS])
def test_v3_long_names_read_whole(browser, env, expansion, monkeypatch, font, width):
    H.rename(env, expansion)
    c, p = H.open_member(browser, env, monkeypatch, {"width": width, "height": 844}, font)
    cell = Cell(font, width)
    try:
        H.assert_v3(p)
        f = p.evaluate(H.FONT_PROOF)
        # the phone card draws its names with its own face since cards-1223 (PGBoardStrong), every other surface with Manrope
        if font == "webfont":                                   # the real face drew the names
            assert f["first"] in ("PGBoardStrong", "Manrope") and f["first_loaded"] >= 1, f
        elif font == "wide":                                    # Verdana / DejaVu Sans letters for every v3 face, and they are wider than plain ones
            assert abs(f["drawn_px"] - f["wide_px"]) <= 0.01 * f["wide_px"] and f["drawn_px"] >= 1.08 * f["plain_px"], f
        else:                                                   # the web font never loads, the system font draws
            assert f["manrope_loaded"] == 0 and f["first_loaded"] == 0, f
        seed(p, env)
        # 100%
        surfaces(p, cell, midword=width >= 360, slip_midword=width >= 390, card_midword=True, cards=CARDS)
        shot(p, f"{font}-{width}-100")
        for text in ("root125", "root150"):                     # root font size: v3 sizes names in px, so nothing may change
            cell.text = text
            H.set_text(p, text)
            H.assert_v3(p)
            board(p, cell, width >= 360, sports=("all",))
        H.set_text(p, "100")
        # 125% / 150% page zoom: the same device width on a narrower CSS viewport
        for z in ZOOMS:
            cell.text = f"zoom{int(z * 100)}"
            p.set_viewport_size({"width": round(width / z), "height": 844})
            p.wait_for_timeout(300)
            H.assert_v3(p)
            surfaces(p, cell, midword=False, slip_midword=False, card_midword=False, cards=ZOOM_CARDS)
            shot(p, f"{font}-{width}-{cell.text}")
        write_report(cell)
        assert not cell.fails, cell.fails
        assert not p.errors, p.errors
    finally:
        c.close()

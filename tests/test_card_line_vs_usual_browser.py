"""lu-1 card in a real browser (real Handler, fixture data, no network). The sport services set doc["line_vs_usual"]; here the card's
/line response gets that block injected on its way to the page (the server code that sets it lives on the sport branches), so this
checks only what the card does with it:
- "Also good to know" opens with the headline on its OWN line (neutral, Not used in the grade, each reason with its source and
  date), outside that list's cap so no existing fact is pushed out; "Behind the grade" lists the headline and each definite reason
  with its source, every one at Weight 0; a hedged reason never shows;
- a block for another line, or none at all, prints nothing (the card is today's);
- both designs, 1440 and a 375px phone, no horizontal scroll, no page error;
- lc-3 item 6: the block and its Why line say "Context only\u2014not used in your grade" (the Why line's marker too, in place of the
  generic "Not used in the grade"); "Weight 0" and the chronological-test note sit only inside the block's closed details element,
  which opens on a tap; item 5: the headline is dated "as of" the latest prior game (2026-11-15 here)."""
import json
import os
import re
from pathlib import Path

import pytest

import line_usual as lu
import workspace_api
from tests.test_upgrade_browser import browser, env, context, open_page, no_h_scroll  # noqa: F401
import server

DESK, PHONE = {"width": 1440, "height": 900}, {"width": 375, "height": 812}
LABEL = "Context only\u2014not used in your grade"
SHOTS = Path(os.environ.get("AUDIT_SHOTS") or "")
LONG = ("Teammate Jonathan Q. Extraordinarilylongname-Smithington is ruled out for this match (left ankle sprain); "
        "the teammate played in 6 of the 6 games behind the usual line")


def block_for(line, shift=3.0, reasons=True):
    prior = [{"event": f"e{i}", "start": f"2026-11-{10 + i:02d}T18:00:00Z", "line": line - shift} for i in range(6)]
    facts = [{"code": "teammate_out", "text": LONG, "source": "NBA injury report", "as_of": "2026-11-29T17:00:00Z"},
             {"code": "minutes_up", "text": "Minutes last 3: 36.0 vs 30.5 in those games", "source": "Box scores", "as_of": "2026-11-28"},
             {"code": "role_up", "text": "He may start tonight", "source": "Team notes"}] if reasons else []
    b = lu.block(line, lu.usual(prior), facts)
    b["headline"] = lu.headline(b)
    return b


def inject(c, mode):
    """mode: 'own' = a block at the card's own line; 'alone' = the same without grade_inputs; 'other' = a block for another line;
    None = untouched."""
    def handle(route):
        resp = route.fetch()
        try:
            doc = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        line = ((doc.get("record") or {}).get("offer") or {}).get("line")
        if mode and isinstance(line, (int, float)):
            doc["line_vs_usual"] = block_for(line if mode in ("own", "alone") else line + 2)
        if mode == "alone":                                       # a soccer / tennis doc: no grade_inputs
            doc.pop("grade_inputs", None)
        route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
    c.route(re.compile(r"/line\?"), handle)


def open_nba_card(c, env, size):
    p = open_page(c, env, "/sports", size)
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
    p.locator("#hub-rows tr[data-record] .h-player").first.click()
    p.wait_for_selector("#hub-detail .h-why", timeout=20000)
    p.wait_for_function("!document.querySelector('#hub-detail .h-detail-loading') || document.querySelector('#hub-detail .h-history-summary')", timeout=20000)
    p.wait_for_timeout(300)
    return p


def card(p):
    return p.evaluate("""() => { const d = document.querySelector('#hub-detail');
      const items = q => [...d.querySelectorAll(q)].map(li => ({text: li.querySelector(':scope > span:last-child').innerText.trim(), sr: li.querySelector('.u-sr')?.textContent || '', cls: li.className, dot: li.querySelector('.h-why-dot')?.title || ''}));
      const also = items('.h-why-also > li'), own = items('.h-why-lvu > li');
      const lvu = d.querySelector('.h-gi-lvu'), det = lvu?.querySelector('details.h-gi-lvu-more');
      return {also, own, lvu: lvu ? lvu.innerText : '', rows: lvu ? lvu.querySelectorAll('li').length : 0, all: d.innerText,
              ctx: lvu?.querySelector('.h-gi-lvu-ctx')?.innerText || '', what: lvu?.querySelector('.h-gi-lvu-what')?.innerText || '',
              det: det ? det.textContent : '', open: det ? det.open : null}; }""")


def ctx_ok(p, got):
    """item 6 on the rendered card: the label on the block, the plain sentence, Weight 0 only inside the closed details, which opens."""
    assert got["ctx"] == LABEL and got["lvu"].count(LABEL) == 1, got["lvu"]
    assert got["what"] == "This line compared with the average closing line of the player\u2019s last 6 games."
    assert "Weight 0" not in got["lvu"] and "chronological" not in got["lvu"] and got["open"] is False      # closed: not shown
    assert got["det"].count("Weight 0") == 1 and "chronological test" in got["det"]
    assert "as of 2026-11-15" in got["lvu"]
    p.locator("#hub-detail details.h-gi-lvu-more > summary").click()
    shown = p.locator("#hub-detail details.h-gi-lvu-more").inner_text()
    assert "Weight 0" in shown and "chronological test" in shown
    no_h_scroll(p)


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_BOARD_H2H", "SCOUT_CLOSING_LINES", "SCOUT_LINE_HISTORY"):
        monkeypatch.setenv(k, "1")


@pytest.mark.parametrize("design", ["previous", "next"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "375"])
def test_card_shows_line_vs_usual_with_definite_reasons_at_weight_0(browser, env, monkeypatch, design, size):
    monkeypatch.delenv("UI_NEXT", raising=False)
    workspace_api.reset()
    c = context(browser, env, size)
    if design == "next":
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    inject(c, "own")
    try:
        p = open_nba_card(c, env, size)
        assert (p.locator("html").get_attribute("data-ui") == "next") == (design == "next")
        got = card(p)
        assert len(got["own"]) == 1, got
        first = got["own"][0]
        assert re.match(r"Line [\d.]+ is 3 above usual [\d.]+ \(avg closing line, last 6\)", first["text"]), got["own"]
        assert "Extraordinarilylongname" in first["text"] and "may" not in first["text"].lower().split()
        assert "(NBA injury report, 2026-11-29)" in first["text"] and "(Box scores, 2026-11-28)" in first["text"]   # source + date, as Behind the grade
        assert not [a for a in got["also"] if a["text"].startswith("Line ")]                        # not inside the capped list
        assert "is-for" not in first["cls"] and "is-against" not in first["cls"]                    # neutral: weight 0
        assert first["text"].count(LABEL) == 1 and "as of 2026-11-15" in first["text"]               # item 6 + 5 on the Why line
        assert "Not used in the grade" not in first["sr"] and first["dot"] in ("", LABEL)
        assert len(got["also"]) <= 4
        assert "LINE VS USUAL" in got["lvu"].upper() and got["rows"] == 3, got["lvu"]               # headline + 2 definite reasons
        assert "NBA injury report" in got["lvu"] and "Box scores" in got["lvu"] and "2026-11-29" in got["lvu"]
        ctx_ok(p, got)
        assert "may start" not in got["all"]
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.locator("#hub-detail .h-gi-lvu").scroll_into_view_if_needed()
            p.screenshot(path=str(SHOTS / f"lvu-{design}-{size['width']}.png"))
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("mode", [None, "other"])
def test_no_block_or_another_lines_block_prints_nothing(browser, env, monkeypatch, mode):
    monkeypatch.delenv("UI_NEXT", raising=False)
    workspace_api.reset()
    c = context(browser, env, PHONE)
    inject(c, mode)
    try:
        p = open_nba_card(c, env, PHONE)
        got = card(p)
        assert not got["lvu"] and not got["own"] and "usual" not in got["all"].lower() and "Line vs usual" not in got["all"]
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("design", ["previous", "next"])
def test_without_grade_inputs_the_card_shows_line_vs_usual_on_its_own(browser, env, monkeypatch, design):
    """soccer / tennis docs carry no grade_inputs: the block is its own small panel with one title, at a 375px phone."""
    monkeypatch.delenv("UI_NEXT", raising=False)
    workspace_api.reset()
    c = context(browser, env, PHONE)
    if design == "next":
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    inject(c, "alone")
    try:
        p = open_nba_card(c, env, PHONE)
        got = card(p)
        sec = p.locator("#hub-detail .h-gi-lvu-only")
        assert sec.count() == 1 and p.locator("#hub-detail .h-gi").count() == 1
        assert sec.inner_text().upper().count("LINE VS USUAL") == 1 and got["rows"] == 3
        assert got["own"] and got["own"][0]["text"].startswith("Line ") and LABEL in got["own"][0]["text"]
        ctx_ok(p, got)
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            sec.scroll_into_view_if_needed()
            p.screenshot(path=str(SHOTS / f"lvu-alone-{design}-375.png"))
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()

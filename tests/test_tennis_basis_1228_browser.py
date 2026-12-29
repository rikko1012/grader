"""Tennis starting probabilities stay separate from verified player results."""
import re
import time

import pytest

import grade_every
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_tennis_baseline_wording_1227 import listing
from tests.test_ui_v3_board_browser import ROW


def open_row(phone, monkeypatch, width, *, model=False, clock=False, legacy=False):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1" if width == 390 else "0")
    now = int(time.time())
    r = listing()
    r["player"].update(id="p1", name="Alexander Zverev", team="Alexander Zverev", opponent="Novak Djokovic")
    r["market"].update(stat_label="Total Games", period_label="Full match")
    r["event"].update(lock_utc=stamp(now+3600), start_utc=stamp(now+3600), teams=["Alexander Zverev", "Novak Djokovic"])
    r["offer"].update(offer_id="e-307fe7079c39236f76803b44", revision="r1", seen_at=stamp(now-1), platform_label="PrizePicks")
    r = grade_every.view(r, now=now)
    r['manual_track'] = False  # A research listing without a manual tracking contract.
    assert r["scout"]["validation"]["label"] == "Research only" and not r["slip_ok"]
    assert r["scout"]["side"] is None and r["scout"]["p_side"] is None and r["scout"]["units"] == 0
    # Existing service-worker tabs can still have a pre-18e1683c2 record.
    # Explicitly test those old responses independently of fresh API output.
    if legacy or model:
        r["scout"].update(side="under", p_side=.51, p_under=.51, p_over=.49, grade="Lean",
                          hold=None, chance_withheld=False, projection=None, ap="usual",
                          validation={"kind": "every_prop", "label": "Tennis baseline",
                                      "detail": "This grade uses the overall tennis rate. Player history is separate from the grade."})
    if model:
        r["scout"].update(projection=22.1, read_rev="model1", ap="model", no_stake=None,
                          forecast_at=stamp(now-2), validation={"kind": "forecast", "label": "Match model"})
    else:
        r["research_sample"] = dict(kind="player", line=22.5, until=(now+90)*1000, avg10=22.9,
                                    l5=dict(n=5, over=2, under=3, push=0), l10=dict(n=10, over=4, under=6, push=0),
                                    l20=dict(n=18, over=10, under=8, push=0))
    seen = []

    def setup(p):
        def send(route):
            if "sport=tennis" not in route.request.url:
                return route.fallback()
            seen.append(time.time())
            if clock:
                r["research_sample"]["until"] = int(time.time()*1000) + 3900
            route.fulfill(status=200, body=board_of([r], sport="tennis", board_at=stamp(now)),
                          content_type="application/json")
        p.route(re.compile(r"/api/upgrade/board\?"), send)

    p = phone(w=width, h=820, theme="dark", path="/#/board?sport=tennis", setup=setup, wait=None)
    block = p.locator(ROW).filter(has_text="Alexander Zverev").first
    block.wait_for(state="visible", timeout=10000)
    return p, block, seen


@pytest.mark.parametrize("width", [320, 390, 1300])
def test_legacy_baseline_is_named_before_and_after_a_side_tap(phone, expansion, monkeypatch, width):  # noqa: F811
    p, block, _ = open_row(phone, monkeypatch, width, legacy=True)
    # A second board paint can replace the row between wait_for() and
    # inner_text(). Inspect the visible badge and its row in the same frame.
    text = p.wait_for_function("""selector => {
        const tr = [...document.querySelectorAll(selector)].find(row =>
            row.innerText.includes('Alexander Zverev'));
        if (!tr) return false;
        const zero = [...tr.querySelectorAll('.pc-stake b, .sc-stake b')].some(
            b => b.getClientRects().length && getComputedStyle(b).visibility === 'visible'
                 && b.innerText.trim() === '0U');
        return zero && tr.innerText;
    }""", arg=ROW, timeout=6000).json_value()
    assert "Baseline" in text and "51.0%" in text and "0U" in text
    if width < 1000:
        assert "Player only" in text and "22.9" in text
        assert block.evaluate("""tr=>{
          const box=s=>tr.querySelector(s).getBoundingClientRect();
          return box('.pc-stake b').right < box('.h-c-scout .pc-n').left;
        }""")
    block.locator(".h-player").first.click()
    detail = p.locator("#hub-decision")
    detail.locator(".v3p-cl").filter(has_text="Tennis baseline").wait_for(timeout=10000)
    for side, value in (("under","51.0%"),("over","49.0%"),("under","51.0%")):
        btn = detail.locator(f'[data-hub="history-side"][data-id="{side}"]')
        if btn.get_attribute("aria-pressed") != "true":
            btn.click()
        detail.locator(".h-dec-chance > b").filter(has_text=value).wait_for(timeout=5000)
        text = detail.inner_text()
        assert "Tennis baseline" in text and "across tennis" in text
        assert "Grader estimate" not in text and "Model grade" not in text
        assert not detail.locator(".v3p-scoutdot, [data-hub='detail-add']").count()
    assert not p.errors


def test_model_estimate_with_same_percent_is_not_a_baseline(phone, expansion, monkeypatch):  # noqa: F811
    p, block, _ = open_row(phone, monkeypatch, 390, model=True)
    assert "Baseline" not in block.inner_text() and "51.0%" in block.inner_text()
    block.locator(".h-player").first.click()
    p.locator("#hub-decision .v3p-cl").filter(has_text="Grader estimate").wait_for(timeout=10000)
    assert "Tennis baseline" not in p.locator("#hub-decision").inner_text()


def test_sample_expires_on_open_board_without_rerequest(phone, expansion, monkeypatch):  # noqa: F811
    p, block, seen = open_row(phone, monkeypatch, 390, clock=True, legacy=True)
    assert "Player only" in block.inner_text() and "22.9" in block.inner_text()
    p.wait_for_function("!document.querySelector('#hub-rows').innerText.includes('Player only')", timeout=7000)
    assert "22.9" not in block.inner_text() and "Baseline" in block.inner_text()
    assert len(seen) == 1 and not p.errors


@pytest.mark.parametrize("width", [320, 390, 1300])
def test_current_unsupported_tennis_row_has_no_sport_prior_on_screen(phone, expansion, monkeypatch, width):
    p, block, _ = open_row(phone, monkeypatch, width)
    text = block.inner_text()
    assert "51.0%" not in text and "Baseline" not in text
    if width < 1000:
        assert "Player only" in text and "22.9" in text
    block.locator(".h-player").first.click()
    detail = p.locator("#hub-decision")
    detail.wait_for(state="visible", timeout=7000)
    text = detail.inner_text()
    assert "51.0%" not in text and "Tennis baseline" not in text
    assert not detail.locator("[data-hub='detail-add']").count() and not p.errors

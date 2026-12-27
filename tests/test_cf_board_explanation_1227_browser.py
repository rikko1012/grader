"""Keep the native CF-1 model decision and the board's displayed Lean amount distinct."""
import json
from pathlib import Path

import pytest

import card_grade_inputs
import grade_every
from tests.test_cal_fit_provenance_stake_1203 import _rec, MARKED, FB
from tests.test_upgrade_browser import browser  # noqa: F401


@pytest.mark.parametrize("ua", ["0", "1"])
def test_lean_board_amount_explains_uncalibrated_chance(browser, monkeypatch, ua):
    monkeypatch.setenv("SCOUT_UNITS_ALL", ua)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    grade_every.reset()
    rec, x = _rec(MARKED, FB)
    raw = {"record": rec, "grade_inputs": card_grade_inputs.sports(x, rec, {}, "nfl")}
    card = json.loads(grade_every.card_body("nfl", "underdog", "offer:1", json.dumps(raw).encode()))
    grade_every.reset()
    assert raw["grade_inputs"]["stake"]["units"] == 0
    assert card["record"]["scout"]["units"] == .5
    assert card["record"]["scout"]["units_model"] == 0
    page = browser.new_page(viewport={"width": 320, "height": 700})
    try:
        source = (Path(__file__).resolve().parents[1] / "web" / "upgrade-cards.js").read_text(encoding="utf8")
        page.evaluate("""async source => {
          const url = URL.createObjectURL(new Blob([source], {type:'text/javascript'}));
          const {panels} = await import(url);
          URL.revokeObjectURL(url);
          const panel = panels({esc:String, sideWord:String});
          window.render = (doc, cx={}) => {
            document.body.innerHTML = panel.grade(doc.record, doc, cx);
            const row = Array.from(document.querySelectorAll('tr')).find(r=>r.querySelector('th').textContent==='Stake');
            return row ? row.querySelector('td').innerText : '';
          };
        }""", source)
        assert "No stake" in page.evaluate("d=>render(d)", raw)
        text = page.evaluate("d=>render(d)", card)
        assert "0.5U" in text and "Lean" in text and "uncalibrated" in text
        assert "No stake" not in text and "0U" not in text
        assert page.evaluate("d=>render(d,{notOffered:true})", card) == ""
        assert "uncalibrated" not in page.evaluate("d=>{d.grade_inputs.line++;return render(d)}", card)
        assert "uncalibrated" not in page.evaluate("d=>{delete d.record.scout.uncalibrated;return render(d)}", card)
        assert "uncalibrated" not in page.evaluate("d=>{d.grade_inputs.sport='nba';return render(d)}", card)
        assert "uncalibrated" not in page.evaluate("d=>{d.record.scout.no_stake='no_edge';return render(d)}", card)
        assert "0U" in page.evaluate("d=>render(d)", raw)
    finally:
        page.close()

"""A sub-tenth gap should never read '0.0 above' or '0.0 below' on the mobile grade panel."""
from pathlib import Path

from tests.test_upgrade_browser import browser  # noqa: F401


def test_behind_grade_near_and_exact_gaps(browser):
    page = browser.new_page(viewport={"width": 320, "height": 678})
    try:
        source = (Path(__file__).resolve().parents[1] / "web" / "upgrade-cards.js").read_text(encoding="utf8")
        page.evaluate("""async source => {
          const url = URL.createObjectURL(new Blob([source], {type:'text/javascript'}));
          const {panels} = await import(url);
          URL.revokeObjectURL(url);
          const panel = panels({esc:String, sideWord:String});
          window.gap = ([projection, line]) => {
            const rec = {offer:{line}, scout:{projection}};
            document.body.innerHTML = panel.grade(rec, {grade_inputs:{}}, {});
            const first = document.querySelector('td');
            return first && first.innerText;
          };
        }""", source)
        for proj in (1.4554, 1.5357, 1.500001, 1.499999):
            text = page.evaluate("gap", [proj, 1.5])
            assert "1.5 vs 1.5" in text and "Within 0.1 of the line" in text
            assert "below" not in text and "above" not in text
        assert page.evaluate("gap", [1.5, 1.5]) == "1.5 vs 1.5"
        assert "0.1 below" in page.evaluate("gap", [1.4, 1.5])
        assert "0.1 above" in page.evaluate("gap", [1.6, 1.5])
        assert "0.5 below" in page.evaluate("gap", [0, .5])
        assert "Within 0.1" in page.evaluate("gap", [1.24, 1.25])
        assert "Within" not in page.evaluate("gap", [1.45, None])
        assert page.evaluate("gap", [None, 1.5]) is None
    finally:
        page.close()

"""cw-1204 post-deploy finding (2026-12-04 14:3xZ, live member check): the classic player page's line tiles (sw-qcard strip)
printed the Grader Over / Under chance on held lines (DeVito 85.5-86.5%, Rattler 88%, Sanders 85.6-86.1%, NBA cap / l10 holds)
while the detail block and ladder already withheld it. The tile must use the same chanceWithheld(q) predicate.
Also: Compare printed 'CONFIDENCE null/5' when a row's confidence object had no score."""
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "sports"


def _tile_block():
    s = (WEB / "app.js").read_text(encoding="utf-8")
    a = s.index('class="sw-qcard"')
    b = s.index("sw-stripbtn next", a)
    return s[a:b]


def test_line_tile_checks_withholding_before_printing_a_chance():
    t = _tile_block()
    assert "chanceWithheld(q)" in t, "the tile strip must ask chanceWithheld(q)"
    assert t.index("chanceWithheld(q)") < t.index('sw-p over'), "withholding is decided before the chance markup"
    held = t[t.index("chanceWithheld(q)"):t.index('sw-p over')]
    assert "%" not in held and "n.over" not in held and "n.under" not in held, "the held branch prints no chance"
    assert 'data-withheld="cw-1204"' in held


def test_compare_confidence_never_prints_null():
    s = (WEB / "compare.js").read_text(encoding="utf-8")
    assert 'field("Confidence", r.conf ? ' not in s
    assert '(r.conf ? " · confidence "' not in s
    assert s.count("r.conf && r.conf.score != null") == 2

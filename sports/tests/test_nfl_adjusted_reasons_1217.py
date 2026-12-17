"""Raw projection guards stay binding when a different adjusted mean is shown."""
import copy

import pytest

from sports.tests.test_nflpa_1216 import _run, _q, _fc, on
from sports.tests.test_qb_workload_1215 import db, run


@pytest.mark.parametrize("stat,po,mu,line,code,direction", [
    ("rush_att", 0., 1.944663, 15.5, "ratio_low", "below"),
    ("rush_att", .1, 5., 15.5, "role_low", "below"),
    ("rush_att", .9, 12., 4.5, "role_high", "above"),
    ("rush_att", 1., 24., 4.5, "ratio_high", "above"),
    ("rec", 0., .287661, 1.5, "certain", "one side"),
])
def test_held_reason_matches_on_signed_and_rebuilt_sheets(on, monkeypatch, stat, po, mu, line, code, direction):
    from sports import sheets

    monkeypatch.setattr(sheets.board_view, "row_summary", lambda *a, **k: {"lines": {}})
    fc = _fc(po, mu, line)
    saved = copy.deepcopy(fc)
    board = _run(stat, fc, [_q(line)])
    q = board["quotes"][0]
    x = q["x"]
    assert q["cal"]["mu0"] == round(mu, 4) and q["cal"]["mu"] != round(mu, 4)
    assert x["b"] == code and x.get("wh") and not x.get("gr") and not x.get("ln")
    assert "original" in x["t"].lower() and direction in x["t"] and "%" not in x["t"]
    assert saved == fc
    for rebuild in (False, True):
        row = copy.deepcopy(board)
        if rebuild:
            for key in ("cal", "x"):
                row["quotes"][0].pop(key)
        row.update(player="P", position="RB", team="A", stat_label=stat, primary=True, capability=None)
        ms, _, _ = sheets.sheet_markets(
            {"markets": [row], "forecasts": {"f1": dict(fc, research_only=True, for_revision=None)}},
            None, "prizepicks", {"nfl:e": {"start_utc": "2026-12-18T01:00:00Z"}}, "2026-12-16T12:05:00Z")
        out = ms[0]["q"][0]
        assert out["ca"]["mu"] == q["cal"]["mu"]
        assert all(out["x"].get(k) == x.get(k) for k in ("b", "t", "wh", "ln", "gr"))


def test_original_guard_still_uses_the_same_threshold_when_adjustment_off(on, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_PA1", "0")
    x = _run("rush_att", _fc(0., 1.944663, 15.5), [_q(15.5)])["quotes"][0]["x"]
    assert x["b"] == "ratio_low" and "under 25%" in x["t"]


@pytest.mark.parametrize("mass,why", [
    ([1 - .287661, .287661, 0.], "unresolved_tail"),
    ([1., 0., 0.], "degenerate_mass"),
    ([.4, .4, .4], None),
])
def test_private_price_exclusion_is_explicit_and_preserves_forecast(run, monkeypatch, mass, why):
    from forecast_feedback import price_fit
    from gradecore import price_law
    from sports.model.fwdrec import _forecast_content

    def attempt(*args):
        return price_law.project(mass, 0, 1.5, [])

    monkeypatch.setattr(price_fit, "attach", attempt)
    run.rec._law_inputs = (None, None, 0)
    assert run.write() == 1
    row = run.read()["rows"][0]["row"]
    if why:
        assert row["price_law_exclusion"] == why and "price_law_error" not in row
        assert run.rec.c["price_law_excluded"] == 1
    else:
        assert row["price_law_error"] == "ValueError" and "price_law_exclusion" not in row
    assert "price_law" not in row and "qb_workload" in row
    assert _forecast_content(row) == _forecast_content({k: v for k, v in row.items() if not k.startswith("price_law")})
    assert run.write() == 0

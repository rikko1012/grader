"""A new CFB shown distribution gets its own member revision, not a new settlement."""
from copy import deepcopy

import pytest

import gen_sports
import grade_every
import slip_quality
import workspace_newsports as web


def _fixture(model="cfb-role-cdf-1"):
    p, x = .4785410504174208, .030179714534547597
    q = 1 - (p + x)
    return {
        "row_id": "n-1",
        "offer": {"sport": "cfb", "platform": "prizepicks", "offer_id": "1", "stat": "rush_att", "scope": "full_game",
                  "line": 13., "revision": "rv", "sides": {"over": {}, "under": {}}, "start": "2026-12-29T19:00:00+00:00",
                  "observed_at": "2026-12-29T00:53:04+00:00", "team": "A", "opponent": "B"},
        "forecast": {"id": "nsf-" + "4" * 32, "version": "ns-base-3", "forecast_at": "2026-12-29T00:43:23+00:00",
                     "p_over": p, "p_under": q, "p_push": x, "projection": 13.5573, "sample": 10, "shown_model": model},
        "identity": {"event_id": "cfb:espn:9", "player_id": "cfb:espn:1"},
        "policy": {"letters": True, "letter": "Lean", "ga": "ga-1", "stake_units": 0.0, "slip_ok": False,
                   "chosen_side": "under", "chosen_p": q / (1 - x)}, "join": {}}


@pytest.mark.parametrize("units", ["0", "1"])
def test_distinct_member_read_same_settlement_no_auto_budget(monkeypatch, units):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    row = _fixture()
    orig = deepcopy(row)
    read = web._record(row, "cfb")
    assert row == orig
    base = row["forecast"]["id"]
    s = read["scout"]
    assert s["read_rev"] != base and s["read_rev"] == web._record(deepcopy(row), "cfb")["scout"]["read_rev"]
    assert web._record(_fixture("cfb-role-1"), "cfb")["scout"]["read_rev"] == base
    assert s["grade"] == "Lean" and s["p_over"] == pytest.approx(.493432708708244)
    assert s["p_push"] == row["forecast"]["p_push"] and s["projection_model"] == "cfb-role-cdf-1"
    assert s["units"] == 0 and s["no_stake"] == "model_zero" and not read["slip_ok"]
    assert slip_quality.source_exclusion(read) == "no_stake"
    assert gen_sports.board_row("cfb", None, read)[0] is None
    assert grade_every.member_row("cfb", read)["scout"]["units"] == 0
    receipt = web.receipt_fields({"rec": read, "row": row}, {"side": "under"}, "cfb", {}, {})
    assert receipt["settle_ref"]["forecast_id"] == receipt["forecast_id"] == base
    row["forecast"].update(p_over=.3, p_under=.65, p_push=.05)
    row["policy"].update(chosen_p=.65 / .95)
    assert web._record(row, "cfb")["scout"]["read_rev"] != s["read_rev"]

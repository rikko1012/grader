"""Sweep 1220 D2: a withheld NFL period sample shows the plain line, never a 0.0 Form.

sports/tests/test_nfl_period_gaps_1220.py proves the research pass leaves the
gapped (pid, period, stat) key out of its series. This checks what the member
board and card then show for that row, against the old flag-off shape.
"""

import json

import workspace_listings as lists
from tests.test_member_inventory_1213 import FIXTURE, ready


def row(scope):
    return ["a-" + scope, FIXTURE + 300, "g", "p", "Anthony Richardson Sr.", "IND", "TEN", "QB",
            "rush_yds", "Rush Yards", scope, 24.5, True, True, 0]


def board(series):
    rows = [row("first_half"), row("full_game")]
    src = {"books": [dict(v=1, league="nfl", at=FIXTURE, rows=rows, book="prizepicks")],
           "research": dict(v=1, at=FIXTURE, league="nfl", series=series)}
    view = lists.build("nfl", None, src, FIXTURE)
    out = {}
    for r in json.loads(view["body"])["records"]:
        card = json.loads(lists.line(view, "prizepicks", r["offer"]["offer_id"])[1])
        out[r["market"]["period"]] = r, card
    return out


FULL = ["4429084", [["2027-03-01", "PHI", 61], ["2027-02-22", "NYG", 53], ["2027-02-15", "HOU", 2],
                    ["2027-02-08", "JAX", 4]],
        dict(model="history-p1", n=4, projection=31.6, through="2027-03-01")]
OLD_HALF = ["4429084", [["2027-02-15", "HOU", 0], ["2027-02-08", "JAX", 0], ["2027-01-20", "LV", 0],
                        ["2027-01-10", "TEN", 0]],
            dict(model="history-p1", n=4, projection=0.0, through="2027-02-15")]


def test_withheld_period_row_is_a_plain_line_and_full_game_keeps_form(monkeypatch):
    ready(monkeypatch)
    k_half, k_full = (lists._binding("nfl", row(s)) for s in ("first_half", "full_game"))
    old = board({k_half: OLD_HALF, k_full: FULL})
    rec, card = old["first_half"]
    assert rec["point_estimate"]["projection"] == 0.0 and rec["history"]["l5"]["n"] == 4

    new = board({k_full: FULL})
    for rec in new["first_half"]:
        rec = rec.get("record", rec)
        assert "point_estimate" not in rec
        assert rec["history"]["avg"] is None and rec["history"]["l5"] is None
        assert rec["scout"]["hold"]["short"] == "Line only" and rec["view_only"]
        assert not any(rec["scout"].get(f) for f in ("p_side", "units", "side", "grade", "projection"))
    assert new["first_half"][1]["history"]["series"] == []
    full, full_card = new["full_game"]
    assert full["point_estimate"] == FULL[2] and full_card["record"]["point_estimate"] == FULL[2]
    assert [g["value"] for g in full_card["history"]["series"]] == [61, 53, 2, 4]

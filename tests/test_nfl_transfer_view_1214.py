"""History from another team remains strictly descriptive on the board and the card."""

import json

import workspace_listings as lists
from tests.test_member_inventory_1213 import FIXTURE, ready


def test_previous_club_form_context_survives_board_and_card(monkeypatch):
    ready(monkeypatch)
    row = [
        "a",
        FIXTURE + 300,
        "g",
        "p",
        "One Player",
        "JAX",
        "PIT",
        "RB",
        "rush_yds",
        "Rush Yards",
        "q1",
        9.5,
        True,
        True,
        0,
    ]
    src = {"books": [dict(v=1, league="nfl", at=FIXTURE, rows=[row], book="underdog")]}
    k = lists._binding("nfl", row)
    log = [["2027-03-01", "DEN", 8], ["2027-02-20", "NYG", 0], ["2027-02-12", "BAL", 15]]
    point = dict(model="history-p1", n=3, projection=7.5, through=log[0][0], previous_clubs_only=True)
    src["research"] = dict(v=1, at=FIXTURE, league="nfl", series={k: ["77", log, point]})
    view = lists.build("nfl", None, src, FIXTURE)
    r = json.loads(view["body"])["records"][0]
    k = ("underdog", r["offer"]["offer_id"])
    card = json.loads(lists.line(view, *k)[1])
    for rec in (r, card["record"]):
        assert rec["point_estimate"] == point and rec["research_only"] and not rec["slip_ok"]
        assert not any(rec["scout"].get(f) for f in ("p_side", "units", "side", "grade", "projection"))

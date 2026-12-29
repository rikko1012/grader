"""Research for verified alternative lines uses the identical approved quote clock."""
from copy import deepcopy

import player_research as research
import workspace_newsports as web
from tests.test_new_sports_prices_1226_web import PP, fixture, get
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_newsports_1211 import board, ns  # noqa: F401


def test_scoped_ladder_games_are_bound_to_a_current_quote(ns, monkeypatch):
    _, _, rid, now = fixture(monkeypatch)
    assert board(ns, "nhl")[0] == 200
    status, card = get(ns, rid)
    assert status == 200
    x = web._SNAP["nhl"]["index"][PP, rid]
    before = deepcopy(card)
    rows = research.for_line(None, card)["series"]
    assert [g["series_id"] for g in rows] == [f"nhl:nhl:{i}" for i in range(1, 6)]
    assert [g["stats"]["shots_on_goal"] for g in rows] == [2, 3, 4, 5, 6]
    assert card == before
    assert not card["record"]["slip_ok"] and card["record"]["scout"]["units"] == 0
    assert research._logs(x, "nhl", now + 39)
    assert not research._logs(x, "nhl", now + 40)
    assert not research._logs(dict(x, until=now), "nhl", now)
    assert not research._logs(dict(x, row=dict(x["row"], period_until=now)), "nhl", now)
    for broken_stop in (None, "tomorrow", True, float("nan"), float("inf")):
        assert not research._logs(dict(x, until=broken_stop), "nhl", now)
        assert not research._logs(dict(x, row=dict(x["row"], period_until=broken_stop)), "nhl", now)
    assert not research._logs(dict(x, price_data=None), "nhl", now)
    for change in ("scope", "player", "duplicate"):
        crossed = deepcopy(x)
        log = crossed["row"]["research_log"]
        if change == "scope":
            log["scope"] = "first_period"
        elif change == "player":
            log["player_id"] = "nhl:nhl:999"
        else:
            log["games"][1] = log["games"][0]
        assert not research._logs(crossed, "nhl", now)
    broken = deepcopy(x)
    broken["price_data"][1][0][1] += 1
    assert not research._logs(broken, "nhl", now)
    assert not research._logs(dict(x, row=dict(x["row"], price_ladder_only=False)), "nhl", now)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    assert not research._logs(x, "nhl", now)

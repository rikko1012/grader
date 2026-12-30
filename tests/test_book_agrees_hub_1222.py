"""ba-1 on the hub / Auto-build surfaces: the web reads the sports service's x, so a book-agreed NBA Underdog side has its letter's stake and
is a slip leg with no web switch. The literal X is what sports/board_view.quote_x gives (sports/tests/test_book_agrees_1222.py)."""
from datetime import datetime, timezone

import pytest

from tests.test_n4_split_push_hub_1203 import X_N4, _ws_doc

NOW = datetime(2026, 12, 3, 21, tzinfo=timezone.utc)
X_BA = dict({k: v for k, v in X_N4.items() if k != "pe"}, gr="A", ba="ba-1", s=-2.0)


@pytest.mark.parametrize("v2", ("0", "1"))
def test_a_ba1_side_is_staked_and_a_slip_leg(monkeypatch, v2):
    import slip_quality
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    monkeypatch.setenv("SLIP_QUALITY_V2", v2)
    doc, m, q = _ws_doc(X_BA)
    m.update(st="rebounds", k="nba:ev1|p1|rebounds|full_game")
    q["p"] = "underdog"
    rec, _ = ws.record_of("nba", doc, m, q, {})
    rec = dict(rec, offer=dict(rec["offer"], seen_at=NOW.isoformat()))       # a price of now: an old one is refused first
    s = rec["scout"]
    assert s["side"] == "over" and s["grade"] == "A" and "no_stake" not in s and s["units"] == 1.0
    plain, _ = ws.record_of("nba", doc, m, dict(q, x=dict(X_N4, pe=True, gr="A")), {})        # an ordinary A: same stake fields
    assert all(s.get(k) == plain["scout"].get(k) for k in ("grade", "units", "units_model", "stake_reason", "no_stake", "p_side"))
    assert slip_quality.exclusion(rec, NOW, None, True) is None
    old, _ = ws.record_of("nba", doc, m, dict(q, x=dict(X_N4)), {})
    old = dict(old, offer=dict(old["offer"], seen_at=NOW.isoformat()))
    assert old["scout"]["no_stake"] == "no_edge" and old["scout"]["units"] == 0
    assert slip_quality.exclusion(old, NOW, None, True) == "no_stake"         # source_exclusion names the 0U before the letter

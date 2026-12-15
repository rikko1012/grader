"""Consumer of the payload verified from real resolver output by the sports-side contract test."""

import json
from pathlib import Path

from workspace_listings import _record


def test_nfl_namesake_history_is_not_a_grade():
    source = Path(__file__).parent / "fixtures/receiver_history_1215.json"
    payload = json.loads(source.read_text(encoding="utf8"))
    when = payload["now"]
    _, card, _ = _record("nfl", "underdog", when, payload["offer"], {}, {"series": payload["series"]}, when)
    assert card["point_estimate"]["projection"] == 19
    assert card["research_only"] and not card["slip_ok"]
    assert all(card["scout"][k] is None for k in ("projection", "p_side", "side", "grade", "units"))

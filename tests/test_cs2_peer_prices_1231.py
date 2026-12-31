"""The Similar response uses historical prices only, including while picks are pending."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

import research_cs2 as R
import research_focus as focus
from tests.test_matchup_board_pair_1231 import GAME, PICK


@pytest.mark.parametrize("state", ("verified", "empty", "pending"))
def test_identical_public_answer_without_loading_current_team_prices(monkeypatch, state):
    def picks(*args, **kw):
        if state == "pending":
            raise sqlite3.OperationalError("fixture interrupted")
        return [PICK] if state == "verified" else []

    monkeypatch.setattr(focus, "_picks", picks)
    monkeypatch.setattr(R, "opponent_rows", lambda _: {"series": [GAME]})
    monkeypatch.setattr(R, "prices", lambda: {123: ("B Team", "A Team", .385)})
    api = SimpleNamespace(_cs2_tonight=lambda *args: pytest.fail("unexpected current team price read"))

    def public():
        raw = focus._peer_doc(api, None, PICK)
        return raw, focus._public(raw, "cs2", "similar", {"player": "other"})

    actual, current = public()
    assert actual["tonight_p"] is None
    original = R.similar
    monkeypatch.setattr(R, "similar", lambda x, data, prices, rows: original(x, data, prices, rows, .72))
    prior, expected = public()
    assert prior["tonight_p"] == .72
    assert json.dumps(current, separators=(",", ":")) == json.dumps(expected, separators=(",", ":"))
    row = current["data"]["rows"][0]
    assert row["win_p"] == .615 and row["maps"] == ["Dust 2", "Mirage"]
    assert row.get("line") == (12.5 if state == "verified" else None)
    assert bool(current["data"].get("archive_pending")) == (state == "pending")

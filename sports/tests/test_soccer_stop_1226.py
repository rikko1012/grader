"""A graceful stop preserves a short-lived work count, never a data receipt."""
import json

import pytest

from sports import expansion_history as history
from sports.tests.test_sg_stability_1120 import _history_env

AT = "2026-12-26T11:03:56Z"
COUNTS = dict(at=AT, member_missing=300, member_markets=1428)


def test_save_real_stop_without_freshening_results(monkeypatch, tmp_path):
    _history_env(monkeypatch, tmp_path, lambda _: history._STOP.update(requested=True))
    monkeypatch.setattr(history, "_STOP", {"requested": False})
    monkeypatch.setattr(history, "now_utc", lambda: "2026-12-26T11:16:00Z")
    monkeypatch.setenv("SPORTS_SOCCER_RECOVERY_1226", "1")
    file = tmp_path / "soccer" / "history-state.json"
    history.atomic_json(file, dict(research=dict(COUNTS, offered="private", extra=10)))
    out = history.collect("soccer", max_requests=12)
    state = json.loads(file.read_text())
    assert out["stopped"] == "sigterm" and "research" not in out and "soccer_pending" not in out
    assert state["soccer_pending"] == COUNTS and "research" not in state
    assert history._soccer_recovery_hint(state) == COUNTS
    assert history.research_budget("soccer", state, 85) == 50
    assert history.research_budget("soccer", state, 61) == 26
    assert history.research_budget("soccer", state, 45) == 15
    assert history.research_budget("tennis", state, 85) == 15
    assert history.research_budget("soccer", dict(state, research={}), 85) == 15
    assert history.research_budget("soccer", dict(state, stopped="other"), 85) == 15
    monkeypatch.setattr(history, "now_utc", lambda: "2026-12-26T11:33:55Z")
    assert history._soccer_recovery_hint(state) == COUNTS
    monkeypatch.setattr(history, "now_utc", lambda: "2026-12-26T11:33:56Z")
    assert not history._soccer_recovery_hint(state)
    assert history.research_budget("soccer", state, 85) == 15


@pytest.mark.parametrize("changes,expected", [
    ({"member_missing": 99}, 30), ({"member_missing": 0}, 15), ({"member_missing": True}, 15),
    ({"member_missing": "300"}, 15), ({"member_markets": 1}, 15), ({"member_markets": 1428.0}, 15),
    ({"at": None}, 15), ({"at": "2026-12-26T11:17:00Z"}, 15), ({"at": "2026-12-26T11:03:56"}, 15)])
def test_qualified_restart_budget_only(monkeypatch, changes, expected):
    monkeypatch.setattr(history, "now_utc", lambda: "2026-12-26T11:16:00Z")
    state = dict(stopped="sigterm", soccer_pending=dict(COUNTS, **changes))
    monkeypatch.setenv("SPORTS_SOCCER_RECOVERY_1226", "1")
    assert history.research_budget("soccer", state, 110) == expected
    monkeypatch.setenv("SPORTS_SOCCER_RECOVERY_1226", "0")
    assert history.research_budget("soccer", state, 110) == 15

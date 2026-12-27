"""One correction pass for previously complete shots-only histories."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import nhl_first_period as period, split_collect, store
from sports.tests.nhl_period_case import fixture
from sports.tests.test_collector_recovery_1226 import EID, NOW, HockeyClient, migrated


def archived(path, monkeypatch, **changes):
    game, boxes, feed, rail, reports = fixture()
    cursor = migrated(path, "nhl", boxes, checked_faces=True, period_checked=True,
                      period_audit=1, period_missing=0)
    state = json.loads(cursor.read_text())
    state[EID].update(changes)
    cursor.write_text(json.dumps(state))
    monkeypatch.setattr(split_collect.splits, "faceoffs", lambda *args: {(1, "4"): 2})
    evidence = period.reconcile(game, feed, rail, reports)
    monkeypatch.setattr(period, "collect", lambda *args: evidence)
    def call(at=NOW, *, remaining=7, games=None):
        client = HockeyClient([game] if games is None else games)
        client.remaining = remaining
        result = split_collect.batch("nhl", None, path, client=client, max_details=1, clock=lambda:at)
        return result, json.loads(cursor.read_text())[EID], client.calls
    return call, cursor, boxes


def test_verified_legacy_success_reopened_one_time(tmp_path, monkeypatch):
    run, cursor, boxes = archived(tmp_path, monkeypatch)
    result, rec, urls = run()
    assert urls and rec["score_checked"] == 1 and rec["score_complete"]
    assert result["period_scoring_pending"] == result["period_scoring_incomplete"] == 0
    saved = cursor.parent / "history.db"
    for b, expected in zip(boxes, [(1, 0, 1), (0, 1, 1), ("void",)*3]):
        fact = store.history(saved, "nhl", b["player_id"])[0]
        assert tuple(period.period_value(b, fact, key) for key in period.SCORING) == expected
    again, state, calls = run(NOW + timedelta(minutes=3))
    assert again["cycle_complete"] and not calls and state == rec


@pytest.mark.parametrize("change", [
    {"reason":"faceoffs_pending"}, {"period_missing":1}, {"period_missing":None},
    {"score_checked":1}, {"verified":0}, {"reason":"unverified_feed"},
    {"period_missing":False}, {"reason":"unlisted"},
])
def test_failed_partial_or_already_seen_preserves_cooldown(tmp_path, monkeypatch, change):
    run, cursor, _ = archived(tmp_path, monkeypatch, **change)
    prior = cursor.read_bytes()
    report, _, calls = run()
    assert not calls and cursor.read_bytes() == prior
    assert report["period_scoring_pending"] == 0


def test_held_by_budget_is_pending_not_checked(tmp_path, monkeypatch):
    run, cursor, _ = archived(tmp_path, monkeypatch)
    prior = cursor.read_bytes()
    report, _, calls = run(remaining=6)
    assert not calls and cursor.read_bytes() == prior
    assert report["period_scoring_pending"] == 1 and not report["cycle_complete"]
    assert run()[1]["score_complete"]


def test_lost_scoring_never_means_zero_or_triggers_an_immediate_retry(tmp_path, monkeypatch):
    run, _, _ = archived(tmp_path, monkeypatch)
    monkeypatch.setattr(period, "collect", lambda *args: {})
    report, state, calls = run()
    assert calls and state["score_checked"] == 1 and not state["score_complete"]
    assert report["period_scoring_incomplete"] == 1
    assert not run(NOW + timedelta(minutes=2))[2]


def test_due_date_goes_first_without_legacy_consuming_detail_budget(tmp_path, monkeypatch):
    run, cursor, _ = archived(tmp_path, monkeypatch)
    before = json.loads(cursor.read_bytes())[EID]
    events = split_collect._inventory(tmp_path/"nhl"/"history.db", "nhl", NOW)
    other = ("nhl:nhl:2025020411", "2025-12-09T22:00:00+00:00", events[0][2])
    monkeypatch.setattr(split_collect, "_inventory", lambda *args: events + [other])
    monkeypatch.setattr(HockeyClient, "get", lambda self, url: self.calls.append(url) or
                        json.dumps({"currentDate":"2025-12-09","games":[],"total":0,"data":[]}))
    report, after, calls = run()
    assert "2025-12-09" in calls[0] and before == after
    assert report["period_scoring_pending"] == 1 and not report["cycle_complete"]

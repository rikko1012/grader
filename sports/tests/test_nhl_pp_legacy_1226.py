"""A shots-only period packet can never satisfy scoring. Skip work, never prices."""
from contextlib import contextmanager
from sports.new_sports import member_research, store
from sports.tests.test_pp_nhl_period_research_1226 import (
    attach, enabled, offer, rows, setup,  # noqa: F401
)
from sports.tests.test_pp_nhl_priority_1226 import _entry


def test_no_full_game_read_for_legacy_scoring_only_quotes(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, fault="legacy")
    seen, original = [], store.history_batch
    @contextmanager
    def reader(**opts):
        with original(**opts) as read:
            def wrapped(path, *args, **kwargs):
                seen.append(path)
                return read(path, *args, **kwargs)
            yield wrapped
    monkeypatch.setattr(store, "history_batch", reader)
    quotes = [offer(k) for k in ("goals", "assists", "points")]
    doc = attach(tmp_path, quotes)
    assert seen == [tmp_path / "splits" / "history.db"]
    assert doc["counts"]["nhl_pp_1p_no_score_packet"] == 3
    assert len(rows(doc)) == 3 and all("research_log" not in r for r in rows(doc))
    seen.clear()
    doc = attach(tmp_path, [*quotes, offer()])
    assert len(rows(doc)) == 4 and rows(doc)[-1]["research_log"]["games"][0][-1] == 1
    assert seen.count(tmp_path / "history.db") == 1


def test_known_zero_is_preserved_and_wrong_role_still_fails(tmp_path, monkeypatch):
    for fault in ("", "role", "duplicate", "revision"):
        path = tmp_path / (fault or "good")
        setup(path, monkeypatch, fault=fault)
        doc = attach(path, [offer("assists")])
        assert not doc["counts"].get("nhl_pp_1p_no_score_packet")
        if fault:
            assert "research_log" not in rows(doc)[0]
        else:
            assert rows(doc)[0]["research_log"]["games"][0][-1] == 0


def test_shots_are_first_among_equally_cold_groups():
    full = [_entry(k, "goals") for k in range(3)]
    late = [_entry(2, "goals", period=True), _entry(2, "assists", period=True),
            _entry(2, "points", period=True), _entry(1, "shots_on_goal", period=True)]
    ordered, _ = member_research._pp_tail(full + late)
    assert ordered == full + late[-1:] + late[:-1]

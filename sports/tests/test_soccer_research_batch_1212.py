"""Soccer research must keep original game logs and read large slates."""
import json

from sports import expansion_squads as squads, expansion_history as hist
from sports.expansion import isolated_database
from sports.tests.test_soccer_history_1203 import _soccer_research_root, PID, RNOW


def test_squad_worker_can_read_same_large_soccer_board_as_publish(tmp_path):
    offer = {"sport": "soccer", "team": "A", "player": "A Player"}
    path = tmp_path / "board.json"
    path.write_text(json.dumps({"offers": [offer], "padding": "x" * 3_300_000}))
    assert squads._board_offers(tmp_path) == [offer]
    path.write_text(json.dumps({"offers": [offer], "padding": "x" * 4_500_000}))
    assert squads._board_offers(tmp_path) == []


def test_complete_player_read_reuses_exact_game_log_and_never_crosses_time(tmp_path, monkeypatch):
    _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    path = isolated_database(tmp_path, "ita.1")
    sig = hist._file_signature(path)
    args = (str(path), sig, PID, "shots", "regulation")
    original = hist._history(*args, RNOW)
    assert len(original) == 6
    hist._history.cache_clear()
    old = hist.store._latest_rows
    queries = []
    def count(*a, **kw):
        queries.append(a[2])
        return old(*a, **kw)
    monkeypatch.setattr(hist.store, "_latest_rows", count)
    hist._EVENTS_ON[0] = True
    try:
        assert "shots" in hist.research_stats(str(path), sig, PID, RNOW)
        assert hist._history(*args, RNOW) == original
        assert hist._history(*args, "2026-11-01T00:00:00Z") == []
        assert hist._history(str(path), sig, "other", "shots", "regulation", RNOW) == []
        assert queries == ["player_id=?", "player_id=? AND stat=?", "player_id=? AND stat=?"]
    finally:
        hist._EVENTS_ON[0] = False
        hist.close_research_readers()
        hist._EVENTS.clear()
        hist._history.cache_clear()
    assert not hist._PLAYER_ROWS


def test_full_player_page_falls_back_to_per_stat_reads(monkeypatch):
    monkeypatch.setattr(hist, "_history_reader", lambda *a: (None, False))
    monkeypatch.setattr(hist.store, "_latest_rows", lambda *a: [{"stat": "goals"}] * 2000)
    assert hist.research_stats("x", (1,), "y", RNOW) == ["goals"]
    assert not hist._PLAYER_ROWS


def test_kickoff_filter_includes_both_limits_and_never_selects_one_of_two():
    matches = [{"start": "2026-12-12T%02d:00:00Z" % h} for h in (8, 9, 11, 13, 14)]
    near = hist.kickoff_filter(matches)
    assert near("2026-12-12T11:00:00Z") == matches[1:4]
    assert near("2026-12-12T11:00:00+02:00") == matches[:3]

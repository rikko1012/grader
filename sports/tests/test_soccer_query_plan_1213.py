"""Keep every league check while bounding research work to the relevant player and competition."""
from contextlib import closing
from sports import expansion as exp, expansion_research as research, expansion_history as history
from sports.tests.test_soccer_history_1203 import _soccer_research_root, PID, RNOW


def test_stat_page_uses_player_lookup_without_changing_results(monkeypatch, tmp_path):
    _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    path = exp.isolated_database(tmp_path, "ita.1")
    with closing(history.store.connect(path, read_only=True)) as con:
        log = []
        con.set_trace_callback(log.append)
        rows = history.store._latest_rows(con, 'stat', 'player_id=?', [PID], RNOW, 2000)
        con.set_trace_callback(None)
        assert len(rows) == 6
        sql = next(q for q in log if 'MAX(revision)' in q)
        plans = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql)]
        assert any("records_player" in detail and "player_id=?" in detail for detail in plans)
        assert history.store._latest_rows(con, 'stat', 'player_id=?', [PID], "2026-11-10", 2000) == []


def test_competition_is_verified_once_per_unchanged_store_each_run(monkeypatch, tmp_path):
    _, offer = _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    offers = [dict(offer, stat=s) for s in ("shots", "goals", "assists", "cards", "goals_assists")]
    monkeypatch.setattr(research.boards, "board", lambda req: (200, {"offers": offers}))
    monkeypatch.setattr(research, "now_utc", lambda: RNOW)
    original, checks = exp.isolated_database, []
    def checked(root, comp):
        checks.append(comp)
        return original(root, comp)
    monkeypatch.setattr(exp, "isolated_database", checked)
    for i in range(2):
        monkeypatch.setattr(research, "RECHECK_S", 0)
        result = research.publish("soccer", budget_s=20)
        assert result['markets'] == 5 and result['with_history'] == 1
        assert checks == ["ita.1"] * (i + 1)


def test_store_replacement_triggers_a_new_isolation_check(monkeypatch, tmp_path):
    import pytest
    _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    safe = research._checked_paths(tmp_path, history)
    path = safe("ita.1")
    assert safe("ita.1") == path
    import sqlite3
    with closing(sqlite3.connect(path)) as con:
        con.execute("UPDATE records SET league='tennis'")
        con.commit()
    with pytest.raises(ValueError, match="another sport"):
        safe("ita.1")


def test_component_and_context_reads_use_one_bounded_reader(tmp_path, monkeypatch):
    _, offer = _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    offers = [dict(offer, stat=s) for s in ("shots", "goals", "assists", "cards", "goals_assists")]
    monkeypatch.setattr(research.boards, "board", lambda req: (200, {"offers": offers}))
    monkeypatch.setattr(research, "now_utc", lambda: RNOW)
    connects, original = [], history.store.connect
    def count(path, read_only):
        assert read_only
        connects.append(path)
        return original(path, read_only=read_only)
    monkeypatch.setattr(history.store, "connect", count)
    result = research.publish("soccer", budget_s=20)
    assert not history._RESEARCH_READERS
    assert result['markets'] == 5 and result['with_history'] == 1
    assert len(connects) == 1

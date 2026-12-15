"""The season summary must not keep seeking back into the wide ledger table."""

from __future__ import annotations

import json

from sports import config, snapshots, spill


def test_summary_only_reads_covering_index_and_matches_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(snapshots, "RESULTS_ROWS", 17)
    rows = []
    # Same timestamp and repeated IDs deliberately exercise the row-sequence tie break.
    for i in range(640):
        status = ("void", "unresolved", "settled", "settled", "settled")[i % 5]
        settled = status == "settled"
        push = i % 11 == 0
        rows.append(
            {
                "forecast_id": f"f{i % 13}",
                "model_version": ("sm-1", "mi-1")[i % 2],
                "event_id": f"nba:{i % 7}",
                "player_id": f"player:{i % 5}",
                "stat": "pts",
                "line": 12.0,
                "settled_at": "2026-11-07T12:00:00Z" if settled else None,
                "forecast_at": "2026-11-06T12:00:00Z",
                "p_over": 0.4,
                "p_under": 0.5,
                "status": status,
                "outcome": ("push" if push else "over" if i % 3 else "under") if settled else None,
                "error": (i % 9 - 4) / 7.0 if settled and i % 17 else None,
                "brier": 0.18 if settled else None,
                "log_loss": 0.68 if settled else None,
                "brier_binary": 0.26 if settled and not push else None,
                "payouts": [{}] * (i % 3),
            }
        )
    plans = []
    execute = spill.Spill.execute

    def trace(self, sql, *args):
        if sql.startswith("SELECT") and "FROM L WHERE mv IS" in sql:
            plan = execute(self, "EXPLAIN QUERY PLAN " + sql, *args).fetchall()
            plans.append((sql, " ".join(row[-1] for row in plan)))
        return execute(self, sql, *args)

    monkeypatch.setattr(spill.Spill, "execute", trace)
    monkeypatch.setenv("SPORTS_LEDGER_COVERING_READS", "0")
    previous = snapshots._ledger_streamed(iter(rows), {"league": "nba"})
    assert any("COVERING" not in plan for _, plan in plans)
    plans.clear()
    monkeypatch.delenv("SPORTS_LEDGER_COVERING_READS")
    actual = snapshots._ledger_streamed(iter(rows), {"league": "nba"})
    assert json.dumps(actual) == json.dumps(previous)
    assert any("SELECT ev, outcome" in sql for sql, _ in plans)
    assert any("SUM(npay)" in sql for sql, _ in plans)
    assert not [(sql, p) for sql, p in plans if "COVERING INDEX L_mv" not in p or "TEMP B-TREE" in p]
    assert not list(tmp_path.rglob("results-ledger-*.db*"))

"""Optional NFL receipt diagnostics carry bounded codes and counts only."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from sports import listed_research as lr, paired_games as worker, listed, pp_slate
from sports.tests.test_nfl_pair_history_1226 import feed, NOW


@pytest.mark.parametrize("case", [
    "ready", "disabled", "reserve", "no_rows", "no_eligible", "identity", "request_limit",
    "match_deadline", "read_deadline", "pack_deadline", "encode_deadline",
    "no_matching_boxes", "payload_limit", "sqlite", "invalid",
])
def test_pair_reason_codes(feed, monkeypatch, case):
    db, rows, series = feed
    clock = [0.]
    left = 1.
    monkeypatch.setenv("SPORTS_NFL_PAIR_BUDGET_1226", "1")
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PAIRED_FORMS", "0")
    elif case == "reserve":
        left = .08
    elif case == "no_rows":
        rows = []
    elif case == "no_eligible":
        rows = rows[:2]
    elif case == "identity":
        rows[0][7] = "K"
    elif case == "request_limit":
        monkeypatch.setattr(worker.contract, "MAX_PAIRS", 1)
    elif case in ("match_deadline", "read_deadline", "pack_deadline", "encode_deadline"):
        obj, attr = {"match_deadline": (worker, "_resolve"), "read_deadline": (worker, "_read"),
                     "pack_deadline": (worker, "_read"), "encode_deadline": (worker.contract, "pack")}[case]
        original = getattr(obj, attr)
        calls = [0]

        def late(*args):
            calls[0] += 1
            if case == "read_deadline":
                clock[0] = .46
            result = original(*args)
            if case != "encode_deadline" or calls[0] == 2:
                clock[0] = .46
            return result

        monkeypatch.setattr(obj, attr, late)
    elif case == "no_matching_boxes":
        db.execute("UPDATE sports_game_games SET ended_at=NULL")
    elif case == "payload_limit":
        monkeypatch.setattr(worker.contract, "MAX_BYTES", 1)
    elif case in ("sqlite", "invalid"):
        def bad(*args):
            raise (sqlite3.Error if case == "sqlite" else ValueError)("private input")

        monkeypatch.setattr(worker, "_read", bad)
    note = {}
    raw = worker.extension(db, rows, series, NOW, left, lr.team, "nfl", {}, (), note)
    assert bool(raw) is (case == "ready")
    assert note["pair_state"] == case
    assert note["pair_elapsed_ms"] == (460 if case.endswith("_deadline") else 0)
    assert all(k.startswith("pair_") and (k == "pair_state" or type(v) is int) for k, v in note.items())
    if case == "ready":
        assert note["pair_budget_ms"] == 450
        assert note["pair_targets"] == note["pair_matched"] == note["pair_verified"] == note["pair_ready"] == 2
        assert "pair_state" not in json.loads(b'{"v":1' + raw)


@pytest.mark.parametrize("case", ["ready", "wire_limit", "expired", "future"])
def test_private_report_only(feed, tmp_path, monkeypatch, case):
    db, rows, series = feed
    db.commit()
    root = tmp_path / "new_sports"
    root.mkdir()
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setenv("SCOUT_PP_COMBINED", "1")
    stamp = NOW - pp_slate.MAX_AGE - 1 if case == "expired" else NOW + (case == "future")
    listed.write(root, "nfl", "prizepicks", dict(book="prizepicks", league="nfl", v=1, rows=rows, at=stamp))
    monkeypatch.setattr(lr, "compute", lambda *a, **kw: series)
    if case == "wire_limit":
        regular = dict(v=1, league="nfl", at=NOW, token="0" * 64, series=series)
        monkeypatch.setattr(lr, "WIRE_LIMIT", len(json.dumps(regular, separators=(",", ":"))) + 5)
    lr.run(root, at=NOW)
    note = json.loads((root / "period-research.json").read_bytes())["leagues"]["nfl"]
    target = root / "listed-nfl-stats.json"
    if case in ("future", "expired"):
        assert note["pair_source"] == case and not target.exists()
    else:
        assert note["pair_state"] == case and note["pair_ready"] == 2
        data = json.loads(target.read_bytes())
        assert data["series"] == series and "pair_state" not in data
        assert ("pair_games" in data) == ("pair_bytes" in note) == (case == "ready")

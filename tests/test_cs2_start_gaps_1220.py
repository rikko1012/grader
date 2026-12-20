"""fix-cs2-1220 DEF-3: an admin-only list of CS2 lines whose platform start differs from the graded (HLTV) match start by
more than an hour. Display, lock and grading are unchanged. Every row below is a LABELLED TEST FIXTURE (no feed is read)."""
from datetime import datetime, timezone

import server
from slip_builder import lock_time


def _feeds(monkeypatch, ud, pp, board):
    monkeypatch.setattr(server.underdog, "_BOARD", {"rows": ud, "at": 0})
    monkeypatch.setattr(server.prizepicks, "_S", dict(server.prizepicks._S, rows=pp))
    monkeypatch.setattr(server, "BOARD", board)


def test_lists_the_platform_three_hours_early_and_only_it(monkeypatch):
    ud = [{"id": f"u{i}", "start": "2026-12-20T11:00:00Z"} for i in range(3)]
    pp = [{"id": "p1", "start": "2026-12-20T14:00:00+00:00"}]
    board = {k: {"match_start": "2026-12-20T14:00:00+00:00", "settle_slug": "hltv-2401203"} for k in ("u0", "u1", "u2", "p1")}
    _feeds(monkeypatch, ud, pp, board)
    out = server.cs2_start_gaps()
    assert out["groups"] == 1 and out["min_gap_h"] == 1.0
    (e,) = out["events"]
    assert e == {"match": "hltv-2401203", "book": "underdog", "book_start": "2026-12-20T11:00+00:00",
                 "graded_match_start": "2026-12-20T14:00+00:00", "gap_h": -3.0, "rows": 3}


def test_small_gaps_missing_or_unreadable_times_are_skipped(monkeypatch):
    ud = [{"id": "a", "start": "2026-12-20T13:30:00Z"}, {"id": "b", "start": None}, {"id": "c", "start": "soon"},
          {"id": "d", "start": "2026-12-20T09:00:00"}]       # no offset = UTC (5 h early): listed
    board = {"a": {"match_start": "2026-12-20T14:00:00Z"}, "b": {"match_start": "2026-12-20T14:00:00Z"},
             "c": {"match_start": "2026-12-20T14:00:00Z"}, "d": {"match_start": "2026-12-20T14:00:00Z", "match_slug": "m-d"}}
    _feeds(monkeypatch, ud, [], board)
    out = server.cs2_start_gaps()
    assert [(e["match"], e["gap_h"]) for e in out["events"]] == [("m-d", -5.0)]


def test_never_breaks_on_a_missing_feed(monkeypatch):
    monkeypatch.setattr(server.underdog, "_BOARD", {})
    monkeypatch.setattr(server.prizepicks, "_S", dict(server.prizepicks._S, rows=None))
    monkeypatch.setattr(server, "BOARD", {})
    assert server.cs2_start_gaps()["events"] == []


def test_lock_rule_unchanged_earlier_time_wins():
    # The diagnostic changes nothing: an Underdog row 3 h early still locks at its own (earlier) start.
    t = lock_time({"start": "2026-12-20T11:00:00Z", "match_start": "2026-12-20T14:00:00+00:00"})
    assert t == datetime(2026, 12, 20, 11, tzinfo=timezone.utc)


def test_in_admin_diagnostics_only():
    from pathlib import Path
    src = Path(server.__file__).read_text(encoding="utf-8")
    route = src[src.index('u.path == "/admin/diagnostics.json"'):src.index('if u.path in ("/content-book"')]
    assert "cs2_start_gaps=cs2_start_gaps()" in route
    for p in (Path(server.__file__).parent / "web").rglob("*.js"):
        assert "start_gaps" not in p.read_text(encoding="utf-8", errors="ignore"), p.name

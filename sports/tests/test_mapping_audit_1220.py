"""svc-1220 (SVC-2 / D3): mapping-audit stops itself at --budget-s and writes what it checked with "complete": false
(the scheduler killed every run at 240 s, so no file was ever refreshed); leagues with the oldest / incomplete file run
first; per-stage seconds are recorded; the checks are unchanged on a complete run; the admin route shows `complete`."""
import json

from sports import mapping_audit, scheduler, snapshots, store
from sports.tests.test_market_view import book
from sports.tests.test_ui_snapshots import built  # noqa: F401 - shared fixture

NOW = "2026-10-23T21:00:00Z"


def _seed(con):
    store.put(con, book("fanduel", "fd:ghost", player_id=None, observed_at="2026-10-23T20:55:00Z"))
    store.put(con, book("betrivers", "br:noev", event_id=None, observed_at="2026-10-23T20:55:00Z"))
    store.put(con, book("fanduel", "fd:wrongteam", team="BOS", observed_at="2026-10-23T20:55:00Z"))


class Mono:
    """A monotonic clock that advances `step` s on every read."""

    def __init__(self, step=1.0):
        self.t, self.step = 1000.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def test_complete_run_is_marked_complete_with_stage_timings(built):
    con = store.connect()
    _seed(con)
    out = mapping_audit.run(con, "nba", now=NOW)
    con.close()
    assert out["complete"] is True and out["stopped_in"] is None
    assert set(out["stage_s"]) >= {"reference", "slate_identities", "slate", "no_game_identities", "no_game_offers"}
    assert out["slate_identities"] >= 1
    assert out["checks"]["player_unresolved"]["count"] == 1 and out["checks"]["event_unresolved"]["count"] == 1
    assert out["no_game_identities"] >= 1


def test_complete_run_counts_match_without_a_deadline(built):
    """The deadline plumbing changes nothing on a run that finishes: same counts / examples as with no clock."""
    con = store.connect()
    _seed(con)
    a = mapping_audit.run(con, "nba", now=NOW)
    b = mapping_audit.run(con, "nba", now=NOW, deadline=10 ** 12, mono=Mono(0.001))
    con.close()
    strip = lambda d: {k: v for k, v in d.items() if k != "stage_s"}   # noqa: E731
    assert strip(a) == strip(b)


def test_spent_budget_writes_an_incomplete_file_instead_of_being_killed(built):
    con = store.connect()
    _seed(con)
    mono = Mono(step=1.0)
    out = mapping_audit.run(con, "nba", now=NOW, deadline=mono.t + 2.5, mono=mono)   # spent inside the run
    con.close()
    doc = json.loads((snapshots.snap_root() / "nba" / "mapping_audit.json").read_text(encoding="utf-8"))
    assert doc["complete"] is False and out["complete"] is False
    assert doc["stopped_in"] in ("reference", "slate_identities", "slate", "no_game_identities", "no_game_offers")
    assert doc["offers_checked"] == out["offers_checked"] and isinstance(doc["stage_s"], dict)


def test_deadline_fires_inside_the_slate_seeks(built, monkeypatch):
    """The slate's per-identity seeks are where a big league spends its time: the deadline must stop them and the file
    must still be written (one-game slate)."""
    calls = []
    real = mapping_audit._Clock.check

    def check(self):
        calls.append(self.current)
        if self.current == "slate":
            raise mapping_audit.Deadline(self.current)
        return real(self)
    monkeypatch.setattr(mapping_audit._Clock, "check", check)
    con = store.connect()
    _seed(con)
    out = mapping_audit.run(con, "nba", now=NOW, deadline=10 ** 12)
    con.close()
    doc = json.loads((snapshots.snap_root() / "nba" / "mapping_audit.json").read_text(encoding="utf-8"))
    assert "slate" in calls and doc["complete"] is False and doc["stopped_in"] == "slate" == out["stopped_in"]
    assert doc["offers_checked"] == 0


def test_league_that_always_spends_the_budget_never_starves_the_other(tmp_path):
    """Oldest as_of first, missing file first; a cut league's partial file moves its as_of on, so the other league goes
    first next run."""
    def write(lg, as_of, complete=True):
        (tmp_path / lg).mkdir(exist_ok=True)
        (tmp_path / lg / "mapping_audit.json").write_text(json.dumps({"as_of": as_of, "complete": complete}),
                                                          encoding="utf-8")
    assert mapping_audit.order(["nba", "nfl"], tmp_path) == ["nba", "nfl"]          # no files: given order
    write("nba", "2026-12-20T01:00:00Z")
    assert mapping_audit.order(["nba", "nfl"], tmp_path) == ["nfl", "nba"]          # no file first
    write("nfl", "2026-12-20T02:00:00Z", complete=False)                            # NFL cut by the deadline
    assert mapping_audit.order(["nba", "nfl"], tmp_path) == ["nba", "nfl"]          # the older NBA first next run
    write("nba", "2026-12-20T03:00:00Z", complete=False)                            # NBA cut too
    assert mapping_audit.order(["nba", "nfl"], tmp_path) == ["nfl", "nba"]          # alternates


def test_index_read_equivalence_holds_with_the_deadline_clock(built):
    """The existing equivalence (test_market_view) with a live, never-expiring deadline clock."""
    from sports.snapshots import _latest, _slate_offers
    con = store.connect()
    _seed(con)
    store.put(con, book("fanduel", "fd:moved", observed_at="2026-10-23T20:50:00Z"))
    store.put(con, book("fanduel", "fd:moved", event_id=None, observed_at="2026-10-23T20:56:00Z"))
    events = {e.event_id: e for _, e, _ in _latest(con, "event", "league = ?", ["nba"], NOW)}
    upcoming = sorted(eid for eid, e in events.items() if (e.start_utc or "") > NOW)
    ref = sorted(rid for rid, o, _m in _slate_offers(con, "nba", upcoming, NOW)
                 if o.availability == "open" and o.event_id in upcoming)
    got = sorted(rid for rid, o in mapping_audit._open_offers(con, "nba", events, NOW,
                                                              mapping_audit._Clock(10 ** 12, Mono(0.001)))
                 if o.event_id is not None)
    con.close()
    assert got == ref and len(ref) >= 1


def test_main_budget_reaches_no_league_once_spent(built, monkeypatch, capsys):
    monkeypatch.setenv("SPORTS_INGEST", "1")
    ticks = iter([0.0, 5.0, 5.0, 5.0, 5.0])
    import time
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks, 99.0))
    res = mapping_audit.main(["nba", "--now", NOW, "--budget-s", "1"])
    assert res == {} and "not reached inside the budget" in capsys.readouterr().out


def test_admin_route_shows_complete(built):
    from sports import api_books
    con = store.connect()
    mapping_audit.run(con, "nba", now=NOW, deadline=0.0, mono=Mono(1.0))             # stopped at once
    con.close()

    class R:
        query = {"league": "nba"}
    _code, body = api_books.admin(R())
    assert body["nba"]["mapping_audit"]["complete"] is False
    assert body["nba"]["mapping_audit"]["stopped_in"] == "reference"


def test_scheduler_passes_a_budget_under_the_kill(monkeypatch):
    monkeypatch.setenv("SPORTS_MEMORY_MB", "2048")
    monkeypatch.delenv("SPORTS_MAPPING_AUDIT_BUDGET_S", raising=False)
    spec = scheduler.default_jobs()["mapping-audit"]
    argv = spec["argv"]
    assert "--budget-s" in argv and float(argv[argv.index("--budget-s") + 1]) + 30 <= spec["timeout_s"]
    assert argv[argv.index("--budget-s") + 1] == str(mapping_audit.BUDGET_S)
    monkeypatch.setenv("SPORTS_MAPPING_AUDIT_BUDGET_S", "0")                        # rollback: no in-child deadline
    assert "--budget-s" not in scheduler.default_jobs()["mapping-audit"]["argv"]


def test_deadline_interrupts_one_slow_statement(built, monkeypatch):
    """Review fix: a single slow read (no clock.check() inside it) is interrupted by SQLite once the deadline passes;
    the file is still written with complete: false instead of the child running into the scheduler's kill."""
    finished = []

    def slow_latest(con, *a, **k):
        con.execute("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 50000000) "
                    "SELECT count(*) FROM c").fetchone()
        finished.append(True)
        return []
    monkeypatch.setattr(snapshots, "_latest", slow_latest)
    con = store.connect()
    mono = Mono(step=1.0)
    out = mapping_audit.run(con, "nba", now=NOW, deadline=mono.t + 1.5, mono=mono)
    con.execute("SELECT 1").fetchone()                                               # handler removed, connection usable
    con.close()
    assert not finished and out["complete"] is False and out["stopped_in"] == "reference"
    doc = json.loads((snapshots.snap_root() / "nba" / "mapping_audit.json").read_text(encoding="utf-8"))
    assert doc["complete"] is False


def test_other_sqlite_errors_are_not_taken_for_the_deadline(built, monkeypatch):
    import sqlite3

    import pytest

    def broken(con, *a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(snapshots, "_latest", broken)
    con = store.connect()
    with pytest.raises(sqlite3.OperationalError):
        mapping_audit.run(con, "nba", now=NOW, deadline=10 ** 12, mono=Mono(0.001))
    con.close()

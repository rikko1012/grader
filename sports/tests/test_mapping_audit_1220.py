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
    assert set(out["stage_s"]) >= {"reference", "slate", "no_game_identities", "no_game_offers"}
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
    assert doc["stopped_in"] in ("reference", "slate", "no_game_identities", "no_game_offers")
    assert doc["offers_checked"] == out["offers_checked"] and isinstance(doc["stage_s"], dict)


def test_incomplete_or_missing_league_goes_first(tmp_path):
    for lg, doc in (("nba", {"as_of": "2026-12-20T01:00:00Z", "complete": True}),
                    ("nfl", {"as_of": "2026-12-20T02:00:00Z", "complete": False})):
        (tmp_path / lg).mkdir()
        (tmp_path / lg / "mapping_audit.json").write_text(json.dumps(doc), encoding="utf-8")
    assert mapping_audit.order(["nba", "nfl"], tmp_path) == ["nfl", "nba"]
    (tmp_path / "nfl" / "mapping_audit.json").write_text(json.dumps({"as_of": "2026-12-20T02:00:00Z"}),
                                                          encoding="utf-8")    # an old file (no field) = complete
    assert mapping_audit.order(["nfl", "nba"], tmp_path) == ["nba", "nfl"]      # the oldest complete file first
    assert mapping_audit.order(["nba", "nfl", "cbb"], tmp_path)[0] == "cbb"     # no file: first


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
    spec = scheduler.default_jobs()["mapping-audit"]
    argv = spec["argv"]
    assert "--budget-s" in argv and float(argv[argv.index("--budget-s") + 1]) + 30 <= spec["timeout_s"]

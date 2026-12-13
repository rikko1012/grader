"""Current slates must still be recorded when historical reads run slowly."""

from contextlib import closing
import pytest
from sports import (
    expansion_forecasts as fc,
    expansion_learning as learn,
    expansion_record_links as links,
    expansion_feedback,
)

NOW = "2026-12-13T16:00:00Z"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.setenv("SOCCER_TENNIS_SETTLE_ROTATION", "1")
    monkeypatch.delenv("SPORTS_EARLY_CAPTURE_1213", raising=False)
    monkeypatch.delenv("SPORTS_QUEUE_READ_1213", raising=False)
    return tmp_path


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("stall", ["settle", "review", "compact", "normal"])
def test_current_capture_always_precedes_a_slow_background_scan(home, monkeypatch, sport, stall):
    clock = [100.0]
    calls = []
    monkeypatch.setattr(learn.time, "monotonic", lambda: clock[0])

    def slow(name):
        def do(*args, budget_s, **kw):
            calls.append(name)
            clock[0] += 22 if name == stall else budget_s
            return {}

        return do

    for module, name, label in (
        (fc, "publish", "publish"),
        (fc, "settle", "settle"),
        (fc, "compact", "forecast_compact"),
        (learn, "compact", "compact"),
        (links, "append_corrections", "links"),
    ):
        monkeypatch.setattr(module, name, slow(label))

    def reviews(c, sport, now, deadline):
        calls.append("review")
        clock[0] += 22 if stall == "review" else max(deadline - clock[0], 0)
        return {}

    def capture(c, sport, now, deadline):
        calls.append("capture")
        assert 3.0 <= deadline - clock[0] <= 7.0
        clock[0] += 1.5
        return {"saved": 1}

    monkeypatch.setattr(learn, "settle_reviews", reviews)
    monkeypatch.setattr(learn, "capture", capture)
    monkeypatch.setattr(expansion_feedback, "run", lambda *a, **kw: {})
    x = learn.cycle(sport, NOW, budget_s=20)
    assert calls[:2] == ["publish", "capture"]
    assert calls.count("capture") == 1 and x["forecasts"]["saved"] == 1
    assert not x["cycle_budget"]["capture_starved"]
    assert x["cycle_budget"]["capture_first"]
    assert x["release_allowed"] is False
    if stall == "normal":
        assert clock[0] == (118.5 if sport == "tennis" else 117.5)
        assert "review" in calls and "settle" in calls
    else:
        assert calls[-1] == stall


def test_queue_uses_covering_keys_and_keeps_exact_review_retirement(home, monkeypatch):
    with closing(fc.connect("soccer")) as c:
        c.execute("CREATE TABLE checked(event_key TEXT PRIMARY KEY, at TEXT)")
        # Revisions, later starts, old unreviewed events and a later
        # revision carrying the only review of an old event.
        for i in range(302):
            event = "T" + str(i)
            for j in [0, 1]:
                k = event + "r" + str(j)
                start = NOW if j else "2026-11-03T10:00:00Z"
                c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (k, "a", "eng.1", event, start, "{}"))
                if i % 3 and j:
                    for n in (0, 1):
                        c.execute("INSERT INTO reviews VALUES(?,?,?,?)", (k + str(n), k, NOW, "{}"))
            if i % 5:
                c.execute("INSERT INTO checked VALUES(?,?)", ("eng.1|" + event, "2026-11-15T00:00:00Z"))
        c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", ("late", "x", "eng.1", "late", NOW, "{}"))
        c.commit()
        monkeypatch.setenv("SPORTS_QUEUE_READ_1213", "0")
        a = [tuple(r) for r in fc._settle_queue(c, NOW)]
        trace = []
        c.set_trace_callback(trace.append)
        monkeypatch.delenv("SPORTS_QUEUE_READ_1213")
        b = [tuple(r) for r in fc._settle_queue(c, NOW)]
        c.set_trace_callback(None)
        assert a == b and len(b) == 50
        assert all(r[1] != "late" for r in b)
        assert not any("JOIN forecasts f ON f.id=v.forecast_id" in q for q in trace)
        q = next(q for q in trace if "INDEXED BY forecast_events" in q)
        plan = " ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q))
        assert "COVERING INDEX forecast_events" in plan
        assert "COVERING INDEX reviews_forecast" in plan
        assert "COVERING INDEX sqlite_autoindex_forecasts_1" in plan
        c.execute("DELETE FROM reviews")
        monkeypatch.setattr(fc, "SETTLE_EVENTS", 600)
        assert len(fc._settle_queue(c, NOW)) == 302


def test_queue_traces_progress_in_both_directions(home):
    with closing(learn.connect("tennis")) as c:
        for i in range(258):
            key = "e" + str(i % 117)
            start = NOW if i % 7 == 0 else "2026-11-01T00:00:00Z"
            c.execute(
                "INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?)",
                (str(i), "atp", key, "p", "aces", "full_game", start, NOW, "{}"),
            )
            if i % 6 == 0:
                c.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?)", ("atp|" + key, "x", NOW))
        from sports import expansion_queue as queue

        old = c.execute(
            """SELECT DISTINCT p.competition,p.event_id,coalesce(g.checked_at,'') AS last_check
        FROM predictions p LEFT JOIN progress g ON g.event_key=p.competition||'|'||p.event_id
        WHERE p.start_at<? ORDER BY last_check,p.event_id LIMIT 100""",
            (NOW,),
        ).fetchall()
        plan = " ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + queue.REVIEWS, (NOW,)))
        assert "COVERING INDEX prediction_event" in plan and "COVERING INDEX prediction_cohort" in plan
        assert [tuple(r) for r in c.execute(queue.REVIEWS, (NOW,))] == [tuple(r) for r in old]


def test_clock_budget_metrics(home):
    x = fc.settle("tennis", now=NOW, budget_s=0)
    assert x["queued"] == x["visited"] == x["added"] == 0
    assert x["queue_s"] >= 0


def test_a_later_connection_failure_keeps_the_committed_count(home, monkeypatch):
    import sqlite3

    state = {"calls": 0}
    real = learn.connect

    def open_one(sport):
        state["calls"] += 1
        if state["calls"] == 2:
            raise sqlite3.OperationalError("review connection")
        return real(sport)

    monkeypatch.setattr(learn, "connect", open_one)
    monkeypatch.setattr(learn, "capture", lambda *a: {"saved": 4})
    monkeypatch.setattr(learn, "compact", lambda *a, **kw: {})
    monkeypatch.setattr(expansion_feedback, "run", lambda *a, **kw: {})
    monkeypatch.delenv("SCOUT_SETTLED_FEEDBACK", raising=False)
    data = learn.cycle("soccer", NOW)
    assert data["forecasts"] == {"saved": 4}
    assert "review connection" in data["reviews"]["error"]
    assert data["upkeep"]["quality"] == {"state": "awaiting_trials"}
    assert not data["release_allowed"]


def test_bad_capture_open_does_not_drop_review_step(home, monkeypatch):
    import sqlite3

    real = learn.connect
    state = []

    def open_db(sport):
        state.append(1)
        if len(state) == 1:
            raise sqlite3.OperationalError("capture connection")
        return real(sport)

    monkeypatch.setattr(learn, "connect", open_db)
    monkeypatch.setattr(learn, "settle_reviews", lambda *a: {"added": 4})
    monkeypatch.setattr(learn, "compact", lambda *a, **kw: {})
    data = learn.cycle("soccer", NOW)
    assert "capture connection" in data["forecasts"]["error"]
    assert data["reviews"] == {"added": 4}
    assert data["cycle_budget"]["stages"]["capture"]["open_failed"]
    assert data["cycle_budget"]["capture_starved"]
    assert not data["release_allowed"]

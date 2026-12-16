"""Busy slates must not silently starve calibration or settlement."""
import time

import pytest

from sports import (
    expansion_feedback as feedback,
    expansion_forecasts as fc,
    expansion_learning as learn,
    expansion_record_links as links,
    expansion_review_worker as review,
    opportunity_expansion as exp,
    pregame_calibration as forward,
)
from sports.tests.test_expansion_queue_1213 import NOW, home  # noqa: F401


def schedule(monkeypatch, sport, *, published=True, fail=False, remaining=16):
    clock = [100.0]
    calls = []
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def install(module, name, tag):
        def job(*a, **kw):
            calls.append(tag)
            if tag == "publish":
                return {"published": 3} if published else {"error": "offline"}
            if tag == "settle":
                clock[0] = 120 - remaining
            if tag == "feedback":
                clock[0] += 22
            return {"ok": 1}
        monkeypatch.setattr(module, name, job)

    for module, name, tag in (
        (fc, "publish", "publish"), (review, "settle", "settle"),
        (fc, "compact", "compact"), (learn, "compact", "learn_compact"),
        (learn, "settle_reviews", "review"), (links, "append_corrections", "links"),
        (feedback, "run", "feedback"), (learn, "capture", "current"),
    ):
        install(module, name, tag)

    def collect(which, at, deadline):
        calls.append("forward")
        assert (which, at) == (sport, NOW)
        if fail:
            raise OSError("cold disk")
        if deadline <= clock[0]:
            return {"state": "deferred"}
        assert deadline <= 120
        clock[0] += .8
        return {"state": "saved"}

    monkeypatch.setattr(forward, "capture", collect)
    result = learn.cycle(sport, NOW, budget_s=20)
    assert result["release_allowed"] is False
    assert result["forecasts"]["ok"] == result["published_reviews"]["ok"] == 1
    return calls, result


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_forward_receipts_survive_slow_maintenance(home, monkeypatch, sport):
    monkeypatch.delenv("SPORTS_EARLY_FORWARD_1216", raising=False)
    calls, result = schedule(monkeypatch, sport)
    assert calls[:5] == ["publish", "current", "settle", "forward", "compact"]
    assert calls.count("forward") == 1
    assert result["upkeep"]["pg04_forward"]["state"] == "saved"
    assert result["cycle_budget"]["stages"]["pg04_forward"]["seconds"] == .8
    assert result["reviews"] == {"ok": 1}


@pytest.mark.parametrize("case", ["rollback", "legacy", "tight", "unpublished", "failed"])
def test_primary_capture_and_settlements_have_priority(home, monkeypatch, case):
    if case == "rollback":
        monkeypatch.setenv("SPORTS_EARLY_FORWARD_1216", "0")
    if case == "legacy":
        monkeypatch.setenv("SPORTS_EARLY_CAPTURE_1213", "0")
    calls, result = schedule(monkeypatch, "tennis", published=case != "unpublished",
                             fail=case == "failed", remaining=1 if case == "tight" else 16)
    if case == "unpublished":
        assert "forward" not in calls and "pg04_forward" not in result["upkeep"]
    elif case == "failed":
        assert result["upkeep"]["pg04_forward"] == {"state": "error", "reason": "OSError"}
        assert calls.count("forward") == 1 and calls.index("forward") < calls.index("feedback")
    else:
        assert calls[-1] == "forward" and calls.count("forward") == 1
        assert result["upkeep"]["pg04_forward"]["state"] == "deferred"


def batch(monkeypatch, root, *, single=False, reason="opportunity settlement budget",
          elapsed=.26, paused=False):
    t = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: t[0])
    seen = []
    checked = [str(i) for i in range(22)]
    # Only some references have an outcome, not necessarily in checked order.
    reviews = [("tennis", str(i), 3, 10, "played") for i in [20, 7, 2, 1]]
    folder = exp.single_offer.journal(root) if single else root

    def stall(*a, **kw):
        t[0] += elapsed
        raise TimeoutError(reason)

    def lookup(directory, sport, now, **opts):
        assert directory == root and opts["single"] == single
        return reviews, checked

    def write(directory, rows=(), outcomes=(), *, checked=(), **kw):
        assert directory == folder
        if rows:
            seen.append("new")
            return {"forecast": 1}
        assert 0 < kw["budget"] <= .25
        assert 0 < len(checked) <= 8
        assert list(outcomes) == [r for r in reviews if r[1] in checked]
        seen.extend(checked)
        return {"paused": "disk_reserve"} if paused else {"settled": len(outcomes)}

    monkeypatch.setattr(exp, "observe", stall)
    monkeypatch.setattr(exp, "_reviews", lookup)
    monkeypatch.setattr(exp.op, "write", write)
    monkeypatch.setattr(exp, "_outputs", lambda *a, **kw: ["fresh"])
    options = {"single": True, "budget": .55} if single else {}
    return seen, lambda: feedback._opportunity_step(stall, root, "tennis", {}, options)


@pytest.mark.parametrize("single", [True, False])
def test_rollback_recovers_only_a_bounded_prefix_then_current_input(tmp_path, monkeypatch, single):
    monkeypatch.delenv("SPORTS_REVIEW_RETRY_1216", raising=False)
    seen, run = batch(monkeypatch, tmp_path, single=single)
    result = run()
    assert seen == [str(i) for i in range(8)] + ["new"]
    assert (result["settled"], result["forecast"], result["retry_checked"]) == (3, 1, 8)
    assert result["deferred_checks"] == 14


def test_disk_floor_prevents_new_captures(tmp_path, monkeypatch):
    seen, run = batch(monkeypatch, tmp_path, paused=True)
    assert run()["paused"] == "disk_reserve" and "new" not in seen


@pytest.mark.parametrize("case", ["kickoff", "switch", "expired", "other"])
def test_never_replay_an_expired_prediction(tmp_path, monkeypatch, case):
    if case == "switch":
        monkeypatch.setenv("SPORTS_REVIEW_RETRY_1216", "0")
    seen, run = batch(monkeypatch, tmp_path, elapsed=1 if case == "expired" else .3,
                      reason="kickoff during capture" if case == "kickoff" else "opportunity settlement budget")
    if case == "other":
        monkeypatch.setattr(exp, "observe", lambda *a: {})
    with pytest.raises(TimeoutError):
        run()
    assert seen == []


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_real_sqlite_rollback_and_next_cycle_retire_every_reference_once(home, monkeypatch, sport):
    """Abort the first real write mid-batch, then let the normal queue resume."""
    from contextlib import closing
    from datetime import datetime, timezone
    import json
    import sqlite3

    op = exp.op
    root = exp.boards.root(sport)
    root.mkdir(exist_ok=True, parents=True)
    monkeypatch.setattr(op, "MIN_FREE", 0)
    monkeypatch.setenv("SPORTS_REVIEW_RETRY_1216", "1")
    at = time.time() - 3600
    with closing(sqlite3.connect(root / op.FILE)) as journal, closing(
            sqlite3.connect(root / "forecasts.db")) as store:
        op._schema(journal)
        store.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY,payload TEXT)")
        store.execute("CREATE TABLE reviews(forecast_id TEXT,payload TEXT)")
        for i in range(15):
            native = f"f{i}"
            ref = op.digest([sport, native])
            journal.execute("INSERT INTO pairs VALUES(?,?,?,?,?,?,?)",
                            (native.encode(), sport, ref, at+i, at-60, b"body", "receipt"))
            journal.execute("INSERT INTO pending VALUES(?,?,?,?,?)",
                            (ref, sport, at+i, 0, json.dumps(native)))
            store.execute("INSERT INTO forecasts VALUES(?,?)",
                          (native, json.dumps(dict(id=native, sport=sport))))
            known_at = datetime.fromtimestamp(at+42+i, timezone.utc).isoformat()
            store.execute("INSERT INTO reviews VALUES(?,?)", (native, json.dumps(dict(
                forecast_id=native, actual=i, participation=["played"], known_at=known_at, result_ids=[i]))))
        journal.commit()
        store.commit()

    tick = [50.]
    original = op._resolve

    def slow(*args):
        tick[0] += .033  # 8 reads use the .25s slot, abort on the ninth.
        return original(*args)

    monkeypatch.setattr(time, "monotonic", lambda: tick[0])
    monkeypatch.setattr(op, "_resolve", slow)
    result = {}
    feedback._opportunities(root, sport, {}, result)
    assert result["opportunity"]["retry_checked"] == 8
    with closing(op.reader(root)) as con:
        assert con.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 8
        assert con.execute("SELECT COUNT(*) FROM pending WHERE checked=0").fetchone()[0] == 7
    assert exp.observe(root, sport, {})["settled"] == 7
    assert not op.due(root, sport)
    with closing(op.reader(root)) as con:
        assert con.execute("SELECT count(*), count(DISTINCT ref) FROM results").fetchone() == (15, 15)
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 15
        for actual, available, observed in con.execute("SELECT actual, available, observed FROM results"):
            assert available == pytest.approx(at+42+actual, rel=0, abs=.00001)
            assert observed > available

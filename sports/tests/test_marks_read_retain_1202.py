"""mr-1 (Codex 2026-12-02): a transient read failure of a league's grade_marks.json never replaces the last verified
marks with {}. Retained marks are served for at most MARKS_RETAIN_S, the read is retried at most once per MARKS_RETRY_S
per league (coalesced), a legitimately empty snapshot still replaces the old marks, and Track refuses with a retry
while a shown letter cannot be checked against verified marks. Every name, line and probability is a TEST FIXTURE."""
import json
import os
import pathlib
import threading
import time

import pytest

from sports import grade_rules, picks, snapshots, store
from sports.tests import slip_world as w

M1 = {"r1": {"gr": "B", "ln": "over", "mr": 1}}
M2 = {"r2": {"gr": "A", "ln": "under", "b": "side"}}


@pytest.fixture(autouse=True)
def _root(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 0.05, raising=False)   # raising=False: the repro also runs on main
    grade_rules._MARKS.clear()
    getattr(grade_rules, "_FAIL", {}).clear()
    yield tmp_path
    grade_rules._MARKS.clear()
    getattr(grade_rules, "_FAIL", {}).clear()


_T = [time.time()]


def _write(root, body, raw=False):
    p = root / "nba" / "grade_marks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(body if raw else json.dumps(body), encoding="utf-8")
    os.replace(tmp, p)                                    # the snapshot writer's own pattern
    _T[0] += 5
    os.utime(p, (_T[0], _T[0]))                           # a new mtime on any clock
    return p


class _Lock:
    """Make reads (and optionally stats) of grade_marks.json fail like a Windows sharing violation; counts attempts."""

    def __init__(self, monkeypatch, stat=False):
        self.on, self.reads, self.stats = False, 0, 0
        real_read, real_stat = pathlib.Path.read_text, pathlib.Path.stat
        me = self

        def rd(path, *a, **k):
            if path.name == "grade_marks.json":
                me.reads += 1
                if me.on:
                    raise PermissionError(32, "The process cannot access the file (test)")
            return real_read(path, *a, **k)

        def st(path, *a, **k):
            if path.name == "grade_marks.json":
                me.stats += 1
                if me.on and stat:
                    raise PermissionError(32, "The process cannot access the file (test)")
            return real_stat(path, *a, **k)
        monkeypatch.setattr(pathlib.Path, "read_text", rd)
        monkeypatch.setattr(pathlib.Path, "stat", st)


def _expire():
    for lg, c in list(grade_rules._MARKS.items()):
        grade_rules._MARKS[lg] = (c[0] - grade_rules.MARKS_CHECK_S - 1, c[1], c[2])


def _backoff():
    time.sleep(grade_rules.MARKS_RETRY_S + 0.02)


# ----------------------------------------------------------------------------------------- transient failure -> retain
def test_repro_a_locked_read_during_a_replace_never_drops_the_marks(_root, monkeypatch):   # main: {} until next build
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    assert grade_rules.letter_for("nba", "r1", "over", "B") == "Lean"
    _write(_root, {"marks": M1})                          # the next build (same marks), replaced under a locked reader
    lk.on = True
    _expire()
    assert grade_rules.marks("nba") == M1
    lk.on = False
    _expire()
    time.sleep(0.1)
    assert grade_rules.letter_for("nba", "r1", "over", "B") == "Lean"   # main: 'B' - the mark lost until the next build


@pytest.mark.parametrize("on_stat", [False, True])
def test_a_locked_file_keeps_the_last_verified_marks_then_recovers(_root, monkeypatch, on_stat):
    lk = _Lock(monkeypatch, stat=on_stat)
    _write(_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1 and grade_rules.marks_status("nba") == "ok"
    _write(_root, {"marks": M2})                          # the next build, replaced while a reader is locked out
    lk.on = True
    _expire()
    assert grade_rules.marks("nba") == M1                 # never {} (main dropped every mark here until the next build)
    assert grade_rules.marks_status("nba") == "retained"
    assert grade_rules.letter_for("nba", "r1", "over", "B") == "Lean"
    lk.on = False
    _backoff()
    assert grade_rules.marks("nba") == M2 and grade_rules.marks_status("nba") == "ok"   # recovered: the new build


def test_a_malformed_file_keeps_the_last_verified_marks_until_a_good_one(_root):
    _write(_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1
    for bad in ("{", '{"marks": [1, 2]}', "[1]", "\x00garbage"):
        _write(_root, bad, raw=True)
        _expire()
        _backoff()
        assert grade_rules.marks("nba") == M1 and grade_rules.marks_status("nba") == "retained", bad
    _write(_root, {"marks": M2})
    _backoff()
    assert grade_rules.marks("nba") == M2 and grade_rules.marks_status("nba") == "ok"


def test_a_valid_empty_snapshot_replaces_the_old_marks(_root):
    _write(_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1
    _write(_root, {"marks": {}})
    _expire()
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "ok"
    _write(_root, {"marks": M1})
    _expire()
    assert grade_rules.marks("nba") == M1
    _write(_root, {"built_at": "x"})                      # a snapshot that publishes no marks at all
    _expire()
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "ok"


def test_a_missing_file_is_still_an_empty_verified_answer(_root):
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "ok"


def test_no_previous_snapshot_and_a_failed_read_is_unavailable_then_recovers(_root, monkeypatch):
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    lk.on = True
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "unavailable"
    lk.on = False
    _backoff()
    assert grade_rules.marks("nba") == M1 and grade_rules.marks_status("nba") == "ok"


def test_retained_marks_never_outlive_the_freshness_rule(_root, monkeypatch):
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1
    _write(_root, {"marks": M2})                          # a new build the locked reader cannot read
    lk.on = True
    _expire()
    assert grade_rules.marks("nba") == M1
    monkeypatch.setattr(grade_rules, "MARKS_RETAIN_S", 0.0)          # the verified read is now older than the rule
    _backoff()
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "unavailable"
    assert grade_rules.MARKS_RETAIN_S == 0.0 and picks.STALE_S == 25 * 60


def test_concurrent_callers_coalesce_into_one_retry_per_interval(_root, monkeypatch):
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 5.0)
    _write(_root, {"marks": M2})
    lk.on = True
    _expire()
    lk.reads = 0
    bar, got = threading.Barrier(64), []

    def run():
        bar.wait()
        for _ in range(20):
            got.append(grade_rules.marks("nba") == M1 and grade_rules.letter_for("nba", "r1", "over", "B") == "Lean")
    ts = [threading.Thread(target=run) for _ in range(64)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert lk.reads == 1 and all(got) and len(got) == 1280   # 1,280 reads of the marks, ONE attempt on the file
    lk.on = False
    grade_rules._FAIL["nba"]["next_try"] = 0.0               # the interval passes
    bar2, got2 = threading.Barrier(64), []

    def run2():
        bar2.wait()
        got2.append(grade_rules.marks("nba"))
    ts = [threading.Thread(target=run2) for _ in range(64)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert lk.reads == 2 and all(g == M2 for g in got2) and grade_rules.marks_status("nba") == "ok"


def test_other_leagues_are_untouched_by_one_leagues_failure(_root, monkeypatch):
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    p = _root / "nfl" / "grade_marks.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"marks": M2}), encoding="utf-8")
    assert grade_rules.marks("nba") == M1
    _write(_root, {"marks": M2})
    lk.on = True
    _expire()
    assert grade_rules.marks("nba") == M1 and grade_rules.marks_status("nba") == "retained"
    lk.on = False
    assert grade_rules.marks("nfl") == M2 and grade_rules.marks_status("nfl") == "ok"


# ----------------------------------------------------------------------------------------- Track
@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


def _item(rid, f, **kw):
    return dict({"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
                 "shown": {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}, "surface": "board"}, **kw)


def test_track_refuses_with_a_retry_while_a_shown_letter_cannot_be_verified(_root, monkeypatch, con):
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    rid, f = legs["h1"]
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": {rid: {"gr": "B", "ln": "over", "mr": 1}}})
    assert picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)["record_id"] == rid   # verified marks: checked
    _write(_root, {"marks": {rid: {"gr": "B", "ln": "over"}}})          # the next build, locked out
    lk.on = True
    _expire()
    with pytest.raises(picks.Refused) as e:                          # retained marks are not current
        picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)
    assert e.value.code == "stale" and "try again" in e.value.text
    rec = picks.check(con, _item(rid, f), now=w.NOW)                 # no letter shown: nothing to verify, recorded
    assert rec["grade_shown"] is None and rec["displayed"]["p_over"] == f.p_over
    lk.on = False
    _backoff()
    rec = picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)   # recovered
    assert rec["record_id"] == rid


def test_track_with_no_marks_file_is_unchanged(_root, con):
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    rid, f = legs["h1"]
    rec = picks.check(con, _item(rid, f, grade="B"), now=w.NOW)      # no snapshot published: today's behaviour
    assert rec["record_id"] == rid

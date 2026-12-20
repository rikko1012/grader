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
from sports.tests.bounded_threads import wave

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

    def run(i):
        return [grade_rules.marks("nba") == M1 and grade_rules.letter_for("nba", "r1", "over", "B") == "Lean"
                for _ in range(20)]
    got = [g for gs in wave(run, 64, deadline_s=60) for g in gs]          # timed barrier, one deadline
    assert lk.reads == 1 and all(got) and len(got) == 1280   # 1,280 reads of the marks, ONE attempt on the file
    lk.on = False
    grade_rules._FAIL["nba"]["next_try"] = 0.0               # the interval passes
    got2 = wave(lambda i: grade_rules.marks("nba"), 64, deadline_s=60)
    # the one due retry reads M2; callers arriving while it runs get the retained M1 without waiting
    assert lk.reads == 2 and all(g in (M1, M2) for g in got2) and M2 in got2
    assert grade_rules.marks("nba") == M2 and grade_rules.marks_status("nba") == "ok"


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
    from sports import board_view
    monkeypatch.setattr(board_view, "scout_models", lambda: ("sm-1", "mi-1", f.model_version))   # the letter reads marks
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": {rid: {"gr": "B", "ln": "over", "mr": 1}}})
    assert picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)["grade_shown"] == "Lean"   # verified marks
    _write(_root, {"marks": {rid: {"gr": "B", "ln": "over"}}})          # the next build, locked out
    lk.on = True
    _expire()
    with pytest.raises(picks.Refused) as e:                          # retained marks are not current
        picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)
    assert e.value.code == "updating" and "try again" in e.value.text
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


# ----------------------------------------------------------------------------------------- review wf_3b98c9e7-1a1
def test_track_judges_the_letter_on_the_one_read_it_checks(_root, monkeypatch, con):   # status-then-verify gap
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    rid, f = legs["h1"]
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": {rid: {"gr": "B", "ln": "over", "mr": 1}}})
    grade_rules.marks("nba")                                         # G1 verified, cache fresh: status 'ok' now
    real_held = picks.held_quote

    def held(*a, **k):                                               # between any status check and letter_for:
        _write(_root, {"marks": {}})                                 # G2 published, its read locked, cache expired
        lk.on = True
        _expire()
        return real_held(*a, **k)
    monkeypatch.setattr(picks, "held_quote", held)
    from sports import board_view
    monkeypatch.setattr(board_view, "scout_models", lambda: ("sm-1", "mi-1", f.model_version))
    with pytest.raises(picks.Refused) as e:                          # never verified against the retained G1
        picks.check(con, _item(rid, f, grade="Lean"), now=w.NOW)
    assert e.value.code == "updating"


def test_a_letter_the_marks_never_touch_is_recorded_during_a_failure(_root, monkeypatch, con):   # parity nit
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    rid, f = legs["h1"]
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    grade_rules.marks("nba")
    grade_rules.withheld("nba", rid)                     # cw-1204 (main after mr-1): Track checks the withholding mark;
    _write(_root, {"marks": M2})                         # its cache is fresh here
    lk.on = True
    _expire()
    lk.stats = lk.reads = 0
    rec = picks.check(con, _item(rid, f, side="under", grade="B"), now=w.NOW)   # not the lean side: no marks needed
    assert rec["grade_not_recorded"] == "B"              # recorded during the failure, never refused with 'updating'
    # main after mr-1: the as-shown record (as_shown_at_track) reads the marks once per Track for its stake reason - ONE
    # attempt on the file, which fails and serves the retained marks; never more than one stat + one read per check
    assert lk.stats <= 1 and lk.reads <= 1


def test_a_concurrent_successful_retry_never_turns_retained_marks_into_empty(_root, monkeypatch):   # fast-path race
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    grade_rules.marks("nba")
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 0.0)
    stop, bad = threading.Event(), []
    end = time.monotonic() + 10                                      # bounded however the threads fare

    def reader():
        while not stop.is_set() and time.monotonic() < end:
            d = grade_rules.marks("nba")
            if d != M1:
                bad.append(d)

    def flipper():
        try:
            for _ in range(400):
                try:
                    _write(_root, {"marks": M1})                     # same marks, new build each time
                except PermissionError:
                    pass                                             # Windows: a reader held the file during replace
                lk.on = not lk.on
                _expire()
                time.sleep(0.0005)
        finally:
            stop.set()
    wave(lambda i: flipper() if i == 16 else reader(), 17, deadline_s=30, barrier=False)   # 16 readers + 1 flipper
    assert not bad, bad[:3]


def test_a_slow_failing_read_never_queues_every_caller(_root, monkeypatch):   # convoy
    lk = _Lock(monkeypatch)
    _write(_root, {"marks": M1})
    grade_rules.marks("nba")
    _write(_root, {"marks": M2})
    real = pathlib.Path.read_text

    def slow_fail(path, *a, **k):
        if path.name == "grade_marks.json":
            lk.reads += 1
            time.sleep(1.0)
            raise PermissionError(32, "test")
        return real(path, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", slow_fail)
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 0.1)
    _expire()
    lk.reads = 0
    grade_rules.marks("nba")                                         # the first failure: retained from now on
    lk.reads = 0
    grade_rules._FAIL["nba"]["next_try"] = 0.0                       # a retry is due

    def run(i):                                                      # all 20 arrive (timed barrier) while one attempt is due
        t0 = time.monotonic()
        assert grade_rules.marks("nba") == M1
        return time.monotonic() - t0
    took = sorted(wave(run, 20, deadline_s=30))                      # run alone: timing is not graded under other load
    assert lk.reads == 1 and took[-1] >= 0.9 and took[-2] < 0.5, (lk.reads, took[-3:])   # one attempt; nobody else waits


def test_one_leagues_slow_read_never_blocks_another_league(_root, monkeypatch):   # per-league locks
    _write(_root, {"marks": M1})
    p = _root / "nfl" / "grade_marks.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"marks": M2}), encoding="utf-8")
    real = pathlib.Path.read_text

    def slow(path, *a, **k):
        if path.parent.name == "nba":
            time.sleep(2.0)
        return real(path, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", slow)
    t = threading.Thread(target=lambda: grade_rules.marks("nba"), daemon=True)
    t.start()
    time.sleep(0.05)
    t0 = time.monotonic()
    assert grade_rules.marks("nfl") == M2 and time.monotonic() - t0 < 1.0  # never behind the 2 s nba read
    t.join(10)
    assert not t.is_alive()


@pytest.fixture(scope="module")
def slipjs():
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    web = pathlib.Path(__file__).resolve().parents[2] / "web"
    r = subprocess.run(["node", str(pathlib.Path(__file__).with_name("ui_slip_copy_retry_test.js")), str(web)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_slip_copy_retries_an_updating_leg_and_names_one_still_refused(slipjs):   # slip copy silent drop
    assert slipjs["recovers"]["text"].startswith("2 of 2 picks tracked") and slipjs["recovers"]["calls"] == [["r1", "r2"], ["r1"]]
    assert slipjs["still"]["text"].startswith("1 of 2 picks tracked") and "1 pick not tracked: Grader is updating" in slipjs["still"]["text"]
    assert slipjs["other"]["calls"] == [["r1", "r2"]] and slipjs["other"]["text"].startswith("1 of 2 picks tracked")
    t = slipjs["retry_throws"]["text"]                               # review wf_4ab14450-6cd: never "not tracked" for all
    assert t.startswith("1 of 2 picks tracked") and "1 pick not tracked: the retry did not reach Grader (HTTP 503)" in t
    t = slipjs["retry_other"]["text"]
    assert t.startswith("1 of 2 picks tracked") and "1 pick not tracked: Grader refused them on the retry" in t


class _SecondLookCleared(dict):
    """_FAIL whose 2nd get() of the league returns None: a concurrent success popped it between two looks."""
    def __init__(self, rec):
        super().__init__(nba=rec)
        self.n = 0

    def get(self, k, d=None):
        self.n += 1
        return dict.get(self, k, d) if self.n == 1 else None


def test_retained_marks_never_become_empty_when_a_concurrent_success_clears_the_failure(_root, monkeypatch):
    """Deterministic version of the fast-path race (the thread test above does not fail on bf3590b8; this one does)."""
    now = time.time()
    grade_rules._MARKS["nba"] = (now - 20, 1, M1)                    # verified 20 s ago (stale), retained
    rec = {"next_try": now + 60, "error": "PermissionError", "retained_since": now - 5, "first_at": now - 5}
    monkeypatch.setattr(grade_rules, "_FAIL", _SecondLookCleared(rec))
    assert grade_rules.marks("nba") == M1


def test_the_retention_bound_is_the_tracking_freshness_rule():
    assert grade_rules.MARKS_RETAIN_S == picks.STALE_S == 25 * 60   # unpatched defaults stay tied

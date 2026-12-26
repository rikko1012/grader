"""Cache-only startup observations, persisted comparison data and delivery during the full-check grace period."""
import json
import sys
import threading
from types import SimpleNamespace

import pytest

import site_watch as sw
from tests.test_market_evidence_1226 import board, drop
from tests.test_member_watch_1226 import summary, private
from tests.test_site_watch_1223 import alone
from tests.test_site_watch_outside_1223 import hub, out

# Previous full observation, then launch 217 seconds later. No member data.
PREVIOUS = 1798275449.95
BOOT = PREVIOUS + 217
NBA, SOCCER = "coverage_nba", "coverage_soccer"


def observe(st, t, sample):
    item = sw._coverage({"coverage": {"nba": sample}}, st["mem"], max(0, t - BOOT), t)[NBA]
    st["seen"][NBA] = [item.level, None, item.note]
    return item.level, sw.update(st, {NBA: item}, t)


@pytest.mark.parametrize("loss", ["history", "projections", "decisions"])
@pytest.mark.parametrize("transition", ["direct", "cold", "empty", "empty_loss"])
@pytest.mark.parametrize("restart", [False, True])
def test_all_matched_samples_disappear_with_identical_alarm_across_launch(loss, transition, restart):
    st = sw.fresh_state()
    assert observe(st, PREVIOUS, summary(*board(), at=PREVIOUS)) == ("good", [])
    evidence = st["mem"]["member_boards"]["nba"]
    old = json.dumps(evidence["samples"], sort_keys=True)
    if transition != "direct":
        first = {"state": "waiting"} if transition == "cold" else summary(at=BOOT + 60)
        if transition == "empty_loss":
            first["counts"]["missing"] = 20
        assert observe(st, BOOT + 60, first)[0] == ("wrong" if transition == "empty_loss" else "unknown")
        assert json.dumps(evidence["samples"], sort_keys=True) == old
    matched = board()
    for row in matched:
        drop(row, loss)
    for offset in (360, 660):
        t = BOOT + offset
        if restart:
            st = sw._loaded(json.loads(json.dumps(st)), t)
        level, events = observe(st, t, summary(*matched, at=t))
        assert level == "wrong"
        assert events == ([("wrong", NBA)] if offset == (360 if transition == "empty_loss" else 660) else [])
        assert "private-" not in json.dumps(st)


def test_two_verified_empty_generations_can_still_retire_a_slate():
    st = sw.fresh_state()
    observe(st, PREVIOUS, summary(*board(), at=PREVIOUS))
    for offset, level in ((60, "unknown"), (360, "off")):
        assert observe(st, BOOT + offset, summary(at=BOOT + offset)) == (level, [])
    mem = st["mem"]["member_boards"]["nba"]
    assert all(not mem.get(k) for k in ("markets", "samples", "forecasts", "nonempty", "empty"))
    assert not st["open"]


def seed(monkeypatch, now):
    monkeypatch.setattr(sw.time, "time", lambda: now[0])
    monkeypatch.setenv("RENDER_GIT_COMMIT", "new-release")
    st = sw.state()
    st.update(looked_at=PREVIOUS, looks=600, boot={"since": PREVIOUS - 7200, "commit": "previous-release"})
    st["counts"] = {"preserve": 7}
    st["seen"]["nba_board"] = ["good", None, "unrelated observation"]
    assert observe(st, PREVIOUS, summary(*board(), at=PREVIOUS)) == ("good", [])
    broken = sw.Seen("wrong", None, "not indexed 1", still=True)
    st["seen"][SOCCER] = list(broken)
    assert sw.update(st, {SOCCER: broken}, PREVIOUS) == []
    assert sw.save()
    sw.reset()
    monkeypatch.setitem(sys.modules, "grade_every", SimpleNamespace(enabled=lambda: True, _OUT={}))
    srv = SimpleNamespace(STATS={"since": BOOT})
    return srv


def bad_soccer(t, wait):
    assert wait == 18.0
    data = summary(*board(), at=t)
    data["counts"]["not_indexed"] = 1
    return {"soccer": data}


def test_early_coverage_does_not_refresh_full_check_clear_other_rows_or_do_repairs(monkeypatch):
    now = [BOOT]
    srv = seed(monkeypatch, now)
    assert not sw.boot(srv, BOOT)
    for name in ("gather", "repair", "due_repairs", "read_sports", "_read_checks_doc"):
        monkeypatch.setattr(sw, name, lambda *a: pytest.fail("startup called a full service check"))
    monkeypatch.setattr(sw, "_board_totals", bad_soccer)
    now[0] = BOOT + 60
    sw._startup_coverage(srv, now[0])
    assert sw.state()["open"][SOCCER]["first"] == PREVIOUS and not sw.public(now=now[0])["wrong"]
    sw.reset()
    now[0] = BOOT + 360
    sw._startup_coverage(srv, now[0])
    sw.reset()
    report = sw.status(360, now[0])
    assert report["looks"] == 600 and report["look_age_s"] == 577 and report["starting"]
    assert report["wrong"][0]["id"] == SOCCER and report["wrong"][0]["read_s"] == 0
    assert sw.state()["seen"]["nba_board"] == ["good", None, "unrelated observation"]
    assert sw.state()["counts"] == {"preserve": 7}
    assert not sw.state()["repairs"] and not sw.state()["restarts"]
    assert "private-" not in json.dumps(sw.public(360, now[0]))


def test_startup_uses_only_graded_caches_and_preserves_old_high_water(monkeypatch):
    now = [BOOT + 60]
    srv = seed(monkeypatch, now)
    calls = []
    monkeypatch.setattr(sw, "_board_totals", lambda t, wait: calls.append(t) or {"nba": {"state": "waiting"}})
    before = sw.state()["mem"]["member_boards"]["nba"]["samples"]
    with monkeypatch.context() as m:
        m.delitem(sys.modules, "grade_every")
        sw._startup_coverage(srv, now[0])
    assert not calls
    for flag in ("SCOUT_MEMBER_COVERAGE", sw.FLAG):
        with monkeypatch.context() as m:
            m.setenv(flag, "0")
            sw._startup_coverage(srv, now[0])
            assert not calls
    sw._startup_coverage(srv, now[0])
    assert calls == [now[0]]
    assert sw.state()["mem"]["member_boards"]["nba"]["samples"] == before


@pytest.mark.parametrize("warm,first,checks", [(0, 300, [60]), (173, 480, [60, 360]),
                                              (9999, 1500, [60, 360, 660, 960, 1260])])
def test_startup_pass_uses_existing_thread_and_keeps_full_deadline(monkeypatch, warm, first, checks):
    clock, partial, full = [BOOT], [], []
    srv = SimpleNamespace(STATS={"since": BOOT})
    monkeypatch.setattr(sw, "boot", lambda s: None)

    def early(s, now):
        partial.append(round(now - BOOT))
        clock[0] += 2
        if len(partial) == 1:
            raise RuntimeError("one bad cache")

    def complete(s):
        full.append(round(clock[0] - BOOT))
        monkeypatch.setenv(sw.FLAG, "0")

    def sleep(seconds):
        assert 0 < seconds <= 300
        clock[0] += seconds

    monkeypatch.setattr(sw, "_startup_coverage", early)
    monkeypatch.setattr(sw, "look", complete)
    monkeypatch.setattr(sw.traceback, "print_exc", lambda: None)
    sw.forever(srv, lambda: clock[0] - BOOT >= warm, sleep, lambda: clock[0])
    assert partial == checks and full == [first]


@pytest.mark.parametrize("age,starting,deliver", [(60, True, True), (1300, True, False), (60, False, False)])
def test_recent_coverage_read_alone_can_deliver_during_a_slow_start(hub, age, starting, deliver):
    hub.doc = hub.inside({SOCCER: (1800, 300, 1, age), "nba_board": (1800, 300, 1, 60)}, age=1500, starting=starting)
    hub.look()
    assert any("Soccer" in message for message in hub.titles()) == deliver
    assert not any("NBA" in message for message in hub.titles())
    assert any("watch inside" in message.lower() for message in hub.titles()) == (not starting)


def test_timeout_does_not_overlap_or_consume_a_previous_result(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []
    def collect(t):
        calls.append(t)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return {"captured": t}

    monkeypatch.setattr(sw.member_coverage, "collect", collect)
    try:
        assert sw._board_totals(BOOT, wait=0.01) == {}
        assert entered.wait(2)
        assert sw._board_totals(BOOT + 300, wait=0.01) == {}
        assert calls == [BOOT]
    finally:
        release.set()
    worker = sw._side("member-coverage")
    worker.thread.join(2)
    assert not worker.thread.is_alive()
    assert sw._board_totals(BOOT + 600) == {"captured": BOOT + 600}
    assert calls == [BOOT, BOOT + 600] and worker.thread is None


@pytest.mark.parametrize("elapsed,retry", [(2, True), (45, False)])
def test_previous_read_uses_the_same_bounded_full_wait(monkeypatch, elapsed, retry):
    calls, timer = [], [0.0]
    side = sw._side("member-coverage")
    side.thread = object()

    def read(fn, wait):
        calls.append(wait)
        if len(calls) == 1:
            side.thread = None
            timer[0] += elapsed
            return {"value": {"old": True}}
        return {"value": {"current": True}}

    monkeypatch.setattr(sw.time, "monotonic", lambda: timer[0])
    monkeypatch.setattr(side, "read", read)
    assert sw._board_totals(BOOT) == ({"current": True} if retry else {})
    assert calls == ([45, 43] if retry else [45])


def test_slow_start_can_confirm_from_disk_without_reporting_full_health(monkeypatch, hub):
    now = [BOOT]
    srv = seed(monkeypatch, now)
    monkeypatch.setattr(sw, "_board_totals", bad_soccer)
    now[0] = BOOT + 1260
    sw._startup_coverage(srv, now[0])
    sw.reset()
    hub.now = now[0]
    hub.doc = sw.public(up_s=1260, now=hub.now)
    assert hub.doc["starting"] and hub.doc["look_age_s"] > out.STOPPED_S
    assert hub.doc["wrong"][0]["read_s"] == 0
    hub.look(wait=0)
    assert len(hub.titles()) == 1 and "Soccer" in hub.titles()[0]
    assert not any("private-" in str(v) for v in hub.writes)
    hub.doc = sw.public(up_s=1260, now=hub.now)
    hub.look()
    assert len(hub.mails) == 1

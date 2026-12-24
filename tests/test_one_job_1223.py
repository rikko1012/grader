"""Dec 23, 2026: the site ran out of memory three times, each time while two helper jobs were at their peak together. One helper job
at a time (membudget.take_turn) and admission by the memory nothing can take back. Samples are the live container's own minutes."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import membudget as mb

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 4295.0


def mem(anon, total=None, inactive=0.0, **detail):
    return {"container_limit_mb": LIMIT, "container_mb": total or anon + inactive, "container_anon_mb": anon,
            "container_detail_mb": dict(detail, inactive_file=inactive)}


@pytest.fixture
def anon(monkeypatch):
    now = {"mb": 2000.0}
    monkeypatch.setattr(mb, "process_memory", lambda: mem(now["mb"]))
    return now


# ------------------------------------------------------------------------------------------ admission
@pytest.mark.parametrize("at, total, held, inactive, peak", [
    ("15:32:04", 4294.8, 3346.8, 912.2, 578), ("15:36:24", 4295.0, 3487.0, 789.3, 350), ("16:06:52", 4295.0, 3310.1, 964.0, 578),
    ("16:21:40", 4294.9, 3690.3, 579.0, 350), ("16:24:46", 4294.9, 3859.0, 405.3, 350)])
def test_the_minutes_that_let_jobs_start_beside_a_full_container_refuse_now(monkeypatch, at, total, held, inactive, peak):
    m = mem(held, total, inactive)
    got = mb.worker_headroom(m, peak)
    assert not got["allowed"] and got["reason"] == "memory pressure" and got["headroom_mb"] < peak
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "0")
    assert mb.worker_headroom(m, peak)["allowed"], at                    # what the live site did that minute


def test_a_full_file_cache_does_not_refuse_a_job_and_shared_memory_counts():
    assert mb.worker_headroom(mem(2000.0, 4290.0, 100.0), 578)["allowed"]          # 2.2 GB of cache the kernel gives back
    assert mb.worker_headroom(mem(LIMIT * .88 - 578), 578)["allowed"]
    assert not mb.worker_headroom(mem(LIMIT * .88 - 577), 578)["allowed"]
    assert not mb.worker_headroom(mem(LIMIT * .88 - 578, shmem=20), 578)["allowed"]


def test_a_repeatable_job_ends_above_ninety_percent(monkeypatch):
    assert not mb.must_yield(mem(3859.0)) and mb.must_yield(mem(3878.7))          # 16:24:46 and 16:26:50
    assert not mb.must_yield({}) and not mb.must_yield({"container_limit_mb": LIMIT, "container_mb": 4290})
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "0")
    assert not mb.must_yield(mem(3878.7))


# ------------------------------------------------------------------------------------------ the turn
def test_one_job_runs_the_other_waits_and_the_state_says_so(anon):
    a = mb.take_turn("learning", 500)
    assert a.how == "turn" and mb.take_turn("lol-build", 400, now=time.time()) is None
    st = mb.jobs()
    assert st["learning"]["state"] == "running" and st["lol-build"]["state"] == "waiting" and st["lol-build"]["reason"] == "learning"
    a.release()
    b = mb.take_turn("lol-build", 400)
    assert b.how == "turn"
    b.release()
    st = mb.jobs()
    assert st["learning"]["state"] == "idle" and st["learning"]["last"]["how"] == "turn" and st["lol-build"]["runs"] == 1


def test_switched_off_everything_starts_as_before(anon, monkeypatch):
    monkeypatch.setenv("SCOUT_ONE_JOB", "0")
    anon["mb"] = 4200.0
    assert [mb.take_turn(n, 500).how for n in ("a", "b")] == ["free", "free"] and mb.jobs() == {}


def test_no_room_waits_and_starts_once_there_is(anon):
    anon["mb"] = 3400.0
    assert mb.take_turn("learning", 500) is None and mb.jobs()["learning"]["reason"] == "memory"
    small = mb.take_turn("dota-pass", 350)                    # the waiting job does not keep the lock
    assert small.how == "turn"
    small.release()
    anon["mb"] = 3000.0
    assert mb.take_turn("learning", 500).how == "turn"


def test_after_the_longest_wait_a_job_starts_beside_only_with_clear_room(anon):
    t = time.time()
    a = mb.take_turn("learning", 500, now=t)
    ask = lambda at: mb.take_turn("dota-pass", 350, max_wait_s=600, urgent=True, now=t + at)
    assert ask(1) is None and ask(599) is None
    anon["mb"] = LIMIT * .88 - 800                            # room for the pass, not for the whole learning peak too
    assert ask(602) is None and ask(630) is None and "no room beside it" in mb.jobs(t + 630)["dota-pass"]["reason"]
    anon["mb"] = LIMIT * .88 - 900
    b = ask(640)
    assert b.how == "beside" and b.waited_s > 600
    a.release()                                                # the lock is free, but the pass still runs: nobody joins it
    assert mb.take_turn("veto-table", 200, now=t + 641) is None
    b.release()
    assert mb.take_turn("veto-table", 200, now=t + 642).how == "turn"


def test_an_unknown_holder_counts_as_a_big_one(anon):
    fh, busy = mb._flock(mb.jobs_dir() / "turn.lock")
    assert fh and not busy
    t = time.time()
    mb.take_turn("x", 350, max_wait_s=10, now=t)
    anon["mb"] = LIMIT * .88 - 900
    assert mb.take_turn("x", 350, max_wait_s=10, now=t + 20) is None
    anon["mb"] = LIMIT * .88 - 951
    assert mb.take_turn("x", 350, max_wait_s=10, now=t + 21).how == "beside"
    fh.close()


def test_what_members_see_goes_first_and_a_forgotten_wait_does_not_count(anon):
    t = time.time()
    a = mb.take_turn("lol-export", 400, now=t)
    assert mb.take_turn("dota-pass", 350, urgent=True, now=t + 1) is None
    a.release()
    assert mb.take_turn("learning", 500, max_wait_s=3600, now=t + 2) is None                    # the pass is before it
    assert mb.jobs(t + 2)["learning"]["reason"] == "after dota-pass"
    assert mb.take_turn("learning", 500, max_wait_s=3600, now=t + 2 + mb.BEAT_OLD_S).how == "turn"   # nobody asks for that pass now


def test_an_old_wait_nobody_renewed_gives_no_right_to_start_beside(anon):
    t = time.time()
    a = mb.take_turn("learning", 500, now=t)
    assert mb.take_turn("lol-build", 400, max_wait_s=600, now=t) is None
    assert mb.take_turn("lol-build", 400, max_wait_s=600, now=t + 700).how == "beside"          # it kept asking
    mb._WAITS["lol-build"] = {"since": t, "beat": t, "asked": t}
    assert mb.take_turn("lol-build", 400, max_wait_s=600, now=t + 5000) is None                # it had stopped
    a.release()


def test_an_urgent_job_with_a_last_moment_starts_then_in_any_case(anon):
    t = time.time()
    anon["mb"] = 4000.0
    ask = lambda at: mb.take_turn("lol-lpf1", 300, max_wait_s=300, urgent=True, late_s=600, now=t + at)
    assert ask(0) is None and ask(599) is None and ask(600).how == "late"


def test_a_broken_state_folder_never_stops_a_job(anon, monkeypatch, tmp_path):
    (tmp_path / "file").write_text("x")
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path / "file" / "jobs"))
    turn = mb.take_turn("learning", 500)
    assert turn.how == "free"
    turn.release()


HOLD = ("import os, sys, time; sys.path.insert(0, sys.argv[1]); import membudget as mb; t = mb.take_turn(sys.argv[2], 400); "
        "print('held' if t else 'no', flush=True); time.sleep(60)")


def test_a_killed_holder_blocks_nobody(anon):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(ROOT), "learning"], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "held"
        assert mb.take_turn("dota-pass", 350) is None
    finally:
        p.kill()
        p.wait()
    end = time.time() + 10
    while (turn := mb.take_turn("dota-pass", 350)) is None and time.time() < end:
        time.sleep(.1)
    assert turn.how == "turn"
    if os.path.isdir("/proc/self"):
        assert mb.jobs()["learning"]["state"] == "ended"


@pytest.mark.skipif(os.name != "posix", reason="an open lock is handed to a child on Linux only")
def test_the_turn_lasts_until_the_job_itself_is_gone_not_only_its_parent(anon):
    parent = ("import subprocess, sys; sys.path.insert(0, sys.argv[1]); import membudget as mb; t = mb.take_turn('learning', 400); "
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], **t.popen()); t.child(p.pid); print(p.pid, flush=True); "
              "import os; os._exit(9)")
    p = subprocess.Popen([sys.executable, "-c", parent, str(ROOT)], stdout=subprocess.PIPE, text=True)
    child = int(p.stdout.readline())
    p.wait(20)
    assert mb.take_turn("dota-pass", 350) is None and mb.jobs()["learning"]["state"] == "running"
    os.kill(child, 9)
    end = time.time() + 10
    while (turn := mb.take_turn("dota-pass", 350)) is None and time.time() < end:
        time.sleep(.1)
    assert turn.how == "turn"


# ------------------------------------------------------------------------------------------ the learning child
def _sleeper(monkeypatch, tmp_path, code="import time; time.sleep(60)"):
    real = mb.run_child
    monkeypatch.setattr(mb, "run_child", lambda cmd, timeout, turn, stop, cwd=None: real([sys.executable, "-c", code], timeout, turn, stop, .1))


def test_the_learning_child_ends_when_memory_runs_out(anon, monkeypatch, tmp_path):
    import learning
    monkeypatch.setattr(learning, "STATE", {})
    _sleeper(monkeypatch, tmp_path)
    anon["mb"] = 3900.0
    t0 = time.time()
    learning.spawn_cycle()
    assert time.time() - t0 < 20 and learning.STATE["last_child"]["stopped"] == "memory" and learning.STATE["running"] is False


def test_the_learning_child_ends_for_an_overdue_job_twice_then_finishes(anon, monkeypatch, tmp_path):
    import learning
    monkeypatch.setattr(learning, "STATE", {})
    turn = mb.take_turn("learning", 500)
    anon["mb"] = 3500.0
    assert mb.take_turn("dota-pass", 350, max_wait_s=0, urgent=True, now=time.time() - 5) is None
    _sleeper(monkeypatch, tmp_path)
    for n in (1, 2):
        learning.spawn_cycle(turn=turn)
        assert learning.STATE["yields"] == n and learning.STATE["last_child"]["stopped"] == "dota-pass waits"
    _sleeper(monkeypatch, tmp_path, "import time; time.sleep(.5)")
    learning.spawn_cycle(turn=turn)
    assert learning.STATE["yields"] == 0 and learning.STATE["last_child"]["stopped"] is None


def test_run_child_gives_what_subprocess_run_gave():
    p = mb.run_child([sys.executable, "-c", "import sys; print('a' * 200000); sys.stderr.write('b'); sys.exit(3)"], 30)
    assert (p.returncode, len(p.stdout.strip()), p.stderr, p.stopped) == (3, 200000, "b", None)
    with pytest.raises(subprocess.TimeoutExpired):
        mb.run_child([sys.executable, "-c", "import time; time.sleep(30)"], .5, every=.1)


def test_the_child_is_first_for_the_oom_killer(tmp_path):
    import learning
    assert learning._first_for_the_oom_killer(tmp_path / "adj") and (tmp_path / "adj").read_text() == "1000"
    assert learning._first_for_the_oom_killer(tmp_path / "none" / "adj") is False
    src = (ROOT / "learning.py").read_text(encoding="utf-8")
    assert "if a.child:\n            _first_for_the_oom_killer()" in src


# ------------------------------------------------------------------------------------------ a whole day, with the live durations
class Day:
    """Every helper job with its own timer on a fake clock, the real turns and the real limits. Durations: learning 1,320 s (16:06 to
    16:28 on a full container), LoL build 137 s and export 259 s, lpf-1 child 60 s, Dota pass 60 s (8 s calm), veto table 120 s, a Dota
    fit stopped at its limit once in six hours."""
    TICK = 10

    def __init__(self, monkeypatch, web):
        self.t, self.web, self.run = 1_800_000_000.0, web, {}
        monkeypatch.setattr(mb, "process_memory", lambda: mem(self.web + sum(r["mb"] for r in self.run.values())))
        self.waits, self.together, self.beside = {}, 0, set()

    def start(self, name, seconds, mb_, **kw):
        turn = mb.take_turn(name, mb_, now=self.t, **kw)
        if turn is None:
            return False
        self.run[name] = {"turn": turn, "end": self.t + seconds, "mb": mb_}
        self.waits.setdefault(name, []).append(turn.waited_s)
        self.together = max(self.together, len(self.run))
        if turn.how != "turn":
            self.beside.add((name, turn.how))
        return True

    def ended(self, name):
        r = self.run.get(name)
        if r and self.t >= r["end"]:
            r["turn"].release(self.t)
            del self.run[name]
            return True
        return False


LPF1_MB, LPF1_WAIT_S, LPF1_LATE_S = 300, 300, 600       # = lol/lpf1_client.py (lol/tests/test_lpf1_live.py checks them)


@pytest.mark.parametrize("web", [2000, 3050])
def test_dota_and_lol_stay_fresh_over_eight_hours_in_the_worst_case(monkeypatch, web):
    import dota_forecast_worker as dota
    import esports_stale
    import learning
    import server
    monkeypatch.setattr(dota, "PASS_RESERVE_MB", 350)
    d = Day(monkeypatch, web)
    t0 = d.t
    ok_at, last_pass, fit_at, kind = d.t, d.t, d.t - 6 * 3600, None
    lol_at, lol_due, quote = d.t, d.t, d.t
    learn_due, build_due, export, veto_due = d.t, d.t + 300, False, d.t + 1200
    yields = learned = 0
    worst = {"dota": 0.0, "lol": 0.0}
    while d.t < t0 + 8 * 3600:
        d.t += d.TICK
        minute = (d.t - t0) % 60 < d.TICK
        # Dota: its worker looks once a minute
        if d.ended("dota-pass") and kind != "killed fit":
            ok_at = d.t
        if minute and "dota-pass" not in d.run and d.t - last_pass >= dota.PASS_EVERY:
            fit = d.t - fit_at > 6 * 3600 and d.t - ok_at <= dota.FIT_FRESH
            if d.start("dota-pass", dota.PASS_TIMEOUT if fit else 60, 350, max_wait_s=dota.PASS_WAIT, urgent=True):
                last_pass, kind = d.t, "killed fit" if fit else "pass"
                fit_at = d.t if fit else fit_at
        # LoL worker: one thread, build -> export -> every ten minutes the forecasts
        d.ended("lol-build")
        d.ended("lol-export")
        if d.ended("lol-lpf1"):
            lol_at, lol_due = d.t, d.t + 600
        if not any(k.startswith("lol-") for k in d.run):
            if "lol-lpf1" in mb._WAITS or (minute and d.t >= lol_due):
                d.start("lol-lpf1", 60, LPF1_MB, max_wait_s=LPF1_WAIT_S, urgent=True, late_s=LPF1_LATE_S)
            elif minute and d.t >= build_due and d.start("lol-build", 137, 400, max_wait_s=1800):
                build_due, export = d.t + 1800, True
            elif minute and export and "lol-build" not in d.run and d.start("lol-export", 259, 400, max_wait_s=1800):
                export = False
        # the learning cycle repeats its work when it is stopped
        if d.ended("learning"):
            yields, learned, learn_due = 0, learned + 1, d.t + learning.CYCLE_S
        elif "learning" in d.run and yields < learning.YIELDS_MAX and mb.urgent_overdue(d.t):
            d.run.pop("learning")["turn"].release(d.t)
            yields, learn_due = yields + 1, d.t + learning.CYCLE_S
        if "learning" not in d.run and d.t >= learn_due:
            if not d.start("learning", 1320, server.LEARNING_PEAK_MB, max_wait_s=server.LEARNING_WAIT_S):
                learn_due = d.t + server.LEARNING_RETRY_S
        d.ended("veto-table")
        if "veto-table" not in d.run and d.t >= veto_due and d.start("veto-table", 120, 200, max_wait_s=1800):
            veto_due = d.t + 24 * 3600
        worst["dota"], worst["lol"] = max(worst["dota"], d.t - ok_at), max(worst["lol"], d.t - lol_at)
    print(web, worst, {k: (len(v), max(v)) for k, v in d.waits.items()}, "learned", learned, "together", d.together)
    assert worst["dota"] < esports_stale.DOTA_PASS_MAX_AGE_S
    assert worst["lol"] < esports_stale.LOL_QUOTE_MAX_AGE_S < esports_stale.LOL_FORECAST_MAX_AGE_S
    assert learned >= 4 and len(d.waits["lol-export"]) >= 10 and len(d.waits["veto-table"]) == 1       # nobody is left out
    assert d.together <= 2                              # never three, and two only with clear room - or lpf-1 at its last moment
    assert web == 2000 or d.beside <= {("lol-lpf1", "late")}

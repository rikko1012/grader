"""Stale-league scheduling never changes per-host rate limits or the canonical lock."""
import pytest
from sports import scheduler, kalshi_cycle
from sports.tests.test_sched_sweep_1212 import mini  # noqa: F401
from sports.tests.test_kalshi_cycle_1213 import clock  # noqa: F401
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401


def test_stale_league_keeps_turn_after_rate_limit(clock, monkeypatch):
    kalshi_cycle.record("nba", [("KXNBAPTS", 1000., "ok", 3)])
    kalshi_cycle.record("nfl", [("KXNFLPASSYDS", 8800., "ok", 3)])
    kalshi_cycle.record("nba", [("KXNBAPTS", 9998., "limited", 0)])
    kalshi_cycle.finish(9997., 20)
    state = kalshi_cycle.last_cycle()
    assert state["state"] == "deferred"
    assert kalshi_cycle.leagues(["nfl", "nba"]) == ["nba", "nfl"]
    assert not clock.sent and kalshi_cycle.last_cycle() == state
    monkeypatch.setenv("SPORTS_KALSHI_STALE_FIRST_1222", "0")
    assert kalshi_cycle.leagues(["nfl", "nba"]) == ["nfl", "nba"]
    monkeypatch.setenv("SPORTS_KALSHI_STALE_FIRST_1222", "1")
    clock.t += 7200
    assert kalshi_cycle.leagues(["nba", "nfl"]) == ["nfl", "nba"]


@pytest.mark.parametrize("name", ["history", "ingest-kalshi"])
def test_only_short_recent_successes_age_early(mini, name):
    m = mini(scheduler, {name}, {name: 45})
    j = scheduler.JOBS[name]
    j.update(recent_ran_s=[30., 42., 50.], last_exit={"code": 0}, next_start=m.clock[0] - 1201)
    assert m.sch._urgency(name, m.clock[0]) == "starved"
    j["last_exit"]["code"] = 1
    assert m.sch._urgency(name, m.clock[0]) is None
    j["last_exit"]["code"] = 0
    j["recent_ran_s"][0] = 70
    assert m.sch._urgency(name, m.clock[0]) is None
    j["recent_ran_s"][0] = 30
    m.sch.catchup_1222 = False
    assert m.sch._urgency(name, m.clock[0]) is None


def test_model_forward_drain_only_after_slow_late_success(mini):
    name = "model-forward"
    m = mini(scheduler, {name, "history", "ingest-kalshi"}, {name: 450, "history": 30, "ingest-kalshi": 35})
    j = scheduler.JOBS[name]
    j.update(recent_ran_s=[400., 510., 650.], last_exit={"code": 0}, late_s=690., queued_since=m.clock[0])
    assert m.sch._draining([name], m.clock[0] + 450) is None
    scheduler.JOBS["history"]["recent_ran_s"] = [30]
    scheduler.JOBS["ingest-kalshi"]["recent_ran_s"] = [120]
    assert m.sch._draining([name], m.clock[0] + 450) is None
    scheduler.JOBS["ingest-kalshi"]["recent_ran_s"] = [35]
    assert m.sch._draining([name], m.clock[0] + 449) is None
    assert m.sch._draining([name], m.clock[0] + 450) == name
    j["late_s"] = 0
    assert m.sch._draining([name], m.clock[0] + 450) is None
    j["late_s"] = 690.
    m.sch.adaptive_forward = False
    assert m.sch._draining([name], m.clock[0] + 450) is None


def test_mixed_schedule_at_dec22_observed_durations(tmp_path):
    """A six-hour compressed replay of the latest measured workloads, with unchanged capacity limits."""
    from sports.tests import test_sched_sweep_1212 as sw

    runs = {
        "prebuilt": 259.1, "ui-snapshots-nba": 65.2, "ui-snapshots-nfl": 85.7, "sheets": 187.7,
        "results-public": 478.9, "mapping-audit": 65.9, "slips-ingest": 2.7, "ingest-nba": 125.5,
        "ingest-nfl": 160.7, "books": 40.1, "ingest-kalshi": 32.7, "settle": 346.6, "settle-post": 284.8,
        "results-ledger": 454.2, "pregame-news": 7.5, "picks-ingest": 1.4, "picks-settle": 1.1,
        "player-context": 58.7, "games-backfill": 4.8, "slips-settle": 2.4, "grades-daily": 13.8,
        "model-forward": 687.5, "model-report": 351.2, "history": 49.2, "archive": 580, "archive-verify": 209.9,
        "soccer-quotes": 5.3, "soccer-history": 159.8, "soccer-learning": 38.5, "tennis-quotes": 3.6,
        "tennis-history": 43.5, "tennis-learning": 19.3, "new-sports-import": 27.9, "new-sports-history": 27,
        "new-sports-quotes": 2.7, "new-sports-underdog": 7.3, "new-sports-shadow": 128.5, "new-sports-member": 41.8,
    }
    samples = {}
    for flag in ("0", "1"):
        with pytest.MonkeyPatch.context() as mp:
            result = sw.replay(scheduler, mp, tmp_path / flag, seed=1118, minutes=360,
                               run_s={**sw.LIVE_1212B_RUN_S, **runs}, tick_s=10,
                               flags={"SPORTS_SCHED_CATCHUP_1222": flag})
            assert result["reserved_ok"] and result["heavy_ok"]
            samples[flag] = result
    for name in ("history", "model-forward", "ingest-kalshi"):
        assert sw.gap_after(samples["1"], name, 0) < sw.gap_after(samples["0"], name, 0)
    for name in ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl"):
        assert sw.gap_after(samples["1"], name, 0) <= 35


@pytest.mark.parametrize("name,delay", [("sheets", 900), ("prebuilt", 1800), ("ingest-kalshi", 300)])
def test_recovery_only_after_due_bounded_success(mini, name, delay):
    m = mini(scheduler, {name, "archive-verify"}, {name: 40})
    m.sch.start("archive-verify")
    scheduler.JOBS["archive-verify"]["recent_ran_s"] = [200.]
    m.clock[0] += 900
    j = scheduler.JOBS[name]
    now = m.clock[0]
    j.update(next_start=now - delay, recent_ran_s=[40.], rate_deferred=name == "ingest-kalshi")
    assert m.sch._urgency(name, now) is None
    j["last_exit"] = {"code": 0}
    assert m.sch._urgency(name, now - 1) is None
    assert m.sch._urgency(name, now) == "starved"
    assert j["next_start"] == now - delay
    j["last_exit"]["code"] = 1
    assert m.sch._urgency(name, now) is None
    j["last_exit"]["code"] = 0
    j["recent_ran_s"].append(280.)
    assert m.sch._urgency(name, now) is None
    j["recent_ran_s"].pop()
    m.sch.catchup_1222 = False
    assert m.sch._urgency(name, now) is None


def test_kalshi_retry_after_one_slow_cycle_keeps_provider_and_lock_gates(mini, monkeypatch):
    from sports import kalshi_window
    key = "ingest-kalshi"
    m = mini(scheduler, {key, "ingest-nba"}, {key: 16, "ingest-nba": 120})
    job = scheduler.JOBS[key]
    now = m.clock[0]
    # Observed on Dec 30. The 78s cycle held a 15s retry at normal
    # priority for an hour after the provider's next request time.
    job.update(recent_ran_s=[13.5, 78.4, 15.5], last_exit={"code": 0, "ran_s": 15.5},
               rate_deferred=True, next_start=now-600, queued_since=now-600)
    assert m.sch._urgency(key, now-1) is None
    assert m.sch._urgency(key, now) == "starved"
    monkeypatch.setattr(kalshi_window, "waiting", lambda *_: True)
    assert key not in m.sch.due()
    monkeypatch.setattr(kalshi_window, "waiting", lambda *_: False)
    assert key in m.sch.due()
    m.sch.start("ingest-nba")
    assert m.sch._fit_gate(key) == "lock"
    assert job["next_start"] == now-600 and job["rate_deferred"]


@pytest.mark.parametrize("durations,code,deferred,enabled", [
    ([13.5, 78.4, 60.1], 0, True, True), ([13.5, 120.1, 15.5], 0, True, True),
    ([13.5, 78.4, 15.5], 0, False, True), ([13.5, 78.4, 15.5], 1, True, True),
    ([13.5, 78.4, 15.5], 0, True, False), ([78.4, 78.4, 15.5], 0, True, True),
])
def test_no_priority_on_unbounded_or_non_deferred_kalshi_runs(mini, durations, code, deferred, enabled):
    key = "ingest-kalshi"
    m = mini(scheduler, {key}, {key: 16})
    m.sch.catchup_1222 = enabled
    scheduler.JOBS[key].update(recent_ran_s=durations, last_exit={"code": code, "ran_s": durations[-1]},
                               rate_deferred=deferred, next_start=m.clock[0]-601)
    assert m.sch._urgency(key, m.clock[0]) is None


def test_long_board_ages_from_read_only_after_fresh_ingest(mini):
    name, source = "ui-snapshots-nfl", "ingest-nfl"
    m = mini(scheduler, {name, source, "archive-verify"}, {name: 130, source: 180})
    m.sch.start("archive-verify")
    m.clock[0] += 900
    t = m.clock[0]
    scheduler.JOBS[name].update(last_start=t - 600, last_exit={"code": 0, "ran_s": 130, "at": t - 470})
    scheduler.JOBS[source]["last_ok_at"] = t - 610
    assert not m.sch._build_owed(name, t)
    scheduler.JOBS[source]["last_ok_at"] = t - 50
    assert not m.sch._build_owed(name, t)
    scheduler.JOBS["archive-verify"]["recent_ran_s"] = [1500.]
    assert not m.sch._build_owed(name, t)
    scheduler.JOBS["archive-verify"]["recent_ran_s"] = [200.]
    assert not m.sch._build_owed(name, t - 1)
    assert m.sch._build_owed(name, t)
    scheduler.JOBS[name]["last_exit"].update(at=t - 200, ran_s=400)
    assert not m.sch._build_owed(name, t)
    assert m.sch._build_owed(name, t + 100)
    m.sch.catchup_1222 = False
    assert not m.sch._build_owed(name, t + 100)


def test_slow_verify_reserves_board_space_for_at_most_two_minutes(mini):
    name, source = "ui-snapshots-nba", "ingest-nba"
    arch, shadow = "archive-verify", "new-sports-shadow"
    m = mini(scheduler, {name, source, arch, shadow, "books"}, {arch: 1700, shadow: 140},
             flags={"SCOUT_NEWSPORT_SHADOW": "1"})
    before = m.clock[0]
    m.sch.start(arch)
    scheduler.JOBS[arch]["recent_ran_s"] = [200.]
    m.clock[0] += 601
    scheduler.JOBS[name].update(last_start=before, last_exit={"code": 0, "ran_s": 110, "at": before + 110})
    scheduler.JOBS[source]["last_ok_at"] = before + 400
    assert m.sch._may_pass("books", name)
    assert not m.sch._may_pass(shadow, name)
    m.clock[0] += 120
    assert m.sch._may_pass(shadow, name)
    m.sch.start(shadow)
    assert "board_wait_since" not in scheduler.JOBS[shadow]

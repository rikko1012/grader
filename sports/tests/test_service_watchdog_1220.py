"""svc-1220 (SVC-1): the service's RSS watchdog restarts only on SUSTAINED excess over MAX_MB (OVER_SAMPLES consecutive
samples, each after gc + trim) or at once above the hard ceiling (HARD_FRAC x MAX_MB). SPORTS_SERVICE_OVER_SAMPLES=1 is
the rule before (the first sample over MAX_MB)."""
import pytest

from sports import service


class Exited(Exception):
    pass


class Stop(Exception):
    pass


def _drive(monkeypatch, series, over_samples=3, trim_every=60.0):
    """Run the watchdog over the RSS `series` (one value per 5 s sample). -> (exited, samples read, calls)."""
    calls, seen = [], []
    clock = {"t": 1_000_000.0}
    it = iter(series)

    def rss():
        try:
            v = next(it)
        except StopIteration:
            raise Stop
        seen.append(v)
        return v

    def sleep(s):
        clock["t"] += s

    monkeypatch.setattr(service, "_STATE", {"draining": False})
    monkeypatch.setattr(service, "WATCH", {"over_run": 0, "transient_peaks": 0, "last_transient_mb": None})
    monkeypatch.setattr(service, "MAX_MB", 400)
    monkeypatch.setattr(service, "OVER_SAMPLES", over_samples)
    monkeypatch.setattr(service, "TRIM_EVERY_S", trim_every)
    monkeypatch.setattr(service, "rss_mb", rss)
    monkeypatch.setattr(service.time, "sleep", sleep)
    monkeypatch.setattr(service.time, "time", lambda: clock["t"])
    monkeypatch.setattr(service.service_life, "sample", lambda mb: None)
    monkeypatch.setattr(service.service_life, "trim", lambda: calls.append("trim") or False)   # trim frees nothing
    monkeypatch.setattr(service, "_collect", lambda: calls.append("gc"))
    monkeypatch.setattr(service, "_note_high", lambda mb: None)
    monkeypatch.setattr(service, "_record_exit", lambda *a, **k: calls.append("record"))
    monkeypatch.setattr(service, "_stop_children", lambda *a, **k: calls.append("stop_children"))
    monkeypatch.setattr(service.os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    try:
        service._watchdog(None, every=5.0)
    except Exited:
        return True, seen, calls
    except Stop:
        return False, seen, calls
    raise AssertionError("unreachable")


def test_a_short_peak_over_max_no_longer_restarts(monkeypatch):
    # live 2026-12-17 21:49-21:50Z: 302.7 -> 403.9 -> 302.7 MB; two samples over 400 then back under
    exited, seen, calls = _drive(monkeypatch, [300.0, 410.0, 415.0, 330.0, 320.0])
    assert not exited and "record" not in calls and not service._STATE["draining"]
    assert service.WATCH["transient_peaks"] == 1 and service.WATCH["over_run"] == 0
    assert calls.count("gc") == 2                                   # gc + trim only on the over-max samples


def test_sustained_excess_still_restarts_after_three_samples(monkeypatch):
    exited, seen, calls = _drive(monkeypatch, [300.0, 410.0, 412.0, 414.0, 300.0])
    assert exited and seen == [300.0, 410.0, 412.0, 414.0]           # the third over-max sample exits
    assert service._STATE["draining"] is True and calls[-2:] == ["record", "stop_children"]


def test_hard_ceiling_exits_on_one_sample(monkeypatch):
    exited, seen, calls = _drive(monkeypatch, [300.0, 501.0, 300.0])
    assert exited and seen == [300.0, 501.0]
    assert "gc" not in calls                                        # no extra work on the hard path


def test_rollback_one_sample_is_the_old_rule(monkeypatch):
    exited, seen, _ = _drive(monkeypatch, [300.0, 401.0, 300.0], over_samples=1)
    assert exited and seen == [300.0, 401.0]


def test_a_dip_resets_the_count(monkeypatch):
    exited, seen, _ = _drive(monkeypatch, [410.0, 410.0, 390.0, 410.0, 410.0, 390.0])
    assert not exited and service.WATCH["transient_peaks"] == 2


def test_ops_names_the_watch_rule():
    assert service.HARD_FRAC == 1.25 and service.OVER_SAMPLES >= 1
    # 2 GB plan: service hard ceiling + child budget + collector lane stays under the container
    assert service.HARD_FRAC * 400 + 1200 + 144 < 2048


@pytest.mark.parametrize("env,want", [("1", 1), ("0", 1), ("5", 5)])
def test_over_samples_env(monkeypatch, env, want):
    monkeypatch.setenv("SPORTS_SERVICE_OVER_SAMPLES", env)
    assert max(1, service._int("SPORTS_SERVICE_OVER_SAMPLES", "3")) == want


def test_a_failed_rss_read_neither_counts_nor_resets(monkeypatch):
    """Review fix: rss_mb() None (read failure) is not a sample under the cap - the sustained run continues."""
    exited, seen, _ = _drive(monkeypatch, [410.0, 410.0, None, 410.0, 300.0])
    assert exited and seen == [410.0, 410.0, None, 410.0]
    assert service.WATCH["transient_peaks"] == 0

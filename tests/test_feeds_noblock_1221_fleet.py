"""feeds-noblock-1221: request budgets of the other direct feeds on the shared book-providers poller (Sleeper, Splash, EPICK,
HotStreak). No behaviour change here: these pin today's worst case so a config edit cannot silently multiply the load, and
check on simulated time that each poller backs off on failure, honours Retry-After, and that member reads never call out."""
import pytest

import book_providers as bp

NOW = 1_800_000_000.0
HOUR = 3600
DIRECT = ("sleeper", "splash", "epick", "hotstreak")
FLAGS = {"sleeper": ("SCOUT_BOOK_SLEEPER",), "splash": ("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH"),
         "epick": ("SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK"), "hotstreak": ("SCOUT_BOOK_HOTSTREAK", "SCOUT_DFS_HOTSTREAK")}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for flags in FLAGS.values():
        for f in flags:
            monkeypatch.setenv(f, "1")
    monkeypatch.setattr(bp, "start", lambda *a: False)
    bp.reset()
    yield
    bp.reset()


def worst_per_hour(pid):
    """Most requests one provider can send in an hour at its configured poll_s, without retries."""
    f = bp.providers()[pid]["feed"]
    per_poll = {"sleeper": 1 + f.get("player_lookups_per_poll", 0),
                "splash": len(f.get("leagues") or {}) * f.get("max_pages_per_league", 1),
                "epick": 1,
                "hotstreak": 1 + len(f.get("leagues") or {}) * f.get("max_pages_per_league", 1)}[pid]
    return per_poll * HOUR / f["poll_s"], per_poll


# Today's ceilings (Dec 21). Live rates are far below them (coverage Dec 21: Sleeper ~34/h, Splash ~147/h, HotStreak ~72/h,
# EPICK 12/h); raising one needs a reason in the config note.
CEILING = {"sleeper": 1230, "splash": 480, "epick": 12, "hotstreak": 300}


@pytest.mark.parametrize("pid", DIRECT)
def test_worst_case_request_budget_is_pinned(pid):
    per_hour, per_poll = worst_per_hour(pid)
    assert per_hour <= CEILING[pid], (pid, per_hour)
    f = bp.providers()[pid]["feed"]
    assert f["poll_s"] >= 120 and f["backoff_base_s"] >= 60 and f["tries"] <= 2


class Down:
    def __init__(self, err):
        self.err, self.calls = err, []

    def __call__(self, url, **kw):
        self.calls.append(url)
        raise self.err


def tick_for(pid, data_dir, src, t0, seconds, step=5):
    fn = bp.POLLERS[pid]
    t = t0
    while t < t0 + seconds:
        fn(data_dir, now=t, fetch=src, sleep=lambda s: None, clock=lambda t=t: t)
        t += step
    return bp.state(pid)


@pytest.mark.parametrize("pid", DIRECT)
def test_a_failing_feed_backs_off_exponentially(pid, tmp_path):
    src = Down(bp.FetchError("HTTP 503", 503))
    st = tick_for(pid, tmp_path, src, NOW, 2 * HOUR)
    # 60-120 s base doubling to the cap (+-20% jitter): a handful of polls in two hours, never one per poll_s
    assert 1 <= len(src.calls) <= 12, (pid, len(src.calls))
    assert st["failures"] == len(src.calls) and st["backoff_until"] > NOW


@pytest.mark.parametrize("pid", DIRECT)
def test_retry_after_is_honoured(pid, tmp_path):
    src = Down(bp.FetchError("HTTP 429", 429, retry_after=5400))
    st = tick_for(pid, tmp_path, src, NOW, 30)
    assert len(src.calls) == 1 and st["backoff_until"] >= NOW + 5400
    tick_for(pid, tmp_path, src, NOW + 30, 5300)
    assert len(src.calls) == 1


@pytest.mark.parametrize("pid", DIRECT)
def test_a_refusal_waits_hours(pid, tmp_path):
    src = Down(bp.FetchError("HTTP 403", 403))
    st = tick_for(pid, tmp_path, src, NOW, 30)
    f = bp.providers()[pid]["feed"]
    assert len(src.calls) == 1 and st["backoff_until"] >= NOW + f.get("refused_backoff_s", f["backoff_max_s"]) * 0.8


@pytest.mark.parametrize("pid", DIRECT)
def test_member_reads_never_call_out(pid, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a member read sent a request")
    monkeypatch.setattr(bp, "http_get", boom)
    monkeypatch.setattr(bp.urllib.request, "urlopen", boom)
    bp.state(pid).update(at=NOW, offers=[])
    for _ in range(700):
        bp.offers(pid, now=NOW + 1)
    bp.health(NOW + 1)

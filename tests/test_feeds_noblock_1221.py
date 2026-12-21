"""feeds-noblock-1221 (owner 2026-12-21: "These are open feeds, we should never get blocks").

Dabble refused this server (HTTP 403, 03:33Z Dec 21). Root cause on our side: up to 15 fixtures x 4 sports re-read every 180 s
poll (~1,200 requests/h), 4 multi-MB lists without validators, a retry per failed read, and a cold full burst after every
restart. (A single request after 6 h of silence was refused again at 09:34Z: the live refusal is of this server, not volume;
these caps keep our volume polite and cannot lift it.) These tests simulate the poller against a fake Dabble (no network) and pin the request budget, the probe after a hold,
Retry-After, recovery, the restart-proof budget and that a member read never calls out."""
import copy
import json
from datetime import datetime, timezone

import pytest

import book_providers as bp
import feed_budget
from tests.test_pickem_readers import NOW, load

HOUR = 3600


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.delenv("SCOUT_DABBLE_POLITE", raising=False)
    monkeypatch.delenv("SCOUT_DABBLE_RESUME", raising=False)
    monkeypatch.delenv("SCOUT_PICKEM_EXTRA", raising=False)
    monkeypatch.setattr(bp, "start", lambda *a: False)
    bp.reset()
    yield
    bp.reset()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Slate:
    """A heavy 48 h Dabble slate: `per_sport` open fixtures in each of the 4 configured competitions, starts spread from
    30 min to 47 h out. Lists and details carry weak ETags and answer 304 when the client sends the current one."""

    def __init__(self, per_sport=15, etags=True, first=1800):
        comps = bp.providers()["dabble"]["feed"]["competitions"]
        self.comps = {c["id"]: s for s, c in comps.items()}
        self.calls, self.err, self.etags = [], None, etags
        base = load("cs2_details.json")
        self.lists, self.details = {}, {}
        for cid, sport in self.comps.items():
            rows = []
            for k in range(per_sport):
                start = NOW + first + k * ((48 * HOUR - first - 1800) / max(1, per_sport - 1))
                fid = f"{sport}-{k:02d}"
                rows.append({"id": fid, "status": "Open", "advertisedStart": iso(start)})
                d = copy.deepcopy(base)
                d["data"].update(id=fid, advertisedStart=iso(start), competitionId=cid)
                self.details[fid] = json.dumps(d).encode()
            self.lists[cid] = json.dumps({"data": rows}).encode()
        self.comp_doc = json.dumps({"data": {"activeCompetitions": [
            {"id": c["id"], "name": c["name"]} for c in comps.values()]}}).encode()

    def __call__(self, url, etag=None, timeout=None, tries=None):
        self.calls.append((url, etag, tries))
        if self.err:
            raise self.err
        path = url.split("api.dabble.com", 1)[1]
        if path == "/competitions/active/":
            body, tag = self.comp_doc, 'W/"comps"'
        elif path.endswith("/sport-fixtures"):
            cid = path.split("/")[2]
            body, tag = self.lists[cid], f'W/"list-{cid[:6]}"'
        else:
            fid = path.rsplit("/", 1)[1]
            body, tag = self.details[fid], f'W/"{fid}"'
        if not self.etags:
            return 200, body, None
        if etag == tag:
            return 304, None, tag
        return 200, body, tag


def run(directory, src, t0, seconds, tick=5):
    """The poller thread's loop: poll_one every `tick` s (book_providers.start sleeps 5 s between rounds)."""
    t = t0
    while t < t0 + seconds:
        def scheduled(d, t=t):
            bp.poll_dabble(d, now=t, fetch=src, sleep=lambda s: None, clock=lambda: t)
        bp.poll_one("dabble", scheduled, directory, now=t)
        t += tick
    return bp.state("dabble")


def per_window(calls_at, window=HOUR):
    calls_at = sorted(calls_at)
    best, j = 0, 0
    for i, t in enumerate(calls_at):
        while calls_at[j] <= t - window:
            j += 1
        best = max(best, i - j + 1)
    return best


class Timed:
    def __init__(self, src):
        self.src, self.at, self.now = src, [], None

    def __call__(self, url, **kw):
        self.at.append(self.now)
        return self.src(url, **kw)


def run_timed(directory, src, t0, seconds, tick=5):
    timed = Timed(src)
    t = t0
    while t < t0 + seconds:
        timed.now = t

        def scheduled(d, t=t):
            bp.poll_dabble(d, now=t, fetch=timed, sleep=lambda s: None, clock=lambda: t)
        bp.poll_one("dabble", scheduled, directory, now=t)
        t += tick
    return timed.at


# --------------------------------------------------------------------------------------------- root-cause regression

def test_old_schedule_is_the_root_cause_and_polite_mode_caps_it(tmp_path, monkeypatch):
    """Same heavy slate, two simulated hours. The old schedule (SCOUT_DABBLE_POLITE=0) sends ~1,200 requests/h; polite mode never
    more than 300 in any rolling hour or 15 in one poll, with no retry inside a poll."""
    monkeypatch.setenv("SCOUT_DABBLE_POLITE", "0")
    old = run_timed(tmp_path / "old", Slate(etags=False), NOW, 2 * HOUR)
    assert per_window(old) > 1000, per_window(old)
    bp.reset()
    monkeypatch.delenv("SCOUT_DABBLE_POLITE")
    src = Slate()
    new = run_timed(tmp_path / "new", src, NOW, 2 * HOUR)
    assert per_window(new) <= 300, per_window(new)
    assert per_window(new, 180) <= 15
    assert all(tries == 1 for _, _, tries in src.calls)
    # the lists are conditional: after the first read each re-read sends its ETag
    lists = [(u, e) for u, e, _ in src.calls if "/sport-fixtures" in u]
    assert len(lists) >= 8 and all(e for _, e in lists[4:])


def test_polite_mode_keeps_near_fixtures_fresh_within_the_budget(tmp_path):
    """Fixtures starting within 2 h are read every poll; every fixture that was read is re-read before stale_after_s (900 s)
    while the budget has room (a 30-fixture slate)."""
    src = Slate(per_sport=8, first=1.5 * HOUR)
    st = run(tmp_path, src, NOW, HOUR)
    now = NOW + HOUR - 5
    cache = st["by_fixture"]
    assert len(cache) == 32
    assert all(now - c["at"] <= 900 for c in cache.values())
    near = [fid for fid, (s, start) in st["fixtures"].items() if start - now <= 2 * HOUR]
    assert near and all(now - cache[f]["at"] <= 190 for f in near)
    assert st["failures"] == 0 and bp.freshness(st, bp.providers()["dabble"]["feed"], now) == "ok"


def test_interval_never_outlives_the_freshness_window():
    feed = bp.providers()["dabble"]["feed"]
    pol = bp._dabble_pol(feed)
    for hours in (0.1, 1, 2.5, 5, 12, 30, 47.9):
        s = bp.dabble_interval(pol, feed, NOW + hours * HOUR, NOW)
        assert feed["poll_s"] <= s <= feed["stale_after_s"] - feed["poll_s"]
    assert bp.dabble_interval(pol, feed, NOW + HOUR, NOW) == feed["poll_s"]


# ------------------------------------------------------------------------------------- hold, probe, ramp, recovery

def test_refusal_holds_six_hours_then_one_probe_then_ramp_then_full(tmp_path):
    src = Slate(per_sport=6)
    run(tmp_path, src, NOW, 600)
    src.err = bp.FetchError("HTTP 403", 403)
    t = NOW + 600
    st = run(tmp_path, src, t, 200)
    n = len(src.calls)
    assert st["last_status"] == 403 and st["backoff_until"] >= t + 21600 - 200 and st["probe"]
    assert next(h for h in bp.health(t + 200) if h["id"] == "dabble")["state"] == "refused"
    offers_before = list(st["offers"])
    run(tmp_path, src, t + 200, 21000)                              # nothing is sent while the hold lasts
    assert len(src.calls) == n
    src.err = None
    t2 = st["backoff_until"]
    st = run(tmp_path, src, t2, 5)
    probe = src.calls[n:]
    assert [u.split("api.dabble.com")[1] for u, _, _ in probe] == ["/competitions/active/"]
    assert not st["probe"] and st["ramp_step"] == 0 and st["at"] != t2  # a probe publishes nothing
    assert st["offers"] == offers_before
    sizes, last = [], len(src.calls)
    for k in range(4):                                             # then 3, 6, 15 requests per poll at most
        st = run(tmp_path, src, t2 + 180 * (k + 1), 5)
        sizes.append(len(src.calls) - last)
        last = len(src.calls)
    assert sizes[0] <= 3 and sizes[1] <= 6 and max(sizes) <= 15 and st["ramp_step"] is None
    assert st["failures"] == 0 and st["at"] == t2 + 180 * 4


def test_retry_after_is_honoured_and_backoff_resets_on_success(tmp_path):
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 200)
    src.err = bp.FetchError("HTTP 429", 429, retry_after=5000)
    st = run(tmp_path, src, NOW + 200, 200)
    n = len(src.calls)
    assert st["backoff_until"] >= NOW + 200 + 5000 - 200
    run(tmp_path, src, NOW + 400, 4700)
    assert len(src.calls) == n                                     # never before the provider's own Retry-After
    src.err = None
    st = run(tmp_path, src, st["backoff_until"], 400)
    assert st["failures"] == 0 and st["backoff_until"] == 0.0 and len(src.calls) > n + 1


def test_probe_failure_is_a_new_hold_with_one_request(tmp_path):
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 200)
    src.err = bp.FetchError("HTTP 502", 502)
    st = run(tmp_path, src, NOW + 200, 180)
    assert st["failures"] == 1 and st["probe"]
    n, until = len(src.calls), max(st["backoff_until"], st["next_at"])
    st = run(tmp_path, src, until, 5)
    assert len(src.calls) == n + 1 and st["failures"] == 2 and st["probe"] and st["backoff_until"] > until


# ------------------------------------------------------------------------------------------------ restart / deploy

def test_restart_keeps_the_hourly_budget_and_a_saved_hold_ends_with_a_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_REQ_PER_H", "40")
    src = Slate()
    sent = run_timed(tmp_path, src, NOW, 900)
    assert len(sent) == 40
    saved = json.loads(feed_budget.path(tmp_path, "dabble").read_text(encoding="utf-8"))
    assert set(saved) == {"sent"} and all(isinstance(x, (int, float)) for x in saved["sent"])
    bp.reset()                                                     # a deploy: new process, same disk
    again = run_timed(tmp_path, src, NOW + 905, 900)
    assert len(again) == 0                                         # the hour is still spent: no cold burst
    bp.reset()
    later = run_timed(tmp_path, src, NOW + HOUR + 10, 300)
    assert 0 < len(later) <= 15 * 2


def test_restored_hold_from_checkpoint_probes_first(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "1")
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 200)
    src.err = bp.FetchError("HTTP 503", 503)
    st = run(tmp_path, src, NOW + 200, 180)
    assert st["failures"] == 1
    until = max(st["backoff_until"], st["next_at"])
    bp.reset()
    src.err = None
    n = len(src.calls)
    st = run(tmp_path, src, until, 5)
    assert [u.split("api.dabble.com")[1] for u, _, _ in src.calls[n:]] == ["/competitions/active/"]


def test_rollback_restores_the_old_reads_exactly(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_POLITE", "0")
    src = Slate(per_sport=3, etags=False)
    st = run(tmp_path, src, NOW, 5)
    assert len(src.calls) == 1 + 4 + 12 and all(tries == 2 for _, _, tries in src.calls)
    assert "_budget" not in st and not (tmp_path / ".cache").exists()


# ------------------------------------------------------------------------------------- member reads never call out

def test_member_reads_never_send_a_request(tmp_path, monkeypatch):
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 200)
    n = len(src.calls)

    def boom(*a, **k):
        raise AssertionError("a member read sent a request")
    monkeypatch.setattr(bp, "http_get", boom)
    monkeypatch.setattr(bp.urllib.request, "urlopen", boom)
    for _ in range(700):
        bp.offers("dabble", now=NOW + 300)
        bp.offers("dabble", "cs2", now=NOW + 300)
    bp.health(NOW + 300)
    assert len(src.calls) == n


def test_health_reports_the_request_budget(tmp_path):
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 30)
    row = next(h for h in bp.health(NOW + 30) if h["id"] == "dabble")
    assert row["requests_per_hour_cap"] == 300 and row["requests_per_poll_cap"] == 15
    assert 0 < row["requests_last_hour"] <= 15 and row["polite"] is True and row["probe_pending"] is False


def test_a_poll_that_reads_nothing_publishes_nothing(tmp_path, monkeypatch):
    """A restart inside a spent hour sends nothing and never shows 'ok' for reads that did not happen."""
    monkeypatch.setenv("SCOUT_DABBLE_REQ_PER_H", "5")
    src = Slate(per_sport=3)
    run(tmp_path, src, NOW, 30)
    bp.reset()
    n = len(src.calls)
    st = run(tmp_path, src, NOW + 200, 30)
    assert len(src.calls) == n and st["at"] is None and not st["offers"]
    assert next(h for h in bp.health(NOW + 230) if h["id"] == "dabble")["state"] != "ok"


def test_at_is_the_newest_real_read(tmp_path):
    src = Slate(per_sport=2, first=20 * HOUR)               # every fixture far (13 requests: one poll reads all)
    run(tmp_path, src, NOW, 30)
    st = run(tmp_path, src, NOW + 180, 5)
    assert st["at"] == NOW                                  # a poll with nothing due does not pretend to have read
    assert bp.offers("dabble", now=NOW + 185) == st["offers"] and st["offers"]


def test_empty_slate_is_ok_after_the_lists_are_read(tmp_path):
    src = Slate(per_sport=0)
    st = run(tmp_path, src, NOW, 5)
    assert st["at"] == NOW and st["failures"] == 0 and st["offers"] == []


# ------------------------------------------------------------------------------------------ review (feeds-noblock-1221)

def test_one_dead_fixture_is_neither_a_provider_failure_nor_re_asked_every_poll(tmp_path):
    """Review: polite polls often read ONE due fixture. A fixture still listed but answering 404 must not fail the whole
    provider (backoff + probe, every Dabble line hidden), and must wait its rung instead of being asked on every poll."""
    src = Slate(per_sport=2, first=20 * HOUR)
    run(tmp_path, src, NOW, 5)                               # first poll reads everything
    dead = "cs2-00"
    real = Slate.__call__

    def fetch(url, etag=None, timeout=None, tries=None):
        if url.endswith("/" + dead):
            src.calls.append((url, etag, tries))
            raise bp.FetchError("HTTP 404", status=404)
        return real(src, url, etag, timeout, tries)
    src.details.pop(dead)
    n0 = len(src.calls)
    st = bp.state("dabble")
    st["by_fixture"][dead]["at"] -= 720                       # only the dead fixture is due
    st = run(tmp_path, fetch, NOW + 180, 5)
    assert st["failures"] == 0 and not st.get("probe") and st["backoff_until"] == 0
    assert st["offers"]
    asked = [u for u, *_ in src.calls[n0:] if u.endswith("/" + dead)]
    assert len(asked) == 1
    run(tmp_path, fetch, NOW + 360, 5)                       # next poll: the dead fixture waits its 720 s rung
    run(tmp_path, fetch, NOW + 540, 5)
    assert len([u for u, *_ in src.calls[n0:] if u.endswith("/" + dead)]) == 1


def test_lists_skipped_by_the_budget_are_not_a_read(tmp_path, monkeypatch):
    """Review: a poll whose list reads were all budget-skipped (competitions reused, every sport list waiting) never advances
    `at`: no 'ok' for reads that did not happen."""
    src = Slate(per_sport=2, first=20 * HOUR)
    run(tmp_path, src, NOW, 5)
    st = bp.state("dabble")
    at = st["at"]
    st["comps_at"] = NOW + 100                                # competitions fresh: reused, no request
    st["fixtures_next_at"] = NOW + 100                        # lists due, but the poll has room for none
    monkeypatch.setenv("SCOUT_DABBLE_REQ_PER_POLL", "1")
    st["_budget"].sent.extend([NOW + 99] * 299)              # 299 + 13 > 300: the hour is spent
    n = len(src.calls)
    st = run(tmp_path, src, NOW + 180, 5)
    assert len(src.calls) == n and st["fixtures_at"] == NOW + 180 and st["at"] == at


def test_two_polls_of_only_failed_reads_are_a_provider_failure(tmp_path):
    """Review: one lone failed read is neither a success nor a failure; a second poll in a row with only failed reads backs off."""
    src = Slate(per_sport=1, first=20 * HOUR)
    run(tmp_path, src, NOW, 5)
    st = bp.state("dabble")
    src.err = bp.FetchError("HTTP 502", status=502)
    fids = sorted(st["by_fixture"])
    st["by_fixture"][fids[0]]["at"] -= 720                    # one fixture due
    st = run(tmp_path, src, NOW + 180, 5)
    assert st["failures"] == 0 and st["at"] == NOW and st["backoff_until"] == 0 and st["lone_fails"] == 1
    st["by_fixture"][fids[1]]["at"] -= 720                    # another one due next poll, Dabble still failing
    st = run(tmp_path, src, NOW + 360, 5)
    assert st["failures"] == 1 and st["backoff_until"] > NOW + 360 and st["probe"]


def test_at_never_goes_backwards(tmp_path):
    """Review: shared_with_dabble keeps a newer stamp's answer over an older one, so `at` must never decrease when the
    newest-read fixture leaves the cache (started / withdrawn)."""
    src = Slate(per_sport=2, first=20 * HOUR)
    run(tmp_path, src, NOW, 5)
    st = bp.state("dabble")
    fid = sorted(st["by_fixture"])[0]
    st["by_fixture"][fid]["at"] = st["at"] = NOW + 170        # as if this one fixture was read later
    st["fixtures"].pop(fid)                                   # ... and then left the slate
    st = run(tmp_path, src, NOW + 180, 5)                    # nothing else is due
    assert fid not in st["by_fixture"] and st["at"] == NOW + 170


def test_health_count_never_trims_the_budget(tmp_path):
    src = Slate(per_sport=2)
    run(tmp_path, src, NOW, 5)
    b = bp.state("dabble")["_budget"]
    before = list(b.sent)
    assert b.count_hour(NOW + 2 * HOUR) == 0 and b.sent == before


def test_extra_reads_never_pass_the_budget(tmp_path):
    """Review: the extra pick'em reads go through the budget; a read past it raises instead of being sent."""
    b = bp.feed_budget.Budget(10, 2)
    b.start_poll()
    assert b.take(NOW) and b.take(NOW) and not b.take(NOW)
    import inspect
    src = inspect.getsource(bp.poll_dabble)
    assert "if not reqs.take(now):" in src and 'raise ValueError("request budget")' in src

"""feeds-noblock-1221: the shared feed gate (feedgate/) - one hold / gap / hourly budget per provider host per service, and
shared answers for the same endpoint. No network: every send is a fake; clocks are fake except where a real subprocess or
real threads are the point. Imports only feedgate and CS2 modules (no sports, no lol)."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import feedgate

PP = "partner-api.prizepicks.com"
UD = "api.underdogfantasy.com"
ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


@pytest.fixture
def on(monkeypatch, tmp_path):
    monkeypatch.setenv("FEEDGATE", "1")
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path / "request-holds.db"))
    for k in list(os.environ):
        if k.startswith(("FEEDGATE_GAP_", "FEEDGATE_BUDGET_", "FEEDGATE_SHARE")):
            monkeypatch.delenv(k, raising=False)
    feedgate._GATES.clear()
    yield tmp_path / "request-holds.db"
    feedgate._GATES.clear()


def two_gates(path, clock):
    """Two gates on one file = two processes of one service."""
    return (feedgate.Gate(path, "web", clock=clock, sleep=clock.sleep),
            feedgate.Gate(path, "web", clock=clock, sleep=clock.sleep))


# ------------------------------------------------------------------ holds

def test_a_429_retry_after_holds_every_poller_of_the_service(on):
    c = Clock()
    a, b = two_gates(on, c)
    a.before(PP)
    assert a.after(PP, 429, "120") == pytest.approx(c.t + 120)
    with pytest.raises(feedgate.Held) as e:
        b.before(PP)
    assert e.value.reason == "hold" and e.value.wait == pytest.approx(120)
    assert e.value.response.headers.get("Retry-After") == "120"          # callers reading e.response see the wait
    b.before(UD)                                                         # another host is not held
    c.sleep(121)
    b.before(PP)                                                         # the hold ended: the next send may go


def test_403_and_429_without_retry_after_use_the_default_holds(on):
    c = Clock()
    g = feedgate.Gate(on, "web", clock=c, sleep=c.sleep)
    assert g.after(UD, 403) == pytest.approx(c.t + feedgate.HOLD_403_S)
    assert g.after(PP, 429) == pytest.approx(c.t + feedgate.HOLD_429_S)
    assert g.after(PP, 200) is None and g.after(PP, 500) is None         # only refusals hold
    assert g.blocked(UD)[1] == "hold" and g.blocked(PP)[1] == "hold"


def test_a_long_retry_after_is_kept_in_full_up_to_six_hours(on):
    c = Clock()
    g = feedgate.Gate(on, "web", clock=c, sleep=c.sleep)
    assert g.after(PP, 429, "7200") == pytest.approx(c.t + 7200)       # never cut to 600 s like the old local caps
    assert g.after(PP, 429, str(10 ** 9)) == pytest.approx(c.t + feedgate.MAX_HOLD_S)


def test_a_hold_set_while_a_send_waits_for_its_turn_stops_that_send(on):
    c = Clock()
    a = feedgate.Gate(on, "web", clock=c, sleep=c.sleep)
    a.before(PP)

    def sleep_then_other_process_refused(s):
        c.sleep(s)
        b.after(PP, 429, "30")                                           # another poller is told 429 meanwhile
    b = feedgate.Gate(on, "web", clock=c, sleep=c.sleep)
    waiting = feedgate.Gate(on, "web", clock=c, sleep=sleep_then_other_process_refused)
    with pytest.raises(feedgate.Held):
        waiting.before(PP)


def test_holds_are_shared_with_a_real_second_process(on):
    """A real subprocess (another poller process of the service) is told 429; this process then sends nothing."""
    code = ("import feedgate,sys; g=feedgate.gate('web'); g.after('partner-api.prizepicks.com', 429, '900'); "
            "print(g.status()['hosts']['partner-api.prizepicks.com']['held_until'] is not None)")
    env = dict(os.environ, PYTHONPATH=str(ROOT), FEEDGATE="1", FEEDGATE_DB=str(on))
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, cwd=str(ROOT))
    assert out.returncode == 0 and out.stdout.strip() == "True", out.stderr
    with pytest.raises(feedgate.Held) as e:
        feedgate.gate("web").before(PP)
    assert e.value.reason == "hold" and 800 < e.value.wait <= 900


def test_sports_style_holds_rows_are_honoured(on):
    """The table is the sports service's own `holds(host, until)`: a row written by that code holds this gate too."""
    import sqlite3
    with sqlite3.connect(on) as con:
        con.execute("CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)")
        con.execute("INSERT INTO holds VALUES (?, ?)", (UD, time.time() + 300))
    with pytest.raises(feedgate.Held):
        feedgate.gate("web").before(UD)


# ------------------------------------------------------------------ gap / budget

def test_the_gap_is_shared_across_processes(on):
    c = Clock()
    a, b = two_gates(on, c)
    t0 = c.t
    a.before(PP)
    b.before(PP)                                                         # waits for the next slot, not its own clock
    b.before(PP)
    assert c.t - t0 == pytest.approx(2 * feedgate.GAPS["PP"])


def test_a_slot_too_far_away_is_not_taken_and_not_counted(on):
    c = Clock()
    g = feedgate.Gate(on, "web", clock=c, sleep=lambda s: None)          # nobody sleeps: the queue builds up
    for _ in range(5):
        g.before(PP, max_wait=100)
    with pytest.raises(feedgate.Held) as e:
        g.before(PP, max_wait=3)
    assert e.value.reason == "pace"
    assert g.status()["hosts"][PP]["sent_last_hour"] == 5


def test_the_hourly_budget_is_a_hard_cap(on, monkeypatch):
    monkeypatch.setenv("FEEDGATE_BUDGET_UD", "10")
    c = Clock()
    a, b = two_gates(on, c)
    sent = 0
    for i in range(30):
        try:
            (a if i % 2 else b).before(UD)
            sent += 1
        except feedgate.Held as e:
            assert e.reason == "budget"
        c.sleep(5)
    assert sent == 10
    c.sleep(3600)
    a.before(UD)                                                         # the oldest sends aged out of the hour


# ------------------------------------------------------------------ shared answers

def test_the_same_endpoint_is_fetched_once_for_every_asker(on):
    c = Clock()
    a, b = two_gates(on, c)
    calls = []

    def fetch():
        calls.append(c.t)
        return b'{"n": %d}' % len(calls)
    k1 = feedgate.key("https://api.underdogfantasy.com/v1/over_under_lines?sport_id=LOL")
    k2 = feedgate.key("https://api.underdogfantasy.com/v1/over_under_lines", {"sport_id": "LOL"})
    assert k1 == k2                                                      # URL query or params dict: one endpoint
    body, at, reused = a.shared(k1, 150, fetch)
    assert (body, reused) == (b'{"n": 1}', False)
    c.sleep(100)
    assert b.shared(k2, 150, fetch)[0::2] == (b'{"n": 1}', True)         # within max_age: no request
    assert b.shared(k2, 20, fetch)[0::2] == (b'{"n": 2}', False)         # this asker wants it fresher: one read
    other = feedgate.key("https://api.underdogfantasy.com/v1/over_under_lines", {"sport_id": "CS"})
    a.shared(other, 150, fetch)
    assert len(calls) == 3                                               # other params are another endpoint


def test_concurrent_askers_wait_for_the_one_fetch_in_flight(on):
    """Real threads: 8 pollers ask at once; one request is sent, the others get its answer."""
    calls = []

    def fetch():
        calls.append(1)
        time.sleep(0.4)
        return b"[1]"
    g = feedgate.gate("web")
    k = feedgate.key("https://partner-api.prizepicks.com/projections", {"league_id": 121})
    got = []
    ts = [threading.Thread(target=lambda: got.append(g.shared(k, 60, fetch, poll_s=0.02))) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert len(calls) == 1 and len(got) == 8 and all(x[0] == b"[1]" for x in got)
    assert sum(1 for x in got if x[2]) == 7


def test_a_failed_fetch_is_not_shared_and_releases_the_lease(on):
    c = Clock()
    g = feedgate.Gate(on, "web", clock=c, sleep=c.sleep)
    k = feedgate.key("https://api.underdogfantasy.com/v1/over_under_lines", {"sport_id": "CS"})

    def boom():
        raise ConnectionError("down")
    with pytest.raises(ConnectionError):
        g.shared(k, 60, boom)
    assert g.shared(k, 60, lambda: b"ok") == (b"ok", c.t, False)        # next asker fetches at once (no lease wait)


def test_rollback_switches(on, monkeypatch):
    calls = []
    g = feedgate.gate("web")
    monkeypatch.setenv("FEEDGATE_SHARE", "0")
    for _ in range(2):
        g.shared("k", 60, lambda: calls.append(1) or b"x")
    assert len(calls) == 2                                               # FEEDGATE_SHARE=0: every asker reads itself
    monkeypatch.setenv("FEEDGATE", "0")
    g.after(PP, 429, "999")
    for _ in range(50):
        g.before(PP)                                                     # FEEDGATE=0: no gate at all
    assert not feedgate.gated(PP) and g.blocked(PP) is None


def test_an_unusable_store_falls_back_to_this_process(monkeypatch, tmp_path):
    monkeypatch.setenv("FEEDGATE", "1")
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    c = Clock()
    g = feedgate.Gate(blocker / "request-holds.db", "web", clock=c, sleep=c.sleep)
    g.before(PP)
    g.after(PP, 429, "60")
    with pytest.raises(feedgate.Held):
        g.before(PP)                                                     # same rules, inside this process


# ------------------------------------------------------------------ simulated web-service schedule (fake clock, 1 hour)

WEB_POLLERS = [  # (name, host, every_s, endpoint key or None, share max_age) - the diagnosed intervals (Dec 21)
    ("cs2_pp", PP, 120, "pp265", 0), ("dota_pp", PP, 120, "pp174", 0),
    ("lol_lines_pp", PP, 120, "pp121a", 0), ("lol_center_pp", PP, 120, "pp121b", 20),
    ("cs2_ud", UD, 300, "udCS", 0), ("dota_ud", UD, 300, "udDOTA", 0),
    ("lol_lines_ud", UD, 120, "udLOL", 150), ("lol_center_ud", UD, 120, "udLOL", 20),
]


def simulate(pollers, gated, hours=1.0, restarts=(0.0, 1800.0), clock=None, path=None):
    """Every poller fires at each restart (deploy: all start together) and then every every_s (+ up to 10 s jitter).
    Returns {host: [send times]} and the count of skipped (held) reads."""
    import random
    rnd = random.Random(7)
    c = clock or Clock()
    t0 = c.t
    g = feedgate.Gate(path, "web", clock=c, sleep=c.sleep) if gated else None
    sends, skipped = {}, 0
    events = []
    for r in restarts:
        for p in pollers:
            t = t0 + r
            end = t0 + (restarts[restarts.index(r) + 1] if restarts.index(r) + 1 < len(restarts) else hours * 3600)
            while t < end:
                events.append((t, p))
                t += p[2] + rnd.uniform(0, 10)
    events.sort(key=lambda e: e[0])
    for t, (name, host, every, key, share) in events:
        c.t = max(c.t, t)

        def send(host=host):
            if g is not None:
                g.before(host)
            sends.setdefault(host, []).append(c.t)
            return b"{}"
        try:
            if g is not None and share:
                g.shared(feedgate.key(f"https://{host}/{key}"), share, send)
            else:
                send()
        except feedgate.Held:
            skipped += 1
    return sends, skipped


def _max_per_hour(times):
    times = sorted(times)
    j, best = 0, 0
    for i, t in enumerate(times):
        while times[j] <= t - 3600:
            j += 1
        best = max(best, i - j + 1)
    return best


def test_simulated_web_schedule_stays_inside_budget_and_gap(on):
    before, _ = simulate(WEB_POLLERS, gated=False)
    after, skipped = simulate(WEB_POLLERS, gated=True, path=on)
    for host in (PP, UD):
        assert _max_per_hour(after[host]) <= feedgate.budget(host, "web")
        gaps = [b - a for a, b in zip(after[host], after[host][1:])]
        assert min(gaps) >= feedgate.gap_s(host) - 1e-9               # never two sends inside the host gap
    assert len(after[UD]) < len(before[UD])                            # the LoL Underdog pair shares one read
    assert len(after[PP]) <= len(before[PP])
    assert skipped == 0                                                # nothing normal is starved by the budget
    print(json.dumps({"simulated_web_1h": {"before": {h: len(v) for h, v in before.items()},
                                           "after": {h: len(v) for h, v in after.items()}}}))


def test_simulated_runaway_poller_is_capped_by_the_budget(on):
    """A broken poller (every 5 s) plus a restart storm can never exceed the host's hourly budget."""
    storm = WEB_POLLERS + [("runaway", PP, 5, "ppX", 0)]
    before, _ = simulate(storm, gated=False, restarts=(0.0, 600.0, 1200.0, 1800.0, 2400.0, 3000.0))
    after, skipped = simulate(storm, gated=True, path=on, restarts=(0.0, 600.0, 1200.0, 1800.0, 2400.0, 3000.0))
    assert _max_per_hour(before[PP]) > feedgate.budget(PP, "web")
    assert _max_per_hour(after[PP]) <= feedgate.budget(PP, "web") and skipped > 0


# ------------------------------------------------------------------ CS2 / Dota readers on the gate

class _R:
    def __init__(self, status=200, body=None, ra=None):
        self.status_code, self._body = status, body if body is not None else {"data": [], "included": []}
        self.headers = {"Retry-After": ra} if ra else {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}", response=self)

    def json(self):
        return self._body


def test_cs2_prizepicks_read_goes_through_the_gate(on, monkeypatch):
    import prizepicks
    monkeypatch.setenv("FEEDGATE_GAP_PP", "0")
    calls = []

    def fake(url, **kw):
        calls.append(kw.get("params"))
        return _R(429, ra="300") if len(calls) == 1 else _R()
    get = feedgate.wrap_get(fake, "web")
    with pytest.raises(Exception):
        prizepicks._direct_read(get)                                     # the 429 itself
    with pytest.raises(feedgate.Held):
        prizepicks._direct_read(get)                                     # held: NOT sent again
    assert len(calls) == 1


def test_cs2_prizepicks_board_keeps_its_board_while_held(on, monkeypatch):
    """While PrizePicks is held the board still runs its load on the normal cadence (so the scraper's copy can come in),
    but nothing is sent to PrizePicks and nothing counts as a failure."""
    import prizepicks
    feedgate.gate("web").after(PP, 429, "600")
    sent = []
    monkeypatch.setattr(prizepicks, "_direct", lambda: prizepicks._direct_read(feedgate.wrap_get(
        lambda url, **kw: sent.append(url), "web")))
    monkeypatch.setattr(prizepicks.hltv, "dsn", lambda: "")
    monkeypatch.setattr(prizepicks, "_S", dict(prizepicks._S, at=time.time() - 3600, tried=0.0, busy=False, fails=0,
                                               retry_after=0, error=None, rows=[{"x": 1}],
                                               status={"last_ok": time.time() - 3600}))
    b = prizepicks.board(wait=False)
    for _ in range(200):
        if not prizepicks._S["busy"]:
            break
        time.sleep(0.01)
    assert sent == [] and prizepicks._S["fails"] == 0 and not prizepicks._S["busy"] and prizepicks._S["error"] is None
    assert prizepicks.next_wait() == prizepicks.REFRESH and b["rows"] and prizepicks._S["rows"] == [{"x": 1}]


def _held_load(monkeypatch, copy_age):
    import prizepicks
    now = time.time()
    monkeypatch.setattr(prizepicks, "_direct", lambda: (_ for _ in ()).throw(feedgate.Held(PP, time.time() + 900, "hold")))
    monkeypatch.setattr(prizepicks.hltv, "dsn", lambda: "postgres://stub")
    rec = {"line_id": "db"}
    monkeypatch.setattr(prizepicks, "_read_db", lambda: ([rec], {"ok": True, "last_ok": now - copy_age, "source": "db",
                                                                 "checked_at": now - copy_age}))
    monkeypatch.setattr(prizepicks, "rows_from", lambda records: [{"start": "2099-01-01T00:00:00+00:00", "id": "copy"}])
    monkeypatch.setattr(prizepicks, "_first_seen", lambda rows, now, observe=False: rows)
    monkeypatch.setattr(prizepicks, "_history", lambda *a, **k: [])
    monkeypatch.setattr(prizepicks, "_ingest_log", lambda *a, **k: None)
    rows = [{"start": "2099-01-01T00:00:00+00:00", "id": "direct"}]
    st = {"ok": True, "lines": 1, "source": prizepicks.DIRECT_SOURCE, "error": None, "checked_at": now - 600,
          "last_ok": now - 600}
    monkeypatch.setattr(prizepicks, "_S", dict(prizepicks._S, at=now - 600, tried=0.0, rows=rows, status=st, error=None,
                                               fails=0, retry_after=0, busy=True))
    prizepicks._load()
    return prizepicks, rows, st


def test_cs2_prizepicks_held_read_keeps_the_direct_board_over_an_older_copy(on, monkeypatch):
    prizepicks, rows, st = _held_load(monkeypatch, copy_age=3600)
    S = prizepicks._S
    assert S["fails"] == 0 and S["retry_after"] == 0 and S["error"] is None and not S["busy"]
    assert S["rows"] == rows and S["status"] is st


def test_cs2_prizepicks_held_read_takes_a_newer_scraper_copy(on, monkeypatch):
    """A long hold / spent budget never starves the board: a NEWER scraper copy comes in exactly as after any
    unanswered direct read (no failure count, no error)."""
    prizepicks, rows, st = _held_load(monkeypatch, copy_age=30)
    S = prizepicks._S
    assert S["fails"] == 0 and S["error"] is None and not S["busy"]
    assert [r["id"] for r in S["rows"]] == ["copy"] and "not requested (hold)" in S["status"]["source"]
    assert "failed" not in S["status"]["source"]


def test_cs2_prizepicks_first_read_held_stays_loading(on, monkeypatch):
    import prizepicks
    monkeypatch.setattr(prizepicks, "_direct", lambda: (_ for _ in ()).throw(feedgate.Held(PP, time.time() + 60, "hold")))
    monkeypatch.setattr(prizepicks.hltv, "dsn", lambda: "")
    monkeypatch.setattr(prizepicks, "_S", dict(prizepicks._S, at=0.0, tried=0.0, rows=[], status={}, error=None, fails=0,
                                               retry_after=0, busy=True))
    prizepicks._load()
    assert prizepicks.feed_state() == "loading" and prizepicks._S["error"] is None


def test_cs2_underdog_refresh_held_is_not_a_failure(on, monkeypatch):
    import requests
    import underdog
    monkeypatch.setenv("FEEDGATE_GAP_UD", "0")
    calls = []

    def fake(url, **kw):
        calls.append(1)
        return _R(429, ra="400")
    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setattr(underdog, "_BOARD", dict(underdog._BOARD, fails=0, retry_after=0.0, error=None))
    underdog._refresh()
    assert underdog._BOARD["fails"] == 1 and len(calls) == 1             # the real 429: a failure, as before
    underdog._refresh()
    assert len(calls) == 1 and underdog._BOARD["fails"] == 1             # held: nothing sent, no new failure
    assert underdog._BOARD["retry_after"] > 300


def test_dota_readers_share_the_web_gate(on, monkeypatch):
    import requests
    import dota_pp_direct
    import dota_underdog
    monkeypatch.setenv("FEEDGATE_GAP_UD", "0")
    feedgate.gate("web").after(PP, 403)                                  # e.g. the CS2 read was refused
    sent = []
    monkeypatch.setattr(requests, "get", lambda url, **kw: sent.append(url) or _R(body={"over_under_lines": []}))
    # conftest replaced dota_pp_direct._fetch with an offline stub: load a private copy of the module for its real one
    import importlib.util
    spec = importlib.util.spec_from_file_location("dota_pp_direct_copy_1221", dota_pp_direct.__file__)
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    with pytest.raises(feedgate.Held):
        copy._fetch()
    assert sent == []                                                    # Dota PrizePicks honours the CS2 refusal
    dota_underdog._fetch()
    assert len(sent) == 1                                                # Underdog is another host: not held


# ------------------------------------------------------------------ overlapping sends / bounded result cache

@pytest.mark.parametrize("wait", [0, 15, feedgate.LEASE_S])
def test_late_first_send_cannot_replace_faster_second_send(on, wait):
    # Two service clients on one store. The sports reader may time out its wait before the lease expires.
    c = Clock()
    a, b = two_gates(on, c)
    latest = []

    def stalled():
        c.sleep(1)
        latest.append(b.shared("lines", 150, lambda: b"current", wait_s=wait))
        c.sleep(1)
        return b"old"

    got = a.shared("lines", 150, stalled)
    assert latest[0][0::2] == (b"current", False)
    assert b.shared("lines", 150, lambda: pytest.fail("re-fetched")) == (*latest[0][:2], True)
    assert got == (*latest[0][:2], True)  # a slow caller must not re-publish its obsolete prices either
    assert [p.read_bytes() for p in a._body_path("lines").parent.iterdir()] == [b"current"]


def test_at_capacity_expired_keys_free_space_before_admission(on, monkeypatch):
    c = Clock()
    a, b = two_gates(on, c)
    monkeypatch.setattr(feedgate, "SHARE_MAX_BYTES", 5)
    a.shared("expired", 60, lambda: b"12345")
    c.sleep(feedgate.SHARE_KEEP_S + 1)
    assert b.shared("new", 60, lambda: b"abcde")[0] == b"abcde"
    assert a.shared("new", 60, lambda: b"unnecessary")[0::2] == (b"abcde", True)
    assert [p.read_bytes() for p in a._body_path("new").parent.iterdir()] == [b"abcde"]


def test_oversize_replacement_cannot_pin_old_bytes_or_invalidate_newer_lease(on, monkeypatch):
    c = Clock()
    a, b = two_gates(on, c)
    monkeypatch.setattr(feedgate, "SHARE_MAX_BYTES", 4)
    a.shared("old", 1, lambda: b"xxxx")
    c.sleep(2)
    assert a.shared("old", 1, lambda: b"too large")[0::2] == (b"too large", False)
    b.shared("other", 1, lambda: b"abcd")
    assert a.shared("other", 1, lambda: b"retry")[0::2] == (b"abcd", True)
    paths = list(a._body_path("old").parent.iterdir())
    assert len(paths) == 1 and paths[0].read_bytes() == b"abcd"


def test_unreadable_generation_takes_a_new_lease_and_future_entries_are_not_reused(on):
    c = Clock()
    a, b = two_gates(on, c)
    a.shared("key", 60, lambda: b"1234")
    stored, = a._body_path("key").parent.iterdir()
    stored.write_bytes(b"incomplete")
    assert b.shared("key", 60, lambda: b"fresh")[0::2] == (b"fresh", False)
    c.t -= 1
    assert a.shared("key", 60, lambda: b"after clock correction")[0::2] == (b"after clock correction", False)


def test_concurrent_writer_does_not_charge_bytes_twice(on, monkeypatch):
    # Admit two writes that fit individually, but never simultaneously.
    c = Clock()
    a, b = two_gates(on, c)
    monkeypatch.setattr(feedgate, "SHARE_MAX_BYTES", 4)
    write = Path.write_bytes
    writing = []

    def interleave(path, data):
        if data == b"aaaa" and not writing:
            writing.append(True)
            assert b.shared("B", 60, lambda: b"bbbb")[0] == b"bbbb"
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", interleave)
    assert a.shared("A", 60, lambda: b"aaaa")[0] == b"aaaa"
    assert writing
    assert a.shared("B", 60, lambda: b"new")[0::2] == (b"bbbb", True)
    assert [f.read_bytes() for f in a._body_path("B").parent.iterdir()] == [b"bbbb"]


def test_time_of_answer_is_checked_after_acquiring_the_store(on, monkeypatch):
    c = Clock()
    a, b = two_gates(on, c)
    txn = a._txn

    def waited(fn):
        monkeypatch.setattr(a, "_txn", txn)
        c.sleep(0.05)
        b.shared("slate", 30, lambda: b"won the lock")
        return txn(fn)

    monkeypatch.setattr(a, "_txn", waited)
    assert a.shared("slate", 30, lambda: b"unneeded")[0::2] == (b"won the lock", True)

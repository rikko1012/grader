"""prices-fix-1221: regressions for PR #480's pre-ship review. Fixture data only; no provider access.
1. A Dabble poll / deadline (new stamp) on a stale-served route answers with the previous body while ONE background build runs.
2. supplemental_quotes.attach: one build under concurrent readers, stale copy while building, fail-closed outcomes cached.
3. workspace_game_books.priced: one filtered copy across seconds, one parse under concurrent readers.
4. SPORTS_HARDROCK_NBA=0 removes NBA from the relay status, decoding, ingestion and the web table."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

import book_providers as bp
import server
import supplemental_quotes as sq
import workspace_game_books as wgb


@pytest.fixture
def isolated_shared(monkeypatch):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    bp.reset()
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    yield
    bp.reset()


def _publish(at, sport="nba", ends=None):
    st = bp.state("dabble")
    st.update(at=at, deadlines={sport: tuple(ends or (time.time() + 600,))}, withdrawn_at=None)


# ------------------------------------------------------------------------------------------------------------- 1. Dabble

def test_two_dabble_polls_serve_the_last_answer_while_one_build_runs(isolated_shared, monkeypatch):
    key, gate, builds = ("t-book-lines-1221",), threading.Event(), []

    def compute():
        builds.append(bp.state("dabble")["at"])
        if len(builds) > 1:
            assert gate.wait(10)
        return 200, json.dumps({"n": len(builds)}).encode()

    def read():
        return bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, stale=270)

    _publish(1000.0)
    assert read() == (200, b'{"n": 1}') and builds == [1000.0]
    _publish(1180.0)                                  # the next Dabble poll: a new stamp
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=32) as pool:
        got = list(pool.map(lambda _: read(), range(200)))
    assert time.time() - t0 < 5                      # nobody waited for the build
    assert all(g == (200, b'{"n": 1}') for g in got)
    _until(lambda: len(builds) == 2)
    assert builds == [1000.0, 1180.0]                # exactly one background build for the new stamp
    _publish(1360.0)                                 # a third poll while that build still runs: still the last answer,
    assert read() == (200, b'{"n": 1}')              # no second concurrent build
    gate.set()
    _until(lambda: bp._DABBLE_LAST[key][0][1] == 1180.0 and bp._DABBLE_BG[key] < 0)
    monkeypatch.setattr(bp, "DABBLE_RETRY_S", 0.0)
    assert read() == (200, b'{"n": 2}')              # the 1180 answer while the 1360 build runs behind it
    _until(lambda: bp._DABBLE_LAST[key][0][1] == 1360.0)
    assert read() == (200, b'{"n": 3}') and len(builds) == 3   # the current stamp's answer, served directly


def _until(cond, s=5.0):
    end = time.time() + s
    while not cond():
        assert time.time() < end
        time.sleep(.01)


def test_a_dabble_change_never_touches_sports_dabble_does_not_list_or_has_no_offers(isolated_shared):
    _publish(1000.0, "nba")
    assert bp._dabble_key(("soccer", "tennis")) == ()
    assert bp._dabble_key(("nfl",)) == ()            # listed, but no current Dabble offer
    assert bp._dabble_key(("nba",))[:2] == ("dabble", 1000.0)
    _publish(1180.0, "nba")
    assert bp._dabble_key(("nfl",)) == ()


def test_routes_without_a_stale_window_still_never_serve_across_a_deadline(isolated_shared):
    calls = []

    def compute():
        calls.append(1)
        return 200, str(len(calls)).encode()
    _publish(1000.0)
    assert bp.shared_with_dabble(server, ("t-line-1221",), compute, ("nba",), ttl=30) == (200, b"1")
    _publish(1180.0)
    assert bp.shared_with_dabble(server, ("t-line-1221",), compute, ("nba",), ttl=30) == (200, b"2")


def test_a_passed_dabble_deadline_is_never_served_stale(isolated_shared):
    calls = []

    def compute():
        calls.append(1)
        return 200, str(len(calls)).encode()
    key, now = ("t-deadline-1221",), time.time()
    _publish(1000.0, ends=(now + 600,))
    assert bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, stale=270) == (200, b"1")
    _publish(1000.0, ends=(now - 1,))                            # the offer's deadline has passed: no stale copy
    assert bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, stale=270) == (200, b"2")
    st = bp.state("dabble")
    _publish(1180.0, ends=(now - 1,))
    st["withdrawn_at"] = 1180.0                                  # a withdrawal: waits for the new build too
    assert bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, stale=270) == (200, b"3")


def test_the_last_answer_is_not_served_past_its_stale_window(isolated_shared, monkeypatch):
    calls = []

    def compute():
        calls.append(1)
        return 200, str(len(calls)).encode()
    key = ("t-window-1221",)
    _publish(1000.0)
    assert bp.shared_with_dabble(server, key, compute, ("nba",), ttl=1, stale=1) == (200, b"1")
    stamp, st, body, built = bp._DABBLE_LAST[key]
    bp._DABBLE_LAST[key] = (stamp, st, body, built - 5)          # built 5 s ago: past ttl 1 + stale 1
    _publish(1180.0)
    assert bp.shared_with_dabble(server, key, compute, ("nba",), ttl=1, stale=1) == (200, b"2")   # waited for the build


# ---------------------------------------------------------------------------------------------------- 2. attach()

T = 1_766_000_000.0


@pytest.fixture
def attach_env(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_BUILDING", {})
    monkeypatch.setattr(sq.novig_quotes, "snapshot", lambda sport, now: None)
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ("same",))
    monkeypatch.setattr(sq, "_other", lambda sport, now: [{"book": "fanduel"}])
    monkeypatch.setattr(sq, "record_iter", lambda sport, snap, body: [])
    body = b'{"records":[]}'
    return body, {"body": body, "at": T}


def _row(i=0):
    return {"offer": {"platform": "fanduel", "line": 5.5 + i}}


def test_attach_builds_once_under_concurrent_readers(attach_env, monkeypatch):
    body, snap = attach_env
    builds, gate = [], threading.Event()

    def build(sport, records, quotes, now):
        builds.append(1)
        assert gate.wait(10)
        return [_row()], T + 600
    monkeypatch.setattr(sq, "build", build)
    with ThreadPoolExecutor(max_workers=24) as pool:
        futs = [pool.submit(sq.attach, "wnba", snap, body, lambda: T) for _ in range(48)]
        time.sleep(.3)
        gate.set()
        got = [f.result(10) for f in futs]
    assert builds == [1]
    assert all(g is got[0] for g in got) and b"comparison_rows" in got[0]


def test_attach_serves_the_last_body_while_rebuilding_and_never_waits(attach_env, monkeypatch):
    body, snap = attach_env
    gate, builds = threading.Event(), []

    def build(sport, records, quotes, now):
        builds.append(now)
        if len(builds) > 1:
            assert gate.wait(10)
        return [_row(len(builds))], T + 600
    monkeypatch.setattr(sq, "build", build)
    first = sq.attach("wnba", snap, body, lambda: T)
    assert b"comparison_rows" in first
    leader = threading.Thread(target=sq.attach, args=("wnba", snap, body, lambda: T + 50))   # past the 45 s refresh
    leader.start()
    for _ in range(100):
        if len(builds) == 2:
            break
        time.sleep(.01)
    t0 = time.time()
    assert sq.attach("wnba", snap, body, lambda: T + 50) is first            # stale copy, at once
    assert time.time() - t0 < .5
    gate.set()
    leader.join(10)
    assert builds == [T, T + 50]


def test_attach_caches_fail_closed_outcomes(attach_env, monkeypatch):
    body, snap = attach_env
    builds = []

    def build(sport, records, quotes, now):
        builds.append(1)
        return [_row(i) for i in range(sq.MAX_ROWS + 1)], T + 600
    monkeypatch.setattr(sq, "build", build)
    for i in range(20):
        assert sq.attach("wnba", snap, body, lambda: T + i * .1) is body
    assert builds == [1]                                                     # row_budget kept, not rebuilt per request
    assert sq.attach("wnba", snap, body, lambda: T + sq.NEGATIVE_S + 1) is body and builds == [1, 1]

    def boom(*a):
        builds.append("x")
        raise RuntimeError("feed")
    monkeypatch.setattr(sq, "build", boom)
    sq.CACHE.clear()
    for _ in range(5):
        assert sq.attach("wnba", snap, body, lambda: T) is body
    assert builds.count("x") == 1


def test_no_match_is_kept_for_the_refresh_window_not_five_seconds(attach_env, monkeypatch):
    body, snap = attach_env
    builds = []
    monkeypatch.setattr(sq, "build", lambda *a: builds.append(1) or ([], float("inf")))
    assert sq.attach("wnba", snap, body, lambda: T) is body
    assert sq.attach("wnba", snap, body, lambda: T + 30) is body
    assert builds == [1]
    assert sq.build("wnba", [], [], T) == ([], float("inf"))


def test_unchanged_rows_keep_the_same_bytes_object(attach_env, monkeypatch):
    body, snap = attach_env
    monkeypatch.setattr(sq, "build", lambda *a: ([_row()], T + 600))
    first = sq.attach("wnba", snap, body, lambda: T)
    again = sq.attach("wnba", snap, body, lambda: T + 50)                    # rebuilt after the refresh window
    assert again is first


def test_switch_change_never_serves_the_stale_copy(attach_env, monkeypatch):
    body, snap = attach_env
    monkeypatch.setattr(sq, "build", lambda *a: ([_row()], T + 600))
    first = sq.attach("wnba", snap, body, lambda: T)
    assert first is not body
    sq._BUILDING["wnba"] = threading.Event()                                 # a build is running
    monkeypatch.setattr(sq, "WAIT_S", .05)
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ("switched-off",))
    assert sq.attach("wnba", snap, body, lambda: T + 1) is body
    sq._BUILDING.clear()


# ----------------------------------------------------------------------------------------------------- 3. priced()

def test_priced_reuses_one_copy_across_seconds_and_parses_once(monkeypatch):
    src = b'{"league":"nba","events":[{"reference_props":[]}]}'
    monkeypatch.setattr(wgb, "shared", lambda srv, league: (200, src))
    monkeypatch.setattr(wgb, "_PRICED", {})
    calls, gate = [], threading.Event()
    real = wgb._priced

    def counted(body, league, now):
        calls.append(now)
        gate.wait(5)
        return real(body, league, now)
    monkeypatch.setattr(wgb, "_priced", counted)
    with ThreadPoolExecutor(max_workers=16) as pool:
        futs = [pool.submit(wgb.priced, None, "nba") for _ in range(32)]
        time.sleep(.2)
        gate.set()
        got = [f.result(10)[1] for f in futs]
    assert len(calls) == 1 and all(g is got[0] for g in got)
    t = time.time
    monkeypatch.setattr(wgb.time, "time", lambda: t() + 2)                   # a later second, same snapshot
    assert wgb.priced(None, "nba")[1] is got[0] and len(calls) == 1
    monkeypatch.setattr(wgb.time, "time", lambda: t() + wgb.PRICED_TTL_S + 1)
    assert wgb.priced(None, "nba")[1] == got[0] and len(calls) == 2         # re-filtered after the TTL
    monkeypatch.setattr(wgb.time, "time", t)
    new = src + b" "
    monkeypatch.setattr(wgb, "shared", lambda srv, league: (200, new))      # a new shared snapshot: filtered again
    wgb._PRICED.clear()
    wgb.priced(None, "nba")
    assert len(calls) == 3


# -------------------------------------------------------------------------------------------------- 4. Hard Rock NBA

def test_sports_hardrock_nba_zero_removes_nba(monkeypatch):
    from sports.books import hardrock, hardrock_relay
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.delenv("SPORTS_HARDROCK_NBA", raising=False)
    assert hardrock.relay_leagues() == ("nfl", "nba") and hardrock.HardRock().leagues == ("nfl", "nba")
    assert hardrock_relay.status()["supported_leagues"] == ["nfl", "nba"]
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "0")
    assert hardrock.relay_leagues() == ("nfl",) and hardrock.HardRock().leagues == ("nfl",)
    assert hardrock_relay.status()["supported_leagues"] == ["nfl"]
    assert list(hardrock_relay.read_batches(None, "nba", None)) == []       # no ingestion (returns before any db read)
    from scripts import collect_hardrock
    state = dict(queue=0, queued=0, written=0, errors=0, supported_leagues=hardrock_relay.status()["supported_leagues"])
    assert collect_hardrock._supported(state) == {"nfl"}                    # the collector never pages NBA


def test_web_table_follows_the_same_switch(monkeypatch):
    for k, v in (("SCOUT_BOOK_HARDROCK", "1"), ("SCOUT_PICKEM_EXTRA", "1"), ("SCOUT_RESEARCH_1220", "1")):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SPORTS_HARDROCK_NBA", raising=False)
    assert bp.providers()["hardrockbet"]["sports"] == ["nfl", "nba"]
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "0")
    assert bp.providers()["hardrockbet"]["sports"] == ["nfl"]


def test_nba_capture_in_the_spool_is_skipped_after_rollback_and_nfl_still_ingests(tmp_path, monkeypatch):
    from scripts.collect_hardrock import compact
    from sports.books import hardrock_relay as relay, store
    from sports.tests.test_hardrock_1209 import F, NOW, game
    from sports.tests.test_hardrock_nba_1221 import capture as nba_capture, sample
    monkeypatch.delenv("SPORTS_HARDROCK_STATE", raising=False)
    monkeypatch.setattr(relay, "root", lambda: tmp_path / "spool")
    monkeypatch.setattr(relay, "now_utc", lambda: NOW)
    monkeypatch.delenv("SPORTS_HARDROCK_NBA", raising=False)
    nba = relay.decode(nba_capture(sample(), "nba"), now=NOW)           # accepted while NBA is on
    nfl = relay.decode(relay.pack(dict(observed_at=NOW.isoformat(), league="nfl", state="oh", ladder=F["ladder"],
                                       event=compact(game()))), now=NOW)
    relay.flush(nba)
    relay.flush(nfl)
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "0")
    with pytest.raises(ValueError):
        relay.decode(nba_capture(sample(), "nba"), now=NOW)              # uploads refused
    db = store.connect(path=tmp_path / "books.db", dsn="")
    try:
        later = NOW + timedelta(seconds=20)
        assert len(list(relay.read_batches(db, "nfl", later))) == 1       # the NBA frame ahead of it does not stall NFL
        assert list(relay.read_batches(db, "nba", later)) == []
        assert not db.all("SELECT key FROM sports_book_settings WHERE key LIKE 'hardrock_relay:nba:event:%'")
    finally:
        db.close()


def test_an_ordinary_dabble_poll_changes_only_the_soft_part_of_the_stamp(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tests.test_pickem_readers import Fake, NOW as POLL
    bp.reset()
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "1")
    monkeypatch.setattr(bp, "start", lambda *a: False)
    src = Fake()

    def tick(now):
        bp.poll_one("dabble", lambda d: bp.poll_dabble(d, now=now, fetch=src, sleep=lambda s: None), tmp_path, now=now)
    clock = [POLL]
    monkeypatch.setattr(bp, "time", SimpleNamespace(time=lambda: clock[0], sleep=lambda s: None))
    tick(POLL)
    before = bp._dabble_key(("cs2", "lol"))
    assert before[:2] == ("dabble", POLL)
    clock[0] = POLL + 180
    tick(POLL + 180)
    after = bp._dabble_key(("cs2", "lol"))
    assert after[1] == POLL + 180 and after != before
    assert bp._dabble_hard(after) == bp._dabble_hard(before)              # served stale while one build runs
    bp.reset()

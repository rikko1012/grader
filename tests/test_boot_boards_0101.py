"""G8c (SCOUT_SAVED_BOARD_BOOT_0101): first boards after a WEB restart come from
a saved last good board at once (NFL up to 5 min, Soccer 2 min, NHL inside its
existing snapshot/history clocks), rebuilt through the new web code, switches,
self-audit holds and current clock."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
import time
import pytest

import board_handoff as bh
import boot_boards
import league_ready as lr
import self_audit
import server
import supplemental_quotes as sq
import workspace_expansion as we
import workspace_newsports as wn
import workspace_ready as wr
import workspace_sports as ws


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Srv:
    compress_br = staticmethod(server.compress_br)
    GZIP_MIN = server.GZIP_MIN
    brotli = server.brotli
    _RESULTS = {}

    @staticmethod
    def _board_stale(key):
        return 60


@pytest.fixture
def env(tmp_path, monkeypatch):
    ws.reset()
    we.reset()
    wn.reset()
    bh.reset()
    lr.reset()
    wr.reset()
    boot_boards.reset(clear_dir=True)
    boot_boards.configure(tmp_path)
    monkeypatch.setenv("SCOUT_SAVED_BOARD_BOOT_0101", "1")
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ((), (), None, None, ()))
    import card_books
    monkeypatch.setattr(card_books, "prepare", lambda *a: None)
    import grade_every
    monkeypatch.setattr(grade_every, "board_body", lambda sport, body, **kw: body)
    monkeypatch.setattr(grade_every, "enabled", lambda: False)
    yield tmp_path
    ws.reset()
    we.reset()
    wn.reset()
    bh.reset()
    lr.reset()
    wr.reset()
    boot_boards.reset(clear_dir=True)


def _nfl_head(now_ts: float, *, start_in: float = 7200.0):
    as_of = _iso(now_ts - 15)
    start_iso = _iso(now_ts + start_in)
    return {
        "league": "nfl",
        "version": "ui-snap-1",
        "as_of": as_of,
        "built_at": as_of,
        "stats": {"pass_yds": "Pass Yards"},
        "events": {
            "nfl:ev:1": {
                "id": "nfl:ev:1",
                "start_utc": start_iso,
                "home": {"team_id": "t1", "abbr": "KC"},
                "away": {"team_id": "t2", "abbr": "BUF"},
            }
        },
        "markets": [{
            "e": "nfl:ev:1",
            "pid": "nfl:p:1",
            "pl": "Test Quarterback",
            "tm": "KC",
            "tid": "t1",
            "st": "pass_yds",
            "k": "nfl:ev:1|nfl:p:1|pass_yds|full_game",
            "q": [{
                "p": "prizepicks",
                "r": "nfl-pp-1",
                "l": 255.5,
                "t": as_of,
                "s": start_iso,
                "o": [1, 1],
                "m": [1.0, 1.0],
                "d": [None, None],
                "v": "standard",
                "sc": {"po": 0.58, "pu": 0.42, "pp": 0.0, "mu": 268.0},
            }],
        }],
    }


def _soccer_doc(now_ts: float, *, start_in: float = 7200.0, obs_age: float = 10.0):
    start_iso = _iso(now_ts + start_in)
    obs_iso = _iso(now_ts - obs_age)
    offer = {
        "sport": "soccer", "platform": "underdog", "offer_id": "soc-ud-1",
        "event_id": "soccer:underdog:101", "player_id": "soccer:underdog:201",
        "player": "Test Striker", "team": "ARS", "opponent": "CHE", "teams": ["ARS", "CHE"],
        "match": "ARS @ CHE", "stat": "shots", "label": "Shots", "scope": "full_game",
        "line": 2.5, "variant": "standard", "start": start_iso, "observed_at": obs_iso,
        "revision": "b" * 64,
        "sides": {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}},
    }
    return {
        "sport": "soccer",
        "sources": {"underdog": {"ok": True, "checked_at": obs_iso}},
        "offers": [offer],
        "research": {},
        "forecasts": {},
    }


def _nhl_doc(now_ts: float, *, built_age: float = 15.0, start_in: float = 7200.0):
    built_iso = _iso(now_ts - built_age)
    obs_iso = _iso(now_ts - built_age - 2)
    start_iso = _iso(now_ts + start_in)
    exp_iso = _iso(now_ts + 240)
    oid = "nhl-ud-1"
    rid = "n-" + hashlib.sha256(f"nhl|underdog|{oid}".encode()).hexdigest()[:24]
    return {
        "schema": wn.SCHEMA,
        "version": "test-nhl-1",
        "sport": "nhl",
        "built_at": built_iso,
        "expires_at": _iso(now_ts + wn.SNAPSHOT_MAX_AGE_S - built_age),
        "feeds": {"underdog": {"state": "ok", "at": obs_iso}},
        "source": {"last_success": _iso(now_ts - 60), "age_s": 60.0, "max_age_s": 21600},
        "counts": {"rows": 1},
        "rows": [{
            "row_id": rid,
            "no_forecast": "no_forecast",
            "offer": {
                "sport": "nhl", "platform": "underdog", "offer_id": oid,
                "event_id": "nhl:underdog:301", "player_id": "nhl:underdog:401",
                "player": "Test Skater", "role": "C", "team": "TOR", "team_name": "Toronto",
                "teams": ["TOR", "BOS"], "opponent": "BOS", "opponent_name": "Boston",
                "match": "TOR @ BOS", "stat": "shots_on_goal", "label": "Shots on Goal",
                "scope": "full_game", "line": 2.5, "variant": "standard", "start": start_iso,
                "sides": {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}},
                "revision": "c" * 64, "observed_at": obs_iso,
            },
            "quote": {
                "observed_at": obs_iso, "age_s": 2.0, "fresh": True,
                "evaluated_at": built_iso, "expires_at": exp_iso,
            },
        }],
    }


def test_nfl_web_restart_serves_saved_board_at_once_up_to_5min_across_code_deploy(env, monkeypatch):
    """Reproduces 14:27-14:29Z NFL board_starting (9.1s waits) after a web deploy:
    even when board_handoff rejects code() mismatch and live sports is slow, 700 readers
    get NFL at once (up to 300s) and switch to the live board the instant it arrives."""
    now = time.time()
    saved_at = now - 260.0  # 4m20s old (<= 5 min = 300s, > board_handoff 110s!)
    head = _nfl_head(now)
    boot_boards.save_major("nfl", head, None, None, saved_at, sync=True)

    # Simulate a brand-new web process after a code deploy: empty memory, board_handoff=None
    ws.reset()
    wr.reset()
    bh.reset()
    monkeypatch.setattr(bh, "first", lambda *a, **k: None)
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: None)

    gate = threading.Event()
    started = threading.Event()
    calls = []

    def slow_make(srv, sport):
        calls.append(sport)
        started.set()
        assert gate.wait(20)
        ws._SNAP[sport] = dict(ws._SNAP[sport], body=b'{"live":1}', gen=1, at=time.time())
        return b'{"sport":"nfl","live":1,"records":[]}', ws._SNAP[sport], None

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=40) as pool:
        results = list(pool.map(lambda _: wr.answer(_Srv, "nfl", slow_make), range(200)))
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"expected instant boot board, waited {elapsed:.2f}s"
    assert started.wait(5.0)
    assert calls == ["nfl"]
    assert all(r and r["body"] == results[0]["body"] for r in results)
    doc = json.loads(results[0]["body"])
    assert doc["sport"] == "nfl" and len(doc["records"]) == 1
    assert boot_boards.STATS["built"] == 1 and boot_boards.STATS["served"] == 200
    # Live _SNAP was NOT mutated, so slip checks cannot mistake a 4m20s boot board for live!
    assert ws._SNAP["nfl"]["body"] is None

    # Past 5 min (301s): boot board MUST refuse (never extends age cap)
    boot_boards.reset()
    assert boot_boards.first_major(_Srv, "nfl", now=saved_at + 301.0) is None

    # Once live NFL completes, boot fallback drops permanently
    gate.set()
    end = time.monotonic() + 10.0
    while "nfl" not in wr._READY and time.monotonic() < end:
        time.sleep(0.01)
    assert "nfl" in boot_boards._LIVE
    assert boot_boards.first_major(_Srv, "nfl", now=now) is None


def test_soccer_web_restart_serves_saved_board_at_once_up_to_2min_even_when_sports_503(env, monkeypatch):
    """Reproduces 14:25:04 + 14:26:18 soccer board_unavailable after web restart:
    saved full doc (<= 120s) serves 200 OK at once even while sports returns 503;
    past 120s fails closed; OFF switch reproduces old None (503) behavior."""
    now = time.time()
    saved_at = now - 105.0  # 1m45s old (<= 2 min = 120s)
    doc = _soccer_doc(now, obs_age=110.0)
    boot_boards.save_expansion("soccer", doc, saved_at, sync=True)

    we.reset()
    lr.reset()
    bh.reset()
    monkeypatch.setattr(bh, "first", lambda *a, **k: None)

    # Sports service is down / 503 on both tries (14:25:04 and 14:26:18)
    def failing_make(srv, sport):
        return None, None

    got = lr.answer(_Srv, "soccer", failing_make)
    assert got is not None
    raw = got["raw"] if got["raw"] is not None else server.brotli.decompress(got["br"])
    parsed = json.loads(raw)
    assert parsed["sport"] == "soccer" and len(parsed["records"]) == 1

    # Immediate second request during _FAILED cooldown STILL gets saved board (not 503!)
    lr._FAILED["soccer"] = time.time()
    got2 = lr.answer(_Srv, "soccer", failing_make)
    assert got2 is not None and got2["etag"] == got["etag"]

    # Past 2 min (121s): refuses!
    boot_boards.reset()
    assert boot_boards.first_league(_Srv, "soccer", now=saved_at + 121.0) is None

    # Switch OFF restores exact prior behavior (returns None -> 503 board_unavailable)
    monkeypatch.setenv("SCOUT_SAVED_BOARD_BOOT_0101", "0")
    assert boot_boards.first_league(_Srv, "soccer", now=now) is None


def test_nhl_web_restart_serves_saved_board_inside_snapshot_clock_and_never_extends_expiry(env, monkeypatch):
    """Reproduces 'nhl once' on web restart: serves inside SNAPSHOT_MAX_AGE_S (180s),
    fails closed once built_at + 180s passes, and drops started/expired rows."""
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    now = time.time()
    doc = _nhl_doc(now, built_age=25.0)
    boot_boards.save_newsports("nhl", doc, now - 25.0, sync=True)

    wn.reset()
    lr.reset()
    bh.reset()
    monkeypatch.setattr(bh, "first", lambda *a, **k: None)

    got = boot_boards.first_league(_Srv, "nhl", now=now)
    assert got is not None
    parsed = json.loads(got["body"])
    assert parsed["sport"] == "nhl" and len(parsed["records"]) == 1

    # Past built_at + SNAPSHOT_MAX_AGE_S (180s): refuses even though saved_at might be close
    boot_boards.reset()
    assert boot_boards.first_league(_Srv, "nhl", now=now + wn.SNAPSHOT_MAX_AGE_S - 20.0) is None


def test_boot_board_fails_closed_on_started_games_corruption_and_applies_new_self_audit_holds(env, monkeypatch):
    now = time.time()
    # 1. Started game in saved NFL snapshot is dropped at current `now` -> empty -> returns None
    started_head = _nfl_head(now, start_in=-10.0)
    boot_boards.save_major("nfl", started_head, None, None, now - 10.0, sync=True)
    assert boot_boards.first_major(_Srv, "nfl", now=now) is None

    # 2. Tampered file fails SHA-256 checksum cleanly -> returns None
    good_head = _nfl_head(now, start_in=3600.0)
    boot_boards.save_major("nfl", good_head, None, None, now - 10.0, sync=True)
    assert boot_boards.first_major(_Srv, "nfl", now=now) is not None
    p = env / boot_boards.DIR_NAME / "nfl.bin"
    raw = bytearray(p.read_bytes())
    raw[-3] ^= 0xFF
    p.write_bytes(raw)
    boot_boards.reset()
    assert boot_boards.first_major(_Srv, "nfl", now=now) is None

    # 3. Switch / self-audit hold change invalidates cached boot answer and applies new holds
    boot_boards.save_major("nfl", good_head, None, None, now - 10.0, sync=True)
    first = boot_boards.first_major(_Srv, "nfl", now=now)
    assert first is not None and boot_boards.STATS["built"] == 1
    monkeypatch.setattr(self_audit, "enabled", lambda: True)
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: {("prizepicks", "nfl-pp-1"): {"why": "audit"}})
    second = boot_boards.first_major(_Srv, "nfl", now=now + 2.0)
    assert second is not None and boot_boards.STATS["built"] == 2


def test_async_save_flush_failed_cooldown_and_switch_off_rollback(env, monkeypatch):
    """Async writer + flush() persists safely; _FAILED cooldown on NFL still serves saved board;
    SCOUT_SAVED_BOARD_BOOT_0101=0 writes nothing and serves nothing (byte-identical rollback)."""
    now = time.time()
    head = _nfl_head(now)

    # Switch OFF writes nothing and serves nothing
    monkeypatch.setenv("SCOUT_SAVED_BOARD_BOOT_0101", "0")
    boot_boards.save_major("nfl", head, None, None, now - 5.0, sync=False)
    boot_boards.flush()
    assert not (env / boot_boards.DIR_NAME / "nfl.bin").exists()
    assert boot_boards.first_major(_Srv, "nfl", now=now) is None

    # Switch ON: async save + flush persists atomically and serves even during _FAILED cooldown
    monkeypatch.setenv("SCOUT_SAVED_BOARD_BOOT_0101", "1")
    boot_boards.reset()
    boot_boards.save_major("nfl", head, None, None, now - 20.0, sync=False)
    boot_boards.flush()
    # Wait briefly if the background writer already popped _PENDING before flush()
    end = time.monotonic() + 5.0
    while not (env / boot_boards.DIR_NAME / "nfl.bin").exists() and time.monotonic() < end:
        time.sleep(0.01)
    assert (env / boot_boards.DIR_NAME / "nfl.bin").exists()

    ws.reset()
    wr.reset()
    bh.reset()
    monkeypatch.setattr(bh, "first", lambda *a, **k: None)
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: None)
    wr._FAILED["nfl"] = time.time() + 60.0  # live sports failed recently
    got = wr.answer(_Srv, "nfl", lambda srv, s: (None, None, None))
    assert got is not None and json.loads(got["body"])["sport"] == "nfl"


def test_nba_saved_board_reads_its_own_lineup_notices(monkeypatch):
    """A changed starting five in the saved board holds the line on the first board too."""
    import time
    import workspace_sports as ws
    seen = []
    monkeypatch.setattr(ws, "_starter_notices", lambda s, head, now: seen.append(head) or ("notice",))
    real = ws._nba_starter_pass
    got = []

    def spy(head, cands, now, notices=None, pending=None):
        got.append(notices)
        return real(head, cands, now, notices, pending)
    monkeypatch.setattr(ws, "_nba_starter_pass", spy)
    head = {"league": "nba", "part": "primary", "events": {}, "rows": []}
    monkeypatch.setattr(ws, "_candidates", lambda *a: ([], {}))
    ws.build_boot_body("nba", head, None, None, time.time())
    assert got == [None] and seen == [head]


def test_saved_board_uses_the_request_deadline_and_keeps_one_build_for_retries(env, monkeypatch):
    """The first reader and all joiners get their time back before the browser aborts."""
    import board_nowait

    now = time.time()
    boot_boards.save_major("nfl", _nfl_head(now), None, None, now - 10, sync=True)
    real = ws.build_boot_body
    waiting, release = threading.Event(), threading.Event()
    calls = []

    def slow(*args):
        calls.append(1)
        waiting.set()
        release.wait(2)
        return real(*args)

    def member():
        with board_nowait.within(.09):
            with pytest.raises(bh.NotYet):
                boot_boards.first_major(_Srv, "nfl")

    monkeypatch.setattr(ws, "build_boot_body", slow)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            first = pool.submit(member)
            assert waiting.wait(1)
            joins = [pool.submit(member) for _ in range(7)]
            for request in [first, *joins]:
                request.result(timeout=.8)
    finally:
        release.set()
    assert boot_boards.first_major(_Srv, "nfl")["body"]
    assert calls == [1]
    assert boot_boards.STATS["built"] == 1


def test_live_board_wakes_saved_board_readers_and_wins_even_during_build(env, monkeypatch):
    now = time.time()
    boot_boards.save_major("nfl", _nfl_head(now), None, None, now - 5, sync=True)
    real = ws.build_boot_body
    waiting, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow(*args):
        waiting.set()
        release.wait(2)
        finished.set()
        return real(*args)

    monkeypatch.setattr(ws, "build_boot_body", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(boot_boards.first_major, _Srv, "nfl")
        try:
            assert waiting.wait(1)
            boot_boards.mark_live("nfl")
            assert request.result(timeout=.8) is None
        finally:
            release.set()
        assert finished.wait(1)
    assert boot_boards.first_major(_Srv, "nfl") is None
    assert boot_boards.STATS["built"] == 0


def test_saved_board_that_expires_during_compression_is_never_delivered(env, monkeypatch):
    now = time.time()
    boot_boards.save_major("nfl", _nfl_head(now), None, None, now - 299.9, sync=True)

    class Slow(_Srv):
        @staticmethod
        def compress_br(body, kind):
            time.sleep(.14)
            return _Srv.compress_br(body, kind)

    assert boot_boards.first_major(Slow, "nfl", now) is None
    assert boot_boards.STATS["served"] == 0


def test_a_saved_board_does_not_replace_the_live_grade_cache(env, monkeypatch):
    import grade_every
    now = time.time()
    boot_boards.save_major("nfl", _nfl_head(now), None, None, now - 5, sync=True)
    published = object()
    monkeypatch.setattr(grade_every, "_OUT", {("nfl", None): published})
    monkeypatch.setattr(grade_every, "enabled", lambda: True)
    seen = []

    def isolated(sport, body, **kw):
        seen.append(sport)
        assert kw["checkpoint"]()
        return body, {}, {}

    monkeypatch.setattr(grade_every, "build", isolated)
    assert boot_boards.first_major(_Srv, "nfl")["body"]
    assert seen == ["nfl"] and grade_every._OUT["nfl", None] is published


def test_saved_board_real_grade_matches_an_isolated_read_without_publishing(env, monkeypatch):
    import grade_every

    now = time.time()
    saved = now - 5
    head = _nfl_head(now)
    boot_boards.save_major("nfl", head, None, None, saved, sync=True)
    monkeypatch.setattr(grade_every, "_OUT", {})
    monkeypatch.setattr(grade_every, "enabled", lambda: True)
    raw, _ = ws.build_boot_body("nfl", head, None, None, saved, now)
    expected = grade_every.build("nfl", raw, drop=True, funding={}, report=False)[0]
    got = boot_boards.first_major(_Srv, "nfl", now)
    assert got and json.loads(got["body"])["records"] == json.loads(expected)["records"]
    assert json.loads(got["body"])["records"]
    assert not grade_every._OUT


def test_saved_board_declines_pressure_without_stranding_readers(env, monkeypatch):
    import membudget

    now = time.time()
    boot_boards.save_major("nfl", _nfl_head(now), None, None, now - 5, sync=True)
    with monkeypatch.context() as patch:
        patch.setattr(membudget, "_optional_check", lambda *args: (False, 0))
        patch.setattr(boot_boards, "_read_disk", lambda *args: pytest.fail("no room to load disk"))
        assert boot_boards.first_major(_Srv, "nfl") is None
        assert not boot_boards._LOADS
    assert boot_boards.first_major(_Srv, "nfl")["body"]


def test_slow_saved_read_and_foreground_work_share_the_league_wait(env, monkeypatch):
    import board_nowait

    seen = []
    def slow(*args, **kwargs):
        seen.append(board_nowait.time_left(30))
        time.sleep(.05)

    def saved(*args, **kwargs):
        seen.append(board_nowait.time_left(30))
        raise bh.NotYet()

    monkeypatch.setattr(bh, "FIRST_WAIT_S", .25)
    monkeypatch.setattr(lr, "_first", slow)
    monkeypatch.setattr(boot_boards, "first_league", saved)
    with pytest.raises(bh.NotYet):
        lr._answer(_Srv, "cbb", None)
    assert len(seen) == 2 and seen[1] <= max(0., seen[0] - .04) and seen[0] <= .25
    assert board_nowait.time_left(30) == 30

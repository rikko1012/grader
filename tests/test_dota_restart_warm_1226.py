"""No network. Exercise worker and direct receipts, startup poll and unchanged board parsing."""
from copy import deepcopy
import sqlite3
import time

import pytest

import dota_estimates
import dota_forecast_worker as worker
import dota_pp_direct as pp
import dota_restart as cache
import dota_underdog as ud
import workspace_dota as board
from tests.test_workspace_dota_ud import one_line


@pytest.fixture
def source(tmp_path, monkeypatch):
    for key in ("SCOUT_DOTA_FORECAST_JOB", "SCOUT_DOTA_ENABLED", "SCOUT_DOTA_RESTART_WARM", "SCOUT_DOTA_UD"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "0")
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setattr(worker.Capture, "pp_board", lambda self: None)
    monkeypatch.setattr(board, "_ud_saved", lambda *a: ({}, False))
    ud.reset()
    now = int(time.time())
    body = one_line(choices=(("higher", "active"), ("lower", "suspended")))
    body["games"][0].update(sport_id="DOTA", status="scheduled")
    calls = []

    def read():
        calls.append(1)
        return deepcopy(body)

    monkeypatch.setattr(ud, "_fetch", read)
    yield now, body, calls
    ud.reset()


def test_capture_poll_and_first_board_without_provider_reread(source, monkeypatch):
    now, body, calls = source
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: now)
        worker.Capture().once()
    ud.reset()
    ticks, loads = [], []
    monkeypatch.setattr(dota_estimates, "ready", lambda: bool(loads))
    monkeypatch.setattr(dota_estimates, "current", lambda: loads.append(1))
    monkeypatch.setattr(pp, "board", lambda: None)

    def stop(seconds):
        ticks.append(seconds)
        if len(ticks) == 3:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        pp.poll_forever(sleep=stop)
    assert ticks == [30, pp.POLL_S, pp.POLL_S] and loads == [1]
    monkeypatch.setattr(cache, "_file", lambda: pytest.fail("member disk read"))
    rows, _, feed = board._ud_part(now + 55)
    assert feed["at"] == ud.stamp(now) and feed["state"] == "ok" and calls == [1]
    assert len(rows) == 1
    direct = board.ud_normalize(ud.parse(body, now), ud.stamp(now))[0]
    assert rows[0]["offer"] == direct["offer"]
    assert rows[0]["offer"]["over"]["payout"] == 1 and not rows[0]["offer"]["under"]["offered"]
    assert not rows[0]["slip_ok"] and not rows[0]["scout"].get("units")


@pytest.mark.parametrize("reason", ["sport", "already_started", "conflict", "suspended", "future", "stale",
                                     "checksum", "empty", "expired", "clockless", "disabled", "oversize",
                                     "wrong_line", "wrong_prop", "unsupported_rule", "cross_match"])
def test_failed_restore_never_changes_live_board(source, reason, monkeypatch):
    now, body, calls = source
    at = now
    line = body["over_under_lines"][0]
    if reason == "sport":
        body["games"][0]["sport_id"] = "LOL"
    elif reason == "already_started":
        body["games"][0]["scheduled_at"] = ud.stamp(now - 1)
    elif reason == "conflict":
        body["over_under_lines"].append(dict(line, stat_value="7"))
    elif reason == "suspended":
        line["status"] = "suspended"
    elif reason == "future":
        at += 60
    elif reason == "stale":
        at -= ud.STALE_MIN * 60 - board.SNAP_MAX_AGE_S
    elif reason == "expired":
        line["expires_at"] = ud.stamp(now - 1)
    elif reason == "clockless":
        line["expires_at"] = "2026-12-26T00:00:00"
    elif reason == "wrong_line":
        line["options"][0]["over_under_line_id"] = "L2"
    elif reason == "wrong_prop":
        line["over_under_id"] = "OU2"
    elif reason == "unsupported_rule":
        line["over_under"]["appearance_stat"]["graded_by"] = "unverified"
    elif reason == "cross_match":
        line["over_under"]["appearance_stat"]["match_id"] = "8"
    elif reason == "oversize":
        monkeypatch.setattr(cache, "MAX_BYTES", 10)
    cache.save(body, ud.stamp(at))
    if reason == "checksum":
        with sqlite3.connect(cache._file()) as db:
            db.execute("UPDATE latest SET sha=x'FFFF'")
        db.close()
    elif reason == "empty":
        cache.save(None, ud.stamp(at))
    elif reason == "disabled":
        monkeypatch.setenv("SCOUT_DOTA_RESTART_WARM", "0")
    cache.warm()
    assert not ud._B["at"] and not calls


def test_expiry_drops_only_affected_offer_and_never_renews_any_timestamp(source, monkeypatch):
    now, body, _ = source
    published = now - 20
    line = body["over_under_lines"][0]
    body["over_under_lines"].append(dict(deepcopy(line), id="L2", stat_value="13.5"))
    line["options"][0]["expires_at"] = ud.stamp(now + board.SNAP_MAX_AGE_S + 10)
    cache.save(body, ud.stamp(published))
    cache.warm()
    assert len(ud.parse(ud.board(now)["body"], now)) == 2
    assert [r["line_id"] for r in ud.parse(ud.board(now + 10)["body"], now + 10)] == ["L2"]
    assert ud.board(now + 10)["at"] == published
    monkeypatch.setattr(ud.threading.Thread, "start", lambda self: None)
    assert ud.board(published + ud.STALE_MIN * 60 - board.SNAP_MAX_AGE_S)["body"] is None


def test_direct_replaces_seed_and_worker_cannot_overwrite_live_read(source, monkeypatch):
    now, body, calls = source
    cache.save(body, ud.stamp(now - 30))
    cache.warm()
    body["over_under_lines"][0]["stat_value"] = "26.5"
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: now)
        ud._refresh(ud._B["gen"])
    assert not ud._B["warm"] and calls == [1]
    cache.save(body, ud.stamp(now - 40))
    cache.warm()
    assert ud.board(now)["at"] == now
    ud.reset()
    cache.warm()
    assert ud.board(now)["body"]["over_under_lines"][0]["stat_value"] == "26.5"


def test_newer_withdrawal_invalidates_seed_and_late_writer(source, monkeypatch):
    now, body, calls = source
    c = worker.Capture()
    then = now - worker.UD_EVERY - 1
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: then)
        c.once()
    cache.warm()
    assert ud._B["at"] == then
    previous = deepcopy(body)
    body["over_under_lines"].clear()
    c.once()
    cache.save(previous, ud.stamp(now - 30))
    cache.warm()
    assert not ud._B["at"] and calls == [1, 1]


def test_optional_store_failure_preserves_direct_and_worker_results(source, monkeypatch):
    now, body, calls = source

    def broken():
        raise OSError("missing volume")

    monkeypatch.setattr(cache, "_file", broken)
    cache.warm()
    c = worker.Capture()
    c.once()
    assert not c.errors and c.written["underdog"] == 1
    ud._refresh(ud._B["gen"])
    assert ud._B["body"] == body and not ud._B["error"] and calls == [1, 1]


def test_preserves_adjusted_prices_without_changing_anchor_or_reviving_suspended_side(source):
    now, body, calls = source
    anchor = body["over_under_lines"][0]
    anchor["options"][1].update(expires_at=ud.stamp(now - 100))
    anchor["over_under"].update(category="player_prop")
    anchor["over_under"]["appearance_stat"].update(graded_by="high_score")
    anchor.update(over_under_id="OU1")
    body["players"][0].update(sport_id="DOTA")
    body["appearances"][0].update(match_type="Game")
    alt = deepcopy(anchor)
    alt.update(id="L2", stat_value="14.5", line_type="alternate")
    alt["options"][0].update(payout_multiplier="0.91")
    body["over_under_lines"].append(alt)
    cache.save(body, ud.stamp(now))
    cache.warm()
    rows, _, feed = board._ud_part(now + 10)
    assert not calls and len(rows) == 1 and feed["at"] == ud.stamp(now)
    assert rows[0]["offer"]["over"]["payout"] == 1.0 and not rows[0]["offer"]["under"]["offered"]
    alt, = board._TL.ud_ladders[board._ud_price_key(rows[0])]
    assert alt["over_multiplier"] == 0.91 and not alt["under"] and alt["line"] == 14.5


def test_tied_conflicting_clocks_hold_until_a_later_success(source):
    now, body, calls = source
    cache.save(body, ud.stamp(now - 3))
    body["over_under_lines"][0].update(stat_value="99.5")
    for _ in range(2):
        cache.save(body, ud.stamp(now - 3))
        cache.warm()
        assert not ud._B["at"]
    cache.save(body, ud.stamp(now))
    cache.warm()
    assert ud._B["at"] == now and not calls


def test_member_fetch_started_during_local_load_wins(source, monkeypatch):
    now, body, calls = source
    cache.save(body, ud.stamp(now - 60))
    real = cache._receipt

    def load(*args):
        result = real(*args)
        with ud._LOCK:
            ud._B.update(gen=ud._B["gen"] + 1, busy=now, tried=now)
        return result

    monkeypatch.setattr(cache, "_receipt", load)
    assert cache.warm()
    assert ud._B["busy"] == now and not ud._B["at"] and not calls

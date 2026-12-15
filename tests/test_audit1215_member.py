"""audit-1215 member cluster: focused regressions for the member-surface findings (workspace_api / workspace_ev / potd /
autobuild_log / health_snapshot / slip_quality / workspace_store)."""
from datetime import datetime, timedelta, timezone

import pytest

import workspace_api as wa

# ------------------------------------------------------------------------------------------------ #6 role-change HS hold
NOW6 = datetime.now(timezone.utc)
ROLE = "Role change on Leo: Rifler since 2026-11-15"


class _Srv:
    def __init__(self, fc):
        self.fc = fc

    def shared(self, key, fn, ttl=None):
        return 200, dict(self.fc)

    def slip_leg_check(self, leg, feeds, now=None, hit=None):
        return None


def _row(**kw):
    x = dict(id="pp-1", book="prizepicks", nick="next1me", player="next1me", prop="hs", scope="12", line=13.5, side="Less", p=0.692,
             proj=11.52, grade="A-", units=0.5, units_model=0.5, awp_src=ROLE, team_name="Leo", opp_name="Johnny Speeds",
             start=(NOW6 + timedelta(hours=3)).isoformat(), lock_at=(NOW6 + timedelta(hours=3)).isoformat(), graded_line=13.5,
             graded_model="m-1", graded_at=(NOW6 - timedelta(hours=2)).isoformat())
    x.update(kw)
    return x


def _fc(x):
    return {"state": "ok", "pick_status": "open", "line": x["line"], "pick": x["side"], "model_version": x["graded_model"],
            "logged_at": (NOW6 - timedelta(hours=2)).isoformat(), "p_pick": x["p"], "units": x["units_model"], "grade": x["grade"],
            "id": "fc-1", "pick_id": 1}


def _check(x, side):
    snap = {"index": {(x["book"], x["id"]): x}, "feeds": {"prizepicks": {"state": "ok"}}, "at": NOW6.timestamp()}
    leg = {"book": x["book"], "row_id": x["id"], "side": side, "line": x["line"], "rev": wa.offer_rev(x), "read_rev": wa.read_rev(x),
           "shown_p": None}
    return wa.check_leg(_Srv(_fc(x)), leg, snap, {}, NOW6)


@pytest.mark.parametrize("side", ["over", "under"])
def test_role_change_hs_line_is_refused_and_leaks_no_side_or_chance(side):
    """#6: a role-change HS row (record shows no side / chance / letter / stake) cannot be tracked on either side, and the
    check's public `current` carries no side or chance (the board withholds both)."""
    r = _check(_row(), side)
    assert r["ok"] is False
    assert [p["code"] for p in r["problems"]] == ["chance_withheld"]
    assert r["problems"][0]["text"] == "Grader shows no chance on this line, so it cannot be tracked."
    assert "swap" not in r["problems"][0]                                       # no swap loop
    assert r["current"]["scout_side"] is None and r["current"]["p_side"] is None
    pub = wa.public_check({"legs": {"a": r}})["legs"]["a"]
    assert "0.692" not in repr(pub) and "69.2" not in repr(pub)


def test_his_kills_line_and_other_players_hs_lines_are_unchanged():
    """Controls: his kills line and another player's HS line keep today's check (the opposite side with no chance is ok; the
    current read carries the side and chance)."""
    for x in (_row(prop="kills", line=27.5, graded_line=27.5),
              _row(id="pp-2", nick="ZywOo", player="ZywOo", awp_src="HLTV weapon stats: 37% of 967 kills with the AWP")):
        r = _check(x, "over")
        assert r["ok"] is True and r["problems"] == []
        assert r["current"]["scout_side"] == "under" and r["current"]["p_side"] == 0.692


# ------------------------------------------------------------------------------------------------ #8 Underdog Flex 4 on the EV board
def test_underdog_flex_4_is_not_priced_where_the_slip_rules_refuse_it():
    """#8: workspace_rules leaves Underdog 4-pick Flex out (two published payouts) and refuses to price it on a slip; the EV
    board's entry list (and Auto-build's ready EV slips, which read it) drop it too. Every other entry is unchanged."""
    import workspace_ev as we
    import workspace_rules as R
    from gradecore import payouts
    we._TABLES.clear()
    got = [(e["app"], e["entry"], e["n"], e["break_even"]) for e in we.entries()]
    full = [(e["book"], e["entry"], e["n"], e["break_even"]) for e in payouts.entry_types()
            if e["book"] in we.APPS and e["break_even"] is not None and payouts.in_app(e["book"], e["entry"], e["n"])]
    assert ("underdog", "flex", 4) in {t[:3] for t in full}
    assert R.payout_multiple("flex", 4) is None and R.payout_multiple("flex", 5) is not None
    assert got == [t for t in full if t[:3] != ("underdog", "flex", 4)]
    assert we.default_entry("underdog") == ("standard", 2) and we.default_entry("prizepicks") == ("flex", 6)
    assert we.params({"app": "underdog", "entry": "flex", "n": "4"}, [])[:3] != ("underdog", "flex", 4)


# ------------------------------------------------------------------------------------------------ #9 POTD next-pick promise
def _potd_rec(start, units):
    return {"offer": {"platform": "prizepicks", "over": {"offered": True}}, "event": {"start_utc": start, "lock_utc": start},
            "scout": {"side": "over", "grade": "A", "units": units, "units_model": units, "p_over": 0.74, "p_under": 0.26, "p_win": 0.74}}


@pytest.mark.parametrize("units,shown", [(0.0, False), (1.0, True)])
def test_next_pick_time_only_when_the_day_has_a_staked_line(monkeypatch, tmp_path, units, shown):
    """#9: the background pass saw tomorrow's PrizePicks rows and none carries a stake (the POTD's binding minimum), so no pick
    can be chosen: the tab states the rule with no time. A day with a staked line keeps today's time; a pass that read no rows
    (a failed board read) changes nothing."""
    import potd
    monkeypatch.setattr(potd, "path", lambda: tmp_path / "potd.json")
    potd.reset()
    now = datetime.now(timezone.utc)
    tomorrow = (datetime.fromisoformat(potd.ct_day(now)) + timedelta(days=1)).date()
    first = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 19, 0, tzinfo=potd._tz()).astimezone(timezone.utc)
    with potd._LOCK:
        potd._STORE.update(loaded=True, doc={"v": 1, "picks": {}, "first": {"nba": {tomorrow.isoformat(): first.isoformat()}}, "lost": None})
    want = (first - timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z")
    assert potd.sport_doc("nba", False, now)["next_pick_at"] == want                  # before any pass: as today
    items = [(("prizepicks", "r1"), _potd_rec(first.isoformat(), units))]
    monkeypatch.setattr(potd, "board", lambda srv, sport: ({"index": {}}, items))
    monkeypatch.setattr(potd, "choose", lambda *a, **k: pytest.fail("the window is not open"))
    potd.tick_sport(None, "nba", now)
    assert ("next_pick_at" in potd.sport_doc("nba", False, now)) is shown
    later = (tomorrow + timedelta(days=1)).isoformat()
    potd._observe("cs2", [], [later], now)                                            # another sport's pass never drops NBA's answer
    assert ("next_pick_at" in potd.sport_doc("nba", False, now)) is shown
    monkeypatch.setattr(potd, "board", lambda srv, sport: (None, []))                 # a failed read: the last answer stands
    potd.tick_sport(None, "nba", now)
    assert ("next_pick_at" in potd.sport_doc("nba", False, now)) is shown
    potd.reset()
    assert potd.sport_doc("nba", False, now).get("next_pick_at") in (None, want)
    potd.reset()


# ------------------------------------------------------------------------------------------------ #61 plain load-test receipts
from tests.test_workspace_api import ADMIN, env, idem, pair, post  # noqa: E402,F401  (env is the fixture)


def _receipt_scratch(tmp):
    import sqlite3
    con = sqlite3.connect(tmp / "workspace.db")
    try:
        return (con.execute("SELECT COUNT(*), MIN(scratch), MAX(scratch) FROM receipts").fetchone(),
                con.execute("SELECT COUNT(*), MIN(scratch), MAX(scratch) FROM slips").fetchone())
    finally:
        con.close()


def test_plain_load_test_track_writes_scratch_rows_only(env, tmp_path):
    """#61: a plain X-Load-Test request (no X-Test-Member, no session) still exercises Track, but its slip and receipts are
    scratch, so the public slip record (scratch = 0 only) never counts load-test traffic. A real member's rows stay scratch = 0."""
    legs = pair(env)
    st, d = post(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs},
                 user=None, headers={"X-Load-Test": ADMIN})
    assert st == 200 and d["ok"] and len(d["receipts"]) == 2, d
    assert _receipt_scratch(tmp_path) == ((2, 1, 1), (1, 1, 1))
    st, d = post(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs})
    assert st == 200 and d["ok"]
    assert _receipt_scratch(tmp_path) == ((4, 0, 1), (2, 0, 1))
    import public_record
    assert "scratch = 0" in public_record.SLIPS_SQL


# ------------------------------------------------------------------------------------------------ #69 search pool spans too few matches
def _narrow_board():
    from tests.test_slip_quality import rec
    recs = [rec(f"{ev}p{i}", ev, 0.72, team=f"T{ev}{i % 2}") for ev in ("A", "B", "C") for i in range(21)]
    return recs + [rec(f"Dp{i}", "D", 0.60, team=f"TD{i % 2}") for i in range(6)]


def test_diverse_pool_works_with_and_without_optional_extra_alternatives(monkeypatch):
    """#69: the best POOL_CAP legs come from 3 matches and a 4-pick slip needs 4. The main search already recovers D.
    The optional flag adds more ways to fit that last match without losing the base rescue."""
    import json
    from tests.test_slip_quality import build
    monkeypatch.delenv("SCOUT_AUDIT1215_POOLMATCH", raising=False)
    off = build(_narrow_board(), size=4, count=1)
    assert len(off["slips"]) == 1 and {l["event"] for l in off["slips"][0]["legs"]} == {"A", "B", "C", "D"}
    import slip_quality as sq
    from tests.test_slip_quality import NOW
    legs, _ = sq.pool(_narrow_board(), now=NOW)
    def reserve():
        return [l["key"] for _, l in sq._search_pool(legs, "single", lambda l: 0, 4) if l["event"] == "D"]
    assert len(reserve()) == 1
    monkeypatch.setenv("SCOUT_AUDIT1215_POOLMATCH", "0")
    assert json.dumps(build(_narrow_board(), size=4, count=1), sort_keys=True, default=str) == json.dumps(off, sort_keys=True, default=str)
    monkeypatch.setenv("SCOUT_AUDIT1215_POOLMATCH", "1")
    assert len(reserve()) == 6
    on = build(_narrow_board(), size=4, count=1)
    assert len(on["slips"]) == 1 and {l["event"] for l in on["slips"][0]["legs"]} == {"A", "B", "C", "D"}


def test_pool_flag_leaves_a_pool_that_already_spans_enough_matches_unchanged(monkeypatch):
    import slip_quality as sq
    from tests.test_slip_quality import NOW, rec
    recs = [rec(f"{ev}p{i}", ev, 0.6 + i / 100, team=f"T{ev}{i % 2}") for ev in "ABCDEF" for i in range(12)]
    legs, _ = sq.pool(recs, now=NOW)
    monkeypatch.delenv("SCOUT_AUDIT1215_POOLMATCH", raising=False)
    off = [l["key"] for _, l in sq._search_pool(legs, "single", lambda l: 0, 4)]
    monkeypatch.setenv("SCOUT_AUDIT1215_POOLMATCH", "1")
    assert [l["key"] for _, l in sq._search_pool(legs, "single", lambda l: 0, 4)] == off
    assert len(off) == sq.POOL_CAP


# ------------------------------------------------------------------------------------------------ #33 autobuild_log failed append
def test_a_failed_append_does_not_mark_the_slip_written(monkeypatch, tmp_path):
    """#33: the append raised (disk full / I/O error), so the slip was not written; the same slip built again after the disk
    recovers is written then, once."""
    import builtins
    import autobuild_log as al
    monkeypatch.setattr(al, "_SEEN", __import__("collections").OrderedDict())
    monkeypatch.setattr(al, "_SEEDED", set())
    monkeypatch.delenv("AUTOBUILD_LOG", raising=False)
    path = tmp_path / al.NAME
    slips = [{"platform": "prizepicks", "entry_type": "power", "all_hit": 0.3,
              "legs": [{"key": "k1", "sport": "cs2", "book": "prizepicks", "row_id": "1", "side": "over"},
                       {"key": "k2", "sport": "cs2", "book": "prizepicks", "row_id": "2", "side": "under"}]}]
    real_open = builtins.open

    def broken(p, mode="r", *a, **k):
        if str(p) == str(path) and "a" in mode:
            raise OSError(28, "No space left on device")
        return real_open(p, mode, *a, **k)
    monkeypatch.setattr(builtins, "open", broken)
    assert al.record(path, "t0", {}, slips) == 0
    monkeypatch.setattr(builtins, "open", real_open)
    assert al.record(path, "t1", {}, slips) == 1
    assert al.record(path, "t2", {}, slips) == 0                                       # written once
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1


# ------------------------------------------------------------------------------------------------ #41 health refresh thread start
def test_a_failed_refresh_thread_start_does_not_stop_refreshes_for_good(monkeypatch):
    """#41: 'can't start new thread' once: the read still answers (no 500), says the refresh failed, and the next read after the
    TTL starts a refresh again (running is not left stuck at True)."""
    import threading
    import time
    import health_snapshot as hs
    real = threading.Thread
    fail = [True]

    class Flaky(real):
        def start(self):
            if fail[0]:
                fail[0] = False
                raise RuntimeError("can't start new thread")
            return super().start()
    monkeypatch.setattr(hs.threading, "Thread", Flaky)
    snap = hs.HealthSnapshot(ttl=0)
    first = snap.read(lambda: {"ops": {"state": "ok"}})
    assert first["diagnostics"]["pending"] is False and first["diagnostics"]["error"] == "thread_start_failed"
    snap.read(lambda: {"ops": {"state": "ok"}})                                        # retried: a refresh thread starts
    for _ in range(200):
        if snap.updated:
            break
        time.sleep(0.01)
    d = snap.read(lambda: {"ops": {"state": "ok"}})
    assert snap.updated and d["ops"]["state"] == "ok" and d["diagnostics"]["error"] is None

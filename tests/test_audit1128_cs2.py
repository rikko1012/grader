"""Audit 2026-11-28 (CS2 correctness): one reproducer per confirmed defect - each fails on origin/main ef3b2cd2."""
import json
from datetime import datetime, timedelta, timezone

import pytest


class _Stop(Exception):
    pass


class _FakeBO3:
    def __init__(self, *a, **k):
        pass

    def close(self):
        pass


def test_settlement_runs_when_the_slate_read_fails(monkeypatch):
    """Settlement ran once per preload pass, AFTER the slate fetch: a slate read that raised skipped it for the pass (and a
    slow regrade queue delayed it). It now has its own loop, independent of the slate."""
    import server
    calls = []
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: calls.append(1) or 2)
    monkeypatch.setattr(server, "CS2Data", _FakeBO3)
    monkeypatch.setattr(server, "cleanup", lambda: None)

    def bad_slate(*a, **k):
        raise RuntimeError("BO3.gg slate read failed")
    monkeypatch.setattr(server.cs2_scout, "slate", bad_slate)

    def stop(*a, **k):
        raise _Stop()
    monkeypatch.setattr(server.time, "sleep", stop)
    with pytest.raises(_Stop):
        server.preload_forever()
    loop = getattr(server, "settle_forever", None)
    if loop is not None:
        with pytest.raises(_Stop):
            loop()
    assert calls, "no settlement pass ran while the slate read was failing"
    assert server.PRELOAD_STATUS.get("settled_last_pass") == 2


def test_settle_pass_is_single_flight(monkeypatch):
    import server
    monkeypatch.setattr(server, "CS2Data", _FakeBO3)
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: 1)
    assert server._SETTLE_LOCK.acquire(blocking=False)
    try:
        assert server.settle_pass() is None            # another pass is running: this one does nothing
    finally:
        server._SETTLE_LOCK.release()
    assert server.settle_pass() == 1


@pytest.fixture
def pdb(monkeypatch, tmp_path):
    import picklog
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: None)
    monkeypatch.setattr(picklog, "_UNRES_CHECKED", {}, raising=False)
    con = picklog._db()
    con.close()
    return tmp_path


def _open_pick(picklog, pid, start, result=None):
    con = picklog._db()
    con.execute("INSERT INTO picks (id, key, logged_at, player, match_slug, match_start, prop, scope, line, pick, book, status, "
                "test, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, f"k{pid}", start, "ZywOo", f"m{pid}", start, "kills", "123", 40.5, "Less", "prizepicks", "open", 0,
                 json.dumps(result) if result else None))
    con.commit()
    con.close()


def test_pending_settlement_becomes_unresolved_counted_never_voided(pdb, monkeypatch):
    """Pending settlements never timed out: picks open since 2026-10-25 sat outside every count and were re-queried every
    pass. Past UNRESOLVED_AFTER_D they are now marked 'unresolved' once (audit line + result mark), counted in
    settlement_lag, re-checked daily - still open, never a void or a miss."""
    import picklog
    now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
    old = (now - timedelta(days=20)).isoformat(timespec="seconds")
    new = (now - timedelta(days=2)).isoformat(timespec="seconds")
    _open_pick(picklog, 1, old, {"rule_pending": {"reason": "PrizePicks publishes no CS2 forfeit rule", "rule": "forfeit"}})
    _open_pick(picklog, 2, new)
    seen = []
    monkeypatch.setattr(picklog, "_settle_one", lambda b, mr, r, n: seen.append(r["id"]) or 0)
    for f in ("backfill_obs", "revert_full_scoreboard_corrections"):
        monkeypatch.setattr(picklog, f, lambda *a, **k: None)
    monkeypatch.setattr(picklog, "recheck_bo3_quick", lambda *a, **k: None)
    monkeypatch.setattr(picklog, "recheck_bo3_with_hltv", lambda *a, **k: None)

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(picklog, "datetime", FrozenDT)
    picklog.settle(None, None)
    picklog.settle(None, None)                          # second pass: the unresolved pick is not re-queried within 24 h
    assert seen.count(1) == 1 and seen.count(2) == 2
    lag = picklog.settlement_lag(now)
    assert lag.get("unresolved") == 1 and lag["unresolved_after_days"] == picklog.UNRESOLVED_AFTER_D
    page = picklog.unresolved_page()
    assert [r["id"] for r in page["rows"]] == [1]
    assert page["rows"][0]["unresolved"]["reason"] == "PrizePicks publishes no CS2 forfeit rule"
    con = picklog._db()
    st, hit, actual = con.execute("SELECT status, hit, actual FROM picks WHERE id = 1").fetchone()
    con.close()
    assert (st, hit, actual) == ("open", None, None)    # never a void, never a miss
    lines = (pdb / "settlement_unresolved.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["pick_id"] == 1      # marked once, appended once


def _cm2_record_review(tmp_path, monkeypatch):
    """One cm-2 kills shadow row from a saved pre-match record: stored p_over_base = the record's perf-2 live arm (0.55),
    published chance 0.61 (perf-cm2), challenger 0.64, logged 0.61, result Over."""
    import learning as L
    con = L.connect(tmp_path / "l.db")
    st = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    reg = st - timedelta(hours=10)
    L._ensure_cm1(con, reg - timedelta(days=2))
    L._ensure_cm2(con, reg)
    ch = next(c for c in con.execute("SELECT * FROM challengers") if c["family"] == "complete-model-2-kills")
    fl = reg + timedelta(hours=1)
    con.execute("INSERT INTO forecast_copy (forecast_id, pick_id, logged_at, match_start, line, side, p_more, lambda, source, book, "
                "line_type, prop, scope) VALUES (1, 11, ?, ?, 21.5, 'More', 0.61, 23.0, 'board', 'underdog', 'standard', 'kills', '12')",
                (L._iso(fl), L._iso(st)))
    rec = {"challenger": "fh-1", "live": {"p_more": 0.55, "lambda": 22.0}, "fh1": {"p_more": 0.56, "lambda": 22.2},
           "published": {"p_more": 0.61, "lambda": 23.0, "proj_version": "perf-cm2"},
           "cm2": {"version": "cm-2", "p_more": 0.64, "lambda": 24.1}, "n0_check": {"exact": True}, "group": "established"}
    L._copy_fh1(con, [{"id": 1, "pick_id": 11, "forecast_id": 1, "logged_at": L._iso(fl), "match_start": L._iso(st), "line": 21.5,
                       "prop": "kills", "scope": "12", "live_p_more": 0.55, "ch_p_more": 0.56, "live_lambda": 22.0, "ch_lambda": 22.2,
                       "n0_exact": 1, "identical": 0, "grp": "established", "inputs_sha": "a", "gi_sha": "b", "rec": json.dumps(rec)}], reg)
    assert L._fh1_shadow(con, ch, st - timedelta(minutes=15), arm="cm2") == 1
    monkeypatch.setattr(L, "latest_rows", lambda c: [{"bucket": "scored", "forecast_logged_at": L._iso(fl), "match_start": L._iso(st),
                                                       "forecast_id": 1}])
    monkeypatch.setattr(L, "_unit", lambda r: {"match": "m1", "start": r["match_start"], "logged": r["forecast_logged_at"],
                                               "over": 1, "prop": "kills", "scope": "12", "dims": {}})
    return L, con, ch, st


def _main_decision(units):
    """main's paired_stats decision figures, computed independently: baseline = the stored p_over_base."""
    import math
    ll = lambda p, y: -math.log(min(max(p if y else 1 - p, 1e-6), 1))
    n = len(units)
    return {"replay_gap": round(sum(abs(u["p_over_base"] - u["p_logged"]) for u in units) / n, 4),
            "gain": sum(ll(u["p_over_base"], u["over"]) - ll(u["p_ch"], u["over"]) for u in units) / n}


def test_review_decision_uses_the_registered_stored_baseline(tmp_path, monkeypatch):
    """Review (2026-11-28): the branch had switched review gain / replay_gap / review_checks to the record's published
    chance - a change to the pre-registered rule. The decision is back on the stored p_over_base (as main); the published
    comparison is reported beside it as information only, and every review records which baseline it used."""
    L, con, ch, st = _cm2_record_review(tmp_path, monkeypatch)
    (u,) = L.forward_units(con, ch)
    s = con.execute("SELECT * FROM shadow WHERE challenger_id = ?", (ch["id"],)).fetchone()
    assert u["p_base"] == s["p_over_base"] == 0.55                # the registered stored baseline, not 0.61
    st_ = L.paired_stats([u], B=50, slope=False)
    want = _main_decision([dict(u, p_over_base=s["p_over_base"])])
    assert st_["replay_gap"] == pytest.approx(want["replay_gap"]) and st_["gain"] == pytest.approx(want["gain"], abs=1e-5)
    assert st_["baseline"] == "p_over_base"
    assert st_["published_units"] == 1 and st_["replay_gap_published"] == 0          # information only, beside it
    assert st_["gain_vs_published"] is not None and st_["gain_vs_published"] != st_["gain"]
    checks, _ = L.review_checks(st_)
    assert checks["live replay reproduces the logged chances"] is (want["replay_gap"] <= L.REVIEW_RULE["replay_gap_max"])
    # a stored review window: main's decision numbers, and the record names the baseline
    monkeypatch.setitem(L.REVIEW_RULE, "windows", (1,))
    out = L.review_step(con, st + timedelta(days=1))
    assert [o["challenger"] for o in out] == [ch["id"]]
    rv = json.loads(con.execute("SELECT result FROM reviews WHERE challenger_id = ?", (ch["id"],)).fetchone()["result"])
    assert rv["baseline"] == "p_over_base" and rv["replay_gap"] == pytest.approx(want["replay_gap"])
    assert rv["gain"] == pytest.approx(want["gain"], abs=1e-5)
    assert "gain_vs_published" in rv and "replay_gap_published" in rv


def test_reschedule_pending_unresolved_mark_is_durable(pdb, monkeypatch):
    """Review (2026-11-28): _timed / _note_pending(base=result) rebuilt the result and dropped 'unresolved' - the pick was
    re-marked and re-appended every pass and was missing from /admin/unresolved.json. The mark is carried over and the
    audit line is written once per pick, across passes and a restart (_UNRES_CHECKED cleared)."""
    import picklog
    clock = {"now": datetime(2026, 11, 28, 12, tzinfo=timezone.utc)}
    old = (clock["now"] - timedelta(days=20)).isoformat(timespec="seconds")
    _open_pick(picklog, 1, old)
    monkeypatch.setattr(picklog, "settlement_timing",
                        lambda r, lo, hi, src, obs=None: ({"action": "pending", "reason": "played outside the window"},
                                                          {"original_start": old}))

    def one(b, mr, r, n):                               # the HLTV / BO3.gg path: result found, reschedule rule pending
        assert picklog._timed(r, ("settled", "[]", 41, 1), {"source": "hltv", "per_map": [[20, 9], [21, 10]]},
                              None, None, "hltv") is None
        return 0
    monkeypatch.setattr(picklog, "_settle_one", one)
    for f in ("backfill_obs", "revert_full_scoreboard_corrections", "recheck_bo3_quick", "recheck_bo3_with_hltv"):
        monkeypatch.setattr(picklog, f, lambda *a, **k: None)

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]
    monkeypatch.setattr(picklog, "datetime", FrozenDT)

    def listed():
        page = picklog.unresolved_page()
        lines = (pdb / "settlement_unresolved.jsonl").read_text(encoding="utf-8").splitlines()
        return [r["id"] for r in page["rows"]], [json.loads(x)["pick_id"] for x in lines], page
    picklog.settle(None, None)
    ids, logged, page = listed()
    assert ids == [1] and logged == [1]
    since = page["rows"][0]["unresolved"]["since"]
    assert page["rows"][0]["rule_pending"]["rule"] == "reschedule"
    clock["now"] += timedelta(hours=25)                 # second pass, past the daily re-check
    picklog.settle(None, None)
    assert listed()[:2] == ([1], [1])
    picklog._UNRES_CHECKED.clear()                      # simulated restart
    clock["now"] += timedelta(hours=1)
    picklog.settle(None, None)
    ids, logged, page = listed()
    assert ids == [1] and logged == [1] and page["rows"][0]["unresolved"]["since"] == since
    con = picklog._db()
    st_, hit, actual = con.execute("SELECT status, hit, actual FROM picks WHERE id = 1").fetchone()
    con.close()
    assert (st_, hit, actual) == ("open", None, None)


def test_unresolved_audit_line_once_per_pick_even_if_the_mark_is_lost(pdb, monkeypatch):
    """A mark lost from the stored result (rows written before the fix) is re-made with its first time, no second line."""
    import picklog
    now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
    _open_pick(picklog, 7, (now - timedelta(days=20)).isoformat(timespec="seconds"))

    def row():
        con = picklog._db()
        try:
            return dict(zip(("id", "match_start", "result"),
                            con.execute("SELECT id, match_start, result FROM picks WHERE id = 7").fetchone()))
        finally:
            con.close()
    picklog._unresolved_gate(row(), now)
    first = json.loads(row()["result"])["unresolved"]["since"]
    picklog._save_result(7, {"source": "hltv"})         # the mark dropped, as the old _timed did
    picklog._UNRES_CHECKED.clear()
    picklog._unresolved_gate(row(), now + timedelta(days=2))
    lines = (pdb / "settlement_unresolved.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["pick_id"] for x in lines] == [7]
    assert json.loads(row()["result"])["unresolved"]["since"] == first


def test_grade_moving_env_switches_change_the_model_tag():
    """Flipping CM2_LIVE / CM2_HS_LIVE / a stake switch on Render kept MODEL_VERSION unchanged. A non-default value is now
    hashed in; every switch at its default gives exactly the file-only tag."""
    import picklog
    base = picklog._model_version(env={})
    assert picklog._model_version(env={"CM2_LIVE": "1", "SR_BO3_1": "1"}) == base       # defaults: same tag
    assert picklog._model_version(env={"CM2_LIVE": "0"}) != base
    assert picklog._model_version(env={"CS2_AWP_HS_LIFT": "0"}) != base
    assert picklog._model_version(env={"CM2_LIVE": "0"}) != picklog._model_version(env={"CM2_HS_LIVE": "0"})


def _cap_row(i, team, team_name, units=2.0, p=0.6):
    return {"id": i, "matchup": "A vs B", "start": "2026-11-28T15:00:00Z", "team": team, "team_name": team_name,
            "side": "Over", "units": units, "p": p, "grade": "A"}


def test_same_match_cap_unmapped_underdog_team(monkeypatch):
    """Underdog team '' (appearance team id matches neither side) grouped rows of BOTH teams under one cap key, and never
    with their real teammates. CS2_CAP_UNMAPPED_TEAM=1 resolves '' through the graded team; off it is unchanged."""
    import server
    rows = lambda: [_cap_row(1, "", "Alpha"), _cap_row(2, "", "Bravo"), _cap_row(3, "Team Alpha", "Alpha")]
    monkeypatch.delenv("CS2_CAP_UNMAPPED_TEAM", raising=False)
    off = rows()
    server._cap_same_result(off)
    assert sum(r["units"] for r in off[:2]) <= server.SAME_RESULT_CAP + 1e-9      # old rule: Alpha + Bravo capped together
    monkeypatch.setenv("CS2_CAP_UNMAPPED_TEAM", "1")
    on = rows()
    server._cap_same_result(on)
    assert on[1]["units"] == 2.0                                    # Bravo's player is not in Alpha's group
    assert on[0]["units"] + on[2]["units"] <= server.SAME_RESULT_CAP + 1e-9     # the unmapped Alpha row joins its teammate


class _Resp:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def test_prizepicks_direct_read_never_truncates_silently(monkeypatch):
    """The direct read was one page of 1000 with no truncation check: a larger board silently lost lines. Full pages are
    followed; a board that does not end (or an API that ignores the page) fails the read instead of a partial board."""
    import prizepicks
    monkeypatch.setattr(prizepicks, "DIRECT_PER_PAGE", 2)
    pages = {1: [{"id": 1}, {"id": 2}], 2: [{"id": 3}]}
    get = lambda url, params=None, **k: _Resp({"data": pages[params.get("page", 1)], "included": []})
    assert [p["id"] for p in prizepicks._direct_read(get)["data"]] == [1, 2, 3]
    same = lambda url, params=None, **k: _Resp({"data": pages[1], "included": []})        # page ignored: repeats page 1
    with pytest.raises(ValueError, match="incomplete"):
        prizepicks._direct_read(same)
    small = lambda url, params=None, **k: _Resp({"data": [{"id": 9}], "included": []})
    assert prizepicks._direct_read(small)["data"] == [{"id": 9}]                          # one short page: as before


# ---- audit 2026-11-28 platform-rule verification: the best-of-2 Maps 1-3 void is platform-gated and evidence-backed ----

def _fake_bo2(monkeypatch, series, fmt="bo2", map_state=((1, 10), (2, 10)), score=(1, 1)):
    """TEST FIXTURE HLTV: the player's rows, scrape_queue format + score, match_maps x player_stats counts, no forfeit."""
    import hltv, picklog

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, q, args=None): self.q = q
        def fetchone(self):
            if "SELECT format" in self.q:
                return (fmt,)
            if "score1" in self.q:
                return score
            return (0,)
        def fetchall(self):
            return list(map_state) if "match_maps" in self.q else []

    class Con:
        def cursor(self): return Cur()
        def close(self): pass
    monkeypatch.setattr(hltv, "_connect", lambda: Con())
    monkeypatch.setattr(hltv, "_player_ids", lambda cur, n, t: [1])
    monkeypatch.setattr(picklog, "_team_confirmed", lambda cur, ids, team: True)
    monkeypatch.setattr(hltv, "_series_rows", lambda *a, **k: series)


def _bo2_row(n, k, won):
    return {"match_id": "hltv-7", "hltv_match": 7, "date": "2026-10-06", "number": n, "map": f"de_m{n}", "kills": k,
            "headshots": 5, "rounds": 24, "won": won, "opponent": "1win", "team": "Spirit", "source": "hltv"}


def _bo2_pick(book):
    return {"id": 1, "player": "tN1R", "team": "Spirit", "opponent": "1win", "match_start": "2026-10-06T12:00:00Z",
            "prop": "kills", "scope": "123", "line": 30.5, "pick": "More", "book": book,
            "match_slug": "spirit-vs-1win-06-10-2026", "result": None}


BO2_11 = [_bo2_row(1, 18, True), _bo2_row(2, 15, False)]


def test_bo2_map3_void_underdog_and_no_book_only(monkeypatch):
    import picklog
    monkeypatch.delenv("CS2_BO2_MAP3_VOID", raising=False)
    _fake_bo2(monkeypatch, BO2_11)
    for book in ("underdog", None, ""):
        res = picklog.scope_result(_bo2_pick(book))
        assert res == {"status": "void", "reason": picklog.MAP3_NOT_IN_FORMAT}, book
    for book in ("prizepicks", "thunderpick"):        # PP's player_missed_map_in_scope is unverified; unknown book != none
        assert picklog.scope_result(_bo2_pick(book))["status"] == "wait", book


def test_bo2_map3_prizepicks_keeps_main_clock(monkeypatch):
    """PrizePicks keeps main's handling: open (wait) before the 3-day clock, the clock's void after - never the early
    format void (before this fix: void at once)."""
    import picklog
    monkeypatch.delenv("CS2_BO2_MAP3_VOID", raising=False)
    monkeypatch.setattr(picklog, "_reschedule_hold", lambda r: None)
    _fake_bo2(monkeypatch, BO2_11)
    start = datetime(2026, 10, 6, 12, tzinfo=timezone.utc)
    p = _bo2_pick("prizepicks")
    assert picklog._settle_scope(p, start + timedelta(hours=40), start) is None
    assert picklog._settle_scope(p, start + timedelta(days=picklog.VOID_AFTER_D + 1), start) == ("void", None, None, None)


def test_bo2_map3_void_needs_stored_maps_consistent_with_two_maps(monkeypatch):
    import picklog
    monkeypatch.delenv("CS2_BO2_MAP3_VOID", raising=False)
    for kw in (dict(map_state=((1, 10), (2, 10), (3, 0))),      # a map 3 is stored: 'bo2' contradicts the maps
               dict(score=(2, 1)),                               # a 3-map series score
               dict(map_state=()),                              # no stored maps backing the label
               dict(map_state=((1, 10),)),
               dict(fmt=""), dict(fmt=None)):                   # empty format
        _fake_bo2(monkeypatch, BO2_11, **kw)
        for book in ("underdog", None):
            assert picklog.scope_result(_bo2_pick(book))["status"] == "wait", (kw, book)
    _fake_bo2(monkeypatch, BO2_11, score=None)                  # no stored score: the maps alone back it
    assert picklog.scope_result(_bo2_pick("underdog"))["status"] == "void"


def test_bo2_map3_void_switch_off_is_main(monkeypatch):
    """CS2_BO2_MAP3_VOID=0: main's rule exactly - 'bo2' is not parsed, Maps 1-3 waits ('map 3 missing'), no map-state
    read for it; a BO3 over 2-0 (MAP3_NOT_PLAYED) still voids as on main."""
    import picklog
    from scope import MAP3_NOT_PLAYED
    monkeypatch.setenv("CS2_BO2_MAP3_VOID", "0")
    calls = []
    real = picklog._map_state
    monkeypatch.setattr(picklog, "_map_state", lambda *a, **k: calls.append(a) or real(*a, **k))
    _fake_bo2(monkeypatch, BO2_11)
    for book in ("underdog", None):
        res = picklog.scope_result(_bo2_pick(book))
        assert res["status"] == "wait" and "map 3" in res["reason"], book
    assert len(calls) == 1                                       # only the underdog pick's platform read (as on main)
    _fake_bo2(monkeypatch, [_bo2_row(1, 18, True), _bo2_row(2, 15, True)], fmt="bo3", score=(2, 0))
    assert picklog.scope_result(_bo2_pick("prizepicks")) == {"status": "void", "reason": MAP3_NOT_PLAYED}

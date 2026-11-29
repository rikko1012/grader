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
    monkeypatch.setattr(server, "BO3", _FakeBO3)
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
    monkeypatch.setattr(server, "BO3", _FakeBO3)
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


def test_record_challengers_are_judged_against_the_published_chance(tmp_path, monkeypatch):
    """Reviews compared fh-1 / cm-1 / cm-2 / hs-1 / lc-1 with the record's perf-2 live arm, not the cm-2 chance members saw
    (cm-2 live on Maps 1-2 since 2026-10-20): the gain was against the wrong baseline and the replay check failed whatever
    the gain. The baseline is now the record's published chance; the live-arm figures are kept beside it."""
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
    (u,) = L.forward_units(con, ch)
    assert u["p_base"] == 0.61 and u["p_logged"] == 0.61          # what members were shown, not perf-2's 0.55
    st_ = L.paired_stats([u], B=50, slope=False)
    assert st_["replay_gap"] == 0 and st_["baseline"] == {"published": 1}
    assert st_["gain_vs_live_arm"] is not None and st_["replay_gap_live_arm"] > 0.05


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

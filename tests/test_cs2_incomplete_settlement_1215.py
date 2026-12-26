"""Audit 22/64. Real local pick writes with offline fixture sources and a clock beyond the void window."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

import hltv
import matchid
import picklog
from tests import test_audit13_settle as fixture
from tests import test_audit1128_cs2 as bo2
from tests import test_platform_rules as platform

db, mi = fixture.db, fixture.mi
START = fixture.START
LATE = START + timedelta(days=picklog.VOID_AFTER_D + 1)
OFFICIAL = SimpleNamespace(source="hltv")


def check(db, client=OFFICIAL, maps=fixture.NO_MAPS, now=LATE):
    picklog._settle_one(client, maps, fixture.pick(db), now)
    row = fixture.pick(db)
    return row["status"], row["actual"], row["hit"]


@pytest.mark.parametrize(
    "scope,case",
    [
        ("1", "partial"),
        ("1", "headshots"),
        ("123", "missing3"),
        ("12", "partial"),
        ("12", "headshots"),
        ("12", "missing2"),
        ("123", "partial"),
    ],
)
def test_known_match_waits_past_clock_then_uses_exact_completed_scope(db, mi, monkeypatch, scope, case):
    mi(schedule=[fixture.sched(901, START)])
    rows = fixture.fake_hltv(
        monkeypatch, fixture.hltv_rows(901, "2026-10-10", kills=(11, 13, 14), hs=(6, 4, 3), maps=(1, 2, 3))
    )
    fixture.add_pick(scope=scope, prop="hs" if case == "headshots" else "kills")
    original = [dict(x) for x in rows]
    if case == "partial":
        rows[0]["partial"] = True
    if case == "headshots":
        rows[0]["headshots"] = None
    if case == "missing3":
        rows.pop()
        rows[1]["won"] = False
    if case == "missing2":
        del rows[1:]
    assert check(db) == ("open", None, None)
    assert fixture.pick(db)["settled_at"] is None
    rows[:] = original
    expected = ({"1": 6, "12": 10} if case == "headshots" else {"1": 11, "12": 24, "123": 38})[scope]
    assert check(db) == ("settled", expected, int(expected > 35.5))


@pytest.mark.parametrize("scope", ["1", "12", "123"])
def test_headshot_grade_requires_each_selected_map_to_agree_with_kills(db, mi, monkeypatch, scope):
    mi(schedule=[fixture.sched(901, START)])
    rows = fixture.fake_hltv(
        monkeypatch, fixture.hltv_rows(901, "2026-10-10", kills=(11, 13, 14), hs=(12, 4, 3), maps=(1, 2, 3))
    )
    fixture.add_pick(scope=scope, prop="hs")
    # Two-map total fits under combined kills, but the first map is impossible.
    assert check(db) == ("open", None, None)
    rows[0]["headshots"] = 0
    if scope != "123":
        rows[2]["headshots"] = 20  # outside the selected period
    assert check(db) == ("settled", {"1": 0, "12": 4, "123": 7}[scope], 0)


@pytest.mark.parametrize("case", ["partial", "missing_headshots", "confirmed_game_no_stats", "impossible_headshots"])
def test_direct_hltv_missing_totals_wait_then_recover(db, mi, monkeypatch, case):
    mi(schedule=[fixture.sched(901, START)])
    fixture.fake_hltv(monkeypatch, [])
    fixture.add_pick(match_slug="hltv-901", prop="hs")
    totals = {
        "found": case != "confirmed_game_no_stats",
        "kills": 31,
        "headshots": 32 if case == "impossible_headshots" else None,
        "maps": ["m1", "m2"],
        "partial": case == "partial",
    }
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: totals)
    assert check(db) == ("open", None, None)
    totals.update(found=True, headshots=20, partial=False)
    assert check(db) == ("settled", 20, 0)


@pytest.mark.parametrize("scope", ["1", "12", "123"])
@pytest.mark.parametrize("failure", ["status", "schedule", "error", "exception"])
def test_identity_outage_never_becomes_absence_or_allows_fallback(db, mi, monkeypatch, scope, failure):
    mi(schedule=[fixture.sched(901, START)])
    fixture.fake_hltv(
        monkeypatch, fixture.hltv_rows(901, "2026-10-10", kills=(20, 18, 5), hs=(9, 8, 2), maps=(1, 2, 3))
    )
    fixture.add_pick(scope=scope)

    def fail(*a, **kw):
        raise RuntimeError("unavailable")

    client = SimpleNamespace(
        source="bo3", player_matches=lambda *a, **kw: pytest.fail("no fallback on outage")
    )
    with monkeypatch.context() as m:
        if failure == "status":
            m.setattr(matchid, "status", fail)
        elif failure == "exception":
            m.setattr(matchid, "canonical_match", fail)
        else:
            why = "error: ValueError" if failure == "error" else "HLTV schedule unavailable - id withheld"
            m.setattr(matchid, "canonical_match", lambda *a, **kw: {"status": "unresolved", "reason": why})
        assert check(db) == ("open", None, None)
        if scope == "12":
            assert picklog._hltv_totals(fixture.pick(db)) == "transient"
            assert check(db, client) == ("open", None, None)
    assert check(db)[0] == "settled"


@pytest.mark.parametrize("case", ["empty", "partial", "unpublished", "wait_only"])
def test_legacy_missing_scoreboards_are_not_proof_of_cancellation(db, monkeypatch, case):
    fixture.add_pick()
    monkeypatch.setattr(picklog, "_hltv_totals", lambda *a, **kw: "wait" if case == "wait_only" else None)
    games = [{"id": i, "number": i, "state": "done"} for i in (1, 2)] if case != "empty" else []
    client = fixture.B(status="current" if case == "wait_only" else "finished", games=games)
    monkeypatch.setattr(picklog, "_quick_rows", lambda *a: [])
    maps = [{"kills": 20, "map": "a"}] if case == "partial" else []
    assert check(db, client, lambda *a: maps) == ("open", None, None)


@pytest.mark.parametrize("status", ["defwin", "cancelled", "canceled"])
def test_cancellation_or_defwin_can_still_void(db, monkeypatch, status):
    fixture.add_pick()
    monkeypatch.setattr(picklog, "_hltv_totals", lambda *a, **kw: None)
    assert check(db, fixture.B(status=status)) == ("void", None, None)


def test_clock_only_applies_to_missing_third_map_with_confirmed_two_map_format(monkeypatch):
    monkeypatch.delenv("CS2_BO2_MAP3_VOID", raising=False)
    monkeypatch.setattr(picklog, "_reschedule_hold", lambda r: None)
    for options in ({"fmt": "bo5"}, {"fmt": None}, {"score": (2, 1)}, {"map_state": ((1, 10),)}):
        bo2._fake_bo2(monkeypatch, bo2.BO2_11, **options)
        assert picklog._settle_scope(bo2._bo2_pick("prizepicks"), LATE, START) is None
    bo2._fake_bo2(monkeypatch, bo2.BO2_11)
    assert picklog._settle_scope(bo2._bo2_pick("prizepicks"), START + timedelta(hours=40), START) is None
    assert picklog._settle_scope(bo2._bo2_pick("prizepicks"), LATE, START) == ("void", None, None, None)


def test_proven_forfeit_still_controls_when_totals_are_incomplete(monkeypatch):
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: {"found": True, "partial": True, "kills": None})
    platform._fake(
        monkeypatch,
        series=[platform._row(1, 18), platform._row(3, 15)],
        forfeits=1,
        map_state=[(1, 10), (3, 10)],
        score=(2, 1),
    )
    assert picklog._settle_hltv(platform._pick("underdog", slug="hltv-7"), LATE, START) == (
        "void",
        None,
        None,
        None,
    )
    platform._fake(monkeypatch, **platform.MAP3_FORFEIT)
    assert picklog._settle_hltv(platform._pick("underdog", slug="hltv-7"), LATE, START) is None


@pytest.mark.parametrize("scope", ["1", "12", "123"])
@pytest.mark.parametrize("source", ["teams", "schedule", "finished"])
def test_cached_identity_table_cannot_prove_absence_after_failed_refresh(
    db, mi, monkeypatch, scope, source
):
    mi(schedule=[])
    fixture.fake_hltv(monkeypatch, [])
    fixture.add_pick(scope=scope)

    def failure():
        raise hltv.Unavailable("fixture")

    with monkeypatch.context() as m:
        m.setattr(matchid, "_db_" + source, failure)
        matchid.refresh(force=True)
        assert matchid.status()[source]["error"]
        assert check(db) == ("open", None, None)
    matchid.refresh(force=True)
    assert check(db) == ("void", None, None)  # successful empty read still uses the existing clock


@pytest.mark.parametrize("scope", ["1", "12", "123"])
def test_match_overview_without_player_rows_waits_for_exact_stats(db, mi, monkeypatch, scope):
    mi(schedule=[fixture.sched(901, START)])
    rows = fixture.fake_hltv(monkeypatch, [])
    fixture.add_pick(scope=scope)
    assert check(db) == ("open", None, None)
    rows.extend(fixture.hltv_rows(901, "2026-10-10", kills=(0, 10, 18), hs=(0, 4, 3), maps=(1, 2, 3)))
    assert check(db) == ("settled", {"1": 0, "12": 10, "123": 28}[scope], 0)


def test_direct_nullable_forfeit_flag_still_knows_match_exists(db, mi, monkeypatch):
    fixture.fake_hltv(monkeypatch, [])
    fixture.add_pick(match_slug="hltv-901")
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: {"found": False})
    monkeypatch.setattr(picklog, "_forfeited", lambda *a: None)
    assert check(db) == ("open", None, None)


def test_unresolved_mark_once_and_later_exact_recovery(db, mi, monkeypatch):
    mi(schedule=[fixture.sched(901, START)])
    rows = fixture.fake_hltv(monkeypatch, fixture.hltv_rows(901, "2026-10-10"))
    fixture.add_pick(scope="1")
    rows[0]["partial"] = True
    monkeypatch.setattr(picklog, "_UNRES_CHECKED", {})
    now = START + timedelta(days=picklog.UNRESOLVED_AFTER_D + 1)
    fixture.at(monkeypatch, now)
    assert picklog.settle(OFFICIAL, fixture.NO_MAPS) == 0
    row = fixture.pick(db)
    assert row["status"] == "open" and row["hit"] is None and row["actual"] is None
    assert json.loads(row["result"])["unresolved"]["after_days"] == picklog.UNRESOLVED_AFTER_D
    rows[0]["partial"] = False
    assert picklog.settle(OFFICIAL, fixture.NO_MAPS) == 0
    fixture.at(monkeypatch, now + timedelta(hours=picklog.UNRESOLVED_RECHECK_H + 1))
    assert picklog.settle(OFFICIAL, fixture.NO_MAPS) == 1
    row = fixture.pick(db)
    assert row["status"] == "settled" and row["actual"] == 20 and row["hit"] == 0
    assert len(picklog.unresolved_log_path().read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("format_number,expected", [(1, "void"), (None, "open"), (3, "open")])
def test_legacy_one_game_requires_explicit_format(db, monkeypatch, format_number, expected):
    fixture.add_pick()
    monkeypatch.setattr(picklog, "_hltv_totals", lambda *a, **kw: None)
    match = {
        "slug": fixture.SLUG,
        "status": "finished",
        "bo_type": format_number,
        "games": [{"number": 1, "state": "done", "id": 11}],
    }
    client = SimpleNamespace(player_matches=lambda *a, **kw: {"results": [match]})
    monkeypatch.setattr(picklog, "_quick_rows", lambda *a: [])
    assert check(db, client) == (expected, None, None)


@pytest.mark.parametrize("payload", [{}, {"results": None}, {"results": "bad"}])
def test_legacy_unreadable_schedule_cannot_prove_absence(db, monkeypatch, payload):
    fixture.add_pick()
    monkeypatch.setattr(picklog, "_hltv_totals", lambda *a, **kw: None)
    client = SimpleNamespace(player_matches=lambda *a, **kw: payload)
    assert check(db, client) == ("open", None, None)


def test_relisted_identity_failure_cannot_be_lost(db, mi, monkeypatch):
    mi(schedule=[])
    fixture.add_pick()
    monkeypatch.setattr(picklog, "relisted_starts", lambda *a: [(START + timedelta(hours=3), {})])

    def canonical(*a, mint=True):
        return {"status": "unlinked", "reason": "no match" if mint else "HLTV schedule unavailable"}

    monkeypatch.setattr(matchid, "canonical_match", canonical)
    assert check(db) == ("open", None, None)

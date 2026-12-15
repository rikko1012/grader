"""Private synthetic copies exercise the exact mixed-offer paths. No live writes."""

import json
import sqlite3
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

import cs2_policy_hold as holds
import hltv
import learning
import picklog
import potd
import recap
import slip_batches

now = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)
start = "2026-12-07T11:00:00+00:00"
receipt = {"platform": "prizepicks", "rule": "forfeit_in_scope", "reason": "map 1", "forfeited_maps": [1]}


def pending():
    return {
        "id": 47,
        "nick": "A",
        "player": "A",
        "slug": "a",
        "prop": "hs",
        "scope": "12",
        "match_slug": "hltv-1",
        "team": "red",
        "opponent": "blue",
        "match_start": start,
        "test": 2,
        "status": "open",
        "book": "prizepicks",
        "market_id": "781",
        "line": 15.5,
        "line_type": "standard",
        "pick": "More",
        "actual": None,
        "hit": None,
        "result": json.dumps({"rule_pending": receipt}),
        "settled_at": None,
    }


def done():
    return dict(
        pending(),
        id=16,
        book="underdog",
        market_id="offer-16",
        line=14.5,
        status="settled",
        actual=16,
        hit=1,
        result=json.dumps({"source": "hltv"}),
        settled_at="2026-12-07T13:20:00+00:00",
    )


def copies(db):
    for idx, r in enumerate((done(), pending()), 1):
        db.execute(
            "INSERT INTO forecast_copy (forecast_id,pick_id,logged_at,match_start,line,side,p_pick,p_more,grade,units,lambda,model_version,prop,scope,source,book,line_type,test,features) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                idx,
                r["id"],
                f"2026-12-07T0{idx}:00:00+00:00",
                start,
                r["line"],
                r["pick"],
                0.6,
                0.6,
                "B",
                0.5,
                16.5,
                "model",
                "hs",
                "12",
                "board_pp" if idx == 2 else "board",
                r["book"],
                "standard",
                2,
                "{}",
            ),
        )


def leg(row, **extra):
    native = ("pp:" if row.get("book") == "prizepicks" else "") + str(row.get("market_id"))
    result = {
        "nick": row["player"],
        "prop": row["prop"],
        "scope": row["scope"],
        "match_slug": row["match_slug"],
        "side": row["pick"],
        "line": row["line"],
        "market_type": row.get("line_type"),
        "book": row.get("book"),
        "row_id": native,
    }
    return dict(result, **extra)


@pytest.mark.parametrize("status,expected", [("settled", "hit"), ("void", "void"), ("push", "push")])
@pytest.mark.parametrize("reverse", [True, False])
def test_platform_hold_and_confirmed_offers_stay_independent(status, expected, reverse):
    a = pending()
    b = dict(done(), status=status)
    if status == "void":
        b.update(actual=None, hit=None)
    if status == "push":
        b.update(actual=15.0, line=15.0, hit=None)
    rows = [b, a] if reverse else [a, b]
    original = deepcopy(rows)
    resolve = slip_batches.leg_result_from_picks(rows)
    actual = slip_batches.leg_actual_from_picks(rows)
    assert resolve(leg(a)) is None and actual(leg(a)) is None
    assert resolve(leg(b)) == expected and actual(leg(b)) == b["actual"]
    assert recap.outcome(a) == "pending" and rows == original
    assert resolve(leg(a, book=None, row_id=None)) is None


@pytest.mark.parametrize(
    "change",
    [
        "line",
        "line_type",
        "book",
        "source",
        "player",
        "period",
        "stat",
        "match",
        "row_id",
        "offer_id",
        "pick_id",
        "missing",
        "unknown",
        "duplicate",
        "conflicting_book",
    ],
)
def test_no_recovery_by_inexact_sibling(change):
    target = done()
    rows = [pending(), target]
    l = leg(target)
    if change == "line":
        l["line"] = 16.0
    if change == "line_type":
        l["market_type"] = "goblin"
    if change == "book":
        l["book"] = "prizepicks"
    if change == "source":
        l["row_id"] = "another"
    if change == "player":
        l["nick"] = "B"
    if change == "period":
        l["scope"] = "1"
    if change == "stat":
        l["prop"] = "kills"
    if change == "match":
        l["match_slug"] = "hltv-2"
    if change == "row_id":
        l["row_id"] = None
    if change == "offer_id":
        l["offer_id"] = "different"
    if change == "pick_id":
        l["pick_id"] = 17
    if change == "missing":
        target["market_id"] = None
    if change == "unknown":
        l["market_type"] = "unknown"
    if change == "duplicate":
        rows.append(dict(target, id=19))
    if change == "conflicting_book":
        l["platform"] = "prizepicks"
    assert slip_batches.leg_result_from_picks(rows)(l) is None
    assert slip_batches.leg_actual_from_picks(rows)(l) is None


def test_explicit_ids_not_labels_in_batch_or_prizepicks():
    b = done()
    saved = slip_batches._leg(dict(b, id=b["market_id"], side="Less", lower=1))
    assert saved["market_id"] == b["market_id"] and saved["book"] == "underdog"
    assert slip_batches.leg_result_from_picks([pending(), b])(saved) == "miss"
    other = dict(done(), book="prizepicks", market_id="785")
    assert slip_batches.leg_result_from_picks([pending(), other])(leg(other)) == "hit"
    assert slip_batches.leg_result_from_picks([pending(), other])(leg(other, row_id="pp:781")) is None


def test_preserve_standing_stat_rule_on_nonheld_matches():
    confirmed = done()
    other = dict(pending(), result=json.dumps({"unresolved": {"reason": "prior hold"}}))
    assert not holds.pending(other)
    assert slip_batches.leg_result_from_picks([confirmed, other])(leg(other)) == "hit"
    assert slip_batches.leg_actual_from_picks([confirmed])(leg(other)) == 16
    assert slip_batches.leg_result_from_picks([dict(confirmed, status="void")])(leg(other)) == "void"


def test_data_loss_cannot_age_a_pending_forfeit_into_a_void(monkeypatch):
    monkeypatch.setattr(picklog, "_hltv_totals", lambda *_: None)
    flag = []
    monkeypatch.setattr(picklog, "_set_result", lambda _, value, now: flag.append(value))
    old = dict(pending(), match_slug="legacy-slug")
    assert picklog._settle_one(SimpleNamespace(source="hltv"), None, old, now) == 0
    assert not flag
    monkeypatch.setattr(picklog, "scope_result", lambda *a, **kw: {"status": "none"})
    assert picklog._settle_scope(dict(old, scope="1"), now, datetime.fromisoformat(start)) is None


@pytest.mark.parametrize("case", ["absent", "absent_with_total", "fault", "no_maps", "incomplete", "unknown"])
def test_hltv_direct_missing_later_data_never_bypasses_prior_hold(monkeypatch, case):
    class Fake:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def cursor(self):
            return self

        def close(self):
            pass

    monkeypatch.setattr(hltv, "_connect", lambda: Fake())
    monkeypatch.setattr(
        hltv, "settle_totals", lambda *a: {"found": case == "absent_with_total", "headshots": 12}
    )

    def forfeits(*a):
        if case == "fault":
            raise ValueError("unreadable page")
        return 1 if case in ("no_maps", "incomplete") else (0 if case == "unknown" else None)

    monkeypatch.setattr(picklog, "_forfeited", forfeits)
    monkeypatch.setattr(picklog, "_map_state", lambda *a: (set(), set(), None) if case == "no_maps" else None)
    monkeypatch.setattr(picklog, "_match_date", lambda *a: "2026-12-07")
    monkeypatch.setattr(picklog, "_save_result", lambda *a: pytest.fail("no write"))
    monkeypatch.setattr(picklog, "_timed", lambda *a: pytest.fail("missing recheck must not settle"))
    assert picklog._settle_hltv(pending(), now, datetime.fromisoformat(start)) is None


def test_lag_records_preserved_product_and_all_lines_use_only_adjudicated_forecasts():
    db = learning.connect(":memory:")
    copies(db)
    pp, ud = pending(), done()
    original = deepcopy((pp, ud))
    assert learning._ingest(db, [pp], now, {}, set())["added"] == 0
    assert learning.product_units(db)[0] == []
    assert learning._ingest(db, [pp, dict(ud, status="void", actual=None)], now, {}, set())["added"] == 0
    assert learning._ingest(db, [pp, ud], now, {}, set())["added"] == 1
    latest = learning.latest_rows(db)[0]
    assert latest["bucket"] == "scored" and latest["forecast_id"] == 1
    assert json.loads(latest["pick_ids"]) == [16, 47]
    assert json.loads(latest["diag"])["policy_held_pick_ids"] == [47]
    assert [f["forecast_id"] for f in json.loads(latest["lines"])] == [1]
    assert [f["forecast_id"] for f in learning.product_units(db)[0]] == [1]
    assert learning._ingest(db, [ud, pp], now, {}, set())["added"] == 0
    assert db.execute("SELECT COUNT(*) FROM forecast_copy").fetchone()[0] == 2
    uk, _ = learning._board_line_index(db, [pp, ud])
    assert 47 not in uk and 16 in uk
    assert (pp, ud) == original
    db.close()


def test_reopened_hold_appends_superseding_version_and_never_deletes():
    db = learning.connect(":memory:")
    copies(db)
    pp, ud = pending(), done()
    resolved = dict(pp, status="settled", result="{}", actual=16, hit=1)
    assert learning._ingest(db, [resolved, ud], now, {}, set())["added"] == 1
    assert learning.product_units(db)[0][0]["book"] == "prizepicks"
    assert learning._ingest(db, [pp, ud], now, {}, set())["superseded"] == 1
    assert learning.product_units(db)[0][0]["book"] == "underdog"
    assert learning._ingest(db, [pp], now, {}, set())["superseded"] == 1
    assert learning.product_units(db)[0] == []
    assert learning._ingest(db, [pp], now, {}, set())["added"] == 0
    assert learning._ingest(db, [resolved, ud], now, {}, set())["superseded"] == 1
    assert learning.product_units(db)[0][0]["book"] == "prizepicks"
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 4
    assert db.execute("SELECT COUNT(*) FROM forecast_copy").fetchone()[0] == 2
    db.close()


def test_frozen_cards_read_only_the_referenced_pick_even_for_distinct_platforms(monkeypatch):
    hits = sqlite3.connect(":memory:")
    hits.row_factory = sqlite3.Row
    columns = ["id", "player", "prop", "scope", "match_slug", "status", "actual", "settled_at", "result"]
    hits.execute("CREATE TABLE picks (" + ",".join(columns) + ")")
    rows = [pending(), done()]
    for r in rows:
        hits.execute("INSERT INTO picks VALUES (?,?,?,?,?,?,?,?,?)", tuple(r[k] for k in columns))
    monkeypatch.setattr(picklog, "_read_db", lambda: hits)
    results = potd._cs2_results([dict(leg(r), pick_id=r["id"]) for r in rows])
    assert results[47] == {"result": None, "actual": None, "settled_at": None}
    assert results[16]["result"] == "hit" and results[16]["actual"] == 16


def test_compact_reads_have_source_identity(monkeypatch, tmp_path):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    con = picklog._db()
    try:
        for r in (pending(), dict(done(), status="void", actual=None)):
            columns = (
                "id",
                "player",
                "line",
                "line_type",
                "prop",
                "scope",
                "match_slug",
                "book",
                "market_id",
                "status",
                "actual",
                "result",
            )
            con.execute(
                "INSERT INTO picks(key,"
                + ",".join(columns)
                + ") VALUES ("
                + ",".join("?" * (len(columns) + 1))
                + ")",
                (str(r["id"]), *(r[k] for k in columns)),
            )
        con.commit()
    finally:
        con.close()
    for records in (picklog.rows_for_matches({"hltv-1"}), picklog.settlement_rows()):
        assert {r["id"] for r in records} == {16, 47}
        assert slip_batches.leg_result_from_picks(records)(leg(done())) == "void"
        assert slip_batches.leg_result_from_picks(records)(leg(pending())) is None
        assert all("factors" not in r for r in records)


def test_rekey_after_reopening_retires_old_key_forecast():
    db = learning.connect(":memory:")
    copies(db)
    pp = pending()
    resolved = dict(pp, status="settled", result="{}", actual=16, hit=1)
    assert learning._ingest(db, [resolved], now, {}, set())["added"] == 1
    assert learning.product_units(db)[0][0]["book"] == "prizepicks"
    pp["_mid"] = "canonical-link"
    assert learning._ingest(db, iter([pp]), now, {}, set())["added"] == 1
    assert learning.product_units(db)[0] == []
    assert learning.latest_rows(db)[0]["bucket"] == "incomplete"
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 2
    assert learning._ingest(db, [pp], now, {}, set())["added"] == 0
    db.close()


@pytest.mark.parametrize(
    "bad",
    [
        '{"rule_pending":',
        '{"rule_pending":true}',
        '{"rule_pending":{}}',
        '{"rule_pending":{"reason":"lost"}}',
    ],
)
def test_unreadable_pending_marker_fails_closed(monkeypatch, bad):
    bad_row = dict(pending(), result=bad)
    assert holds.pending(bad_row)
    assert slip_batches.leg_result_from_picks([done(), bad_row])(leg(bad_row)) is None
    monkeypatch.setattr(picklog, "_settle_hltv", lambda *a: pytest.fail("cannot replace unreadable marker"))
    assert picklog._settle_one(SimpleNamespace(source="hltv"), None, bad_row, now) == 0


@pytest.mark.parametrize(
    "count,played,platform,conflicts",
    [
        (None, {2, 3}, "prizepicks", True),
        (0, {1, 2, 3}, "prizepicks", True),
        (1, {2, 3}, "underdog", True),
        (1, {2, 3}, None, True),
        (1, {1, 2}, "prizepicks", True),
        (1, {1, 3}, "prizepicks", True),
        (1, {2}, "prizepicks", True),
        (1, {2, 3}, "prizepicks", False),
    ],
)
def test_saved_known_forfeit_requires_consistent_evidence(count, played, platform, conflicts):
    assert holds.conflicting_forfeit(receipt, platform, count, (played, played, 3)) is conflicts


def test_forfeit_proof_survives_an_intermittent_unconfirmed_rename(monkeypatch):
    from unittest.mock import MagicMock

    row = pending()
    monkeypatch.setattr(hltv, "_connect", lambda: MagicMock())
    monkeypatch.setattr(picklog, "_player_identity", lambda *a: ([1], False))
    monkeypatch.setattr(hltv, "_series_rows", lambda *a, **kw: [])
    monkeypatch.setattr(picklog, "_rename_roster_ok", lambda *a: False)
    monkeypatch.setattr(picklog, "_save_result", lambda k, v: row.update(result=json.dumps(v)))
    result = picklog.scope_result(row)
    assert result["status"] == "pending"
    picklog._note_pending(row, result)
    assert holds.pending(row) == receipt
    assert holds.conflicting_forfeit(holds.pending(row), "prizepicks", 0, ({1, 2, 3}, {1, 2, 3}, 3))
    picklog._note_pending(row, {"rule": "reschedule", "platform": "prizepicks"}, base={"seen": True})
    assert holds.pending(row) == receipt
    assert json.loads(row["result"])["seen"] is True


@pytest.mark.parametrize("case", ["zero", "different", "consistent"])
def test_both_settlement_routes_require_consistent_evidence(monkeypatch, case):
    from unittest.mock import MagicMock

    import platform_rules

    row = pending()
    played = {1, 2} if case == "different" else {2, 3}
    monkeypatch.setattr(hltv, "_connect", lambda: MagicMock())
    monkeypatch.setattr(picklog, "_player_identity", lambda *a: ([1], False))
    monkeypatch.setattr(picklog, "_rename_roster_ok", lambda *a: True)
    monkeypatch.setattr(picklog, "_map_state", lambda *a: (played, played, 3))
    monkeypatch.setattr(picklog, "_forfeited", lambda *a: 0 if case == "zero" else 1)
    monkeypatch.setattr(picklog, "_match_date", lambda *a: "2026-12-07")
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: {"found": True, "headshots": 18})
    monkeypatch.setattr(
        hltv, "_series_rows", lambda *a, **kw: [{"hltv_match": 1, "number": 2, "team": "red"}]
    )
    monkeypatch.setattr(hltv, "opponent_rows", lambda cur, rows, opp: (rows, "exact"))
    monkeypatch.setattr(picklog, "_timed", lambda *a: pytest.fail("must not infer a total"))
    # TEST FIXTURE ONLY. A future verified policy could settle compatible evidence.
    for name in ("forfeit_in_scope", "forfeit_outside_scope"):
        monkeypatch.setitem(platform_rules.RULES["prizepicks"], name, {"verified": True, "action": "void"})
    scoped = picklog.scope_result(row)
    direct = picklog._settle_hltv(row, now, datetime.fromisoformat(start))
    if case == "consistent":
        assert scoped["status"] == "void" and direct[0] == "void"
    else:
        assert scoped == dict(receipt, status="pending") and direct is None

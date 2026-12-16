"""No completion inferred from a clock, a missing row or a different sport."""

from contextlib import closing
from datetime import timedelta
import json
import sqlite3
import pytest
from sports.new_sports import shadow, settle, store, early_finals, capture_health, receipt_archive
from sports.tests.test_new_sports_shadow_1211 import build, offer, NOW, START, iso, ON, game, receipts

ENABLED = {**ON, "SCOUT_VERIFIED_FINALS": "1", "SCOUT_RESULT_INVENTORY": "1"}


def asof(minutes):
    return iso(START + timedelta(minutes=minutes))


def prepare(root, offers=1):
    build(root, [offer("s" + str(i)) for i in range(offers)])
    shadow.run(root, env=ENABLED, now=iso(NOW))
    final = game("p1", 0, pts=19, event="wnba:espn:E1", start=START)
    final["observed_at"] = final["known_at"] = asof(110)
    return final


def queue(root):
    with closing(sqlite3.connect(root / shadow.LEDGER)) as db:
        return db.execute("select * from settle_queue order by qkey").fetchall()


def test_final_before_timer_reuses_regular_rules_and_rechecks(tmp_path):
    box = prepare(tmp_path)
    db = tmp_path / "wnba" / "history.db"
    store.append(db, [box])
    report = shadow.run(tmp_path, env=ENABLED, now=asof(115))
    assert report["early_finals"]["eligible"] == 1
    assert report["settle"] == {"inserted:win": 1, "inserted:loss": 1}
    assert report["feedback"]["learned"] == 1
    assert queue(tmp_path)[0][-2:] == (1, 1)
    assert shadow.run(tmp_path, env=ENABLED, now=asof(171))["settle"] == {}
    box["stats"]["pts"] = 9
    box["known_at"] = box["observed_at"] = asof(400)
    store.append(db, [box])
    report = shadow.run(tmp_path, env=ENABLED, now=asof(505))
    assert report["settle"] == {"correction:win": 1, "correction:loss": 1}
    assert len(receipts(tmp_path, "receipts", settle.DB_NAME)) == 4
    # Running a test with a supplied clock must never inflate the production inventory.
    assert report["receipt_inventory"]["sports"]["wnba"]["graded_events"] == 0


@pytest.mark.parametrize(
    "fault",
    [
        "disabled",
        "different_event",
        "different_player",
        "changed_start",
        "unconfirmed",
        "no_game",
        "live",
        "later",
        "wrong_source",
        "bad_clock",
        "wrong_stat",
        "not_imported",
    ],
)
def test_unproven_finals_have_no_impact_on_queue(tmp_path, fault):
    box = prepare(tmp_path)
    start = queue(tmp_path)
    if fault == "different_event":
        box["event_id"] = "wnba:espn:E8"
    if fault == "different_player":
        box["player_id"] = "wnba:espn:p4"
    if fault == "changed_start":
        box["start"] = asof(-630)
    if fault == "unconfirmed":
        box["context"].pop("completed")
    if fault == "later":
        box["observed_at"] = box["known_at"] = asof(145)
    if fault == "wrong_source":
        box["source"] = "another"
    if fault == "wrong_stat":
        box["stats"].pop("pts")
    if fault == "live":
        box["context"]["completed"] = False
    path = tmp_path / "wnba" / "history.db"
    if fault != "no_game":
        store.append(path, [box])
    if fault == "not_imported":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "create table if not exists import_availability(revision text primary key, imported_at text)"
            )
            db.execute(
                "insert into import_availability select revision,? from observations where event=?",
                (asof(190), box["event_id"]),
            )
    switches = {**ENABLED, "SCOUT_VERIFIED_FINALS": "0"} if fault == "disabled" else ENABLED
    clock = asof(0) if fault == "bad_clock" else asof(115)
    assert not shadow.run(tmp_path, env=switches, now=clock)["settle"]
    assert not (tmp_path / settle.DB_NAME).exists()
    assert queue(tmp_path) == start


def test_spare_slots_only_and_failure_does_not_block(tmp_path, monkeypatch):
    box = prepare(tmp_path, offers=4)
    store.append(tmp_path / "wnba" / "history.db", [box])
    s = shadow.run(tmp_path, env=ENABLED, now=asof(115), max_settle=2)
    assert s["settlements_attempted"] == 2 and s["early_finals"]["eligible"] == 2
    assert sorted(r[-1] for r in queue(tmp_path)) == [0, 0, 1, 1]

    def error(*args):
        raise sqlite3.OperationalError("busy")

    monkeypatch.setattr(early_finals, "additional", error)
    s = shadow.run(tmp_path, env=ENABLED, now=asof(182))
    assert s["settlements_attempted"] == 2 and s["early_finals"]["error"] == "OperationalError"
    assert len(receipts(tmp_path, "receipts", settle.DB_NAME)) == 8


def test_reporting_latest_offered_sides_across_cold_and_live(tmp_path):
    path = tmp_path / settle.DB_NAME
    ref = dict(
        settle_version=settle.VERSION,
        sport="cbb",
        platform="underdog",
        offer_id="p1",
        side="over",
        line=11.5,
        settled_at=asof(120),
        event_id="cbb:espn:1",
        status="win",
        outcome="over",
        value=13,
        reason=None,
        rule=None,
        revisions=[],
        shadow={"clock": "wall"},
    )
    assert settle.record(path, ref) == "inserted"
    assert settle.record(path, {**ref, "side": "under", "status": "loss"}) == "inserted"
    pending = {
        **ref,
        "offer_id": "p2",
        "value": None,
        "outcome": None,
        "status": "pending",
        "reason": "rule_unverified",
    }
    assert settle.record(path, pending) == "inserted"
    assert settle.record(path, {**pending, "offer_id": "p3", "shadow": {"clock": "supplied"}}) == "inserted"
    first = early_finals.inventory(path)
    stats = first["sports"]["cbb"]
    assert (
        stats["events"]
        == stats["graded_events"]
        == stats["win"]
        == stats["loss"]
        == stats["pending"]
        == stats["rule_unverified"]
        == 1
    )
    late = START + timedelta(days=65)
    assert receipt_archive.rotate(tmp_path, "settlements", now=late, max_rows=50)["status"] == "archived"
    assert early_finals.inventory(path)["sports"] == first["sports"]
    assert (
        settle.record(
            path, {**ref, "outcome": "under", "status": "loss", "value": 6, "settled_at": iso(late)}
        )
        == "correction"
    )
    result = early_finals.inventory(path)
    assert result["sports"]["cbb"]["loss"] == 2 and not result["sports"]["cbb"].get("win")
    assert result["sports"]["cbb"]["corrections"] == 1
    assert result["segments"] >= 1
    result["sports"]["cbb"]["player_id"] = 777
    shadow._append_report(
        tmp_path,
        {
            "now": iso(late),
            "status": "ok",
            "receipt_inventory": result,
            "queue_overdue": 23,
            "early_finals": {"inspected": 30, "eligible": 12, "error": "do not echo"},
        },
    )
    diagnostics = capture_health.shadow_status(tmp_path)
    assert diagnostics["receipt_inventory"]["sports"]["cbb"]["loss"] == 2
    assert diagnostics["queue_overdue"] == 23 and diagnostics["early_finals"]["failed"]
    assert "player_id" not in json.dumps(diagnostics) and "do not echo" not in json.dumps(diagnostics)


def test_unavailable_inventory_does_not_claim_zero(tmp_path, monkeypatch):
    assert early_finals.inventory(tmp_path / "empty.db") == {"state": "missing"}
    prepare(tmp_path)
    monkeypatch.setattr(early_finals, "inventory", lambda *_: 1 / 0)
    s = shadow.run(tmp_path, env=ENABLED, now=asof(195))
    assert s["receipt_inventory"]["state"] == "unavailable"
    assert s["settle"] == {"inserted:pending:no_final_for_event": 2}


def test_previously_stored_blank_box_waits_for_player_stats(tmp_path):
    build(tmp_path, [offer(sport="cbb")], sport="cbb")
    path = tmp_path / "cbb" / "history.db"
    shadow.run(tmp_path, env=ENABLED, now=iso(NOW))
    rows = []
    for i in range(1, 7):
        row = game("p" + str(i), 0, event="cbb:espn:E1", start=START, sport="cbb")
        row["observed_at"] = row["known_at"] = asof(110)
        row["stats"] = {}
        row["context"].update(did_not_play=True, starter=i <= 5, participation="did_not_play",
                              participation_source=settle.ESPN_DNP_SOURCE)
        rows.append(row)
    store.append(path, rows)
    assert not shadow.run(tmp_path, env=ENABLED, now=asof(115))["settle"]
    due = shadow.run(tmp_path, env=ENABLED, now=asof(185))
    assert due["settle"] == {"inserted:pending:no_final_for_event": 2}
    player = game("p1", 0, pts=19, event="cbb:espn:E1", start=START, sport="cbb")
    player["observed_at"] = player["known_at"] = asof(190)
    store.append(path, [player])
    assert shadow.run(tmp_path, env=ENABLED, now=asof(216))["settle"] == {"correction:win": 1, "correction:loss": 1}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 7

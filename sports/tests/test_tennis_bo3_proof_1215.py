"""Offline receipts, linked controls and all-or-none settlement for the private trial."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy

import pytest

from forecast_feedback import event_clock, workload_evidence
from forecast_feedback import opportunity as op
from scripts import opportunity_report
from sports import tennis_bo3_receipts_1215 as capture
from sports.tests import test_tennis_bo3_reconciliation_1215 as base

START = op.ts(base.START)
END = START + 5000


def run(root, doc):
    return capture.observe(root, "tennis", doc, clock=lambda: base.NOW, budget=3)


def seed(root, monkeypatch, scores=(2, 1, 3), extra=False):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    doc = base.install(root, monkeypatch)
    assert run(root, doc)["sealed_trios"] == 1
    with closing(op.reader(root)) as con:
        rows = [
            op.verified(*record)["forecasts"][0] for record in con.execute("SELECT body,receipt FROM pairs")
        ]
    rows.sort(key=lambda r: r["evidence"]["slot"])
    if extra:
        ordinary = dict(
            rows[0],
            candidate_version="tennis-matchup-sets-1@different",
            evidence={},
            tail_method="posterior_sets",
        )
        op.write(root, [ordinary], clock=lambda: base.NOW + 1, budget=1)
    event = rows[0]["event"]
    proof = event_clock._proof("tennis", event, False, op.iso(base.NOW + 60), base.START, {"test": True})
    assert event_clock._persist(root, "tennis", {event: proof}, clock=lambda: base.NOW + 62) == 1
    outcomes = [op.resolution("tennis", r["locator"], s, op.iso(END)) for r, s in zip(rows, scores)]
    op.write(root, outcomes=outcomes, clock=lambda: END + 1, budget=1)
    return rows


def pages(root):
    out = []
    while True:
        code, page = workload_evidence.response(
            root, "tennis", {"cursor": out[-1]["next"] if out else None}
        )
        assert code == 200
        out.append(page)
        if not page["next"]:
            return out


def evaluate(export):
    return opportunity_report.evaluate(export, now=END + 300)


def trio(export):
    return sorted(
        [
            f
            for page in export
            for f in page["rows"]
            if f["row"]["candidate_version"].startswith("tennis-bo3-")
        ],
        key=lambda x: x["row"]["evidence"]["slot"],
    )


@pytest.mark.parametrize("score", [(2, 0, 2), (0, 2, 2), (1, 2, 3), (2, 1, 3)])
def test_score_only_verified_complete_fixture(tmp_path, monkeypatch, score):
    seed(tmp_path, monkeypatch, score)
    monkeypatch.setattr(workload_evidence, "LIMIT", 2)
    export = pages(tmp_path)
    before = deepcopy(export)
    assert len(export) == 2
    report = evaluate(export)
    assert report["selected"] == 3 and report["progress"]["verified_played"] == 3
    assert {x["stat"]: x["verified_matched"]["n"] for x in report["groups"]} == {
        "sets_won": 2,
        "sets_played": 1,
    }
    assert report["automatic_release"] is False
    assert before == export


@pytest.mark.parametrize(
    "reason", ["missing", "pending", "void", "late_correction", "timing", "impossible", "total", "fraction"]
)
def test_never_score_a_partial_or_incoherent_result(tmp_path, monkeypatch, reason):
    rows = seed(tmp_path, monkeypatch, extra=True)
    if reason in ("pending", "void", "late_correction"):
        outcome = op.resolution(
            "tennis",
            rows[2]["locator"],
            3 if reason == "late_correction" else None,
            op.iso(END + 30),
            pending=reason == "pending",
            void=reason == "void",
        )
        if reason == "late_correction":
            op.write(
                tmp_path,
                outcomes=[op.resolution("tennis", rows[2]["locator"], None, op.iso(END + 5), pending=True)],
                clock=lambda: END + 6,
                budget=1,
            )
        op.write(tmp_path, outcomes=[outcome], clock=lambda: END + 35, budget=1)
    export = pages(tmp_path)
    _a, b, total = trio(export)
    if reason == "missing":
        export[0]["rows"].remove(total)
    if reason == "timing":
        total["result"].pop("timing")
    if reason == "impossible":
        b["result"]["actual"] = 2
    if reason == "fraction":
        b["result"]["actual"] = 1.01
    if reason == "total":
        total["result"]["actual"] = 2
    before = deepcopy(export)
    report = evaluate(export)
    assert report["selected"] == 1
    (other,) = report["groups"]
    assert other["candidate_version"] == "tennis-matchup-sets-1@different" and other["played"] == 1
    assert report["progress"]["verified_played"] == 1 and sum(report["excluded"].values()) == len(
        trio(export)
    )
    assert before == export


def test_stale_view_of_identical_native_result_is_not_scored(tmp_path, monkeypatch):
    seed(tmp_path, monkeypatch, extra=True)
    export = pages(tmp_path)
    trio(export)[0]["result"]["result_id"] += 1000
    with pytest.raises(ValueError):
        evaluate(export)


def test_paginated_mixed_result_generation_cannot_score(tmp_path, monkeypatch):
    seed(tmp_path, monkeypatch)
    monkeypatch.setattr(workload_evidence, "LIMIT", 1)
    export = pages(tmp_path)
    top, ceiling, after = workload_evidence._cursor("tennis", "production", export[1]["next"])
    export[1]["next"] = workload_evidence._next(["tennis", "production", top, ceiling + 1, after])
    with pytest.raises(ValueError):
        evaluate(export)


def test_three_matching_corrected_results_can_be_scored_again(tmp_path, monkeypatch):
    rows = seed(tmp_path, monkeypatch)
    first = pages(tmp_path)
    outcomes = [
        op.resolution("tennis", r["locator"], actual, op.iso(END + 100))
        for r, actual in zip(rows, (0, 2, 2))
    ]
    op.write(tmp_path, outcomes=outcomes, clock=lambda: END + 101, budget=1)
    next_export = pages(tmp_path)
    assert [f["digest"] for f in trio(first)] == [f["digest"] for f in trio(next_export)]
    assert [f["result"]["actual"] for f in trio(next_export)] == [0, 2, 2]
    assert evaluate(next_export)["progress"]["verified_played"] == 3


def test_later_fixture_cannot_replace_a_pending_first_trio(tmp_path, monkeypatch):
    seed(tmp_path, monkeypatch)
    export = pages(tmp_path)
    first = trio(export)
    later = deepcopy(first)
    first[0]["result"] = None
    for index, fact in enumerate(later):
        row = fact["row"]
        row["offer"] += "r"
        row["locator"] = op.digest([row["locator"], "later"])
        row["ref"] = op.digest(["tennis", row["locator"]])
        fact["result"].update(ref=row["ref"], result_id=100 + index)
        fact["batch"] = op.identity(row).hex()
        row["known"] = row["issued"] = fact["sealed"] = op.iso(base.NOW + 10)
    tag = later[0]["row"]["candidate_version"]
    players = later[0]["row"]["evidence"]["players"]
    members = [(f["row"]["offer"], f["row"]["revision"], f["row"]["locator"]) for f in later]
    group = op.digest([base.model.PROTOCOL, tag, players, members])
    for fact in later:
        fact["row"]["evidence"]["group"] = group
        fact["digest"] = op.digest(
            {"registered": fact["registered"], "sealed": fact["sealed"], "forecasts": [fact["row"]]}
        )
    export[0]["rows"].extend(later)
    result = evaluate(export)
    assert result["selected"] == 0
    assert result["excluded"] == {"bo3_pending": 3, "bo3_repeat_fixture": 3}


def test_real_feed_terms_roundtrip_native_publication_and_latest_reviews(tmp_path, monkeypatch):
    from sports import expansion_forecasts as fc
    from sports.tests import test_tennis_bo3_terms_1215 as feed

    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    monkeypatch.setenv("TENNIS_PAYOUT_CAPTURE", "1")
    snap, _, _ = feed.collect(tmp_path, monkeypatch, feed.raw(), "1")
    board, doc, hist, current = base.source()
    (tmp_path / "current-matches.json").write_text(json.dumps(current))
    monkeypatch.setattr(capture.exp.boards, "board", lambda req: (200, snap))
    monkeypatch.setattr(capture.exp.research, "saved", lambda sport: {"players": hist})
    with closing(sqlite3.connect(tmp_path / op.FILE)) as con:
        op._schema(con)
    with closing(fc.connect("tennis")) as db, db:
        for a, b in zip(board, snap["offers"]):
            old = doc["forecasts"].pop(fc.offer_key(a))
            f = dict(
                old, inputs=[1, "visible only inside the native journal"], offer_revision=b["revision"]
            )
            f["id"] = fc.digest({k: v for k, v in f.items() if k not in ("id", "made_at")})
            ident = f["identity"]
            payload = fc.with_payout(b, f)
            assert "offered_payout" in payload
            db.execute(
                "INSERT INTO forecasts VALUES (?,?,?,?,?,?)",
                (
                    f["id"],
                    fc.offer_key(b),
                    ident["competition"],
                    ident["event_id"],
                    f["start"],
                    fc.encode(payload),
                ),
            )
            doc["forecasts"][fc.offer_key(b)] = {k: v for k, v in f.items() if k != "inputs"}
    before = deepcopy(doc)
    assert run(tmp_path, doc)["sealed_trios"] == 1 and doc == before
    export = pages(tmp_path)
    assert "visible only inside" not in json.dumps(export)
    a, b, total = trio(export)
    event = a["row"]["event"]
    proof = event_clock._proof("tennis", event, False, op.iso(base.NOW + 60), base.START, {"test": True})
    assert event_clock._persist(tmp_path, "tennis", {event: proof}, clock=lambda: base.NOW + 62) == 1

    def review(records, at):
        with closing(fc.connect("tennis")) as db, db:
            for fact, actual in records:
                oid = fact["row"]["locator"]
                ids = [op.digest([oid, at])]
                report = {
                    "forecast_id": oid,
                    "actual": actual,
                    "known_at": op.iso(at),
                    "participation": ["played"],
                    "result_ids": ids,
                }
                db.execute(
                    "INSERT INTO reviews VALUES (?,?,?,?)",
                    (fc.digest([oid, ids]), oid, op.iso(at), fc.encode(report)),
                )
        results, checked = capture.exp._reviews(tmp_path, "tennis", at + 1)
        op.write(tmp_path, outcomes=results, checked=checked, clock=lambda: at + 2, budget=1)
        return opportunity_report.evaluate(pages(tmp_path), now=at + 3)

    assert review([(a, 2), (b, 1), (total, 3)], END)["progress"]["verified_played"] == 3
    held = review([(total, None)], END + 3600)
    assert held["selected"] == 0 and held["excluded"] == {"bo3_pending": 3}


@pytest.mark.parametrize(
    "kind",
    ["slot", "player", "group", "source", "projection", "probability", "claim", "revision", "version"],
)
def test_fail_closed_on_resealed_inconsistent_proof(tmp_path, monkeypatch, kind):
    seed(tmp_path, monkeypatch)
    export = pages(tmp_path)
    a, _b, _total = trio(export)
    r = a["row"]
    ev = r["evidence"]
    if kind == "slot":
        ev["slot"] = 1
    if kind == "player":
        ev["players"].reverse()
    if kind == "group":
        ev["group"] = "a" * 64
    if kind == "source":
        ev["source_updated"] = base.START
    if kind == "projection":
        r["candidate"] += 0.1
    if kind == "probability":
        r["raw_candidate_over"] = 0.1
    if kind == "claim":
        ev["settlement"] = "paid"
    if kind == "revision":
        r["revision"] = "3" * 64
    if kind == "version":
        r["candidate_version"] = "tennis-matchup-sets-1@spoof"
    a["digest"] = op.digest({"registered": a["registered"], "sealed": a["sealed"], "forecasts": [r]})
    a["batch"] = op.identity(r).hex()
    with pytest.raises(ValueError):
        evaluate(export)


@pytest.mark.parametrize("corruption", ["missing", "repointed", "clock", "hidden", "owner", "publication"])
def test_require_exact_read_only_native_control(tmp_path, monkeypatch, corruption):
    doc = base.install(tmp_path, monkeypatch)
    a, _b, _total = doc["forecasts"].values()
    db = tmp_path / "forecasts.db"
    if corruption == "missing":
        db.unlink(missing_ok=True)
    elif corruption == "repointed":
        a["id"] = op.digest("some other receipt")
    elif corruption == "clock":
        for f in doc["forecasts"].values():
            f["made_at"] = base.OBS
        doc["at"] = base.OBS
    elif corruption == "publication":
        a["projection"] = 0.98
    elif corruption == "owner":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("UPDATE owner SET sport='soccer'")
    elif corruption == "hidden":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("UPDATE forecasts SET payload=json_set(payload,'$.inputs[0]',99)")
    run(tmp_path, doc)
    with closing(op.reader(tmp_path)) as con:
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 0
    if corruption == "missing":
        assert not db.exists()

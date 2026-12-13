"""Supplementary dated quotes never alter the registered control bundle."""

from contextlib import closing
import json
import sqlite3
import pytest

from sports import archive, config, paired_cache as pc, store
from sports.model import forward
from sports.tests import helpers as h
from sports.tests.test_paired_evidence import ledger, request
from sports.tests.test_price_cache_1213 import _hashes


def _quotes(**changes):
    ledger()
    with closing(store.connect()) as c, closing(forward.inputs_db()) as db:
        oid = db.execute("SELECT offer_record_id FROM inputs WHERE model_version='sm-1' LIMIT 1").fetchone()[
            0
        ]
        for name in ("fanduel", "betrivers"):
            q = h.offer(platform=name, oid=name + ":4", line=20, variant="main")
            key = store.put(c, q)["record_id"]
            args = dict(id=name, stat="points", at=h.T0, art="v", oid=oid, values={name: [key, 20, 0.91]})
            if name == "fanduel":
                args.update(changes)
            db.execute(
                "INSERT INTO inputs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    args["id"],
                    "mkt-" + name,
                    "nba",
                    args["stat"],
                    args["oid"],
                    args["art"],
                    args["at"],
                    json.dumps({"private_data": 1}),
                    json.dumps(args["values"]),
                    None,
                    None,
                    None,
                    h.T0,
                ),
            )
        db.commit()


def test_supplement_is_separate_owner_only_and_offers_an_exact_rollback(monkeypatch):
    _quotes()
    before = request()[1]
    hashes = _hashes([])
    assert request(direct="1", role="member")[0] == 403
    assert request(direct="2")[0] == 400
    assert request(direct="0")[1] == before
    code, page = request(direct="1")
    assert code == 200 and page["price_proof"] == "direct-1"
    assert len(page["rows"]) == 3
    assert "private_data" not in json.dumps(page)
    for r, old in zip(page["rows"], before["rows"]):
        extra = r.pop("direct")
        assert r == old
        assert [q["source"] for q in r["market"]["sources"]] == ["oddsapi:fanduel"]
        assert extra["state"] == "stored"
        assert sorted(q["source"] for q in extra["sources"]) == ["betrivers", "fanduel"]
        assert all(q["quote"]["platform"] == q["source"] for q in extra["sources"])
    assert request()[1] == before and _hashes([]) == hashes
    monkeypatch.setenv("SPORTS_DIRECT_PROOF_1213", "0")
    assert request(direct="1")[0] == 400 and request()[1] == before


@pytest.mark.parametrize(
    "change",
    [
        dict(art="other"),
        dict(stat="assists"),
        dict(oid="other"),
        dict(at="2026-10-20T00:00:00Z"),
        dict(values={"other": ["unrelated", 20, 0.5]}),
        dict(values={"fanduel": ["nonexistent", True, 0.5]}),
        dict(values={"fanduel": ["nonexistent", 20, 5]}),
        dict(values={"fanduel": ["nonexistent", 20, 0.6]}),
        dict(values={"fanduel": ["nonexistent", 20, 0.6], "bogus": []}),
    ],
)
def test_never_substitutes_a_sibling_quote_or_wrong_version(change):
    _quotes(**change)
    r = request(direct="1")[1]["rows"][0]
    assert r["market"]["state"] == "stored"
    assert not any(q.get("quote") for q in r["direct"]["sources"] if q["source"] == "fanduel")


def test_two_receipts_for_the_same_identity_fail_closed():
    _quotes()
    with closing(forward.inputs_db()) as db:
        db.execute(
            "INSERT INTO inputs SELECT 'duplicate', model_version,league,market,offer_record_id,"
            "artifact_sha,forecast_at,row_json,market_json,pmf_lo,pmf_json,policy_json,created_at "
            "FROM inputs WHERE model_version='mkt-fanduel'"
        )
        db.commit()
    row = request(direct="1")[1]["rows"][0]["direct"]
    assert row["state"] == "ambiguous" and row["sources"] == []


def test_direct_archive_can_resume_after_original_cursor_without_new_score_rows(monkeypatch):
    _quotes()
    hot = request(pmf="1", direct="1")[1]["rows"]
    with closing(store.connect()) as db:
        db.isolation_level = None
        ids = [r[0] for r in db.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        assert len(ids) == 4
        part = archive._archive_part(db, "nba", "2026-10-23", ids, "2026-11-15T10:00:00Z")
    paths = [archive.archive_dir() / part["file"]]
    old = _hashes(paths)
    monkeypatch.setenv("SPORTS_DIRECT_PROOF_1213", "0")
    assert pc.run(config.DATA_DIR)["quotes"] == 2
    monkeypatch.setenv("SPORTS_DIRECT_PROOF_1213", "1")
    info = pc.run(config.DATA_DIR, max_parts=0)
    assert info["through"] == 3 and info["direct_through"] == 3
    assert info["pending"] == 2 and info["state"] == "partial"
    assert pc.run(config.DATA_DIR)["quotes"] == 4
    fresh = request(archive="1", pmf="1", direct="1")[1]
    assert fresh["rows"] == hot and fresh["recovery"]["direct_through"] == 3
    assert "direct_through" not in request(archive="1")[1]["recovery"]
    assert _hashes(paths) == old
    with closing(sqlite3.connect(pc.path(config.DATA_DIR))) as db:
        assert pc._state(db, "before") == pc._state(db, "direct_before") == 0


def test_supplement_failure_never_loses_control_or_publishes_a_success(monkeypatch):
    _quotes()

    def unavailable(*args):
        raise sqlite3.OperationalError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(pc.direct_proof, "targets", unavailable)
        info = pc.run(config.DATA_DIR)
    assert (info["state"], info["quotes"], info["through"]) == ("complete", 2, 3)
    assert info["direct_state"] == "degraded" and info["direct_through"] == 0
    again = pc.run(config.DATA_DIR)
    assert again["direct_state"] == "complete"
    assert again["quotes"] == 4 and again["direct_through"] == again["through"] == 3


def test_direct_receipt_validated_against_the_stored_quote():
    _quotes()
    with closing(forward.inputs_db()) as db:
        raw = db.execute("SELECT market_json FROM inputs WHERE model_version='mkt-fanduel'").fetchone()[0]
        body = json.loads(raw)
        body["fanduel"][1] = 19.5
        db.execute("UPDATE inputs SET market_json=? WHERE model_version='mkt-fanduel'", (json.dumps(body),))
        db.commit()
    extra = request(direct="1")[1]["rows"][0]["direct"]
    assert extra == {"state": "mismatch", "sources": []}

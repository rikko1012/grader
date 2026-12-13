"""Owner evidence pages, pure fixture ledgers. No writes from the reader."""

from dataclasses import replace
import json
from types import SimpleNamespace
from sports import config, store, api_model, paired_evidence
from sports.model import learning, forward, shown
from sports.tests import helpers as h


def request(role="admin", league="nba", **kw):
    return api_model.admin_model(
        SimpleNamespace(rest="paired-evidence", role=role, query=dict(league=league, **kw))
    )


def ledger(n=3, bad=False):
    c = store.connect()
    store.put(c, h.event())
    oid = store.put(c, h.offer(line=20))["record_id"]
    other = store.put(c, h.offer(line=20, platform="oddsapi:fanduel", oid="fd:1"))["record_id"]
    score_db = learning.db()
    ic = forward.inputs_db()
    at = h.T0
    for i in range(n):
        fc = h.forecast(
            offer_snapshot_ids=(oid,),
            input_snapshot_ids=(oid,),
            model_version="sm-1",
            artifact_version="sm-1:v",
            data_version=f"ds-{i}",
            forecast_at=at,
        )
        store.put(c, fc)
        score_db.execute(
            "INSERT INTO scorecard VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fc.forecast_id,
                "s" + str(i),
                "sm-1",
                "nba",
                "points",
                fc.event_id,
                "prizepicks",
                20,
                "over",
                0.5,
                0.5,
                0.45,
                0.05,
                "win",
                "over",
                24,
                None,
                at,
                "2026-10-24T03:00:00Z",
                0,
            ),
        )
        ic.execute(
            "INSERT INTO inputs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fc.forecast_id,
                "sm-1",
                "nba",
                "points",
                oid,
                "different" if bad else "v",
                at,
                json.dumps({"absent_share": 0.3, "raw_private": "no", "actual": 24}),
                None,
                19,
                "[0.45,0.05,0.5]",
                None,
                at,
            ),
        )
    ic.execute(
        "INSERT INTO inputs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "f-other",
            "mc-1",
            "nba",
            "points",
            oid,
            "v",
            at,
            None,
            json.dumps({"oddsapi:fanduel": [other, 20, 0.53]}),
            None,
            None,
            None,
            at,
        ),
    )
    store.put(
        c,
        replace(
            h.event(),
            start_utc="2026-10-24T23:00:00Z",
            known_at="2026-10-24T04:00:00Z",
            observed_at="2026-10-24T04:00:00Z",
        ),
    )
    ic.commit()
    ic.close()
    score_db.commit()
    score_db.close()
    c.close()
    shown.record("nba", [(fc.forecast_id, "points", 20, dict(po=0.48, pu=0.47, pp=0.05, mode="M"))], at)
    return fc


def test_evidence_joins_immutable_as_of_inputs_and_roundtrips(monkeypatch):
    f = ledger()
    monkeypatch.setattr(paired_evidence, "MAX_ROWS", 2)
    root = config.DATA_DIR
    before = {
        p: p.read_bytes()
        for p in (
            root / "canonical.db",
            root / "model/learning.db",
            root / "model/forecasts.db",
            root / "model/shown.db",
        )
    }
    status, a = request(pmf="1")
    assert status == 200 and a["counts"] == {"paired": 2}
    b = request(before=str(a["next_before"]))[1]
    assert [r["seq"] for r in a["rows"] + b["rows"]] == [3, 2, 1]
    assert b["next_before"] is None
    r = a["rows"][0]
    assert (r["start"], r["forecast_id"]) == (h.START, f.forecast_id)
    assert r["features"] == {"absent_share": 0.3} and r["display_evidence"]["p_over"] == 0.48
    assert r["market"]["sources"][0]["quote"]["platform"] == "oddsapi:fanduel"
    assert r["pmf"] == [0.45, 0.05, 0.5] and "pmf" not in b["rows"][0]
    assert not request(band="high")[1]["rows"]
    assert not request(league="nfl")[1]["rows"]
    assert all(p.read_bytes() == v for p, v in before.items())


def test_missing_inputs_are_counted_not_reconstructed():
    ledger(1, True)
    a = request()[1]
    assert a.get("counts") == {"input_mismatch": 1}
    assert "features" not in a["rows"][0]


def test_restricted_and_bounded():
    assert request(role="member")[0] == 403
    assert request()[0] == 503
    assert request(league="anything")[0] == 400
    assert request(pmf="all")[0] == 400
    assert request(band="other")[0] == 400
    assert request(before="-1")[0] == 400
    assert request(before="9" * 19)[0] == 400


def test_raw_and_superseded_never_mixed():
    ledger()
    db = learning.db()
    db.execute("UPDATE scorecard SET superseded=1 WHERE rowid=2")
    db.commit()
    db.close()
    a = request()[1]
    assert a["counts"] == {"paired": 2, "superseded": 1}
    assert [r["seq"] for r in a["rows"]] == [3, 1]

"""The member API, PMF ladder and board must choose the same input revision."""

import json

import pytest

from sports import snapshots, store
from sports.model import pipeline
from sports.tests.test_fc_confirmed_1204 import (  # noqa: F401
    T1,
    T2,
    T3,
    T4,
    _fc,
    _offer,
    _payloads,
    con,
)


def latest(c, o, rid):
    return pipeline._winner_forecasts(c, o.league, [o.event_id], {rid})[0]


def _ab(c):
    o, rid = _offer(c)
    a, b = _fc(rid, o, T1), _fc(rid, o, T2, p=0.37)
    for f in (a, b):
        assert store.put(c, f)["status"] == "inserted"
    assert latest(c, o, rid).forecast_id == b.forecast_id
    return o, rid, a, b


@pytest.mark.parametrize("carry", ["1", "0"])
def test_board_and_ladder_after_a_b_a_without_an_append(con, monkeypatch, carry):  # noqa: F811
    monkeypatch.setenv("SPORTS_SNAPSHOT_KEEP_CACHE", carry)
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "1")
    o, rid, a, b = _ab(con)
    before = [tuple(t) for t in _payloads(con)]
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"
    confirmed = {a.forecast_id: store.confirmed_at(con, a, T4)}
    board = snapshots._choose([(a, rid, 1), (b, rid, 1)], confirmed)[0][0]
    assert latest(con, o, rid).forecast_id == board.forecast_id == a.forecast_id
    assert latest(con, o, rid).forecast_at == T1
    assert store.put(con, _fc(rid, o, T4, p=0.37))["status"] == "unchanged"
    assert latest(con, o, rid).forecast_id == b.forecast_id
    assert [tuple(t) for t in _payloads(con)] == before


@pytest.mark.parametrize("bad", ["another", "future", "equal", "switch", "rollback", "asof"])
def test_carry_cannot_promote_an_invalid_recheck(con, monkeypatch, bad):  # noqa: F811
    monkeypatch.setenv("SPORTS_SNAPSHOT_KEEP_CACHE", "1")
    o, rid, a, b = _ab(con)
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"
    assert latest(con, o, rid).forecast_id == a.forecast_id
    if bad == "switch":
        monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    elif bad == "rollback":
        monkeypatch.setenv("SPORTS_CONFIRMED_LADDER_1215", "0")
    elif bad == "asof":
        assert (
            pipeline._winner_forecasts(con, "nba", [o.event_id], {rid}, as_of=T2)[0].forecast_id
            == b.forecast_id
        )
        assert (
            pipeline._winner_forecasts(con, "nba", [o.event_id], {rid}, as_of=T3)[0].forecast_id
            == a.forecast_id
        )
        return
    else:
        con.execute(
            "UPDATE forecast_keys SET confirmed_at=?, forecast_id=? WHERE input_key=?",
            (
                {"future": "2999-12-31T00:00:00Z", "equal": T2}.get(bad, T3),
                "not-the-same" if bad == "another" else a.forecast_id,
                store.forecast_key(a),
            ),
        )
    assert latest(con, o, rid).forecast_id == b.forecast_id


def test_cache_reopens_on_corrupt_or_missing_details(con, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SPORTS_SNAPSHOT_KEEP_CACHE", "1")
    o, rid, a, _ = _ab(con)
    store.put(con, _fc(rid, o, T3))
    p = pipeline.keep_path("nba")
    previous = json.loads(p.read_text(encoding="utf-8"))
    previous["keys"][0].pop()
    p.write_text(json.dumps(previous), encoding="utf-8")
    assert latest(con, o, rid).forecast_id == a.forecast_id


def test_api_snapshot_and_full_pmf_keep_the_returned_forecast(con, monkeypatch):  # noqa: F811
    from sports.model import forward

    o, rid, a, b = _ab(con)
    con.commit()
    with forward.inputs_db() as db:
        db.executemany(
            "INSERT INTO inputs(forecast_id,pmf_lo,pmf_json) VALUES(?, 0, ?)",
            [(a.forecast_id, "[0.4,0.6]"), (b.forecast_id, "[0.63,0.37]")],
        )
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"
    con.commit()
    pipeline.write_snapshot(now=T4, include_reports=False)
    rows = json.loads((pipeline.api_dir() / "forecasts_nba.json").read_text(encoding="utf-8"))["forecasts"]
    assert [r["forecast_id"] for r in rows if r["offer_record_id"] == rid] == [a.forecast_id]
    pmf = json.loads((pipeline.api_dir() / "pmf_nba.json").read_text(encoding="utf-8"))["pmf"]
    assert pmf[a.forecast_id]["p"] == [0.4, 0.6] and b.forecast_id not in pmf


@pytest.mark.parametrize("limit", [1, 12])
def test_bounded_metadata_keeps_correct_confirmation_in_either_path(con, monkeypatch, limit):  # noqa: F811
    monkeypatch.setattr(pipeline, "_KEEP_LIMIT", limit)
    monkeypatch.setenv("SPORTS_SNAPSHOT_KEEP_CACHE", "1")
    o, rid, a, b = _ab(con)
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"
    assert latest(con, o, rid).forecast_id == a.forecast_id
    assert latest(con, o, rid).forecast_id == a.forecast_id
    assert store.put(con, _fc(rid, o, T4, p=0.37))["status"] == "unchanged"
    assert latest(con, o, rid).forecast_id == b.forecast_id


def test_compact_input_key_matches_real_forecast_canonical_bytes(con):  # noqa: F811
    o, rid = _offer(con)
    fc = _fc(rid, o, T1)
    d = json.loads(json.dumps(fc.to_dict()))
    assert pipeline._stored_input_key(d) == store.forecast_key(fc)
    d.pop("seed", None)
    d["irrelevant"] = "unrelated field"
    assert pipeline._stored_input_key(d) == store.forecast_key(store.from_dict(d))
    d["p_over"] = 0.111111
    assert pipeline._stored_input_key(d) != store.forecast_key(fc)


def test_missing_and_legacy_key_tables_leave_original_winner(con):  # noqa: F811
    o, rid, a, b = _ab(con)
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"
    assert latest(con, o, rid).forecast_id == a.forecast_id
    con.execute("ALTER TABLE forecast_keys RENAME TO old_forecast_keys")
    assert latest(con, o, rid).forecast_id == b.forecast_id
    con.execute("CREATE TABLE forecast_keys(input_key TEXT PRIMARY KEY, forecast_id TEXT)")
    assert latest(con, o, rid).forecast_id == b.forecast_id

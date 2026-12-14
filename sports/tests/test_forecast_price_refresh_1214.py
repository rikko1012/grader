"""A later price cannot lose the first timely prediction or replace its value."""

from contextlib import closing
from copy import deepcopy

import pytest

from forecast_feedback import opportunity as op, single_offer
from sports.new_sports import forecast, settle, store, workload_recovery
from sports.tests.test_single_offer_1214 import T, source


def captured(root, f, at, share, **change):
    data = deepcopy(f)
    sides = {side: {"multiplier": share} for side in f["quote"]["sides"]}
    o = dict(
        sport="cbb",
        platform="underdog",
        offer_id=f["offer_id"],
        event_id="cbb:underdog:g",
        player_id="cbb:underdog:p",
        line=f["line"],
        start=f["start_at"],
        stat=f["market"],
        scope=f["period"],
        variant="standard",
        sides=sides,
        observed_at=op.iso(T + at),
        revision=op.digest(["revision", at]),
    )
    o.update(change)
    stamp = op.iso(T + at)
    q, qh, when = forecast.quote_of(o, stamp)
    ident = dict(
        data["identity"],
        sport="cbb",
        checked_at=stamp,
        source="espn",
        proof=dict(
            provider_event_id=o["event_id"],
            provider_player_id=o["player_id"],
            event_observed_at=stamp,
            player_observed_at=stamp,
        ),
    )
    data.update(
        quote=q,
        quote_hash=qh,
        quote_known_at=when,
        forecast_at=stamp,
        inputs_hash=op.digest([qh, "data"]),
        identity=ident,
        shadow=dict(clock="wall", offer=o),
    )
    assert forecast.capture(root / forecast.DB_NAME, data, captured_at=op.iso(T + at + 1)) == "inserted"
    return data


def save_result(root, f, side, val, offset, *, mismatch=None):
    observed = op.iso(T + offset)
    event = dict(
        sport="cbb",
        event_id=f["event_id"],
        player_id=f["player_id"],
        scope="full_game",
        start=f["start_at"],
        source="espn",
        team="one",
        opponent="two",
        observed_at=observed,
        known_at=observed,
        stats={"pts": val, "min": 35},
        context={"completed": True},
    )
    store.append(root / "cbb" / "history.db", [event])
    r = settle.settle_from_history(root, f["shadow"]["offer"], f["identity"], side, settled_at=observed)
    assert r["status"] in settle.DECIDED and r["value"] == val
    r["shadow"] = dict(clock="wall", forecast_inputs_hash=f["inputs_hash"])
    if mismatch == "other_revision":
        r["revisions"][0]["revision"] = "not-a-match"
    if mismatch == "different_points":
        r["value"] = 99
    if mismatch == "changed_clock":
        r["shadow"]["clock"] = "supplied"
    if mismatch == "unknown_inputs":
        r["shadow"]["forecast_inputs_hash"] = "unmatched"
    if mismatch == "other_player":
        r["provider_player_id"] = "cbb:underdog:other"
    settle.record(root / settle.DB_NAME, r)


@pytest.mark.parametrize("side", ["under", "over", "two"])
def test_refreshed_quote_preserves_frozen_trial(tmp_path, side):
    single = side != "two"
    if not single:
        side = "over"
    f, history = source(side=side)
    if not single:
        f["quote"]["sides"]["under"] = {"multiplier": 1}
    store.append(tmp_path / "cbb" / "history.db", history)
    run = lambda i: workload_recovery.recover(tmp_path, clock=lambda: T + i, budget=5, single=single)
    first = captured(tmp_path, f, 0, 1.1)
    assert run(45)["capture"]["forecast"] == 1
    new = captured(tmp_path, f, 90, 0.92)
    assert not run(130)["capture"].get("forecast")
    assert first["inputs_hash"] != new["inputs_hash"]
    assert first["quote_hash"] != new["quote_hash"]
    save_result(tmp_path, new, side, 16, 3900)
    assert run(4400)["results"].get("settled") == 1
    save_result(tmp_path, new, side, 0, 6500)
    assert run(6900)["results"].get("corrected") == 1
    assert not run(7100)["results"].get("corrected")
    directory = tmp_path / single_offer.STORE if single else tmp_path
    with closing(op.reader(directory)) as db:
        assert db.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(16,), (0,)]
        (batch,) = db.execute("SELECT body,receipt FROM pairs").fetchall()
        row = op.verified(*batch)["forecasts"][0]
        assert row["revision"] == first["quote_hash"]
        if single:
            assert row["side_multiplier"] == 1.1


@pytest.mark.parametrize(
    "why",
    [
        "other_revision",
        "different_points",
        "changed_clock",
        "unknown_inputs",
        "other_player",
        "other_game",
        "changed_sides",
        "different_offer_start",
    ],
)
def test_refresh_proof_must_match_original_and_played_stat(tmp_path, why):
    f, h = source(side="under")
    store.append(tmp_path / "cbb" / "history.db", h)
    run = lambda i: workload_recovery.recover(tmp_path, clock=lambda: T + i, budget=5, single=True)
    captured(tmp_path, f, 0, 1.1)
    assert run(30)["capture"]["forecast"] == 1
    change = {}
    if why == "other_game":
        change["event_id"] = "cbb:underdog:other"
    if why == "changed_sides":
        change["sides"] = {"under": {}, "over": {}}
    if why == "different_offer_start":
        f["start_at"] = op.iso(T + 3630)
    newer = captured(tmp_path, f, 60, 0.97, **change)
    save_result(tmp_path, newer, "under", 16, 4000, mismatch=why)
    result = run(4100)["results"]
    assert result.get("rejected") == 1 and not result.get("settled")

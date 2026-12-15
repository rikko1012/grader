"""Locked pregame inputs, private comparison seals and native revisions for Dota."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from forecast_feedback import dota_duration as d1
from forecast_feedback import dota_exposure as d2
from forecast_feedback import event_clock
from forecast_feedback import moba_exposure as m
from forecast_feedback import opportunity as op
from scripts import opportunity_report as report
from tests import test_dota_duration_1214 as dota_fix
from tests.moba_exposure_fixture import MADE, SNAP, START, T, check_pair, read
from tests.moba_exposure_fixture import enabled as enabled  # noqa: PLC0414 - shared fixture


def dota():
    doc, ps = dota_fix.fixture()
    doc.update(p_over=0.45, p_under=0.55, p_push=0)
    doc["provenance"].update(
        player_history={"source_read_at": SNAP},
        roster={"available_at": op.iso(T - 600), "source_read_at": op.iso(T - 500)},
    )
    games = []
    for j in range(8):
        for n in (1, 2):
            g = dota_fix.game(ps, j)
            g.update(number=n, map_id=f"{j}_{n}", winner_team_id="home" if j % 2 else "away")
            games.append(g)
    return doc, games


def test_duration_cannot_cancel_and_time_unit_is_irrelevant():
    rows = [(i, None, i % 2, 10 + i, 20 + i, 1) for i in range(10)]
    scaled = [(*r[:4], r[4] * 60, 1) for r in rows]
    stretched = [(*r[:4], r[4] * 4 if i == 0 else r[4], 1) for i, r in enumerate(rows)]
    for result in (0, 1):
        duration, rate = m._pace(rows, result)
        minutes, per_second = m._pace(scaled, result)
        assert duration * 60 == pytest.approx(minutes)
        assert per_second * 60 == pytest.approx(rate)
        changed = m._pace(stretched, result)
        assert duration * rate != pytest.approx(changed[0] * changed[1])


@pytest.mark.parametrize("name", ["Kills", "Assists", "Kills + Assists", "Deaths"])
def test_dota_observed_prematch_only_and_no_duplicate_meetings(name):
    doc, games = dota()
    doc["identity"]["stat"] = name
    idx = d2._index(games, [doc])
    target = d2.target(doc)
    pred, counts, source = m.project(idx, target)
    facts = pred["evidence"]
    assert source == "verified_map_form" and facts["team_maps"] == len(games) == facts["role_games"]
    assert facts["picks"] == 3 and facts["pick_history"] == 12
    assert len(counts) == 16 and facts["current_club"] == 16
    assert facts["states"]["win"]["observations"] == facts["states"]["loss"]["observations"] == 8
    p = facts["map_win"]
    assert pred["candidate"] == pytest.approx(
        2 * (p * facts["states"]["win"]["mean"] + (1 - p) * facts["states"]["loss"]["mean"]), abs=1e-6
    )
    refused = [
        dict(games[0], series_id="next", map_id="target"),
        dict(games[1], series_id="late", map_id="future", observed_at=op.iso(T - 10)),
        dict(games[1], series_id="reconstructed", map_id="fallback", timing_verified=False),
        dict(games[1], series_id="partial", map_id="partial", players=games[1]["players"][:-1]),
        dict(games[1], series_id="winner", map_id="unknown", winner_team_id="absent"),
    ]
    doc.update(hero_id=77, actual_lane="safe", winner_team_id="home")
    assert m.project(d2._index(games + refused, [doc]), d2.target(doc))[0] == pred
    with pytest.raises(m.Missing, match="duplicate_history"):
        m.project(d2._index(games + [games[0]], [doc]), target)


def test_dota_lineup_and_game_clock_refusals():
    doc, _games = dota()
    doc["roles"]["1"] = 2
    with pytest.raises(m.Missing, match="unverified_lineup"):
        d2.target(doc)
    doc["roles"]["1"] = 1
    doc["provenance"]["roster"]["source_read_at"] = START
    with pytest.raises(m.Missing, match="future_roster_or_history"):
        d2.target(doc)
    doc["provenance"]["roster"]["source_read_at"] = MADE
    doc["provenance"]["player_history"]["source_read_at"] = START
    with pytest.raises(m.Missing, match="future_roster_or_history"):
        d2.target(doc)


def test_dota_parent_is_immutable_and_results_shared_once(tmp_path):
    doc, games = dota()
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        db.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY, body TEXT)")
        db.execute("INSERT INTO forecasts VALUES (?,?)", (doc["id"], json.dumps(doc)))
        assert not d2.observe(tmp_path, games, [doc], clock=lambda: T + 1)
        assert d1.observe(tmp_path, db, games, [doc], clock=lambda: T + 1.0000002)["forecast"] == 1
        previous = read(tmp_path, "dota")
        assert d2.observe(tmp_path, games, [doc], clock=lambda: T + 2)["forecast"] == 1
        page = read(tmp_path, "dota")
        assert page["rows"][:1] == previous["rows"]
        b = check_pair(page, d2.VERSION)
        assert 0 < b["raw_candidate_over"] < 1 and b["raw_candidate_push"] == 0
        assert b["tail_method"] == "paired_two_maps" and b["candidate"] > 0
        assert not d2.observe(tmp_path, games, [doc], clock=lambda: T + 3).get("forecast")
        pending = op.due(tmp_path, "dota", clock=lambda: T + 6000)
        assert len(pending) == 1 and pending[0][0] == b["ref"]
        live = [
            dict(
                games[x],
                series_id="next",
                number=x + 1,
                map_id=f"test-{x}",
                started_at=op.iso(T + 3605),
                ended_at=op.iso(T + 12000),
                observed_at=op.iso(T + 12200),
            )
            for x in range(2)
        ]
        assert event_clock.game_clocks(tmp_path, "dota", live, clock=lambda: T + 13000) == 1
        assert d1.observe(tmp_path, db, games + live, [], clock=lambda: T + 14000)["settled"] == 1
        groups = report.evaluate([read(tmp_path, "dota")], now=T + 14001)["groups"]
        assert len(groups) == 2 and all(x["verified_matched"]["n"] == 1 for x in groups)
        live[0]["players"][0]["kills"] += 1
        assert d1.observe(tmp_path, db, games + live, [], clock=lambda: T + 18000)["corrected"] == 1
        updated = read(tmp_path, "dota")
        assert [f["result"]["actual"] for f in updated["rows"]] == [17, 17]
        with closing(op.reader(tmp_path)) as src:
            assert src.execute("SELECT count(*) FROM results").fetchone() == (2,)
            assert src.execute("SELECT count(*) FROM pending").fetchone() == (1,)


def test_dota_receipt_tampering_late_revisions_and_rollbacks(tmp_path, monkeypatch):
    doc, games = dota()
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        d1.observe(tmp_path, db, games, [doc], clock=lambda: T + 1)
        monkeypatch.setenv("SCOUT_MOBA_EXPOSURE_DOTA", "0")
        assert not d2.observe(tmp_path, games, [doc], clock=lambda: T + 2)
        monkeypatch.setenv("SCOUT_MOBA_EXPOSURE_DOTA", "1")
        for altered in (
            dict(doc, made_at=op.iso(T + 1)),
            dict(doc, id="different"),
            dict(doc, offered_sides=["under"]),
            dict(doc, identity=dict(doc["identity"], line=18.5)),
        ):
            assert not d2.observe(tmp_path, games, [altered], clock=lambda: T + 3).get("forecast")
        assert not d2.observe(tmp_path, games, [doc], clock=lambda: T + 1800).get("forecast")
        assert len(read(tmp_path, "dota")["rows"]) == 1
        doc["provenance"]["roster"]["available_at"] = START
        assert (
            d2.observe(tmp_path, games, [doc], clock=lambda: T + 4)["missing:future_roster_or_history"] == 1
        )
        row = check_pair(read(tmp_path, "dota"), d2.VERSION)
        assert row["candidate"] is None and "raw_candidate_over" not in row


@pytest.mark.parametrize("fail", [False, True])
def test_worker_observes_after_parent_and_isolates_failure(tmp_path, monkeypatch, fail):
    import dota_feedback
    import dota_forecast_worker as worker
    from forecast_feedback import esports_single, quality

    doc, games = dota()
    monkeypatch.setattr(worker.cap, "journal_dir", lambda: tmp_path)
    monkeypatch.setattr(dota_feedback, "cycle", lambda *a: {})
    monkeypatch.setattr(quality, "after_traces", lambda *a, **kw: None)
    monkeypatch.setattr(worker, "_opponents", lambda *a: None)
    monkeypatch.setattr(esports_single, "enabled", lambda *a: False)
    original = d1.observe
    monkeypatch.setattr(d1, "observe", lambda *a: original(*a, clock=lambda: T + 1))
    run = d2.observe

    def check(*args):
        assert len(read(tmp_path, "dota")["rows"]) == 1
        if fail:
            raise RuntimeError("do not persist this text")
        return run(*args, clock=lambda: T + 2)

    monkeypatch.setattr(d2, "observe", check)
    state = {}
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        worker._feedback(state, db, games, [doc], None)
    assert state["duration_trials"]["forecast"] == 1
    if fail:
        assert state["map_exposure"] == {"error": "RuntimeError"}
        assert len(read(tmp_path, "dota")["rows"]) == 1
    else:
        assert state["map_exposure"]["forecast"] == 1
        check_pair(read(tmp_path, "dota"), d2.VERSION)

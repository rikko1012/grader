"""BO3 reconciliation uses no online inputs, baseline changes or outcome replay."""

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import numpy as np
import pytest

from forecast_feedback import opportunity as op
from sports import expansion_feedback
from sports import expansion_offers as offers
from sports import tennis_bo3_receipts_1215 as capture
from sports.projection_candidates import tennis_bo3_reconciliation_1215 as model

ISSUE = "2026-12-15T07:00:00Z"
OBS = "2026-12-15T07:01:00Z"
NOW = op.ts("2026-12-15T07:02:00Z")
START = "2026-12-15T10:00:00Z"


def market(stat, line, mean, over):
    return {
        "stat": stat,
        "scope": "full_game",
        "line": line,
        "projection": mean,
        "p_over": over,
        "p_under": 1 - over,
        "p_push": 0,
    }


def native_inputs(mass, lines):
    a, b, c, d = mass
    return [
        market("sets_won", lines[0], 2 * (a + b) + d, (1 - c) if lines[0] == 0.5 else a + b),
        market("sets_won", lines[1], 2 * (c + d) + b, (1 - a) if lines[1] == 0.5 else c + d),
        market("sets_played", 2.5, 2 + b + d, b + d),
    ]


@pytest.mark.parametrize("lines", [(0.5, 0.5), (0.5, 1.5), (1.5, 0.5), (1.5, 1.5)])
def test_reproduce_consistent_probabilities_on_boundaries_and_inside(lines):
    for mass in [[0.3, 0.1, 0.2, 0.4], [1, 0, 0, 0], [0, 0.5, 0, 0.5], [0, 0, 0, 1]]:
        baseline = native_inputs(mass, lines)
        result = model.reconcile(*baseline)
        assert result["score_mass"] == pytest.approx(mass)
        assert result["distance_squared"] < 1e-20
        for x, y in zip(baseline, result["prices"]):
            assert x["p_over"] == pytest.approx(y["p_over"])
            assert x["projection"] == pytest.approx(y["projection"])


def test_projection_satisfies_all_first_order_optimality_inequalities():
    rng = np.random.default_rng(9182)
    for _ in range(40):
        a, b = rng.dirichlet([0.5, 0.5, 0.5], size=2).tolist()
        p = rng.random()
        inputs = [
            market("sets_won", 0.5, a[1] + 2 * a[2], 1 - a[0]),
            market("sets_won", 1.5, b[1] + 2 * b[2], b[2]),
            market("sets_played", 2.5, 2 + p, p),
        ]
        out = model.reconcile(*inputs)
        q = np.array(out["score_mass"])
        assert min(q) >= 0 and q.sum() == pytest.approx(1)

        # Independent direction check on this convex objective. No direction
        # from the answer towards any simplex vertex may reduce the loss.
        def mapped(v):
            w, x, y, z = v
            return np.array([y, z, w + x, w, x, y + z, w + y, x + z])

        error = mapped(q) - np.r_[a, b, 1 - p, p]
        assert error @ error == pytest.approx(out["distance_squared"])
        assert min(error @ mapped(v - q) for v in np.eye(4)) >= -1e-10
        swap = model.reconcile(inputs[1], inputs[0], inputs[2])
        assert swap["score_mass"] == pytest.approx([q[2], q[3], q[0], q[1]])


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "set1"},
        {"stat": "games_won"},
        {"p_over": True},
        {"p_under": float("nan")},
        {"line": 1},
        {"line": 2.5},
        {"p_push": 0.1},
        {"projection": 0.01},
        {"projection": 2.3},
    ],
)
def test_invalid_native_market_rejected(change):
    a, b, t = native_inputs([0.4, 0.1, 0.2, 0.3], (0.5, 0.5))
    with pytest.raises(ValueError):
        model.reconcile(dict(a, **change), b, t)
    with pytest.raises(ValueError):
        model.reconcile(a, b, dict(t, projection=2.6))


def source(comp="atp_challenger"):
    league, site = (
        ("atp", "ATP Challenger Example") if comp == "atp_challenger" else ("wta", "WTA 125K Example")
    )
    eid = f"{league}:365scores:{comp}:9182:91234"
    people = [
        {"id": f"{league}:player:365scores:{i}", "name": name}
        for i, name in [(31, "Test First"), (32, "Test Second")]
    ]
    game = {
        "event_id": eid,
        "competition": comp,
        "participants": people,
        "status": "scheduled",
        "start": START,
        "name": "Example",
        "known_at": ISSUE,
        "observed_at": ISSUE,
        "major": False,
    }
    docs = {"sport": "tennis", "at": ISSUE, "forecasts": {}}
    board = []
    facts = {}
    controls = [
        market("sets_won", 0.5, 1, 0.55),
        market("sets_won", 1.5, 1.2, 0.45),
        market("sets_played", 2.5, 2.1, 0.1),
    ]
    for i, native in enumerate(controls):
        j = i % 2
        p = people[j]
        identity = {"competition": comp, "event_id": eid, "player_id": p["id"]}
        o = offers.finish(
            {
                "sport": "tennis",
                "platform": "underdog",
                "variant": "balanced",
                "player_id": f"tennis:underdog:p{j}",
                "player": p["name"],
                "opponent": people[1 - j]["name"],
                "tour": league,
                "competition": site,
                "offer_id": str(i + 1),
                "event_id": "tennis:underdog:472",
                "ud_ids": [f"ml-{i}", 472, "SoloGame"],
                "start": START,
                "scope": "full_game",
                "label": model.MARKETS[native["stat"]][0],
                "stat": native["stat"],
                "line": native["line"],
                "observed_at": OBS,
                "source_updated_at": ISSUE,
                "sides": {"over": {"multiplier": 0.87}, "under": {"multiplier": 1.08}},
            }
        )
        board.append(o)
        f = dict(
            native,
            identity=identity,
            sport="tennis",
            platform="underdog",
            offer_id=o["offer_id"],
            start=START,
            history_scope="full_game",
            offer_revision=o["revision"],
            context_used={"best_of": 3},
            distribution="finite-score-dirichlet",
            sample=8,
            grade="Lean",
            side="over",
            p_side=native["p_over"],
            made_at=ISSUE,
            model_version="native",
        )
        f["id"] = op.digest({k: v for k, v in dict(f, inputs=[1]).items() if k != "made_at"})
        docs["forecasts"][capture.exp.forecasts.offer_key(o)] = f
        facts[capture.exp.research.key(o)] = {
            "identity": identity,
            "scope": "full_game",
            "checked_at": ISSUE,
            "event": {"event_id": eid, "start": START, "status": "scheduled"},
        }
    return board, docs, facts, [game]


def collect(data, now=NOW):
    return list(capture.groups(*data, now, "candidate", time.monotonic() + 5))


@pytest.mark.parametrize("comp", ["atp_challenger", "wta125"])
def test_scope_and_source_controls_and_deterministic_order(comp):
    data = source(comp)
    original = deepcopy(data)
    (trio,) = collect(data)
    assert original == data
    assert {x["evidence"]["slot"] for x in trio} == {0, 1, 2}
    assert len({x["evidence"]["group"] for x in trio}) == 1
    assert all(x["evidence"]["settlement"] == "completed_bo3_only" for x in trio)
    assert all(x["raw_candidate_push"] == 0 and x["raw_baseline_push"] == 0 for x in trio)
    data[0].reverse()
    assert collect(data) == [trio]
    assert not collect(data, now=op.ts(START))
    assert not collect(data, now=op.ts(OBS) - 1)
    assert not collect(data, now=op.ts(OBS) + 300)


@pytest.mark.parametrize(
    "problem",
    [
        "void",
        "retired",
        "walkover",
        "cancelled",
        "postponed",
        "format",
        "later_format",
        "no_sides",
        "unpriced",
        "moved",
        "cross_book",
        "different_tour",
        "later_stat",
        "live",
        "late",
        "earlier",
        "single",
        "wrong_event",
        "ambiguous",
        "same_player",
        "alias",
        "source_start",
        "withdrawn",
        "mixed_start",
        "nonstandard",
        "same_id",
        "fractional",
        "hold",
        "promotional",
        "short",
        "second_set",
        "before_registration",
        "source_updated",
        "wrong_market",
        "duplicate",
        "missing",
        "conflicting_slot",
        "mixed_observation",
        "set_scores",
        "roll_back",
    ],
)
def test_refuse_unverified_trios(problem):
    data = source()
    rows, doc, hist, events = data
    o = rows[0]
    k = capture.exp.forecasts.offer_key(o)
    f = doc["forecasts"].pop(k)
    h = hist.pop(capture.exp.research.key(o))
    event = events[0]
    if problem in ("retired", "void", "walkover", "cancelled"):
        event[problem] = True
    if problem == "postponed":
        event.update(status="postponed")
    if problem == "format":
        f.update(context_used={"best_of": 5})
    if problem == "later_format":
        event.update(format_known_at=OBS)
    if problem == "no_sides":
        o["sides"].pop("under")
    if problem == "unpriced":
        o["sides"]["under"]["multiplier"] = None
    if problem == "moved":
        f["line"] = 1.5
    if problem == "cross_book":
        o["platform"] = "prizepicks"
    if problem == "different_tour":
        o["tour"] = "wta"
    if problem == "later_stat":
        h["checked_at"] = START
    if problem == "live":
        o["live_event"] = True
    if problem == "late":
        f["made_at"] = START
    if problem == "earlier":
        f["made_at"] = "2026-12-15T06:59:59Z"
        o["source_updated_at"] = f["made_at"]
    if problem == "single":
        o["sides"]["under"]["offered"] = False
    if problem == "wrong_event":
        o["event_id"] = "tennis:underdog:473"
    if problem == "ambiguous":
        events.append(dict(event, event_id=event["event_id"] + "1"))
    if problem == "same_player":
        f["identity"]["player_id"] = events[0]["participants"][1]["id"]
    if problem == "alias":
        o["opponent"] = "Test"
    if problem == "source_start":
        event["start"] = "2026-12-15T10:01:00Z"
    if problem == "withdrawn":
        h["draw_withdrawn"] = True
    if problem == "mixed_start":
        o["start"] = "2026-12-15T10:10:00Z"
    if problem == "nonstandard":
        o["variant"] = "promo"
    if problem == "same_id":
        f["id"] = next(iter(doc["forecasts"].values()))["id"]
    if problem == "fractional":
        o["line"] = f["line"] = 0.25
    if problem == "hold":
        f["sample"] = 4
    if problem == "promotional":
        o["boost"] = True
    if problem == "short":
        event["short_sets"] = True
    if problem == "second_set":
        f["history_scope"] = "set2"
    if problem == "before_registration":
        f["made_at"] = o["source_updated_at"] = "2026-12-15T06:56:00Z"
    if problem == "source_updated":
        o["source_updated_at"] = START
    if problem == "wrong_market":
        o["label"] = "Games Played"
    if problem == "conflicting_slot":
        o["ud_ids"][0] = rows[1]["ud_ids"][0]
    if problem == "mixed_observation":
        o["observed_at"] = "2026-12-15T07:01:01Z"
    if problem == "set_scores":
        event["set_scores"] = [[6, 2]]
    if problem == "roll_back":
        o["observed_at"] = "2026-12-15T06:55:00Z"
    o.pop("revision")
    offers.finish(o)
    f["offer_revision"] = o["revision"]
    doc["forecasts"][capture.exp.forecasts.offer_key(o)] = f
    hist[capture.exp.research.key(o)] = h
    if problem == "duplicate":
        rows.append(o)
    if problem == "missing":
        rows.pop()
    assert collect(data) == []


def install(tmp_path, monkeypatch):
    board, doc, hist, events = source()
    tmp_path.joinpath("current-matches.json").write_text(json.dumps(events))
    monkeypatch.setattr(capture.exp.boards, "root", lambda sport: tmp_path)
    snap = {"offers": board, "sources": {"underdog": {"ok": True, "checked_at": OBS}}}
    monkeypatch.setattr(capture.exp.boards, "board", lambda req: (200, snap))
    monkeypatch.setattr(capture.exp.research, "saved", lambda sport: {"players": hist})
    capture.terms.save(
        tmp_path,
        {"observed": OBS, "lines": {capture.terms.key(o): {"over": ISSUE, "under": ISSUE} for o in board}},
    )
    with closing(capture.exp.forecasts.connect("tennis")) as source_db, source_db:
        for key, f in doc["forecasts"].items():
            raw = dict(f, inputs=[1])
            ident = f["identity"]
            source_db.execute(
                "INSERT INTO forecasts VALUES (?,?,?,?,?,?)",
                (f["id"], key, ident["competition"], ident["event_id"], START, json.dumps(raw)),
            )
    with closing(sqlite3.connect(tmp_path / op.FILE)) as con:
        op._schema(con)
    return doc


def test_private_default_rollback_and_atomic_seals(tmp_path, monkeypatch):
    doc = install(tmp_path, monkeypatch)
    run = lambda: capture.observe(tmp_path, "tennis", doc, clock=lambda: NOW, budget=3)
    monkeypatch.setenv(capture.SWITCH, "0")
    assert run() == {}
    monkeypatch.delenv(capture.SWITCH, raising=False)
    assert run()["sealed_trios"] == 1
    assert run()["prior_offer"] == 1
    with closing(op.reader(tmp_path)) as con:
        frozen = [
            op.verified(blob, receipt)["forecasts"][0]
            for blob, receipt in con.execute("SELECT body,receipt FROM pairs")
        ]
        assert len(frozen) == 3 and len({x["evidence"]["group"] for x in frozen}) == 1
        assert con.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["late", "repeat", "exception"])
def test_interruption_rolls_back_first_two_records(tmp_path, monkeypatch, mode):
    install(tmp_path, monkeypatch)
    (trio,) = collect(source())
    freeze = op._freeze
    count = 0

    def stop(con, row, clock):
        nonlocal count
        count += 1
        if count == 3:
            if mode == "exception":
                raise RuntimeError()
            return mode
        return freeze(con, row, clock)

    monkeypatch.setattr(op, "_freeze", stop)
    if mode == "exception":
        with pytest.raises(RuntimeError):
            capture._seal(tmp_path, trio, lambda: NOW, time.monotonic() + 5)
    else:
        assert capture._seal(tmp_path, trio, lambda: NOW, time.monotonic() + 5) == mode
    with closing(op.reader(tmp_path)) as con:
        assert con.execute("SELECT COUNT(*) FROM pairs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM pending").fetchone()[0] == 0


def test_protocol_binding_and_existing_worker(monkeypatch, tmp_path):
    text = (
        (Path(__file__).parents[2] / "docs" / "tennis_bo3_reconciliation_1215.md")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    assert hashlib.sha256(text).hexdigest() == model.PROTOCOL
    assert capture.version().startswith("tennis-bo3-reconciliation-1@")
    monkeypatch.setenv(capture.SWITCH, "1")
    monkeypatch.setattr(capture.exp, "observe", lambda *a, **kw: {})
    monkeypatch.setattr(capture.exp, "observe_all_courts", lambda *a, **kw: {})
    monkeypatch.setattr(capture.native, "observe", lambda *a, **kw: {})
    monkeypatch.setattr(capture, "observe", lambda *a, **kw: {"eligible_trios": 1})
    stats = {}
    expansion_feedback._opportunities(tmp_path, "tennis", {}, stats)
    assert stats == {"tennis_bo3_reconciliation": {"eligible_trios": 1}}

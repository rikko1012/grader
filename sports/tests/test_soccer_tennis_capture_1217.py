"""Independent paired forecasts. No network or member-grade writes."""

from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import json
import math

import numpy as np
import pytest

from forecast_feedback import opportunity as op
from sports import expansion_feedback, store
from sports.contracts import ContextSnapshot, Event, StatObservation
from sports.expansion import isolated_database
from sports.projection_candidates import soccer_tennis_capture_1217 as worker
from sports.projection_candidates import soccer_roles_1217 as soccer
from sports.projection_candidates import tennis_balanced_1217 as tennis
from sports.tests import test_tennis_matchup_1215 as singles

NOW = "2026-12-17T15:00:00Z"
ISSUE = "2026-12-17T14:30:00Z"
START = "2026-12-17T17:00:00Z"
AT = op.ts(NOW)
KNOWN = "2026-12-15T11:00:00Z"
OLD = "2026-12-14T12:00:00Z"
HARD = ("Hard", KNOWN, "source")
CLAY = ("Clay", KNOWN, "source")
PID = "soccer:player:espn:1"
TEAM = ("soccer:team:espn:11", "soccer:team:espn:12")
TARGET = "soccer:espn:eng.1:21:21"


def _row(values, court=None):
    return (op.ts(OLD), op.ts(KNOWN), court, values, op.digest(values))


def _tennis(weak=False):
    a = {str(i): _row((51, 30, 45, 34), CLAY) for i in range(10)}
    a["only"] = _row((41, 39, 55, 30), HARD)
    b = {"rival": _row((55, 20, 41, 48) if weak else (35, 40, 59, 20), HARD)}
    return [{"service": a}, {"service": b}]


def _fit(pair, court=HARD):
    return tennis.distribution(pair, ("a", "b"), "today", court, ISSUE)


def _mean(sim, player, name):
    return math.fsum(i * p for i, p in enumerate(sim["margins"][player, "full_game", name]))


def test_opposition_and_surface_soft_weighting_preserve_other_matches():
    baseline = _fit(_tennis())
    assert baseline["evidence"]["used_matches"] == [11, 1]
    assert baseline["evidence"]["court_matches"] == [1, 1]
    assert baseline["evidence"]["effective_matches"] <= 2
    assert _mean(baseline, "a", "games_won") < _mean(_fit(_tennis(True)), "a", "games_won")
    assert _mean(baseline, "a", "games_won") < _mean(_fit(_tennis(), CLAY), "a", "games_won")
    assert _fit(_tennis(), None)["evidence"]["court_matches"] == [0, 0]
    assert _fit(_tennis(), ("Clay", NOW, "future"))["missing"] == "unavailable_history"
    assert _fit(_tennis()) == baseline


def test_legal_endings_serve_changes_and_true_break_counts():
    res = _fit(_tennis())
    for weights in res["margins"].values():
        assert min(weights) >= 0 and sum(weights) == pytest.approx(1)
    for total, parts in [("games_played", "games_won"), ("sets_played", "sets_won")]:
        assert _mean(res, "a", total) == pytest.approx(sum(_mean(res, p, parts) for p in "ab"))
    assert 2 < _mean(res, "a", "sets_played") < 3
    assert _mean(res, "a", "breakpoints_won") < _mean(res, "b", "breakpoints_won")
    # When both players always hold, the set can only finish 7–6.
    scores = tennis._set(np.array([1 - 1e-8]), np.array([1 - 1e-8]))
    assert scores[:, [6, 13], :, 0].sum() == pytest.approx(4)
    assert scores[:, :, :, 1:].sum() < 1e-10
    # 50/50 points -> 50/50 holds -> each player wins half the non-tiebreak
    # return games. A tiebreak cannot be counted as a return break.
    fit = _fit([{"service": {str(i): _row((40, 40, 40, 40)) for i in range(10)}} for _ in "ab"])
    assert _mean(fit, "a", "games_won") == pytest.approx(_mean(fit, "b", "games_won"))
    assert _mean(fit, "a", "breakpoints_won") == pytest.approx(_mean(fit, "b", "breakpoints_won"))
    assert fit["evidence"]["direct_meetings"] == fit["evidence"]["unique_matches"] == 10


def test_set_fallback_does_not_invent_service_or_reuse_shared_matches():
    pair = [{"sets": {"h": _row((6, 3))}}, {"sets": {"h": _row((6, 3))}}]
    sim = _fit(pair)
    assert sim["evidence"]["arm"] == "sets" and sim["evidence"]["unique_matches"] == 1
    f = {"stat": "breakpoints_won", "identity": {"player_id": "a", "event_id": "today"}}
    assert tennis.project(f, sim)[0]["missing"] == "missing_both_service_histories"
    pair[0]["sets"]["h"] = _row((6, 2))
    assert _fit(pair)["missing"] == "conflicting_head_to_head"
    pair[0]["sets"]["today"] = _row((6, 1))
    assert _fit(pair)["missing"] == "unavailable_history"


def _soccer():
    ident = {"competition": "eng.1", "event_id": TARGET, "player_id": PID}
    game = {
        "event_id": TARGET, "competition": "eng.1", "start": START, "status": "scheduled",
        "participants": [{"id": c} for c in TEAM], "players": [{"id": PID, "team_id": TEAM[0]}],
        "summary_checked_at": KNOWN,
    }
    o = {
        "sport": "soccer", "platform": "prizepicks", "player_id": "platform:1", "event_id": "platform:2",
        "offer_id": "11", "revision": "five", "scope": "full_game", "stat": "shots", "line": 1.0,
        "sides": {"over": {}, "under": {}}, "start": START, "variant": "standard", "observed_at": NOW,
    }
    f = {
        **{k: o[k] for k in ("sport", "platform", "offer_id", "scope", "stat", "line", "start")},
        "identity": ident, "history_scope": "regulation", "offer_revision": o["revision"], "side": "under",
        "made_at": ISSUE, "model_version": "expansion-count-predictive-v1.1", "id": "soccer-native",
        "projection": 1.1, "p_over": .2, "p_under": .6, "p_push": .2,
    }
    facts = {"identity": ident, "event": game, "scope": "regulation", "checked_at": ISSUE}
    return o, f, facts, game


def _event(eid, future=False):
    return Event(
        eid, "soccer", 2026, "unknown", TEAM[0], TEAM[1], START if future else OLD, "espn",
        status="scheduled" if future else "final", known_at=KNOWN, observed_at=KNOWN,
    )


def _records():
    for i in range(1, 7):
        key = f"soccer:espn:eng.1:{i}:{i}"
        yield _event(key)
        yield ContextSnapshot("soccer", "starter", PID, key, "source_listed", "yes" if i <= 3 else "no",
                              observed_at=KNOWN, known_at=KNOWN)
        yield StatObservation(key, "soccer", PID, "player", "regulation", "no", "shots", "count",
                              i if i <= 3 else 0, "played", "espn", str(i), True, KNOWN, KNOWN)
        if i not in (2, 5):
            # A confirmed starter can leave early; a listed substitute can play most of the match.
            yield StatObservation(key, "soccer", PID, "player", "regulation", "no", "minutes", "minutes",
                                  34 if i in (1, 4) else 80, "played", "fotmob", str(i), True, KNOWN, KNOWN)
    yield _event(TARGET, True)
    yield ContextSnapshot("soccer", "starter", PID, TARGET, "source_listed", "yes",
                          observed_at=KNOWN, known_at=KNOWN)


def _sample(records):
    o, f, facts, game = _soccer()
    matches = {v.event_id: v for v in records if isinstance(v, Event)}
    hist = [v for v in records if isinstance(v, StatObservation)]
    statuses = [v for v in records if isinstance(v, ContextSnapshot)]
    return soccer.sample(f, game, matches[TARGET], {}, hist, statuses, matches.get)


def test_actual_started_not_minutes_threshold_and_real_count_fallback():
    _, f, _, _ = _soccer()
    rows, role, proof = _sample(list(_records()))
    assert len(rows) == 6 and role == "start"
    start, triple = soccer.project(f, rows, role, proof)
    sub, _ = soccer.project(f, rows, "bench", proof)
    assert start["candidate"] > sub["candidate"] > 0
    assert start["evidence"]["measured"] == 2 and start["evidence"]["minutes"] == 114
    assert start["evidence"]["expected_minutes"] is None  # no invented minutes
    assert math.isclose(sum(triple), 1) and 0 < triple[2] < 1
    no_minutes = [r for r in _records() if getattr(r, "stat", None) != "minutes"]
    result, triple = soccer.project(f, *_sample(no_minutes))
    assert result["candidate"] > 0 and result["evidence"]["minutes"] == 0
    assert all(0 < p < 1 for p in triple)
    zero, _ = soccer.project(f, [x._replace(count=0) for x in rows], role, proof)
    assert 0 < zero["candidate"] < 1


def test_minutes_drive_expectation_and_rematches_move_rate_even_for_full_games():
    _, f, _, _ = _soccer()
    rows, _, _ = _sample(list(_records()))
    steady = [r._replace(minutes=90, role="start") for r in rows]
    low = [r._replace(minutes=30) if i < 3 else r for i, r in enumerate(steady)]
    high = [r._replace(minutes=30) if i >= 3 else r for i, r in enumerate(steady)]
    early = soccer.project(f, low)[0]
    late = soccer.project(f, high)[0]
    assert early["evidence"]["expected_minutes"] < late["evidence"]["expected_minutes"]
    assert early["candidate"] < late["candidate"]
    rematches = [r._replace(rematch=r.count == 3) for r in steady]
    assert soccer.project(f, rematches)[0]["candidate"] > soccer.project(f, steady)[0]["candidate"]
    assert soccer.project(dict(f, line=3.5), steady)[0] == soccer.project(f, steady)[0]
    forwards = [r._replace(position="F") for r in steady]
    backs = [r._replace(position="D") for r in steady]
    assert soccer.project(f, forwards)[0]["candidate"] > soccer.project(f, backs)[0]["candidate"]


def test_no_parallel_half_event_priors_for_rotation_or_missing_minutes():
    _, f, _, _ = _soccer()
    rows, _, _ = _sample(list(_records()))
    zero = [r._replace(count=0, position="D", minutes=90 if r.minutes else None) for r in rows]
    single = [r._replace(role="start", minutes=90) for r in zero]
    assert soccer.project(f, zero)[0]["candidate"] == soccer.project(f, single)[0]["candidate"]


@pytest.mark.parametrize("changes", [
    {"observed_at": NOW}, {"known_at": NOW}, {"source_updated_at": NOW},
    {"scope": "first_half"}, {"participation": "did_not_play"}, {"final": False},
    {"includes_overtime": "yes"}, {"source_ref": "wrong"}, {"participant_id": "foreign"},
])
def test_no_future_inputs_no_implicit_zero_and_no_mismatched_identity(changes):
    records = [replace(r, **changes) if (getattr(r, "stat", None) == "shots"
               and r.event_id.endswith(":1")) else r for r in _records()]
    rows, role, proof = _sample(records)
    assert len(rows) == 5
    _, f, _, _ = _soccer()
    assert soccer.project(f, rows, role, proof)[0]["missing"] == "insufficient_verified_role"


def test_unverified_or_misaligned_scope_abstains_and_valid_et_is_isolated():
    _, f, _, _ = _soccer()
    assert soccer.verified_scope(f) == "regulation"
    f["settlement_scope"] = "regulation_plus_extra_time"
    assert soccer.verified_scope(f) is None
    f.update(
        scope_rule={"extra_time": "possible", "version": soccer.scope.VERSION, "p_extra_time": .25},
        extra_time={"p": .25, "share_of_regulation_rate": 0,
                    "settlement_rule": "expansion_scope.PLATFORM_RULES:prizepicks"},
        settle_scopes=["full_game", "regulation"],
    )
    assert soccer.verified_scope(f) == "native_zero_share"
    assert worker._version("soccer", "native_zero_share") != worker._version("soccer", "regulation")
    f["extra_time"]["share_of_regulation_rate"] = .33
    assert soccer.verified_scope(f) is None


def _install(tmp_path, monkeypatch, sport):
    monkeypatch.setenv(worker.SWITCH[sport], "1")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_PROBABILITIES", "1")
    if sport == "tennis":
        for key, value in (("NOW", NOW), ("ISSUE", ISSUE), ("START", START)):
            monkeypatch.setattr(singles, key, value)
        return singles.install(tmp_path, monkeypatch)
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    o, f, facts, game = _soccer()
    path = isolated_database(tmp_path, "eng.1")
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, list(_records())).get("quarantined")
    root = tmp_path / "soccer"
    (root / "current-matches.json").write_text(json.dumps([game]))
    board = [o, o]
    doc = {"sport": sport, "at": NOW, "forecasts": {worker.exp.forecasts.offer_key(o): f}}
    research = {worker.exp.research.key(o): facts}
    monkeypatch.setattr(worker.exp.boards, "board", lambda _: (200, {"offers": board}))
    monkeypatch.setattr(worker.exp.research, "saved", lambda _: {"players": research})
    return o, f, facts, game, root, doc


@pytest.mark.parametrize("sport,label", [("tennis", "tennis_balanced"), ("soccer", "soccer_roles")])
def test_scheduled_seals_exact_pair_once_with_no_member_mutation(tmp_path, monkeypatch, sport, label):
    o, f, facts, game, root, doc = _install(tmp_path, monkeypatch, sport)
    copy = deepcopy((o, f, facts, game, doc))
    run = worker.observe

    def drive(*a, **kw):
        return run(*a, **kw, clock=lambda: AT)

    # Freeze the scheduler boundary so the paired worker and its optional
    # precision observer both evaluate the same publication time.
    scheduled = expansion_feedback._paired_roles
    monkeypatch.setattr(expansion_feedback, "_paired_roles",
                        lambda *a, **kw: scheduled(*a, **kw, clock=lambda: AT))
    # Don't let the older trials claim these test fixtures. Execute the real
    # schedule and the new trial steps, with their normal worker budgets.
    real = expansion_feedback._opportunity_step
    monkeypatch.setattr(expansion_feedback, "_opportunity_step",
        lambda step, *args: real(step, *args) if step is expansion_feedback._paired_roles else {})
    stats = {}
    expansion_feedback._opportunities(root, sport, doc, stats)
    assert stats[label].get("forecast") == 1, stats
    assert drive(root, sport, doc)["repeat"] == 1
    assert copy == (o, f, facts, game, doc)
    assert not (root / "forecasts.db").exists()
    assert not worker.exp.history._RESEARCH_READERS
    with closing(op.reader(root)) as con:
        rows = [op.verified(*v)["forecasts"][0] for v in con.execute("SELECT body,receipt FROM pairs")]
    assert len(rows) == 1
    row = rows[0]
    assert row["ref"] == op.digest([sport, f["id"]])
    assert row["revision"] == o["revision"] and row["baseline"] == f["projection"]
    assert row["evidence"]["scope_protocol"] == worker.PROTOCOL
    assert len(op.encode(row["evidence"])) < 2048
    assert row["evidence"]["input_cutoff"] == ISSUE
    assert row["sides_offered"] == ["over", "under"]
    assert row["raw_candidate_push"] >= 0 and 0 < row["raw_candidate_over"] < 1
    assert {"units", "grade", "side"}.isdisjoint(row)
    if sport == "soccer":
        assert row["raw_candidate_push"] > 0 and row["raw_baseline_over"] == pytest.approx(.25)
    monkeypatch.setenv(worker.SWITCH[sport], "0")
    assert drive(root, sport, doc) == {}


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("change", ["expired", "one_way", "old", "revision", "participant", "promotion"])
def test_no_mismatched_quote_or_late_baseline(tmp_path, monkeypatch, sport, change):
    o, f, facts, game, root, doc = _install(tmp_path, monkeypatch, sport)
    if change == "expired":
        o["observed_at"] = ISSUE
    elif change == "one_way":
        o["sides"]["under"]["offered"] = False
    elif change == "old":
        f["made_at"] = OLD
    elif change == "revision":
        f["offer_revision"] = "unissued"
    elif change == "participant":
        f["identity"] = dict(f["identity"], player_id="wrong")
    elif change == "promotion":
        o["promotional"] = True
    stats = worker.observe(root, sport, doc, clock=lambda: AT)
    assert stats["eligible"] == 0 and not (root / op.FILE).exists()

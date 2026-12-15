"""Private pregame trials. Fixtures are synthetic, external I/O disabled."""

import hashlib
import json
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from forecast_feedback import opportunity as op
from sports import expansion_feedback, store
from sports import tennis_matchup as capture
from sports.contracts import Event, SourceId, StatObservation
from sports.expansion import isolated_database
from sports.projection_candidates import tennis_matchup as model

NOW = "2026-12-15T06:00:00Z"
AT = op.ts(NOW)
START = "2026-12-15T10:00:00Z"
ISSUE = "2026-12-15T05:30:00Z"
OLD = "2026-12-14T09:30:00Z"
SEEN = "2026-12-14T12:00:00Z"
KNOWN = "2026-12-15T05:15:00Z"
FUTURE = "2026-12-15T05:31:00Z"
HARD = ("Hard", SEEN, "source")
CLAY = ("Clay", SEEN, "source")
PP = "prizepicks"


def baseline(**changes):
    fields = {
        "scope": "full_game",
        "stat": "games_won",
        "line": 12.5,
        "distribution": "finite-score-dirichlet",
        "sample": 6,
        "p_under": 139 / 147,
        "p_over": 8 / 147,
        "p_push": 0,
        "projection": 82 / 7,
        "context_used": {"best_of": 3},
        "identity": {"event_id": "e", "player_id": "A"},
    }
    return dict(fields, **changes)


def test_registration_calendar_and_exact_control_failure():
    path = Path(op.__file__).resolve().parents[1] / "gradecore" / "tennis_matchup_1215.json"
    text = path.read_text(encoding="utf8")
    assert json.loads(text)["registered"] == model.REGISTERED
    assert hashlib.sha256(text.encode()).hexdigest() == model.PROTOCOL
    assert capture.version("sets") != capture.version("service")
    assert sum(map(len, capture._weeks().values())) == 290
    # Recover the old histogram algebraically, without replaying either candidate.
    assert model._baseline_counts(baseline()) == [0, 6, 0]
    assert baseline()["projection"] * 7 - 10 == 6 * 12
    assert model._baseline_counts(baseline(p_under=0.8)) is None
    assert model._baseline_counts(baseline(distribution="finite-score-population-shrink")) is None
    assert model._baseline_counts(baseline(context_used={"best_of": 5})) is None
    assert model._baseline_counts(baseline(line=12, p_under=12 / 147, p_push=127 / 147)) == [0, 0, 6]


def test_court_evidence_is_dated_and_precise():
    m = {
        "name": "Blumenau",
        "start": START,
        "competition": "atp_challenger",
        "event_id": "atp:365scores:atp_challenger:9183:123",
    }
    proof = capture.court(m, AT)
    assert proof[0] == "Clay" and len(proof[2]) == 64
    assert capture.court(m, op.ts(proof[1]) - 0.1) is None
    assert capture.court(dict(m, name="Blumenau II"), AT) is None
    assert capture.court(dict(m, start="2026-12-24T03:00:00Z"), AT) is None
    assert capture.court(dict(m, surface="Hard", surface_known_at=SEEN, surface_source="tour"), AT) is None
    bogota = dict(m, name="Bogota", start="2026-12-03T02:00:00Z")
    assert capture.court(bogota, AT) is None
    assert capture.court(dict(bogota, event_id="atp:365scores:atp_challenger:6914:123"), AT)[0] == "Clay"
    limoges = {
        "name": "Limoges Challenger",
        "start": START,
        "competition": "wta125",
        "event_id": "wta:365scores:wta125:6192:1",
    }
    assert capture.court(limoges, AT)[0] == "Hard"


def test_exact_set_paths_and_service_rules():
    games, mass, _ = model._sets([(6, 2), (2, 6)])
    assert games.shape == (1470, 3, 2)
    assert mass.sum() == pytest.approx(1)
    assert mass[(games[:, 0] == (6, 2)).all(axis=1)].sum() == pytest.approx(1.5 / 9)
    repeat = ((games[:, :2] == (6, 2)).all(axis=2)).all(axis=1)
    assert mass[repeat].sum() == pytest.approx((1.5 / 9) * (2.5 / 10))
    assert model._hold(0.5) == pytest.approx(0.5)
    assert model._hold(0.64) > 0.64
    assert model._tiebreak(0.67, 0.67) == pytest.approx(0.5)
    assert model._tiebreak(0.78, 0.56) + model._tiebreak(0.56, 0.78) == pytest.approx(1)
    # Independent recursion for the actual 1-2-2 service order.
    from functools import lru_cache

    @lru_cache(None)
    def point(a, b):
        if max(a, b) >= 7 and abs(a - b) >= 2:
            return int(a > b)
        if a == b == 6:
            return 0.78 * 0.44 / (0.78 * 0.44 + 0.22 * 0.56)
        success = 0.78 if ((a + b + 1) // 2) % 2 == 0 else 0.44
        return success * point(a + 1, b) + (1 - success) * point(a, b + 1)

    assert model._tiebreak(0.78, 0.56) == pytest.approx(point(0, 0))
    for sample in [games, model._service([(36, 22, 45, 15)], seed=4)[0]]:
        played = sample.sum(axis=2) > 0
        assert played[:, :2].all()
        assert set(map(tuple, sample[played])) <= set(model.SCORES)
        wins = (sample > sample[:, :, ::-1]).sum(axis=1)
        assert (wins.max(axis=1) == 2).all()
        assert np.array_equal(played[:, 2], (sample[:, :2, 0] > sample[:, :2, 1]).sum(axis=1) == 1)


def entry(values, surface=None):
    return (op.ts(OLD), op.ts(SEEN), surface, values, "digest")


def fit(arm, a, b, surface=None):
    return model.distribution(arm, [a, b], ("A", "B"), "e", surface, ISSUE)


@pytest.mark.parametrize(
    "arm,weak,strong",
    [
        ("sets", (6, 0), (0, 6)),
        ("service", (45, 15, 32, 28), (27, 33, 32, 28)),
    ],
)
def test_actual_opponent_effect_masks_absent_support_and_shared_draws(arm, weak, strong):
    own = {"a": entry(weak, CLAY)}
    x = {"b": entry(weak, CLAY), "c": entry(strong, HARD)}
    full = fit(arm, own, x)
    assert full == fit(arm, own, x)
    clay = fit(arm, own, x, CLAY)
    assert clay["evidence"]["used_matches"] == [1, 1] and clay["evidence"]["conditions"] == "same_surface"
    assert fit(arm, own, x, HARD)["margins"] == full["margins"]
    for player in ("A", "B"):
        for k in ("games_played", "sets_played", "tie_breakers_played"):
            assert full["margins"][player, "full_game", k] == full["margins"]["A", "full_game", k]
    assert (
        model.project(baseline(stat="sets_won"), clay)[0]["candidate"]
        > (model.project(baseline(stat="sets_won"), full)[0]["candidate"])
    )
    y = {"b": entry(strong, CLAY), "c": entry(strong, HARD)}
    assert (
        model.project(baseline(scope="set1"), fit(arm, own, y))[0]["candidate"]
        < (model.project(baseline(scope="set1"), full)[0]["candidate"])
    )
    out, probs = model.project(baseline(line=12), full)
    assert sum(probs) == pytest.approx(1) and probs[2] > 0
    assert out["candidate"] == model.project(baseline(line=2.5), full)[0]["candidate"]
    assert model.project(baseline(scope="set2"), full)[0]["missing"] == "wrong_event_player_or_scope"
    assert fit(arm, own, {})["missing"] == "missing_" + arm + "_history"
    assert fit(arm, own, own)["evidence"]["unique_matches"] == 1
    assert fit(arm, own, {"a": entry(strong, CLAY)})["missing"] == "conflicting_head_to_head"
    with pytest.raises(ValueError):
        fit(arm, {"e": entry(strong)}, own)


@pytest.mark.parametrize("values", [(7, 11), (6, 11), (6, 12), (0, 5), (True, 6), (6.5, 9)])
def test_impossible_set_counts(values):
    assert model.counts("sets", values, False) is None


def test_point_reconciliation():
    assert model.counts("service", (60, 38, 45, 14, 52), False) == (38, 22, 31, 14)
    assert model.counts("service", (45, 31, 60, 22, 53), True) == (38, 22, 31, 14)
    for bad in [(60, 38, 45, 14, 55), (60, 61, 45, 14, 75), (50, 20, 0, 0, 20), (60, 40, 3, 4, 44)]:
        assert model.counts("service", bad, False) is None


def example(comp="atp_challenger"):
    league, src = capture._source(comp)
    prefix = f"{league}:{src}:{comp}:9183:"
    people = [
        {"id": f"{league}:player:{src}:{i}", "name": name} for i, name in ((1, "Ada One"), (2, "Bea Two"))
    ]
    game = {
        "competition": comp,
        "event_id": prefix + "9",
        "participants": people,
        "start": START,
        "status": "scheduled",
        "name": "Blumenau",
        "major": False,
    }
    o = {
        "sport": "tennis",
        "platform": PP,
        "player_id": "tennis:prizepicks:1",
        "event_id": "tennis:prizepicks:2",
        "player": "Ada One",
        "opponent": "Bea Two",
        "tour": None,
        "offer_id": "1111",
        "revision": "7",
        "scope": "full_game",
        "stat": "games_won",
        "line": 12.5,
        "sides": {"over": {}, "under": {}},
        "start": START,
        "variant": "standard",
        "observed_at": NOW,
    }
    ident = {"competition": comp, "event_id": game["event_id"], "player_id": people[0]["id"]}
    f = baseline(
        sport="tennis",
        offer_id=o["offer_id"],
        offer_revision=o["revision"],
        id="native",
        identity=ident,
        history_scope="full_game",
        platform=PP,
        start=START,
        made_at=ISSUE,
        side="under",
        model_version="expansion-count-predictive-v1.1",
    )
    facts = {
        "identity": ident,
        "scope": "full_game",
        "checked_at": ISSUE,
        "event": {k: game[k] for k in ("event_id", "start", "status")},
    }
    return o, f, facts, game


def records(game):
    league, src = capture._source(game["competition"])
    prefix = game["event_id"].rsplit(":", 1)[0] + ":"
    for eid, start, status, known in (
        ("9", START, "scheduled", KNOWN),
        ("1", OLD, "final", SEEN),
        ("2", OLD, "final", SEEN),
    ):
        yield Event(
            prefix + eid,
            league,
            2026,
            "unknown",
            None,
            None,
            start,
            src,
            status=status,
            source_ids=(SourceId(src, eid),),
            observed_at=known,
            known_at=known,
        )
    for eid, person in zip(("1", "2"), game["participants"]):
        for arm, (scope, names) in model.FIELDS.items():
            if arm == "service" and src != "365scores":
                continue
            values = (6, 9) if arm == "sets" else (66, 42, 59, 21, 63)
            for stat, value in zip(names, values):
                yield StatObservation(
                    prefix + eid,
                    league,
                    person["id"],
                    "player",
                    scope,
                    "no",
                    stat,
                    "count",
                    value,
                    "played",
                    src,
                    eid,
                    True,
                    SEEN,
                    SEEN,
                )


def install(tmp_path, monkeypatch, comp="atp_challenger", transform=lambda r: r):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_TENNIS_MATCHUP", "1")
    o, f, facts, game = example(comp)
    file = isolated_database(tmp_path, comp)
    with closing(store.connect(file)) as db:
        result = store.put_many(db, [transform(r) for r in records(game)])
        assert not result.get("invalid")
    root = tmp_path / "tennis"
    (root / "current-matches.json").write_text(json.dumps([game]))
    board = [o]
    doc = {"sport": "tennis", "at": NOW, "forecasts": {capture.exp.forecasts.offer_key(o): f}}
    research = {capture.exp.research.key(o): facts}
    monkeypatch.setattr(capture.exp.boards, "board", lambda _: (200, {"offers": board}))
    monkeypatch.setattr(capture.exp.research, "saved", lambda _: {"players": research})
    return o, f, facts, game, root, doc


@pytest.mark.parametrize("comp", ["atp_challenger", "wta125", "atp", "wta"])
def test_native_worker_seals_isolated_versions_and_does_not_mutate(comp, tmp_path, monkeypatch):
    o, f, facts, game, root, doc = install(tmp_path, monkeypatch, comp)
    before = deepcopy((o, f, facts, game, doc))
    worker = capture.observe
    monkeypatch.setattr(capture, "observe", lambda *a, **kw: worker(*a, **kw, clock=lambda: AT, budget=10))
    monkeypatch.setattr(capture.exp, "observe", lambda *_a, **_k: {})
    monkeypatch.setattr(capture.exp, "observe_all_courts", lambda *_a, **_k: {})
    stats = {}
    expansion_feedback._opportunities(root, "tennis", doc, stats)
    expected = 2 if comp in capture.LOWER else 1
    assert stats["tennis_matchup"].get("forecast") == expected, stats
    assert capture.observe(root, "tennis", doc)["repeat"] == expected
    assert not capture.exp.history._RESEARCH_READERS
    with closing(op.reader(root)) as con:
        contents = [op.verified(*r)["forecasts"][0] for r in con.execute("SELECT body,receipt FROM pairs")]
    assert len(contents) == expected and len({r["candidate_version"] for r in contents}) == expected
    for row in contents:
        assert 0 < row["raw_candidate_over"] < 1 and row["raw_candidate_push"] == 0
        assert row["evidence"]["scope_protocol"] == model.PROTOCOL
        assert row["evidence"]["baseline_observed_over_under_push"] == [0, 6, 0]
        assert row["evidence"]["input_cutoff"] == ISSUE
        assert row["ref"] == op.digest(["tennis", f["id"]]) and row["locator"] == f["id"]
        assert not {"units", "grade", "side"} & set(row)
    assert before == (o, f, facts, game, doc) and not (root / "forecasts.db").exists()
    monkeypatch.setenv("SCOUT_TENNIS_MATCHUP", "0")
    assert capture.observe(root, "tennis", doc) == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"known_at": FUTURE},
        {"observed_at": FUTURE},
        {"source_ref": "wrong"},
        {"scope": "set1"},
        {"unit": "percent"},
        {"participation": "unknown"},
        {"final": False},
    ],
)
def test_bad_counts_do_not_change_other_arm(tmp_path, monkeypatch, changes):
    def transform(r):
        if isinstance(r, StatObservation) and r.stat == "return_points" and r.source_ref == "2":
            return replace(r, **changes)
        return r

    *_, root, doc = install(tmp_path, monkeypatch, transform=transform)
    stats = capture.observe(root, "tennis", doc, clock=lambda: AT, budget=10)
    assert stats.get("forecast") == stats.get("missing:missing_service_history") == 1, stats


def test_identity_scope_registration_and_deadlines(tmp_path, monkeypatch):
    o, f, facts, game, root, doc = install(tmp_path, monkeypatch)

    def run():
        return capture.observe(root, "tennis", doc, clock=lambda: AT, budget=5)

    for obj, changes in [
        (o, {"observed_at": op.iso(AT + 1)}),
        (o, {"observed_at": op.iso(AT - 300)}),
        (o, {"opponent": "Wrong Rival"}),
        (o, {"source_updated_at": START}),
        (o, {"revision": "other"}),
        (o, {"line": 9.5}),
        (o, {"sides": {"over": {}}}),
        (o, {"promotional": True}),
        (o, {"variant": "demon"}),
        (facts, {"schedule_history": [1]}),
        (facts, {"checked_at": START}),
        (facts, {"scope": "set2"}),
        (facts, {"event": dict(facts["event"], start=NOW)}),
        (f, {"history_scope": "set1"}),
    ]:
        old = obj.copy()
        obj.update(changes)
        assert not run().get("eligible")
        obj.clear()
        obj.update(old)
    for change in [
        {"start": NOW},
        {"status": "final"},
        {"is_double": True},
        {"name": "Next-Gen Finals"},
        {"major": True},
        {"known_at": START},
        {"set_scores": {"A": [6]}},
        {"best_of": 5},
        {"format_known_at": FUTURE},
    ]:
        (root / "current-matches.json").write_text(json.dumps([dict(game, **change)]))
        assert not run().get("eligible")
    (root / "current-matches.json").write_text(json.dumps([game, dict(game, event_id=game["event_id"] + "1")]))
    assert not run().get("eligible")
    assert capture.observe(root, "tennis", doc, clock=lambda: op.ts(model.REGISTERED) - 1) == {}
    assert not (root / op.FILE).exists()


@pytest.mark.parametrize("change", [{"status": "cancelled"}, {"status": "in_progress"}, {"start_utc": NOW}])
def test_newest_schedule_wins_over_stale_publication(tmp_path, monkeypatch, change):
    _, _, _, game, root, doc = install(tmp_path, monkeypatch)
    old = next(records(game))
    with closing(store.connect(root / game["competition"] / "canonical.db")) as db:
        result = store.put_many(db, [replace(old, **change, observed_at=FUTURE, known_at=FUTURE)])
        assert result["revision"] == 1
    stats = capture.observe(root, "tennis", doc, clock=lambda: AT, budget=10)
    assert stats.get("changed_fixture") == 2 and not (root / op.FILE).exists()


def test_final_commit_rechecks_quote_expiry(tmp_path, monkeypatch):
    *_, root, doc = install(tmp_path, monkeypatch)
    times = iter([AT])
    stats = capture.observe(root, "tennis", doc, clock=lambda: next(times, AT + 300), budget=10)
    assert not stats.get("forecast")
    with closing(op.reader(root)) as con:
        assert con.execute("SELECT COUNT(*) FROM pairs").fetchone()[0] == 0


def test_stale_publication_or_early_quote_cannot_seed_trial(tmp_path, monkeypatch):
    o, _, facts, _, root, doc = install(tmp_path, monkeypatch)
    assert capture.observe(root, "tennis", dict(doc, at=op.iso(AT - 301)), clock=lambda: AT) == {}
    now = op.ts(model.REGISTERED) + 2
    facts["checked_at"] = doc["at"] = op.iso(now)
    o["observed_at"] = op.iso(now - 3)
    assert not capture.observe(root, "tennis", doc, clock=lambda: now).get("eligible")
    assert not (root / op.FILE).exists()


def test_private_native_review_closes_both_trials(tmp_path, monkeypatch):
    import sqlite3

    _, f, _, _, root, doc = install(tmp_path, monkeypatch)
    assert capture.observe(root, "tennis", doc, clock=lambda: AT, budget=10)["forecast"] == 2
    after = op.ts(START) + 3600
    review = {
        "forecast_id": f["id"],
        "known_at": op.iso(after),
        "result_ids": ["final"],
        "participation": ["played"],
        "actual": 14.0,
    }
    with closing(sqlite3.connect(root / "forecasts.db")) as db, db:
        db.executescript(
            "CREATE TABLE forecasts(id TEXT PRIMARY KEY,payload); CREATE TABLE reviews(forecast_id,payload);"
        )
        db.execute("INSERT INTO forecasts VALUES(?,?)", (f["id"], json.dumps(f)))
        db.execute("INSERT INTO reviews VALUES(?,?)", (f["id"], json.dumps(review)))
    capture.exp.observe(root, "tennis", {}, clock=lambda: after + 1)
    with closing(op.reader(root)) as con:
        assert (
            con.execute("SELECT COUNT(*) FROM results WHERE status='played' AND actual=14").fetchone()[0] == 1
        )
        assert con.execute("SELECT COUNT(*) FROM pairs JOIN results USING(ref)").fetchone()[0] == 2


def test_original_control_diagnostic_does_not_cherry_pick_later_reviews():
    from sports.research.tennis_matchup_1215 import controls

    row = baseline(
        grade="A+",
        side="under",
        event_id="match",
        player_id="player",
        platform=PP,
        pos=1,
        made_at=ISSUE,
        start=START,
        identity_ok=True,
        history_scope="full_game",
        best_of=3,
        reviewed=True,
        review_id="r",
        outcome="over",
        actual=14,
        known_at=op.iso(op.ts(START) + 900),
        p_side=139 / 147,
    )
    assert controls([row, dict(row, pos=2)])["A+_no_observed_opposite"]["decisions"] == 1
    assert controls([dict(row, reviewed=False), dict(row, pos=2)]) == {}

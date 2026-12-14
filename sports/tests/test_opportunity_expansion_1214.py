"""Native identity, offer/clock, leakage, opportunity, settlement, isolation."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

from forecast_feedback import opportunity as op
from sports import opportunity_expansion as exp, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.projection_candidates import opportunity_soccer as pitch, opportunity_tennis as court

NOW = "2026-12-14T16:30:00Z"
AT = op.ts(NOW)
START = "2026-12-14T18:00:00Z"
KNOWN = "2026-12-13T10:00:00Z"
LATER = "2026-12-14T21:00:00Z"


def example(sport):
    tennis = sport == "tennis"
    comp, league = ("atp", "atp") if tennis else ("eng.1", "soccer")
    event = league + ":espn:" + comp + ":target"
    identity = dict(competition=comp, event_id=event, player_id="P")
    o = dict(sport=sport, offer_id="native", event_id="app_game", player_id="app_player",
             revision="revision", scope="full_game", line=3.5, sides=dict(over={}, under={}), platform="prizepicks",
             variant="standard", stat="aces" if tennis else "shots", start=START, observed_at=NOW)
    f = {k: o[k] for k in ("sport", "stat", "offer_id", "start", "line", "scope", "platform")}
    f.update(identity=identity, id="original", made_at=NOW, model_version="production",
             projection=4.3, offer_revision="revision", side="over", history_scope="full_game" if tennis else "regulation")
    game = dict(event_id=event, competition=comp, start=START, status="scheduled",
                participants=[{"id": "P"}, {"id": "Q"}] if tennis else [{"id": "a"}, {"id": "b"}],
                players=[{"id": "P", "team_id": "a"}], major=False, surface="Hard",
                surface_known_at=KNOWN, surface_source="archive")
    return o, f, dict(identity=identity), game


def history(tennis=False, ret=43, game_counts=False):
    index, catalog = {}, {}
    for i in range(6):
        e = ("atp:espn:atp:" if tennis else "soccer:espn:eng.1:") + str(i)
        catalog[e] = dict(surface="Hard", surface_known_at=KNOWN, surface_source="archive",
                          players=[{"id": "P", "team_id": "a"}],
                          participants=[{"id": "a"}, {"id": "b" if i == 5 else "d"}])
        for p in ("P", "Q") if tennis else ("P",):
            if not tennis:
                h = dict(minutes=[90, 90, 15, 20, 80, 85][i], shots=[3, 3, 0, 1, 2, 7][i])
            elif game_counts:
                h = dict(games_played=24, games_won=11, breakpoints_won=2, tie_breakers_played=0, aces=2)
            else:
                h = dict(service_points=100, service_points_won=65, return_points=100,
                         return_points_won=ret if p == "Q" else 33, aces=7, double_faults=3)
            for stat, v in h.items():
                index.setdefault((p, stat), []).append(dict(event_id=e, date=f"2026-12-0{i+1}T11:00:00Z",
                                                            value=v, source="espn", known_at=KNOWN))
    return index, catalog


def test_soccer():
    _, f, facts, game = example("soccer")
    data, catalog = history()
    read = lambda p, s, _: data[p, s]
    def forecast(status, seen=KNOWN):
        entry = dict(facts, context_rows=[dict(label="Starting lineup", value=status, known_at=seen, source="official")])
        return pitch.project(f, entry, game, catalog, read, AT)
    start, bench, typical = forecast("Confirmed starter"), forecast("Listed substitute"), forecast("Confirmed starter", LATER)
    assert start["candidate"] > typical["candidate"] > bench["candidate"]
    assert start["evidence"]["rate90"] == bench["evidence"]["rate90"]
    assert start["evidence"]["opponent_matches"] == 1
    assert typical["evidence"]["lineup"] == "unconfirmed"
    assert typical["evidence"]["appearances"] == 6
    assert start["evidence"]["adjusted90"] > start["evidence"]["rate90"]
    data["P", "minutes"][1]["known_at"] = LATER
    data["P", "minutes"][2]["value"] = 112
    data["P", "shots"][3]["source"] = "other"
    assert forecast("Confirmed starter")["evidence"]["appearances"] == 3
    data["P", "shots"].append(data["P", "shots"][-1])
    assert forecast("Confirmed starter")["missing"] == "insufficient_matched_minutes"
    f["extra_time"] = {"p": .2}
    assert forecast("Confirmed starter")["missing"] == "regulation_only"


def sim(f, g, stats, catalog):
    return court.simulate(f, g, catalog, lambda p, k, _: stats.get((p, k), []), AT)


def test_point_engine_opponent_and_determinism():
    _, f, _, game = example("tennis")
    x = sim(f, game, *history(True))
    y = sim(f, game, *history(True, ret=25))
    assert court.projection(f, x) == court.projection(f, sim(f, game, *history(True)))
    assert x["rates"][0].serve_point_win < y["rates"][0].serve_point_win
    assert x["rates"][1] == y["rates"][1]
    assert court.projection(dict(f, stat="games_won"), x)["candidate"] < court.projection(dict(f, stat="games_won"), y)["candidate"]
    assert court.projection(dict(f, stat="games_won", scope="set1"), x)["candidate"] < 7
    for key in ("aces", "double_faults", "games_won", "sets_played", "tie_breakers_played", "breakpoints_won"):
        assert court.projection(dict(f, stat=key), x)["candidate"] > 0
    assert court.projection(dict(f, scope="set1"), x)["missing"] == "outside_match_scope"


def test_clocks_and_hold_fallback():
    _, f, _, game = example("tennis")
    facts, cat = history(True, game_counts=True)
    x = sim(f, game, facts, cat)
    assert x["level"] == "holds"
    assert court.projection(f, x)["missing"] == "no_point_exposure_aces"
    assert court.projection(dict(f, stat="sets_played"), x)["candidate"] >= 2
    for row in facts["Q", "games_won"]:
        row["known_at"] = LATER
    assert sim(f, game, facts, cat)["missing"] == "incomplete_serve_and_return_counts"
    assert sim(f, dict(game, surface_known_at=LATER), facts, cat)["missing"] == "unverified_surface"
    assert sim(f, dict(game, major=True), facts, cat)["missing"] == "unverified_singles_format"
    assert sim(f, dict(game, status="final"), facts, cat)["missing"] == "unverified_singles_format"
    assert sim(f, dict(game, participants=[{"id": "P"}]*2), facts, cat)["missing"] == "unverified_singles_pair"


def test_offer_join():
    o, f, facts, game = example("soccer")
    doc = {"forecasts": {exp.forecasts.offer_key(o): f}}
    def ok(offer):
        return exp._join("soccer", offer, doc, {exp.research.key(o): facts}, {("eng.1", game["event_id"]): game}, AT)
    assert ok(o)
    for change in (dict(sides={"over": {}}), dict(variant="demon"), dict(variant="goblin"), dict(line=3),
                   dict(start=LATER), dict(observed_at=KNOWN), dict(stat="goals"), dict(revision="new"),
                   dict(player_id="wrong")):
        assert not ok(dict(o, **change))
    facts["identity"] = dict(f["identity"], player_id="Q")
    assert not ok(o)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("new_protocol", [False, True])
def test_native_store(tmp_path, monkeypatch, sport, new_protocol):
    if new_protocol:
        import sys
        module = sys.modules[__name__]
        for key in ("NOW", "START", "LATER"):
            monkeypatch.setattr(module, key, op.iso(op.ts(getattr(module, key))+86400))
        monkeypatch.setattr(module, "AT", op.ts(NOW))
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    o, f, facts, game = example(sport)
    if new_protocol:
        f.update(p_over=.58, p_under=.42, p_push=0)
    original = deepcopy(f)
    root = tmp_path / sport
    path = isolated_database(tmp_path, game["competition"])
    data, catalog = history(sport == "tennis")
    league = "atp" if sport == "tennis" else "soccer"
    records = []
    for (p, k), inputs in data.items():
        for item in inputs:
            e = item["event_id"]
            if k in {"minutes", "service_points"} and p == "P":
                records.append(Event(e, league, 2026, "unknown", None, None, item["date"], "espn",
                                     status="final", observed_at=KNOWN, known_at=KNOWN))
            records.append(StatObservation(e, league, p, "player", f["history_scope"], "no", k, "count",
                                           item["value"], "played", "espn", k, True, KNOWN, KNOWN))
    with closing(store.connect(path)) as db:
        assert not store.put_many(db, records).get("quarantined")
    (root / "current-matches.json").write_text(json.dumps([game]))
    (path.parent / "matches.json").write_text(json.dumps(catalog))
    monkeypatch.setattr(exp.boards, "board", lambda req: (200, {"offers": [o]}))
    monkeypatch.setattr(exp.research, "saved", lambda _: {"players": {exp.research.key(o): facts}})
    doc = {"forecasts": {exp.forecasts.offer_key(o): f}, "at": NOW, "sport": sport}
    stats = exp.observe(root, sport, doc, clock=lambda: AT, budget=10)
    assert stats.get("forecast") == 1, stats
    assert exp.observe(root, sport, doc, clock=lambda: AT, budget=10)["repeat"] == 1
    with closing(op.reader(root)) as trial:
        record = op.verified(*trial.execute("SELECT body,receipt FROM pairs").fetchone())["forecasts"][0]
    assert record["baseline"] == f["projection"] and record["candidate"] > 0
    if new_protocol:
        assert record["raw_baseline_over"] == .58 and 0 < record["raw_candidate_over"] < 1
        assert record["raw_candidate_push"] == 0
        assert record["tail_method"] == ("minutes_mixture" if sport=="soccer" else "match_simulation")
        if sport == "tennis":
            assert (record["raw_candidate_over"] * court.DRAWS).is_integer()
    else:
        assert "tail_protocol" not in record
    assert f == original
    with closing(sqlite3.connect(root/"forecasts.db")) as db, db:
        db.executescript("CREATE TABLE forecasts(id TEXT PRIMARY KEY,payload); CREATE TABLE reviews(forecast_id,payload);")
        db.execute("INSERT INTO forecasts VALUES(?,?)", (f["id"], json.dumps(f)))
    for i, actual in enumerate([4, 6, None, None, 7]):
        t = op.ts(LATER) + i*3600
        key = "played" if actual is not None else ("did_not_play" if i == 2 else "played_unsettled")
        review = dict(forecast_id=f["id"], result_ids=["result"], actual=actual, known_at=op.iso(t), participation=[key])
        with closing(sqlite3.connect(root/"forecasts.db")) as db, db:
            db.execute("INSERT INTO reviews VALUES(?,?)", (f["id"], json.dumps(review)))
        exp.observe(root, sport, {}, clock=lambda: t + 1)
    with closing(op.reader(root)) as trial:
        assert [r[0] for r in trial.execute("SELECT status FROM results ORDER BY id")] == [
            "played", "played", "void", "pending", "played"]
        assert trial.execute("SELECT COUNT(*) FROM pairs").fetchone()[0] == 1
    monkeypatch.setenv("SCOUT_OPPORTUNITY_" + sport.upper(), "0")
    assert exp.observe(root, sport, doc, clock=lambda: AT) == {}


def test_all_courts_independent_counts_and_pregame_boundary():
    from hashlib import sha256
    from pathlib import Path
    protocol = Path(op.__file__).resolve().parents[1] / "gradecore" / "tennis_all_courts_1214.json"
    body = protocol.read_text(encoding="utf-8")
    assert sha256(body.encode()).hexdigest() == court.ALL_PROTOCOL
    now = op.ts(json.loads(body)["registered"])
    assert now == op.ts(court.ALL_REGISTERED)
    _, f, _, game = example("tennis")
    game.update(start=LATER)
    game.pop("surface")
    a, _ = history(tennis=True)
    b, _ = history(tennis=True, ret=20)

    def run(data, when=now, fixture=game):
        return court.simulate(f, fixture, {}, lambda p, stat, _: data.get((p, stat), []),
                              when, all_courts=True)

    assert "missing" in run(a, now-1)
    assert "missing" in run(a, op.ts(LATER))
    assert "missing" in run(a, fixture=dict(game, event_id="mixup"))
    assert "missing" in run(a, fixture=dict(game, is_double=True))
    assert "missing" in run(a, fixture=dict(game, major=True))
    assert "missing" in run(history(True, game_counts=True)[0])
    assert sim(f, game, a, {})["missing"] == "unverified_surface"
    x = run(a)
    y = run(b)
    assert x["level"] == "points"
    assert x["surface"] == "all_courts"
    assert x["rates"][0].serve_point_win < y["rates"][0].serve_point_win
    assert court.projection(f, x) == court.projection(f, run(a, fixture=dict(game, surface="Clay")))
    assert court.projection(f, x)["evidence"]["scope_protocol"] == court.ALL_PROTOCOL
    # A game reported by conflicting sources or late is never completed by
    # combining a numerator from one provider with the other's denominator.
    for bad in ({"source": "different"}, {"known_at": LATER}, {"value": 0}, {"value": None},
                {"value": 17.5}, {"event_id": f["identity"]["event_id"]}):
        corrupted = deepcopy(a)
        for el in corrupted["Q", "return_points"][:-1]:
            el.update(bad)
        assert run(corrupted)["missing"] == "incomplete_serve_and_return_counts"
    c = deepcopy(a)
    del c["P", "aces"]
    assert court.projection(f, run(c))["missing"] == "missing_observed_aces"
    assert court.projection(dict(f, scope="set1", stat="games_won"), run(c))["candidate"] > 0


def test_worker_seals_parallel_tennis_and_closes_caches(tmp_path, monkeypatch):
    from sports import expansion_feedback as worker
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_TENNIS_ALL_COURTS", "1")
    now = op.ts("2026-12-14T20:30:00Z")
    o, f, facts, game = example("tennis")
    game.update(start=LATER)
    game.pop("surface")
    o.update(start=LATER, observed_at=op.iso(now))
    f.update(start=LATER, made_at=op.iso(now), p_over=.58, p_under=.42, p_push=0)
    doc = {"forecasts": {exp.forecasts.offer_key(o): f}, "at": op.iso(now), "sport": "tennis"}
    source_copy = deepcopy(doc)
    root = tmp_path/"tennis"
    path = isolated_database(tmp_path, game["competition"])
    data, _ = history(tennis=True)
    records = []
    for (p, k), inputs in data.items():
        for item in inputs:
            e = item["event_id"]
            if k == "service_points" and p == "P":
                records.append(Event(e, "atp", 2026, "unknown", None, None, item["date"], "espn",
                                     status="final", observed_at=KNOWN, known_at=KNOWN))
            records.append(StatObservation(e, "atp", p, "player", "full_game", "no", k, "count",
                                           item["value"], "played", "espn", k, True, KNOWN, KNOWN))
    with closing(store.connect(path)) as db:
        assert not store.put_many(db, records).get("quarantined")
    (root / "current-matches.json").write_text(json.dumps([game]))
    monkeypatch.setattr(exp.boards, "board", lambda req: (200, {"offers": [o]}))
    monkeypatch.setattr(exp.research, "saved", lambda _: {"players": {exp.research.key(o): facts}})
    base, alt = exp.observe, exp.observe_all_courts
    monkeypatch.setattr(exp, "observe", lambda *a, **kw: base(*a, **dict(kw, clock=lambda: now, budget=6)))
    monkeypatch.setattr(exp, "observe_all_courts", lambda *a, **kw: alt(*a, clock=lambda: now, budget=6))
    counts = {}
    worker._opportunities(root, "tennis", doc, counts)
    assert not exp.history._EVENTS_ON[0] and not exp.history._RESEARCH_READERS
    assert not exp.history._EVENTS
    assert counts["opportunity"]["missing:unverified_surface"] == 1
    assert counts["all_courts"]["forecast"] == 1, counts
    assert doc == source_copy
    worker._opportunities(root, "tennis", doc, counts)
    assert counts["all_courts"]["repeat"] == counts["opportunity"]["repeat"] == 1
    with closing(op.reader(root)) as trial:
        rows = [op.verified(*row)["forecasts"][0] for row in trial.execute("SELECT body,receipt FROM pairs")]
    assert len(rows) == 2
    assert len({r["candidate_version"] for r in rows}) == 2
    assert {r["ref"] for r in rows} == {op.digest(["tennis", f["id"]])}
    assert {r["locator"] for r in rows} == {f["id"]}
    predicted, = [r for r in rows if r["candidate"] is not None]
    assert predicted["candidate_version"].startswith("tennis-all-courts-1@")
    assert predicted["evidence"]["surface"] == "all_courts"
    assert predicted["raw_candidate_push"] == 0
    assert 0 < predicted["raw_candidate_over"] < 1
    monkeypatch.setenv("SCOUT_TENNIS_ALL_COURTS", "0")
    assert exp.observe_all_courts(root, "tennis", doc) == {}
    assert exp.observe_all_courts(root, "soccer", doc) == {}


def test_quote_evidence_is_not_mutated_by_a_sibling_offer():
    first, f, _, game = example("tennis")
    shared = op.skip("unverified_surface")
    row = exp._row("tennis", first, f, game, exp.version("tennis"), AT, shared)
    previous = deepcopy(row)
    exp._row("tennis", dict(first, observed_at=KNOWN), f, game, exp.version("tennis"), AT, shared)
    assert row == previous and not shared["evidence"]


def test_reader_state_after_error(monkeypatch, tmp_path):
    from sports import expansion_feedback as worker

    def fail(*a, **k):
        assert exp.history._EVENTS_ON[0]
        exp.history._EVENTS["cached"] = True
        raise ValueError("invalid input")

    monkeypatch.setenv("SCOUT_FORECAST_READ_CACHE", "1")
    monkeypatch.setattr(exp, "observe", fail)
    monkeypatch.setattr(exp, "observe_all_courts", fail)
    counts = {}
    worker._opportunities(tmp_path, "tennis", {}, counts)
    assert counts == {name: {"error": "ValueError"} for name in ("opportunity", "one_side", "all_courts")}
    assert not exp.history._EVENTS_ON[0] and not exp.history._EVENTS and not exp.history._RESEARCH_READERS

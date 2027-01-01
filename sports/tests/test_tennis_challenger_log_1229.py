"""A separate, reviewed Challenger log can never resolve or grade an ITF draw."""
from contextlib import closing
from copy import deepcopy
import json

import pytest

from offer_contracts import expansion_context, tennis_challenger_log as log, tennis_player_log as tour
from sports import expansion_forecasts, expansion_history as history, expansion_ingest as ingest
from sports import expansion_research as work, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from tests.test_tennis_dynamic_links_1226 import NOW, at, offer


@pytest.fixture
def draw(monkeypatch):
    o = dict(offer("underdog"), player="Alex First", opponent="Andre Second",
             player_id="tennis:underdog:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
             tour=None, competition="ITF (M)", scope="set1", label="1st Set Games Won", line=4.5,
             match="First vs Second", offer_id="one", revision="r",
             sides={"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}})
    pid = "atp:player:365scores:10"
    monkeypatch.setitem(log._PLAYERS, o["player_id"], (o["player"], pid))
    catalog, sets, totals = {}, [], []
    for i in range(1, 9):
        eid, rival = f"atp:365scores:atp_challenger:500:{i}", f"atp:player:365scores:2{i}"
        start, known = at(-86400*i), at(-86400*i + 7200)
        left, right = ([6, 4, 6], [3, 6, 4]) if i % 2 else ([4, 6, 6], [6, 3, 2])
        catalog[eid] = dict(event_id=eid, competition=log.LEVEL, start=start, source_event_id=i,
                            status="final", name="Example City", set_scores={pid: left, rival: right},
                            participants=[dict(id=pid, name=o["player"]), dict(id=rival, name=f"Past Rival {i}")])
        g = dict(event_id=eid, date=start, known_at=known, source="365scores", value=left[0])
        sets.append(g)
        totals.append(dict(g, value=sum(left)))
    return o, catalog, sets, totals


def test_reviewed_first_sets_are_separate_from_tour_and_binding_is_fresh(draw):
    o, _, sets, _ = draw
    block = log.collect(*draw, at())
    assert not tour.athlete(o) and not tour.singles(o)
    assert [r["value"] for r in tour.games(o, block, NOW)] == [g["value"] for g in sets]
    assert tour.games(dict(o, line=1.5), block, NOW)
    for edit in (dict(competition="ITF (W)"), dict(competition="ITF"), dict(tour="wta"), dict(tour="atp"),
                 dict(competition_code="atp_challenger"), dict(platform="prizepicks"), dict(doubles=True),
                 dict(player="Alex Other"), dict(opponent="A Player / A Partner"), dict(teams=["A", "B"]),
                 dict(player_id="tennis:underdog:ffffffff-bbbb-cccc-dddd-eeeeeeeeeeee"),
                 dict(opponent="Another Opponent"), dict(event_id="tennis:underdog:12"), dict(start=at(7000)),
                 dict(team="Alex First"), dict(role="Player"), dict(scope="set2"), dict(scope="full_game"),
                 dict(label="1st Set Total Games"), dict(stat="games_played"), dict(variant="standard"),
                 dict(observed_at=at(-300)), dict(observed_at=at(1))):
        assert not tour.games(dict(o, **edit), block, NOW), edit
    assert not tour.games(o, block, NOW + 295)
    assert not tour.games(dict(o, observed_at=at(1200)), block, NOW + 1200)
    assert not tour.games(o, block, NOW - 1)
    for edit in (dict(athlete="atp:player:365scores:1"), dict(competition="atp"), dict(first_sets={}),
                 dict(games=block["games"][::-1]), dict(games=block["games"] * 3)):
        assert not tour.games(o, dict(block, **edit), NOW)
    for edit in (dict(value=0), dict(value=True), dict(value=float("nan")), dict(known_at=at(1)),
                 dict(source="espn"), dict(scope="full_game"), dict(stat="sets_won"), dict(zero_filled=True),
                 dict(competition="atp")):
        changed = deepcopy(block)
        changed["games"][0].update(edit)
        assert not tour.games(o, changed, NOW)


@pytest.mark.parametrize("edit", [dict(status="scheduled"), dict(source_status="Retired"), dict(retired=True),
                                  dict(walkover=True), dict(doubles=True), dict(competition="atp"),
                                  dict(start=at(-5)), dict(source_event_id=12), dict(known_at=at(1)),
                                  dict(set_scores={}), dict(participants=[]), dict(participants=[None]), dict(name=None)])
def test_incomplete_or_unsupported_result_leaves_healthy_matches_intact(draw, edit):
    o, catalog, sets, _ = draw
    catalog[sets[0]["event_id"]].update(edit)
    block = log.collect(*draw, at())
    assert [g["event_id"] for g in log.games(o, block, NOW)] == [g["event_id"] for g in sets[1:]]


def test_no_name_fallback_or_reconstructed_score(draw):
    o, catalog, sets, totals = draw
    for edit in (dict(name="Namesake Person"), dict(id="atp:player:365scores:999")):
        bad = deepcopy(catalog)
        bad[sets[0]["event_id"]]["participants"][0].update(edit)
        assert not log.collect(o, bad, sets, totals, at())
    assert not log.collect(o, catalog, [], totals, at())
    assert not log.collect(o, catalog, sets, [], at())
    assert not log.collect(o, catalog, sets, totals + totals[:1], at())
    for edit in (dict(scope="set1"), dict(source="espn"), dict(value=3), dict(known_at=at(1)),
                 dict(opponent="Conflicting Rival"), dict(competition="wta125")):
        assert not log.collect(o, catalog, sets, [dict(t, **edit) for t in totals], at())
    catalog.pop(sets[0]["event_id"])
    totals[1]["value"] = 7
    sets[2]["value"] = 5
    catalog[sets[3]["event_id"]]["set_scores"][log.athlete(o)] = [6, 6, 4]
    block = log.collect(*draw, at())
    assert [g["event_id"] for g in log.games(o, block, NOW)] == [g["event_id"] for g in sets[4:]]


def test_isolated_worker_and_ambiguous_slate_rollback(draw, tmp_path, monkeypatch):
    o, catalog, sets, totals = draw
    path = isolated_database(tmp_path, log.LEVEL)
    records = []
    for g, total in zip(sets, totals):
        eid, known = g["event_id"], g["known_at"]
        records.append(Event(eid, "atp", 2026, "unknown", None, None, g["date"], "365scores",
                             status="final", observed_at=known, known_at=known))
        for scope, row in (("set1", g), ("full_game", total)):
            records.append(StatObservation(eid, "atp", log.athlete(o), "player", scope, "no", "games_won",
                                           "count", row["value"], "played", "365scores", eid.split(":")[-1],
                                           True, known, known))
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, records).get("quarantined")
    history.atomic_json(path.parent / "matches.json", catalog)
    history.atomic_json(path.parent.parent / "current-matches.json", [])
    board = dict(offers=[o])
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(work.boards, "board", lambda _: (200, board))
    monkeypatch.setattr(work, "_events", lambda *a: {})
    monkeypatch.setattr(work, "_line_usual", lambda *a: None)
    monkeypatch.setattr(work, "now_utc", at)
    monkeypatch.setattr(ingest, "on", lambda: False)

    def publish(budget=20):
        summary = work.publish("tennis", budget_s=budget, results_at=at())
        return summary, work.saved("tennis")["players"][work.key(o)]

    summary, entry = publish()
    assert summary["member_athlete_logs"] == 1 and summary["member_with_games"] == 0
    assert not entry["identity"] and entry["games"] == [] and "point" not in entry
    assert expansion_forecasts.make_forecast(o, entry, at()) == (None, "identity_or_start")
    assert len(tour.games(o, entry["athlete_log"], NOW)) == 8
    base = dict(entry)
    base.pop("athlete_log")
    sibling = {"athlete_log": {"games": [{"value": 7}]}}
    limit = sum(len(json.dumps(e, separators=(",", ":"))) + 40 for e in (base, sibling))
    assert work.fit({"k": entry, "s": sibling}, {}, limit=limit) == {"k": base, "s": sibling}
    assert "athlete_log" not in publish(0)[1]
    board["offers"].append(dict(o, player="Conflicting Name", event_id="tennis:underdog:123"))
    assert "athlete_log" not in publish()[1]
    board["offers"].pop()
    monkeypatch.setattr(ingest, "on", lambda: True)
    monkeypatch.setattr(ingest, "load", lambda *a: {})
    monkeypatch.setattr(ingest, "incomplete", lambda r, code: ["365scores"] if code == log.LEVEL else [])
    assert "athlete_log" not in publish()[1]


def test_member_card_labels_the_level_and_cannot_create_a_form_grade_or_slip(draw, monkeypatch):
    import form_projection
    import grade_every as grades
    import workspace_expansion as web
    o = draw[0]
    for name in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(web, name, {})
    monkeypatch.setattr(web.time, "time", lambda: NOW)
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(form_projection, "attach", lambda *a: pytest.fail("cross-level projection"))
    for k in ("SCOUT_RESEARCH_SAMPLES_1226", "SCOUT_GRADE_EVERY", "EXPANSION_VIEW_ONLY"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    facts = dict(scope="set1", games=[], identity=None, checked_at=at(), fixture_binding=expansion_context.binding(o))
    doc = dict(sport="tennis", offers=[o], sources={"underdog": dict(ok=True, checked_at=at())},
               research={web._key(o): facts}, research_at=at())
    monkeypatch.setattr(web, "_current_document", lambda *args, **k: (doc, False))

    def build():
        status, body = web._build(None, "tennis")
        assert status == 200
        row, = json.loads(grades.build("tennis", body, now=NOW)[0])["records"]
        status, card = web.line_doc(None, "tennis", "underdog", row["offer"]["offer_id"])
        assert status == 200 and not card["forecast"]
        return row, card["history"]

    original, empty = build()
    assert not empty["series"] and "ITF" in empty["unavailable"]
    assert original["event"]["competition"] is None and original["event"]["competition_label"] == "Men's ITF singles"
    facts["athlete_log"] = log.collect(*draw, at())
    row, hist = build()
    sample = row.pop("research_sample")
    assert row == original and row["view_only"] and not row["slip_ok"] and not row.get("form_projection")
    assert hist["competition"] == sample["competition"] == log.LEVEL and hist["research_note"] == log.NOTE
    assert hist["tally"] == sample["l10"] == dict(n=8, over=4, under=4, push=0)
    assert hist["scope"] == "set1" and row["event"]["id_kind"] == "underdog"
    assert not row["history"].get("l10") and not row["scout"].get("projection")
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "0")
    assert build()[0] == original
    for competition in ("ITF (W)", "ITF", "WTA 125K City", None):
        changed = dict(o, competition=competition)
        assert not log.listed(changed)
        assert web._waiting(changed)["rec"]["event"]["competition_label"] != "Men's ITF singles"


@pytest.mark.parametrize("uid,name,opponent,game,athlete,final,start,rival,past,left,right", [
    ("25dee281-95fe-4900-84c0-4c39f47302f6", "Florent Bax", "Ryuki Matsuda", 356581,
     74554, 4921423, "08:22:27", 76290, "Thijs Boogaard", [2, 6], [6, 7]),
    ("1406482c-e677-4889-b111-336314c7a78f", "Pierre Delage", "Alexander Chang", 356580,
     56531, 4921471, "03:12:54", 73913, "Julien De Cuyper", [6, 3, 6], [1, 6, 2]),
])
def test_nonthaburi_review_binds_only_the_listed_player_and_complete_first_set(
        uid, name, opponent, game, athlete, final, start, rival, past, left, right):
    # The current Underdog draw is unrelated to the archived Dec 14 Challenger final.
    o = dict(offer("underdog"), player=name, opponent=opponent, player_id="tennis:underdog:" + uid,
             event_id=f"tennis:underdog:{game}", tour=None, competition="ITF (M)",
             scope="set1", label="1st Set Games Won", line=5.5)
    me, other = (f"atp:player:365scores:{i}" for i in (athlete, rival))
    assert log.athlete(o) == me and not tour.athlete(o) and not tour.singles(o)
    eid = f"atp:365scores:atp_challenger:7862:{final}"
    date = f"2026-12-14T{start}Z"
    match = dict(event_id=eid, source_event_id=final, competition=log.LEVEL, name="Nonthaburi",
                 start=date, status="final", set_scores={me: left, other: right},
                 participants=[dict(id=me, name=name), dict(id=other, name=past)])
    row = dict(event_id=eid, date=date, player_id=me, source="365scores", opponent=past,
               known_at="2026-12-14T20:01:14Z", scope="set1", value=left[0])
    total = dict(row, scope="full_game", value=sum(left))
    block = log.collect(o, {eid: match}, [row], [total], at())
    checked, = tour.games(o, block, NOW)
    assert (checked["event_id"], checked["opponent"], checked["value"]) == (eid, past, left[0])
    assert not log.collect(o, {eid: match}, [row], [], at())
    assert not log.collect(o, {eid: dict(match, retired=True)}, [row], [total], at())
    assert not log.collect(o, {eid: dict(match, competition="atp")}, [row], [total], at())
    for change in (dict(player="Other Player"), dict(player_id=offer("underdog")["player_id"]),
                   dict(scope="full_game"), dict(competition="ATP Challenger Nonthaburi 4"),
                   dict(competition="ITF (W)"), dict(variant="standard")):
        assert not log.athlete(dict(o, **change))
    assert not tour.games(dict(o, opponent=past), block, NOW)
    assert not tour.games(dict(o, observed_at=at(-300)), block, NOW)
    assert not tour.games(dict(o, observed_at=at(1200)), block, NOW + 1200)


def test_similar_but_conflicting_nonthaburi_names_are_unreviewed():
    o = dict(offer("underdog"), opponent="Nicholas David Ionel",
             player_id="tennis:underdog:fd869b87-cb04-45b3-b0d5-932c24723487",
             tour=None, competition="ITF (M)", scope="set1", label="1st Set Games Won")
    for name in ("M Rifqi Fitriadi", "M Rifki Fitriadi", "Florent Bax", "Pierre Delage"):
        candidate = dict(o, player=name)
        assert log.listed(candidate) and not log.athlete(candidate)

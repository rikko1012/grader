"""The existing research worker can remember a singles join, never a new fixture."""
from contextlib import closing
from copy import deepcopy
import json
import time

import pytest

from offer_contracts import expansion_context, tennis_player_log as log
from sports import expansion_forecasts, expansion_history as history, expansion_ingest as ingest
from sports import expansion_research as research, tennis_research_links as links, store
from sports.expansion import isolated_database
from sports.contracts import Event, StatObservation
from tests.test_tennis_dynamic_links_1226 import NOW, at, offer, proof


@pytest.fixture(autouse=True)
def worker_enabled(monkeypatch):
    monkeypatch.setenv("SPORTS_TOUR_LOG_LINKS", "1")


def scheduled(o, v):
    current = dict(o, start=v["listed"], opponent=v["rival"], event_id=v["event"], observed_at=v["seen"])
    event = dict(event_id=v["match"], start=v["start"], status="scheduled")
    match = dict(event, competition="wta", participants=[dict(id=v["athlete"], name=v["name"]),
                                                        dict(id=v["rival_id"], name=v["rival"])])
    identity = dict(competition="wta", player_id=v["athlete"], event_id=v["match"])
    facts = dict(fixture_binding=expansion_context.binding(current), checked_at=v["seen"],
                 identity=identity, event=event, scope="full_game")
    return current, facts, match


def finals(o):
    catalog, games = {}, []
    for v in proof(o):
        match = scheduled(o, v)[2]
        catalog[v["match"]] = dict(match, status="final", set_scores={v["athlete"]: [6, 6], v["rival_id"]: [3, 4]})
        games.append(dict(event_id=v["match"], date=v["start"], source="espn", value=12, known_at=v["known_at"]))
    return catalog, games


def registry(path, now=NOW):
    return links.Registry(path, now, time.monotonic() + 10)


def observe(path, o, v):
    current, facts, match = scheduled(o, v)
    r = registry(path, log._stamp(v["seen"]) + 5)
    r.observe({"k": current}, {"k": facts}, [match], [current])
    r.save()
    return r


@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
def test_worker_persists_two_joins_and_only_publishes_card_history(app, tmp_path, monkeypatch):
    o = offer(app)
    catalog, games = finals(o)
    board = dict(offers=[])
    root = tmp_path / "tennis"
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(research.boards, "board", lambda _: (200, board))
    monkeypatch.setattr(research, "_events", lambda *a: {})
    monkeypatch.setattr(research, "_line_usual", lambda *a: None)
    monkeypatch.setattr(ingest, "on", lambda: False)
    monkeypatch.setenv("SPORTS_TENNIS_PAGE_READ_1213", "1")
    path = isolated_database(tmp_path, "wta")
    with closing(store.connect(path)) as con:
        records = []
        for v, g in zip(proof(o), games):
            when = g["known_at"]
            records += [Event(v["match"], "wta", 2026, "unknown", None, None, v["start"], "espn",
                              status="final", observed_at=when, known_at=when),
                        StatObservation(v["match"], "wta", v["athlete"], "player", "full_game", "no", "games_won",
                                        "count", g["value"], "played", "espn", v["match"].split(":")[-1],
                                        True, when, when)]
        assert not store.put_many(con, records).get("quarantined")

    def publish(current, matches, now, budget=20):
        board["offers"] = [current]
        monkeypatch.setattr(research, "now_utc", lambda: now)
        history.atomic_json(root / "current-matches.json", matches)
        summary = research.publish("tennis", budget_s=budget, results_at=now)
        return summary, research.saved("tennis")["players"][research.key(current)]

    for n, v in enumerate(reversed(proof(o)), 1):
        old, facts, match = scheduled(o, v)
        _, entry = publish(old, [match], v["seen"])
        assert entry["identity"] == facts["identity"]
        assert "athlete_log" not in entry
        assert registry(root).count == n
        if n == 1:
            assert not registry(root).proofs(o)
            assert entry["games"] == []  # both later results are already in the database
        else:
            assert [g["event_id"] for g in entry["games"]] == [proof(o)[1]["match"]]

    history.atomic_json(path.parent / "matches.json", catalog)
    summary, entry = publish(o, [], at())
    assert summary["member_unlinked"] == 1 and summary["member_with_games"] == 0
    assert not entry["identity"] and not entry["games"] and "point" not in entry
    assert expansion_forecasts.make_forecast(o, entry, at()) == (None, "identity_or_start")
    block = entry.pop("athlete_log")
    assert block["proof"] == proof(o)
    assert len(log.games(o, block, NOW)) == 2
    # Exhausting the budget, or rolling back, cannot keep a previously earned log.
    assert publish(o, [], at(), 0)[1] == entry
    monkeypatch.setenv("SPORTS_TOUR_LOG_LINKS", "0")
    assert publish(o, [], at())[1] == entry


def test_refuse_unbound_ambiguous_partial_or_late_observations(tmp_path):
    o = offer()
    v = proof(o)[0]
    now = log._stamp(v["seen"])
    current, facts, match = scheduled(o, v)

    def rejected(f=facts, m=match, line=current, board=None, date=now):
        r = registry(tmp_path, date)
        r.observe({"k": line}, {"k": f}, [m] if isinstance(m, dict) else m, board or [line])
        assert not r.count

    for bad in (dict(fixture_binding="wrong"), dict(error="failed"), dict(scope="set1"),
                dict(draw_withdrawn=True), dict(current_draw_link={"id": "no"}), dict(ingest_ramp=["espn"]),
                dict(schedule_history={"games": []}), dict(stats_complete=False), dict(doubles=True),
                dict(identity=dict(facts["identity"], player_id=v["rival_id"])),
                dict(identity=dict(facts["identity"], competition="atp")), dict(event={})):
        rejected(f=dict(facts, **bad))
    for state in ("final", "live", "suspended", "postponed", "retired"):
        rejected(f=dict(facts, event=dict(facts["event"], status=state)), m=dict(match, status=state))
    rejected(m=[match, match])
    rejected(m=dict(match, source_status="STATUS_RETIRED"))
    rejected(m=dict(match, known_at=at(-86400-179)))
    rejected(date=now-1)
    rejected(date=now+180)  # at start
    rejected(board=[current, dict(current, player="Conflicting Name")])
    rejected(board=[current, dict(current, opponent="Conflicting Name")])
    for bad in (dict(name="Alias Last"), dict(id="atp:player:espn:1"), dict(id=v["athlete"])):
        a, b = match["participants"]
        rejected(m=dict(match, participants=[a, dict(b, **bad)]))
    for bad in (dict(variant="demon"), dict(tour="atp"), dict(competition="WTA 125K Tour"),
                dict(observed_at=at(-86400-480)), dict(start=at(-86400+7201))):
        line = dict(current, **bad)
        rejected(line=line, f=dict(facts, fixture_binding=expansion_context.binding(line)))


def test_two_observations_require_both_canonical_finals(tmp_path, monkeypatch):
    o = offer()
    for v in reversed(proof(o)):
        observe(tmp_path, o, v)
    r = registry(tmp_path)
    catalog, rows = finals(o)
    first = rows[0]["event_id"]
    match = catalog[first]

    def read(m=match, games=rows, current=o):
        monkeypatch.setattr(history, "history_games", lambda *a: games)
        return research._tennis_player_log(current, lambda _: tmp_path / "canonical.db",
                                           {"wta": {**catalog, first: m}}, None, at(), r)
    assert read()
    assert not read(games=rows[:1])
    assert not read(games=rows + rows)
    assert not read(current=dict(o, observed_at=at(-300)))
    for bad in (dict(status="retired"), dict(status="scheduled"), dict(start=at(-86401)), dict(doubles=True),
                dict(competition="atp"), dict(known_at=at(1)), dict(event_id="wta:espn:wta:505-2026:7"),
                dict(set_scores={}), dict(canceled=True), dict(source_status="STATUS_RETIRED")):
        assert not read(m=dict(match, **bad)), bad
    for bad in (dict(name="Changed Name"), dict(id="wta:player:espn:90")):
        for i in (0, 1):
            changed = deepcopy(match)
            changed["participants"][i].update(bad)
            assert not read(m=changed)
    for bad in (dict(known_at=at(1)), dict(known_at=rows[0]["date"]), dict(source="thescore"),
                dict(date=at(-86400+30)), dict(value=13)):
        assert not read(games=[dict(rows[0], **bad), rows[1]])
    for score in ([6, 6], [5, 4], [0], [False, 0]):
        changed = deepcopy(match)
        changed["set_scores"]["wta:player:espn:1"] = score
        assert not read(m=changed)


def test_conflicts_rollback_and_corrupt_or_late_cache_fail_closed(tmp_path, monkeypatch):
    o = offer()
    a, b = proof(o)
    observe(tmp_path, o, b)
    observe(tmp_path, o, a)
    r = observe(tmp_path, o, a)
    assert r.count == 2
    r = registry(tmp_path)
    assert r.proofs(o) and not r.proofs(offer("underdog"))
    assert not r.proofs(dict(o, event_id=a["event"]))
    assert not r.proofs(dict(o, tour="atp"))
    assert not registry(tmp_path, NOW + log.MAX_AGE).proofs(o)
    r.observe({}, {}, [], [o, dict(o, event_id="tennis:prizepicks:88", player="Different Person")])
    assert not r.proofs(o)
    conflicting = dict(a, athlete="wta:player:espn:99")
    observe(tmp_path, o, conflicting)
    assert not registry(tmp_path).proofs(o)
    assert not links.Registry(tmp_path, NOW, time.monotonic()-1).good
    with monkeypatch.context() as mp:
        mp.setattr(links, "_LIMIT", 50)
        assert not registry(tmp_path).good
    before = json.loads(r.path.read_text())
    before["links"][0][0] = "tennis:prizepicks:1:2"
    history.atomic_json(r.path, before)
    r = registry(tmp_path)
    assert not r.good
    r.save()
    assert json.loads(r.path.read_text()) == before


def test_write_failure_does_not_replace_old_proof(tmp_path, monkeypatch):
    o = offer()
    a, b = proof(o)
    first = observe(tmp_path, o, b)
    old = first.path.read_bytes()

    def fail(*a):
        raise OSError("disk full")

    monkeypatch.setattr(history, "atomic_json", fail)
    assert not observe(tmp_path, o, a).good
    assert first.path.read_bytes() == old and not registry(tmp_path).proofs(o)


def test_provider_conflict_is_local_to_each_app(tmp_path):
    pp, ud = offer(), offer("underdog")
    for n in (1, 0):
        for o in (pp, ud):
            observe(tmp_path, o, proof(o)[n])
    assert registry(tmp_path).proofs(pp) and registry(tmp_path).proofs(ud)
    changed = dict(pp, player_id="tennis:prizepicks:21001")
    observe(tmp_path, changed, proof(changed)[0])
    r = registry(tmp_path)
    assert not r.proofs(pp) and not r.proofs(changed) and r.proofs(ud)


def test_optional_card_cannot_evict_a_grade_input_or_schedule_history():
    entries = {"one": dict(identity=None, games=[], athlete_log={"proof": ["x"*1024]}),
               "two": dict(identity={"player_id": "p"}, games=[{"value": 5}]),
               "three": dict(schedule_history={"games": [{"value": 3}]})}
    fitted = research.fit(entries, {}, limit=512)
    assert fitted == {**entries, "one": dict(identity=None, games=[])}

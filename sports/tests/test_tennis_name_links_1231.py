"""Past results by the two full names of a tennis match, only where both names leave no doubt (C10, Dec 31). Made-up players."""
from contextlib import closing
from copy import deepcopy
import json

import pytest

from offer_contracts import expansion_context, tennis_player_log as log
from sports import expansion_forecasts, expansion_history as history, expansion_ingest as ingest
from sports import expansion_research as research, store, tennis_name_links as names
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from tests.test_tennis_dynamic_links_1226 import NOW, at, offer, proof
from sports.tests.test_tennis_research_links_1226 import finals, observe

ME, RIVAL = "wta:player:espn:11", "wta:player:espn:22"


def match(tour, n, *people, **more):
    eid = f"{tour}:espn:{tour}:505-2026:{n}"
    return {eid: dict(event_id=eid, competition=tour, start=at(-86400 * 9), status="final",
                      participants=[dict(id=f"{tour}:player:espn:{i}", name=name) for i, name in people], **more)}


def tours(o):
    wta, _ = finals(o)
    wta.update(match("wta", 900, (22, "Joanna Second"), (33, "Rival Three")))
    return {"wta": wta, "atp": match("atp", 901, (44, "Other One"), (55, "Other Two"))}


def link(o, catalogs, offers=None):
    return names.Names(catalogs, offers or [o]).link(o)


def test_both_names_have_to_be_exact_and_unique():
    o = offer()
    good = tours(o)
    found = link(o, good)
    assert found == dict(rule="name-1", provider=o["player_id"], event=o["event_id"], name=o["player"], rival=o["opponent"],
                         athlete=ME, rival_id=RIVAL) and log.named(o, found) == ME

    def edited(tour, *args, **more):
        return {**good, tour: {**good[tour], **match(tour, 950, *args, **more)}}
    doubt = [edited("wta", (77, "Alice First"), (33, "Rival Three")),         # two ids with the name
             edited("wta", (77, "Älice FIRST"), (33, "Rival Three")),         # or nearly the name
             edited("atp", (77, "Alice First"), (44, "Other One")),           # one in each tour
             edited("atp", (77, "Joanna Second"), (44, "Other One")),
             edited("wta", (11, "Alice Firsts"), (33, "Rival Three")),        # the id carries a second name
             {**good, "atp": {}}, {**good, "wta": {}}]                        # half of the schedules
    assert [link(o, c) for c in doubt] == [None] * len(doubt)
    assert link(o, edited("wta", (77, "Alice First"), (33, "Rival Three"), doubles=True)) == found
    for change in (dict(player="A. First"), dict(player="Alice Fírst"), dict(opponent="J. Second"), dict(opponent="Alice First"),
                   dict(opponent="Other One"), dict(tour="atp"), dict(competition="WTA Challenger"), dict(scope="set1"),
                   dict(player="Alice First / Joanna Second"), dict(variant="goblin")):
        assert link(dict(o, **change), good) is None, change
    # inside the app: one id, one name, both ways
    assert link(o, good, [o, dict(o, player_id="tennis:prizepicks:9")]) is None
    assert link(o, good, [o, dict(o, player="Someone Else")]) is None


def test_the_receipt_fits_one_line_only(monkeypatch):
    o = offer()
    found = link(o, tours(o))
    v = proof(o)[0]
    block = dict(athlete=ME, name_link=found, binding=expansion_context.binding(o), as_of=at(),
                 games=[dict(event_id=v["match"], date=v["start"], known_at=v["known_at"], opponent=v["rival"], value=12, source="espn")])
    assert log.games(o, block, NOW) == block["games"]
    for edit in (dict(athlete=RIVAL), dict(event="tennis:prizepicks:401"), dict(rival="Rival One"), dict(rival_id=ME),
                 dict(rival_id="atp:player:espn:22"), dict(rule="name-2"), dict(name=None), dict(extra="x")):
        assert not log.games(o, dict(block, name_link=dict(found, **edit)), NOW), edit
    assert not log.games(o, dict(block, proof=proof(o)), NOW)
    assert not log.games(o, dict(block, name_link=None), NOW)
    with monkeypatch.context() as m:
        m.setattr(log, "NAME_REFUSED", frozenset((o["player_id"],)))
        assert not log.games(o, block, NOW) and link(o, tours(o)) is None
    monkeypatch.setenv("SCOUT_TENNIS_NAME_LINKS", "0")
    assert not log.games(o, block, NOW) and link(o, tours(o)) is None


def test_the_worker_adds_results_only_and_lists_the_pair(tmp_path, monkeypatch):
    o = offer()
    root = tmp_path / "tennis"
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_TENNIS_PAGE_READ_1213", "1")
    monkeypatch.setattr(research.boards, "board", lambda _: (200, dict(offers=[o])))
    monkeypatch.setattr(research, "_events", lambda *a: {})
    monkeypatch.setattr(research, "_line_usual", lambda *a: None)
    monkeypatch.setattr(research, "now_utc", at)
    monkeypatch.setattr(ingest, "on", lambda: False)
    history.atomic_json(root / "current-matches.json", [])
    paths = {t: isolated_database(tmp_path, t) for t in ("atp", "wta")}
    for tour, path in paths.items():
        with closing(store.connect(path)) as con:
            rows = [] if tour == "atp" else [r for v, g in zip(proof(o), finals(o)[1]) for r in (
                Event(v["match"], "wta", 2026, "unknown", None, None, v["start"], "espn", status="final",
                      observed_at=g["known_at"], known_at=g["known_at"]),
                StatObservation(v["match"], "wta", ME, "player", "full_game", "no", "games_won", "count", g["value"], "played",
                                "espn", v["match"].split(":")[-1], True, g["known_at"], g["known_at"]))]
            assert not rows or not store.put_many(con, rows).get("quarantined")

    def publish(catalogs):
        for tour, path in paths.items():
            history.atomic_json(path.parent / "matches.json", catalogs[tour])
        out = research.publish("tennis", budget_s=20, results_at=at())
        return out, research.saved("tennis")["players"][research.key(o)]
    out, entry = publish(tours(o))
    block = entry.pop("athlete_log")
    assert out["name_links"] == 1 and out["name_pairs"] == [f"{o['player_id']} | Alice First | {ME}"]
    assert [g["value"] for g in log.games(o, block, NOW)] == [12, 12] and "proof" not in block
    assert not entry["identity"] and not entry["games"] and "point" not in entry
    assert expansion_forecasts.make_forecast(o, entry, at()) == (None, "identity_or_start")
    listed = json.loads((root / names.FILE).read_text())
    assert listed == [[o["player_id"], "Alice First", ME, "Joanna Second", RIVAL, at()]]
    # one earlier match the board confirmed: the same athlete stays linked, another one ends it
    index = root / "tour-id-index.json"
    observe(root, o, proof(o)[1])
    assert publish(tours(o))[0]["name_links"] == 1 and index.exists()
    assert json.loads((root / names.FILE).read_text()) == listed
    index.unlink()
    observe(root, o, dict(proof(o)[1], athlete="wta:player:espn:33"))
    out, entry = publish(tours(o))
    assert index.exists() and "athlete_log" not in entry and "name_links" not in out
    index.unlink()
    assert publish(tours(o))[0]["name_links"] == 1
    twice = deepcopy(tours(o))
    twice["atp"].update(match("atp", 950, (77, "Alice First"), (44, "Other One")))
    out, entry = publish(twice)                                   # a doubt that comes up later takes the log away
    assert "athlete_log" not in entry and "name_links" not in out

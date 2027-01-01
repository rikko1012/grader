"""An unlinked Underdog market may show independently verified first sets only."""
from copy import deepcopy
import json

import pytest

from offer_contracts import expansion_context, tennis_player_log as log
from sports import expansion_history as history, expansion_research as research
from sports.tests.test_tennis_research_links_1226 import finals, registry, scheduled
from tests.test_tennis_dynamic_links_1226 import NOW, at, offer, proof


@pytest.fixture
def set_log(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_TOUR_LOG_LINKS", "1")
    o = dict(offer("underdog"), scope="set1", label="1st Set Games Won",
             competition="WTA Singles", line=5.5, match="Alice vs Joanna", offer_id="one",
             sides={"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}, revision="r")
    for v in reversed(proof(o)):
        current, facts, match = scheduled(o, v)
        facts["scope"] = "set1"
        r = registry(tmp_path, log._stamp(v["seen"]) + 5)
        r.observe({"k": current}, {"k": facts}, [match], [current])
        r.save()
    r = registry(tmp_path)
    assert len(r.proofs(o)) == 2
    catalog, full = finals(o)
    for match in catalog.values():
        match["source_status"] = "STATUS_FINAL"
    sets = [dict(g, value=6) for g in full]
    calls = []

    def recorded(path, signature, player, stat, scope, before):
        assert player == proof(o)[0]["athlete"] and stat == "games_won"
        assert before == at() and scope in ("full_game", "set1")
        calls.append(scope)
        return full if scope == "full_game" else sets

    monkeypatch.setattr(history, "history_games", recorded)

    def read(line=o):
        return research._tennis_player_log(line, lambda _: tmp_path / "canonical.db",
                                           {"wta": catalog}, None, at(), r)

    return o, catalog, full, sets, calls, read


def test_scope_identity_score_and_deadline_all_required(set_log):
    o, _, _, _, calls, read = set_log
    block = read()
    assert calls == ["full_game", "set1"]
    assert [g["value"] for g in log.games(o, block, NOW)] == [6, 6]
    assert not log.games(o, block, NOW + 295)
    assert not log.games(dict(o, observed_at=at(1200)), block, NOW + 1200)
    for change in (dict(start=at()), dict(competition="WTA 125K City"), dict(competition="ITF City"),
                   dict(label="Games Won"), dict(scope="full_game"), dict(scope="set2"),
                   dict(stat="games_played"), dict(variant="demon"), dict(player="Namesake Player"),
                   dict(platform="prizepicks"), dict(tour="atp"), dict(observed_at=at(-300))):
        assert not read(dict(o, **change)), change
    for change in (dict(opponent="New Opponent"), dict(start=at(7000)), dict(label="1st Set Total Games")):
        assert not log.games(dict(o, **change), block, NOW)
    assert not log.games(o, dict(block, first_sets={}), NOW)
    assert not log.games(o, dict(block, proof=block["proof"][:1]), NOW)
    assert not log.games(o, dict(block, games=block["games"] * 11), NOW)
    for bad in (12, 5, False, float("nan")):
        changed = deepcopy(block)
        changed["games"][0]["value"] = bad
        assert not log.games(o, changed, NOW)
    for change in (dict(scope="full_game"), dict(stat="games_played"), dict(player_id="wta:player:espn:12"),
                   dict(zero_filled=True)):
        changed = deepcopy(block)
        changed["games"][0].update(change)
        assert not log.games(o, changed, NOW)
    swapped = dict(o, scope="full_game", label="Games Won")
    assert not log.games(swapped, dict(block, binding=expansion_context.binding(swapped)), NOW)
    damaged = deepcopy(block)
    damaged["first_sets"][block["games"][0]["event_id"]][1][0] = 4
    assert not log.games(o, damaged, NOW)


@pytest.mark.parametrize("change", [dict(retired=True), dict(walkover=True), dict(status="canceled"),
                                    dict(withdrawn=True), dict(source_status="STATUS_RETIRED"),
                                    dict(source_status=None), dict(known_at=at(1)), dict(is_double=True)])
def test_abnormal_or_unconfirmed_final_cannot_prove_the_athlete(set_log, change):
    _, catalog, full, _, _, read = set_log
    catalog[full[0]["event_id"]].update(change)
    assert not read()


def test_total_without_independent_first_set_or_disagreement_is_not_a_set(set_log):
    _, _, full, sets, _, read = set_log
    original = deepcopy(sets)
    sets.clear()
    assert not read()
    sets.extend(dict(g, value=5) for g in original)
    assert not read()
    sets[:] = [dict(g, source="thescore") for g in original]
    assert not read()
    sets[:] = original
    full[0]["value"] = 11
    assert not read()


def test_card_and_response_windows_only_no_forecast_join_or_grade(set_log, monkeypatch):
    import grade_every as grades
    import workspace_expansion as web
    o, _, _, _, _, read = set_log
    block = read()
    for name in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(web, name, {})
    monkeypatch.setattr(web.time, "time", lambda: NOW)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    facts = dict(scope="set1", games=[], identity=None, checked_at=at(),
                 fixture_binding=expansion_context.binding(o))
    doc = dict(sport="tennis", offers=[o], sources={"underdog": dict(ok=True, checked_at=at())},
               research={web._key(o): facts}, research_at=at())
    monkeypatch.setattr(web, "_current_document", lambda *args, **k: (doc, False))

    def build():
        code, body = web._build(None, "tennis")
        assert code == 200
        return json.loads(body)["records"][0]

    original = build()
    facts["athlete_log"] = block
    row = build()
    assert not grades._form(row)
    def grade(item):
        data = json.dumps(dict(sport="tennis", records=[item]), separators=(",", ":")).encode()
        return json.loads(grades.build("tennis", data, now=NOW)[0])["records"][0]["scout"]

    assert grade(row) == grade(original)
    sample = row.pop("research_sample")
    assert row == original and row["view_only"] and not row["slip_ok"]
    assert sample["l10"] == dict(n=2, over=2, under=0, push=0)
    assert sample["until"] == int((NOW + 295) * 1000)
    code, card = web.line_doc(None, "tennis", "underdog", row["offer"]["offer_id"])
    assert code == 200 and not card["forecast"] and card["history"]["scope"] == "set1"
    assert card["history"]["tally"] == sample["l10"]
    assert [g["value"] for g in card["history"]["series"]] == [6, 6]

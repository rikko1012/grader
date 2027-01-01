"""Independent checks at the card boundary for worker-proven singles history."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from offer_contracts import expansion_context, tennis_player_log as log

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc).timestamp()
UID = "267d886e-527c-44e0-98ab-eae0c719371e"


def at(seconds=0):
    return datetime.fromtimestamp(NOW + seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def offer(app="prizepicks"):
    pp = app == "prizepicks"
    return dict(sport="tennis", platform=app, player="Alice First", opponent="Joanna Second",
                player_id=f"tennis:{app}:" + ("8001" if pp else UID), event_id=f"tennis:{app}:400",
                scope="full_game", stat="games_won", label="Games Won", role="Player" if pp else None,
                team="Alice First" if pp else None, variant="standard" if pp else "balanced",
                start=at(7200), observed_at=at(-5), tour=None if pp else "wta", line=10.5)


def proof(o):
    return [dict(provider=o["player_id"], athlete="wta:player:espn:11", name=o["player"],
                 event=f"tennis:{o['platform']}:{i}", match=f"wta:espn:wta:505-2026:{i}",
                 rival=rival, rival_id=f"wta:player:espn:{i}", seen=at(-i*86400-180),
                 listed=at(-i*86400), start=at(-i*86400), known_at=at(-i*86400+3600))
            for i, rival in enumerate(("Rival One", "Rival Two"), 1)]


@pytest.mark.parametrize("app", ["underdog", "prizepicks"])
def test_two_exact_pairs_are_card_only_and_follow_a_changed_line(app):
    o = offer(app)
    p = proof(o)
    block = dict(athlete=p[0]["athlete"], proof=p, binding=expansion_context.binding(o), as_of=at(),
                 games=[dict(event_id=v["match"], date=v["start"], known_at=v["known_at"],
                             opponent=v["rival"], value=12, source="espn") for v in p])
    assert not log.athlete(o) and log.athlete(o, p, NOW) == block["athlete"]
    assert log.games(dict(o, line=12.5), block, NOW) == block["games"]
    for edit in (dict(opponent="Rival Two"), dict(date=at(-86401)), dict(known_at=at(1))):
        changed = deepcopy(block)
        changed["games"][0].update(edit)
        assert not log.games(o, changed, NOW)
    for edit in (dict(opponent="Different Person"), dict(start=at(8000)), dict(tour="atp"),
                 dict(observed_at=at(1)), dict(observed_at=at(-300)), dict(event_id=p[0]["event"])):
        assert not log.games(dict(o, **edit), block, NOW)
    for field, value in [("provider", "tennis:prizepicks:1"), ("name", "Other Person"),
                         ("event", p[1]["event"]), ("match", p[1]["match"]), ("rival", p[1]["rival"]),
                         ("rival_id", p[1]["rival_id"]), ("athlete", "atp:player:espn:11"),
                         ("known_at", at(1)), ("known_at", p[0]["start"]), ("seen", p[0]["start"]),
                         ("listed", at(-86400 + 7201)), ("match", "wta:espn:wta:500-2026:1:1"),
                         ("event", f"tennis:{app}:1/2"), ("match", "wta:espn:wta:../1:11")]:
        changed = deepcopy(block)
        changed["proof"][0][field] = value
        assert not log.games(o, changed, NOW), field


def test_proofs_require_different_utc_dates_and_prior_known_results():
    o = offer()
    p = proof(o)
    p[1].update(start="2026-12-26T00:30:00+03:00", seen=at(-60000), listed=at(-52200), known_at=at(-50000))
    assert not log.athlete(o, p, NOW)  # same UTC date despite different date strings
    p[1].update(start=at(-log.MAX_AGE), seen=at(-log.MAX_AGE-1),
                listed=at(-log.MAX_AGE+7200), known_at=at())
    assert log.athlete(o, p, NOW)
    p[1].update(start=at(-log.MAX_AGE-1), seen=at(-log.MAX_AGE-5), listed=at(-log.MAX_AGE))
    assert not log.athlete(o, p, NOW)


@pytest.mark.parametrize("token", [UID[:-1]+"g", UID+"\n", UID[:-1], "0", "1e4", "11:22", "１２３", "", "../4"])
def test_underdog_identifier_is_a_complete_native_token(token):
    for field in ("player_id", "event_id"):
        assert not log.singles(dict(offer("underdog"), **{field: "tennis:underdog:"+token}))


def test_a_reviewed_mapping_cannot_be_replaced_by_provider_reuse():
    o = dict(offer(), player_id="tennis:prizepicks:201377")
    assert not log.athlete(o, proof(o), NOW)
    o.update(player="Iga Swiatek", team="Iga Swiatek")
    assert log.athlete(o) == "wta:player:espn:3730"
    assert not log.athlete(dict(o, competition="ATP Singles"))
    assert not log.athlete(dict(o, competition_code="wta125"))


def test_native_event_and_player_identifiers_are_separate():
    assert not log.singles(dict(offer("underdog"), player_id="tennis:underdog:400"))
    assert not log.singles(dict(offer("underdog"), event_id="tennis:underdog:" + UID))
    assert log.tour_event("atp:espn:atp:1:23", "atp")
    assert log.tour_event("atp:espn:atp:505-2026:23", "atp")
    for tail in ("505-26:23", "0:1", "01:23", "1:0", "1:2:3", "1:23\n", "1:２３", "1:" + "5"*21):
        assert not log.tour_event("atp:espn:atp:" + tail, "atp")
    assert not log.tour_event("wta:espn:atp:1:2", "wta")
    for token in (UID, "01", "12e4", "１", "5"*21):
        assert not log.provider_id("tennis:prizepicks:" + token, "prizepicks")


def test_dynamic_history_changes_the_card_only(monkeypatch):
    import workspace_expansion as view

    for name in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(view, name, {})
    monkeypatch.setattr(view.time, "time", lambda: NOW)
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    o = dict(offer(), match="Joanna Second", teams=[], offer_id="1234", revision="r1",
             sides={"over": {}, "under": {}})
    facts = dict(identity=None, scope="full_game", games=[], fixture_binding=expansion_context.binding(o))
    doc = dict(offers=[o], research={view._key(o): facts}, research_at=at(-1), built_at=at(),
               forecasts={}, sport="tennis", sources={"prizepicks": dict(ok=True, checked_at=at(-5))})
    monkeypatch.setattr(view, "_current_document", lambda *args, **k: (doc, False))

    def build():
        code, body = view._build(None, "tennis")
        assert code == 200
        row, = json.loads(body)["records"]
        assert row["event"]["id"] == o["event_id"]
        assert not row["slip_ok"] and not row["scout"]["projection"] and not row["history"]["l5"]
        code, card = view.line_doc(None, "tennis", o["platform"], row["offer"]["offer_id"])
        assert code == 200 and not card["forecast"]
        return body, card["history"]["series"]

    original, prior = build()
    assert not prior
    p = proof(o)
    facts["athlete_log"] = dict(athlete=p[0]["athlete"], proof=p, binding=facts["fixture_binding"], as_of=at(),
                                games=[dict(event_id=v["match"], date=v["start"], known_at=v["known_at"],
                                            opponent=v["rival"], value=12, source="espn") for v in p])
    body, series = build()
    new = json.loads(body)
    windows = new["records"][0].pop("research_sample")
    assert windows["kind"] == "player" and windows["l10"]["n"] == len(series) == 2
    assert new == json.loads(original)
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "0")
    assert build()[0] == original
    monkeypatch.delenv("SCOUT_RESEARCH_SAMPLES_1226")
    p[0]["provider"] = "tennis:prizepicks:999"
    changed, series = build()
    assert not series and changed == original

"""A past singles result never identifies today's event or changes the grade."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import pytest

from offer_contracts import expansion_context, tennis_player_log as contract
import workspace_expansion as view


@pytest.fixture
def data(monkeypatch):
    now = datetime.now(timezone.utc)

    def at(delta):
        return (now + timedelta(seconds=delta)).isoformat()

    for k in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(view, k, {})
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    o = dict(sport="tennis", platform="prizepicks", player="Alexander Zverev", team="Alexander Zverev",
             player_id="tennis:prizepicks:201395", event_id="tennis:prizepicks:213359",
             role="Player", opponent="Casper Ruud", match="Casper Ruud", teams=[], offer_id="9999",
             scope="full_game", label="Total Games", stat="games_played", line=22.5, revision="r1",
             start=at(1800), observed_at=at(-5), variant="standard", sides={"over": {}, "under": {}})
    game = dict(event_id="atp:espn:atp:abc:77", date=at(-86400), known_at=at(-82800),
                value=26, source="espn", opponent="Opponent")
    block = dict(athlete=contract.athlete(o), binding=expansion_context.binding(o), as_of=at(-8), games=[game])
    return o, block, now, at


def test_exact_athlete_is_card_only(data, monkeypatch):
    o, block, now, at = data
    facts = dict(identity=None, scope="full_game", games=[], fixture_binding=expansion_context.binding(o))
    doc = dict(offers=[o], research={view._key(o):facts}, research_at=at(-4), built_at=at(-2),
               forecasts={}, sport="tennis", sources={"prizepicks":dict(ok=True, checked_at=at(-5))})
    monkeypatch.setattr(view, "_current_document", lambda *args, **k: (doc, False))

    def build():
        code, body = view._build(None, "tennis")
        assert code == 200
        r, = json.loads(body)["records"]
        code, detail = view.line_doc(None, "tennis", "prizepicks", r["offer"]["offer_id"])
        assert code == 200 and not detail["forecast"]
        assert not r["slip_ok"] and not r["scout"]["projection"] and not r["history"]["l5"]
        assert r["event"]["id"] == o["event_id"]
        return body, detail["history"]

    original, empty = build()
    assert not empty["series"]
    facts["athlete_log"] = block
    after, shown = build()
    # Only the verified display windows travel to the board. No index,
    # projection, stake, event or history field may change.
    compared = json.loads(after)
    visible = compared["records"][0].pop("research_sample")
    assert visible["avg10"] == 26
    assert visible["kind"] == "player" and visible["l10"] == shown["tally"]
    assert compared == json.loads(original)
    assert "research_sample" not in next(iter(view._SNAP["tennis"]["index"].values()))["rec"]
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "0")
    assert build()[0] == original
    monkeypatch.delenv("SCOUT_RESEARCH_SAMPLES_1226")
    assert shown["series"][0]["opponent"] == "Opponent" and shown["avg"] == 26
    assert shown["tally"] == dict(n=1, over=1, under=0, push=0)
    assert "unverified" in shown["research_note"]
    o.update(line=26, revision="r2")
    assert build()[1]["tally"]["push"] == 1
    facts["draw_withdrawn"] = True
    held, card = build()
    assert not card["series"] and "research_sample" not in json.loads(held)["records"][0]


def test_log_rejects_wrong_identity_and_stale_or_invalid_evidence(data):
    o, block, now, at = data
    stamp = now.timestamp()
    assert contract.games(o, block, stamp)
    for change in (dict(role="Team"), dict(player_id="tennis:prizepicks:201271"), dict(team="Other"),
                   dict(player="Zverev"), dict(tour="wta"), dict(opponent="Double / Pair"), dict(scope="set1"),
                   dict(platform="underdog"), dict(variant="demon"), dict(start=at(-1)), dict(label="Sets"),
                   dict(event_id="tennis:prizepicks:434"), dict(opponent="Other"), dict(stat="games_won")):
        assert not contract.games(dict(o, **change), block, stamp)
    for change in (dict(as_of=at(3)), dict(as_of=at(-1200)), dict(binding=None), dict(athlete="wrong"),
                   dict(games=[]), dict(games=block["games"] * 2)):
        assert not contract.games(o, dict(block, **change), stamp)
    for change in (dict(date=at(0)), dict(known_at=at(-2)), dict(known_at=at(-100000)),
                   dict(event_id="wta:espn:wta:77:99"), dict(value=float("nan")), dict(opponent=None)):
        bad = deepcopy(block)
        bad["games"][0].update(change)
        assert not contract.games(o, bad, stamp)

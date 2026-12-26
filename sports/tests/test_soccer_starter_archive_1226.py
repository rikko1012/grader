"""Reconciled display evidence and the normal final-scoring pipeline are independent."""
from copy import deepcopy

import pytest

from offer_contracts import expansion_context, soccer_first_half
from sports import expansion_final_stats, expansion_soccer, soccer_final, soccer_starter_log as archive
from sports.contracts import parse_utc
from sports.tests.test_expansion_exact_1226 import soccer_rows, START, KNOWN, NOW


@pytest.fixture
def final(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG", "1")
    folder = tmp_path / "eng.1"
    body, match = soccer_rows()
    records = expansion_soccer.parse_summary(body, "eng.1", "44", KNOWN).records
    assert soccer_final.inspect(body, match, records)[0]
    soccer_final.stamp(match, KNOWN, True)
    return folder, body, match, records


def proof(final, number, **override):
    folder, _, match, _ = final
    player = f"soccer:player:espn:{number}"
    target = "soccer:espn:eng.1:99:99"
    offer = dict(sport="soccer", platform="underdog", event_id="soccer:underdog:101",
                 player_id="soccer:underdog:aa", player="Player", team="Home", opponent="Rival",
                 role="Forward", match="Home vs Rival", start="2026-11-17T12:00:00Z", stat="goals",
                 scope="first_half", line=.5, variant="balanced", sides={"over": {}, "under": {}})
    game = dict(event_id=match["event_id"], date=START, known_at=KNOWN, source="espn",
                sources="espn:goals", opponent="Other", value=int(number in (1, 3)))
    game.update(override)
    entry = dict(identity=dict(competition="eng.1", player_id=player, event_id=target),
                 fixture_binding=expansion_context.binding(offer), component_model="first_half_goals",
                 scope="regulation", event=dict(event_id=target, start=offer["start"], status="scheduled"),
                 checked_at=NOW, games=[], model_games=[game])
    old = deepcopy(entry)
    block = archive.collect(offer, entry, {"goals": []}, {match["event_id"]: match}, archive.read(folder))
    assert old == entry
    return [g["value"] for g in soccer_first_half.games(offer, entry, block, parse_utc(NOW).timestamp())]


def test_both_halves_and_own_goals_without_forecast(final):
    folder, body, match, records = final
    old = deepcopy(records)
    archive.capture(folder, body, match, KNOWN, records)
    assert old == records and not expansion_final_stats.additional(folder.parent, body, match, KNOWN)
    assert len(archive.read(folder)[match["event_id"]][-1]) == 22
    assert proof(final, 1) == [1]
    for player in (2, 3, 13):
        assert proof(final, player) == [0]
    assert not proof(final, 999)
    assert not proof(final, 3, value=0)
    assert not proof(final, 1, known_at=NOW)
    assert not proof(final, 1, source="fotmob")
    match["summary_checked_at"] = NOW
    assert not proof(final, 1)


@pytest.mark.parametrize("fault", ["missing", "mismatch", "partial", "duplicate", "disabled", "time", "wrong_team", "file"])
def test_unverified_period_never_fills_a_game(final, fault, monkeypatch):
    folder, body, match, records = final
    if fault == "missing":
        body["keyEvents"].clear()
    elif fault == "mismatch":
        match["scores"]["soccer:team:espn:1"] = 2
    elif fault == "partial":
        records = [r for r in records if getattr(r, "participant_id", "").split(":")[-1] != "2"]
    elif fault == "duplicate":
        records.append(next(r for r in records if getattr(r, "stat", "") == "goals"))
    elif fault == "disabled":
        monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG", "0")
    elif fault == "time":
        match["summary_checked_at"] = START
    elif fault == "wrong_team":
        match["participants"][0]["id"] = "soccer:team:espn:3"
    archive.capture(folder, body, match, KNOWN, records)
    if fault == "file":
        (folder / archive.FILE).write_bytes(b" " * (archive.LIMIT + 1))
    assert not archive.read(folder)
    assert not proof(final, 1)

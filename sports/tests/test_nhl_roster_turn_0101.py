"""Live 2027-01-01: four rosters per five minutes left the last teams of a nine-game day without game logs for 20+ minutes."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import discover, entities

TAGS = [f"{a}{b}X" for a in "ABC" for b in "ABCDEF"]


@pytest.mark.parametrize("flag,turns", [("1", [10, 8]), ("0", [4, 4, 4, 4, 2])])
def test_a_nine_game_day_takes_two_turns(tmp_path, monkeypatch, flag, turns):
    monkeypatch.setenv("SPORTS_NHL_ROSTER_TURN_0101", flag)
    start = (datetime.now(timezone.utc) + timedelta(hours=20)).replace(minute=0, second=0, microsecond=0)
    home = tmp_path / "nhl"
    home.mkdir()
    (home / "underdog-offers.json").write_text(json.dumps({"offers": [
        dict(sport="nhl", start=start.isoformat(), team=TAGS[i], opponent=TAGS[i + 1], player=f"Player {i}",
             platform="underdog", event_id=f"e{i}", player_id=f"p{i}") for i in range(0, 18, 2)]}))

    def schedule(raw, sport, at):
        if not raw["day"].startswith(str(start.date())):
            return []
        return [dict(id=f"g{i}", sport="nhl", start=start.isoformat(), observed_at=at, state="pre", teams=[
            dict(id=str(i + k), name=f"Club {i + k}", aliases=[TAGS[i + k]]) for k in (0, 1)]) for i in range(0, 18, 2)]

    monkeypatch.setattr(entities, "schedule", schedule)
    monkeypatch.setattr(entities, "roster", lambda body, sport, tid, seen: [
        dict(id=f"n{tid}", name=f"Player {tid}", sport="nhl", team_id=tid, observed_at=seen)])
    reads = []

    class Client:
        retry_slot = False

        def get(self, url):
            reads.append(url)
            return json.dumps({"games": [], "day": url.rsplit("/", 1)[-1]} if "/score/" in url else {})

    got = []
    for _ in range(9):
        before = len(reads)
        report = discover.batch("nhl", start.date(), tmp_path, client=Client())
        assert sum("/score/" in u for u in reads[before:]) == 1
        if report["rosters_fetched"]:
            got.append(report["rosters_fetched"])
        if sum(got) == 18 and report["cycle_complete"]:
            break
    assert got == turns
    assert len({u for u in reads if "/roster/" in u}) == 18


def test_only_hockey_and_only_the_usual_turn_changes(monkeypatch):
    monkeypatch.delenv("SPORTS_NHL_ROSTER_TURN_0101", raising=False)
    assert discover._roster_turn("nhl", 4) == 10 and discover._roster_turn("nhl", 2) == 2
    assert {discover._roster_turn(s, 4) for s in ("cbb", "cfb", "mlb", "wnba")} == {4}


def test_the_request_budget_grows_with_it_and_keeps_the_retry_slot(tmp_path, monkeypatch):
    made = []

    class Client(discover.Client):
        def __init__(self, budget=9):
            super().__init__(budget)
            made.append((budget, self))

        def get(self, url):
            raise RuntimeError("no network in a test")

    monkeypatch.setattr(discover, "Client", Client)
    home = tmp_path / "nhl"
    home.mkdir()
    soon = (datetime.now(timezone.utc) + timedelta(hours=20)).isoformat()
    (home / "underdog-offers.json").write_text(json.dumps({"offers": [dict(
        sport="nhl", start=soon, team="AAX", opponent="ABX", player="Player 1", platform="underdog", event_id="e", player_id="p")]}))
    with pytest.raises(RuntimeError):
        discover.batch("nhl", datetime.now(timezone.utc).date(), tmp_path)
    budget, client = made[0]
    assert budget == 6 and client.remaining == 12

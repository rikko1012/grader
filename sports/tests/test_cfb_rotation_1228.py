"""Only spare CFB roster slots on this date can rotate among exact scorer pairs."""
from datetime import datetime, timedelta
import json
import os

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, identity
from sports.tests import test_cfb_scorer_discovery_1228 as fixture
from sports.tests.test_cfb_scorer_discovery_1228 import NOW, START, captured, fixed, game, run

PAIRS = [(42, "AAA", "BBB"), (44, "EEE", "FFF"), (45, "GGG", "HHH")]
PRIMARY = ["scoreboard", "430", "431"]


def slate(monkeypatch, at, *, reverse=False):
    monkeypatch.setattr(fixture, "NOW", at)
    board = captured()
    items = board["research_prices"]["other"]
    originals = list(items)
    items.clear()
    games = [game(43, "DDD", "CCC")]
    for index, (eid, away, home) in enumerate(PAIRS):
        kickoff = (datetime.fromisoformat(START) + timedelta(hours=3*index)).isoformat()
        games.append(game(eid, home, away, kickoff))
        for i, (tag, opp) in enumerate(((away, home), (home, away))):
            item = originals[i]
            offer = wire.unpack("cfb", board["built_at"], item[0])
            o = dict(offer, event_id=f"cfb:prizepicks:{eid}", offer_id=f"{eid}{i}",
                     player_id=f"cfb:prizepicks:{eid}{i}", start=kickoff, team=tag, opponent=opp,
                     team_name=f"{tag} Mascot", opponent_name=f"{opp} University {opp} Mascot",
                     teams=[away, home], match=f"{away} @ {home}")
            choices = item[1][1]
            items.append([wire.pack(o), [wire.seal(o, choices), choices], None])
    if reverse:
        items.reverse()
    board["received"] = len(board["offers"]) + len(items)
    return board, games


def turn(root, board, games, **kwargs):
    # Resume the original calendar at its next Jan 2 turn. Let the normal
    # primary roster freshness checks run under the simulated source clock.
    folder = root / "cfb"
    folder.mkdir(exist_ok=True)
    (folder / "entities-progress.json").write_text(json.dumps(dict(date_index=1)))
    for path in (folder / "rosters").glob("*.json"):
        stamp = wire.ts(json.loads(path.read_bytes())["observed_at"])
        os.utime(path, (stamp, stamp))
    report, calls = run(root, board, slate=games, **kwargs)
    assert report["cycle_complete"] and report["date"] == "2027-01-02"
    assert "scorer" not in (folder/"entities-progress.json").read_text()
    return report, calls


def test_three_pairs_rotate_without_changing_primary_or_reusing_old_players(tmp_path, monkeypatch):
    for step, (eid, _, _) in enumerate(PAIRS * 2):
        at = NOW + timedelta(minutes=161 * step)
        board, games = slate(monkeypatch, at, reverse=step % 2)
        report, calls = turn(tmp_path, board, games)
        assert calls == PRIMARY + [f"{eid}0", f"{eid}1"]
        assert report["events"] == 2 and report["rosters_fetched"] == 4
        tail = set()
        events, players = discover.load(tmp_path / "cfb", at.isoformat(), tail)
        assert [e["id"] for e in events] == ["cfb:espn:43", f"cfb:espn:{eid}"]
        assert tail == {(f"cfb:prizepicks:{eid}", events[-1]["start"])}
        for item in board["research_prices"]["other"]:
            o = wire.unpack("cfb", board["built_at"], item[0])
            proof = identity.resolve(o, events, players, now=at.isoformat())
            assert proof["resolved"] is (o["event_id"] == f"cfb:prizepicks:{eid}")
            if proof["resolved"]:
                assert proof["event_id"] == f"cfb:espn:{eid}"
                assert proof["player_id"] == f"cfb:espn:{eid}{int(o['player'][-1]) ^ 1}"
    assert len(json.loads((tmp_path/"cfb/.cfb-scorer-turns.json").read_bytes())) == 3


@pytest.mark.parametrize("problem", ["timeout", "team", "malformed"])
def test_bad_pair_spends_its_turn_but_no_missing_roster_is_published(tmp_path, monkeypatch, problem):
    def fail(team):
        if team == "420":
            if problem == "timeout":
                raise TimeoutError
            if problem == "team":
                return json.dumps(dict(team={"id":"421"}, athletes=[dict(id="42", displayName="Fixture 1")]))
            return "{"

    board, games = slate(monkeypatch, NOW)
    report, calls = turn(tmp_path, board, games, intercept=fail)
    assert calls == PRIMARY + ["420"] and report["events"] == 1
    assert not (tmp_path/"cfb/rosters/420.json").exists()
    board, games = slate(monkeypatch, NOW + timedelta(hours=2))
    report, calls = turn(tmp_path, board, games, intercept=fail)
    assert calls == PRIMARY + ["440", "441"] and report["events"] == 2


def test_due_kickoff_goes_first_even_after_its_last_turn(tmp_path, monkeypatch):
    at = datetime.fromisoformat(START) - timedelta(hours=7)
    for tick in (at, at+timedelta(hours=2)):
        board, games = slate(monkeypatch, tick, reverse=True)
        report, calls = turn(tmp_path, board, games)
        assert calls == PRIMARY + ["420", "421"] and report["events"] == 2


@pytest.mark.parametrize("issue", ["moved", "live", "duplicate", "unsealed", "off"])
def test_marker_cannot_restore_an_ineligible_event(tmp_path, monkeypatch, issue):
    turn(tmp_path, *slate(monkeypatch, NOW))
    board, games = slate(monkeypatch, NOW+timedelta(hours=2))
    if issue == "moved":
        games[2]["competitions"][0]["date"] = START
    if issue == "live":
        games[2]["competitions"][0]["status"]["type"]["state"] = "in"
    if issue == "duplicate":
        games.append(games[2])
    if issue == "unsealed":
        board["research_prices"]["other"][2][1][0] = "a"*32
    if issue == "off":
        monkeypatch.setenv("SPORTS_CFB_SCORER_ROSTERS_1228", "0")
    report, calls = turn(tmp_path, board, games)
    assert calls == PRIMARY + ([] if issue == "off" else ["450", "451"])
    assert report["events"] == 1 + (issue != "off")


@pytest.mark.parametrize("limit", [2, 3, 8])
def test_no_marker_if_no_competition_for_complete_pairs(tmp_path, monkeypatch, limit):
    report, calls = turn(tmp_path, *slate(monkeypatch, NOW), limit=limit)
    assert not (tmp_path/"cfb/.cfb-scorer-turns.json").exists()
    assert calls == PRIMARY + (["420","421","440","441","450","451"] if limit == 8 else [])
    assert report["events"] == (4 if limit == 8 else 1)


@pytest.mark.parametrize("change", ["expire", "replace", "none"])
def test_warm_rosters_still_check_clock_and_file_after_spare_reads(tmp_path, monkeypatch, change):
    turn(tmp_path, *slate(monkeypatch, NOW))
    board, games = slate(monkeypatch, NOW+timedelta(seconds=3599))

    def during(team):
        if team == "440":
            if change == "expire":
                monkeypatch.setattr(fixture, "NOW", NOW+timedelta(hours=1))
            if change == "replace":
                (tmp_path/"cfb/rosters/421.json").write_text("{}")

    report, calls = turn(tmp_path, board, games, limit=2, intercept=during)
    assert calls == ["scoreboard", "440", "441"]
    assert report["events"] == 2 + (change == "none")
    assert report["rosters_fetched"] == 2


def test_corrupt_or_unwritable_marker_only_affects_order(tmp_path, monkeypatch):
    folder = tmp_path / "cfb"
    folder.mkdir()
    marker = folder / ".cfb-scorer-turns.json"
    marker.write_bytes(b"!"*9850)
    save = discover.save

    def disk(path, doc):
        if path == marker:
            raise OSError("readonly")
        save(path, doc)

    monkeypatch.setattr(discover, "save", disk)
    report, calls = turn(tmp_path, *slate(monkeypatch, NOW))
    assert calls == PRIMARY + ["420", "421"] and report["events"] == 2

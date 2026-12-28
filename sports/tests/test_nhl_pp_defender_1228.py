"""Dec 28 VAN PP Goals and the official NHL roster. Replay the same terms on a fresh clock."""
from copy import deepcopy
import time

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import identity, member, member_research, nhl_pp_defender as guard, price_options, store
from sports.tests.test_nhl_window_1213 import game

AT = "2026-12-28T07:03:06.171657+00:00"
START = "2026-12-29T02:30:00+00:00"
D, C = "nhl:nhl:8483678", "nhl:nhl:8480012"
PP = ["nhl:prizepicks:207482", "nhl:prizepicks:294902", "Elias Pettersson", "D", "VAN", "Canucks",
      ["LA", "VAN"], "LA", "Los Angeles Kings", "LA @ VAN", "goals", "Goals", "full_game", START,
      "18550564", "demon", 0.5, "0bd1b77deeca43ad3aa54ff9dd7b3a2791447014a227220dbfe063004531907f", 1]


@pytest.fixture
def slate():
    event = dict(sport="nhl", source="nhl", id="nhl:nhl:2026020625", status="scheduled",
                 start=START, observed_at="2026-12-28T07:03:04.183648+00:00",
                 teams=[dict(id=26, aliases=["LAK", "Kings", "LA", "Los Angeles Kings"]),
                        dict(id=23, aliases=["VAN", "Canucks"])])
    players = [dict(sport="nhl", id=pid, name="Elias Pettersson", team_id=23, role=role, observed_at=AT,
                    context={"jersey": number}) for pid, role, number in [(C, "C", 40), (D, "D", 25)]]
    o = wire.unpack("nhl", AT, deepcopy(PP))
    return member._bare_row("nhl", wire.rid(o), o, identity.instant(AT)), [event], players


@pytest.mark.parametrize("n", [2, 6])
def test_pp_research_only_reads_the_defenders_own_games(slate, monkeypatch, tmp_path, n):
    row, events, players = slate
    assert identity.resolve(row["offer"], events, players, now=AT)["reason"] == "ambiguous_identity"
    directory = tmp_path / "nhl"
    store.append(directory / "history.db", [
        dict(game(pid, 2*i), event_id=f"nhl:nhl:2026020{400+i}", team=23,
             stats={"goals": 0 if pid == D else 2}) for pid in (D, C) for i in range(n)])
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    def check(prices):
        return member_research.attach(directory, "nhl", [row], AT, 100_000, 3, nhl_prices=prices)
    assert not check(False) and "research_log" not in row
    assert check(True) == 1
    log = row["research_log"]
    assert log["player_id"] == D and log["event_id"] == events[0]["id"]
    assert log["stat"] == "goals" and log["scope"] == "full_game"
    assert [g[3] for g in log["games"]] == [0] * n
    assert ("point" in log) == (n >= 5)
    assert not {"forecast", "identity", "join", "policy"}.intersection(row)
    # The emitted log must survive the real price-only packet's checks.
    prices = [["demon", .5, 1]]
    packet = [PP, [wire.seal(row["offer"], prices), prices], None]
    block = dict(sport="nhl", platform="prizepicks", seen=AT, other=[packet])
    sent, = price_options._extras(dict(sport="nhl", rows=[], counts={}), block, 100_000,
                                   identity.instant(AT), None, directory, time.monotonic()+3, 10, None)
    shown = wire.extra("nhl", AT, sent, wire.ts(AT))[0]
    assert shown["research_log"] == log and shown["price_ladder_only"]
    assert shown["link"] == {"event_id": events[0]["id"], "player_id": D}
    assert not wire.extra("nhl", AT, sent, wire.ts(AT) + wire.LIFE)


def test_no_late_roster_renewal(slate):
    # The archived prices predate the last roster read by 411 seconds.
    row, events, players = slate
    old = dict(row["offer"], observed_at="2026-12-28T06:56:15.219068+00:00")
    expired = member._bare_row("nhl", wire.rid(old), old, identity.instant(AT))
    assert not guard.defender(expired, events, players, AT)


@pytest.mark.parametrize("change", [
    {"role": "C"}, {"role": "F"}, {"player_id": "nhl:prizepicks:294903"},
    {"platform": "underdog"}, {"team": "LA"}, {"scope": "first_period"}, {"player": "E. Pettersson"},
    {"opponent_name": "Other Club"}, {"revision": "f"*64}, {"observed_at": "2026-12-28T06:56:15.219068+00:00"}
])
def test_offer_and_clock_cannot_cross(slate, change):
    row, events, players = slate
    assert guard.defender(*slate, AT)["player_id"] == D
    row["offer"].update(change)
    assert not guard.defender(row, events, players, AT)


@pytest.mark.parametrize("change", [
    "missing_c", "missing_d", "different_stamp", "jersey", "role", "third", "other_team",
    "earlier", "stale", "live", "alias", "league", "repeat", "wrong_opponent", "reused_alias"
])
def test_roster_and_event_must_still_prove_both_players(slate, change):
    row, events, players = slate
    event, = events
    c, d = players
    assert guard.defender(*slate, AT)["player_id"] == D
    if change == "missing_c": players.remove(c)
    if change == "missing_d": players.remove(d)
    if change == "different_stamp": c["observed_at"] = "2026-12-28T07:03:05Z"
    if change == "jersey": d["context"]["jersey"] = 40
    if change == "role": d["role"] = "G"
    if change == "third": players.append(dict(c, id="nhl:nhl:123", context={"jersey": 1}))
    if change == "other_team": d["team_id"] = 26
    if change == "earlier": event["start"] = "2026-12-29T02:29:59Z"
    if change == "stale": d["observed_at"] = c["observed_at"] = "2026-12-28T01:03:05Z"
    if change == "live": event["status"] = "live"
    if change == "alias": event["teams"][1]["aliases"] = ["VAN", "Other"]
    if change == "league": event["source"] = "other"
    if change == "repeat": events.append(dict(event, id="nhl:nhl:2026020624"))
    if change == "wrong_opponent": event["teams"][0]["id"] = 14
    if change == "reused_alias": events.append(dict(event, teams=[dict(id=37, aliases=["LA"])]))
    assert not guard.defender(*slate, AT)

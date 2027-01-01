"""Only a pending, exact UD quote and independently resolved NHL games can qualify."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path

import pytest

from offer_contracts import new_sports_prices as wire, nhl_reverified as contract
from sports.new_sports import current_quotes, identity, member, underdog


NOW = wire.ts("2027-01-01T00:00:00+00:00")


def at(offset=0):
    return wire.iso(NOW + offset)


def facts(seen=-20, start=1800):
    src = Path(__file__).resolve().parents[1] / "sports/tests/fixtures/new_sports_1210/ud_nhl.json"
    body = json.loads(src.read_text(encoding="utf8"))
    body["games"][0]["scheduled_at"] = at(start)
    body["players"][0].update(first_name="Sample", last_name="Skater", position_name="C")
    o, = underdog.parse(body, "nhl", at(seen))["offers"]
    event = dict(sport="nhl", source="nhl", id="nhl:nhl:2026020651", observed_at=at(-600), start=o["start"],
                 status="scheduled", teams=[dict(id=26, aliases=[o["opponent"]]), dict(id=28, aliases=[o["team"]])])
    skater = dict(sport="nhl", id="nhl:nhl:8471234", name=o["player"], team_id=28, observed_at=at(-700), role="C")
    proof = identity.resolve(o, [event], [skater], now=at())
    assert proof["resolved"]
    games = [[f"nhl:nhl:{2026020600-i}", at(-86400*(i+1)), 12, float(i % 4)] for i in range(20)]
    return o, proof, games


def pending(o, evaluated=0):
    return member._bare_row("nhl", wire.rid(o), o, datetime.fromisoformat(at(evaluated)), pending=True)


def revised(o, **changes):
    o = dict(o, **changes)
    values = {k: v for k, v in o.items() if k not in ("observed_at", "revision", "source_updated_at", "opponent_name")}
    o["revision"] = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
    return o


def read(row, packet, offset=0):
    return contract.checked(row, packet, at(), row["offer"]["observed_at"], NOW + offset)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv(contract.SWITCH, "1")


def test_real_parser_resolver_and_pending_quote_round_trip_only_games(monkeypatch):
    o, proof, games = facts()
    row = pending(o)
    before = deepcopy((row, o, proof, games))
    packet = json.loads(json.dumps(contract.issue(o, at(), proof, games), allow_nan=False))
    log, end, stamp = read(row, packet)
    assert log == dict(event_id=proof["event_id"], player_id=proof["player_id"], stat="shots_on_goal",
                       scope="full_game", games=games)
    assert log["games"][0][-1] == 0 and end == NOW + wire.ANALYSIS_LIFE and stamp
    assert (row, o, proof, games) == before
    assert read(row, packet, 179.9) and read(row, packet, 180) is None
    monkeypatch.setenv(contract.SWITCH, "0")
    assert not contract.enabled() and contract.issue(o, at(), proof, games) is None and read(row, packet) is None


def test_exact_markets_roles_and_no_other_price_terms():
    o, proof, games = facts()
    for stat, label in (("goals", "Anytime Goalscorer"), ("assists", "Assists"), ("points", "Points"),
                        ("blocked_shots", "Blocked Shots"), ("shots_on_goal", "Shots on Goal")):
        for role, official in (("C", "C"), ("D", "D"), ("LW", "L"), ("RW", "R")):
            offer = revised(o, role=role, stat=stat, label=label, line=.5, sides={"over": o["sides"]["over"]})
            packet = contract.issue(offer, at(), dict(proof, role=official), games)
            assert read(pending(offer), packet)[0]["stat"] == stat
    packet = contract.issue(o, at(), proof, games)
    for changes in (dict(stat="points", label="Points"), dict(offer_id="other"), dict(line=2.5),
                    dict(player="Another Skater"), dict(team_name="Other Team"), dict(opponent_name="Other Team"),
                    dict(teams=o["teams"][::-1], match=" @ ".join(o["teams"][::-1])),
                    dict(sides={"over": dict(o["sides"]["over"], multiplier=1.18)}),
                    dict(sides={"over": dict(o["sides"]["over"], option_id="other")})):
        assert read(pending(revised(o, **changes)), packet) is None
    for changes in (dict(scope="first_period"), dict(platform="prizepicks"), dict(variant="alternate"),
                    dict(label="Shots On Goal"), dict(role="G"), dict(sport="nba"), dict(pair=True),
                    dict(stat="first_goal_scorer", label="First Goalscorer"), dict(match="elsewhere"),
                    dict(sides={}), dict(sides={"over": {"multiplier": True}}), dict(identity_status="resolved")):
        assert contract.issue(revised(o, **changes), at(), proof, games) is None
    assert contract.issue(dict(o, revision="a"*64), at(), proof, games) is None


def test_current_quote_renewal_does_not_refresh_the_original_lifetime():
    o, proof, games = facts(seen=-245)
    packet = contract.issue(o, at(), proof, games)
    row = pending(o)
    newer = current_quotes._reconcile("nhl", row["row_id"], dict(o, observed_at=at(24)), row, None,
                                     datetime.fromisoformat(at(25)))
    assert read(row, packet)[1:] == read(newer, packet, 25)[1:]
    assert read(newer, packet, 25)[1] == NOW + 55 and read(newer, packet, 55) is None
    assert read(newer, packet, 24) is None
    for wrong in (None, at(-245), at(23), at(25)):
        assert contract.checked(newer, packet, at(), wrong, NOW + 26) is None
    assert contract.checked(newer, packet, at(1), at(24), NOW + 25) is None
    assert read(pending(dict(o, observed_at=at(-246))), packet) is None
    row["quote"]["expires_at"] = at(10)
    assert read(row, packet)[1] == NOW + 10 and read(row, packet, 10) is None
    assert read(row, packet)[2] != read(newer, packet, 25)[2]
    row["quote"]["expires_at"] = at(56)
    assert read(row, packet) is None


def test_earliest_start_and_each_source_clock_are_hard_ends():
    for name in ("start", "event_observed_at", "player_observed_at"):
        o, proof, games = facts(start=20 if name == "start" else 1800)
        if name != "start":
            proof["proof"][name] = at(-21580)
        packet = contract.issue(o, at(), proof, games)
        assert read(pending(o), packet, 19)[1] == NOW + 20
        assert read(pending(o), packet, 20) is None
    for seen in (-300, 1):
        assert contract.issue(dict(o, observed_at=at(seen)), at(), proof, games) is None


def test_official_only_no_inferred_club_retiming_or_new_authority():
    o, proof, games = facts()
    for patch in (dict(resolved=1), dict(source="other"), dict(sport="other"), dict(checked_at=at(-1)),
                  dict(roster_basis="inferred"), dict(delayed_slot=True),
                  dict(source_start=at(1801)), dict(role="R"), dict(team_id=26), dict(opponent_id=False),
                  dict(event_id=o["event_id"]), dict(player_id=o["player_id"]), dict(player_id="nhl:nhl:0")):
        assert contract.issue(o, at(), dict(proof, **patch), games) is None
    for patch in (dict(roster_basis="inferred"), dict(delayed_slot=True), dict(provider_event_id="other"),
                  dict(provider_player_id="other"), dict(player_observed_at=at(1)), dict(event_observed_at=at(1)),
                  dict(player_observed_at=at(-21600)), dict(event_observed_at=at(-21600))):
        assert contract.issue(o, at(), dict(proof, proof=dict(proof["proof"], **patch)), games) is None
    row, packet = pending(o), contract.issue(o, at(), proof, games)
    for field in ("research_log", "forecast", "identity", "source_lock", "inferred_roster", "join", "link",
                  "price_ladder_only", "workload", "nhl_peer", "policy"):
        assert read(dict(row, **{field: None}), packet) is None
    assert read(dict(row, no_forecast="line_not_graded"), packet) is None
    assert read(dict(row, row_id="other"), packet) is None
    for patch in (dict(fresh=1), dict(missing_reason=None), dict(observed_at=at()), dict(evaluated_at=at(-1)),
                  dict(age_s=0), dict(age_s=float("nan")), dict(source_lock=at(1))):
        assert read(dict(row, quote=dict(row["quote"], **patch)), packet) is None


def test_malformed_or_repeated_games_damage_and_missing_proofs_fail_closed():
    o, proof, games = facts()
    row, packet = pending(o), contract.issue(o, at(), proof, games)
    for wrong in ([], None, games + [games[-1]], games[::-1], [games[0], games[0]], [games[0] + ["extra"]]):
        assert contract.issue(o, at(), proof, wrong) is None
    for index, value in ((0, proof["event_id"]), (0, o["event_id"]), (0, games[1][0]), (1, games[1][1]),
                         (1, o["observed_at"]), (2, True), (2, "12"), (2, 0), (3, True), (3, -1), (3, 3.1),
                         (3, float("inf")), (3, float("nan")), (3, 201)):
        broken = deepcopy(games)
        broken[0][index] = value
        assert contract.issue(o, at(), proof, broken) is None
    for path, value in (((0,), "x"*32), ((1, 2), "nhl:nhl:2026020652"), ((1, 3), "nhl:nhl:8472345"),
                        ((1, 1), at(-21)), ((1, 5), 30), ((2, 0, 3), 2)):
        changed = deepcopy(packet)
        part = changed
        for key in path[:-1]:
            part = part[key]
        part[path[-1]] = value
        assert read(row, changed) is None
    for bad in (None, {}, [], ["abc", [], []], 1, float("nan")):
        assert read(row, bad) is None and contract.checked(bad, packet, at(), o["observed_at"], NOW) is None
        assert contract.checked(row, packet, at(), o["observed_at"], bad) is None

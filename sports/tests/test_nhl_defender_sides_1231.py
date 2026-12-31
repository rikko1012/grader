"""The unpriced two-sided PP shots line must still prove the Vancouver defender."""
from copy import deepcopy
import time

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import identity, member_research, nhl_pp_defender, price_options, store
from sports.tests.test_nhl_defender_markets_1230 import AT, C, D, LINES, SEEN, START, slate, terms  # noqa: F401
from sports.tests.test_nhl_window_1213 import game


BOTH = {"over": {"multiplier": None}, "under": {"multiplier": None}}


def dual(slate, market=LINES[0], **changes):
    changes.setdefault("sides", deepcopy(BOTH))
    return terms(slate, market, **changes)


def test_only_the_approved_shots_line_allows_both_sides(slate):
    row, events, players = dual(slate)
    assert wire.mask(row["offer"]) == 3
    assert identity.resolve(row["offer"], events, players, now=AT)["reason"] == "ambiguous_identity"
    proof = nhl_pp_defender.defender(row, events, players, AT)
    assert proof["player_id"] == D and proof["event_id"] == "nhl:nhl:2026020640"
    assert proof["source_start"] == START and proof["role"] == "D"
    for market in (*LINES, ("goals", "Goals", "demon", .5)):
        assert nhl_pp_defender.defender(*terms(slate, market), AT)["player_id"] == D
        if market != LINES[0]:
            assert not nhl_pp_defender.defender(*dual(slate, market), AT)


@pytest.mark.parametrize("change", [
    dict(sides={"under": {"multiplier": None}}),
    dict(sides={"over": {"multiplier": None}, "under": {"multiplier": 1.2}}),
    dict(sides={**BOTH, "other": {"multiplier": None}}),
    dict(role="C"), dict(role="F"), dict(player_id="nhl:prizepicks:376603"),
    dict(scope="first_period"), dict(variant="goblin"), dict(variant="standard"),
    dict(line=.5), dict(line=2.5), dict(label="Shots"), dict(stat="hits"),
    dict(opponent="LA", teams=["LA", "VAN"], match="LA @ VAN", opponent_name="Los Angeles Kings"),
    dict(start="2026-12-31T02:30:01+00:00"), dict(event_id="nhl:underdog:207945"),
    dict(observed_at="2026-12-30T22:05:42.564548+00:00"),
])
def test_a_freshly_computed_revision_cannot_widen_the_market(slate, change):
    assert not nhl_pp_defender.defender(*dual(slate, **change), AT)


@pytest.mark.parametrize("change", [
    "centre", "jersey", "role", "duplicate_event", "stale", "lock", "not_fresh", "forecast", "side_tamper",
])
def test_two_sided_shots_still_need_current_roster_fixture_and_original_revision(slate, change):
    row, events, players = dual(slate)
    if change == "centre":
        players.pop(0)
    if change == "jersey":
        players[1]["context"]["jersey"] = 40
    if change == "role":
        players[1]["role"] = "C"
    if change == "duplicate_event":
        events.append(dict(events[0], id="nhl:nhl:2026020641"))
    if change == "stale":
        for player in players:
            player["observed_at"] = "2026-12-30T16:10:41+00:00"
    if change == "lock":
        row["source_lock"] = AT
    if change == "not_fresh":
        row["quote"]["fresh"] = False
    if change == "forecast":
        row["forecast"] = {}
    if change == "side_tamper":
        row["offer"]["sides"].pop("under")  # allowed over-only shape, wrong revision
    assert not nhl_pp_defender.defender(row, events, players, AT)


def test_real_price_pass_keeps_the_packet_and_reads_only_defender_games(slate, tmp_path, monkeypatch):
    row, events, players = dual(slate)
    directory = tmp_path / "nhl"
    store.append(directory / "history.db", [
        dict(game(pid, 2*i, value=i % 3 if pid == D else 9), team=23, event_id=f"nhl:nhl:{2026020600-i}")
        for pid in (C, D) for i in range(10)])
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    assert not member_research.attach(directory, "nhl", [row], AT, 100_000, 3)
    now = identity.instant(AT)
    o = row["offer"]
    # Only the primary and number of prices are from the observed listing.
    prices = [["demon", 1.5, 3], ["demon", 2.5, 1], ["demon", 3.5, 1], ["goblin", .5, 1]]

    def send(offer, choices, previous=None, folder=directory, when=now):
        packet = [wire.pack(offer), [wire.seal(offer, choices), choices], None]
        original = deepcopy(packet[:2])
        block = dict(sport="nhl", platform=wire.PP, seen=offer["observed_at"], other=[packet])
        sent, = price_options._extras(dict(sport="nhl", rows=[], counts={}), block, 100_000, when,
                                       previous, folder, time.monotonic()+3, 10, None)
        assert sent[:2] == original
        return sent

    sent = send(o, prices)
    shown, _ = wire.extra("nhl", SEEN, sent, wire.ts(AT))
    assert shown["offer"] == o and shown["offer"]["sides"] == BOTH and shown["price_ladder_only"]
    assert shown["link"] == {"event_id": "nhl:nhl:2026020640", "player_id": D}
    assert not {"forecast", "grade", "units", "policy", "identity", "join"}.intersection(shown)
    log = shown["research_log"]
    assert log["scope"] == "full_game" and log["stat"] == "shots_on_goal" and "point" not in log
    assert [g[3] for g in log["games"]] == [i % 3 for i in range(10)]
    assert not wire.extra("nhl", SEEN, sent, wire.ts(SEEN) + wire.LIFE)
    old = dict(research_prices={wire.PP: dict(sport="nhl", platform=wire.PP, seen=SEEN, other=[sent])})
    assert send(o, prices, old, None) == sent
    assert send(o, prices[:-1], old, None)[2] is None
    one = terms(slate, LINES[0])[0]["offer"]
    assert send(one, [["demon", 1.5, 1]], old, None)[2] is None
    changed = dual(slate, line=2.5)[0]["offer"]
    assert send(changed, [["demon", 2.5, 3]], old)[2] is None
    # Even a new valid capture cannot keep a price or log past puck drop.
    seen = wire.iso(wire.ts(START) - 100)
    late = send(dict(o, observed_at=seen), prices, when=identity.instant(wire.iso(wire.ts(START) - 10)))
    at_lock = wire.ts(START)
    latest, _ = wire.extra("nhl", seen, late, at_lock - 1)
    assert latest["research_log"] == log and latest["quote"]["expires_at"] == START
    assert not wire.extra("nhl", seen, late, at_lock)

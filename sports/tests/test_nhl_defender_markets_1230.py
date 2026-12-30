"""Dec 30 SEA @ VAN full-game lines, simulated provider revisions and different games for the two skaters."""
import hashlib
import json
import time

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import identity, member, member_research, nhl_pp_defender, price_options, store
from sports.tests.test_nhl_pp_defender_1228 import C, D, slate  # noqa: F401
from sports.tests.test_nhl_window_1213 import game

AT = "2026-12-30T22:10:42.564548+00:00"
SEEN = "2026-12-30T22:09:37.632270+00:00"
START = "2026-12-31T02:30:00+00:00"
LINES = [("shots_on_goal", "Shots On Goal", "demon", 1.5),
         ("blocked_shots", "Blocked Shots", "goblin", .5), ("hits", "Hits", "goblin", 1.5)]


def terms(slate, market, **updates):
    template, events, roster = slate
    stat, label, variant, line = market
    events[0].update(id="nhl:nhl:2026020640", start=START, observed_at=SEEN)
    events[0]["teams"][0] = dict(id=55, aliases=["SEA", "Kraken"])
    for p in roster:
        p["observed_at"] = SEEN
    o = dict(template["offer"], opponent="SEA", opponent_name="Seattle Kraken", match="SEA @ VAN",
             teams=["SEA", "VAN"], event_id="nhl:prizepicks:207945", start=START, observed_at=SEEN,
             stat=stat, label=label, variant=variant, line=line, offer_id="99000001")
    o.update(updates)
    source = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "revision")}
    source.update(identity_status="provider_only", source_description=o["opponent"])
    o["revision"] = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
    return member._bare_row("nhl", wire.rid(o), o, identity.instant(AT)), events, roster


@pytest.mark.parametrize("market", LINES)
def test_pp_defender_alternatives_read_only_the_defenders_exact_full_games(slate, tmp_path, monkeypatch, market):
    row, events, roster = terms(slate, market)
    o = row["offer"]
    assert identity.resolve(o, events, roster, now=AT)["reason"] == "ambiguous_identity"
    assert nhl_pp_defender.defender(row, events, roster, AT)["player_id"] == D
    directory = tmp_path / "nhl"
    store.append(directory / "history.db", [
        dict(game(pid, i*2), team=23, event_id=f"nhl:nhl:{2026020600-i}",
             stats={stat: j if pid == D else 9 for j, (stat, *_) in enumerate(LINES)})
        for pid in (C, D) for i in range(10)])
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, roster))
    assert not member_research.attach(directory, "nhl", [row], AT, 100_000, 3)
    prices = [[o["variant"], o["line"], 1]]
    packet = [wire.pack(o), [wire.seal(o, prices), prices], None]
    block = dict(sport="nhl", platform=wire.PP, seen=SEEN, other=[packet])
    sent, = price_options._extras(dict(sport="nhl", rows=[], counts={}), block, 100_000,
                                   identity.instant(AT), None, directory, time.monotonic()+3, 10, None)
    shown, _ = wire.extra("nhl", SEEN, sent, wire.ts(AT))
    assert shown["offer"] == o
    assert shown["price_ladder_only"] and not {"forecast", "identity", "join", "policy"}.intersection(shown)
    log = shown["research_log"]
    assert log["scope"] == "full_game" and log["stat"] == market[0] and "point" not in log
    assert log["event_id"] == events[0]["id"] and log["player_id"] == D
    assert [g[3] for g in log["games"]] == [LINES.index(market)] * 10


@pytest.mark.parametrize("change", [
    dict(player_id="nhl:prizepicks:376603", scope="first_period", line=.5),
    dict(player_id="nhl:prizepicks:376603"), dict(scope="first_period"),
    dict(variant="standard"), dict(role="F"), dict(label="Goals"), dict(team="SEA"),
    dict(sides={"under": {"multiplier": None}}), dict(variant="goblin"), dict(opponent_name="Other"),
])
def test_even_a_valid_fresh_revision_cannot_substitute_another_market_or_person(slate, change):
    assert not nhl_pp_defender.defender(*terms(slate, LINES[0], **change), AT)


@pytest.mark.parametrize("change", ["missing", "jersey", "lock", "stale", "revision", "forecast"])
def test_new_terms_keep_the_original_roster_and_quote_checks(slate, change):
    row, events, roster = terms(slate, LINES[2])
    assert nhl_pp_defender.defender(row, events, roster, AT)
    if change == "missing":
        roster.pop(0)
    elif change == "jersey":
        roster[0]["context"]["jersey"] = 25
    elif change == "lock":
        row["source_lock"] = AT
    elif change == "stale":
        roster[1]["observed_at"] = "2026-12-30T15:00:00+00:00"
    elif change == "revision":
        row["offer"]["revision"] = "d"*64
    elif change == "forecast":
        row["forecast"] = {}
    assert not nhl_pp_defender.defender(row, events, roster, AT)

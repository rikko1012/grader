"""Sports-side producer wire contract for NHL reprice pending rows and reverified identity (no web imports)."""
from offer_contracts import new_sports_prices as wire, nhl_reverified as proof
from sports.new_sports import identity, member
from sports.tests.test_nhl_position_1227 import seal
from sports.tests.test_nhl_quote_ids_1226 import NOW, at, offer

EVENT, PLAYER = "nhl:nhl:900", "nhl:nhl:4"


def test_pending_bare_row_matches_web_wire_contract():
    o = seal(dict(offer("a", observed_at=at(-2)), identity_status="provider_only"))
    row = member._bare_row("nhl", wire.rid(o), o, NOW, pending=True)
    assert row["row_id"] == wire.rid(o)
    assert row["no_forecast"] == "no_forecast"
    assert "identity_status" not in row["offer"]
    assert row["quote"] == dict(
        observed_at=at(-2),
        evaluated_at=NOW.isoformat(),
        expires_at=at(298),
        age_s=2.0,
        fresh=True,
        missing_reason="refresh_pending",
    )


def test_resolved_identity_and_reverified_receipt_match_wire_contract(monkeypatch):
    monkeypatch.setenv(proof.SWITCH, "1")
    o = seal(dict(offer("a", observed_at=at(-2)), identity_status="provider_only"))
    row = member._bare_row("nhl", wire.rid(o), o, NOW, pending=True)
    pub = row["offer"]
    event = dict(sport="nhl", id=EVENT, source="nhl", observed_at=at(-12), start=pub["start"],
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    skater = dict(sport="nhl", id=PLAYER, name=pub["player"], team_id=1, observed_at=at(-12), role=pub["role"])
    resolved = identity.resolve(pub, [event], [skater], now=at(0))
    assert resolved == dict(
        checked_at=at(0),
        event_id=EVENT,
        opponent_id=2,
        player_id=PLAYER,
        proof=dict(
            event_observed_at=at(-12),
            player_observed_at=at(-12),
            provider_event_id=pub["event_id"],
            provider_player_id=pub["player_id"],
        ),
        resolved=True,
        role=pub["role"],
        source="nhl",
        source_start=pub["start"],
        sport="nhl",
        team_id=1,
    )
    games = [["nhl:nhl:201", at(-86400), 3, 2]]
    receipt = proof.issue(pub, at(0), resolved, games)
    assert receipt is not None
    stop = NOW.timestamp() + 1200
    contents = [at(0), stop, EVENT, PLAYER]
    stamp = wire.digest(["nhl-reprice-1", row["row_id"], pub, *contents])
    assert isinstance(stamp, str) and len(stamp) == 32

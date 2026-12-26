"""Keep the actual card coverage proof aligned with alternate-only board entries."""
import json
from types import SimpleNamespace
import pytest

import member_coverage as audit
import workspace_listings as w
from tests.test_market_ladders_1226 import slate, doc, PP, NOW, clock  # noqa: F401


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("ordinary", [True, False])
def test_exact_published_lead_has_a_card_but_siblings_do_not_count(sport, ordinary, monkeypatch):
    view = w.build(sport, None, slate(sport, ordinary), NOW)
    body = view["body"]
    lead, = json.loads(body)["records"]
    rid = lead["offer"]["offer_id"]
    key = (PP, rid)
    snap = dict(body=b'{}', gen=view["gen"], index={})
    card = doc(view, rid)
    assert card["record"]["offer"] == lead["offer"]
    assert bool(view["ladder_cards"]) is (not ordinary)
    grader = SimpleNamespace(_OUT={(sport,None):dict(body=body,src=body,id="unit")})

    def verify(at=NOW):
        proof = audit.bind(sport,snap,view,body,at,grader)
        if not proof:
            return None
        measured = audit.measure(sport,body,body,index=proof[2])
        return proof[2], measured["counts"].get("not_indexed",0)

    assert verify() == ((key,), 0)
    assert verify(view["stop"]) is None
    if ordinary:
        view["cards"].pop(key)
        assert verify() == ((), 1)
        return
    # A real alternate record exists, but this view no longer resolves it.
    group = view["ladders"].pop(rid)
    assert w.line(view, PP, rid) is None
    assert verify() == ((), 1)
    view["ladders"][rid] = b"[]"
    assert verify() == ((), 1)
    view["ladders"][rid] = group
    assert verify() == ((key,), 0)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    assert w.line(view, PP, rid) is None
    assert verify() == ((), 1)

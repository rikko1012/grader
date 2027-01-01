"""In-play adversarial checks. Synthetic provider data only, no calls."""
from contextlib import nullcontext
from datetime import datetime, timezone
import json

import pytest

import workspace_desk_live as live
import workspace_desk_poly as poly


NOW = 1_900_000_000_000
START = NOW - 2_700_000


def iso(ms):
    return datetime.fromtimestamp(ms/1000, timezone.utc).isoformat().replace("+00:00", "Z")


def offer(n, slug, kind="moneyline", **extra):
    return {"active": True, "closed": False, "archived": False, "acceptingOrders": True,
            "resolutionStatus": "active", "id": str(n), "conditionId": f"0x{n:064x}",
            "slug": slug, "gameStartTime": iso(START), "endDate": iso(START),
            "enableOrderBook": True, "sportsMarketType": kind, "question": f"Game {n} winner",
            "clobTokenIds": json.dumps([str(n*2), str(n*2+1)]),
            "outcomes": json.dumps(["Away", "Home"]), **extra}


def fixture(n=1):
    slug = f"nba-away{n}-home{n}-2030-03-17"
    return {"id": str(100+n), "gameId": n, "slug": slug, "ticker": slug, "seriesSlug": "nba-2030",
            "title": f"Away {n} vs. Home {n}", "live": True, "ended": False, "active": True,
            "archived": False, "closed": False, "score": "81-74", "period": "Q3", "elapsed": "03:53",
            "startTime": iso(START), "updatedAt": iso(NOW), "endDate": iso(START),
            "tags": [{"id": "745"}, {"id": "100639"}], "markets": [offer(n, slug)]}


def books(n=1, t=NOW):
    return [{"market": f"0x{n:064x}", "asset_id": str(n*2+offset), "timestamp": str(t),
             "bids": [{"price": "0.48", "size": "20"}], "asks": [{"price": "0.51", "size": "8"}]}
            for offset in (0, 1)]


def selected(row):
    return [m for _, markets in poly.select([row], "nba", NOW) for m in markets]


def test_gamma_end_date_is_not_a_lock_and_receipt_rejects_other_tokens():
    g = fixture()
    groups = poly.select([g], "nba", NOW)
    assert len(poly.attach(groups, list(reversed(books())), NOW)[0]["markets"]) == 1
    assert not poly.attach(groups, books(2), NOW)[0]["markets"]
    stale = books(t=NOW-poly.PRICE_MS)
    assert not poly.attach(groups, stale, NOW)[0]["markets"]


@pytest.mark.parametrize("field", ["expiresAt", "expiration"])
def test_explicit_market_expiry_clips_live_quote_before_generic_ttl(field):
    row = fixture()
    m = row["markets"][0]
    m.update(expiration=iso(NOW+8000), expiresAt=iso(NOW+6000))
    m[field] = iso(NOW+1000)
    groups = poly.select([row], "nba", NOW)
    assert poly.attach(groups, books(), NOW)[0]["markets"][0]["until"] == NOW+1000


@pytest.mark.parametrize("field", ["expiresAt", "expiration"])
def test_reused_discovery_never_renews_explicitly_expired_market(field):
    row = fixture()
    row["markets"][0][field] = iso(NOW+1000)
    groups = poly.select([row], "nba", NOW)
    assert not poly.attach(groups, books(t=NOW+1100), NOW+1200)[0]["markets"]


@pytest.mark.parametrize("suffix", ["", "-spread-home-4pt5"])
def test_gamma_nested_market_without_game_id_needs_matching_slug(suffix):
    a, b = fixture(1), fixture(2)
    assert a["startTime"] == b["startTime"]
    a["markets"][0]["slug"] = b["slug"] + suffix
    assert not selected(a)
    a["markets"][0]["slug"] = a["slug"] + suffix
    assert len(selected(a)) == 1


@pytest.mark.parametrize("kind", ["basketball_team_to_score_first", "basketball_game_race_to_points"])
def test_already_decided_markets_absent_while_exchange_still_accepts_orders(kind):
    row = fixture()
    row["markets"][0].update(sportsMarketType=kind, question="Away vs. Home: Race to 10 Points")
    assert not selected(row)


def test_direct_resolution_contradicts_old_active_marker():
    row = fixture()
    row["markets"][0].update(resolutionStatus="resolved")
    assert not selected(row)


def test_quarter_scope_and_duplicate_contract_tokens():
    row = fixture()
    row["markets"][0].update(sportsMarketType="q1_totals")
    assert not selected(row)
    row["markets"][0].update(sportsMarketType="q3_totals")
    assert len(selected(row)) == 1
    row["markets"].append(offer(2,row["slug"]+"-total-12pt5", kind="totals",
                                clobTokenIds=row["markets"][0]["clobTokenIds"]))
    assert not selected(row)


def test_players_and_winners_have_room_when_over_a_thousand_offers_compete():
    rows = [fixture(i) for i in range(1, 11)]
    for row in rows:
        for j in range(125):
            kind = ("spreads", "totals", "points", "assists", "team_totals")[j % 5]
            row["markets"].append(offer(row["gameId"]*1000+j, f'{row["slug"]}-{kind}-{j}', kind=kind))
    groups = poly.select(rows, "nba", NOW)
    pages = {}
    ids = set()
    assert len(groups) == 10
    for _, markets in groups:
        first = {m["kind"] for m in markets if m["page"] == 0}
        assert {"winner", "spread", "total", "player"} <= first
        for m in markets:
            assert m["id"] not in ids
            ids.add(m["id"])
            pages[m["page"]] = pages.get(m["page"], 0) + 1
    assert len(ids) == 1260 and max(pages.values()) <= poly.MAX_MARKETS
    assert max(pages) < poly.MAX_PAGES


class Immediate:
    """Simulate a fast network read finishing before the caller continues."""
    def __init__(self, target, args, **kwargs):
        self.run = lambda: target(*args)

    def start(self):
        self.run()


def source(monkeypatch):
    monkeypatch.setattr(live.membudget, "optional_turn", lambda *_: nullcontext(True))
    t = [NOW/1000+22]
    prior = poly.attach(poly.select([fixture()], "nba", NOW), books(t=NOW+22000), NOW+22000)
    assert len(prior[0]["markets"]) == 1

    def fetch(sport, *, offset, page, now):
        fresh = t[0] >= NOW/1000+33
        return dict(games=[] if fresh else prior, after=None, pages=1 if fresh else 2, delayed=False)

    return t, live._Source("polymarket", fetch, clock=lambda: t[0], spawn=Immediate)


def test_authoritative_empty_discovery_withdraws_sibling_quote_page(monkeypatch):
    t, reader = source(monkeypatch)
    reader._load(("nba", 0, 1))
    assert reader.read(("nba", 0, 1))["games"]
    t[0] = NOW/1000+33
    reader._load(("nba", 0, 0))
    assert not reader.read(("nba", 0, 0))["games"]
    assert not reader.read(("nba", 0, 1))["games"]


def test_fast_completed_read_does_not_return_already_replaced_prices(monkeypatch):
    t, reader = source(monkeypatch)
    reader._load(("nba", 0, 0))
    t[0] = NOW/1000+38
    response = reader.read(("nba", 0, 0))
    assert not reader.recent[("nba", 0, 0)]["games"]
    assert not response["games"]

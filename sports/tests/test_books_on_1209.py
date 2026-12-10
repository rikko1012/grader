"""books-on-1209 (owner 2026-12-09: "Turn on all these we are partnered with all DFS & sports books").

1. Settlement: no direct book feed is ever settled - settles_here reads books/bridge.DIRECT, so Bovada (missing from the old
   hand-written list: its quotes settled under "book house rules (unverified)") is now handled like FanDuel / BetRivers /
   Unibet AU / PointsBet AU / Hard Rock. Pick'em, Kalshi and Polymarket offers settle exactly as before.
2. Hard Rock collected but NOT counted (SPORTS_HARDROCK on, SPORTS_HARDROCK_COUNT off): the board row's market chance
   (c), every quote's market chance (at) and every quote's signal (x) are identical to the row without any Hard Rock
   quote - only its own book-list entry is added.

SPORTS_HARDROCK is off by default since hardrock-1210 (its API answers the Render service HTTP 403). The Hard Rock tests here
put Hard Rock quotes in explicitly - the state SPORTS_HARDROCK=1 collects - so they still describe the books-on-1209
behaviour that SPORTS_HARDROCK=1 restores; SPORTS_HARDROCK_COUNT stays the separate counting switch."""
import pytest

from sports import board_view, market_view, settlement, worker
from sports.books import SOURCES, bridge
from sports.contracts import SideQuote
from sports.tests import helpers as h


def test_every_direct_book_and_relay_is_never_settled_and_targets_still_are():
    assert "bovada" in bridge.DIRECT
    for plat in bridge.DIRECT + ("oddsapi:draftkings", "oddspapi:betmgm", "oddsapi:hardrockbet"):
        assert worker.settles_here(h.offer(platform=plat, oid=f"{plat}:1")) is False, plat
    for plat in ("prizepicks", "underdog", "kalshi", "polymarket"):
        assert worker.settles_here(h.offer(platform=plat, oid=f"{plat}:1")) is True, plat
    assert worker.settles_here(h.offer(player_id=None)) is False                    # unresolved player: as before


def test_bovada_has_no_settlement_rule_so_it_was_settled_unverified_before():
    """Why the gap mattered: settlement has no Bovada rule, so a Bovada quote that reached settle_offer was recorded under the
    unverified fallback. settle_league's candidate list now leaves it out (settles_here)."""
    bv = h.offer(platform="bovada", oid="bovada:1", variant="main",
                 sides=(SideQuote("over", True, "decimal", price=1.9), SideQuote("under", True, "decimal", price=1.9)))
    assert "bovada" not in settlement.SETTLE_RULES
    out = settlement.settle_offer(bv, {"pts": h.stat()}, h.event(status="final"), "2026-10-24T04:00:00Z")
    assert out and all(s.rule_version == "book house rules (unverified)" for s in out)
    assert worker.settles_here(bv) is False
    src = open(worker.__file__, encoding="utf-8").read()
    assert "if settles_here(o)]" in src and '"unibet_au", "pointsbet_au", "hardrockbet"))]' not in src


def _q(platform, line, over, under, variant="standard", rid=None):
    return {"platform": platform, "line": line, "variant": variant, "availability": "open", "record_id": rid or platform,
            "sides": [{"side": "over", "offered": True, "price_format": "decimal", "price": over},
                      {"side": "under", "offered": True, "price_format": "decimal", "price": under}],
            "last_seen_at": "2026-12-09T17:59:00Z"}


@pytest.mark.parametrize("variant", ["standard", "main", "ladder_rung"])
def test_a_one_line_hard_rock_market_is_exact_line_evidence_only_when_counted(monkeypatch, variant):
    """A Hard Rock market listing one line is stored as a STANDARD quote (hardrock.parse_props), which bd-1204 / ue-1204's
    exact-line reader would accept. Collected-not-counted: exactly as if it were not stored. Counted: one more family."""
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT", raising=False)
    now = "2026-12-09T18:00:00Z"
    target = {"platform": "prizepicks", "line": 54.5, "record_id": "t"}
    fd = _q("fanduel", 54.5, 1.91, 1.91)
    hrq = _q("hardrockbet", 54.5, 1.40, 3.00, variant=variant)
    for others in ([], [fd]):
        assert board_view.exact_line_books(target, others + [hrq], now, "nfl") == board_view.exact_line_books(target, others, now, "nfl")
    x_args = ("nfl", "rush_yds", 0.75, 0.25, 70.0, 54.5, None)
    books_with = board_view.exact_line_books(target, [fd, hrq], now, "nfl")
    books_without = board_view.exact_line_books(target, [fd], now, "nfl")
    for hold in ("0", "1"):                                                    # bd-1204 off (live default) and on
        monkeypatch.setenv("SPORTS_BOOKS_HOLD", hold)
        assert board_view.quote_x(*x_args, platform="prizepicks", books=books_with) == \
            board_view.quote_x(*x_args, platform="prizepicks", books=books_without)
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", "1")
    counted = board_view.exact_line_books(target, [fd, hrq], now, "nfl")
    if variant == "ladder_rung":
        assert counted == books_without                                       # rungs never: unchanged rule
    else:
        assert counted["n"] == 2 and set(counted["families"]) == {"fanduel", "hardrockbet"}


def _book(platform, oid, line=20.5, over=1.80, under=2.05, variant="main"):
    sides = (SideQuote("over", True, "decimal", price=over), SideQuote("under", True, "decimal", price=under))
    return h.offer(platform=platform, oid=oid, line=line, variant=variant, sides=sides, observed_at=h.T0)


@pytest.mark.parametrize("hr_over,hr_under", [(2.0, 1.80), (1.6, 2.4), (1.95, 1.87)])
def test_collected_not_counted_leaves_c_at_and_signal_identical(monkeypatch, hr_over, hr_under):
    monkeypatch.setitem(SOURCES, "hardrockbet", {"key_env": None, "verified": True, "consensus": False})
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT", raising=False)
    pp, ud = h.offer(line=20.5), h.offer(platform="underdog", oid="ud:1", line=20.5)
    fd, bv = _book("fanduel", "fd:1"), _book("bovada", "bv:1", over=1.85, under=1.98)
    rungs = [_book("hardrockbet", f"hr:{x}", line=x, over=hr_over, under=hr_under, variant="ladder_rung") for x in (19.5, 20.5)]
    now = "2026-10-23T20:05:00Z"

    def view(extra):
        its = [(f"rid:{o.platform}:{o.offer_id}", o, {"last_seen_at": o.observed_at}) for o in (pp, ud, fd, bv, *extra)]
        return market_view.row_view([(its[0][0], pp), (its[1][0], ud)], its, h.event(), now, "nba", 0.0)
    base, with_hr = view(()), view(rungs)
    assert with_hr["c"] == base["c"] and with_hr["at"] == base["at"] and with_hr["l"] == base["l"]
    hb = [b for b in with_hr["bk"] if b["p"] == "hardrockbet"]
    assert len(hb) == 1 and hb[0]["in"] is False and hb[0]["why"]                     # shown with its reason, not counted
    assert [b for b in with_hr["bk"] if b["p"] != "hardrockbet"] == base["bk"]
    for rid in ("rid:prizepicks:pp:1", "rid:underdog:ud:1"):
        mk_b, mk_h = board_view.market_at(base, rid, 20.5), board_view.market_at(with_hr, rid, 20.5)
        assert mk_b == mk_h
        for po in (0.30, 0.48, 0.62, 0.80):
            xb = board_view.quote_x_base("nfl", "rec_yds", po, 1 - po, 20.0 + 2 * po, 20.5, mk_b, platform="prizepicks")
            xh = board_view.quote_x_base("nfl", "rec_yds", po, 1 - po, 20.0 + 2 * po, 20.5, mk_h, platform="prizepicks")
            assert xb == xh
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", "1")                                # the separate switch: now it counts
    counted = view(rungs)
    assert counted["c"]["used"] == ["bovada", "fanduel", "hardrockbet"] and counted["c"] != base["c"]

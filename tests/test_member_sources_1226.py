"""Normalized, read-only pick'em reconciliation. No feed or disk fixtures required."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

import pytest

from member_sources_1226 import reconcile
import workspace_listings as listings
import workspace_expansion as expansion


NOW = 1798266400
PP, UD = "prizepicks", "underdog"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def sample(sport="nba", book=UD):
    at = NOW - 12.5
    if sport in ("nba", "nfl"):
        raw = ["10", NOW + 3000, "3", "25", "A Player", "DAL", "PHX", "G",
               "points", "Points", "full_game", 9.5, True if book == PP else 1.2, None, 0]
        src = dict(books=[dict(v=1, book=book, league=sport, at=at, rows=[raw])])
        _, row, _ = listings._record(sport, book, at, raw, {}, None, NOW)
    else:
        raw = dict(sport=sport, platform=book, offer_id="10", revision="v1", event_id="3",
                   player_id="25", player="A Player", label="A Stat", match="A match",
                   scope="full_game", stat="goals", start=iso(NOW + 3600), observed_at=iso(at),
                   line=1.5, sides={"under": {"multiplier": 1.05 if book == UD else None}},
                   variant="standard" if book == PP else "balanced")
        src = dict(sport=sport, sources={book: dict(ok=True, checked_at=iso(at))}, offers=[raw])
        rid = "e-" + hashlib.sha256(b"10").hexdigest()[:24]
        row = dict(sport=sport, market=dict(stat=raw["stat"], period=raw["scope"]),
                   offer=dict(platform=book, offer_id=rid, revision="v1", line=raw["line"], seen_at=iso(at),
                              over=dict(offered=False, payout=None),
                              under=dict(offered=True, payout=raw["sides"]["under"]["multiplier"])))
    return src, dict(sport=sport, records=[row]), raw, row


def report(src, board, book=UD, now=NOW):
    return reconcile(board["sport"], src, board, now)["books"][book]


@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "tennis"])
@pytest.mark.parametrize("book", [PP, UD])
def test_exact_inventory_terms_pure_and_bounded(sport, book):
    src, board, _, _ = sample(sport, book)
    before = deepcopy((src, board))
    result = reconcile(sport, src, board, NOW)
    assert result["upstream_total"] is None
    data = result["books"][book]
    assert data["member_rows"] == data["source_rows"] == data["counts"]["fresh_match"] == 1
    assert data["oldest_member_s"] == data["oldest_source_quote_s"] == 12.5
    assert data["markets"][0]["period"] == "full_game"
    assert result["books"][UD if book == PP else PP]["source_rows"] is None
    assert (src, board) == before
    assert "A Player" not in json.dumps(result, allow_nan=False)


def test_primary_public_id_independent_revision_and_alias_collision():
    src, board, raw, row = sample()
    primary = deepcopy(row)
    primary["offer"].update(offer_id=listings._base_id(UD, raw[0]), revision="primary")
    board["records"] = [primary]
    assert report(src, board)["counts"]["same_terms"] == 1
    board["records"].append(row)
    counts = report(src, board)["counts"]
    assert counts["unverified_ambiguous"] == 1 and not counts.get("matched")
    board["records"].pop()
    src["books"][0]["rows"].append(raw)
    assert report(src, board)["counts"]["unverified_ambiguous"] == 2


@pytest.mark.parametrize("sport", ["nfl", "soccer"])
def test_line_scope_revision_payout_and_both_side_changes(sport):
    src, board, _, rec = sample(sport)
    q = rec["offer"]
    q.update(line=8.0, revision="other", seen_at=iso(NOW - 100))
    rec["market"].update(period="second_half")
    q["over"] = dict(offered=not q["over"]["offered"], payout=2.0)
    q["under"] = dict(offered=not q["under"]["offered"], payout=3.0)
    data = report(src, board)
    c = data["counts"]
    assert data["max_skew_s"] == 87.5 and c["later_source"] == c["changed"] == c["matched"] == 1
    assert c["changed_revision"] == c["changed_market"] == c["changed_line"] == 1
    assert c["changed_over_offered"] == c["changed_under_offered"] == 1
    assert c["changed_over_payout"] == c["changed_under_payout"] == 1
    assert not c.get("fresh_match")


@pytest.mark.parametrize("sport", ["nba", "tennis"])
def test_unseen_ids_do_not_join_by_name_or_line(sport):
    src, board, _, rec = sample(sport)
    rec["offer"]["offer_id"] = "different"
    c = report(src, board)["counts"]
    assert c["missing"] == c["member_only"] == 1 and not c.get("matched")
    result = reconcile(sport, src, None, NOW)["books"][UD]
    assert result["member_rows"] is None and result["counts"]["no_board"] == 1
    assert report(None, board)["counts"]["uncompared_member"] == 1


@pytest.mark.parametrize("age,health", [(224.99, "fresh"), (225, "retained"), (900, "expired"), (-1, "future")])
def test_listed_retention_and_earlier_lock(monkeypatch, age, health):
    monkeypatch.setenv("SCOUT_LISTED_KEEP", "1")
    src, board, raw, rec = sample()
    src["books"][0]["at"] = NOW - age
    rec["offer"]["seen_at"] = iso(NOW - age)
    data = report(src, board)
    assert data["state"] == health and data["counts"]["member_" + health] == 1
    assert data["counts"].get("fresh_match", 0) == int(age < 225 and age >= 0)
    raw.append(NOW)
    assert report(src, board)["counts"]["excluded_locked"] == 1


@pytest.mark.parametrize("age,health", [(299.99999, "fresh"), (300, "expired"), (-0.1, "future")])
def test_expansion_quote_age_and_incomplete_reads(age, health):
    src, board, raw, rec = sample("soccer", PP)
    rec["offer"]["seen_at"] = raw["observed_at"] = iso(NOW - age)
    raw["source_updated_at"] = iso(NOW - 30000)
    data = report(src, board, PP)
    assert data["counts"]["member_" + health] == 1
    assert bool(data["counts"].get("fresh_match")) == (health == "fresh")
    src["sources"][PP] = dict(ok=False, carried=True)
    data = report(src, board, PP)
    assert data["state"] == "carried" and not data["counts"].get("fresh_match")


def test_alternates_and_unsupported_variants_do_not_claim_standard_coverage():
    src, board, raw, rec = sample("soccer", PP)
    src.update(omitted_offers=3)
    src["offers"].extend([dict(raw, variant="demon"), dict(raw, variant="goblin"),
                          dict(raw, variant="unrecognized"), dict(raw, start=iso(NOW))])
    board["records"].append(dict(rec, price_ladder_only=True))
    result = reconcile("soccer", src, board, NOW)
    c = result["books"][PP]["counts"]
    assert result["omitted_offers"] == 3 and c["excluded_alternate"] == 2
    assert c["excluded_locked"] == c["unverified_unsupported_variant"] == 1
    assert c["source"] == c["eligible"] + c["excluded"] + c["unverified"]
    assert c["ladder_only_member"] == c["matched"] == 1 and not c.get("member_only")


def test_market_scope_counts_and_invalid_source_are_separate():
    src, board, row, _ = sample()
    other = list(row)
    other[0], other[10] = "another", "q1"
    src["books"][0]["rows"].extend([other, None, [], ["broken"]])
    data = report(src, board)
    assert data["counts"]["unverified_invalid"] == 3
    assert len(data["markets"]) == 3
    assert next(a for a in data["markets"] if a["period"] == "q1")["counts"]["missing"] == 1
    src["books"][0]["league"] = "nfl"
    assert report(src, board)["source_rows"] is None


def test_fixture_binding_and_empty_feed(monkeypatch):
    src, board, _, _ = sample("tennis")
    monkeypatch.setattr(expansion, "_fixture_clock", lambda *args: None)
    assert report(src, board)["counts"]["excluded_fixture_guard"] == 1
    src["offers"] = []
    assert report(src, board)["source_rows"] == 0
    src.pop("sources")
    assert report(src, board)["source_rows"] is None
    with pytest.raises(ValueError):
        reconcile("other", src, board, NOW)

"""Non-executable cross-book note. No data from an alternate may change a slip."""
from copy import deepcopy
from datetime import timedelta

import pytest
import entry_comparison as ec
import slip_quality as sq
from tests.test_slip_quality import NOW, rec


def rows():
    output = []
    for book in ("prizepicks", "underdog"):
        for i, (name, side) in enumerate((("Tola", "over"), ("Arlo", "under")), 1):
            r = rec(name, f"hltv:{120+i}", .6, book=book, side=side, line=19.5)
            r["player"].update(id=i, opponent=f"other{i}")
            r["event"].update(id_kind="canonical")
            r["offer"].update(seen_at=NOW.isoformat(), revision="o")
            r["scout"].update(forecast_at=NOW.isoformat(), read_rev="s")
            output.append(r)
    return output


def draft(records):
    pool = sq.pool(records, now=NOW)[0]
    ec.attach(pool, records)
    result = sq.build(pool, dict(platform="prizepicks", entry_type="power", size=2, count=1))
    return result["slips"][0], pool


def test_matched_tables_preserve_generation_and_offer_records():
    records = rows()
    before = deepcopy(records)
    slip, pool = draft(records)
    saved = deepcopy((slip, pool))
    note = ec.compare(slip, pool, NOW)["note"]
    assert "At build time" in note and "Same two lines" in note and "Underdog" in note
    assert "3.5× vs 3×" in note and "Confirm both payouts in-app." in note
    assert records == before and saved == (slip, pool)


def test_easier_on_both_and_no_switch_to_a_lower_table():
    records = rows()
    records[2]["offer"]["line"] = 18.5
    records[3]["offer"]["line"] = 20.5
    slip, pool = draft(records)
    note = ec.compare(slip, pool, NOW)["note"]
    assert "Tola Over 19.5 → 18.5" in note and "Arlo Under 19.5 → 20.5" in note
    reverse = sq.build(pool, dict(platform="underdog", entry_type="standard", size=2, count=1))["slips"][0]
    assert ec.compare(reverse, pool, NOW) is None


@pytest.mark.parametrize("field,value", [
    ("offer.line", 20.5), ("offer.line", 19), ("offer.under.offered", False),
    ("offer.over.payout", None), ("offer.over.payout", 1.2), ("offer.promotional", True),
    ("offer.revision", None), ("offer.seen_at", None), ("offer.seen_at", "bad"),
    ("offer.seen_at", NOW.replace(tzinfo=None).isoformat()),
    ("offer.seen_at", (NOW + timedelta(seconds=1)).isoformat()),
    ("offer.seen_at", (NOW - timedelta(seconds=301)).isoformat()),
    ("scout.forecast_at", (NOW - timedelta(seconds=901)).isoformat()),
    ("scout.forecast_at", (NOW + timedelta(seconds=1)).isoformat()),
    ("scout.projection", 25.5), ("scout.model_version", "other"), ("scout.units", 0),
    ("scout.side", "under"), ("scout.p_push", .001), ("scout.hold", True),
    ("scout.validation.kind", "other"), ("player.id", 88), ("player.key", "unknown"),
    ("player.opponent", "unknown"), ("player.team", "wrong"), ("market.period", "map1"),
    ("market.stat", "hs"), ("market.line_type", "demon"), ("event.id", "hltv:3"),
    ("event.id_kind", "derived"), ("event.start_utc", (NOW + timedelta(hours=4)).isoformat()),
    ("event.lock_utc", (NOW + timedelta(hours=2)).isoformat()),
])
def test_reject_changing_only_one_other_book_leg(field, value):
    records = rows()
    path = field.split(".")
    obj = records[2]
    for k in path[:-1]:
        obj = obj[k]
    obj[path[-1]] = value
    assert ec.compare(*draft(records), NOW) is None


def test_missing_ambiguous_and_noncomparable_drafts():
    records = rows()
    slip, pool = draft(records)
    assert ec.compare(slip, pool + [deepcopy(pool[0])], NOW) is None
    assert ec.compare(slip, pool[1:], NOW) is None
    assert ec.compare(slip, pool, NOW + timedelta(minutes=6)) is None
    assert ec.compare({**slip, "entry_type": "flex"}, pool, NOW) is None
    assert ec.compare({**slip, "payout": None}, pool, NOW) is None
    assert ec.compare({**slip, "legs": slip["legs"][:1]}, pool, NOW) is None
    assert ec.compare({}, [], NOW) is None
    assert ec.compare(slip, pool, None) is None
    records[0]["offer"]["under"]["offered"] = False
    assert ec.compare(*draft(records), NOW) is None
    lone = sq.pool(rows(), now=NOW)[0]
    assert ec.compare(slip, lone, NOW) is None

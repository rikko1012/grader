"""NFL Price check through the actual sheet, member cut and exact draft recheck."""
import copy
import json

import pytest

import workspace_books as wb
import workspace_live_prices as live
import workspace_markets as wm
from workspace_price_slips import DraftRefused, draft

NOW = 1798255320
EVENT, PLAYER = "nfl:espn:1", "nfl:player:espn:1"
PROP = EVENT, "player1", "rec", "full_game"
FD = "fanduel"
HR = "hardrockbet"
BR = "betrivers"


def quote(book, over, under, age=11, **more):
    return dict(platform=book, over=over, under=under, line=2.5, seen_at=wb._iso(NOW-age), variant="main", **more)


@pytest.fixture
def sheet(monkeypatch):
    monkeypatch.setattr(wm, "direct_pickem", lambda: ())
    monkeypatch.setattr(wm, "model_released", lambda *a: False)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_WB_EV_ADV", "1")

    def read(*extra, overrides=None, active=None, reverse=False, now=NOW):
        recs, idx = [], {}
        for b, ov, un in ((FD, 2.12, 1.78), (BR, 1.9, 1.9), (HR, 1.9, 1.9)):
            x = dict(p=b, rid="id", rev="r1", e=EVENT, pkey=PROP[1], pid=PLAYER, st="rec", scope="full_game",
                     variant="main", l=2.5, start=wb._iso(NOW+4000))
            offer = dict(platform=b, offer_id="id", revision="r1", line=2.5, seen_at=wb._iso(NOW-11),
                         over=dict(price=ov, offered=True), under=dict(price=un, offered=True))
            offer.update((overrides or {}).get(b, {}))
            r = dict(sport="nfl", event=dict(id=EVENT, start_utc=x["start"], label="Match"),
                     market=dict(stat="rec", period=x["scope"]), offer=offer,
                     player=dict(key=x["pkey"], id=PLAYER, name="Example", team="T1"))
            if b == BR:
                r["event"].update((overrides or {}).get("event", {}))
            x["rec"] = json.dumps(r)
            idx[b, "id"] = x
            recs.append(r)
        for i, q in enumerate(extra):
            idx["prizepicks", str(i)] = dict(x, p="prizepicks", books=([q], []))
        if reverse:
            recs.reverse()
            idx = dict(reversed(list(idx.items())))
        snap = {"index": idx, "props": {PROP: list(idx)}}
        before = copy.deepcopy((snap, recs))
        monkeypatch.setattr(wb, "records", lambda *args: (recs, snap))
        monkeypatch.setattr(live, "active", lambda *args: active or {})
        raw = wm.sheet(None, "nfl", now)
        assert before == (snap, recs)
        return wm.for_member(json.dumps({"sports": {"nfl": raw}, "as_of": wb._iso(now)}), {"nfl": True})

    return read


def over(doc):
    return next(r for r in doc["sports"]["nfl"]["ev"] if r["book"] == FD and r["side"] == "over")


def play(doc, now):
    return draft(doc, "ev", over(doc)["leg_id"], "fanduel:over", 10, now=now, expected=[[FD, "over", 2.12]])


@pytest.mark.parametrize("book", [FD, BR, HR])
@pytest.mark.parametrize("reverse", [True, False])
def test_target_and_each_reference_retire_on_exact_clock_even_in_a_saved_cut(sheet, book, reverse):
    end = NOW + 2
    d = sheet(overrides={book: dict(expires_at=wb._iso(end))}, reverse=reverse)
    row = over(d)
    assert row["p_cal"] == .5 and row["families"] == [HR, "kambi"]
    assert row["expires_at" if book == FD else "consensus_until"] == wb._iso(end)
    assert wm._row_end(row, False, 1800) == end
    assert play(d, end-.001)["slips"][0]["odds"] == 2.12
    with pytest.raises(DraftRefused) as err:
        play(d, end)
    assert err.value.reason == "stale"
    data = d["sports"]["nfl"]
    assert next(r for r in data["comparisons"] if r["book"] == book)["expires_at"] == wb._iso(end)
    assert next(q for q in data["pricing"]["markets"][0]["quotes"] if q["book"] == book)["expires_at"] == wb._iso(end)
    wm._retire_closed(d, end)
    assert not data["ev"]


def test_arb_both_legs_and_earlier_lock_including_cache_and_recheck(sheet):
    d = sheet(overrides={FD: dict(expires_at=wb._iso(NOW+7)), "event": dict(lock_utc=wb._iso(NOW+3))})
    pair = d["sports"]["nfl"]["arbitrage"][0]
    assert pair["expires_at"] == wb._iso(NOW+3)
    assert [l["expires_at"] for l in pair["legs"]] == [wb._iso(NOW+7), wb._iso(NOW+3)]
    args = d, "arb", pair["leg_id"], "fanduel,betrivers", 100
    assert len(draft(*args, now=NOW+2)["slips"]) == 2
    assert wm._row_end(pair, True, 300) == NOW+3
    for partial in (False, True):
        if partial:
            pair.pop("expires_at")
        with pytest.raises(DraftRefused):
            draft(*args, now=NOW+3)


@pytest.mark.parametrize("deadline", [0, "bad", False, float("nan"), float("inf"), NOW, NOW-86400])
def test_expired_and_invalid_source_deadlines_suppress_the_older_relay(sheet, deadline):
    d = sheet(quote("espn:hardrockbet", 1.9, 1.9, age=30), overrides={HR: dict(expires_at=deadline)})
    assert not d["sports"]["nfl"]["ev"]


@pytest.mark.parametrize("reverse", [False, True])
def test_tied_conflict_cannot_be_overwritten_by_a_matching_third_copy(sheet, reverse):
    for book in (HR, "oddsapi:hardrockbet"):
        d = sheet(quote(book, 2.2, 1.7), quote(book, 1.9, 1.9), reverse=reverse)
        assert not d["sports"]["nfl"]["ev"]
        assert all(r["book"] == FD or r["book"] == BR for r in d["sports"]["nfl"]["comparisons"])


def test_relay_replaces_both_target_and_reference_as_whole_revisions(sheet):
    assert not sheet(quote("oddsapi:hardrockbet", None, 1.90, age=10))["sports"]["nfl"]["ev"]
    d = sheet(quote("oddsapi:fanduel", 1.8, 2.10, age=10))
    assert [(r["book"], r["side"], r["odds"]) for r in d["sports"]["nfl"]["ev"]] == [("oddsapi:fanduel", "under", 2.10)]
    assert not d["sports"]["nfl"]["arbitrage"]
    saved = sheet()
    with pytest.raises(DraftRefused):
        draft(d, "ev", over(saved)["leg_id"], "fanduel:over", 10, now=NOW)


def test_unchanged_quotes_keep_exact_prices_no_duplicate_votes_and_original_deadline(sheet):
    a = sheet()
    assert play(a, NOW+4)["slips"][0]["odds"] == 2.12
    assert wb._ts(over(a)["consensus_until"]) == NOW+589
    for age in (11, 125):
        b = sheet(quote("oddsapi:fanduel", 2.12, 1.78, age), quote("espn:betrivers", 1.9, 1.9, age))
        assert over(a) == over(b)
    # Kambi is a distinct family from Hard Rock, even with identical odds.
    b = sheet(quote("unibet_au", 1.9, 1.9, 2), overrides={HR: dict(closed=True)})
    assert not b["sports"]["nfl"]["ev"]
    assert not sheet(overrides={HR: dict(seen_at=wb._iso(NOW-600))})["sports"]["nfl"]["ev"]
    assert not sheet(overrides={HR: dict(seen_at=wb._iso(NOW+1))})["sports"]["nfl"]["ev"]


def test_only_newer_live_revision_can_release_an_expired_quote(sheet):
    replaced = [PLAYER, "rec", "full_game", 2.5, 1.9, 1.9, "main"]
    def read(age, rows):
        return sheet(quote("oddsapi:hardrockbet", 1.9, 1.9, 20), overrides={HR: dict(expires_at=NOW+2)},
                     active={(HR, EVENT): (NOW-age, rows)})
    assert wb._ts(over(read(11, [replaced]))["consensus_until"]) == NOW+2
    assert wb._ts(over(read(5, [replaced]))["consensus_until"]) == NOW+589
    assert not read(4, [])["sports"]["nfl"]["ev"]
    assert not read(11, [[*replaced[:4], 1.8, 2.0, "main"]])["sports"]["nfl"]["ev"]


@pytest.mark.parametrize("field,value", [
    ("expires_at", float("nan")), ("consensus_until", float("inf")), ("lock_utc", "bad"),
    ("as_of", NOW+1), ("seen_at", NOW+1), ("expires_at", NOW*1000), ("start_utc", 0),
])
def test_draft_refuses_invalid_and_mismatched_clocks_even_if_price_is_unchanged(sheet, field, value):
    doc = sheet()
    (doc if field == "as_of" else over(doc))[field] = value
    with pytest.raises(DraftRefused):
        play(doc, NOW+2 if field == "seen_at" else NOW)


def test_compact_shorter_deadline_wins_on_an_identical_revision(sheet):
    q = quote("oddsapi:hardrockbet", 1.9, 1.9, expires_at=wb._iso(NOW+1))
    assert wb._ts(over(sheet(q))["consensus_until"]) == NOW+1
    assert not sheet(q, now=NOW+2)["sports"]["nfl"]["ev"]

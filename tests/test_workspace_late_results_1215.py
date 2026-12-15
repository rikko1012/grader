"""Offline rechecks on expired receipt watches using the real append-only store."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

import workspace_store as ws

START = datetime(2026, 1, 1, tzinfo=UTC)
LATE = START + timedelta(days=61)
BOOK = "underdog"


@pytest.fixture
def store(tmp_path):
    s = ws.Store(tmp_path / "late.db")
    yield s
    s.close()


def row(i, sport="cs2", side="over"):
    ref = {
        "league": sport,
        "platform": BOOK,
        "offer_id": f"o{i}",
        "line": 20.5,
        "side": side,
        "team": "XYZ",
        "multiplier": None,
    }
    r = {
        "receipt_id": f"r{i}",
        "slip_id": f"s{i}",
        "leg_no": 0,
        "member": f"m{i}",
        "tracked_at": ws.iso(START),
        "sport": sport,
        "platform": BOOK,
        "row_id": f"o{i}",
        "offer_rev": "a",
        "side": side,
        "line": 20.5,
        "line_type": "standard",
        "forecast_id": i,
        "match_slug": f"hltv-{i}",
        "match_key": f"hltv:{i}",
        "nick": f"n{i}",
        "prop": "kills",
        "scope": "12",
        "start_utc": ws.iso(START + timedelta(hours=1)),
        "payload": {},
    }
    if sport == "cs2":
        r["pick_id"] = i
    else:
        r.update(
            row_id="s-" + hashlib.sha256(f"{BOOK}|o{i}".encode()).hexdigest()[:24],
            settle_key=f"{sport}|{BOOK}|o{i}|{side}|20.5",
            settle_ref=ref,
        )
    return r


def track(s, r):
    sl = {k: r[k] for k in ("slip_id", "member", "platform", "tracked_at")}
    assert s.track(dict(sl, sports=[r["sport"]]), [r])["ok"]


def query(s, sql):
    with s.reader() as con:
        return [tuple(x) for x in con.execute(sql)]


def timeline(s):
    return query(
        s,
        "SELECT receipt_id, revision, result, actual, supersedes FROM settlements ORDER BY receipt_id,revision",
    )


def pick(i, actual=25):
    return {
        "id": i,
        "book": BOOK,
        "prop": "kills",
        "scope": "12",
        "line": 20.5,
        "match_slug": f"hltv-{i}",
        "player": f"n{i}",
        "status": "open" if actual is None else "settled",
        "actual": actual,
        "actual_maps": None,
        "result": None,
        "settled_at": None,
    }


def answer(value):
    return {
        "result": "hit" if value > 20.5 else "miss",
        "actual": value,
        "source": "fixture",
        "final": True,
        "mark": f"v{value}",
    }


def test_already_pruned_cs2_follow_exact_history_across_restart(store, monkeypatch):
    track(store, row(1))
    track(store, row(2, side="under"))
    before = query(store, "SELECT * FROM receipts")
    store.submit(lambda c: c.execute("DELETE FROM pick_watch"))
    store.close()
    data = {1: pick(1), 2: pick(2)}
    s = ws.Store(store.path)
    monkeypatch.setattr(s, "_read_picks", lambda ids: {n: data[n] for n in ids if n in data})
    try:
        assert s.settle_once(LATE)["first"] == 2
        assert timeline(s) == [("r1", 1, "hit", 25, None), ("r2", 1, "miss", 25, None)]
        assert s.settle_once(LATE)["seen"] == 0
        data.clear()
        assert s.settle_once(LATE)["corrected"] == 0
        data[1] = pick(1, None)
        assert s.settle_once(LATE)["corrected"] == 1
        data[1] = pick(1, 14)
        assert s.settle_once(LATE)["corrected"] == 1
        assert timeline(s) == [
            ("r1", 1, "hit", 25, None),
            ("r1", 2, "reopened", None, 1),
            ("r1", 3, "miss", 14, 2),
            ("r2", 1, "miss", 25, None),
        ]
        assert query(s, "SELECT * FROM receipts") == before
        assert not query(s, "SELECT * FROM pick_watch")
    finally:
        s.close()


def test_missed_cs2_while_active_then_late_settlement_and_correction(store, monkeypatch):
    track(store, row(1))
    source = pick(1, None)
    monkeypatch.setattr(store, "_read_picks", lambda ids: {1: source} if 1 in ids else {})
    store.settle_once(LATE)
    assert not query(store, "SELECT * FROM pick_watch")
    assert not timeline(store)
    source.update(actual=29, status="settled")
    assert store.settle_once(LATE)["first"] == 1
    source.update(actual=19)
    assert store.settle_once(LATE)["corrected"] == 1
    assert timeline(store) == [("r1", 1, "hit", 29, None), ("r1", 2, "miss", 19, 1)]


@pytest.mark.parametrize(
    "mismatch",
    [
        {"id": 2},
        {"book": "prizepicks"},
        {"match_slug": "hltv-8"},
        {"scope": "1"},
        {"line": 15},
        {"player": "other"},
        {"prop": "hs"},
    ],
)
def test_cs2_never_substitutes_a_sibling(store, monkeypatch, mismatch):
    track(store, row(1))
    store._prune(LATE)
    source = dict(pick(1), **mismatch)
    monkeypatch.setattr(store, "_read_picks", lambda ids: {1: source})
    assert store.settle_once(LATE)["first"] == 0
    source.update(pick(1))
    assert store.settle_once(LATE)["first"] == 1


def test_non_cs2_preserves_the_original_reference_through_outage_and_restart(store):
    r = row(1, "nba")
    track(store, r)
    before = query(store, "SELECT * FROM receipts")

    def down(watch):
        raise RuntimeError("fixture outage")

    store.sources = {"nba": down}
    store.settle_once(LATE)
    assert "nba" in store.settle_sport_failing
    assert not query(store, "SELECT * FROM leg_watch")
    store.close()
    s = ws.Store(store.path)
    seen = []
    value = 29

    def source(watch):
        seen.extend(w["ref"] for w in watch)
        return {w["settle_key"]: answer(value) for w in watch}

    try:
        s.sources = {"nba": source}
        assert s.settle_once(LATE)["first"] == 1
        assert seen == [r["settle_ref"]]
        assert s.settle_once(LATE)["seen"] == 0
        value = 14
        assert s.settle_once(LATE)["corrected"] == 1
        assert timeline(s) == [("r1", 1, "hit", 29, None), ("r1", 2, "miss", 14, 1)]
        assert query(s, "SELECT * FROM receipts") == before
        assert not query(s, "SELECT * FROM leg_watch")
    finally:
        s.close()


def test_settled_at_day_1_still_corrected_past_day_61(store):
    track(store, row(1, "nfl"))
    value = 26
    store.sources = {"nfl": lambda watch: {w["settle_key"]: answer(value) for w in watch}}
    assert store.settle_once(START + timedelta(days=1))["first"] == 1
    store.settle_once(START + timedelta(days=22))
    assert not query(store, "SELECT * FROM leg_watch")
    value = 17
    assert store.settle_once(LATE)["corrected"] == 1
    assert timeline(store) == [("r1", 1, "hit", 26, None), ("r1", 2, "miss", 17, 1)]


def test_pruned_reference_lost_before_upgrade_is_not_rebuilt_from_a_key(store):
    track(store, row(1, "nba"))
    store.submit(lambda c: c.execute("DELETE FROM leg_watch"))
    store.sources = {"nba": lambda watch: pytest.fail("no reference saved")}
    assert store.settle_once(LATE)["first"] == 0


def test_late_reader_rotation_stays_inside_existing_budget(store):
    for i in range(12):
        track(store, row(i + 1, "nba"))
    store._prune(LATE)
    for i in range(12, 24):
        track(store, dict(row(i + 1, "nba"), tracked_at=ws.iso(LATE)))
    seen = set()

    def source(watch):
        assert len(watch) <= 4
        seen.update(w["settle_key"] for w in watch)
        return {}

    source.page = 2
    store.sources = {"nba": source}
    for _ in range(20):
        store.settle_once(LATE)
    assert len(seen) == 24


def test_real_forecast_identity_shapes_from_member_adapters(store, monkeypatch):
    import workspace_dota as dota
    import workspace_expansion as expansion
    import workspace_lol as lol
    import workspace_newsports as newsports
    import workspace_sports as leagues

    for surface in (dota, expansion, lol, newsports, leagues):
        monkeypatch.setattr(surface, "payload", lambda *a: {})
    refs = {}
    for i, sport in enumerate((s for s in ws.SPORTS if s != "cs2"), 1):
        r = row(i, sport)
        leg = {"side": "over", "row_id": r["row_id"]}
        fid = f"forecast{i}"
        event = {"id": f"game{i}", "start_utc": r["start_utc"]}
        offer = {"platform": BOOK, "offer_id": f"o{i}", "revision": "rev", "line": r["line"]}
        adapter_row_id = "e-" + hashlib.sha256(offer["offer_id"].encode()).hexdigest()[:24]
        rec = {
            "offer": dict(offer, offer_id=adapter_row_id),
            "event": event,
            "market": {"stat": "kills", "period": "12"},
            "player": {"key": "p"},
            "scout": {},
        }
        if sport in ("nba", "nfl"):
            x = {
                "r": f"offer:{BOOK}:o{i}:r41",
                "p": BOOK,
                "m": None,
                "fid": fid,
                "rev": "rev",
                "e": event["id"],
                "pkey": "p",
                "st": "kills",
                "scope": "12",
                "l": r["line"],
                "start": r["start_utc"],
                "model": "v",
                "team": "x",
            }
            x["rid"] = leagues.row_id_of(BOOK, x["r"])
            fields = leagues.receipt_fields(x, leg, sport, None, {})
        elif sport == "lol":
            x = {
                "platform": BOOK,
                "market_key": "game|market",
                "line": r["line"],
                "rev": "rev",
                "lt": "standard",
                "fid": fid,
                "eid": "e",
                "sid": "s",
                "pkey": "p",
                "stat": "kills",
                "period": "12",
                "start": r["start_utc"],
                "model": "v",
            }
            fields = lol.receipt_fields(x, leg, None, {})
        elif sport == "dota":
            est = {
                "forecast_id": fid,
                "settle": {"series_id": "e", "dltv_player_id": "p", "stat": "kills", "scope": "12"},
            }
            fields = dota.receipt_fields({"rec": rec, "est": est}, leg, sport, None, {})
        elif sport in ("soccer", "tennis"):
            fields = expansion.receipt_fields(
                {"rec": rec, "forecast": {"id": fid}, "offer": offer}, leg, sport, None, {}
            )
        else:
            rec["offer"]["offer_id"] = (
                "n-" + hashlib.sha256(f"{sport}|{BOOK}|o{i}".encode()).hexdigest()[:24]
            )
            fields = newsports.receipt_fields(
                {"rec": rec, "row": {"forecast": {"id": fid}, "offer": offer}}, leg, sport, None, {}
            )
        track(store, dict(r, **fields))
        refs[fields["settle_key"]] = fields["settle_ref"]
    store._prune(LATE)
    seen = {}

    def read(watch):
        seen.update({w["settle_key"]: w["ref"] for w in watch})
        return {w["settle_key"]: answer(27) for w in watch}

    store.sources = {s: read for s in ws.SPORTS if s != "cs2"}
    out = store.settle_once(LATE)
    assert seen == refs
    assert out["first"] == len(refs)


@pytest.mark.parametrize("damage", ["after_digest", "line", "key", "side", "book", "row"])
def test_damaged_refs_isolated_from_a_valid_neighbor(store, damage):
    bad = row(1, "nba")
    if damage == "line":
        bad["settle_ref"]["line"] = 19.5
    if damage == "key":
        bad["settle_ref"]["offer_id"] = "o2"
    if damage == "side":
        bad["settle_ref"]["side"] = "under"
    if damage == "book":
        bad["settle_ref"]["platform"] = "prizepicks"
    if damage == "row":
        bad["row_id"] = row(2, "nba")["row_id"]
    track(store, bad)
    good = row(2, "nba")
    track(store, good)
    store._prune(LATE)
    if damage == "after_digest":
        changed = dict(bad["settle_ref"], multiplier=5)
        store.submit(
            lambda c: c.execute(
                "UPDATE past_leg_refs SET ref=? WHERE settle_key=?",
                (json.dumps(changed), bad["settle_key"]),
            )
        )
    seen = []

    def read(watch):
        seen.extend(w["settle_key"] for w in watch)
        return {w["settle_key"]: answer(27) for w in watch}

    store.sources = {"nba": read}
    assert store.settle_once(LATE)["first"] == 1
    assert seen == [good["settle_key"]]
    assert timeline(store) == [("r2", 1, "hit", 27, None)]


def test_prune_and_retain_roll_back_as_one_write(store):
    track(store, row(1, "nba"))
    track(store, row(2, "cs2"))
    store.submit(
        lambda c: c.execute(
            "CREATE TRIGGER abort_test BEFORE INSERT ON past_leg_refs "
            "BEGIN SELECT raise(ABORT,'fixture failure'); END"
        )
    )
    with pytest.raises(sqlite3.Error, match="fixture failure"):
        store._prune(LATE)
    assert query(store, "SELECT pick_id FROM pick_watch") == [(2,)]
    assert query(store, "SELECT settle_key FROM leg_watch") == [(row(1, "nba")["settle_key"],)]


def test_cold_cs2_page_rotates_and_skips_a_large_group_of_new_receipts(store, monkeypatch):
    monkeypatch.setattr(ws, "SETTLE_PICKS", 2)
    for i in range(1, 10):
        track(store, row(i))
    store._prune(LATE)
    for i in range(15, 25):
        track(store, dict(row(i), tracked_at=ws.iso(LATE)))
    seen = set()

    def read(ids):
        assert len(ids) <= 2 * ws.SETTLE_PICKS
        seen.update(ids)
        return {i: pick(i) for i in ids}

    monkeypatch.setattr(store, "_read_picks", read)
    for _ in range(18):
        store.settle_once(LATE)
    assert seen == set(range(1, 10)) | set(range(15, 25))
    assert len(timeline(store)) == 19


def test_restart_after_every_page_cannot_starve_old_receipts(store, monkeypatch):
    monkeypatch.setattr(ws, "SETTLE_PICKS", 1)
    for i in range(1, 5):
        track(store, row(i))
        track(store, row(i + 10, "nba"))
    store._prune(LATE)
    store.close()

    def source(watch):
        return {w["settle_key"]: answer(25) for w in watch}

    source.page = 2
    for _ in range(5):
        s = ws.Store(store.path)
        try:
            monkeypatch.setattr(s, "_read_picks", lambda ids: {n: pick(n) for n in ids})
            s.sources = {"nba": source}
            s.settle_once(LATE)
        finally:
            s.close()
    assert len(timeline(store)) == 8


def test_retracking_a_key_keeps_the_first_source_ref_and_both_receipts(store):
    r = row(1, "nba")
    track(store, r)
    store._prune(LATE)
    again = dict(
        r,
        member="second",
        receipt_id="second",
        slip_id="second",
        tracked_at=ws.iso(LATE),
        settle_ref=dict(r["settle_ref"], multiplier=3),
    )
    track(store, again)
    seen = []

    def source(watch):
        seen.extend(w["ref"] for w in watch)
        return {w["settle_key"]: answer(25) for w in watch}

    store.sources = {"nba": source}
    assert store.settle_once(LATE)["first"] == 2
    assert seen == [r["settle_ref"]]
    assert not query(store, "SELECT * FROM past_leg_refs")

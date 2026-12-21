"""The compact Sports kn ladder is a view-only exchange list, outside normal board records."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import workspace_api
import workspace_sports as ws
from tests.workspace_other_fixture import iso, nba_board, nfl_board, quote


NOW = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)


def rung(n=23, **overrides):
    q = quote("kalshi", f"kalshi:KXNBAPTS-26DEC21NYKBOS-NYKKANDERS7-{n}", n - .5,
              v="ladder_rung", k=[.43, .46], t=iso(NOW - timedelta(seconds=120)))
    return dict(q, **overrides)


def listed(*rungs):
    doc, view = nba_board(NOW + timedelta(hours=23))
    doc.update(as_of=iso(NOW), built_at=iso(NOW))
    doc["markets"][0].update(kn=list(rungs), kr=len(rungs))
    return doc, view


@pytest.fixture
def source(monkeypatch):
    clock = SimpleNamespace(now=NOW)
    doc, view = listed(rung())
    state = SimpleNamespace(doc=doc, view=view, more={}, clock=clock, calls=[])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now

    def read(srv, path, query, etag=None, **kwargs):
        assert path == "/api/sports/board"
        part = query["part"]
        state.calls.append((part, etag))
        if etag:
            return ws._NOT_MODIFIED, etag
        return deepcopy({"primary": state.doc, "view": state.view, "more": state.more}[part]), part

    monkeypatch.setattr(ws, "call", read)
    monkeypatch.setattr(ws, "time", SimpleNamespace(time=lambda: clock.now.timestamp()))
    monkeypatch.setattr(ws, "datetime", Clock)
    monkeypatch.setattr(ws, "_SNAP", {lg: ws._empty() for lg in ws.LEAGUES})
    monkeypatch.setattr(ws, "_MOVES", {})
    for flag in ("SCOUT_RESEARCH_1220", "SCOUT_UI_V3", "SCOUT_MARKET_COLUMN"):
        monkeypatch.setenv(flag, "1")
    return state


def test_exact_line_only_no_model_grade_or_slip_side_effects(source, monkeypatch):
    m = source.doc["markets"][0]
    q = m["kn"][0]
    # Even source-side grade, read, calibration and market evidence on the same row cannot enter the quote sheet.
    q.update(f=m["q"][0]["f"], lr={"po": .65, "pu": .35}, ca={"po": .67, "pu": .33},
             x={"ln": "over", "gr": "A", "bp": True})
    m["mk"]["at"][q["r"]] = {"po": .64, "pu": .36, "n": 4}
    before = deepcopy(source.doc)
    board = json.loads(ws._build(None, "nba")[1])
    snap = ws._SNAP["nba"]
    rows = board.pop("exchange_rows")
    assert len(rows) == 1 and source.doc == before
    r = rows[0]
    o, sc = r["offer"], r["scout"]
    assert r["exchange_only"] is True and r["market_chance"] is None
    assert o["line"] == 22.5 and r["key"].endswith(".points.full_game.22.5")
    assert o["over"]["ask"] == .46 and o["under"]["ask"] == .57
    assert o["seen_at"] == q["t"] and o["expires_at"] == iso(NOW + timedelta(seconds=780))
    assert not any(sc.get(k) for k in ("grade", "featured", "side", "p_side", "p_over", "p_under",
                                        "projection", "model_version", "units", "stake_reason"))
    assert sc["hold"]["short"] == "View only"
    assert r["player"]["id"] == m["pid"] and r["event"]["id"] == m["e"]
    rid = o["offer_id"]
    assert "kalshi" not in board["platforms"] and "kalshi" not in snap["counts"]
    assert ("kalshi", rid) not in snap["index"] and not any(("kalshi", rid) in keys for keys in snap["props"].values())
    assert ws.line_state(snap, "kalshi", rid, "nba") is None
    assert ws.line_doc(None, "nba", "kalshi", rid, snap=snap)[0] == 404
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: ws._SNAP[lg])
    for league, book, key in (("nba", "kalshi", rid), ("nba", "kalshi", "s-no-such-record"),
                              ("nfl", "kalshi", rid), ("nba", "prizepicks", rid)):
        assert workspace_api._line_for(None, league, book, key) is None
        assert ws.check_leg(None, {"book": book, "row_id": key, "side": "over"}, league, NOW)["ok"] is False
    # No changes in any ordinary field, including PP at 20.5 and its existing comparison at 21.5.
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    ordinary = json.loads(ws._build(None, "nba")[1])
    assert ordinary == board


@pytest.mark.parametrize("updates", [
    {"t": None}, {"t": "2026-12-21T01:00:00"}, {"t": "bad"}, {"t": iso(NOW + timedelta(seconds=1))},
    {"t": iso(NOW - timedelta(seconds=900))}, {"t": iso(NOW - timedelta(hours=6))},
    {"expires_at": iso(NOW)}, {"close_time": "bad"}, {"availability": "suspended"}, {"status": "closed"},
    {"active": False}, {"halted": True}, {"suspended": True}, {"expired": True}, {"x": {"b": "av_out"}},
    {"p": "polymarket"}, {"v": "standard"}, {"k": [.55, .42]}, {"k": [.48, .48]}, {"k": [0, 1]},
    {"k": [None, .47]}, {"k": [None, None]}, {"k": [False, .5]}, {"k": [.2, float("nan")]},
    {"k": ["0.4", .45]}, {"k": [.4]}, {"k": [.4, .41111]}, {"k": {}}, {"o": [0, 0]}, {"o": [True, 1]}, {"o": [1, 2]},
    {"o": [0, 1], "k": [None, .48]}, {"d": [1.91, 1.92]}, {"l": 23}, {"l": 21.5},
    {"r": "other"}, {"r": rung()["r"].replace("PTS", "REB")}, {"r": rung()["r"].replace("NBA", "NFL")},
])
def test_bad_or_stale_contract_is_never_a_price(updates):
    doc, _ = listed(rung(**updates))
    assert not ws._exchange_rows("nba", doc, None, NOW)


@pytest.mark.parametrize("which,updates", [
    ("event", {"started": True}), ("event", {"locked": True}), ("event", {"status": "postponed"}),
    ("event", {"start_utc": iso(NOW)}), ("event", {"lock_utc": iso(NOW)}), ("event", {"start_utc": "bad"}),
    ("market", {"pid": "nba:player:espn:304"}), ("market", {"e": "nba:espn:2"}), ("market", {"n": ""}),
    ("market", {"tm": "BOS"}),
    ("market", {"tid": "nba:team:espn:CHI"}), ("market", {"kr": 0}), ("market", {"st": "rebounds"}),
    ("market", {"k": "nba:espn:1|nba:player:espn:301|points|1q"}), ("market", {"kn": [None]}),
    ("market", {"kn": [rung(), rung(), rung()]}), ("doc", {"league": "nfl"}),
])
def test_contract_cannot_cross_event_player_scope_or_status(which, updates):
    doc, _ = listed(rung())
    {"doc": doc, "event": doc["events"]["nba:espn:1"], "market": doc["markets"][0]}[which].update(updates)
    assert not ws._exchange_rows("nba", doc, None, NOW)


def test_sides_stay_on_their_own_strike_and_revision():
    left = rung(23, k=[.39, None], o=[0, 1])
    right = rung(24, k=[None, .41], o=[1, 0])
    doc, _ = listed(left, right)
    a, b = ws._exchange_rows("nba", doc, None, NOW)
    assert a["offer"]["under"]["ask"] == .61 and "ask" not in a["offer"]["over"]
    assert b["offer"]["over"]["ask"] == .41 and "ask" not in b["offer"]["under"]
    assert a["offer"]["offer_id"] != b["offer"]["offer_id"]
    left["k"] = [.37, None]
    a2, _ = ws._exchange_rows("nba", doc, None, NOW)
    assert a2["offer"]["revision"] != a["offer"]["revision"]
    assert a2["offer"]["offer_id"] == a["offer"]["offer_id"]


def test_nfl_secondary_board_must_match_the_primary_cut():
    doc, _ = nfl_board(NOW + timedelta(hours=18))
    more = deepcopy(doc)
    more["part"] = "secondary"
    q = quote("kalshi", "kalshi:KXNFLPASSYDS-26DEC21BUFKC-KCSFIELD9-265", 264.5,
              k=[.44, .52], v="ladder_rung", t=iso(NOW))
    more["markets"][0].update(kn=[q], kr=8)
    record, = ws._exchange_rows("nfl", doc, more, NOW)
    assert record["sport"] == "nfl" and record["market"]["stat"] == "pass_yds"
    assert record["offer"]["line"] == 264.5
    more["as_of"] = iso(NOW - timedelta(seconds=1))
    assert not ws._exchange_rows("nfl", doc, more, NOW)


def test_duplicate_ticker_or_line_is_ambiguous_and_q_takes_priority(source):
    doc = source.doc
    first, other = doc["markets"][:2]
    q = first["kn"][0]
    other.update(kn=[deepcopy(q)], kr=1)
    assert not ws._exchange_rows("nba", doc, None, NOW)
    other.update(kn=[], kr=0)
    first.update(kn=[q, dict(q, r=q["r"].replace(":r1:", ":r2:"), status="closed")], kr=2)
    assert not ws._exchange_rows("nba", doc, None, NOW)
    first.update(kn=[q, dict(q, r=q["r"].replace("KANDERS", "OTHER"))], kr=2)
    assert not ws._exchange_rows("nba", doc, None, NOW)
    first.update(kn=[q], kr=1)
    first["q"].append(deepcopy(q))
    board = json.loads(ws._build(None, "nba")[1])
    assert "exchange_rows" not in board
    direct, = [r for r in board["records"] if r["offer"]["platform"] == "kalshi"]
    assert ("kalshi", direct["offer"]["offer_id"]) in ws._SNAP["nba"]["index"]
    assert "exchange_only" not in direct


def test_supplement_cap_does_not_take_a_slot_from_the_normal_board(source, monkeypatch):
    source.doc["markets"][0].update(kn=[rung(23), rung(24)], kr=20)
    expected = sum(len(m["q"]) for m in source.doc["markets"])
    monkeypatch.setattr(ws, "MAX_RECORDS", expected)
    monkeypatch.setattr(ws, "EXCHANGE_ROW_LIMIT", 1)
    data = json.loads(ws._build(None, "nba")[1])
    assert len(data["records"]) == expected and "omitted" not in data
    assert len(data["exchange_rows"]) == 1


@pytest.mark.parametrize("flag", ["SCOUT_RESEARCH_1220", "SCOUT_MARKET_COLUMN", "SCOUT_UI_V3"])
def test_rollback_immediately_strips_only_the_extra_rows_from_shared_body(source, monkeypatch, flag):
    board = json.loads(ws._build(None, "nba")[1])
    assert board.pop("exchange_rows")
    monkeypatch.setenv(flag, "0")
    cached = SimpleNamespace(shared=lambda *a, **kw: None)
    assert json.loads(ws.snapshot(cached, "nba")["body"]) == board
    assert json.loads(ws._build(None, "nba")[1]) == board
    monkeypatch.setenv(flag, "1")
    assert json.loads(ws._build(None, "nba")[1])["exchange_rows"]


def test_expiry_on_304_and_inside_cache_ttl_keeps_other_contracts(source):
    m = source.doc["markets"][0]
    m.update(kn=[rung(23, t=iso(NOW - timedelta(seconds=895))),
                 rung(24, expires_at=iso(NOW + timedelta(seconds=9)))], kr=2)
    board = json.loads(ws._build(None, "nba")[1])
    assert len(board.pop("exchange_rows")) == 2
    before = len(source.calls)
    source.clock.now += timedelta(seconds=5)
    cached = SimpleNamespace(shared=lambda *a, **kw: None)
    later = json.loads(ws.snapshot(cached, "nba")["body"])
    assert len(source.calls) == before
    remaining, = later.pop("exchange_rows")
    assert remaining["offer"]["line"] == 23.5 and later == board
    source.clock.now += timedelta(seconds=4)
    assert json.loads(ws._build(None, "nba")[1]) == board
    assert all(tag for _, tag in source.calls[before:])
    assert ws._SNAP["nba"]["exchange_due"] is None

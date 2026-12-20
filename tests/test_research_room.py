"""Synthetic, signed-in fixture. No real forecasts, external service or publication."""
import json
import sqlite3
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

import pytest

import picklog
import research_room as room
import server
import workspace_api as api
import workspace_store
from tests.test_workspace_api import ADMIN, env, fresh, get, pair, post, track  # noqa: F401


@pytest.fixture
def fx(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_WB_ONETIME", "1")
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id("owner"))
    monkeypatch.setattr(room, "_HITS", {"drafts": {}, "mark": {}, "verify": {}})
    monkeypatch.setattr(server, "PP_OPEN_LINK", False)
    assert get(env, "board")[0] == 200
    return env


def headers(fx):
    return {"Origin": "http://127.0.0.1:" + str(fx.port), "Content-Type": "application/json"}


def owner_list(fx):
    st, result = get(fx, "onetime-drafts", user="owner")
    assert st == 200, result
    return result


def request(fx, player="vargo", book="underdog"):
    doc = owner_list(fx)
    items = [p for p in doc["rows"] if p["player"] == player and p["book"] == book]
    assert len(items) == 1, doc
    return dict(action="mark", member=doc["member"], **{k: items[0][k] for k in ("proof", "book", "id")})


def mark(fx, body, user="owner"):
    return post(fx, "onetime-room", body, user=user, headers=headers(fx))


def read(fx):
    st, data = get(fx, "onetime-room")
    assert st == 200, data
    return data["rows"]


def test_exact_owner_mark_only_and_private_fields(fx):
    assert read(fx) == []
    msg = request(fx)
    assert get(fx, "onetime-drafts")[0] == 403
    assert mark(fx, msg, "another")[0] == 403
    spoof = {**headers(fx), "X-Admin-Token": ADMIN}
    assert get(fx, "onetime-drafts", user="another", headers=spoof)[0] == 403
    assert post(fx, "onetime-room", msg, user="another", headers=spoof)[0] == 403
    assert post(fx, "onetime-room", msg, user="owner")[0] == 403
    assert mark(fx, dict(msg, side="under"))[0] == 400
    assert mark(fx, dict(msg, member="other"))[0] == 409
    assert mark(fx, dict(msg, proof="altered"))[0] == 409
    assert mark(fx, dict(msg, id=fx.by("brandr")["id"]))[0] == 409
    assert read(fx) == []
    with sqlite3.connect(picklog.DB) as db:
        before = db.execute("SELECT * FROM forecasts ORDER BY id").fetchall()
    code, confirmed = mark(fx, msg)
    assert code == 200, confirmed
    assert mark(fx, msg) == (code, confirmed)
    row, = read(fx)
    assert row["state"] == "same" and row["id"] == msg["id"] and row["side"] == "over"
    assert row["chance"] == .612 and row["grade"] == "B" and row["projection"] == 40
    assert row["posted_at"] == confirmed["posted_at"]
    assert all(k not in row for k in ("member", "forecast_id", "pick_id", "proof", "text", "tails", "tail", "match_slug"))
    assert not any(r["proof"] == msg["proof"] for r in owner_list(fx)["rows"])
    with sqlite3.connect(picklog.DB) as db:
        assert before == db.execute("SELECT * FROM forecasts ORDER BY id").fetchall()
    assert fx.grades == 0


def test_gets_are_read_only_and_no_implicit_marks(fx, monkeypatch):
    monkeypatch.setattr(api, "store", lambda: pytest.fail("GET tried to open a writer"))
    assert read(fx) == [] and owner_list(fx)["rows"]
    assert read(fx) == []
    assert not (fx.tmp / "workspace.db").exists()
    assert get(fx, "onetime-drafts", user=None, headers={"X-Admin-Token": ADMIN})[0] == 403
    assert get(fx, "onetime-room", user=None, headers={"X-Admin-Token": ADMIN})[0] == 403
    assert get(fx, "onetime-drafts", user="member", headers={"Referer": "http://example.invalid"})[0] == 403


@pytest.mark.parametrize("setting", ["SCOUT_WB_ONETIME", "SCOUT_RESEARCH_1220", "SCOUT_UI_V3"])
def test_rollback_is_unknown_route(fx, monkeypatch, setting):
    monkeypatch.setenv(setting, "0")
    assert get(fx, "onetime-room") == (404, {"error": "not found"})
    assert get(fx, "onetime-drafts", user="owner") == (404, {"error": "not found"})
    assert mark(fx, {}) == (403, {"error": "forbidden"})


def test_owner_draft_cannot_be_replayed_after_feed_change(fx, monkeypatch):
    msg = request(fx)
    bad = {**headers(fx), "Origin": "https://not-the-application.invalid"}
    assert post(fx, "onetime-room", msg, user="owner", headers=bad)[0] == 403
    fx.feed_ok["underdog"] = False
    assert mark(fx, msg)[0] == 409
    fx.feed_ok["underdog"] = True
    x = fx.by("vargo")
    fx.flip(x)
    assert mark(fx, msg)[0] == 409
    fresh()
    assert get(fx, "board")[0] == 200
    assert mark(fx, msg)[0] == 409 and read(fx) == []
    monkeypatch.setattr(room.smoke_ns, "active", lambda: True)
    with pytest.raises(room.Refused):
        room._actor(None, server, {}, msg["member"], False, "mark")


def test_duplicate_writes_are_one_atom_and_new_rows_cannot_overrun_limit(fx, monkeypatch):
    msg = request(fx)
    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(lambda _: mark(fx, msg), range(3)))
    assert all(a[0] == 200 for a in results) and len({v[1]["posted_at"] for v in results}) == 1
    assert len(read(fx)) == 1
    monkeypatch.setattr(room, "LIMIT", 1)
    second = request(fx, "orlo")
    assert mark(fx, second) == (409, {"error": "room_full"})
    assert read(fx)[0]["id"] == msg["id"]


def test_current_offer_state_matches_exact_event_and_revision(fx, monkeypatch):
    msg = request(fx, book="prizepicks")
    assert mark(fx, msg)[0] == 200
    original, = read(fx)
    assert original["state"] == "same"
    x = fx.by("vargo", "prizepicks")
    def state():
        fresh()
        assert get(fx, "board")[0] == 200
        rows = read(fx)
        if not rows:
            return {}
        assert rows[0]["line"] == 38.5 and rows[0]["posted_at"] == original["posted_at"]
        return rows[0]
    x.update(line=39.5, graded_line=39.5)
    moved = state()
    assert moved["state"] == "moved" and moved["current_line"] == 39.5
    x.update(match_id="hltv:other")
    wrong = state()
    assert wrong["state"] == "unavailable" and "current_line" not in wrong
    x.update(match_id=original["event"], line=38.5, graded_line=38.5, mod_higher=.81)
    assert state()["state"] == "changed"
    x.update(mod_higher=1.0, over_available=False)
    assert state()["state"] == "unavailable"
    x.update(over_available=True)
    fx.settle(x)
    assert state()["state"] == "changed"
    base = room._now()
    monkeypatch.setattr(room, "_now", lambda: base + 50)
    assert state()["state"] == "stale"
    monkeypatch.setattr(room, "_now", lambda: base + 14400)
    assert state()["state"] == "started"
    monkeypatch.setattr(room, "_now", lambda: base + room.WINDOW + 5)
    assert state() == {}


def test_private_tail_counts_only_matching_posted_receipts(fx, monkeypatch):
    legs = pair(fx)
    assert track(fx, legs, user="preexisting")[0] == 200
    assert mark(fx, request(fx))[0] == 200
    base = room._now()
    future = datetime.fromtimestamp(base + 1, timezone.utc)
    monkeypatch.setattr(workspace_store, "iso", lambda t=None: (t or future).isoformat(timespec="seconds"))
    monkeypatch.setattr(room, "_now", lambda: base + 4)
    for i in range(9):
        assert track(fx, legs, user=f"post-user-{i}")[0] == 200
    fresh()
    assert "tails" not in read(fx)[0]
    assert track(fx, legs, user="tenth")[0] == 200
    fresh()
    assert read(fx)[0]["tails"] == 10


def test_only_complete_still_posted_underdog_entries_can_show_a_tail(fx, monkeypatch):
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    link = "https://app.underdogsports.com/?entrySlipShareId=11111111-0000-4000-8000-000000000001"
    legs = [dict(row_id=r["id"], book=r["book"], line=r["line"], side=r["side"], start=r["start"],
                 prop=r["prop"], scope=r["scope"]) for r in [fx.by("vargo"), fx.by("orlo")]]
    slip = dict(legs=legs, n=2, book="underdog", tail_url=link)
    monkeypatch.setattr(room, "_visible_entries", lambda *_: [slip])
    assert mark(fx, request(fx))[0] == 200
    assert "tail" not in read(fx)[0]
    assert mark(fx, request(fx, "orlo"))[0] == 200
    assert all(r["tail"]["url"] == link and r["tail"]["n"] == 2 for r in read(fx))
    for field, value in (("line", 105), ("prop", "hs"), ("scope", "1"), ("side", "Less")):
        old, legs[0][field] = legs[0][field], value
        fresh()
        assert all("tail" not in r for r in read(fx))
        legs[0][field] = old
    slip["tail_url"] = "https://not-an-entry.invalid"
    fresh()
    assert all("tail" not in r for r in read(fx))


def test_read_only_tail_link_checks_signature_and_retirement(fx, monkeypatch):
    import slip_builder
    import ud_tails
    path = fx.tmp / "sample-studio.db"
    monkeypatch.setattr(slip_builder, "DB_PATH", path)
    monkeypatch.setattr(slip_builder, "_db", lambda *a: pytest.fail("opened a Studio writer"))
    url = "https://app.underdogsports.com/?entrySlipShareId=11111111-0000-4000-8000-000000000001"
    legs = [dict(row_id=r["id"], book=r["book"], line=r["line"], side=r["side"], start=r["start"],
                 prop=r["prop"], scope=r["scope"]) for r in [fx.by("vargo"), fx.by("orlo")]]
    record = {"slip_id": "example", "batch_id": "b", "book": "underdog", "legs": legs}
    link = {"url": url, "sig": ud_tails.leg_sig(record)}
    monkeypatch.setattr(ud_tails, "all_tails", lambda: {"example": link})
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE slips(slip_id TEXT PRIMARY KEY, record TEXT)")
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, batch_id TEXT, slip_id TEXT, kind TEXT, detail TEXT)")
        db.execute("INSERT INTO slips VALUES (?,?)", ("example", json.dumps(record)))
    assert room._visible_entries(server)[0]["tail_url"] == url
    link["sig"] = "other"
    assert not room._visible_entries(server)
    link["sig"] = ud_tails.leg_sig(record)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO events VALUES (1,'b','example',?,NULL)", (next(iter(slip_builder.DEAD_KINDS)),))
    assert not room._visible_entries(server)


def test_add_check_does_not_reuse_cached_render(fx):
    assert mark(fx, request(fx))[0] == 200
    assert read(fx)[0]["state"] == "same"
    # An explicit refresh immediately before Add must not let a withdrawn
    # offer slip through the second, independent request.
    assert get(fx, "onetime-room?verify=1")[1]["rows"][0]["state"] == "same"
    fx.feed_ok["underdog"] = False
    code, data = get(fx, "onetime-room?verify=1")
    assert code == 200 and data["rows"][0]["state"] == "unavailable"
    assert data["at"] % 1000 == 0 and data["until"] % 1000 == 0


def test_burst_checks_limited_per_member_without_blocking_the_room(fx):
    assert get(fx, "onetime-room?verify=1")[0] == 200
    member_hits, = room._HITS["verify"].values()
    member_hits *= 30
    assert get(fx, "onetime-room?verify=1")[0] == 429
    assert get(fx, "onetime-room?verify=1", user="other")[0] == 200
    assert read(fx) == []


@pytest.mark.parametrize(("book", "field"), [("underdog", "higher"), ("prizepicks", "mod_higher")])
def test_new_price_before_board_refresh_blocks_mark_and_add(fx, book, field):
    msg = request(fx, book=book)
    assert mark(fx, msg)[0] == 200
    assert read(fx)[0]["state"] == "same"
    fx.by("vargo", book)[field] = .832
    assert mark(fx, msg)[0] == 409
    code, data = get(fx, "onetime-room?verify=1")
    assert code == 200 and data["rows"][0]["state"] == "changed"

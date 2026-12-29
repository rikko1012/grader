"""A current single-card read never needs a new league build or skips the card guards."""
import json
import time
from types import SimpleNamespace

import pytest

import card_ready
import grade_every
import self_audit
# Load the comparison readers with their real default clocks. Their first
# lazy import inside publish() would capture that test's frozen time for
# later boards in the same interpreter, even after monkeypatch rolls back.
import supplemental_quotes  # noqa: F401
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests.test_ladder_withheld_1209 import _Srv
from tests.test_member_inventory_1213 import Response
from tests.test_nba_starter_web_1216 import board


def publish(monkeypatch, lg="nba", book="prizepicks"):
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_RESEARCH_1220", "SCOUT_LISTED_SEEN"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(ws, "_player_files", lambda *a: (None, None))
    monkeypatch.setattr(ws, "snapshot", lambda *a: pytest.fail("joined a board refresh"))
    monkeypatch.setattr(listings, "view", lambda *a: pytest.fail("joined a listing refresh"))
    monkeypatch.setattr(api, "_sport_q", lambda *a: lg)
    monkeypatch.setattr(api, "_STD_FAILED", {})
    monkeypatch.setattr(grade_every, "mark", lambda *a: 1)
    monkeypatch.setattr(grade_every, "card_body", lambda *a: a[-1])
    monkeypatch.setattr(self_audit, "card_body", lambda *a: a[-1])
    doc = board()
    m = doc["markets"][0]
    doc["events"][m["e"]]["start_utc"] = listings._iso(now + 3600)
    q = m["q"][0]
    prefix = "pp:" if book == "prizepicks" else "ud:"
    q.update(p=book, r=prefix + "offer1", t=listings._iso(now - 35))
    rec, x = ws.record_of(lg, doc, m, q, {})
    x["rec"] = json.dumps(rec, separators=(",", ":")).encode()
    key = book, x["rid"]
    snap = dict(index={key: x}, props={(x["e"], x["pkey"], x["st"], x["scope"]): [key]},
                gen=3, at=now - 2, ua=ws.units_all.key(), exchange_on=ws._exchange_on(),
                as_of=q["t"], feeds={book: {"state": "ok"}}, body=b'{"records":[' + x["rec"] + b']}')
    row = ["offer1", now + 3600, "g", "p", "Test Player", "POR", "DEN", "G", x["st"], "Points",
           x["scope"], x["l"], True, True, 0]
    other = ["offer2", *row[1:10], "first_half", 4.5, True, True, 0]
    src = {"books": [dict(v=1, league=lg, at=now - 5, rows=[row, other], book=book)]}
    view = listings.build(lg, snap, src, now - 1)
    monkeypatch.setitem(ws._SNAP, lg, snap)
    monkeypatch.setitem(listings.LIVE, lg, view)
    return SimpleNamespace(lg=lg, book=book, key=key, snap=snap, view=view, x=x, now=now, srv=_Srv())


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("inventory", [False, True])
def test_current_open_uses_one_publication_and_still_applies_all_guards(monkeypatch, sport, inventory):
    p = publish(monkeypatch, sport)
    key = next(iter(p.view["cards"])) if inventory else p.key
    order = []
    monkeypatch.setattr(grade_every, "enabled", lambda: True)
    monkeypatch.setattr(grade_every.standard_line, "on", lambda: True)
    monkeypatch.setattr(grade_every, "mark", lambda *a: None)
    monkeypatch.setattr(self_audit, "board_body", lambda lg, body, snap: order.append(("board hold", body is p.view["body"])) or body)
    def grade(lg, body, wait, *, still_current):
        assert still_current()
        order.append(("board grade", wait))
        return body
    monkeypatch.setattr(grade_every, "board_body", grade)
    monkeypatch.setattr(self_audit, "card_body", lambda *a: order.append("hold") or a[-1])
    monkeypatch.setattr(grade_every, "card_body", lambda *a: order.append("grade") or a[-1])
    status, raw = api._line_answer(p.srv, sport, *key)
    assert status == 200 and json.loads(raw)["record"]["offer"]["offer_id"] == key[1]
    assert order == [("board hold", True), ("board grade", True), "hold", "grade"]


@pytest.mark.parametrize("change", [
    "generation", "units", "exchange", "board_age", "listing_age", "stop", "proof", "price", "clock", "moved",
    "withdrawn", "missing", "closed", "expired", "revision", "switched", "listing_off", "offer_expiry", "held_feed",
])
def test_no_shortcut_without_current_receipts(monkeypatch, change):
    p = publish(monkeypatch)
    assert ws.current_line(p.lg, *p.key)
    s, v, now = p.snap, p.view, p.now
    rec = json.loads(p.x["rec"])
    {
        "generation": lambda: s.update(gen=4),
        "units": lambda: s.update(ua="another policy"),
        "exchange": lambda: s.update(exchange_on=not s["exchange_on"]),
        "board_age": lambda: s.update(at=now - ws.BOARD_TTL),
        "listing_age": lambda: v.update(at=now - listings.READ_TTL),
        "stop": lambda: v.update(stop=now),
        "proof": lambda: v.update(proof_until=now),
        "price": lambda: s.update(price_due=now),
        "clock": lambda: v["stats"][p.book].update(read_at=now - listings.FRESH),
        "moved": lambda: v["moved"].update({p.key: "i-moved"}),
        "withdrawn": lambda: v["omit"].add(p.key),
        "missing": lambda: v["missing"].update({p.key: now}),
        "closed": lambda: rec["event"].update(lock_utc=listings._iso(now)),
        "expired": lambda: rec["offer"].update(seen_at=listings._iso(now - 1800)),
        "revision": lambda: rec["offer"].update(revision="different"),
        "switched": lambda: monkeypatch.setenv("SCOUT_RESEARCH_1220", "0"),
        "listing_off": lambda: monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "0"),
        "offer_expiry": lambda: rec["offer"].update(expires_at=listings._iso(now)),
        "held_feed": lambda: s["feeds"][p.book].update(state="stale"),
    }[change]()
    p.x["rec"] = json.dumps(rec).encode()
    assert ws.current_line(p.lg, *p.key) is None
    assert ws.current_line(p.lg, p.book, "i-v-123") is None
    called = []
    monkeypatch.setattr(ws, "snapshot", lambda *a: called.append(True))
    assert api._line_answer(p.srv, p.lg, *p.key) is None
    assert called == [True]


def test_move_during_player_read_discards_old_result(monkeypatch):
    p = publish(monkeypatch)
    called = []
    def move(*args):
        ws._SNAP[p.lg] = dict(p.snap, gen=4, index={})
        return None, None
    monkeypatch.setattr(ws, "_player_files", move)
    monkeypatch.setattr(ws, "snapshot", lambda *a: called.append(True) or ws._SNAP[p.lg])
    assert api._line_answer(p.srv, p.lg, *p.key) is None
    assert called == [True]


@pytest.mark.parametrize("change", ["lock", "pulled", "expired"])
def test_expiry_during_player_read_never_revives_the_old_price(monkeypatch, change):
    p = publish(monkeypatch)
    when = p.now + 1
    if change == "lock":
        rec = json.loads(p.x["rec"])
        rec["event"]["lock_utc"] = listings._iso(when)
        p.x["rec"] = json.dumps(rec).encode()
    if change == "expired":
        p.view["stop"] = when
    def tick(*a):
        monkeypatch.setattr(time, "time", lambda: when)
        if change == "pulled":
            listings.LIVE[p.lg] = dict(p.view, omit={p.key})
        return None, None
    assert ws.current_line(p.lg, *p.key)
    monkeypatch.setattr(ws, "_player_files", tick)
    monkeypatch.setattr(ws, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(listings, "view", lambda *a: listings.LIVE[p.lg])
    assert api._line_answer(p.srv, p.lg, *p.key) is None


def test_new_price_during_grading_retries_once_without_a_league_read(monkeypatch):
    p = publish(monkeypatch, book="underdog")
    p.view["payouts"][p.key] = (1.05, 1.02)
    prices = []
    def grade(*args):
        prices.append(json.loads(args[-1])["record"]["offer"]["over"]["payout"])
        if len(prices) == 1:
            listings.LIVE[p.lg] = dict(p.view, payouts={p.key: (1.15, 1.02)})
        return args[-1]
    monkeypatch.setattr(grade_every, "card_body", grade)
    code, raw = api._line_answer(p.srv, p.lg, *p.key)
    assert code == 200 and prices == [1.05, 1.15]
    assert json.loads(raw)["record"]["offer"]["over"]["payout"] == 1.15


def test_same_revision_new_multiplier_replaces_the_shared_card(monkeypatch):
    p = publish(monkeypatch, book="underdog")
    def price():
        return json.loads(api._line_answer(p.srv, p.lg, *p.key)[1])["record"]["offer"]["over"]["payout"]
    p.view["payouts"][p.key] = (1.05, 1.02)
    assert price() == price() == 1.05 and p.srv.built == 1
    listings.LIVE[p.lg] = dict(p.view, payouts={p.key: (1.25, 1.02)})
    assert price() == 1.25 and p.srv.built == 2


def test_member_timing_identifies_where_a_cold_read_waited(monkeypatch):
    p = publish(monkeypatch)
    marks = []
    monkeypatch.setattr(card_ready, "note", lambda sport, key, ms: marks.append((key, round(ms))))
    monkeypatch.setattr(time, "perf_counter", lambda: clock[0])
    clock = [0.]
    p.view["stop"] = p.now
    def cold(*a):
        clock[0] += 1
        return p.snap
    def files(*a):
        clock[0] += 2
        return None, None
    def standard(*a):
        clock[0] += 3
    monkeypatch.setattr(ws, "snapshot", cold)
    monkeypatch.setattr(ws, "_player_files", files)
    monkeypatch.setattr(api, "std_ready", standard)
    query = {"sport": p.lg, "book": p.book, "id": p.key[1]}
    assert api.get_line(Response(), p.srv, query, None, None, None)[0] == 200
    assert marks == [("snapshot_slow", 1000), ("detail_slow", 2000), ("standard_slow", 3000), ("whole_line", 6000)]
    assert api._LINE_TL.member_step is None

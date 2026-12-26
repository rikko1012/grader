"""An extra NFL app market can show Sleeper's actual multiplier, never signal or stake."""
from copy import deepcopy
import json

import pytest

import card_books as cards
import grade_every
import quote_identity
import sleeper_extra
import sleeper_links
import sleeper_listing_quotes as listed
import slip_quality
import supplemental_quotes as sq
import workspace_books as books
import workspace_listings as listings
import workspace_market_research as research
from tests.test_sleeper_links_1221 import T, pair


def make_card(app="underdog", rid="i-121"):
    records, _ = pair("nfl")
    r = deepcopy(records[0])
    r.update(inventory_only=True, research_only=True, view_only=True, slip_ok=False, inventory_until=T + 140)
    r["market"].update(stat="longest_completion", stat_label="Longest Completion")
    r["offer"].update(line=6.5, offer_id=rid, revision_kind="exact", platform=app)
    r["key"] = "|".join([r["event"]["id"], r["player"]["key"], "longest_completion", "full_game", "6.5"])
    return r


def publish(*rows):
    view = dict(stop=T+160, full_at=T-15, at=T-15, gen=3, omit=set(), payouts={}, cards={})
    for r in rows:
        o = r["offer"]
        view["cards"][o["platform"], o["offer_id"]] = (listings._dump(r), b"[]", "origin")
    listings.LIVE["nfl"] = view
    return view


@pytest.fixture
def board(monkeypatch):
    recs, src = pair("nfl")
    src[0].update(stat="longest_completion")
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON", "SCOUT_BOOK_SLEEPER", "SCOUT_PICKEM_EXTRA",
                 "SCOUT_PERIOD_LISTINGS", "SCOUT_SLEEPER_EXTRA", "SCOUT_BOOKS_ON_CARDS", "SCOUT_PRICE_ROWS_KEEP"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(sleeper_links, "_SINCE", {"nfl": T-86400})
    monkeypatch.setattr(sleeper_links, "_SEEN", {})
    monkeypatch.setattr(sleeper_links, "_BOUND", {})
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(sq, "_other", lambda *a: [])
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_STATUS", {})
    monkeypatch.setattr(sq.novig_quotes, "snapshot", lambda *_: None)
    monkeypatch.setattr(sleeper_extra, "publication", lambda *_: ("sleeper", "nfl", T-1, T+899, len(src)) if src else ())
    monkeypatch.setattr(sleeper_extra, "candidates", lambda *_: src)
    monkeypatch.setattr(cards, "_TAIL", {})
    monkeypatch.setattr(research, "_PAIR_CACHE", {})
    snap = dict(at=T, body=json.dumps({"records": recs}).encode(), gen=3,
                feeds={b: {"state": "ok"} for b in ("underdog", "prizepicks")})
    monkeypatch.setattr(cards, "_BOARD", {"nfl": (recs, snap, [], T)})
    monkeypatch.setattr(books, "_PARSED", {"nfl": (snap["body"], recs)})
    publish(make_card())
    return recs, snap, src


def read(snap, clock=lambda: T):
    raw = sq.attach("nfl", snap, snap["body"], clock)
    rows = json.loads(raw).get("comparison_rows", [])
    return [r for r in rows if r.get("sleeper_listing_only")], [r for r in rows if not r.get("sleeper_listing_only")]


def test_one_exact_reference_never_votes_or_borrows_odds(board):
    recs, snap, src = board
    before = deepcopy(board)
    publish(make_card(), make_card("prizepicks", "i-2"))
    extra, normal = read(snap)
    assert before == board and len(extra) == len(normal) == 1
    r = extra[0]
    assert r["offer"]["over"]["payout"] == 1.81 and r["offer"]["under"]["payout"] == 1.66
    assert r["offer"]["line"] == 6.5 and r["offer"]["over"]["price"] is None
    assert r["offer"]["expires_at"] == sq._iso(T+140)
    assert not r["slip_ok"] and not r["pick_ok"] and r["scout"]["units"] == 0 and not r["scout"]["grade"]
    assert r["research_only"] and r["view_only"] and not r["scout"]["side"]
    assert not any(k in json.dumps(r) for k in ("source_id", "game_id", "subject_id", "origin"))
    assert grade_every.view(r, now=T)["scout"]["hold"]["label"] == "View only"
    assert slip_quality.exclusion(r, T, research_ok=True, relaxed=True)
    for app in ("prizepicks", "underdog"):
        q, = research.posted("nfl", T, app)
        assert q["reference_only"] and q["posted_only"] and q["line"] == 6.5 and "_offer" not in q
        assert q["comparisons"][0]["kind"] == "multiplier" and "ev" not in q
        assert not research.posted("nfl", T+140, app)


@pytest.mark.parametrize("section, change", [
    ("event", {"status": "live"}), ("event", {"start_utc": sq._iso(T+9900)}),
    ("event", {"lock_utc": sq._iso(T+30)}), ("event", {"id": "nfl:espn:99"}),
    ("player", {"team": "KC"}), ("player", {"name": "Other Player"}),
    ("player", {"id": "nfl:player:espn:5", "key": "nflplayerespn5"}),
    ("market", {"period": "h1"}), ("market", {"stat_label": "Longest Rush"}),
    ("market", {"line_type": "goblin"}), ("offer", {"line": 7.5}),
    ("offer", {"revision_kind": "unknown"}), ("offer", {"promotional": True}),
    ("offer", {"seen_at": sq._iso(T+1)}), ("offer", {"seen_at": sq._iso(T-901)}),
    ("offer", {"expires_at": sq._iso(T)}), ("offer", {"over": {"offered": False}}),
    ("offer", {"suspended": True}), ("scout", {"hold": {"short": "Out"}}),
    ("scout", {"hold": {"short": "Inactive"}}), ("scout", {"hold": {"short": "Injured reserve"}}),
    ("scout", {"hold": {"short": "Suspended"}}), ("state", {"kind": "paused"}),
])
def test_bad_listing_never_removes_the_valid_primary(board, section, change):
    r = make_card()
    r[section].update(change)
    publish(r)
    extra, normal = read(board[1])
    assert not extra and len(normal) == 1


@pytest.mark.parametrize("reason", ("duplicate", "old", "cold", "moved", "omit", "source", "out",
                                     "one-sided", "wrong_app", "duplicate_id", "role", "rematch", "switch"))
def test_fail_closed_on_conflicts_and_unavailable_sources(board, reason, monkeypatch):
    recs, snap, src = board
    v = listings.LIVE["nfl"]
    if reason == "duplicate":
        publish(make_card(), make_card(rid="i-2"))
    elif reason == "old":
        v["gen"] -= 1
    elif reason == "cold":
        sleeper_links._SINCE.clear()
    elif reason == "moved":
        v["payouts"]["underdog", "i-121"] = {}
    elif reason == "omit":
        v["omit"].add(("underdog", "i-121"))
    elif reason == "source":
        src[0]["expires"] = T
    elif reason == "out":
        v["stop"] = T
    elif reason == "one-sided":
        src[0]["under"] = None
    elif reason == "wrong_app":
        snap["feeds"]["underdog"]["state"] = "error"
    elif reason == "duplicate_id":
        src.append(dict(src[0]))
    elif reason == "role":
        src[0].update(espn_id=None, position="WR")
    elif reason == "rematch":
        recs.append(dict(recs[0], event=dict(recs[0]["event"], id="nfl:espn:88", start_utc=sq._iso(T+86400))))
        snap["body"] = json.dumps({"records": recs}).encode()
    elif reason == "switch":
        monkeypatch.setenv("SCOUT_SLEEPER_EXTRA", "0")
    assert not read(snap)[0]


def test_enriched_roster_never_changes_original_index_or_links_other_quotes(board):
    recs, snap, src = board
    # This player's only card is the verified listing, the other team has the primary.
    records, meetings = sleeper_links.watch("nfl", [(recs[1], {})])
    games = quote_identity.Fixtures("nfl", records, T)
    before = deepcopy((games.names, games.roles, games.players))
    linked, refs = listed.attach(games, snap, src, meetings, T)
    assert before == (games.names, games.roles, games.players)
    assert len(refs) == 1 and len(linked) == 1 and games.find(linked[0]) is None
    assert not sq.build("nfl", games, [dict(linked[0], line=7.5)], T, sleeper_listings=refs)[0]
    assert not sq.build("nfl", games, [dict(linked[0], stat="targets")], T, sleeper_listings=refs)[0]
    assert len(sq.build("nfl", games, linked, T, sleeper_listings=refs)[0]) == 1


@pytest.mark.parametrize("what", ("listing", "feed", "board"))
def test_replacement_beats_board_research_and_card_caches(board, monkeypatch, what):
    recs, snap, src = board
    assert len(read(snap)[0]) == 1
    assert research.posted("nfl", T, "underdog")
    monkeypatch.setattr(cards, "attached", lambda *_: sq.CACHE["nfl"][7])
    idx = {k: [x] for k, x in cards._comparison_lines(None, "nfl", snap, T) if x.get("_sleeper_listing")}
    prop, = idx
    monkeypatch.setattr(cards, "ready", lambda *_: (idx, T))
    monkeypatch.setattr(cards, "_trackable", lambda *_: set())
    line, = cards.card(None, "nfl", prop, T)[1]["lines"]
    assert line["over"]["price"] == 1.81 and not line.get("grade") and "_sleeper_listing" not in line
    if what == "listing":
        r = make_card()
        r["offer"]["line"] = 5.5
        publish(r)
    elif what == "board":
        snap["gen"] += 1
    else:
        src.clear()
    assert not cards.card(None, "nfl", prop, T)[1]["lines"]
    assert not research.posted("nfl", T, "underdog")
    assert not read(snap)[0]


def test_withdrawal_while_attaching_fails_closed(board):
    _, snap, src = board
    calls = []
    def clock():
        if calls:
            publish()
        calls.append(T)
        return T
    assert not read(snap, clock)[0]
    assert len(calls) >= 2


def test_ev_open_and_shared_cache_follow_real_listing_replacements(board, monkeypatch):
    import smoke_ns
    import workspace_ev as ev
    import workspace_live_prices as live
    from types import SimpleNamespace

    _, snap, _ = board
    assert len(read(snap)[0]) == 1
    seen, query = ("nfl",), {"app": "underdog", "entry": "standard", "n": "2"}
    p = ev.params(query)
    cached = {}

    def shared(key, fn, ttl):
        if key not in cached:
            cached[key] = fn()
        return cached[key]

    srv = SimpleNamespace(shared=shared)
    monkeypatch.setattr(ev, "_LAST", {})
    monkeypatch.setattr(ev, "time", SimpleNamespace(time=lambda: T))
    monkeypatch.setattr(live, "suffix", lambda *_: ())
    monkeypatch.setattr("workspace_ev_log.record", lambda *a, **kw: None)
    monkeypatch.setattr(ev, "_log_rows", lambda _: ([], {}))
    monkeypatch.setattr(ev, "build", lambda *_: {"research_lines": research.posted("nfl", T, "underdog")})
    status, body = ev._board(srv, p, seen, smoke_ns.active())
    assert status == 200 and len(json.loads(body)["research_lines"]) == 1
    assert ev._open(srv, query, {"nfl": True}, seen) == (status, body)
    publish()
    assert ev._open(srv, query, {"nfl": True}, seen) is None
    assert not json.loads(ev._board(srv, p, seen, smoke_ns.active())[1])["research_lines"]

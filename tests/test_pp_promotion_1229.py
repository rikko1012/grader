"""A provider promoted an inventory quote to the primary. Never alias its old public id."""
import json
from types import SimpleNamespace

import pytest

import board_first as first
import board_handoff as handoff
import self_audit
import workspace_api as api
import workspace_listings as wl
import workspace_ready as wr
import workspace_sports as ws
from tests.test_current_sports_card_1228 import publish
from tests.test_member_inventory_1213 import Response
from tests.test_primary_withdrawal_1229 import _refresh, _row


def _case(monkeypatch, native="offer1"):
    p = publish(monkeypatch)
    _refresh(monkeypatch, p)
    monkeypatch.setenv("SCOUT_PP_PROMOTION_1229", "1")
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    monkeypatch.setattr(self_audit, "held_key", lambda *a: False)
    for name in ("_READY", "_CARD_READ", "_ASKED", "_RUNNING", "_FAILED", "_ENDED", "WAITED"):
        monkeypatch.setattr(wr, name, {})
    monkeypatch.setattr(wr, "_sources", lambda *a: ((), set(), ()))
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    monkeypatch.setattr(first, "note", lambda *a: None)
    monkeypatch.setattr(handoff, "drop", lambda *a: None)
    p.srv = SimpleNamespace(compress_br=lambda raw, *_: ("tag", raw), _board_stale=lambda key: 60)
    # A full-board primary is still at its previous number while a newer
    # inventory receipt already lists the replacement. Both raw ids are exact.
    previous = json.loads(p.x["rec"])
    previous["offer"].update(line=p.x["l"]-1, seen_at=wl._iso(p.now-170))
    old_x = dict(p.x, l=p.x["l"]-1, rec=wl._dump(previous))
    old_snap = dict(p.snap, gen=p.snap["gen"]-1, index={p.key: old_x}, as_of=wl._iso(p.now-180),
                    at=p.now-15, body=wl._dump({"records":[previous]}))
    row = _row(p, native)
    row[4] = previous["player"]["name"]
    series = {wl._binding(p.lg, row): [previous["player"]["id"].split(":")[-1], [], None]}
    src = dict(books=[dict(v=1, league=p.lg, book=p.book, rows=[row], at=p.now-120)],
               research=dict(v=1, league=p.lg, series=series, at=p.now-124))
    old_view = wl.build(p.lg, old_snap, src, p.now-13)
    p.listed, = old_view["cards"]
    p.old = wr.keep(p.srv, p.lg, old_view["body"], old_snap, old_view, wr._sources(p.lg, p.now))
    p.old_view, p.old_snap = old_view, old_snap
    p.query = dict(sport=p.lg, book=p.book, id=p.listed[1])
    assert p.old and ws.current_line(p.lg, *p.key)
    assert wr._why_not(p.srv, p.lg, p.old, p.now) is None
    return p


def _get(p):
    return api.get_line(Response(), p.srv, p.query, None, None, None)


def test_exact_provider_promotion_retires_the_old_board_but_card_still_404(monkeypatch):
    p = _case(monkeypatch)
    assert p.old_view["moved"][p.key] == p.listed[1]
    assert b'"pp_sources"' not in p.old["body"]
    made = []

    def make(*args):
        made.append(1)
        return p.view["body"], p.snap, p.view

    # No card is substituted and checking the promotion performs no publication.
    assert _get(p) == (404, {"error": "not found"})
    assert wr._READY[p.lg] is p.old and not made
    assert wr._why_not(p.srv, p.lg, p.old, p.now) == "forecast replaced"
    p.old["until"] = p.now-1  # soft grace cannot restore the superseded answer
    assert not wr._late_ok(p.old, wr._why_not(p.srv, p.lg, p.old, p.now), p.now)
    assert wr.keep(p.srv, p.lg, p.old["body"], p.old_snap, p.old_view, wr._sources(p.lg, p.now)) is None
    fresh = wr.answer(p.srv, p.lg, make)
    assert fresh["gen"] == p.snap["gen"] and fresh["body"] == p.view["body"]
    assert p.key[1].encode() in fresh["body"] and p.listed[1].encode() not in fresh["body"]
    assert _get(p)[0] == 404 and wr.answer(p.srv, p.lg, make) is fresh and made == [1]


@pytest.mark.parametrize("case", ["off", "missing_proof", "not_on_board", "different_source", "raw_id", "event",
                                  "team", "player", "stat", "line", "side", "lock", "old_quote", "old_analysis",
                                  "same_gen", "future", "expired", "missing", "withdrawn", "audit", "superseded",
                                  "race", "early", "stale_listing", "old_board", "unauthorized", "unknown_id"])
def test_no_selection_by_name_and_line_and_no_repair_without_complete_receipt(monkeypatch, case):
    p = _case(monkeypatch, "other-id" if case == "different_source" else "offer1")
    if case == "off":
        monkeypatch.setenv("SCOUT_PP_PROMOTION_1229", "0")
    if case == "missing_proof":
        p.old.pop("pp_sources")
    if case == "not_on_board":
        p.old["body"] = b'{"records":[]}'
    if case == "raw_id":
        p.x["r"] = "pp:another"
    if case in ("event", "team", "player", "stat", "line", "side", "lock"):
        rec = json.loads(p.x["rec"])
        if case == "event":
            rec["event"]["id"] = p.x["e"] = "nba:espn:123"
        if case == "team":
            rec["player"]["team"] = "ORL"
        if case == "player":
            rec["player"]["id"] = "nba:player:espn:100"
        if case == "stat":
            rec["market"]["stat"] = p.x["st"] = "assists"
        if case == "line":
            rec["offer"]["line"] = p.x["l"] = p.x["l"]+1
        if case == "side":
            rec["offer"]["over"]["offered"] = False
        if case == "lock":
            rec["event"]["lock_utc"] = wl._iso(p.now+1700)
        p.x["rec"] = wl._dump(rec)
    if case == "old_quote":
        rec = json.loads(p.x["rec"])
        rec["offer"]["seen_at"] = wl._iso(p.now-120)
        p.x["rec"] = wl._dump(rec)
        p.view["again"].clear()
        p.view["stats"][p.book]["read_at"] = p.now-120
    if case == "old_analysis":
        p.snap["as_of"] = p.old_snap["as_of"]
    if case == "same_gen":
        p.snap["gen"] = p.view["gen"] = p.old_snap["gen"]
    if case == "future":
        p.snap["as_of"] = wl._iso(p.now+5)
    if case == "expired":
        p.view["proof_until"] = p.now
    if case == "missing":
        p.view["missing"][p.key] = p.now
    if case == "withdrawn":
        p.view["omit"].add(p.key)
    if case == "audit":
        monkeypatch.setattr(self_audit, "held_key", lambda *a: True)
    if case == "early":
        p.view["hold"] = p.now
    if case == "stale_listing":
        p.view["at"] = p.now-wl.READ_TTL
    if case == "old_board":
        rid = p.listed[1]
        primary, _, terms = p.old["pp_sources"][rid]
        p.old["pp_sources"][rid] = primary, p.now-wl.FRESH, terms
    if case == "unauthorized":
        monkeypatch.setattr(api, "_sport_q", lambda *a: None)
    if case == "unknown_id":
        p.query["id"] = "i-" + "f"*24
    if case in ("superseded", "race"):
        original = ws.current_line

        def switch(lg, book, rid, **kw):
            pin = original(lg, book, rid, **kw)
            if pin and rid == p.key[1]:
                if case == "superseded":
                    wr._READY[p.lg] = dict(p.old)
                else:
                    wl.LIVE[p.lg] = dict(p.view, cards={p.listed: p.old_view["cards"][p.listed]})
            return pin

        monkeypatch.setattr(ws, "current_line", switch)
    assert _get(p) == (404, {"error": "not found"})
    assert wr._CARD_READ == {}


def test_background_and_unrelated_requests_never_repair(monkeypatch):
    p = _case(monkeypatch)
    assert api._line_shared(Response(), p.srv, p.query) is None
    assert api._line_answer(p.srv, p.lg, *p.listed) is None
    for sport, book in [("nfl", p.book), (p.lg, "underdog")]:
        wr.promoted(sport, book, p.listed[1])
    assert wr._CARD_READ == {}


def test_same_listing_still_live_cannot_be_retired(monkeypatch):
    p = _case(monkeypatch)
    p.view["cards"][p.listed] = p.old_view["cards"][p.listed]
    wr.promoted(p.lg, p.book, p.listed[1])
    assert wr._CARD_READ == {}


@pytest.mark.parametrize("mode", ["done", "timeout", "held", "changed_gen", "wrong_gen", "source", "disabled"])
def test_miss_joins_only_matching_inflight_merge_once(monkeypatch, mode):
    import threading
    from tests.test_card_refresh_join_1229 import Turn, key
    p = _case(monkeypatch)
    p.srv._INFLIGHT, p.srv._RG = {}, threading.Lock()
    wl.LIVE[p.lg] = p.old_view
    # view() cannot hand an old generation's card to a newer snapshot.
    monkeypatch.setattr(wl, "view", lambda *args: None)
    monkeypatch.setenv("SCOUT_FOREGROUND_JOIN_1229", "0" if mode == "disabled" else "1")

    def forbidden():
        pytest.fail("joined an unrelated primary or source read")

    def finish():
        if mode == "timeout":
            return False
        if mode == "held":
            p.view["hold"] = p.now
        if mode == "changed_gen":
            ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"]+1)
            p.view["gen"] += 1
        wl.LIVE[p.lg] = p.view
        return True

    p.srv._INFLIGHT[handoff.primary_key(p.lg)] = Turn(p.srv, forbidden)
    event = Turn(p.srv, finish)
    gen = "source" if mode == "source" else p.snap["gen"] + int(mode == "wrong_gen")
    p.srv._INFLIGHT[key(p.lg, gen)] = event
    assert _get(p) == (404, {"error": "not found"})
    assert len(event.budgets) == int(mode in ("done", "timeout", "held", "changed_gen"))
    assert bool(wr._CARD_READ) == (mode == "done")

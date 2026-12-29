"""A virtual lead may use one exact, independently listed Underdog sibling."""
import collections
import json
import time

import pytest

import grade_every as g
import workspace_listings as wl
import workspace_sports as ws
import workspace_api as api
from history_point import ladders
from tests.test_fantasy_parts_view_1226 import NOW, PP, UD


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_PERIOD_LISTINGS", "SCOUT_PP_LADDERS",
                 "SCOUT_FOREGROUND_ALT_1229", "SCOUT_FOREGROUND_ALT_UD_1229", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(g, "_OUT", {})
    monkeypatch.setattr(g, "_CARDS", collections.OrderedDict())
    monkeypatch.setattr(wl, "LIVE", {})
    lg = "nfl"
    row = ["primary", NOW+3600, "fixture", "one", "One Player", "IND", "TEN", "WR",
           "rush_rec_td", "Anytime TDs", "full_game", .5, True, None, 0]
    alt = ["special", *row[1:]]
    event = dict(id="nfl:espn:518", id_kind="canonical", teams=["IND", "TEN"],
                 start_utc=wl._iso(NOW+3600), lock_utc=wl._iso(NOW+3600), status="scheduled")
    games = [[wl._iso(NOW-i*86400)[:10], "TEN", i % 2] for i in range(1, 11)]
    src = dict(books=[dict(book=PP, league=lg, at=NOW-5, rows=[], v=1, ladders=ladders.pack([("demon", alt)], [])),
                      dict(book=UD, league=lg, at=NOW-7, rows=[row], v=1)],
               research=dict(v=1, league=lg, at=NOW-5, series={wl._binding(lg, row): ["101", games, None]}))
    snap = dict(gen=3, at=NOW-1, body=b'{"records":[]}', index={}, feeds={}, ua=ws.units_all.key(),
                exchange_on=ws._exchange_on())
    monkeypatch.setattr(wl, "_maps", lambda *_: {(NOW+3600, ("IND", "TEN")): event})
    view = wl.build(lg, snap, src, NOW)
    monkeypatch.setitem(ws._SNAP, lg, snap)
    wl.LIVE[lg] = view
    key, = view["ladder_cards"]
    donor, = view["cards"]
    raw = wl.line(view, *key)[1]
    assert ws.current_line(lg, *key)
    prop = g.prop_key(json.loads(raw)["record"])
    g._OUT[lg, None] = {"id": 1, "funding": {"donor_until": NOW-1}, "reads": {prop: object()}}
    assert g.regrading(lg)
    return lg, view, key, donor, raw


def test_exact_published_sibling_matches_full_board(sample, monkeypatch):
    lg, v, key, donor, raw = sample
    with monkeypatch.context() as mp:
        mp.setattr(api, "std_ready", lambda *a, **k: pytest.fail("joined whole board"))
        mp.setattr(g, "_read_of", lambda *_: pytest.fail("consulted a previous grade"))
        got = api._line_answer(None, lg, *key, foreground=True)
    g._OUT.clear()
    g.board_body(lg, v["body"], wait=True)
    assert got == (200, g.card_body(lg, *key, raw))
    r = json.loads(got[1])["record"]
    assert r["view_only"] and r["research_only"] and r["slip_ok"] is False
    assert r["scout"]["grade"] is None and r["scout"]["units"] == 0
    assert r["scout"]["hold"]["code"] == "std_line"


@pytest.mark.parametrize("change", ["omit", "moved", "missing", "receipt", "other_tab", "stale", "off",
                                    "republished", "repriced", "hold", "expired", "other_game", "other_player",
                                    "other_team", "clock", "suspended", "same_app", "no_proof", "proof_race"])
def test_unproven_sibling_rejected(sample, monkeypatch, change):
    lg, v, key, donor, raw = sample

    def disturb():
        if change in ("omit", "moved", "missing"):
            v[change] = {donor}
        elif change == "receipt":
            v["cards"].pop(donor)
        elif change == "other_tab":
            g._OUT[lg, "extra"] = {"reads": {g.prop_key(json.loads(raw)["record"]): object()}}
        elif change == "stale":
            v["stats"][UD]["read_at"] -= 1
        elif change == "off":
            monkeypatch.setenv("SCOUT_FOREGROUND_ALT_UD_1229", "0")
        elif change == "republished":
            wl.LIVE[lg] = dict(v, body=b"other")
        elif change == "repriced":
            rec = json.loads(v["cards"][donor][0])
            rec["offer"]["line"] += 1
            v["cards"][donor] = (wl._dump(rec),)
        elif change == "hold":
            v["hold"] = NOW
        elif change == "expired":
            monkeypatch.setattr(time, "time", lambda: NOW + wl.FRESH)
        elif change == "proof_race":
            v["proof_until"] = NOW
        elif change == "no_proof":
            v["stats"].pop(UD)
    if change in ("other_game", "other_player", "other_team", "clock", "suspended", "same_app"):
        rec = json.loads(raw)["record"]
        peer = json.loads(v["cards"][donor][0])
        if change == "other_game":
            peer["event"]["id"] += "1"
        if change == "other_player":
            peer["player"]["id"] += "1"
        if change == "other_team":
            peer["player"]["team"] = "NE"
        if change == "clock":
            peer["event"]["lock_utc"] = wl._iso(NOW+300)
        if change == "suspended":
            peer["offer"]["suspended"] = True
        if change == "same_app":
            peer["offer"]["platform"] = PP
        v["cards"][donor] = (wl._dump(peer),)
        assert g._alternate_peer_end(lg, rec, peer, v["body"], NOW) <= NOW
        return
    original = g._card
    def raced(*a, **kw):
        answer = original(*a, **kw)
        disturb()
        return answer
    monkeypatch.setattr(g, "_card", raced)
    assert g.current_player_card(lg, *key, raw, v["body"], v["card_groups"]) is None



@pytest.mark.parametrize("case", ["missing_proof", "proof_expired", "history_expired", "whole_second",
                                  "future", "unavailable", "ruled_out", "price_old", "invalid_clock"])
def test_donor_clocks_and_holds(sample, case):
    lg, v, key, donor, raw = sample
    rec = json.loads(raw)["record"]
    peer = json.loads(v["cards"][donor][0])
    assert g._alternate_peer_end(lg, rec, peer, v["body"], NOW) > NOW
    if case == "missing_proof":
        v["proof_until"] = None
    if case == "proof_expired":
        v["proof_until"] = NOW
    if case == "history_expired":
        peer["history_until"] = NOW
    if case == "whole_second":
        v["stats"][UD]["read_at"] = NOW - wl.FRESH
        peer["offer"]["seen_at"] = wl._iso(NOW - wl.FRESH + .875)
    if case == "future":
        v["stats"][UD]["read_at"] = NOW
        peer["offer"]["seen_at"] = wl._iso(NOW + .25)
    if case == "invalid_clock":
        peer["offer"]["seen_at"] = wl._iso(NOW - 7).rstrip("Z")
    if case == "unavailable":
        peer["offer"]["available"] = False
    if case == "ruled_out":
        peer["scout"]["hold"]["short"] = "Ruled out"
    if case == "price_old":
        peer["scout"]["hold"]["code"] = "price_old"
    v["cards"][donor] = (wl._dump(peer),)
    assert g._alternate_peer_end(lg, rec, peer, v["body"], NOW) <= NOW


@pytest.mark.parametrize("case", ["lost", "aliased", "extra_input", "donor_due", "exchange_due"])
def test_must_rebuild_one_exact_read(sample, monkeypatch, case):
    lg, v, key, donor, raw = sample
    prop = g.prop_key(json.loads(raw)["record"])
    original = g.build
    seen = []

    def changed(*args, **kwargs):
        out, reads, rows = original(*args, **kwargs)
        seen.append(prop in reads)
        if case == "lost":
            reads.pop(prop)
        if case == "aliased":
            reads["second"] = reads[prop]
        if case == "extra_input":
            reads[prop].inputs += 1
        if case == "donor_due":
            reads[prop].donor_until = NOW
        if case == "exchange_due":
            reads[prop].exchange_until = NOW
        return out, reads, rows

    monkeypatch.setattr(g, "build", changed)
    monkeypatch.setattr(g, "_read_of", lambda *_: pytest.fail("used a cached grade"))
    assert g.current_player_card(lg, *key, raw, v["body"], v["card_groups"]) is None
    assert seen == [True]

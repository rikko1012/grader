"""A visible standalone PP alternate can open while the full board renews.
All verification failures use the ordinary path or the resolver's rejection.
"""
import json
from types import SimpleNamespace

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as sports
from tests.test_current_card_cutoff_1229 import _board
from tests.test_market_ladders_1226 import NOW, PP, clock, slate  # noqa: F401


def _pin(mp, sport="nba", kind=None):
    mp.setenv("SCOUT_RESEARCH_1220", "1")
    mp.setenv("SCOUT_PP_LADDERS", "1")
    mp.setenv("SCOUT_FOREGROUND_ALT_1229", "1")
    mp.setattr(grades, "enabled", lambda: True)
    mp.setattr(grades.standard_line, "on", lambda: True)
    mp.setattr(self_audit, "holds_of", lambda *a: {})
    mp.setattr(grades, "_CARDS", grades._CARDS.copy())
    snap = _board(sport)
    src = slate(sport, False)
    if kind:
        from history_point import ladders
        standard = slate(sport, True)["books"][0]["rows"][0][:]
        standard[0], standard[11:14] = "alternate", [10.5, True, None]
        src["books"][0]["ladders"] = ladders.pack([(kind, standard)], [])
    view = listings.build(sport, snap, src, NOW)
    mp.setitem(sports._SNAP, sport, snap)
    mp.setattr(listings, "LIVE", {sport:view})
    key = next(iter(view["ladder_cards"]))
    assert sports.current_line(sport, *key) == (snap, view)
    status, raw = listings.line(view, *key)
    assert status == 200
    rec = json.loads(raw)["record"]
    prop = grades.prop_key(rec)
    # A stale primary with the same prop must never supply an alternate grade.
    old = dict(id=5, funding={"donor_until":NOW-1}, reads={prop:object()}, rows={key:("A",.97,"over")})
    mp.setattr(grades, "_OUT", {(sport, None):old})
    assert grades.regrading(sport)
    return SimpleNamespace(sport=sport, snap=snap, view=view, key=key, raw=raw, rec=rec, prop=prop, old=old)


def _direct(p):
    return grades.current_player_card(p.sport, *p.key, p.raw, p.view["body"], p.view["card_groups"])


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("kind", ["goblin", "demon", None])
def test_alternate_uses_exact_board_logic_without_an_expired_donor(monkeypatch, sport, kind):
    p = _pin(monkeypatch, sport, kind)
    assert p.rec["ladder_size"] == (1 if kind else 3)
    before = dict(grades.STATS), grades._CARDS.copy()
    with monkeypatch.context() as local:
        fail = lambda *a, **k: pytest.fail("joined league or used stale lookup")
        local.setattr(grades, "_read_of", fail)
        local.setattr(api, "std_ready", fail)
        status, fast = api._line_answer(None, sport, *p.key, foreground=True)
    assert status == 200 and (grades.STATS, grades._CARDS) == before
    assert grades._OUT[sport, None] is p.old
    grades.board_body(sport, p.view["body"], wait=True)
    assert fast == grades.card_body(sport, *p.key, p.raw)
    r = json.loads(fast)["record"]
    assert r["slip_ok"] is False and r["scout"]["units"] == 0 and r["scout"]["grade"] is None
    assert r["offer"] == p.rec["offer"] and r["market"] == p.rec["market"]


@pytest.mark.parametrize("case", ["other_book", "audit", "changed_audit", "background", "off", "no_group",
                                  "other_book_arrives", "unbound", "startup", "card_hold"])
def test_fallback_does_not_take_a_prepared_shortcut(monkeypatch, case):
    p = _pin(monkeypatch)
    def book():
        grades._OUT["nba", "fanduel"] = {"reads":{p.prop: object()}}
    if case == "other_book":
        book()
    if case == "other_book_arrives":
        old = grades._card
        def change(*a, **kw):
            ans = old(*a, **kw)
            book()
            return ans
        monkeypatch.setattr(grades, "_card", change)
    if case == "off":
        monkeypatch.setenv("SCOUT_FOREGROUND_ALT_1229","0")
    if case == "no_group":
        p.view["card_groups"] = None
    if case == "unbound":
        p.view["card_groups"] = bytes(bytearray(p.view["body"])), p.view["card_groups"][1]
    if case == "startup":
        grades._OUT.clear()
    if case == "audit":
        monkeypatch.setattr(self_audit, "board_body", lambda lg,body,snap:bytes(bytearray(body)))
    if case == "card_hold":
        monkeypatch.setattr(self_audit, "card_body", lambda *a:bytes(bytearray(a[-1])))
    if case == "changed_audit":
        gen = iter(range(1,1000))
        monkeypatch.setattr(self_audit,"gen",lambda:next(gen))
    called = []
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw:called.append(kw.get("card")) or False)
    assert api._line_answer(None, "nba", *p.key, foreground=case != "background") is None
    assert called == [p.key]


@pytest.mark.parametrize("case", ["period","combo","changed_side","identity","stake","gradeable","slip",
                                  "research","duplicate","second_book","terms","history_clock","expired","same_prop"])
def test_subset_identity_and_price_boundaries(monkeypatch, case):
    p = _pin(monkeypatch)
    d = json.loads(p.raw)
    rec, other = d["record"], None
    if case == "period":rec["market"]["period"] = "first_half"
    if case == "combo":rec["player"]["name"] = "Same + Other"
    if case == "changed_side":rec["offer"]["under"]["offered"] = False
    if case == "identity":rec["player"].update(id="provider", key="provider")
    if case == "stake":rec["scout"]["units"] = 1
    if case == "gradeable":rec["price_ladder_only"] = False
    if case == "slip":rec["slip_ok"] = True
    if case == "research":rec["research_only"] = False
    if case == "second_book":d["books"].append(d["books"][0].copy())
    if case == "terms":d["books"][0]["line"] += 1
    if case == "history_clock":rec["history_until"] = NOW
    if case == "expired":rec["inventory_until"] = NOW
    if case in ("same_prop", "duplicate"):
        other = json.loads(json.dumps(rec))
        if case == "same_prop":other["offer"]["offer_id"] = "different"
    p.raw = listings._dump(d)
    rows = [rec, other] if other else [rec]
    body = listings._dump({"records":rows})
    groups = listings._card_groups("nba", body, [listings._dump(r) for r in rows], [], {}, set(), {})
    assert grades.current_player_card("nba", *p.key, p.raw, body, groups) is None


def test_no_early_pair_renewal_for_specials(monkeypatch):
    p = _pin(monkeypatch)
    p.view.update(hold=NOW, pair_refresh=(NOW, NOW+20))
    for single in (False, True):
        assert not sports.current_line("nba", *p.key, player_only=single)


def test_withdrawal_while_serializing_discards_answer(monkeypatch):
    p = _pin(monkeypatch)
    old = grades._card
    def withdraw(*a, **kw):
        ans = old(*a, **kw)
        listings.LIVE["nba"] = dict(p.view, ladders={}, ladder_cards={})
        return ans
    monkeypatch.setattr(grades, "_card", withdraw)
    monkeypatch.setattr(sports, "snapshot", lambda *a:p.snap)
    monkeypatch.setattr(listings, "view", lambda *a:listings.LIVE["nba"])
    assert api._line_answer(None, "nba", *p.key, foreground=True) is None


def test_deadline_while_serializing_discards_answer(monkeypatch):
    p = _pin(monkeypatch)
    old = grades._card
    def expire(*a, **kw):
        ans = old(*a, **kw)
        monkeypatch.setattr(grades.time, "time", lambda:p.rec["inventory_until"])
        return ans
    monkeypatch.setattr(grades, "_card", expire)
    assert _direct(p) is None

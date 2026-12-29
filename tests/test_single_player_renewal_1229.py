"""A paired form nearing refresh need not queue an unrelated, verified single-player read."""
import json
import time
from collections import deque

import pytest

import card_ready
import grade_every as grades
import workspace_api as api
import workspace_listings as lists
import workspace_sports as sports
from history_point import paired
from tests.test_current_player_grades_1229 import _expired, _get, _never_wait
from tests.test_nfl_form_history_1226 import slate
from tests.test_paired_board_1214 import source
from tests.test_primary_withdrawal_1229 import _row


def _single(monkeypatch, sport="nfl", *, remaining=23):
    p = _expired(monkeypatch, sport, "prizepicks")
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    src = source(p.now) if sport == "nba" else slate()[1]
    book = src["books"][0]
    combo = book["rows"][-1]
    combo[1] = p.now + 3600
    proof = src["pair_forms"]
    pair, = proof["pairs"].values()
    pair.update(seen=p.now + remaining - paired.TTL)
    proof.update(at=p.now - 2, pairs={paired.signature(sport, combo): pair})
    row = _row(p, "listed")
    row[4] = p.x["name"]
    row[8:12] = (["longest_reception", "Longest Rec", "full_game", 26.5] if sport == "nfl"
                 else ["assists", "Assists", "full_game", 6.5])
    book.update(at=p.now - 4, rows=[combo, _row(p, "offer1"), row])
    history = [["2026-12-20", "DEN", 4], ["2026-12-18", "KC", 7], ["2026-12-09", "LAR", 6]]
    series = {lists._binding(sport, row): [p.x["pid"].split(":")[-1], history, None]}
    src["research"] = dict(v=1, league=sport, at=p.now - 1, series=series)
    p.view = lists.LIVE[sport] = lists.build(sport, p.snap, src, p.now)
    p.listed = next(k for k, (_, _, n) in p.view["cards"].items() if n == "listed")
    p.pair = next(k for k, (_, _, n) in p.view["cards"].items() if n != "listed")
    return p


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("listed,tick", [(True, 0), (True, 4), (False, 4)])
def test_full_game_single_uses_the_same_player_group_during_pair_refresh(monkeypatch, sport, listed, tick):
    p = _single(monkeypatch, sport)
    if listed:
        p.key = p.listed
    assert p.view["hold"] == p.now + 3
    monkeypatch.setattr(time, "time", lambda: p.now + tick)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    scopes = []
    build = grades.build

    def grade(sport, body, *a, **kw):
        scopes.append(json.loads(body)["records"])
        return build(sport, body, *a, **kw)

    monkeypatch.setattr(grades, "build", grade)
    status, card = _get(p)
    assert status == 200 and len(scopes) == 1 and len(scopes[0]) == 2
    assert all("pair_form" not in r for r in scopes[0])
    assert grades._OUT[sport, None] is p.old
    raw = api._line_for(p.srv, sport, *p.key, (p.snap, p.view))[1]
    grades.board_body(sport, p.view["body"], wait=True)
    assert len(scopes[-1]) == 3 and card == grades.card_body(sport, *p.key, raw)
    if listed:
        rec = json.loads(card)["record"]
        assert rec["research_only"] and rec["slip_ok"] is False and rec["inventory_only"]


def test_a_pair_too_near_expiry_to_attach_does_not_hold_other_cards(monkeypatch):
    p = _single(monkeypatch, remaining=lists.READ_TTL)
    assert "pair_form" not in json.loads(p.view["cards"][p.pair][0])
    assert p.view["hold"] > p.now and sports.current_line(p.lg, *p.key)


@pytest.mark.parametrize("change", [
    "other hold", "proof", "stop", "price", "age", "generation", "missing", "pulled", "groups", "source", "identity", "period",
    "alternate", "pair", "expired", "snapshot", "listing",
])
def test_only_a_current_verified_single_can_use_the_early_pair_window(monkeypatch, change):
    p = _single(monkeypatch)
    now = p.now + 4
    monkeypatch.setattr(time, "time", lambda: now)
    key = p.listed
    assert p.view["pair_refresh"] == (p.now + 3, p.now + 23)
    assert sports.current_line(p.lg, *key) is None
    assert sports.current_line(p.lg, *key, player_only=True)
    if change == "pair":
        key = p.pair
    elif change == "expired":
        now = p.now + 23
        p.view["at"] = p.snap["at"] = now - 1
    elif change in ("identity", "period", "alternate"):
        raw, history, name = p.view["cards"][key]
        rec = json.loads(raw)
        if change == "identity":
            rec["player"].update(id="nfl:prizepicks:1", key="unknown")
        else:
            rec["market"].update({"period": "first_half"} if change == "period" else {"line_type": "demon"})
        p.view["cards"][key] = lists._dump(rec), history, name
    else:
        {
            "other hold": lambda: p.view.update(hold=now),
            "proof": lambda: p.view.update(proof_until=now),
            "stop": lambda: p.view.update(stop=now),
            "price": lambda: p.snap.update(price_due=now),
            "age": lambda: p.view["stats"][p.book].update(read_at=now - lists.FRESH),
            "generation": lambda: p.snap.update(gen=55),
            "missing": lambda: p.view["missing"].update({key: now}),
            "pulled": lambda: p.view["omit"].add(key),
            "groups": lambda: p.view.pop("card_groups"),
            "source": lambda: p.view.update(body=bytes(bytearray(p.view["body"]))),
            "snapshot": lambda: p.snap.update(at=now - sports.BOARD_TTL),
            "listing": lambda: p.view.update(at=now - lists.READ_TTL),
        }[change]()
    assert sports.current_line(p.lg, *key, player_only=True) is None


@pytest.mark.parametrize("why", ["hold", "withdrawal", "replacement", "expired", "background"])
def test_declined_or_replaced_pair_pin_takes_ordinary_path(monkeypatch, why):
    p = _single(monkeypatch)
    p.key = p.listed
    now = p.now + 4
    monkeypatch.setattr(time, "time", lambda: now)
    original = grades.current_player_card
    passed = []

    def verify(*a, **kw):
        nonlocal now
        passed.append(True)
        doc = original(*a, **kw)
        if why == "expired":
            now = p.now + 23
        elif why == "withdrawal":
            lists.LIVE[p.lg] = dict(p.view, omit={p.key})
        elif why == "replacement":
            sports._SNAP[p.lg] = dict(p.snap, gen=5)
        return doc

    if why == "hold":
        import self_audit
        monkeypatch.setattr(self_audit, "card_body", lambda *a: bytes(bytearray(a[-1])))
    monkeypatch.setattr(grades, "current_player_card", verify)
    monkeypatch.setattr(sports, "snapshot", lambda *a: None)
    monkeypatch.setattr(lists, "view", lambda *a: None)
    assert api._line_answer(p.srv, p.lg, *p.key, foreground=why != "background") is None
    assert passed == ([] if why in ("hold", "background") else [True])
    assert grades._OUT[p.lg, None] is p.old


def test_member_timings_survive_a_full_ring_of_background_reads(monkeypatch):
    monkeypatch.setattr(card_ready, "SPORT_STEPS", deque(maxlen=400))
    monkeypatch.setattr(card_ready, "MEMBER_STEPS", deque(maxlen=400))
    card_ready.note("nfl", "standard_slow", 1587.3)
    for _ in range(501):
        card_ready.SPORT_STEPS.append({"sport": "nfl", "line": 3})
    timings = card_ready.stats()["ms"]
    assert timings["nfl"]["line"]["n"] == 400
    assert timings["nfl member"]["standard_slow"]["max"] == 1587.3


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_fresh_pair_window_after_initial_stale_listing_is_rechecked(monkeypatch, sport):
    p = _single(monkeypatch, sport)
    monkeypatch.setattr(time, "time", lambda: p.now + 4)
    lists.LIVE[sport] = dict(p.view, at=p.now - lists.READ_TTL)
    assert sports.current_line(sport, *p.key, player_only=True) is None
    refreshes = []

    def renew(*args):
        refreshes.append(1)
        lists.LIVE[sport] = p.view
        return p.view

    monkeypatch.setattr(sports, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(lists, "view", renew)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    status, card = _get(p)
    assert status == 200 and refreshes == [1]
    assert grades._OUT[sport, None] is p.old
    raw = api._line_for(p.srv, sport, *p.key, (p.snap, p.view))[1]
    grades.board_body(sport, p.view["body"], wait=True)
    assert card == grades.card_body(sport, *p.key, raw)


@pytest.mark.parametrize("reason", ["withdrawn", "expired", "mixed", "price"])
def test_renewed_pin_never_grants_a_card_with_invalid_evidence(monkeypatch, reason):
    p = _single(monkeypatch)
    now = p.now + 4
    monkeypatch.setattr(time, "time", lambda: now)
    lists.LIVE[p.lg] = dict(p.view, at=p.now - lists.READ_TTL)
    if reason == "withdrawn":
        p.view["omit"].add(p.key)
    elif reason == "expired":
        p.view["proof_until"] = now
    elif reason == "mixed":
        p.view["gen"] += 1
    else:
        p.snap["price_due"] = now

    def renew(*args):
        lists.LIVE[p.lg] = p.view
        return p.view

    monkeypatch.setattr(sports, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(lists, "view", renew)
    monkeypatch.setattr(grades, "current_player_card", lambda *a: pytest.fail("unsafe partial grade"))
    monkeypatch.setattr(api, "_line_once", lambda *a, **kw: None)
    assert _get(p)[0] == 404


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
@pytest.mark.parametrize("reason", ["fresh", "stale", "expired", "price", "withdrawn"])
def test_listing_arrives_during_player_read(monkeypatch, sport, book, reason):
    p = _expired(monkeypatch, sport, book)
    stale = dict(p.view, at=p.now - lists.READ_TTL)
    lists.LIVE[sport] = stale
    monkeypatch.setattr(sports, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(lists, "view", lambda *a: lists.LIVE[sport])
    actual = api._line_for
    reads, waited = [], []

    def detail(srv, sport, book, rid, published=None):
        reads.append(published is not None)
        result = actual(srv, sport, book, rid, published)
        if not published:
            if reason == "expired":
                p.view["proof_until"] = p.now
            if reason == "price":
                p.snap["price_due"] = p.now
            if reason == "withdrawn":
                p.view["omit"].add(p.key)
            if reason != "stale":
                lists.LIVE[sport] = p.view
        return result

    monkeypatch.setattr(api, "_line_for", detail)
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: waited.append(True) or False)
    assert sports.current_line(sport, *p.key, player_only=True) is None
    status, body = _get(p)
    if reason != "fresh":
        assert status == 404 and reads == [False]
        return
    assert status == 200 and not waited and reads == [False, True]
    assert grades._OUT[sport, None] is p.old
    raw = actual(p.srv, sport, *p.key, (p.snap, p.view))[1]
    grades.board_body(sport, p.view["body"], wait=True)
    assert body == grades.card_body(sport, *p.key, raw)

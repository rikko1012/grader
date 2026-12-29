"""An exact confirmed removal retires the board answer and any projections made from it."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import board_first as first
import board_handoff as handoff
import workspace_api as api
import workspace_listings as lists
import workspace_ready as ready
import workspace_sports as sports
from tests.test_grade_every_1223 import body, hist, row
from tests.test_primary_withdrawal_1229 import _expired, _merge, _quote, _refresh, _row


def _case(monkeypatch, sport="nfl"):
    p = _expired(monkeypatch, sport, "underdog")
    _refresh(monkeypatch, p)
    monkeypatch.setenv("SCOUT_LISTED_PULLED", "1")
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    monkeypatch.setattr(ready, "_cards", lambda *a: None)
    monkeypatch.setattr(ready, "_sources", lambda *a: ((), set(), ()))
    monkeypatch.setattr(api, "_with_comparison", lambda sport, snap, body, *a: body)
    monkeypatch.setattr(first, "on", lambda: True)
    monkeypatch.setattr(first, "_WORKER", [object()])  # Run the real queued pack synchronously.
    monkeypatch.setattr(first, "_extras", lambda *a: ({}, float("inf")))
    for mod, names in [(ready, ("_READY", "_ASKED", "WAITED")), (first, ("_KEPT", "_PENDING", "_SEEN", "_ALL")),
                       (handoff, ("_NOTED",))]:
        for name in names:
            monkeypatch.setattr(mod, name, {})
    for name in ("offer1", "offer2", "offer3"):
        _quote(p, p.book, name)
    p.snap["body"] = b'{"records":[' + b",".join(x["rec"] for x in p.snap["index"].values()) + b"]}"
    p.rows = [_row(p, name) for name in ("offer2", "offer3")]
    p.prev = _merge(p, p.now - 190, p.rows)
    assert p.key in p.prev["missing"] and not p.prev["omit"]
    p.srv = SimpleNamespace(compress_br=lambda body, mime: ("etag", body), _board_stale=lambda key: 60)
    p.made = []

    def make(srv, sport):
        p.made.append(sport)
        return api._league_board(srv, sport)

    p.make = make
    p.answer = lambda: ready.answer(p.srv, sport, p.make)
    p.old = ready.keep(p.srv, sport, *api._league_board(p.srv, sport), ready._sources(sport, p.now))
    assert p.key in _keys(p.old)
    return p


def _keys(answer):
    return {(r["offer"]["platform"], r["offer"]["offer_id"]) for r in json.loads(answer["body"])["records"]}


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("in_grace", [False, True])
def test_only_a_confirmed_pull_requires_a_new_board(monkeypatch, sport, in_grace):
    p = _case(monkeypatch, sport)
    assert p.answer() is p.old
    assert not _merge(p, p.now - 101, p.rows)["omit"]  # 89 seconds
    assert p.answer() is p.old
    assert not _merge(p, p.now - 70, p.rows[:1])["omit"]  # insufficient coverage
    assert p.answer() is p.old and not p.made
    if in_grace:
        p.old["until"] = p.now - 1
    latest = _merge(p, p.now - 58, p.rows)
    assert latest["omit"] == {p.key}
    got = p.answer()
    assert _keys(got) == _keys(p.old) - {p.key}
    assert got["body"] == api._league_board(p.srv, sport)[0]
    assert p.answer() is got and p.made == [sport]


def test_restart_and_first_page_caches_do_not_replay_the_removed_offer(monkeypatch):
    p = _case(monkeypatch)
    first._one(p.lg, *first._PENDING.pop(p.lg))
    assert first.get(p.srv, p.lg)
    before, missing = first.get_all(p.srv, [p.lg])
    assert not missing and p.key[1].encode() in before["raw"]
    assert p.lg in dict(handoff._answers(p.srv, p.now))
    _merge(p, p.now - 58, p.rows)
    assert p.lg not in dict(handoff._answers(p.srv, p.now))
    assert first.get(p.srv, p.lg) is None
    assert first.get_all(p.srv, [p.lg]) == (None, [p.lg])
    assert p.key not in _keys(p.answer())
    first._one(p.lg, *first._PENDING.pop(p.lg))
    after, missing = first.get_all(p.srv, [p.lg])
    assert not missing and p.key[1].encode() not in after["raw"]


@pytest.mark.parametrize("change", ["missing", "older", "expired", "future", "another_generation", "repriced", "restored"])
def test_no_invalidation_on_ordinary_price_updates_or_without_authority(monkeypatch, change):
    p = _case(monkeypatch)
    v = dict(p.prev, omit={p.key})
    if change == "missing":
        v = None
    elif change == "older":
        v["at"] -= 1
    elif change == "expired":
        v["stop"] = p.now
    elif change == "future":
        v["at"] += 1
    elif change == "another_generation":
        v.update(gen=p.snap["gen"] + 1, omit={("underdog", "s-other-game")})
    elif change == "repriced":
        v.update(omit=set(), payouts={p.key: (0.9, 1.1)})
    else:
        v = _merge(p, p.now - 15, [_row(p, "offer1"), *p.rows])
    lists.LIVE[p.lg] = v
    assert p.answer() is p.old and not p.made


def test_retained_pending_id_can_be_confirmed_after_a_new_snapshot(monkeypatch):
    p = _case(monkeypatch)
    p.snap = dict(p.snap, gen=p.snap["gen"] + 1)
    sports._SNAP[p.lg] = p.snap
    _merge(p, p.now - 58, p.rows)
    assert p.key not in _keys(p.answer())


def test_a_withdrawn_underdog_projection_cannot_fund_an_unchanged_prizepicks_line(monkeypatch):
    p = _case(monkeypatch)
    donor = row(1, sport="nfl", app="underdog", stat="rush_att", line=5.5,
                scout=dict(projection=5.45, p_side=.51, p_under=.51, p_over=.49, side="under",
                           hold=None, units=0, grade="Lean", model_version="model", read_rev="source-read"))
    donor["offer"]["offer_id"] = p.key[1]
    target = row(2, sport="nfl", app="prizepicks", stat="rush_att", line=6.5, history=hist(7, 7, 6.43),
                 inventory_only=True)
    for r in (donor, target):
        r["offer"].update(seen_at=lists._iso(p.now - 90), expires_at=lists._iso(p.now + 200))
        r["event"].update(start_utc=lists._iso(p.now + 3600), lock_utc=lists._iso(p.now + 3600))
    p.prev["body"] = body(donor, target, sport="nfl")
    old = ready.keep(p.srv, p.lg, *api._league_board(p.srv, p.lg), ready._sources(p.lg, p.now))
    before = json.loads(old["body"])["records"][-1]
    assert before["scout"]["ap"] == "model" and before["scout"]["projection"] == 5.45
    assert before["scout"]["donor_until"] > p.now
    latest = _merge(p, p.now - 58, p.rows)
    latest["body"] = body(target, sport="nfl")
    after, = json.loads(p.answer()["body"])["records"]
    assert after["offer"] == before["offer"]
    assert after["scout"]["ap"] == "form" and after["scout"]["grade"] == "Lean"
    assert after["scout"]["projection"] != 5.45 and "donor_until" not in after["scout"]


def test_an_older_background_pass_cannot_restore_a_confirmed_pull(monkeypatch):
    p = _case(monkeypatch)
    slow = api._league_board(p.srv, p.lg)
    _merge(p, p.now - 58, p.rows)
    replacement = p.answer()
    assert ready.keep(p.srv, p.lg, *slow, ready._sources(p.lg, p.now)) is None
    assert p.answer() is replacement and p.key not in _keys(replacement)


@pytest.mark.parametrize("stuck", [True, False])
def test_an_inline_build_rechecks_a_pull_during_grading_and_never_spins(monkeypatch, stuck):
    p = _case(monkeypatch)
    slow = api._league_board(p.srv, p.lg)
    _merge(p, p.now - 58, p.rows)
    make = p.make
    attempts = []

    def late(srv, sport):
        attempts.append(sport)
        return slow if stuck or len(attempts) == 1 else make(srv, sport)

    p.make = late
    if stuck:
        with pytest.raises(handoff.NotYet):
            p.answer()
    else:
        assert p.key not in _keys(p.answer())
    assert attempts == [p.lg, p.lg]


def test_simultaneous_readers_share_one_replacement(monkeypatch):
    p = _case(monkeypatch)
    _merge(p, p.now - 58, p.rows)
    gate = threading.Event()
    entered = threading.Event()
    make = p.make

    def blocked(*a):
        entered.set()
        assert gate.wait(5)
        return make(*a)

    p.make = blocked
    with ThreadPoolExecutor(max_workers=12) as pool:
        requests = [pool.submit(p.answer) for _ in range(40)]
        try:
            assert entered.wait(1)
        finally:
            gate.set()
        replies = [r.result() for r in requests]
    assert p.made == [p.lg]
    assert all(a is replies[0] for a in replies) and p.key not in _keys(replies[0])

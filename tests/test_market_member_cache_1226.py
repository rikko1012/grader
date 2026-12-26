"""The market-tools response cache must retain one current sheet, never long-lived
copies of each previous one. Membership decisions stay on the parsed sheet.
"""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

import workspace_markets as wm


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(wm, "_CUT", {})


def sheet(gen=0):
    sport = {"ev": [], "arbitrage": [], "flagged": [], "excluded": {"owner": 1}}
    return json.dumps({"generation": gen, "sports": dict.fromkeys(["nba", "cs2", "new"], sport),
                       "method": {"ev": "owner"}}).encode()


def test_memberships_filter_the_actual_body_including_new_sports(monkeypatch):
    calls = []
    cut = wm.for_member

    def record(*a, **kw):
        calls.append(1)
        return cut(*a, **kw)
    monkeypatch.setattr(wm, "for_member", record)
    body = sheet()
    member = wm.member_bytes(body, {"nba": True})
    assert wm.member_bytes(body, {"nba": True, "tennis": True, "new": False}) is member
    assert len(calls) == 1
    assert json.loads(member) == cut(body, {"nba": True})
    other = wm.member_bytes(body, {"nba": True, "new": True})
    assert set(json.loads(other)["sports"]) == {"nba", "new"}
    owner = wm.member_bytes(body, {"nba": True}, owner=True)
    assert json.loads(owner) == cut(body, {"nba": True}, owner=True)
    assert json.loads(owner)["method"]["ev"] == "owner"
    assert "ev" not in json.loads(member)["method"]
    assert wm.member_bytes(body, {"nba": True}) is member
    assert len(calls) == 3


def test_a_new_body_retires_every_prior_member_copy_even_on_a_different_sport():
    old = sheet(1)
    member = wm.member_bytes(old, {"nba": True})
    owner = wm.member_bytes(old, {"nba": True}, True)
    now = sheet(2)
    new = wm.member_bytes(now, {"cs2": True})
    assert json.loads(new)["generation"] == 2
    assert wm.member_bytes(old, {"nba": True}) is not member
    assert wm.member_bytes(old, {"nba": True}, True) is not owner


def test_equal_bodies_still_require_the_same_object():
    a = sheet()
    b = bytes(bytearray(a))
    assert a == b and a is not b
    assert wm.member_bytes(a, {"nba": True}) is not wm.member_bytes(b, {"nba": True})


def test_concurrent_identical_permissions_use_one_cut(monkeypatch):
    calls = []
    cut = wm.for_member

    def count(*a, **kw):
        calls.append(1)
        return cut(*a, **kw)
    monkeypatch.setattr(wm, "for_member", count)
    body = sheet()
    with ThreadPoolExecutor(max_workers=6) as pool:
        copies = list(pool.map(lambda i: wm.member_bytes(body, {"nba": True, f"other_{i}": True}), range(24)))
    assert len(calls) == 1
    assert all(c is copies[0] for c in copies)


def test_budget_includes_source_and_outputs(monkeypatch):
    body = sheet()
    a = wm.member_bytes(body, {"nba": True})
    b = wm.member_bytes(body, {"cs2": True})
    wm._CUT.clear()
    monkeypatch.setattr(wm, "CUT_MAX_BYTES", len(body) + max(len(a), len(b)), raising=False)
    a1 = wm.member_bytes(body, {"nba": True})
    assert wm.member_bytes(body, {"nba": True}) is a1
    b1 = wm.member_bytes(body, {"cs2": True})
    assert wm.member_bytes(body, {"cs2": True}) is b1
    assert wm.member_bytes(body, {"nba": True}) is not a1
    monkeypatch.setattr(wm, "CUT_MAX_BYTES", len(body) + len(a) - 1, raising=False)
    wm._CUT.clear()
    over = wm.member_bytes(body, {"nba": True})
    assert over == a
    assert wm.member_bytes(body, {"nba": True}) is not over


def test_separate_sport_sets_stay_bounded_and_absent_permissions_fail_closed():
    sports = [f"league{i}" for i in range(7)]
    body = json.dumps({"sports": {s: {"ev": [], "arbitrage": []} for s in sports}}).encode()
    empty = wm.member_bytes(body, None)
    assert not json.loads(empty)["sports"]
    for i in range(1, 65):
        allowed = {s: True for j, s in enumerate(sports) if i & (1 << j)}
        view = wm.member_bytes(body, allowed)
        assert set(json.loads(view)["sports"]) == set(allowed)
    assert wm.member_bytes(body, {}) is not empty


def test_failed_decode_never_returns_an_old_cut_or_poisons_a_retry():
    body = sheet()
    first = wm.member_bytes(body, {"new": True})
    with pytest.raises(json.JSONDecodeError):
        wm.member_bytes(b"{", {"new": True})
    assert wm.member_bytes(body, {"new": True}) == first

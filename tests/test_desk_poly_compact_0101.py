"""Keep late live pages only when their complete normalized cache is small."""
import collections

import pytest

import workspace_desk_poly as poly


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(poly, "_GAMES", collections.OrderedDict())
    monkeypatch.setattr(poly, "_SENDS", collections.deque(maxlen=210))


def store(sport, offset=0, *, size=1, body=None, empty=False):
    key=(sport, offset)
    game={"until": 89000, "name": "A vs B"}
    market={"type": "winner", "question": "Winner?" if body is None else body}
    listing=[] if empty else [(game, [market]*size)]
    poly._store(key, 1, (listing, None), frozenset({("id", str(offset))}))
    assert key in poly._GAMES
    return key


def compact():
    for s in poly.SUPPORTED[:12]:
        store(s)
    store("cbb", 10)
    assert len(poly._GAMES)==13


def test_small_simultaneous_leagues_keep_continuations_and_never_more_than_16():
    compact()
    for s in poly.SUPPORTED[12:]:
        store(s)
    store("cbb", 20)
    assert len(poly._GAMES)==16 and poly._listing_bytes(poly._GAMES)<=128*1024
    # The seventeenth still forces eviction. A refresh keeps its own key.
    oldest=next(iter(poly._GAMES))
    store("cbb", 30)
    assert len(poly._GAMES)==16 and oldest not in poly._GAMES
    store("cbb",10)
    assert len(poly._GAMES)==16 and next(reversed(poly._GAMES))==("cbb",10)
    # No new transport, enlarged hourly rate or change to scheduling policy.
    assert not poly._SENDS and poly._SENDS.maxlen==210 and poly._LISTING_PAGES==12


@pytest.mark.parametrize("change", [
    {"size":89}, {"body":"a"*131072}, {"body":"🏀"*34000}, {"body":object()},
])
def test_heavy_or_unknown_page_releases_overflow_immediately(change):
    compact()
    store("cbb",10,**change)
    assert len(poly._GAMES)==12


def test_slots_are_not_unbounded_on_small_first_pages_or_empty_leagues():
    for s in poly.SUPPORTED:
        store(s)
    assert len(poly._GAMES)==12
    for i in range(20):
        store("cbb",10*i,empty=True)
        assert len(poly._GAMES)==12


def test_count_ceiling_is_for_the_entire_cache_and_keeps_legacy_hard_limit():
    compact()
    store("cbb",10,size=77)
    assert len(poly._GAMES)==12  # 12 other markets + 77 exceeds 88.
    store("cbb",10,size=1800)
    store("nba",10,size=1701)
    assert sum(len(ms) for _,(groups,_),_ in poly._GAMES.values() for _,ms in groups)<=3500


def test_terminal_and_overlap_still_retire_siblings_at_full_occupancy():
    compact()
    store("cbb",20)
    poly._supersede("cbb",10,frozenset({("id","0")}),True)
    assert ("cbb",0) not in poly._GAMES and ("cbb",20) not in poly._GAMES
    assert ("cbb",10) in poly._GAMES and ("nba",0) in poly._GAMES

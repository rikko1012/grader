"""Index alignment across independent sports and web cache refreshes."""
import sys
from types import SimpleNamespace

import pytest
import member_coverage as audit
from tests.test_member_watch_1226 import sample, pack, NOW


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setitem(sys.modules, "self_audit", SimpleNamespace(_CACHE={}))
    monkeypatch.setitem(sys.modules, "workspace_listings", SimpleNamespace(LIVE={}))
    monkeypatch.setitem(sys.modules, "supplemental_quotes", SimpleNamespace(CACHE={}))
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "1")


@pytest.mark.parametrize("sport", ["nfl", "dota"])
@pytest.mark.parametrize("missing", [True, False])
def test_new_snapshot_does_not_erase_evidence_of_a_missing_card_or_invent_it(monkeypatch,sport,missing):
    body = pack(sample())
    stub = {"src": body, "body": body, "id": 117, "at": NOW-10}
    grader = SimpleNamespace(enabled=lambda:True, empty=lambda _:False, _OUT={(sport,None):stub})
    index = {} if missing else {("prizepicks","r1"):object()}
    snap = dict(gen=3, at=NOW-15, index=index, body=body)
    listing = None
    if sport=="nfl":
        snap.update(body=pack(),index={})
        listing = dict(body=body,cards=index,gen=3,at=NOW-12,stop=NOW+10)
    proof = audit.bind(sport,snap,listing,body,NOW-3,grader)
    assert proof and proof[2]==tuple(index)
    index.clear()
    newer = dict(snap, body=pack(sample("changed")), index={})
    monkeypatch.setattr(audit,"_snap",lambda _:newer)
    entry = dict(at=NOW-3,snap_at=NOW-15,until=NOW+10,coverage=proof)
    owner = SimpleNamespace(_READY={sport:entry},BOARD_S=90,_limits=lambda _:(120,7,10))
    monkeypatch.setitem(sys.modules,"workspace_ready" if sport=="nfl" else "league_ready",owner)
    data = audit._observe(sport,NOW,grader)
    assert data["evidence"] == "served" and data["index_checked"]
    assert data["counts"].get("not_indexed",0) == int(missing)
    assert audit._observe(sport,NOW+10,grader)["state"] == "waiting"
    entry["hard"] = NOW
    assert audit._observe(sport,NOW,grader)["state"] == "waiting"
    entry.pop("hard")
    grader._OUT[sport,None] = dict(stub)
    assert audit._observe(sport,NOW,grader)["state"] == "waiting"


def test_only_byte_identical_refresh_can_use_the_new_index():
    b = pack(sample())
    clone = memoryview(b).tobytes()
    assert clone is not b
    assert audit._origin("dota",b,dict(body=clone,index={}),NOW)[0]
    assert not audit._origin("dota",b,dict(body=b+b" ",index={}),NOW)[0]


def test_stale_held_disabled_unproved_and_ungraded_answers_get_no_receipt(monkeypatch):
    b = pack(sample())
    snap = dict(at=NOW-1,body=b,index={},gen=1)
    stub = dict(src=b,body=b,id=403,at=NOW-1)
    grader = SimpleNamespace(_OUT={("nfl",None):stub})
    assert not audit.bind("nfl",snap,None,pack(sample()),NOW,grader)
    stub["failures"]=1
    assert not audit.bind("nfl",snap,None,b,NOW,grader)
    stub.pop("failures")
    listing = dict(body=b,cards={},gen=1,at=NOW-5,stop=NOW)
    assert not audit.bind("nfl",dict(snap,body=pack()),listing,b,NOW,grader)
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE","0")
    assert not audit.bind("nfl",snap,None,b,NOW,grader)

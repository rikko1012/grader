"""The member board, cached card, manual tracker and Auto-build share the earlier soccer lock."""
from datetime import datetime, timedelta, timezone
import json
import pytest

import workspace_expansion as service


@pytest.fixture
def fixture(monkeypatch):
    now = datetime.now(timezone.utc)
    def at(sec):
        return (now+timedelta(seconds=sec)).isoformat()
    r = dict(sport="soccer", platform="prizepicks", offer_id="today", player_id="a",
             player="Player", role="Keeper", team="A", opponent="B", match="A vs B",
             event_id="pp:11", stat="saves", label="Saves", scope="full_game",
             variant="standard", sides={"over":{}, "under":{}}, revision="r1",
             line=3.5, observed_at=at(-10), start=at(1850))
    ident = dict(event_id="soccer:espn:ksa.1:1:1",player_id="player:1",competition="ksa.1")
    g = dict(identity=ident, scope="regulation", games=[dict(event_id="x", value=4, date=at(-5*86400),
             source="espn",known_at=at(-4*86400))],
             event=dict(event_id=ident["event_id"], start=at(50), status="scheduled"))
    d = dict(sport="soccer", offers=[r], research={service._key(r):g},
             sources={"prizepicks":{"ok":True,"checked_at":at(-10)}},
             research_at=at(-9), built_at=at(-8))
    monkeypatch.setattr(service, "_current_document", lambda *a, **k:(d,False))
    monkeypatch.setitem(service._LINKED,"soccer",set())
    monkeypatch.setitem(service._SNAP,"soccer",{})
    def board():
        code,body=service._build(None,"soccer")
        assert code==200
        return json.loads(body)["records"]
    return d,r,g,at,board


def test_early_close_before_a_later_book_timestamp(fixture):
    doc,offer,research,at,board=fixture
    row, = board()
    evt=row["event"]
    assert evt["start_utc"]==evt["lock_utc"]==at(50)
    assert offer["start"]==at(1850) and offer["revision"]=="r1"
    assert len(service._SNAP["soccer"]["index"])==1
    assert next(iter(service._SNAP["soccer"]["index"].values()))["rec"]["event"] == evt
    research["event"]["start"]=at(-1)
    assert board()==[] and service._SNAP["soccer"]["index"]=={}


def test_next_kickoff_does_not_extend_book_deadline(fixture):
    _,offer,research,at,board=fixture
    offer["start"]=at(20)
    row,=board()
    assert row["event"]["lock_utc"]==at(20)
    assert row["event"]["start_utc"]==at(50)


def test_no_early_start_from_unrelated_or_ambiguous_facts(fixture):
    _,offer,research,at,board=fixture
    research["event"]["event_id"]="other"
    assert board()==[]
    research.pop("event")
    assert board()[0]["event"]["lock_utc"]==offer["start"]


@pytest.mark.parametrize("change", [dict(start="bad"),dict(start="2026-05-05T17:30:00"),
                                    dict(status="in_progress"),dict(status="postponed")])
def test_unconfirmed_fixture_never_carries_prior_pick(fixture,change):
    _,_,research,_,board=fixture
    assert board()
    research["event"].update(change)
    assert board()==[]
    assert not service._SNAP["soccer"]["index"]


def test_history_refresh_respects_earliest_known_lock(fixture):
    _,offer,research,at,board=fixture
    assert board()
    research["games"] = [{"source": "espn", "date": at(-100), "value": "missing"}]
    row,=board()
    assert row["event"]["lock_utc"] == at(50)
    assert not service._SNAP["soccer"]["index"]
    assert offer["start"] == at(1850)
    research["event"]["start"]=at(-1)
    assert board()==[]

"""Losing one price mid-build must not drop live prices for other events."""
import json

import pytest

import background_turn as bt
from gradecore import market_tools as mt
import server
import workspace_books as wb
import workspace_markets as wm
from tests.test_market_first_cut_1226 import reader  # noqa: F401
from tests.test_market_quote_deadline_1226 import market  # noqa: F401


def quote(at, id, book="fanduel", **changes):
    r = dict(id=id, book=book, book_label=book.title(), kind="sportsbook",
             start_utc=wb._iso(at+180), lock_utc=wb._iso(at+150), seen_at=wb._iso(at))
    r.update(changes)
    return r


@pytest.mark.parametrize("kind", ["lock", "start", "consensus", "model", "pair", "stale", "leg"])
def test_retire_only_expired_positives_and_never_rebuild(reader,market,monkeypatch,kind):
    saved = []
    monkeypatch.setattr(wm,"_log",lambda d:saved.append(json.dumps(d)))
    first = market.at
    market.delay = 1
    market.row = quote(first, "gone", "draftkings")
    if kind in ("lock", "start", "consensus"):
        market.row[{"lock":"lock_utc","start":"start_utc","consensus":"consensus_until"}[kind]]=wb._iso(first+1)
    elif kind in ("model","stale"):
        if kind=="model":
            market.section="ev_model"
        market.row["seen_at"]=wb._iso(first-mt.EV_STALE_S+1)
    else:
        market.section="arbitrage"
        a=quote(first,"a","draftkings")
        if kind=="leg":
            a["lock_utc"]=wb._iso(first+1)
        else:
            a["seen_at"]=wb._iso(first-mt.ARB_MAX_AGE_S+1)
        market.row["legs"]=[a,quote(first,"b","betmgm")]
    base=wm.build
    def build(srv):
        doc=base(srv)
        doc["sports"]["nba"].setdefault("ev",[]).extend([quote(first,"ok1"),quote(first,"ok2")])
        doc["sports"]["nfl"]["ev"]=[quote(first,"private","betmgm")]
        doc["books"]=wm._books(doc["sports"].values())
        return doc
    monkeypatch.setattr(wm,"build",build)
    st, doc=reader.read()
    assert st==200 and list(doc["sports"])==["nba"]
    assert [r["id"] for r in doc["sports"]["nba"]["ev"]]==["ok1","ok2"]
    assert "gone" not in str(doc) and "private" not in str(doc) and "secret" not in str(doc)
    assert len(saved)==1 and "gone" not in saved[0] and "draftkings" not in saved[0]
    assert reader.read()==(st,doc)
    assert reader.builds==1 and reader.cuts==[650]
    assert bt.report()["by_class"]["cold"]["sheet"]["partial_expiry"]==1
    assert ("ws_market_sheet", 1) in server._RESULTS


def test_partial_expiry_is_not_a_source_revision_bypass(reader,market,monkeypatch):
    base=wm.build
    market.delay=1
    def mixed(srv):
        doc=base(srv)
        doc["sports"]["nba"]["ev"].append(quote(market.at,"ok"))
        return doc
    monkeypatch.setattr(wm,"build",mixed)
    old=wm._new_cut
    def revise(*args,**kwargs):
        answer=old(*args,**kwargs)
        reader.source+=1
        return answer
    monkeypatch.setattr(wm,"_new_cut",revise)
    assert reader.read()==(503,{"error":"market_tools_unavailable"})
    assert reader.builds==1

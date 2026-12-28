"""One source offer can arrive via two endpoints. Both views must count the same distinct offers."""
from datetime import datetime, timezone
import json

import pytest

import workspace_books as wb
import workspace_api
import book_providers
from tests.test_page_restart_1223 import cut, run, NODE, HUB
from tests.test_all_props_1222 import Srv

NOW = 1798470000
A, B = ("s-" + c*24 for c in ("a", "b"))


def quote(ref, tread, book="fanduel", sport="nba"):
    return {"event": {}, "sport": sport, "extra": {"comparison_ref":ref},
            "offer": {"platform":book, "offer_id":"x-" + wb._sha(book, ref)[:24],
                      "expires_at":datetime.fromtimestamp(tread, timezone.utc).isoformat()}}


@pytest.fixture
def count(monkeypatch):
    monkeypatch.setattr(wb,"_LINES",{})
    monkeypatch.delenv("SCOUT_BOOK_UNION_1228",raising=False)
    return lambda n: wb.comparison_refs("nba","fanduel",n,NOW)


@pytest.mark.parametrize("restored", [True,False])
def test_only_an_active_proven_reference_can_remove_a_duplicate(count,restored):
    rows = [quote(A,NOW+30),quote(B,NOW),quote(B,NOW+1,"other"),quote(B,NOW+5,sport="nfl"),
            quote("vendor-private",NOW+10),quote(B,NOW+1)]
    rows[-1]["offer"]["offer_id"]="x-"+"0"*24
    wb._note_lines("nba","fanduel",b"data", {"feed":{"state":"ok"},"records":rows,
                 "coverage":{"board_subjects":5, "covered_subjects":5}},restored=restored)
    assert count(5)==[A]
    assert not count(None) and not count(0) and not count(4)
    assert not wb.comparison_refs("nba","fanduel",2,NOW+30)


def test_count_response_is_scoped_and_a_failed_build_cannot_reuse_an_old_match(monkeypatch,count):
    monkeypatch.setattr(book_providers,"enabled_ids",lambda:["fanduel"])
    monkeypatch.setattr(book_providers,"providers",lambda:{"fanduel":{"sports":["nba"]}})
    monkeypatch.setattr(workspace_api,"_BOOK_LINES_GOOD",{})
    monkeypatch.setattr(workspace_api,"_BOOK_LINES_AT",{})
    monkeypatch.setattr(workspace_api.time,"time",lambda:NOW)
    doc={"feed":{"state":"ok"},"records":[quote(A,NOW+10)]}
    wb._note_lines("nba","fanduel",b"data",doc)
    monkeypatch.setattr(wb,"open_lines",lambda *a:1)
    def read():
        s,b=workspace_api._book_lines(Srv(),("nba",))
        assert s==200
        return json.loads(b)
    assert read()["feeds"]["fanduel"]["nba"]["also_on_board"]==[A]
    monkeypatch.setattr(wb,"open_lines",lambda *a:None)
    assert "also_on_board" not in str(read())


def test_rollback_omits_new_links(monkeypatch,count):
    monkeypatch.setenv("SCOUT_BOOK_UNION_1228","0")
    wb._note_lines("nba","fanduel",b"data", {"feed":{"state":"ok"},"records":[quote(A,NOW+10)]})
    assert not count(1)


JS=cut(HUB,"  function bookRowsOnce(", "  const boardSource=")+cut(HUB,"  const primaryBookCount=", "  function bookLinesState")


@pytest.mark.skipif(not NODE, reason="node is needed")
def test_picker_and_rows_count_distinct_offers_without_mixing_price_or_permissions(tmp_path):
    run(JS + r"""
const ref='s-'+'a'.repeat(24);
const m={sport:'nba',market:{stat:'points',period:'full_game'},event:{id:'e'},player:{id:'1'},
         offer:{platform:'fanduel',offer_id:'x-abc',line:16.5,seen_at:'2026-12-01T01:00:00Z'},
         extra:{comparison_ref:ref,comparison_seen:'2026-12-01T01:00:00.456Z'},scout:{grade:'B'}};
const q={...m,comparison_only:true,offer:{...m.offer,offer_id:ref,seen_at:m.extra.comparison_seen},extra:null,scout:{grade:null}};
const q2={...q,offer:{...q.offer,offer_id:'s-'+'b'.repeat(24)}};
const H={bookLines:{fanduel:{nba:2}},bookFeeds:{fanduel:{nba:{also_on_board:[ref]}}}};
const C={started:()=>false},unavailableReason=r=>r.old,includeAlternates=()=>false,playerAlternate=r=>r.alt;
const supplemental=()=>[q,q2],additionalCount=()=>2;
assert.equal(bookCount('fanduel','nba'),3);
assert.deepEqual(bookRowsOnce([m],[q,q2]),[m,q2]);
H.bookFresh=new Set();
assert.equal(bookCount('fanduel','nba'),2);
for(const change of [{old:true},{alt:true}]){
  assert.deepEqual(bookRowsOnce([{...m,...change}],[q]),[q]);
}
for(const change of [{sport:'nfl'},{event:{id:'b'}},{player:{id:'2'}},{market:{stat:'points',period:'half'}},
    {offer:{...m.offer,platform:'bovada'}},{offer:{...m.offer,line:17.5}},{extra:{}}]){
  assert.equal(bookRowsOnce([{...m,...change}],[q]).length,2);
}
const later={...q,offer:{...q.offer,seen_at:'2026-12-01T01:00:00.999Z'}};
assert.deepEqual(bookRowsOnce([m],[later]),[later]);
assert.equal(later.scout.grade,null);
assert.equal(m.scout.grade,'B');
""",tmp_path)

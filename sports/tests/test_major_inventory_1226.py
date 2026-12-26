"""NBA/NFL private proof from each raw feed, even when aggregate counts match."""
import json
from copy import deepcopy

import pytest

from sports import listed, listed_coverage as audit, pp_slate as pp, ud_slate as ud
from sports.tests.test_period_inventory_1213 import chunks, ppdoc, dogdoc, NOW
from sports.tests.test_ladders_1226 import slate

PP,UD=listed.APPS


def test_scheduler_and_read_switches_control_expected_receipts(monkeypatch):
    for key in ("SCOUT_NEW_SPORTS_HISTORY", "SCOUT_PERIOD_LISTINGS", "SCOUT_MAJOR_INVENTORY_AUDIT",
                "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED", "SCOUT_NEW_SPORTS_PP_SCHED"):
        monkeypatch.setenv(key, "1")
    for app in (PP, UD):
        monkeypatch.delenv("SCOUT_NEW_SPORTS_" + app.upper(), raising=False)
    assert audit.expected() == [PP, UD]
    monkeypatch.setenv("SCOUT_NEW_SPORTS_PP_SCHED", "0")
    assert audit.expected() == [UD]
    monkeypatch.setenv("SCOUT_NEW_SPORTS_UNDERDOG", "0")
    assert audit.expected() == []
    monkeypatch.setenv("SCOUT_NEW_SPORTS_PP_SCHED", "1")
    monkeypatch.setenv("SCOUT_MAJOR_INVENTORY_AUDIT", "0")
    assert audit.expected() == []


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for k in ("SCOUT_PP_COMBINED","SCOUT_UD_COMBINED","SCOUT_MAJOR_INVENTORY_AUDIT",
              "SCOUT_PERIOD_LISTINGS","SCOUT_PP_LADDERS"):
        monkeypatch.setenv(k,"1")


def run(root,book,body,at=NOW):
    provider=pp if book==PP else ud
    header=provider.save_stream(root/provider.FILE,chunks(body),at)
    source=pp.listed_now(root/pp.FILE) if book==PP else ud.listed_now(root/ud.FILE,at+1)
    checks=audit.status(root,{book:source},at+1)
    assert "Player" not in json.dumps(checks) and "offer2" not in json.dumps(checks)
    return next(row for row in checks if row.get("sport")==("nba" if book==PP else "nfl"))


def test_pp_known_prices_missing_sides_and_identity_never_exposed(tmp_path):
    result=run(tmp_path,PP,slate())
    assert result["state"]=="ok" and result["same"]==result["published"]==5
    assert result["source_rows"]==result["received"]==6 and result["no_side"]==1
    assert not audit.alerts([result])
    raw=audit._path(tmp_path,PP).read_text()
    assert "One Player" not in raw and "new-id" not in raw
    assert len(raw)<audit.MAX_STATUS


def test_one_open_ud_side_receipt_and_both_inactive(tmp_path):
    result=run(tmp_path,UD,dogdoc())
    assert result["state"]=="ok" and result["same"]==result["expected"]==result["received"]==1
    body=dogdoc()
    body["over_under_lines"][0]["options"][0]["status"]="suspended"
    closed=run(tmp_path,UD,body,NOW+1)
    assert closed["state"]=="ok" and closed["no_side"]==1 and closed["same"]==0
    assert not audit.alerts([closed])


@pytest.mark.parametrize("idx,value",[(0,"replaced"),(1,NOW+2500),(2,"wrong_game"),(3,"wrong_player"),
                                     (8,"rush_yds"),(9,"Other"),(10,"full_game"),(11,99.5),
                                     (12,1.07),(13,True),(13,1.5),(15,NOW+700)])
def test_same_count_mutations_in_actual_published_file_warn(tmp_path,monkeypatch,idx,value):
    write=listed.write
    def altered(root,sport,book,doc):
        if sport=="nfl":
            doc=deepcopy(doc)
            doc["rows"][0][idx]=value
        return write(root,sport,book,doc)
    monkeypatch.setattr(listed,"write",altered)
    r=run(tmp_path,UD,dogdoc())
    assert r["state"]=="partial" and r["expected"]==r["published"]==1
    assert r["same"]==0 and r["changed"]==int(idx!=0)
    assert r["missing"]==r["unexpected"]==int(idx==0)
    warning,=audit.alerts([r])
    assert warning["level"]=="warn" and warning["code"]=="major_inventory_coverage"
    assert "replaced" not in json.dumps(warning)


@pytest.mark.parametrize("case",["wrong_offer","changed_price","changed_scope","side","kind","dropped_group","drop_at_source"])
def test_alternate_price_integrity(tmp_path,monkeypatch,case):
    write=listed.write
    def altered(root,sport,book,doc):
        if sport=="nba":
            doc=deepcopy(doc)
            group,rungs=doc["ladders"][0]
            if case=="wrong_offer":rungs[0][0]="one-was-lost"
            if case=="changed_price":rungs[0][2]=88.5
            if case=="changed_scope":group[9]="full_game"
            if case=="side":rungs[0][3]=2
            if case=="kind":rungs[0][1]="standard"
            if case=="dropped_group":doc.pop("ladders")
        return write(root,sport,book,doc)
    if case=="drop_at_source":
        method=listed.Observer._pp
        def ignore(self,k,r):
            if k!="data" or r["id"]!="p1":method(self,k,r)
        monkeypatch.setattr(listed.Observer,"_pp",ignore)
    monkeypatch.setattr(listed,"write",altered)
    r=run(tmp_path,PP,slate())
    assert r["state"]=="partial" and r["missing"]+r["changed"]>0 and audit.alerts([r])


def test_suppressed_or_failed_output_explicit_even_when_previous_file_survives(tmp_path,monkeypatch):
    assert run(tmp_path,UD,dogdoc())["same"]==1
    old=listed._path(tmp_path,"nfl",UD).read_bytes()
    monkeypatch.setattr(listed,"write",lambda *args:None)
    r=run(tmp_path,UD,dogdoc(),NOW+10)
    assert r["incomplete"]==1 and audit.alerts([r])
    assert listed._path(tmp_path,"nfl",UD).read_bytes()==old


def test_bound_and_independent_source_denominator(tmp_path,monkeypatch):
    monkeypatch.setattr(audit,"MAX_CHOICES",1)
    r=run(tmp_path,PP,slate())
    assert r["truncated"]==4 and r["no_side"]==1 and r["state"]=="partial"
    monkeypatch.setattr(audit.Read,"accept",lambda *args:None)
    r=run(tmp_path,UD,dogdoc(),NOW+1)
    assert r["source_gap"]==1 and r["unexpected"]==1 and audit.alerts([r])


def test_rollback_disabled_optional_and_stale_reports_do_not_alert(tmp_path,monkeypatch):
    monkeypatch.setenv("SCOUT_PP_LADDERS","0")
    r=run(tmp_path,PP,slate())
    assert r["disabled"]==5 and r["same"]==1 and not audit.alerts([r])
    raw=pp.listed_now(tmp_path/pp.FILE)
    old=audit._path(tmp_path,PP).read_bytes()
    assert audit.status(tmp_path,{PP:raw},NOW+pp.MAX_AGE)==[]
    assert audit.status(tmp_path,{PP:raw},NOW-1)==[]
    assert audit.status(tmp_path,{PP:dict(raw,at=NOW+1)},NOW+2)==[dict(book=PP,state="unknown")]
    monkeypatch.setenv("SCOUT_MAJOR_INVENTORY_AUDIT","0")
    pp.save_stream(tmp_path/pp.FILE,chunks(ppdoc()),NOW+2)
    assert audit._path(tmp_path,PP).read_bytes()==old and audit.status(tmp_path,{PP:raw},NOW+3)==[]


def test_malformed_status_and_optional_io_failure_cannot_clear_the_inventory(tmp_path,monkeypatch):
    run(tmp_path,UD,dogdoc())
    out=audit._path(tmp_path,UD)
    d=json.loads(out.read_text())
    d["sports"]["nfl"].update(same=True,player="private")
    out.write_text(json.dumps(d))
    src=ud.listed_now(tmp_path/ud.FILE,NOW+1)
    assert audit.status(tmp_path,{UD:src},NOW+1)==[dict(book=UD,state="unknown")]
    monkeypatch.setattr(audit,"_path",lambda root,app:tmp_path/"missing"/"unused.json")
    ud.save_stream(tmp_path/ud.FILE,chunks(dogdoc()),NOW+2)
    assert json.loads(listed._path(tmp_path,"nfl",UD).read_bytes())["at"]==NOW+2

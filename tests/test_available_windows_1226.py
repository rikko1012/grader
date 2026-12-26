"""Verify the sport picker, extra book tabs and Genie agree on closed lines."""
import json
import time
from types import SimpleNamespace

import pytest

import book_tabs
import workspace_api as api
import workspace_books as wb
import workspace_listings as listings

NOW = 1_820_000_000


def line(**event):
    return {"market":{"period":"full_game","stat":"points"},"sport":"nba","player":{"key":"p"},
            "offer":{"platform":"fanduel","offer_id":"x-1","line":20.5,"seen_at":wb._iso(NOW-2),
                     "expires_at":wb._iso(NOW+240),"over":{"offered":True}},
            "event":{"start_utc":wb._iso(NOW+180),"lock_utc":wb._iso(NOW+160),**event},"state":{"kind":"ok"}}


@pytest.mark.parametrize("patch", [
    {"locked":True},{"started":True},{"start_utc":wb._iso(NOW-5)},{"lock_utc":"bad"},
    {"lock_utc":float("inf")},{"start_utc":"bad"},{"start_utc":float("nan")},{"status":"started"},
    {"status":"cancelled"},{"status":"postponed"},{"status":"live"},{"status":"finished"},
])
def test_closed_quotes_do_not_count_in_tab_or_genie(patch, monkeypatch):
    r = line(**patch)
    assert wb._lock_epoch(r) <= NOW
    doc = {"feed":{"state":"ok"},"records":[r]}
    monkeypatch.setattr(wb,"_BY_PROP",{})
    monkeypatch.setattr(wb,"_LINES",{})
    monkeypatch.setattr(wb,"board",lambda *a:(200, b"board"))
    monkeypatch.setattr(wb,"_serves",lambda *a:False)
    monkeypatch.setattr(wb.bp,"enabled_ids",lambda:["fanduel"])
    monkeypatch.setattr(wb.bp,"providers",lambda:{"fanduel":{"sports":["nba"],"source":"direct"}})
    monkeypatch.setattr(wb,"time",SimpleNamespace(time=lambda:NOW))
    wb._note_props("nba","fanduel",b"board",doc)
    wb._note_lines("nba","fanduel",b"board",doc)
    assert wb.open_lines(None,"nba","fanduel",NOW)==0
    assert not wb.prop_lines(None,"nba",r)


@pytest.mark.parametrize("status", ["scheduled","upcoming","pregame",None])
def test_first_of_expiry_start_and_lock_when_status_is_missing_or_scheduled(status):
    r=line(status=status,lock_utc=wb._iso(NOW+260))
    if status is None:
        del r["event"]["status"]
    assert wb._lock_epoch(r)==NOW+180
    r["offer"]["expires_at"]=wb._iso(NOW+10)
    assert wb._lock_epoch(r)==NOW+10
    r["offer"]["expires_at"]="bad"
    assert wb._lock_epoch(r)<=NOW


def test_supplemental_tab_only_lists_offers_before_every_boundary(monkeypatch):
    monkeypatch.setattr(wb,"records",lambda *a:([],{}))
    monkeypatch.setattr(wb,"_LINES",{})
    rows=[line(),line(start_utc=wb._iso(NOW)),line(locked=True),line(status="postponed"),line(),line()]
    rows[4]["offer"]["seen_at"]=wb._iso(NOW+10)
    rows[5]["offer"]["expires_at"]=wb._iso(NOW)
    monkeypatch.setattr(book_tabs,"_rows",lambda *a:rows)
    assert book_tabs.open_count(None,"nhl","fanduel",NOW)==1


def hint(monkeypatch, primary, periods, delay=0, pulled=(), posted=None):
    def index(rows):
        return {(app,str(i)):{"rec":json.dumps(r)} for i,(app,r) in enumerate(rows)}
    clock=[NOW]
    board={"index":index(primary),"gen":4,"feeds":{}}
    monkeypatch.setattr(api,"time",SimpleNamespace(time=lambda:clock[0]))
    monkeypatch.setattr(api,"_adapter",lambda sport:SimpleNamespace(snapshot=lambda *_:board))
    monkeypatch.setattr(api,"_sport_q",lambda *a:"nba")
    monkeypatch.setattr(listings,"enabled",lambda:True)
    monkeypatch.setattr(listings,"_now",lambda sport:posted)
    def refresh(*a):
        clock[0] += delay
        return {"cards":{k:(r["rec"],None) for k,r in index(periods).items()},"gen":4,"omit":set(pulled)}
    monkeypatch.setattr(listings,"view",refresh)
    code, answer=api.get_sport_lines(SimpleNamespace(send=lambda code,body:(code,body)),None,{},None,None,None)
    assert code==200
    return answer["books"]


def test_unavailable_tabs_not_advertised_for_either_primary_or_period(monkeypatch):
    rows=[("prizepicks",line(status="cancelled")),("underdog",line(lock_utc=wb._iso(NOW+300),start_utc=wb._iso(NOW)))]
    assert hint(monkeypatch,rows,rows)==[]
    early=line()
    early["offer"]["expires_at"]=wb._iso(NOW)
    assert hint(monkeypatch,[("prizepicks",early)],[("underdog",early)])==[]
    assert hint(monkeypatch,[("underdog",line(status=None))],[("prizepicks",line(status="upcoming"))])==["prizepicks","underdog"]


def test_broken_period_is_isolated_from_good_next_row(monkeypatch):
    periods=[("prizepicks",{}), ("underdog",line())]
    assert hint(monkeypatch,[],periods)==["underdog"]


def test_a_primary_lock_can_pass_during_a_period_listing_read(monkeypatch):
    assert hint(monkeypatch,[("prizepicks",line(lock_utc=wb._iso(NOW+1)))],[("underdog",line())],delay=2)==["underdog"]
    assert hint(monkeypatch,[("prizepicks",line(lock_utc=wb._iso(NOW+1))),("prizepicks",line())],[],delay=2)==["prizepicks"]


def test_withdrawal_during_discovery_and_older_unrelated_generation(monkeypatch):
    key=("prizepicks","0")
    assert hint(monkeypatch,[("prizepicks",line())],[("underdog",line())],pulled=[key])==["underdog"]
    current = [("prizepicks",line()),("underdog",line())]
    assert hint(monkeypatch,current,[],pulled=[key],posted={"gen":4,"omit":{key}})==["underdog"]
    assert hint(monkeypatch,current,[],posted={"gen":3,"omit":{key}})==["prizepicks","underdog"]

def test_dabble_old_observation_expires_before_kickoff_and_book_expiry(monkeypatch):
    r = line()
    r["offer"].update(platform="dabble", seen_at=wb._iso(NOW-900))
    assert wb._lock_epoch(r) == NOW
    assert hint(monkeypatch, [("dabble", r)], []) == []
    r["offer"]["seen_at"] = wb._iso(NOW-899)
    assert wb._lock_epoch(r) == NOW+1
    assert hint(monkeypatch, [("dabble",r)], []) == ["dabble"]


def test_missing_event_deadline_cannot_be_replaced_with_a_supplier_expiry(monkeypatch):
    bad = line(start_utc=None,lock_utc=None)
    assert not hint(monkeypatch, [("prizepicks",bad)], [("underdog",bad)])

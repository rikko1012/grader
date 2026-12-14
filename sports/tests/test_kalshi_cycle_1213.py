"""Scheduled exchange work. No network, orders or customer data."""
from types import SimpleNamespace
import sqlite3

import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, kalshi_pace as pace, net, scheduler, worker
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock


@pytest.fixture
def clock(pace_clock,monkeypatch):
    monkeypatch.setattr(cycle,"time",pace.time)
    monkeypatch.setenv("SPORTS_KALSHI_RECOVERY","1")
    return pace_clock


def test_missed_series_and_league_first_persist_across_workers(clock):
    cycle.record("nba",[("KXNBAPTS",9991.,"ok",9),("KXNBAREB",9996.,"limited",0)])
    cycle.finish(9980.,20)
    assert cycle.last_cycle()["state"]=="partial"
    assert cycle.leagues(["nba","nfl"])==["nfl","nba"]
    names=cycle.order("nba",kalshi.SERIES["nba"])
    assert names[0][0]=="KXNBAAST" and [n for n,_ in names[-2:]]==["KXNBAPTS","KXNBAREB"]
    assert cycle.recovery(clock.t,9980.,3600.)==(3600.,False)
    assert pace.status()["props"]["sports"]["nba"]["latest_ok"]==1
    # Out-of-order completion cannot rewind a series.
    cycle.record("nba",[("KXNBAPTS",9900.,"failed",0)])
    assert cycle._ages()["nba","KXNBAPTS"]==9991.


def test_only_no_progress_throttle_gets_a_single_recovery(clock):
    now=clock.t
    with pytest.raises(net.HttpError):
        clock.call(429,"740")
    cycle.finish(now-2,20)
    assert cycle.recovery(now,now-3,3600)==(745,True)
    assert cycle.recovery(now+2,now+1,3600)==(3600,False)
    assert cycle.recovery(now+300,now-2,3600)==(3600,False)
    clock.t+=745
    with pytest.raises(net.HttpError):
        clock.call(429)
    cycle.finish(clock.t-1,20)
    assert cycle.recovery(clock.t,clock.t-1,3600)==(3600,True)
    assert len(clock.sent)==2


def test_no_retry_credit_on_other_error_or_unreadable_note(clock):
    cycle.record("nfl",[("KXNFLPASSYDS",clock.t-1,"failed",0)])
    cycle.finish(clock.t-2,10)
    assert cycle.last_cycle()["state"]=="failed"
    assert cycle.recovery(clock.t,clock.t-2,3600)==(3600,False)
    with sqlite3.connect(pace._path()) as db:
        db.execute("UPDATE prop_series_cycle SET finished='not a clock'")
    assert cycle.recovery(clock.t,clock.t-2,3600)==(3600,False)


def test_disabled_uses_regular_order_and_no_early_retry(clock,monkeypatch):
    cycle.record("nba",[("KXNBAPTS",clock.t,"ok",9)])
    monkeypatch.setenv("SPORTS_KALSHI_RECOVERY","0")
    assert cycle.order("nba",kalshi.SERIES["nba"])==list(kalshi.SERIES["nba"].items())
    assert cycle.leagues(["nba","nfl"])==["nba","nfl"]
    assert not cycle.summary()
    assert cycle.recovery(clock.t,clock.t-2,3600)==(3600,False)


def test_partial_read_keeps_quotes_and_does_not_withdraw_or_retry_on_hold(clock,monkeypatch):
    saved=[]
    fetched=[]
    monkeypatch.setattr(worker,"_check_budget",lambda:None)
    monkeypatch.setattr(worker,"build_resolver",lambda *a:None)
    monkeypatch.setattr(worker,"time",SimpleNamespace(time=lambda:clock.t))
    monkeypatch.setattr(cache,"fetch",lambda *a,**kw:a[-1]())
    monkeypatch.setattr(worker,"_store_offers",lambda *a:saved.append(a) or {})
    def events(series):
        fetched.append(series)
        if len(fetched)>1:
            clock.call(429)
        return [{"series_ticker":series,"markets":[]}]
    monkeypatch.setattr(kalshi,"_events",events)
    out=worker.ingest_league(None,"nba",("kalshi",))
    assert fetched==["KXNBAPTS","KXNBAREB"] and len(saved)==1
    assert saved[0][-1] is False
    assert out["kalshi"]["series_checked"]==1 and out["kalshi"]["series_total"]==10
    assert not any(k[1]=="KXNBAAST" for k in cycle._ages())


@pytest.mark.parametrize("body",[{},{"events":None},{"events":[{"series_ticker":"other","markets":[]}]},
                                  {"events":[{"series_ticker":"KXNBAPTS"}]},
                                  {"events":[],"cursor":"loop"}])
def test_truncated_or_mixed_sweep_never_masks_missing_data(monkeypatch,body):
    monkeypatch.setattr(net,"get_json",lambda *a,**kw:body)
    with pytest.raises(ValueError):
        kalshi._events("KXNBAPTS")


def test_paging(monkeypatch):
    data=iter([{"events":[{"markets":[]}],"cursor":"ok"},{"events":[],"cursor":""}])
    monkeypatch.setattr(net,"get_json",lambda *a,**kw:next(data))
    assert kalshi._events("KXNBAPTS")==[{"markets":[]}]
    monkeypatch.setattr(net,"get_json",lambda *a,**kw:{"events":[],"cursor":"next"+str(kw["params"].get("cursor",""))})
    with pytest.raises(ValueError):
        kalshi._events("KXNBAPTS")


def test_no_board_build_for_wholly_deferred_attempt(clock,monkeypatch,tmp_path):
    monkeypatch.setenv("SPORTS_API","1")
    spec=dict(argv=["python"],every_s=3600,timeout_s=2,flag="SPORTS_API",
              cap_mb=55,cls="heavy",prio=3,first_s=50)
    jobs={"ingest-kalshi":dict(spec,then=("snap",)), "snap":dict(spec,first_s=2000)}
    sch=scheduler.Scheduler(jobs=jobs,budget=400,now=lambda:clock.t,snap_root=tmp_path)
    k="ingest-kalshi"
    scheduler.JOBS[k]["last_start"]=clock.t-3
    scheduler.JOBS[k]["last_ok_at"]=clock.t-80
    original=scheduler.JOBS["snap"]["next_start"]
    with pytest.raises(net.HttpError):
        clock.call(429)
    cycle.finish(clock.t-2,20)
    sch._finish(k,0,3)
    assert scheduler.JOBS[k]["rate_deferred"]
    assert scheduler.JOBS[k]["last_ok_at"]==clock.t-80
    assert scheduler.JOBS[k]["next_start"]==clock.t+360
    assert scheduler.JOBS["snap"]["next_start"]==original
    clock.t+=360
    scheduler.JOBS[k]["last_start"]=clock.t-3
    cycle.record("nba",[("KXNBAPTS",clock.t-1,"ok",9)])
    cycle.finish(clock.t-3,1)
    sch._finish(k,0,3)
    assert not scheduler.JOBS[k]["rate_deferred"]
    assert scheduler.JOBS[k]["last_ok_at"]==clock.t
    assert scheduler.JOBS["snap"]["next_start"]==clock.t

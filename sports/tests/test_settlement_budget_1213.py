"""Exercise actual hot and archived snapshots plus the ordered correction chain."""
from dataclasses import replace
import pytest

from sports import worker, settlement, store, archive
from sports.tests import helpers as h
from sports.tests.test_archive import NOW, T_OLD, _world
from sports.tests.test_audit1128_sportsettle import _fake_espn

FINAL="2026-10-24T06:00:00Z"
EVENT="nba:espn:1"


def test_direct_prices_never_reach_settlement_decoder(monkeypatch):
    _fake_espn(monkeypatch,{EVENT:29.0})
    with store.opened() as db:
        store.put(db,h.event())
        store.put(db,h.offer())
        for book in ("bovada","hardrockbet","betrivers","oddspapi:dk","oddsapi:fd"):
            store.put(db,h.offer(platform=book,oid=book+":1"))
        decoded=[]
        original=store._rec
        def watch(row):
            rec=original(row)
            if getattr(rec,"KIND",None)=="offer":
                decoded.append(rec.platform)
            return rec
        monkeypatch.setattr(store,"_rec",watch)
        result=worker.settle_league(db,'nba',now=FINAL)
        assert result['settlements']['inserted']==2
        assert decoded==['prizepicks']


def test_scoped_limit_including_reference_books_and_late_archive(monkeypatch):
    with store.opened() as db:
        _world(db)
        for app in ("bovada","fanduel","oddsapi:abc","unibet_au","polymarket","kalshi"):
            store.put(db,h.offer(platform=app,oid=app+":A",observed_at=T_OLD))
        store.put(db,h.offer(platform="bovada",oid="new",observed_at="2026-10-24T11:59:00Z"))
        store.put(db,h.offer(platform="underdog",oid="empty",player_id=None,observed_at=T_OLD))
        def check():
            for lim in (0,1,6,12,44,47,55,100000):
                expected=[(rid,o) for rid,o in store.offers(db,event_id=EVENT,limit=lim)
                          if worker.settles_here(o)]
                assert worker._settle_candidates(db,EVENT,lim)==expected
        check()
        report=archive.run_pass(db,now=NOW)
        assert report["rows"]>20 and not report["error"]
        check()
        # One identifier is now hot again, with an archive predecessor.
        store.put(db,h.offer(oid="pp:2",line=55.5,observed_at="2026-10-24T11:00:00Z"))
        check()
        monkeypatch.setenv("SPORTS_SETTLE_COMPACT_1213","0")
        check()


def batch(count=50,value=24):
    e=h.event(status="final")
    return [s for i in range(count)
            for s in settlement.settle_offer(h.offer(oid=f"pp:{i}"),
              dict(pts=h.stat(value=value)),e,FINAL)]


def test_small_transactions_idempotent_replay_and_corrections(monkeypatch):
    original=batch(53)
    corrected=batch(53,18)
    gap=[replace(s,status="unresolved",outcome=None,source_value=None)for s in corrected]
    with store.opened() as db:
        tx=[]
        db.set_trace_callback(lambda sql:tx.append(sql) if sql=="COMMIT" else None)
        assert settlement.record_bounded(db,original)['inserted']==106
        assert 2<=len(tx)<34
        tx.clear()
        assert settlement.record_bounded(db,original)['unchanged']==106
        assert not tx
        assert settlement.record_bounded(db,gap)['kept']==106
        assert not tx
        assert settlement.record_bounded(db,corrected)['revision']==106
        # Same key repeats and changes back inside one group. Never index
        # only the first value in memory or a genuine correction is lost.
        assert settlement.record_bounded(db,[original[0],original[0],corrected[0],gap[0]])=={
            "inserted":0,"unchanged":1,"revision":2,"kept":1}
        revisions=[s for _,s in store.revisions(db,'settlement',*original[0].identity())]
        assert [s.source_value for s in revisions]==[24,18,24,18]
        assert all(b.supersedes==a.settlement_id for a,b in zip(revisions,revisions[1:]))
        assert not db.in_transaction


def test_failed_group_is_resumable_and_user_transaction_not_committed(monkeypatch):
    values=batch(75)
    put=store.put
    writes=[]
    def interrupt(db,s,*a,**kw):
        writes.append(s)
        if len(writes)==53:
            raise RuntimeError("simulated interruption")
        return put(db,s,*a,**kw)
    with store.opened() as db:
        with monkeypatch.context() as mp:
            mp.setattr(store,'put',interrupt)
            with pytest.raises(RuntimeError):
                settlement.record_bounded(db,values)
            assert not db.in_transaction
        a=settlement.record_bounded(db,values)
        assert a['revision']==0 and 0<a['unchanged']<=52 and a['inserted']+a['unchanged']==150
        db.execute("BEGIN IMMEDIATE")
        assert settlement.record_bounded(db,batch(4,12))['revision']==8
        assert db.in_transaction
        db.rollback()
        assert settlement.record_bounded(db,values)['unchanged']==150

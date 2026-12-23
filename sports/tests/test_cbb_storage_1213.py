"""Pressure tests use a simulated footprint. Keep delivery receipts durable."""
import json
from types import SimpleNamespace

import pytest

from sports import service
from sports.new_sports import store, handoff, history_capacity as hc
from sports.tests.test_new_sport_import import row,records
from sports.tests.test_service import _ops


def example():
    return dict(row(),sport="cbb",source="espn",event_id="cbb:espn:123",player_id="cbb:espn:456",
                stats={"points":15})


def roomy(monkeypatch):
    monkeypatch.delenv("SPORTS_CBB_HISTORY_ROOM",raising=False)
    monkeypatch.setenv("SPORTS_DISK_ROOM_1222","0")          # the fixed 1 GiB; following the disk: test_disk_room_1222.py
    monkeypatch.setattr(hc.shutil,"disk_usage",
                        lambda path: SimpleNamespace(total=100*1024**3,free=40*1024**3))


def test_default_room_is_specific_to_full_cbb_and_preserves_reserves(tmp_path,monkeypatch):
    roomy(monkeypatch)
    f=tmp_path/"cbb"/"history.db"
    assert hc.limit(f,"cbb")==1024
    for p,s in ((f,"nhl"), (f,"cfb"), (tmp_path/"nhl"/"history.db","cbb"),
                (tmp_path/"cbb"/"splits"/"history.db","cbb"),(f.with_name("pregame.db"),"cbb")):
        assert hc.limit(p,s)==512
    for total,free in [(100,20),(10,4)]:
        monkeypatch.setattr(hc.shutil,"disk_usage",
                            lambda path:SimpleNamespace(total=total*1024**3,free=free*1024**3))
        assert hc.limit(f,"cbb")==512
    def failed(p):
        raise OSError("cannot read disk")
    monkeypatch.setattr(hc.shutil,"disk_usage",failed)
    assert hc.limit(f,"cbb")==512
    roomy(monkeypatch)
    monkeypatch.setenv("SPORTS_CBB_HISTORY_ROOM","0")
    assert hc.limit(f,"cbb")==512


def test_collector_honors_direct_limits_and_identical_rereads(tmp_path,monkeypatch):
    roomy(monkeypatch)
    path=tmp_path/"cbb"/"history.db"
    monkeypatch.setattr(store.source_archive,"live_bytes",lambda *a: 513*hc.MIB)
    with pytest.raises(RuntimeError,match="capacity"):
        store.append(path,[example()],max_mb=512)
    assert store.append(path,[example()])==1
    monkeypatch.setattr(store.source_archive,"live_bytes",lambda *a:1024*hc.MIB)
    assert store.append(path,[example()])==0
    with pytest.raises(RuntimeError,match="capacity"):
        store.append(path,[dict(example(),event_id="cbb:espn:999")])
    assert len(records(path))==1


def test_queued_cbb_resumes_and_replay_is_idempotent(tmp_path,monkeypatch):
    roomy(monkeypatch)
    src,root,spool=tmp_path/"src.db",tmp_path/"new_sports",tmp_path/"incoming"
    store.append(src,[example()])
    packet=handoff.pack("cbb",records(src))
    handoff.flush(packet,spool)
    monkeypatch.setattr(store.source_archive,"live_bytes",lambda *a:512*hc.MIB)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_CBB_HISTORY_ROOM","0")
        assert handoff.drain(spool,root)["errors"]==1
        assert handoff.status(packet["id"],spool)["state"]=="queued"
    assert handoff.drain(spool,root)=={"applied":1,"errors":0,"added":1}
    assert records(root/"cbb"/"history.db")==records(src)
    assert handoff.status(packet["id"],spool)["state"]=="applied"
    report=json.loads((spool/"last-drain.json").read_text())
    assert report["storage"]["cbb"]["limit_mib"]==1024 and report["pending"]==0
    handoff.flush(packet,spool)
    assert handoff.drain(spool,root)["added"]==0


@pytest.mark.parametrize("value,alert",[(79.9,False),(80,True),(120,True),(None,False),("x",False)])
def test_pressure_signal_does_not_depend_on_failed_job(value,alert):
    state={"storage":{"cbb":{"file_mib":value,"limit_mib":100}}}
    items=service.alerts(_ops(new_sports_import=state))
    assert any(v["code"]=="history_file_near_limit" for v in items)==alert

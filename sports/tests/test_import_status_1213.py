"""Import reports are advisory. Only a committed worker receipt advances delivery."""
import json
from sports import service
from sports.new_sports import handoff
from sports.tests.test_service import _ops
from sports.tests.test_history_handoff import packet


def alerts(status):
    return any(v["code"]=="sport_history_delivery_delay" for v in service.alerts(_ops(new_sports_import=status)))


def test_durable_receipts_and_aggregate_evidence(tmp_path, monkeypatch):
    spool=tmp_path/"spool"
    target=tmp_path/"sports"
    status=spool/"last-drain.json"
    source=packet(tmp_path)
    handoff.flush(source,spool)
    def blocked(*a,**k):
        raise RuntimeError("private reason must never appear")
    with monkeypatch.context() as m:
        m.setattr(handoff.import_history,"merge",blocked)
        assert handoff.drain(spool,target)["errors"]==1
    failed=json.loads(status.read_text())
    assert failed["sports"]["mlb"]["rejected"]==1 and failed["pending"]==1
    assert handoff.status(source["id"],spool)["state"]=="queued"
    assert alerts(failed)
    assert "private" not in status.read_text() and source["id"] not in status.read_text()
    assert handoff.drain(spool,target)["added"]==2
    assert handoff.status(source["id"],spool)["state"]=="applied"
    passed=json.loads(status.read_text())
    assert passed["last_pass"]==dict(applied=1,added=2,errors=0)
    assert passed["sports"]["mlb"]["received"]==2 and not passed["pending"]
    assert not alerts(passed)
    assert not handoff.drain(spool,target)["added"]
    empty=json.loads(status.read_text())
    assert empty["sports"]==passed["sports"]
    assert empty["last_pass"]["added"]==0 and not alerts(empty)
    assert not alerts(dict(empty,pending=1,oldest_s=600))
    assert alerts(dict(empty,pending=1,oldest_s=601))


def test_report_write_failure_cannot_undo_receipt(tmp_path,monkeypatch):
    spool=tmp_path/"spool"
    source=packet(tmp_path)
    handoff.flush(source,spool)
    original=handoff._atomic
    def blocked(path, data):
        if path.name=="last-drain.json":
            raise OSError("read only")
        original(path,data)
    monkeypatch.setattr(handoff,"_atomic",blocked)
    assert handoff.drain(spool,tmp_path/"dest")==dict(applied=1,added=2,errors=0)
    assert handoff.status(source["id"],spool)["state"]=="applied"
    assert not (spool/"last-drain.json").exists()

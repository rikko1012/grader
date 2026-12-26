"""Independent delivery tests against proposed sender-resume.patch."""
import json
import pytest
from sports.tests.test_sender_resume_1226 import Fake


def test_slow_poll_never_discards_later_queued_tail(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch,"nhl",True)
    f.add(1,3)
    assert f.run(40)["state"] == "awaiting_commit"
    old = f.posts[:]
    assert len(old) == 2
    def slow(body=None, packet_id=None):
        assert body is None
        f.at += 15
        return f.send(packet_id=packet_id)
    assert f.run(10,slow)["state"] == "awaiting_commit"
    assert not f.cursor.exists()
    f.add(4,4)
    f.commit_after = f.at
    assert f.run(40) == {"state":"caught_up","uploaded":4,"rowid":4}
    assert f.bodies[f.posts[-1]] == 1


def test_lost_response_never_rebatches_a_committed_tail(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch,"nhl",True)
    f.add(1,1)
    def lost(body=None, packet_id=None):
        f.send(body,packet_id)
        f.at += 15
        raise TimeoutError()
    assert f.run(10,lost)["state"] == "awaiting_commit"
    assert not f.cursor.exists() and len(f.posts)==1
    f.add(2,2)
    f.commit_after = f.at
    assert f.run(40) == {"state":"caught_up","uploaded":2,"rowid":2}
    assert f.bodies[f.posts[-1]] == 1


@pytest.mark.parametrize("count", [True,1.0])
def test_receipt_must_have_an_integer_count(tmp_path, monkeypatch, count):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    assert f.run(10)["state"] == "awaiting_commit"
    def malformed(body=None,packet_id=None):
        return dict(id=packet_id, state="applied", rows=count)
    with pytest.raises(ValueError):
        f.run(10,malformed)
    assert not f.cursor.exists()


def test_absence_must_identify_which_packet_was_lost(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    def missing_id(body=None, packet_id=None):
        if body is not None:
            return f.send(body,packet_id)
        return dict(state="not_received")
    try:
        f.run(40,missing_id)
    except ValueError:
        pass
    assert len(f.posts)==1 and not f.cursor.exists()


def test_ordered_prefix_only_even_when_the_tail_is_applied_first(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,3)
    def delivers_tail(body=None, packet_id=None):
        if body is not None:
            f.send(body=body)
            packet_id=body["id"]
        if packet_id==f.posts[0]:
            return dict(id=packet_id,state="queued")
        return dict(id=packet_id,state="applied",rows=f.bodies[packet_id])
    assert f.run(40,delivers_tail)==dict(state="awaiting_commit",uploaded=0,rowid=0)
    assert not f.cursor.exists()
    f.commit_after=f.at
    assert f.run(40)==dict(state="caught_up",uploaded=3,rowid=3)
    assert len(f.posts)==2 and json.loads(f.cursor.read_text())["rowid"]==3


def test_connection_reset_after_acceptance_queries_the_same_packet(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    f.commit_after = 1
    def reset(body=None, packet_id=None):
        result = f.send(body,packet_id)
        if body is not None and len(f.posts)==1:
            raise ConnectionResetError()
        return result
    assert f.run(40,reset)==dict(state="caught_up",uploaded=1,rowid=1)
    assert len(f.posts)==1


def test_interrupted_runner_saves_exact_tail_before_the_send(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch,"cfb")
    f.add(1,3)
    def abort(body=None,packet_id=None):
        answer = f.send(body,packet_id)
        if len(f.posts)==2:
            raise SystemExit()
        return answer
    with pytest.raises(SystemExit):
        f.run(40,abort)
    assert not f.cursor.exists()
    f.add(4,4)
    f.commit_after = f.at
    assert f.run(40)==dict(state="caught_up",uploaded=4,rowid=4)
    assert len(f.posts)==3 and f.bodies[f.posts[-1]]==1


def test_soiled_hint_keys_cannot_crowd_out_the_bounded_queue(tmp_path, monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,51)
    hints = f.folder/"handoff-pending.json"
    hints.write_text(json.dumps({key:[1,"a"*64] for key in
                                ("xx","-40","9"*500,"02","1.4","1_0","100","900")}))
    assert f.run(40)["state"]=="awaiting_commit"
    saved=json.loads(hints.read_bytes())
    assert len(saved)==24 and hints.stat().st_size < 8192
    assert saved=={str(i*2):[2,key] for i,key in enumerate(f.posts)}
    f.commit_after=f.at
    assert f.run(90)=={"state":"caught_up","uploaded":51,"rowid":51}
    assert len(f.posts)==len(set(f.posts))==26

"""Synthetic receiver and clock. No network calls or service state."""
from types import SimpleNamespace
import json
import urllib.error

import pytest

from scripts import upload_sport_history as sender
from sports.new_sports import handoff, store
from sports.tests.test_new_sport_import import row


class Fake:
    def __init__(self, root, monkeypatch, sport="mlb", split=False):
        self.root, self.sport, self.split = root, sport, split
        self.folder = root/"new_sports"/sport
        if split:
            self.folder = self.folder/"splits"
        self.cursor = self.folder/"handoff-cursor.json"
        self.at, self.posts, self.polls, self.bodies = 0., [], [], {}
        self.commit_after = float("inf")
        monkeypatch.setattr(sender, "time", SimpleNamespace(monotonic=lambda:self.at))
        monkeypatch.setattr(handoff, "MAX_ROWS", 2)

    def add(self, first=1, last=3):
        sport = self.sport
        source = "espn" if sport == "cfb" else sport
        records = []
        for n in range(first,last+1):
            r = dict(row(), sport=sport, source=source, event_id=f"{sport}:{source}:{n}",
                     player_id=f"{sport}:{source}:7")
            if self.split:
                r.update(scope="verified_splits_v1", context={"base":"a"*64,"completed":True},
                         stats={"full_game:first_goal_scorer":1})
            records.append(r)
        store.append(self.folder/"history.db",records)

    def pause(self, delay):
        assert delay > 0
        self.at += delay

    def send(self, body=None, packet_id=None):
        if body is not None:
            key = body["id"]
            self.posts.append(key)
            self.bodies[key] = len(handoff.decode(body)["records"])
            return dict(id=key,state="accepted_not_committed")
        self.polls.append((packet_id,self.at))
        if packet_id not in self.bodies:
            return dict(id=packet_id,state="not_received")
        if self.at >= self.commit_after:
            return dict(id=packet_id,state="applied",rows=self.bodies[packet_id])
        return dict(id=packet_id,state="queued")

    def run(self, seconds=420, send=None):
        return sender.upload(self.root,self.sport,seconds,send or self.send,self.pause,supplement=self.split)


@pytest.mark.parametrize("sport,split",[("cfb",False),("nhl",True),("mlb",False)])
def test_queued_backlog_uses_receipts_only_and_remembers_the_short_tail(tmp_path,monkeypatch,sport,split):
    f = Fake(tmp_path,monkeypatch,sport,split)
    f.add()
    assert f.run() == dict(state="awaiting_commit",uploaded=0,rowid=0)
    assert f.at == 420 and not f.cursor.exists()
    assert len(f.posts)==2 and 1 <= len(f.polls) <= 19
    first = f.posts[:]
    # A later collection has appended an event. The old tail must not be
    # repacked together with a new event and posted as an overlapping packet.
    f.add(4,4)
    f.polls.clear()
    f.commit_after = f.at
    assert f.run(2700) == dict(state="caught_up",uploaded=4,rowid=4)
    assert [pid for pid,_ in f.polls[:2]] == first
    assert len(f.posts)==3 and f.bodies[f.posts[-1]]==1
    assert f.run()["uploaded"]==0 and len(f.posts)==3


def test_queued_is_never_applied_and_missing_requires_three_absences(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    assert f.run(12)["state"] == "awaiting_commit"
    assert f.run(80)["state"] == "awaiting_commit"
    assert len(f.posts)==1 and not f.cursor.exists()
    f.bodies.clear()
    f.polls.clear()
    f.commit_after = f.at
    assert f.run(40)["uploaded"] == 1
    assert len(f.polls)>=4 and len(f.posts)==2 and f.posts[0]==f.posts[1]


@pytest.mark.parametrize("fault",["different_id","different_size","different_queued"])
def test_resume_never_trusts_a_saved_hint_or_a_bad_receipt(tmp_path,monkeypatch,fault):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    assert f.run(10)["state"] == "awaiting_commit"
    def wrong(body=None,packet_id=None):
        assert body is None
        return dict(id=packet_id if fault=="different_size" else "0"*64,
                    rows=2 if fault=="different_size" else 1,
                    state="queued" if fault=="different_queued" else "applied")
    with pytest.raises(ValueError):
        f.run(20,wrong)
    assert not f.cursor.exists()


def test_applied_prefix_survives_later_post_timeout_and_retry_after(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add()
    def slow(body=None,packet_id=None):
        if not f.posts:
            f.send(body=body)
            return dict(id=body["id"],state="applied",rows=2)
        raise urllib.error.HTTPError("redacted",429,"pause",{"Retry-After":"60"},None)
    assert f.run(15,slow)==dict(state="awaiting_commit",uploaded=2,rowid=2)
    assert f.at==15 and json.loads(f.cursor.read_text())["rowid"]==2


def test_last_queued_check_preserves_a_late_worker_turn(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add()
    f.commit_after = 414
    assert f.run() == dict(state="caught_up",uploaded=3,rowid=3)
    assert f.at == 415 and len(f.polls) < 20


def test_slow_final_commit_crosses_deadline_only_after_verified_end(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,1)
    def slow(body=None,packet_id=None):
        f.at += 15
        return dict(id=body["id"],state="applied",rows=1)
    assert f.run(10,slow) == dict(state="caught_up",uploaded=1,rowid=1)
    assert json.loads(f.cursor.read_text())["rowid"]==1


@pytest.mark.parametrize("value",[{},{"0":[1,"a"*64]}, {"0":[0,"a"*64]}, {"0":[True,"x"]}, "a"*9000])
def test_hint_cannot_authorize_a_different_body_or_skip_any_source_record(tmp_path,monkeypatch,value):
    f = Fake(tmp_path,monkeypatch)
    f.add(1,2)
    (f.folder/"handoff-pending.json").write_text(json.dumps(value))
    f.commit_after = 1
    assert f.run() == dict(state="caught_up",uploaded=2,rowid=2)
    assert len(f.posts)==1 and f.bodies[f.posts[0]]==2


def test_hint_cannot_override_the_current_store_revision(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch,"nhl",True)
    f.add()
    assert f.run(10)["state"]=="awaiting_commit"
    f.cursor.write_text(json.dumps({"rowid":1,"revision":"different"}))
    with pytest.raises(ValueError,match="cursor no longer matches"):
        f.run(10,lambda **kwargs: pytest.fail("no request before local verification"))


def test_28_packet_split_resume_sends_only_the_remaining_four(tmp_path,monkeypatch):
    f = Fake(tmp_path,monkeypatch,"nhl",True)
    monkeypatch.setattr(handoff,"MAX_ROWS",1)
    f.add(1,28)
    assert f.run()==dict(state="awaiting_commit",uploaded=0,rowid=0)
    assert len(f.posts)==24 and len(f.polls)==17
    f.polls.clear()
    f.commit_after = f.at
    assert f.run(2700)==dict(state="caught_up",uploaded=28,rowid=28)
    assert len(f.posts)==len(set(f.posts))==28
    assert [key for key,_ in f.polls[:24]]==f.posts[:24]

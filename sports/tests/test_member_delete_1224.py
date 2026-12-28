"""delacct-1224 (sports/member_delete.py): one member's rows leave the sports service, every other member's stay byte for byte."""
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from sports import authtoken, member_delete as md, picks, service, web
from sports.assistant import runs
from sports.slips import log

ROOT = Path(__file__).resolve().parents[2]
OLD = "2026-12-01T10:00:00Z"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.delenv("SPORTS_TOKEN_SECRET_PREV", raising=False)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.delenv("SPORTS_API_MODE", raising=False)
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)                           # nothing set = on
    monkeypatch.setitem(web.ROUTES, md.ROUTE, ("sports.member_delete:route", web.MEMBER, ("POST",)))
    monkeypatch.setattr(md, "_GONE", {"path": None, "at": {}})
    monkeypatch.setattr(md, "_RUNS", {})


def sub(user):
    return authtoken.subject(user)


def track(user, rid, at=OLD):
    mh = picks.member_hash(sub(user))
    picks.flush([{"kind": "pick", "pick_id": picks.pick_id(mh, rid, "over"), "member": mh, "tracked_at": at, "platform": "prizepicks", "offer_id": "o" + rid,
                  "record_id": rid, "side": "over", "line": 20.5, "league": "nba", "note": "ü" + rid}])


def slip(user, sid, at=OLD, kind="copied"):
    log.flush([{"kind": kind, "event_id": "ev-" + sid, "logged_at": at, "member": log.member_hash(sub(user)) if user else None, "league": "nba", "ok": True,
                "slip": {"slip_id": sid, "platform": "prizepicks", "legs": []}}])


def ask(user, question, state="done", role="member", at=OLD, day="2026-12-01"):
    who = f"{role}:{sub(user)}"
    with runs.opened() as con:
        rid = "ar-" + question
        con.execute("INSERT INTO runs (run_id, member, league, question, state, created_at, quota_day) VALUES (?,?,?,?,?,?,?)", (rid, who, "nba", question, state, at, day))
        con.execute("INSERT INTO events VALUES (?,1,'final','{}',?)", (rid, at))
        con.execute("INSERT OR REPLACE INTO quota VALUES (?,?,1,5)", (who, day))
    return rid


@pytest.fixture
def full(private_sports_data):
    for user in ("ann", "bob"):
        track(user, user + "1")
        slip(user, "sl" + user)
        slip(user, "lo" + user, kind="loaded")
        ask(user, user + "-q")
        with runs.opened() as con:
            con.execute("INSERT INTO quota VALUES (?,?,3,9)", ("member:" + sub(user), runs.utc_day()))
    ask("ann", "ann-owner", role="admin")
    picks.ingest()
    log.ingest()
    with picks.connect() as con:
        for (pid,) in con.execute("SELECT pick_id FROM picks").fetchall():
            con.execute("INSERT INTO settlements VALUES (?,1,'win','over',22,'s',1,?,NULL)", (pid, OLD))
        con.commit()
    track("ann", "ann2")                                # written, not yet read by the worker
    track("bob", "bob2")


def dump():
    from sports import config
    out = {}
    for name in ("picks.db", "slips.db", "assistant.db"):
        con = sqlite3.connect(config.DATA_DIR / name)
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            out[name, t] = {repr(r) for r in con.execute(f"SELECT * FROM {t}")}
        out[name, "schema"] = {repr(r) for r in con.execute("SELECT name, sql FROM sqlite_master")}
        con.close()
    for f in config.DATA_DIR.glob("*_spool/*.jsonl"):
        out[f.name, f.parent.name] = f.read_bytes()
    return out


def test_one_member_goes_and_the_other_stays(full):
    before = dump()
    assert md.delete(sub("ann"), int(time.time()))
    after = dump()
    counts = {}
    for k in before:
        if isinstance(before[k], set):
            assert after[k] <= before[k], k             # nothing is rewritten, only taken away
            counts[k] = len(before[k] - after[k])
        else:                                           # a spool: same length, the other member's lines where they were
            assert len(after[k]) == len(before[k])
            expected = []
            for a in before[k].splitlines(keepends=True):
                mine = picks.member_hash(sub("ann")).encode() in a or log.member_hash(sub("ann")).encode() in a
                # The writer keeps the complete native line ending, including CR on Windows.
                end = b"\r\n" if a.endswith(b"\r\n") else b"\n"
                assert a.endswith(end)
                expected.append(b" " * (len(a) - len(end)) + end if mine else a)
            assert after[k] == b"".join(expected)
    assert {k: n for k, n in counts.items() if n} == {("picks.db", "picks"): 1, ("picks.db", "settlements"): 1, ("slips.db", "events"): 2,
                                                       ("assistant.db", "runs"): 2, ("assistant.db", "events"): 2, ("assistant.db", "quota"): 2}
    for ids in (picks.member_hash(sub("ann")), log.member_hash(sub("ann"))):
        assert not [k for k, v in after.items() if ids in repr(v)]
    assert [k for k, v in after.items() if sub("ann") in repr(v)] == [("assistant.db", "quota")]        # today's count
    assert picks.ingest()["picks"] == 1 and log.ingest()["events"] == 0                 # bob2; the blanked lines bring nothing back
    con = picks.connect()
    with pytest.raises(sqlite3.Error, match="immutable"):
        con.execute("DELETE FROM picks")
    con.close()


@pytest.mark.parametrize("end", [b"\n", b"\r\n"])
def test_spool_preserves_separators_and_every_other_byte(tmp_path, end):
    path = tmp_path / "local.jsonl"
    old = b'{"member":"first","at":"2026-01-01","note":"\xc3\xbc"}'
    other = b'{"member":"second","at":"2026-01-01"}'
    newer = b'{"member":"first","at":"2026-02-01"}'
    path.write_bytes(end.join([other, old, newer, b""]))
    md._blank(tmp_path, "first", "at", "2026-02-01")
    assert path.read_bytes() == end.join([other, b" " * len(old), newer, b""])


def test_again_and_after_a_crash_in_the_middle(full, monkeypatch):
    def dies(*a):
        raise sqlite3.OperationalError("database is locked")
    with monkeypatch.context() as m:
        m.setattr(md, "STORES", (md._picks, dies, md._assistant))
        assert md.delete(sub("ann"), int(time.time())) is False
    assert md.delete(sub("ann"), int(time.time()))
    once = dump()
    assert md.delete(sub("ann"), int(time.time())) and dump() == once


def test_what_came_after_the_return_stays(full):
    until = int(time.time()) - 100
    fresh = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    track("ann", "ann3", at=fresh)
    slip("ann", "slnew", at=fresh)
    ask("ann", "ann-new", at=fresh, day=runs.utc_day())
    picks.ingest(), log.ingest()
    assert md.delete(sub("ann"), until)
    text = repr(dump())
    assert "ann3" in text and "slnew" in text and "ann-new" in text and "ann1" not in text and "ann2" not in text and "ann-q" not in text


def test_a_question_that_is_being_answered(full):
    rid = ask("ann", "ann-now", state="running", at=runs.now_utc(), day=runs.utc_day())
    assert md.delete(sub("ann"), int(time.time()) + 1)
    with runs.opened() as con:
        runs.append(con, rid, "delta", {"text": "late"})                                # the runner had not looked yet
        runs.finish(con, rid, "done")
    assert md.delete(sub("ann"), int(time.time()) + 1)
    assert "ann-now" not in repr(dump())


# ------------------------------------------------------------------------------------------------------- the service
@pytest.fixture
def port(full):
    srv = service.Server(("127.0.0.1", 0), service.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def order(port, body, user="ann", now=None):
    """As the web service sends it: the order stands in the token too."""
    return call(port, "POST", md.ROUTE, authtoken.mint(user, now=now, delete=body)["token"], body)


def call(port, method, path, token=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers={"Authorization": "Bearer " + token} if token else {})
    r = c.getresponse()
    doc = json.loads(r.read())
    c.close()
    return r.status, doc


def test_over_http(port):
    now = int(time.time())
    old, bob = authtoken.mint("ann", now=now - 30)["token"], authtoken.mint("bob", now=now - 30)["token"]
    body = {"at": now, "until": now, "late": False}
    before = dump()
    assert call(port, "POST", md.ROUTE, body=body)[0] == 401 and call(port, "POST", md.ROUTE, "st1.x.y", body)[0] == 401
    for bad in ({}, [], {"at": "1", "until": now}, {"at": now, "until": now - 5}, {"at": now, "until": now + 9999}, {"at": True, "until": now}):
        assert order(port, bad)[0] == 400, bad
    for token, sent in ((old, body), (old, {"ask": True}), (authtoken.mint("ann", delete={"ask": True})["token"], body), (authtoken.mint("ann", delete=body)["token"], {**body, "late": True})):
        assert call(port, "POST", md.ROUTE, token, sent) == (403, {"error": "not_allowed"})      # a member's own token, and one for another order
    assert call(port, "GET", "/api/sports/picks/mine", authtoken.mint("ann", delete=body)["token"])[0] == 401
    assert dump() == before and call(port, "GET", "/api/sports/picks/mine", old)[0] == 200
    end = time.time() + 30
    while order(port, body) != (200, {"done": True}):
        assert time.time() < end
    assert not any("ann1" in repr(v) for v in dump().values())
    assert call(port, "GET", "/api/sports/picks/mine", old) == (401, {"error": "members_only", "why": "deleted"})      # a token from before
    assert call(port, "GET", "/api/sports/picks/mine", bob)[0] == 200
    md._GONE.update(path=None, at={})                                                   # a restart
    assert call(port, "GET", "/api/sports/picks/mine", old)[0] == 401
    new = authtoken.mint("ann", now=now + 1)["token"]                                   # signed in again: empty
    assert call(port, "GET", "/api/sports/picks/mine", new)[1]["picks"] == []
    assert call(port, "POST", md.ROUTE, old, body)[0] == 401                            # it starts no deletion either
    assert order(port, body, now=now - 5)[0] == 200                                     # the deletion itself is never refused


def test_an_answer_nobody_collected_is_not_the_answer_to_the_next_deletion(port):
    now = int(time.time())
    first, second = {"at": now - 60, "until": now - 60, "late": False}, {"at": now, "until": now, "late": False}
    assert order(port, first)[0] == 200
    done = threading.Thread(target=lambda: None)
    done.start(), done.join()
    for key in ((sub("ann"), False), (sub("ann"), False, now - 60)):                    # finished, but the web service had stopped listening
        md._RUNS[key] = {"ok": True, "t": done}
    track("ann", "ann9", at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30)))
    picks.ingest()
    end = time.time() + 30
    while order(port, second) != (200, {"done": True}):
        assert time.time() < end
    assert "ann9" not in repr(dump()) and not md._RUNS


def test_the_question_before_a_deletion_changes_nothing(port, monkeypatch):
    """The web service asks it before it deletes anything (account_delete.ready)."""
    before, token = dump(), authtoken.mint("ann")["token"]
    assert order(port, {"ask": True}) == (200, {"ready": True})
    assert dump() == before and not md._RUNS and not md._path().exists() and call(port, "GET", "/api/sports/picks/mine", token)[0] == 200
    assert call(port, "POST", md.ROUTE, None, {"ask": True})[0] == 401 and order(port, {"ask": True, "at": 1})[0] == 400
    with monkeypatch.context() as m:                    # its own record cannot be read: no yes
        m.setattr(md, "_load", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
        assert order(port, {"ask": True})[0] >= 500
    monkeypatch.delitem(web.ROUTES, md.ROUTE)           # an older version, or switched off
    assert order(port, {"ask": True})[0] == 404


def test_the_route_is_there_unless_switched_off():
    code = "import json; from sports import web, member_delete as m; print(json.dumps([m.ROUTE in web.ROUTES, m.refused('m_x', 0)]))"
    for value, want in ((None, [True, False]), ("1", [True, False]), ("0", [False, False]), ("off", [False, False])):
        env = {k: v for k, v in os.environ.items() if k != "SCOUT_DELETE_ACCOUNT"}
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=dict(env, **({"SCOUT_DELETE_ACCOUNT": value} if value else {})), capture_output=True, text=True, timeout=120)
        assert json.loads(out.stdout.strip().splitlines()[-1]) == want, out.stderr[-500:]

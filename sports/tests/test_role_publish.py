import json
import os
from types import SimpleNamespace

from sports import role_publish as rp, web
from sports.new_sports import handoff


def test_role_job_and_switch(monkeypatch):
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "1")
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")
    monkeypatch.setenv("SCOUT_NEW_SPORTS_IMPORT", "1")
    calls = []
    monkeypatch.setattr(handoff, "drain", lambda *_: dict(applied=1, errors=0))
    with monkeypatch.context() as m:
        m.setattr(rp, "run", lambda seconds: calls.append(seconds))
        handoff.main()
        assert not calls
        m.setattr(handoff, "drain", lambda *_: dict(applied=0, errors=0))
        handoff.main()
        assert calls == [27]
    assert web.ROUTES["/api/sports/role-averages"][1] == web.MEMBER
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "0")
    assert rp.run() == {}


def test_publish_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(rp.config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")
    def build(s, seconds):
        if s == "mlb":
            raise ValueError("unavailable")
        return dict(sport=s, cohorts={"test": {"markets": {}}})
    monkeypatch.setattr(rp, "_build", build)
    status = rp.run()
    assert status["nba"] == "published" and status["mlb"] == "ValueError"
    assert rp.run() == {"mlb": "ValueError"}
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    marker = tmp_path / "soccer" / "role-league" / "resume.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps("eng.1"))
    old = rp.time.time() - 901
    os.utime(rp.folder() / "soccer.json", (old, old))
    assert rp.run() == {"soccer": "published", "mlb": "ValueError"}
    req = SimpleNamespace(query={"sport": "nba"})
    assert json.loads(rp.snapshot(req)[1])["sport"] == "nba"
    file = rp.folder() / "nba.json"
    os.utime(file, (0, 0))
    monkeypatch.setattr(rp, "_build", lambda *_: None)
    assert rp.run()["nba"] == "waiting"
    assert rp.snapshot(req)[1]["state"] == "waiting"
    assert json.loads(file.read_bytes())["sport"] == "nba"
    assert rp.snapshot(SimpleNamespace(query={"sport": "../nba"}))[0] == 404

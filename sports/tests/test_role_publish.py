import json
import os
from types import SimpleNamespace

from sports import role_publish as rp, scheduler, web


def test_role_job_and_switch(monkeypatch):
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "1")
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")
    spec = scheduler.default_jobs()["role-averages"]
    assert "sports.role_publish" in spec["argv"] and spec["timeout_s"] == 65
    assert web.ROUTES["/api/sports/role-averages"][1] == web.MEMBER
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "0")
    assert "role-averages" not in scheduler.default_jobs() and rp.run() == {}


def test_publish_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(rp.config, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "1")
    def build(s, seconds):
        if s == "mlb":
            raise ValueError("unavailable")
        return dict(sport=s, cohorts={"test": {"markets": {}}})
    monkeypatch.setattr(rp, "_build", build)
    status = rp.run()
    assert status["nba"] == "published" and status["mlb"] == "ValueError"
    req = SimpleNamespace(query={"sport": "nba"})
    assert json.loads(rp.snapshot(req)[1])["sport"] == "nba"
    file = rp.folder() / "nba.json"
    os.utime(file, (0, 0))
    monkeypatch.setattr(rp, "_build", lambda *_: None)
    assert rp.run()["nba"] == "waiting"
    assert rp.snapshot(req)[1]["state"] == "waiting"
    assert json.loads(file.read_bytes())["sport"] == "nba"
    assert rp.snapshot(SimpleNamespace(query={"sport": "../nba"}))[0] == 404

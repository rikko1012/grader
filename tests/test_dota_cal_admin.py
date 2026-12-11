"""DOTA-CAL-1 legs export endpoints: owner-only, POST by header token only; GET returns the run state and the saved file."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dota_cal_run as dcr
import server
from tests.test_audit13_site import H, get, site  # noqa: F401  (site = the shared server fixture)


def test_cal_endpoints_are_admin_only(site, monkeypatch, tmp_path):
    monkeypatch.setenv("DOTA_RELEASE_DIR", str(tmp_path / "release"))
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    calls = []
    monkeypatch.setattr(dcr, "start", lambda: calls.append(1) or {"started": True})
    h = H("/admin/dota/cal_legs_run", headers={"Content-Length": "0"})
    h.do_POST()
    assert h.code == 403 and calls == []
    h = H("/admin/dota/cal_legs_run?token=tok123", headers={"Content-Length": "0"})
    h.do_POST()
    assert h.code == 403 and calls == []
    h = H("/admin/dota/cal_legs_run", headers={"Content-Length": "0", "X-Admin-Token": "tok123"})
    h.do_POST()
    assert h.code == 200 and calls == [1]
    assert get("/admin/dota/cal_legs.json").code == 404
    b = get("/admin/dota/cal_legs.json", headers={"X-Admin-Token": "tok123"}).body()
    assert set(b) == {"run", "saved"} and b["saved"]["state"] == "not_run"
    p = dcr.legs_path()
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"schema": "dota-cal-legs-1", "cohorts": {}}), encoding="utf-8")
    b = get("/admin/dota/cal_legs.json", headers={"X-Admin-Token": "tok123"}).body()
    assert b["saved"]["state"] == "ok" and b["saved"]["schema"] == "dota-cal-legs-1"

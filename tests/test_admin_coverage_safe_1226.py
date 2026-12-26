"""Owner diagnostics never warm, re-parse or retain full member boards."""
import json
import types

import admin_coverage as ac
import workspace_books as wb

NOW = 1_796_929_835.0


def no_build(*a, **kw):
    raise AssertionError("a diagnostic must not call a member reader")


def test_cold_boards_are_unknown_and_warm_esports_never_rebuilt(monkeypatch):
    import workspace_api as api
    import workspace_sports as ws
    import workspace_lol as lol
    for mod in (api, ws, lol):
        monkeypatch.setattr(mod, "snapshot", no_build)
        monkeypatch.setattr(mod, "_SNAP", {})
    for rows in (ac._cs2(None, NOW), ac._lol(None, NOW), ac._sports(None, "nba", NOW)):
        assert len(rows) == 1 and rows[0]["state"] == "unknown" and rows[0].get("count") is None
    lol._SNAP.update(body=b"not json", at=NOW, index={("pp","1"): {}},
                     feeds={"pp": {"at": NOW, "state":"ok"}})
    assert ac._lol(None, NOW)[0]["state"] == "ok"


def _fake(monkeypatch):
    state = {"at": NOW - 5, "state": "ok"}
    provider = {"sports": ["nba", "nfl"], "source": "direct", "feed": {"stale_after_s": 20}}
    monkeypatch.setattr(wb, "_LINES", {})
    monkeypatch.setattr(wb, "time", types.SimpleNamespace(time=lambda:NOW))
    monkeypatch.setattr(wb.bp, "enabled_ids", lambda: ["epick"])
    monkeypatch.setattr(wb.bp, "providers", lambda: {"epick":provider})
    monkeypatch.setattr(wb.bp, "state", lambda pid: state)
    monkeypatch.setattr(wb.bp, "freshness", lambda st,feed,now: st["state"])
    monkeypatch.setattr(wb, "board", no_build)
    monkeypatch.setattr(wb, "build", no_build)
    monkeypatch.setattr(wb, "json", types.SimpleNamespace(loads=no_build))
    return state


def _doc(lock=NOW + 60):
    return {"feed": {"at": wb._iso(NOW - 5), "state":"ok", "stale_after_s":20},
            "records":[{"event":{"start_utc":lock}}],
            "coverage":{"board_subjects":10, "covered_subjects":0, "coverage_pct":0.0,
                        "private":"not diagnostics", "reasons":{"untrusted":[]}}}


def test_cold_tabs_and_recount_cannot_start_build_or_refresh_old_body(monkeypatch):
    _fake(monkeypatch)
    for srv in (None, types.SimpleNamespace(shared=no_build)):
        assert set(wb.coverage(srv, now=NOW)["epick"]["nba"]) == {"error"}
    wb._note_lines("nba", "epick", b"not json", _doc(), restored=True)
    assert "error" in wb.coverage(None,now=NOW)["epick"]["nba"]


def test_tab_summary_expiry_replacement_withdrawal_and_zero(monkeypatch):
    state = _fake(monkeypatch)
    def read(t=NOW):
        return wb.coverage(None, now=t)["epick"]["nba"]
    wb._note_lines("nba","epick",b"not json",_doc())
    got = read()
    assert got["covered_subjects"] == 0 and got["board_subjects"] == 10
    assert "private" not in got and "reasons" not in got and "not json" not in json.dumps(got)
    got["board_subjects"] = 0
    assert read()["board_subjects"] == 10
    assert "error" in read(NOW - 1) and "error" in read(NOW + 15)
    state["at"] += 2
    assert "error" in read()
    state.update(at=NOW-5, withdrawn=True)
    assert "error" in read()
    state.update(withdrawn=False, state="failing")
    assert "error" in read()
    state["state"] = "ok"
    wb._note_lines("nba","epick",b"not json",_doc(NOW+2))
    assert "error" not in read(NOW+1) and "error" in read(NOW+2)
    monkeypatch.setattr(wb, "TTL", 3)
    wb._note_lines("nba","epick",b"not json",_doc())
    assert "error" in read(NOW+3)
    wb._LINES[("nba","epick")] = (None,"ok",(),None)
    assert "error" in read()

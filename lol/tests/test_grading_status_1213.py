from lol.center import worker


def test_status_reports_effective_worker_flags(monkeypatch):
    monkeypatch.setenv("LOL_LPF1_STATS", "kills,other,assists")
    monkeypatch.setenv("LOL_CAL", "0")
    r = worker.grading_status()
    assert r["markets"] == ["assists", "kills"]
    assert r["cal"] is False and r["hash"] is None and not r["active"]

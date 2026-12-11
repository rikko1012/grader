import importlib.util
import pathlib

_p = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "schedule_keeper.py"
_spec = importlib.util.spec_from_file_location("schedule_keeper", _p)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

T0 = sk._ts("2026-12-11T08:00:00Z")


def test_never_run_is_due():
    assert sk.due(None, 300, T0)


def test_recent_run_any_event_blocks_dispatch():
    runs = [{"created_at": "2026-12-11T07:58:00Z", "event": "schedule"},
            {"created_at": "2026-12-11T07:40:00Z", "event": "workflow_dispatch"}]
    assert sk.last_start(runs) == sk._ts("2026-12-11T07:58:00Z")
    assert not sk.due(sk.last_start(runs), 300, T0)


def test_old_enough_run_is_due_with_slack():
    last = sk._ts("2026-12-11T07:55:15Z")  # 4m45s ago, inside the 20 s slack
    assert sk.due(last, 300, T0)
    assert not sk.due(sk._ts("2026-12-11T07:56:00Z"), 300, T0)


def test_hourly_history_not_doubled():
    last = sk._ts("2026-12-11T07:17:00Z")
    assert not sk.due(last, 3600, T0)
    assert sk.due(last, 3600, sk._ts("2026-12-11T08:17:00Z"))


def test_tick_skips_on_read_failure_and_never_dispatches(monkeypatch):
    calls = []

    def fake(method, path, body=None):
        calls.append((method, path))
        return 502, {}

    monkeypatch.setattr(sk, "_req", fake)
    out = sk.tick(T0, log=lambda *_: None)
    assert set(out.values()) == {"read_failed"}
    assert all(m == "GET" for m, _ in calls)


def test_tick_dispatches_only_due_targets(monkeypatch):
    runs = {
        "hardrock-collector.yml": [{"created_at": "2026-12-11T07:50:00Z"}],
        "sport-history-backfill.yml": [{"created_at": "2026-12-11T07:30:00Z"}],
    }
    posts = []

    def fake(method, path, body=None):
        wf = path.split("/")[3]
        if method == "GET":
            return 200, {"workflow_runs": runs[wf]}
        posts.append(wf)
        assert body == {"ref": "main"}
        return 204, {}

    monkeypatch.setattr(sk, "_req", fake)
    out = sk.tick(T0, log=lambda *_: None)
    assert posts == ["hardrock-collector.yml"]
    assert out["sport-history-backfill.yml"] == "not_due"


def test_token_never_logged(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_SECRETVALUE")
    monkeypatch.setattr(sk, "_req", lambda *a, **k: (204, {"workflow_runs": []}))
    sk.tick(T0)
    assert "SECRETVALUE" not in capsys.readouterr().out

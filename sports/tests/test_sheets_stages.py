"""A killed sheets run still names the step it died in; the last finished run stays readable."""
import json

from sports import sheets
import pytest


def test_steps_are_on_disk_before_the_step_ends(tmp_path):
    p = tmp_path / "sheets_stages.json"
    st = sheets.Stages(p)
    st.run("sheets:nba", lambda: 1)
    seen = {}

    def dies():
        seen.update(json.loads(p.read_text(encoding="utf-8")))
        raise KeyboardInterrupt

    try:
        st.run("results", dies)
    except KeyboardInterrupt:
        pass
    assert seen["current"]["step"] == "results" and seen["current"]["finished"] is False
    assert [s[0] for s in seen["current"]["steps"]] == ["sheets:nba"] and seen["last_ok"] is None


def test_a_finished_run_survives_the_next_killed_one(tmp_path):
    p = tmp_path / "sheets_stages.json"
    st = sheets.Stages(p)
    st.run("sheets:nba", lambda: 1)
    st.done()
    st2 = sheets.Stages(p)
    st2._save("sheets:nba", False)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["last_ok"]["finished"] is True and d["current"]["finished"] is False


@pytest.mark.parametrize('fails', [False, True])
def test_public_results_watchdog_always_cancels(monkeypatch, fails):
    import faulthandler
    from sports import results_public
    calls = []
    con = object()
    monkeypatch.setenv('SPORTS_RESULTS_STACK_DUMP_S', '120')   # opt-in since results-fast-1210 (default off)
    monkeypatch.setattr(faulthandler, 'dump_traceback_later', lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(faulthandler, 'cancel_dump_traceback_later', lambda: calls.append('cancel'))
    def build(got, force=False):
        assert got is con and force is True
        if fails:
            raise RuntimeError('read failed')
        return {'ok': True, 'bytes': 123}
    monkeypatch.setattr(results_public, 'build_if_stale', build)
    if fails:
        with pytest.raises(RuntimeError, match='read failed'):
            sheets._public_results(con, force=True)
    else:
        assert sheets._public_results(con, force=True) == {'ok': True, 'bytes': 123}
    assert calls == [((120,), {'repeat': True}), 'cancel']


def test_public_results_without_stderr_descriptor_still_runs(monkeypatch):
    import faulthandler
    from sports import results_public
    def unsupported(*a, **k):
        raise OSError('no file descriptor')
    monkeypatch.setenv('SPORTS_RESULTS_STACK_DUMP_S', '120')
    monkeypatch.setattr(faulthandler, 'dump_traceback_later', unsupported)
    monkeypatch.setattr(faulthandler, 'cancel_dump_traceback_later', lambda: pytest.fail('not armed'))
    monkeypatch.setattr(results_public, 'build_if_stale', lambda con, force: {'ok': True})
    assert sheets._public_results(None) == {'ok': True}


def test_public_results_stack_dumps_are_off_by_default(monkeypatch):
    """results-fast-1210: the live runs that ended without a timeout or a cap kill ended right after a 120 s stack dump
    (481.4 s exit -11, 840.6 s); the periodic dump is opt-in (SPORTS_RESULTS_STACK_DUMP_S), off by default."""
    import faulthandler
    from sports import results_public
    monkeypatch.delenv('SPORTS_RESULTS_STACK_DUMP_S', raising=False)
    monkeypatch.setattr(faulthandler, 'dump_traceback_later', lambda *a, **k: pytest.fail('armed by default'))
    monkeypatch.setattr(faulthandler, 'cancel_dump_traceback_later', lambda: pytest.fail('not armed'))
    monkeypatch.setattr(results_public, 'build_if_stale', lambda con, force: {'ok': True})
    assert sheets._public_results(None) == {'ok': True}

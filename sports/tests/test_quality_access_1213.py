"""Daily sports check and owner access fixtures."""

from types import SimpleNamespace
from sports import api_model, config
from sports.model import gradecheck


def test_owner_report(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    req = SimpleNamespace(rest="grading-quality", role="member", query={"sport": "nba"})
    assert api_model.admin_model(req)[0] == 403
    req.role = "admin"
    assert api_model.admin_model(req) == (200, {"state": "missing"})
    assert not list(tmp_path.iterdir())
    for bad in ("/", "../nba", "dota", "nba?", ""):
        req.query = {"sport": bad}
        assert api_model.admin_model(req)[0] == 400


def test_score_rows_unchanged_on_quality_failure(tmp_path, monkeypatch):
    from forecast_feedback import quality

    monkeypatch.setattr(
        gradecheck, "_as_shown_snaps", lambda rows: {"f": {"grade": "B", "side": "over", "chance": 0.62}}
    )
    r = dict(fid="f", po=0.6, pu=0.4, pp=0.0, outcome="over")
    a, b = [dict(r)], [dict(r)]
    called = []

    def fail(*args, **kwargs):
        called.append(1)
        raise OSError

    monkeypatch.setattr(quality, "write", fail)
    assert gradecheck._daily_receipts(a, "nba", tmp_path) == gradecheck._daily_receipts(b, "nba", None)
    assert a == b and called == [1]

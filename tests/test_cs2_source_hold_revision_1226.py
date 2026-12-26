"""A saved CS2 decision's new no-stake status must retire the prior member copy."""
import json

import pytest

import publication_watch
import server
import workspace_api as api
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.workspace_fixture import default_rows


@pytest.mark.parametrize("prop", ["kills", "hs"])
@pytest.mark.parametrize("held", [dict(letter_held=True), dict(ga="ga-1"), dict(grade="LEAN", model_grade="LEAN", units=0.),
                                  dict(grade=None, model_grade=None, units=.5, units_model=0.)])
def test_hold_from_index_on_saved_pregame_row(prop, held):
    open_row = dict(default_rows()[0], prop=prop)
    row = dict(open_row, **held)
    assert row["graded_model"] and row["graded_at"] and row["side"]
    def revision(old, new):
        return publication_watch.hold_revision(dict(body=b"prev", index={1: old}, hold_rev=5), {1: new}, b"next", cs2=True)
    assert revision(open_row, row) == 6
    assert revision(row, row) == revision(row, open_row) == 5


def test_ordinary_independent_allocation_preserves_warm_copy():
    raw = default_rows()[0]
    for update in (dict(grade="B", model_grade="B"), dict(graded_at=None), dict(graded_model=None), dict(side=None),
                   dict(ap=True), dict(prop="other"), dict(units_model=False), dict(units_model=.5)):
        item = dict(raw, model_grade="LEAN", grade="LEAN", units=0.)
        item.update(update)
        assert publication_watch._limit(item, True) is None


@pytest.mark.parametrize("prop,opened", [("kills", True), ("hs", False)])
def test_publish_when_containment_applies_without_a_raw_marker(env, monkeypatch, prop, opened):  # noqa: F811
    for x in env.rows:
        x["prop"] = prop
    status = []
    monkeypatch.setattr(api.lc, "contained", lambda sport, stat: stat in status)
    monkeypatch.setattr(api.lc, "sel_opened", lambda sport, stat: opened and stat in status)
    def publish():
        server._GB.clear()
        api._build(server)
        return api._SNAP["hold_rev"], json.loads(api._SNAP["body"])["records"][0]["scout"]
    start, source = publish()
    assert source["model_version"] and source["forecast_at"] and source["grade"]
    assert not source.get("letter_held") and not source.get("ga")
    status.append(prop)
    rev, held = publish()
    assert held["ga"] == "ga-1" if opened else held["letter_held"]
    assert rev == start + 1 and publish()[0] == rev
    status.clear()
    assert publish()[0] == rev

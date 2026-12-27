"""A changed private CS2 forecast proof cannot outlive the refreshed board."""
from copy import deepcopy
import time
from types import SimpleNamespace

import workspace_api as api
from tests.workspace_fixture import default_rows


def test_cs2_same_member_bytes_cannot_keep_a_withdrawn_private_grade(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    monkeypatch.setattr(api, "_SNAP", dict(gen=0, at=0, body=None, index={}, props={}, last={}, feeds={}))
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setattr(api, "_held_legs", lambda sport, legs: legs)
    monkeypatch.setattr(api, "_HITS_FILL", {"srv": None})
    row = next(r for r in default_rows() if r["book"] == "prizepicks" and r["prop"] == "hs")
    row.update(grade="A", model_grade="A", p=.77, side="More",
               model_outcomes={"over": .77, "under": .23, "push": 0.0}, units=1.0, proj=row["line"] + 6)
    at = time.time()

    def read(book):
        return dict(version="fixture", updated=at, error=None, rows=[deepcopy(row)] if book == row["book"] else [])

    srv = SimpleNamespace(graded_board=read, comparison=SimpleNamespace(STALE_MIN=15))

    def pool():
        assert api._build(srv)[0] == 200
        return api._slip_pool_of(dict(api._SNAP), "cs2", None)

    legs, _ = pool()
    body = api._SNAP["body"]
    assert [leg["row_id"] for leg in legs] == [row["id"]]
    row.pop("graded_line")
    kept, why = pool()
    assert api._SNAP["body"] is body
    assert not kept and why["no_forecast"] == 1
    row["graded_line"] = row["line"]
    assert [leg["row_id"] for leg in pool()[0]] == [row["id"]]

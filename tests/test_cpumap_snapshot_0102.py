"""A sample in progress can never break the diagnostic used during a traffic burst."""
import collections

import cpumap as cp


def test_before_first_increment_and_while_next_sample_changes(monkeypatch):
    routes = {"board": [1, 20., 20., 0, 3.], "new": [0, 0., 0., 0, 0.]}
    rows = collections.deque([dict(at="18:59", n=2, ms=10., worst=6., steps=[2]),
                              dict(at="19:00", n=0, ms=0., worst=0., steps=[0])])
    monkeypatch.setattr(cp, "ROUTES", routes)
    monkeypatch.setattr(cp, "LATE", rows)
    first = cp.view()
    assert [r["route"] for r in first["routes"]] == ["board"]
    assert [r["mean_ms"] for r in first["late"]["minutes"]] == [5.]
    rows[0]["steps"][0] += 1
    assert first["late"]["minutes"][0]["steps"] == [2]
    rows[1]["n"] = 1
    routes["new"][0] = 1
    second = cp.view()
    assert len(second["routes"]) == len(second["late"]["minutes"]) == 2

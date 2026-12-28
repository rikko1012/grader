"""A short slate can still have a full period board on a cold disk."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research as mr, splits, store
from sports.tests.test_nhl_pending_form_1226 import ASOF, facts, details
from sports.tests.test_nhl_position_1227 import seal


def slate(tmp_path, monkeypatch):
    offer, _, events, sample, boxes = facts()
    detail = next(row for row in details()[1] if row["player_id"] == sample[0]["id"])
    rows, people, full, part = [], [], [], []
    root = tmp_path / "nhl"
    for i in range(72):
        pid, name = f"nhl:nhl:{50000+i}", f"Skater {i}"
        people.append(dict(sample[0], id=pid, name=name))
        o = seal(dict(offer, player=name, player_id=offer["player_id"].replace("aa000011", f"{i:08x}"),
                      offer_id=str(i), scope="first_period", stat="shots_on_goal", label="1st Period Shots on Goal",
                      sides={"over": offer["sides"]["over"]}))
        rows.append(dict(offer=o))
        b = dict(boxes[0], player_id=pid)
        d = deepcopy(detail)
        d["player_id"] = pid
        d["context"]["base"] = splits.binding(b)
        full.append(b)
        part.append(d)
    for i in range(42):
        rows.append(dict(offer=dict(offer, player=f"Rated {i}", offer_id=str(i+100)), forecast={"test": True},
                         identity={"player_id":f"nhl:nhl:{70000+i}", "event_id": events[0]["id"]}))
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, people))
    store.append(root/"history.db", full)
    store.append(root/"splits"/"history.db", part)
    return root, rows, people


@pytest.mark.parametrize("fast", [True, False])
def test_quiet_period_board_on_slow_disk(tmp_path, monkeypatch, fast):
    root, rows, people = slate(tmp_path, monkeypatch)
    rated = deepcopy(rows[72:])
    monkeypatch.setenv("SPORTS_NHL_PERIOD_HINTS_1227", "1")
    monkeypatch.setenv("SPORTS_NHL_SMALL_PERIOD_1228", str(int(fast)))
    clock = SimpleNamespace(wall=0., calls=0)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
    monkeypatch.setattr(mr, "process_time", lambda: 0.)
    primed = {}
    class Reader:
        def prime_nhl(self, path, ids, at, deadline):
            assert at == ASOF and deadline <= 7
            ids = list(dict.fromkeys(ids))
            if len(ids) >= 24:
                assert path not in primed and len(ids) <= 128
                primed[path] = set(ids)
                clock.wall += 1.
        def __call__(self, path, sport, pid, limit, *, as_of):
            assert as_of == ASOF and limit == 40
            if pid not in primed.get(path, ()):
                clock.calls += 1
                clock.wall += .20
            return store.history(path, sport, pid, limit, as_of=as_of)
    stats = {}
    n = mr._attach(root, "nhl", rows, ASOF, 5000000, 50, Reader(), metrics=stats, form_deadline=40)
    if fast:
        assert n == 72 and clock.calls == 0 and len(primed) == 2
        assert stats["nhl_period_hints"] == 72 and not stats.get("history_time_deferred")
        for r, player in zip(rows, people):
            log = r["research_log"]
            assert log["player_id"] == player["id"] and log["scope"] == "first_period"
            assert log["verified_splits"] and log["games"][0][3] == 1 and "forecast" not in r
    else:
        assert 0 < n < 72 and stats["history_time_deferred"] == 72 - n
        assert 0 < clock.calls <= 86
    assert rows[72:] == rated


def test_short_board_still_checks_identity_and_split_binding(tmp_path, monkeypatch):
    root, rows, people = slate(tmp_path, monkeypatch)
    people.append(dict(people[0], id="nhl:nhl:90001"))
    rows[1]["link"] = {"event_id": "nhl:nhl:99999"}
    rows[2]["offer"].update(role="RW")
    rows[3]["offer"].update(stat="goals")
    stats = {}
    mr.attach(root, "nhl", rows, ASOF, 5000000, 50, metrics=stats)
    assert stats["nhl_period_hints"] >= 68
    assert all("research_log" not in r for r in rows[:4])
    assert all(r["research_log"]["player_id"] == p["id"] for r,p in zip(rows[4:72],people[4:]))

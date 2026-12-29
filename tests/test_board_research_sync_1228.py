"""Research can update under the very same line. A clock-only poll stays cheap."""
from copy import deepcopy
import json

import pytest

import board_first
import league_ready as lr
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site, text  # noqa: F401


def publication(site, sport, *, mutate=None):
    previous = wn._SNAP.get(sport, {})
    key = ("prizepicks", "abc")
    rec = (deepcopy(previous["index"][key]["rec"]) if previous.get("index") else
           {"offer": {"line": 8.5, "revision": "same", "seen_at": 10}, "event": {"id": "game"},
            "player": {"id": "player"}, "history": {"l10": None},
            "scout": {"read_rev": "no-forecast", "projection": None, "units": 0}})
    if mutate:
        mutate(rec)
    body = json.dumps(dict(sport=sport, records=[rec], pad="x" * 3000)).encode()
    now = site["now"][0]
    snap = dict(index={key: {"rec": rec}}, at=now, built_at=now, body=body, rows=1, open_until=now+60)
    wn._bind_research(previous or None, snap)
    wn._SNAP[sport] = snap
    return snap


@pytest.mark.parametrize("sport", ["cbb", "nhl", "cfb"])
@pytest.mark.parametrize("change", [
    lambda r: r["history"].update(l10=dict(n=10, hit=6)),
    lambda r: r["scout"].update(projection=8.4),
    lambda r: r["scout"].update(read_rev="workload"),
    lambda r: r["scout"].update(source_hold=True),
    lambda r: r["player"].update(id="confirmed"),
    lambda r: r["event"].update(id="rescheduled"),
    lambda r: r["offer"].update(line=7.5),
    lambda r: r["offer"].update(under=dict(offered=False)),
    lambda r: r.update(market=dict(period="first_period")),
    lambda r: r.update(slip_ok=False),
    lambda r: r["scout"].update(hold=dict(code="av_out")),
    lambda r: r["offer"].update(revision="updated"),
])
def test_changed_read_preempts_both_pages(site, sport, change, monkeypatch):
    monkeypatch.setenv(wn.switch_name(sport), "1")
    first = publication(site, sport)
    packed = site["get"](sport)
    assert text(packed) == first["body"]
    now = site["now"][0] = site["now"][0] + 1
    assert board_first._usable(server, sport, packed, now)
    fresh = publication(site, sport, mutate=change)
    assert fresh["hold_rev"] != first["hold_rev"]
    assert not board_first._usable(server, sport, packed, now)
    assert lr._why_not(sport, packed, now) == "switch or hold changed"
    assert not lr._late_ok(sport, packed, "switch or hold changed", now)
    assert text(site["get"](sport)) == fresh["body"]
    assert site["n"] == 2


def test_poll_without_new_research_reuses_finished_answer(site):
    first = publication(site, "nhl")
    page = site["get"]("nhl")
    site["now"][0] += 1
    next_ = publication(site, "nhl", mutate=lambda r: r["offer"].update(seen_at=11))
    assert next_["body"] != first["body"] and next_["hold_rev"] == first["hold_rev"]
    assert site["get"]("nhl") is page and site["n"] == 1


def test_deadline_alone_and_row_retirement_end_old_version(site, monkeypatch):
    first = publication(site, "nhl")
    changed = dict(first, history_until=site["now"][0]+5)
    wn._bind_research(first, changed)
    assert changed["hold_rev"] != first["hold_rev"]
    removed = dict(changed, index={})
    wn._bind_research(changed, removed)
    assert removed["hold_rev"] != changed["hold_rev"]
    monkeypatch.setenv("SCOUT_NS_RESEARCH_SYNC_1228", "0")
    old_policy = dict(first, hold_rev=-1)
    wn._bind_research(changed, old_policy)
    assert old_policy["hold_rev"] == -1

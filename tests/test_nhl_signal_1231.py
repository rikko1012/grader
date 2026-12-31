"""A new publication can retire the member board during a different league's turn."""
import pytest

import board_handoff
import league_ready as lr
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site, text  # noqa: F401


def ready(site, monkeypatch):
    monkeypatch.setenv("SCOUT_NHL_WAKE_1231", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    monkeypatch.setattr(lr, "_first_page", lambda *_: None)
    wn._SNAP["nhl"]["hold_rev"] = 1
    kept = site["get"]("nhl")
    site["now"][0] += lr.wr.LEAST_S + .5
    lr._WAKE.clear()
    return kept


def publish(site, revision=2):
    new = dict(wn._SNAP["nhl"], at=site["now"][0], built_at=site["now"][0], hold_rev=revision,
               body=b'{"records":[],"current":true}' + b" " * 3000)
    wn._publish_snapshot("nhl", new)
    return new


def test_card_retires_old_hockey_and_wakes_existing_board_loop(site, monkeypatch):
    old = ready(site, monkeypatch)
    new = publish(site)
    assert lr._WAKE.is_set() and site["n"] == 1
    assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"
    assert site["warm"](ready=lambda: False) == ["nhl"]
    assert lr._why_not("nhl", lr._READY["nhl"], site["now"][0]) is None
    assert text(site["get"]("nhl")) == new["body"] and site["n"] == 2
    assert site["most"] == 1 and lr._READY["nhl"]["hold_rev"] == 2
    lr._WAKE.clear()
    publish(site, revision=2)
    assert not lr._WAKE.is_set()


@pytest.mark.parametrize("case", ["current", "other", "quiet", "disabled", "off", "old", "unchanged"])
def test_no_new_turn_for_unchanged_disabled_or_unrequested(site, monkeypatch, case):
    old = ready(site, monkeypatch)
    new = dict(wn._SNAP["nhl"], hold_rev=2)
    if case == "current":
        wn._SNAP["nhl"]["hold_rev"] = 2
        new["hold_rev"] = old["hold_rev"]
    if case == "quiet":
        site["now"][0] += lr.ASKED_S
    if case == "disabled":
        monkeypatch.setenv("SCOUT_NHL_WAKE_1231", "0")
    if case == "off":
        monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "0")
    if case == "old":
        new["at"] = old["snap_at"] - .1
    if case == "unchanged":
        new["hold_rev"] = 1
    wn._publish_snapshot("cfb" if case == "other" else "nhl", new)
    assert not lr._WAKE.is_set() and site["n"] == 1


@pytest.mark.parametrize("case", ["changed", "pending", "unread", "pressure", "backoff", "spacing", "expiring", "off"])
def test_mid_round_change_never_multiplies_work_or_bypasses_a_guard(site, monkeypatch, case):
    old = ready(site, monkeypatch)
    if case == "spacing":
        site["now"][0] = old["at"] + .5
    if case == "backoff":
        lr._LATER["nhl"] = site["now"][0] + 8
    if case == "pending":
        lr._DUE.add("nhl")
        lr._ASKED["cfb"] = lr._ASKED["cbb"] = site["now"][0]
        site["get"]("cbb")
        lr._DUE.add("cbb")
        lr._WAKE.clear()
    if case == "unread":
        lr._ASKED.pop("nhl")
    if case == "off":
        monkeypatch.setenv("SCOUT_NHL_WAKE_1231", "0")
    if case == "expiring":
        site["get"]("cbb")
        lr._READY["cbb"]["hard"] = site["now"][0]+2
        lr._DUE.add("cbb")
        lr._ASKED["cfb"] = site["now"][0]
    calls = []

    def make(srv, sport):
        calls.append(sport)
        if sport == "cfb":
            publish(site)
            if case == "pressure":
                monkeypatch.setattr(lr.membudget, "optional_room", lambda: False)
        return site["make"](srv, sport)

    result = lr.warm_once(server, make, site["snapshot"])
    if case in ("changed", "pending"):
        assert result == ["cfb", "nhl", "cbb"]
        assert calls.count("nhl") == 1
        assert lr._READY["nhl"]["hold_rev"] == 2
    else:
        assert result == (["cfb"] if case == "pressure" else ["cfb", "cbb"])
        assert "nhl" not in calls
        assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"
    assert site["most"] == 1

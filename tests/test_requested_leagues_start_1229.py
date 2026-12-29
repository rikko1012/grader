"""Requested boards can renew during CS2 startup without warming unopened sports."""
from pathlib import Path

import board_handoff
import league_ready as lr
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site, text  # noqa: F401


def test_league_loop_does_not_queue_behind_cs2_startup():
    main = Path(server.__file__).read_text(encoding="utf-8").split('if __name__ == "__main__":')[-1]
    steps = ("nba-nfl", "other boards", "pictures", "first-pages", "leagues-ready", "warm-start", "autobuild-warm")
    at = [main.index(f'later.add("{s}"') for s in steps]
    assert at == sorted(at)
    assert main.count('later.add("leagues-ready"') == 1
    assert 'kwargs={"ready": lambda: WARM_START["finished"]}' in main[at[4]:at[5]]


def test_requested_nhl_renews_during_slow_start_and_respects_pressure(site, monkeypatch):
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    monkeypatch.setattr(lr, "_first_page", lambda *_: None)
    status = {"done": 1, "total": 28, "finished": False}

    def tick():
        return site["warm"](ready=lambda: status["finished"])

    lr.used()
    assert tick() == []                              # Opening the app alone cannot compete with startup.
    old = site["get"]("nhl")
    start = site["now"][0]
    site["now"][0] += lr.WARM_S
    new = site["put"]("nhl", 2)
    wn._SNAP["nhl"]["hold_rev"] = 2
    with monkeypatch.context() as pressure:
        pressure.setattr(lr.membudget, "optional_room", lambda: False)
        assert tick() == [] and site["n"] == 1
        assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"

    assert tick() == ["nhl"] and site["n"] == 2
    for _ in range(2):
        site["now"][0] += lr.WARM_S
        assert tick() == ["nhl"]                     # Same bytes, checked again.
    site["now"][0] = start + 155
    assert set(lr._READY) == {"nhl"}
    assert lr._why_not("nhl", lr._READY["nhl"], site["now"][0]) is None
    assert text(site["get"]("nhl")) == new and site["n"] == 2
    status["finished"] = True
    assert tick() == ["nhl", "cfb", "cbb"]           # Reader demand first, then ordinary warming.
    assert site["most"] == 1

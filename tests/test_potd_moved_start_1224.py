"""Owner order Dec 25, 2026, fault 7: the bell and the Pick of the Day print the start the board prints. kelieN's pick was written at
3 AM CT; Elimai vs WW then moved to 4 AM on the board and the frozen pick kept the old hour. Fixture data only."""
from datetime import datetime, timedelta, timezone

import pytest

import potd

NOW = datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc)
OLD, NEW = "2026-12-24T09:00:00+00:00", "2026-12-24T10:00:00+00:00"


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(potd, "path", lambda: tmp_path / "potd.json")
    potd.reset()
    yield
    potd.reset()


def pick(**kw):
    p = {"v": 1, "sport": "cs2", "day": "2026-12-24", "player": "kelieN", "team": "Elimai", "opponent": "WW", "matchup": "Elimai vs WW", "stat": "kills",
         "stat_label": "Kills", "period": "maps12", "period_label": "Maps 1-2", "line": 27.5, "side": "over", "grade": "B", "p": .585,
         "projection": 29.1, "start_utc": OLD, "match_id": 2401424, "event_id": "hltv:2401424", "maps": ["Mirage", "Nuke"],
         "settle": {"kind": "picklog", "pick_id": 1}, "result": None}
    p.update(kw)
    p["post"] = potd.post_text(p)
    return p


def items(start, eid="hltv:2401424"):
    return [(("prizepicks", "1"), {"event": {"id": eid, "start_utc": start}, "offer": {"platform": "prizepicks"}})]


@pytest.mark.parametrize("now", [NOW, NOW + timedelta(hours=1, minutes=30)])       # before the old hour, and between the two hours
@pytest.mark.parametrize("gone", [None, "event_id"])                                # a pick written before this release has the match id only
def test_a_moved_match_moves_the_frozen_start(now, gone):
    p = pick()
    if gone:
        p.pop(gone)
    assert potd.freeze("cs2", p)
    potd.refresh_starts(None, "cs2", now, items(NEW))
    got = potd.picks("cs2")[0]
    assert got["start_utc"] == NEW and "4 AM CT" in got["post"] and "3 AM CT" not in got["post"]
    assert {k: v for k, v in got.items() if k not in ("start_utc", "post")} == {k: v for k, v in p.items() if k not in ("start_utc", "post")}
    card = potd.card(got, True)
    assert card["start_ct"] == "Thu 4 AM CT" and card["start_utc"] == NEW


def test_the_pass_reads_the_board_once_and_only_moves_open_picks(monkeypatch):
    potd.freeze("cs2", pick())
    asked = []
    monkeypatch.setattr(potd, "board", lambda srv, sport: asked.append(sport) or (None, items(NEW)))
    potd.refresh_starts(None, "cs2", NOW)
    assert asked == ["cs2"] and potd.picks("cs2")[0]["start_utc"] == NEW
    potd._update("cs2", "2026-12-24", result="W")
    potd.refresh_starts(None, "cs2", NOW)
    assert asked == ["cs2"]                                                         # settled: nothing left to follow, no read


@pytest.mark.parametrize("rows", [[], items(NEW, "hltv:9"), items("2026-12-24T07:00:00+00:00"), items(None)])
def test_a_match_off_the_board_another_match_or_a_past_start_changes_nothing(rows):
    potd.freeze("cs2", pick())
    potd.refresh_starts(None, "cs2", NOW, rows)
    assert potd.picks("cs2")[0]["start_utc"] == OLD


def test_a_new_pick_keeps_its_events_id():
    import inspect
    assert '"event_id": rec["event"].get("id")' in inspect.getsource(potd.build_pick)

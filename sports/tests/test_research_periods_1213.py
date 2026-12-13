"""A partial research run may save verified components but cannot publish a partial board."""

import base64
import json
import time
import zlib

import pytest

from sports import listed_research as lr, listed_stats
from sports.tests.test_period_inventory_1213 import NOW, game_db, play
from sports.tests.test_listing_continuity_1213 import line, send, read, UD


def packed(db, one, q=1):
    k = 0
    events = []
    for i in range(1, 5):
        k += 1
        events.append(play(k, i, "Make", [("77", "shooter")], scoring=int(i == q),
                           shooting=1, score_value=one, text=""))
    cols = list(events[0])
    values = [list(r.values()) for r in events]
    return ",".join(cols), base64.b64encode(zlib.compress(json.dumps(values).encode())).decode()


@pytest.fixture()
def fixture(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SPORTS_PERIOD_SUMMARIES_1213", raising=False)
    c = game_db(tmp_path / "games.db")
    c.execute("CREATE TABLE sports_game_plays_z (league, event_id, cols, data)")
    c.execute("UPDATE sports_game_games SET n_plays=4,pbp_source='full',participants=1 WHERE event_id IN ('1','2','3')")
    for i in range(1, 4):
        c.execute("INSERT INTO sports_game_plays_z VALUES ('nba',?,?,?)", (str(i), *packed(c, i - 1)))
    c.commit()
    root = tmp_path / "new_sports"
    root.mkdir()
    r = line("points", "q1")
    send(root, UD, NOW, [r])
    try:
        yield c, root, r
    finally:
        c.close()


def test_restart_and_correction_with_matching_clock(fixture, monkeypatch):
    c, root, r = fixture
    key = lr.binding("nba", r)
    f = listed_stats.basketball
    seen = []

    def observe(*args):
        seen.append(True)
        return f(*args)

    monkeypatch.setattr(listed_stats, "basketball", observe)

    def refresh(t):
        send(root, UD, NOW + t, [r])
        assert lr.run(root, NOW + t) == {"nba": 1}
        return read(root, "nba", NOW + t)["research"]["series"][key]

    original = refresh(0)
    assert [x[2] for x in original[1]] == [0, 1, 2]
    assert len(seen) == 3
    assert refresh(601) == original and len(seen) == 3
    # Exact same event, count, fetched_at and final box. The point moved to Q2.
    c.execute("UPDATE sports_game_plays_z SET cols=?,data=? WHERE event_id='2'", packed(c, 1, 2))
    c.commit()
    assert [x[2] for x in refresh(1202)[1]] == [0, 0, 2]
    assert len(seen) == 4
    # A conflicting total must suppress the earlier Q1 stat.
    c.execute("UPDATE sports_game_players SET stats=? WHERE event_id='2'", (json.dumps(dict(minutes=30, points=8)),))
    c.commit()
    assert [x[2] for x in refresh(1803)[1]] == [0, 2]
    assert len(seen) == 5
    monkeypatch.setenv("SPORTS_PERIOD_SUMMARIES_1213", "0")
    assert [x[2] for x in refresh(2404)[1]] == [0, 2]
    assert len(seen) == 8


def test_interrupted_pass_reuses_only_completed_games(fixture, monkeypatch):
    c, root, r = fixture
    calls = []
    old = listed_stats.basketball

    def slow(*args):
        calls.append(1)
        if len(calls) == 3:
            raise TimeoutError
        return old(*args)

    monkeypatch.setattr(listed_stats, "basketball", slow)
    assert lr.run(root, NOW) == {"nba": "TimeoutError"}
    assert "research" not in read(root, "nba", NOW)
    assert lr.run(root, NOW + 1) == {"nba": 1}
    assert len(calls) == 4
    key = lr.binding("nba", r)
    saved = read(root, "nba", NOW + 1)["research"]["series"][key]
    direct = lr.compute(c, "nba", [r], NOW + 1, time.monotonic() + 4)
    assert saved == direct[key]
    # Damage to optional derived files cannot discard verified primary work.
    files = list(root.glob("*periods*"))
    assert files
    for path in files:
        path.write_bytes(b"corrupt")
    send(root, UD, NOW + 610, [r])
    assert lr.run(root, NOW + 610) == {"nba": 1}
    assert read(root, "nba", NOW + 610)["research"]["series"][key] == saved

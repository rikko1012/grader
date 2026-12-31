"""A small productive read may finish once. A partial result must never leave the reader."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

import research_api as api
import research_cs2 as R
import research_focus as focus
import workspace_api as wa
from tests.test_cs2_peer_query_1231 import archive  # noqa: F401
from tests.test_matchup_board_pair_1231 import GAME, PICK


SWITCH = "SCOUT_CS2_PEER_IO_1231"


@pytest.fixture
def slow(archive, monkeypatch):
    # Keep the same read-only indexed query and model disk delays between
    # its rows. No timer, background job or second query in this fixture.
    tick, reads = [0.], []
    connect = sqlite3.connect

    class Disk(sqlite3.Connection):
        def execute(self, sql, params=()):
            cursor = super().execute(sql, params)
            if not sql.startswith("SELECT "):
                return cursor
            reads.append(sql)
            assert "INDEXED BY picks_match" in sql
            assert super().execute("PRAGMA query_only").fetchone()[0] == 1
            assert cursor.fetchone()["player_id"] == 32
            def records():
                for i, delay in enumerate(disk.delays):
                    tick[0] += delay
                    yield dict(PICK, id=i)
            return records()

    def disk(path, **kw):
        assert path == archive.resolve().as_uri() + "?mode=ro"
        tick[0] += disk.open_time
        return connect(path, factory=Disk, **kw)

    disk.delays, disk.open_time, disk.cpu_share = [.05] * 29, 0., .01
    monkeypatch.setattr(focus.sqlite3, "connect", disk)
    monkeypatch.setattr(focus, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    monkeypatch.setattr(focus, "thread_time", lambda: tick[0] * disk.cpu_share)
    monkeypatch.setenv(SWITCH, "1")
    return tick, disk, reads


def query(*, ids=(123, 124), players=(32, 33), start=0):
    return focus._picks(ids, market=("hs", "12"), player_ids=players, peer_started=start)


def test_same_read_identical_to_warm_without_restarting(slow, monkeypatch):
    tick, disk, reads = slow
    with monkeypatch.context() as m:
        m.setenv(SWITCH, "0")
        with pytest.raises(sqlite3.OperationalError, match="timed out"):
            query()
    assert .8 <= tick[0] < .86 and len(reads) == 1
    tick[0] = 0
    current = query()
    assert tick[0] == pytest.approx(1.45) and len(current) == 29 and len(reads) == 2
    disk.delays = [0.] * 29
    tick[0] = 0
    assert query() == current and reads == [reads[0]] * 3


@pytest.mark.parametrize("cause", ["slow_open", "no_progress", "single", "stalled", "busy", "cpu",
                                  "cutoff", "matches", "players", "non_focus", "broad"])
def test_no_partial_sample_and_no_extra_query(slow, cause):
    tick, disk, reads = slow
    options = {}
    if cause == "slow_open":
        disk.open_time = .251
    elif cause == "no_progress":
        disk.delays[0] = .81
    elif cause == "single":
        disk.delays[:2] = [.7, .11]
    elif cause == "stalled":
        disk.delays[16] = .41
    elif cause == "busy":
        assert focus._PEER_IO.acquire(blocking=False)
    elif cause == "cpu":
        disk.cpu_share = .25
    elif cause == "cutoff":
        disk.delays = [.05] * 45
    elif cause == "matches":
        options["ids"] = range(120, 131)
    elif cause == "players":
        options["players"] = range(1, 52)
    elif cause == "non_focus":
        options["start"] = None
    elif cause == "broad":
        disk.delays = [.005] * 210
    try:
        with pytest.raises(sqlite3.OperationalError, match="timed out"):
            query(**options)
    finally:
        if cause == "busy":
            focus._PEER_IO.release()
    assert len(reads) == 1 and tick[0] <= 2.06
    assert focus._PEER_IO.acquire(blocking=False)
    focus._PEER_IO.release()


@pytest.mark.parametrize("anchor,opponent", [(0., 0.), (.3, 0.), (0., 13.4)])
def test_includes_anchor_and_opponent_in_request_budget(monkeypatch, slow, anchor, opponent):
    tick, _, reads = slow
    def snapshot(*args):
        tick[0] += anchor
        return PICK, {}, None

    def opponents(name):
        tick[0] += opponent
        return {"series": [GAME, dict(GAME, id=124, player_id=33, player="Other")]}

    monkeypatch.setattr(api, "on", lambda: True)
    monkeypatch.setattr(wa, "_sport_q", lambda *a: "cs2")
    monkeypatch.setattr(focus, "_anchor_source", snapshot)
    monkeypatch.setattr(focus, "_tag", lambda *a: {"player": "other"})
    monkeypatch.setattr(api, "_cs2_tonight", lambda *a: None)
    monkeypatch.setattr(R, "opponent_rows", opponents)
    monkeypatch.setattr(R, "prices", lambda: {})
    srv = SimpleNamespace(shared=lambda key, fn, **kw: fn()[:2], studio_rate_ok=lambda *a, **k: True)
    h = SimpleNamespace(send=lambda status, body, **k: (status, body))
    q = dict(sport="cs2", book="underdog", tab="similar", id="xx", revision="1")
    status, body = focus.get_focus(h, srv, q, "test", None, None)
    assert status == 200 and len(reads) == 1
    doc = json.loads(body)["data"]
    assert len(doc["rows"]) == 2
    if anchor or opponent:
        assert tick[0] - anchor - opponent < .86 and doc["archive_pending"]
        assert all(r.get("line") is None for r in doc["rows"])
    else:
        assert tick[0] == pytest.approx(1.45) and not doc.get("archive_pending")
        assert [r.get("line") for r in doc["rows"]] == [None, 12.5]

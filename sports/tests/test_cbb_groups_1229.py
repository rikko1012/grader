"""CBB scheduling can save source page misses. No join, quote or grade may move."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from sports.new_sports import cbb_groups, member_research as mr

AT = "2026-12-29T19:00:00+00:00"
START = "2026-12-30T01:00:00+00:00"


def slate(n=48):
    rows = []
    for book in ("prizepicks", "underdog"):
        for i in range(n):
            for stat in ("points", "rebounds", "assists", "pra"):
                pid = f"cbb:{book}:{i:03}"
                rid = pid + stat
                o = dict(platform=book, sport="cbb", player_id=pid, event_id=f"cbb:{book}:1",
                         team="AAA", player=f"Player {i}", scope="full_game", variant="standard", start=START,
                         stat=stat, line=3.5, revision=rid)
                rows.append(dict(row_id=rid, offer=o, quote={"expires_at":START}, no_forecast="no_forecast"))
    return rows


def run(tmp_path, monkeypatch, enabled, seconds=7):
    (tmp_path / "history.db").touch()
    rows = slate()
    # One stale link, one collision and one entire missed athlete before
    # the optional box cutoff. Verify both exact and held outcomes.
    rows[192]["link"] = {"player_id":"cbb:espn:999"}
    rows[0]["source_lock"] = "2026-12-30T00:50:00+00:00"
    monkeypatch.setenv("SPORTS_CBB_GROUP_HISTORY_1229", enabled)
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([{"id":"event"}],[{}]))
    calls, reads, boxes, counts = [], [], {}, {}
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: len(reads) * .05))

    def proof(o, *args, **kw):
        calls.append(o["revision"])
        i = int(o["player_id"].split(":")[-1])
        if i == 1:
            return {"resolved":False}
        if i == 4 and o["platform"] == "underdog":
            i = 404
        return dict(resolved=True, event_id="event", player_id=f"cbb:espn:{i}", source_start=START)

    def read(path, sport, pid, limit, *, as_of):
        assert sport == "cbb" and limit == 40 and as_of == AT
        reads.append(pid)
        return [dict(player_id=pid, sport=sport, event_id="old", scope="full_game", start="2026-12-01T12:00:00Z",
                     context={}, known_at="2026-12-02T12:00:00Z", opponent="BBB",
                     stats=dict(pts=int(pid.split(":")[-1]), reb=2, ast=5))]

    monkeypatch.setattr(mr.identity, "resolve", proof)
    n = mr._attach(tmp_path, "cbb", rows, AT, 3_000_000, seconds, read, counts, box_logs=boxes)
    assert n == sum("research_log" in r for r in rows)
    return rows, calls, reads, boxes, counts


def test_same_receipts_locks_and_box_prefix_with_fewer_reads(tmp_path, monkeypatch):
    before, old_calls, old_reads, old_boxes, _ = run(tmp_path, monkeypatch, "0")
    after, calls, reads, boxes, _ = run(tmp_path, monkeypatch, "1")
    assert len(reads) < len(old_reads)
    assert before == after and len(calls) == len(after) and sorted(calls) == sorted(old_calls)
    assert len(boxes) == 96 and list(boxes.items()) == list(old_boxes.items())
    assert "research_log" not in after[192]
    assert after[192+16]["research_log"]["games"][0][-1] == 404
    assert after[16]["research_log"]["games"][0][-1] == 4
    assert after[0]["source_lock"] == after[1]["source_lock"] == "2026-12-30T00:50:00+00:00"


def test_equal_read_cutoff_and_deferral_accounting(tmp_path, monkeypatch):
    before, _, old_reads, _, _ = run(tmp_path, monkeypatch, "0", 1.575)
    after, calls, reads, _, counts = run(tmp_path, monkeypatch, "1", 1.575)
    assert len(reads) == len(old_reads) == 32
    assert counts["history_time_deferred"] == len(after) - len(calls)
    assert not any("research_log" in r for r in before[192:])
    assert any("research_log" in r for r in after[192:])


@pytest.mark.parametrize("change", [
    {"price_ladder_only": True}, {"_ladder_key":"x"}, {"quote":{"missing_reason":"refresh_pending"}},
    {"scope":"first_half"}, {"variant":"goblin"}, {"sport":"cfb"},
])
def test_optional_and_nonstandard_queues_keep_their_order(change):
    rows = slate(8)
    (rows[-1]["offer"] if set(change) <= {"scope","variant","sport"} else rows[-1]).update(change)
    assert list(cbb_groups.turns(rows, None)) == [(i,r,False) for i,r in enumerate(rows)]


def test_frozen_forecast_tail_and_schedule_hints_are_local():
    rows = slate(8)
    for row in rows[-3:]:
        row["forecast"] = {}
    rows[32]["offer"]["player"] = "PLAYER-0"
    rows[33]["offer"]["team"] = "ZZZ"
    rows[34]["offer"]["start"] = AT
    before = deepcopy(rows)
    visits = [r for i,r,warm in cbb_groups.turns(rows, None)]
    assert visits[4] is rows[32]
    assert visits.index(rows[33]) > visits.index(rows[31])
    assert visits.index(rows[34]) > visits.index(rows[31])
    assert visits[-3:] == rows[-3:] and rows == before

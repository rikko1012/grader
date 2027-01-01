"""Admin-only NHL reader timings. Never add fields to an offer or its wire."""
from concurrent.futures import ThreadPoolExecutor
import json
import pytest
from sports.new_sports import member, nhl_member_status, nhl_pp_clock as timing
from sports.tests.test_nhl_pp_middle_1230 import (  # noqa: F401
    AT, board, clock, db, mr, price_options as po,
)


def test_counters_identify_setup_row_and_check_waits(monkeypatch):
    ns = [0]
    monkeypatch.setattr(timing, "perf_counter_ns", lambda: ns[0])
    monkeypatch.setattr(timing, "thread_time_ns", lambda: ns[0] // 8)
    with timing.measure() as trace:
        trace.start()
        ns[0] += 240_000_000
        trace.mark("verify")
        def read(p):
            ns[0] += p
            return "page"
        split = trace.wrap("split", read)
        assert split(1_040_000_000) == split(40_000_000) == "page"
        trace.mark("rows")
        ns[0] += 80_000_000
        trace.mark("detach")
        r = trace.counts()
        assert r["nhl_pp_verify_wall_ms"] == 240
        assert r["nhl_pp_verify_off_cpu_ms"] == 210
        assert r["nhl_pp_rows_wall_ms"] == r["nhl_pp_split_sum_ms"] == 1080
        assert r["nhl_pp_split_max_ms"] == 1040
        assert r["nhl_pp_detach_wall_ms"] == 80
        assert set(r) <= timing.NAMES <= nhl_member_status.COUNTS


def test_exceptions_and_concurrent_sport_calls_do_not_mix():
    assert timing.current.get() is None
    def fail():
        raise ValueError("unavailable")
    with pytest.raises(ValueError, match="unavailable"):
        with timing.measure() as outer, ThreadPoolExecutor(1) as pool:
            assert pool.submit(timing.current.get).result() is None
            with timing.measure() as inner:
                assert timing.current.get() is inner and inner is not outer
            assert timing.current.get() is outer
            outer.wrap("split", fail)()
    assert timing.current.get() is None


@pytest.mark.parametrize("enabled", [True, False])
def test_write_and_verified_board_do_not_carry_timings(tmp_path, monkeypatch, enabled):
    (tmp_path / "nhl").mkdir()
    snapshots = []
    def build(root, sport, **kwargs):
        p = timing.current.get()
        assert bool(p) == enabled
        if p:
            p.start()
            p.mark("rows")
        return {"rows": [], "counts": {"nhl_pp_logs": 400}, "built_at": AT.isoformat()}
    def write(path, doc):
        snapshots.append(json.dumps(doc))
        return len(snapshots[-1])
    monkeypatch.setattr(member, "build", build)
    monkeypatch.setattr(member, "write", write)
    monkeypatch.setattr(member, "read_snapshot", lambda *a, **kw: json.loads(snapshots[0]))
    env = {member.SNAPSHOT_ENV: "1", "SCOUT_QUOTE_HISTORY": "0", timing.SWITCH: str(int(enabled))}
    result = member.run(tmp_path, now=AT, sports=["nhl"], env=env)
    assert result["status"] == "ok", result
    assert timing.current.get() is None
    assert set(json.loads(snapshots[0])["counts"]) == {"nhl_pp_logs"}
    counts = nhl_member_status.recent(tmp_path)[0]["counts"]
    assert ("nhl_pp_rows_wall_ms" in counts) == enabled and counts["nhl_pp_logs"] == 400


def test_metered_reader_same_wire_and_clock_with_slow_source(board, clock, monkeypatch):
    replay, _, _ = board
    # The production job includes measured CPU milliseconds in its output.
    # Replay identical CPU time as well as the fixture's scripted wall time.
    monkeypatch.setattr(mr, "process_time", lambda: clock[0] * .10)
    expected, counts, _ = replay(cut=960.5, cost=.002)
    spent = clock[0]
    with timing.measure() as trace:
        got, current, _ = replay(cut=960.5, cost=.002)
    assert clock[0] == spent
    assert po._encode(got) == po._encode(expected)
    assert counts == current
    assert set(trace.counts()) == timing.NAMES
    assert not timing.NAMES.intersection(current)

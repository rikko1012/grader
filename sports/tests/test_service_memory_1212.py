"""sched-sweep-1212 (memory): the sports service's own RSS (not its children).

Live 2026-12-12: a 250-320 MB sawtooth under steady traffic, high-water records at 320-351 MB, one restart at 427.8 MB (two
/offers/moves requests on a ~320 MB base). Changes, none of which alters a response:
  * glibc arenas capped and a malloc_trim every minute whatever the RSS (service.tune_allocator / _watchdog);
  * the compare index parses one board at a time (api_compare._load / build_index);
  * the board file cache really stays inside SPORTS_BOARD_CACHE_MB (api_board._store);
  * the high-water / exit records name every bounded cache and glibc's in-use vs free-but-held heap (service._holders)."""
import json
import tracemalloc

import pytest

from sports import api_board, api_compare, service, snapshots


class FakeLibc:
    def __init__(self):
        self.calls = []

    def mallopt(self, param, value):
        self.calls.append((param, value))
        return 1


def test_allocator_arenas_are_capped(monkeypatch):
    libc = FakeLibc()
    monkeypatch.setattr(service, "ARENA_MAX", 2)
    assert service.tune_allocator(libc) == 2 and libc.calls == [(-8, 2)]          # M_ARENA_MAX
    libc = FakeLibc()
    monkeypatch.setattr(service, "ARENA_MAX", 0)
    assert service.tune_allocator(libc) is None and libc.calls == []               # 0 = glibc's default


def _run_watchdog(monkeypatch, seconds, rss=150.0):
    clock = {"t": 1_000_000.0, "sleeps": 0}
    trims = []

    class Stop(Exception):
        pass

    def sleep(s):
        clock["sleeps"] += 1
        clock["t"] += s
        if clock["t"] - 1_000_000.0 > seconds:
            raise Stop

    monkeypatch.setattr(service.time, "sleep", sleep)
    monkeypatch.setattr(service.time, "time", lambda: clock["t"])
    monkeypatch.setattr(service, "rss_mb", lambda: rss)
    monkeypatch.setattr(service, "MAX_MB", 400)              # Standard (the old rule trims above 0.8 x 400 = 320)
    monkeypatch.setattr(service.service_life, "sample", lambda mb: None)
    monkeypatch.setattr(service.service_life, "trim", lambda: trims.append(clock["t"]) or True)
    with pytest.raises(Stop):
        service._watchdog(None, every=5.0)
    return trims


def test_watchdog_trims_every_minute_below_the_old_threshold(monkeypatch):
    monkeypatch.setattr(service, "TRIM_EVERY_S", 60.0)
    trims = _run_watchdog(monkeypatch, 180)                  # 150 MB: far under TRIM_FRAC x MAX_MB (320)
    assert len(trims) == 3 and all(b - a >= 60 for a, b in zip(trims, trims[1:]))


def test_watchdog_trim_every_zero_keeps_the_old_rule(monkeypatch):
    monkeypatch.setattr(service, "TRIM_EVERY_S", 0.0)
    assert _run_watchdog(monkeypatch, 180) == []


def test_exit_detail_names_the_holders():
    d = service._exit_detail(1.0)
    assert set(d["holders"]) >= {"board_cache", "compare_index", "line_moves_cache", "archive_files_mb", "malloc",
                                 "python_blocks", "alloc", "parsed_snapshots"}
    assert isinstance(d["holders"]["python_blocks"], int)


def _board(n, tag, pad):
    return {"events": {f"e{i}": {"start_utc": "2026-12-12T23:00:00Z", "status": "scheduled"} for i in range(5)},
            "markets": [{"k": f"{tag}{i}", "e": f"e{i % 5}", "blob": pad * 200,
                         "q": [{"p": "prizepicks", "r": f"offer:prizepicks:{tag}{i}:r1:ab", "l": 20.5}],
                         "kn": []} for i in range(n)]}


@pytest.fixture
def boards(tmp_path, monkeypatch):
    root = tmp_path / "snapshots" / "nba"
    root.mkdir(parents=True)
    monkeypatch.setattr(snapshots, "snap_root", lambda base=None: tmp_path / "snapshots")
    monkeypatch.setattr(api_board, "_FILES", {})
    monkeypatch.setattr(api_board, "_PARSED", {})
    monkeypatch.setattr(api_compare, "_INDEX", {})
    b1, b2 = _board(3000, "a", "x"), _board(3000, "b", "y")
    b2["markets"][0]["q"].append(dict(b1["markets"][0]["q"][0], l=21.5))       # a key in both: the later board wins
    (root / "board.json").write_text(json.dumps(b1), encoding="utf-8")
    (root / "board_more.json").write_text(json.dumps(b2), encoding="utf-8")
    return root


def test_compare_index_same_as_both_boards_and_one_board_parsed_at_a_time(boards):
    raw = [(boards / f).read_bytes() for f in ("board.json", "board_more.json")]
    want = api_compare.build_index([json.loads(x) for x in raw])
    api_board._read(boards / "board.json")                   # warm the file cache: only the parse is measured
    api_board._read(boards / "board_more.json")
    tracemalloc.start()
    try:
        ref = api_compare.build_index([json.loads(raw[0]), json.loads(raw[1])])
        ref_peak = tracemalloc.get_traced_memory()[1]
        del ref
        tracemalloc.reset_peak()
        got = api_compare._load("nba")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert got == want and list(got) == list(want)          # same keys, order and values
    assert got[("prizepicks", "a0")]["l"] == 21.5
    assert peak < 0.8 * ref_peak, (peak, ref_peak)


def test_board_file_cache_stays_inside_its_byte_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(api_board, "_FILES", {})
    monkeypatch.setattr(api_board, "CACHE_BYTES", 1000)
    monkeypatch.setattr(api_board, "CACHE_FILES", 96)
    for i in range(6):
        p = tmp_path / f"f{i}.json"
        p.write_bytes(b"x" * 150)
        assert api_board._read(p) == b"x" * 150
    big = tmp_path / "big.json"
    big.write_bytes(b"y" * 900)
    assert api_board._read(big) == b"y" * 900               # the answer itself never changes
    total = sum(len(v[2]) for v in api_board._FILES.values())
    assert total <= 1000 and str(big) in {str(k) for k in api_board._FILES}
    huge = tmp_path / "huge.json"
    huge.write_bytes(b"z" * 5000)                           # larger than the whole budget: kept alone, as before
    assert api_board._read(huge) == b"z" * 5000 and len(api_board._FILES) == 1

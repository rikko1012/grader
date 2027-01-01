"""Synthetic PP inventories through the real NHL worker, quote reader and web adapter."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_full as full
from sports.new_sports import current_quotes, member, member_research, nhl_full, nhl_full_witness as witness, price_options
from sports.new_sports.archive import save
from tests.test_nhl_blink_1230 import C, at, periods, site
from tests.test_nhl_full_1230 import block, card, feed, worker as build
from tests.test_nhl_full_both_1231 import both


_read_memory = witness._peak_bytes


@pytest.mark.parametrize("status,expected", [
    ("VmHWM:\t118000 kB\nVmRSS:\t82314 kB\n", 82314 * 1024),
    ("VmHWM:\t72000 kB\nVmRSS:\t128000 kB\n", 128000 * 1024),
    ("VmHWM:\t71000 kB\n", None), ("VmRSS: unknown kB", None),
    ("VmRSS: 20 MB", None), ("VmRSS: 50", None), ("VmRSS: -1 kB", None),
    (None, None),
])
def test_use_current_resident_bytes_only(monkeypatch, status, expected):
    def proc(path, **kw):
        assert path == "/proc/self/status"
        if status is None:
            raise OSError("unavailable")
        return io.StringIO(status)
    monkeypatch.setattr(witness, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(witness, "open", proc, raising=False)
    assert _read_memory() == expected


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process resident memory")
def test_quote_child_excludes_parent_and_released_input():
    # Keep the service-sized allocation out of pytest. The actual scheduler
    # launches a fresh interpreter, independent of the headroom fixture below.
    parent = """
import sys
from sports import scheduler
resident = b'x' * (201 << 20)
with open('/proc/self/status') as status:
    print(next(int(line.split()[1]) for line in status if line.startswith('VmRSS:')), flush=True)
job = scheduler.spawn({'argv': [sys.executable, '-B', '-c', sys.argv[1]]})
sys.exit(job.wait(timeout=15))
"""
    child = """
import mmap
from sports.new_sports import nhl_full_witness as witness
# A large parser buffer may legitimately exist during capture. Block while
# resident, then accept only once the caller really returned it to the OS.
with mmap.mmap(-1, 116 << 20) as inputs:
    for i in range(0, len(inputs), mmap.PAGESIZE):
        inputs[i] = 1
    busy = witness._peak_bytes()
print(busy, witness._peak_bytes())
"""
    out = subprocess.check_output([sys.executable, "-B", "-c", parent, child],
                                  cwd=Path(__file__).resolve().parents[1], text=True, timeout=25)
    parent_kib, busy, after = map(int, out.split())
    assert parent_kib > 200 * 1024
    assert 0 < after < witness.PEAK_LIMIT < busy


def test_hosted_default_and_immediate_rollback(monkeypatch):
    monkeypatch.setattr(witness, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv(witness.SWITCH, raising=False)
    monkeypatch.delenv(full.SWITCH, raising=False)
    assert witness.enabled()
    monkeypatch.setenv(full.SWITCH, "0")
    assert not witness.enabled()
    monkeypatch.setenv(full.SWITCH, "1")
    monkeypatch.setenv(witness.SWITCH, "0")
    assert not witness.enabled()
    monkeypatch.delenv(witness.SWITCH)
    monkeypatch.setattr(witness, "sys", SimpleNamespace(platform="win32"))
    assert not witness.enabled()
    monkeypatch.setenv(witness.SWITCH, "1")
    assert witness.enabled()


@pytest.fixture(autouse=True)
def headroom(monkeypatch):
    # The pytest process also contains the entire web app and other suites.
    monkeypatch.setattr(witness, "_peak_bytes", lambda: 80 * 1024 * 1024)


def worker(site, **kw):
    # The source turn must actually issue its proof even on a slow test disk.
    # Only fixture generation gets a fixed history clock. All continuity
    # guards and the independent renewal deadline use their normal clocks.
    with site.mp.context() as mp:
        tick = SimpleNamespace(monotonic=lambda: 0.)
        mp.setattr(price_options, "time", tick)
        mp.setattr(member_research, "time", tick)
        original = build(site, **kw)
    assert nhl_full.PASS in original
    return original


@pytest.fixture
def gap(site):
    site.mp.setenv(witness.SWITCH, "1")
    site.mp.setattr(witness, "MIN_FULL", 1)  # Same reader and writer, single-player fixtures.
    return site


def restart():
    current_quotes._CACHE.clear()
    member._READ.clear()


def test_renewal_reasons_count_regenerations_without_changing_members(gap):
    from sports.new_sports import capture_health
    gap.mp.setattr(capture_health, "_NHL_RENEWALS", {})
    both(gap, mixed=True)
    worker(gap, seen=-91)
    feed(gap, 36)
    latest = feed(gap, 162)
    restart()
    live = gap.read(239)
    assert "nhl_renewals" not in json.dumps(live)
    assert gap.read(239) == live
    assert capture_health._NHL_RENEWALS == {"two_updates": 1, "over_rows": 1, "both_rows": 1,
                                           "issued_over": 1, "issued_both": 1}
    latest[witness.FIELD][0] = "0"*32
    member.write(gap.dir / "offers.json", latest)
    restart()
    refused = gap.read(239)
    assert full.FIELD not in block(refused) and full.BOTH_FIELD not in block(refused)
    assert capture_health._NHL_RENEWALS == {"two_updates": 1, "over_rows": 1, "both_rows": 1,
                                           "issued_over": 2, "issued_both": 2, "unverified": 1}
    def unavailable(*args):
        raise RuntimeError
    gap.mp.setattr(capture_health, "note_nhl_renewal", unavailable)
    restart()
    assert gap.read(239) == refused


def test_duplicate_reason_distinguishes_old_and_new_inventory(gap):
    worker(gap)
    old = feed(gap, 36)
    raw = (gap.dir / "offers.json").read_bytes()
    new = feed(gap, 162, witnessed=False)
    new["research_prices"][nhl_full.BEFORE] = hashlib.sha256(raw).hexdigest()
    current = deepcopy(new)
    current["research_prices"]["other"].append(deepcopy(current["research_prices"]["other"][-1]))
    assert witness.record(current, raw) == "duplicate" and witness.FIELD not in current
    assert witness.record(new, b'{"received":0,' + raw[1:]) == "previous_duplicate"
    assert new[witness.FIELD][1] is None and witness.FIELD in old


def test_two_complete_refreshes_survive_an_unobserved_middle_capture(gap):
    both(gap, mixed=True)
    original = worker(gap, seen=-91)
    middle = feed(gap, 36)
    latest = feed(gap, 162)
    assert middle[witness.FIELD][1] is None
    assert latest[witness.FIELD][1][:2] == [original[nhl_full.PASS][0][0], at(36)]
    restart()
    assert full.FIELD not in block(gap.read(180))
    got = gap.board(239)
    assert got["8000"] and got["8001"] and periods(got) == 4
    live = gap.read(239)
    assert witness.FIELD not in json.dumps(live) and nhl_full.PASS not in live
    for field in (full.FIELD, full.BOTH_FIELD):
        receipt, renewed, _ = block(live)[field]
        assert receipt == original[nhl_full.PASS][0] and renewed == at(162)
    row = card()[2]
    rec = row["rec"]
    assert row["row"]["link"]["player_id"] == "nhl:nhl:4"
    assert rec["player"]["id"] == row["offer"]["player_id"]
    assert rec["event"]["id"] == row["offer"]["event_id"]
    assert rec["history_until"] == C + 300 and rec["history"]["l10"]["n"] == 1
    assert rec["research_only"] and rec["view_only"] and not rec["slip_ok"]
    assert rec["scout"]["units"] == 0 and "point_estimate" not in rec
    assert all(rec["scout"].get(k) is None for k in ("side", "grade", "projection", "p_side"))
    assert gap.board(299.999)["8000"] and not gap.board(300)["8000"]


@pytest.mark.parametrize("window,bridge,expected", [
    (None, "1", [(.40, 1.50), (.10, .75)]),
    ("1", "1", [(.40, 1.50), (.10, .75)]),
    ("0", "1", [(.18, .50), (.10, .25)]),
    ("0", "0", []), ("1", "0", []),
])
def test_column_switch_only_changes_two_update_read_limits(gap, window, bridge, expected):
    both(gap, mixed=True)
    worker(gap, seen=-91)
    flag = "SPORTS_NHL_PP_COLUMN_WINDOW_0101"
    if window is None:
        gap.mp.delenv(flag, raising=False)
    else:
        gap.mp.setenv(flag, window)
    limits, budget = [], witness.budget

    def timed(cpu, wall):
        limits.append((cpu, wall))
        return budget(cpu, wall)

    gap.mp.setattr(witness, "budget", timed)
    feed(gap, 36)
    feed(gap, 162)
    assert limits == [(.18, 3.), (.18, 3.)]
    limits.clear()
    gap.mp.setenv(witness.SWITCH, bridge)
    restart()
    current = block(gap.read(221))
    assert limits == expected
    for field in (full.FIELD, full.BOTH_FIELD):
        assert (field in current) == (bridge == "1")


def test_opt_out_and_rollback_keep_the_ordinary_price_and_other_history(gap):
    both(gap, mixed=True)
    worker(gap)
    feed(gap, 30)
    feed(gap, 140)
    plain = deepcopy(gap.read(240))
    del block(plain)[full.BOTH_FIELD]
    gap.mp.setenv(full.BOTH_SWITCH, "0")
    assert gap.read(240) == plain
    gap.mp.setenv(full.BOTH_SWITCH, "1")
    del block(plain)[full.FIELD]
    gap.mp.setenv(witness.SWITCH, "0")
    assert gap.read(240) == plain
    assert not gap.board(240)["8000"] and periods(gap.board(240)) == 4
    gap.mp.setenv(witness.SWITCH, "1")
    assert gap.board(240)["8000"]


@pytest.mark.parametrize("movement", [
    {"change": {"revision": "b"*64}}, {"change": {"line": 1.0}}, {"change": {"team_name": "Other"}},
    {"change": {"player_id": "nhl:prizepicks:999"}}, {"change": {"event_id": "nhl:prizepicks:999"}},
    {"change": {"role": "F"}}, {"change": {"sides": {"over": {"multiplier": None}}}},
    {"change": {"start": at(3600)}}, {"other": 2.5}, {"gone": True}, {"witnessed": False},
])
def test_unseen_change_or_withdrawal_never_bridges_a_relisting(gap, movement):
    both(gap)
    worker(gap)
    feed(gap, 36, **movement)
    feed(gap, 162)
    restart()
    assert not gap.board(239)["8000"]
    assert periods(gap.board(239)) == 4


def test_unchanged_neighbour_only_even_when_order_changes(gap):
    both(gap, mixed=True)
    worker(gap)
    feed(gap, 36, other=2.5)  # A different rung on 8001, its representative is unchanged.
    gap.offers.reverse()
    feed(gap, 162)
    restart()
    got = gap.board(239)
    assert got["8000"] and not got["8001"] and periods(got) == 4


@pytest.mark.parametrize("which", ["middle", "final"])
@pytest.mark.parametrize("fault", ["marker", "parent", "count", "inventory", "rung", "duplicate", "truncated"])
def test_tampered_or_missing_capture_evidence_never_keeps_a_log(gap, which, fault):
    worker(gap)
    doc = feed(gap, 35)
    if which == "final":
        doc = feed(gap, 162)
    prices = doc["research_prices"]
    if fault == "marker":
        doc[witness.FIELD][0] = "0"*32
    if fault == "parent":
        prices[nhl_full.BEFORE] = "b"*64
    if fault == "count":
        doc["received"] += 1
    if fault == "inventory":
        doc["offers"][0]["team_name"] = "Other"
    if fault == "rung":
        prices["other"][-1][1][1][-1][1] = 7
    if fault == "duplicate":
        prices["other"].append(deepcopy(prices["other"][-1]))
    if fault == "truncated":
        del doc[witness.FIELD][1:]
    member.write(gap.dir / "offers.json", doc)
    if which == "middle":
        feed(gap, 162)
    restart()
    recovered = gap.read(239)
    assert full.FIELD not in block(recovered)
    gap.mp.setenv(witness.SWITCH, "0")
    assert gap.read(239) == recovered


@pytest.mark.parametrize("issue", ["same_id", "same_group", "primary", "pre_pass", "late_middle",
                                   "old_origin", "third", "no_middle_writer", "no_final_writer"])
def test_unqualified_intermediate_or_third_capture_stays_price_only(gap, issue):
    worker(gap, seen=-138 if issue == "old_origin" else -100)
    if issue in ("same_id", "same_group", "primary"):
        change = {"same_id": dict(player_id="nhl:prizepicks:888"), "same_group": dict(offer_id="8900"),
                  "primary": dict(offer_id="8117", player_id="nhl:prizepicks:888")}[issue]
        gap.offers.append(dict(gap.offers[-1], **change))
    if issue == "no_middle_writer":
        gap.mp.setenv(witness.SWITCH, "0")
    feed(gap, {"pre_pass": -1, "late_middle": 163}.get(issue, 35))
    if issue in ("same_id", "same_group", "primary"):
        gap.offers.pop()
    if issue == "third":
        feed(gap, 97)
    gap.mp.setenv(witness.SWITCH, "0" if issue == "no_final_writer" else "1")
    feed(gap, 162)
    gap.mp.setenv(witness.SWITCH, "1")
    restart()
    if issue == "third" and witness.gap_enabled():
        # G5 (SPORTS_NHL_GAP_HISTORY_0101): a witnessed 3rd capture inside the 300 s window
        # preserves unchanged full-game history; disabling the switch restores 2-update cap.
        assert gap.board(239)["8000"]
        gap.mp.setenv(witness.GAP_SWITCH, "0")
        restart()
        assert not gap.board(239)["8000"]
    else:
        assert not gap.board(239)["8000"]


@pytest.mark.parametrize("term", ["roster", "event", "source", "start"])
def test_original_clock_always_wins(gap, term):
    worker(gap, **{term: 220 if term == "start" else -21380})
    feed(gap, 36)
    feed(gap, 162)
    assert gap.board(219.999)["8000"]
    assert card()[2]["rec"]["history_until"] == C + 220
    assert "8000" not in (gap.board(220) or {}) or not gap.board(220)["8000"]


@pytest.mark.parametrize("bound", ["input", "packet", "rungs", "collector", "read", "renew", "wire", "member"])
def test_optional_limit_is_a_no_op_for_the_board_and_immediate_guard(gap, bound):
    worker(gap)
    if bound in ("input", "packet", "collector", "rungs"):
        attr = {"input": "MAX_INPUT", "packet": "MAX_PACKET", "collector": "WRITE_SECONDS", "rungs": "MAX_RUNGS"}[bound]
        gap.mp.setattr(witness, attr, 0)
    feed(gap, 77)
    assert gap.board(239)["8000"]  # ordinary immediate successor always wins
    feed(gap, 162)
    gap.mp.setenv(witness.SWITCH, "0")
    plain = gap.read(239)
    gap.mp.setenv(witness.SWITCH, "1")
    if bound == "read":
        gap.mp.setattr(witness, "READ_SECONDS", 0)
    if bound == "renew":
        gap.mp.setattr(witness, "RENEW_SECONDS", 0)
    if bound == "wire":
        gap.mp.setattr(wire, "MAX_WIRE", member._size(plain["research_prices"]) + 16)
    if bound == "member":
        gap.mp.setattr(member, "MAX_BYTES", member._size(plain) + 512)
    actual = gap.read(239)
    assert full.FIELD not in block(actual)
    gap.mp.setenv(witness.SWITCH, "0")
    assert gap.read(239) == actual


def _fill(site, full_count, period_count=4):
    original = site.offers[-1]
    for i in range(1, full_count):
        site.offers.append(dict(original, player=f"Skater {i}", player_id=f"nhl:prizepicks:{9000+i}",
                                offer_id=str(20000+i)))
    for i in range(4, period_count):
        site.offers.append(dict(site.offers[0], player=f"Forward {i}", player_id=f"nhl:prizepicks:{12000+i}",
                                offer_id=str(30000+i)))


def test_existing_inventory_receipts_and_byte_counts_stay_identical(site):
    _fill(site, 400, 73)
    doc = feed(site, 162, witnessed=False)
    proof = ["b"*64, at(36), "01"*60]
    header = dict(doc, offers=[], research_prices=dict(doc["research_prices"], other=[]))
    def encoded(o):
        return json.dumps(o, sort_keys=True, allow_nan=False).encode("ascii")
    chunks = [encoded(header)]
    for rows in (doc["offers"], doc["research_prices"]["other"]):
        chunks.append(str(len(rows)).encode("ascii"))
        chunks.extend(encoded(rows[i:i+64]) for i in range(0, len(rows), 64))
    assert any(len(c) > 2047 for c in chunks)
    expected = wire.digest([witness.FIELD, hashlib.sha256(b"".join(chunks)).hexdigest(), proof])
    assert witness._fingerprint(doc, proof, witness.budget(5, 10)) == (expected, len(encoded(doc)))


@pytest.mark.parametrize("delay,work,expected", [
    (.45, .07, "recorded"), (.98, .093, "recorded"), (2.99, .179, "recorded"),
    (3., .093, "time"), (1., .18, "time"), (.45, .20, "time"),
])
def test_collector_charges_its_own_cpu_and_bounds_wall_time(gap, delay, work, expected):
    feed(gap, -91)
    feed(gap, 36)
    path = gap.dir / "offers.json"
    middle = path.read_bytes()
    board = feed(gap, 162, witnessed=False)
    path.write_bytes(middle)
    audit = {}
    clocks = [0., 0.]
    gap.mp.setattr(witness, "thread_time", lambda: clocks[0])
    gap.mp.setattr(witness, "perf_counter", lambda: clocks[1])
    catalog = witness._catalog
    def delayed(*args):
        clocks[:] = [work, delay]
        return catalog(*args)
    gap.mp.setattr(witness, "_catalog", delayed)
    nhl_full.preceding(gap.dir, board, audit=audit)
    assert audit["nhl_continuity"] == expected and audit["nhl_continuity_ms"] >= 0
    assert (witness.FIELD in board) == (expected == "recorded")
    assert board["research_prices"][nhl_full.BEFORE] == hashlib.sha256(middle).hexdigest()
    assert "nhl_continuity" not in json.dumps(board)


@pytest.mark.parametrize("problem,expected", [
    ("low", "memory"), ("large", "size"), ("bad", "inventory"),
    ("allocation", "error"), ("unexpected", "error"), ("disabled", None),
])
def test_optional_record_cannot_block_the_price_or_leak_status(gap, problem, expected):
    feed(gap, -91)
    path = gap.dir / "offers.json"
    raw = path.read_bytes()
    board = feed(gap, 36, witnessed=False)
    path.write_bytes(raw)
    if problem == "low":
        gap.mp.setattr(witness, "_peak_bytes", lambda: witness.PEAK_LIMIT + 1)
    elif problem == "large":
        gap.mp.setattr(witness, "MAX_INPUT", 1)
    elif problem == "bad":
        gap.mp.setattr(witness, "MIN_FULL", 999)
    elif problem == "disabled":
        gap.mp.setenv(witness.SWITCH, "0")
    else:
        def fail(*args):
            raise MemoryError if problem == "allocation" else AssertionError
        gap.mp.setattr(witness, "_catalog" if problem == "allocation" else "record", fail)
    ordinary = deepcopy(board)
    ordinary["research_prices"][nhl_full.BEFORE] = hashlib.sha256(raw).hexdigest()
    audit = {}
    nhl_full.preceding(gap.dir, board, audit=audit)
    assert board == ordinary
    assert audit.get("nhl_continuity") == expected
    assert not audit if expected is None else set(audit) == {"nhl_continuity", "nhl_continuity_ms"}


def test_normal_threshold_and_collector_encoding_one_read_per_capture(site):
    site.mp.setenv(witness.SWITCH, "1")
    _fill(site, 400)
    worker(site, seen=-91)
    path = site.dir / "offers.json"
    opened = []
    original = Path.open
    def count(f, *a, **kw):
        if f == path and "r" in (a[0] if a else kw.get("mode", "r")):
            opened.append(f)
        return original(f, *a, **kw)
    site.mp.setattr(Path, "open", count)
    middle = feed(site, 36)
    save(path, middle)  # The collector's spaced JSON instead of the fixture's compact encoding.
    assert len(opened) == 1
    latest = feed(site, 162)
    assert len(opened) == 2
    save(path, latest)
    restart()
    assert "8000" in block(site.read(239))[full.FIELD][2]
    assert len(opened) == 3
    stamp, proof = latest[witness.FIELD]
    actual, base = witness._fingerprint(latest, proof, (float("inf"), float("inf")))
    extra = len(json.dumps({witness.FIELD: latest[witness.FIELD]}))
    assert actual == stamp and len(json.dumps(latest)) == base + extra
    assert extra <= witness.MAX_PACKET and base + extra <= witness.MAX_INPUT


@pytest.mark.parametrize("full_count,period_count,accepted", [
    (399, 4, False), (1400, 700, True), (1600, 850, True),
    (wire.MAX_GROUPS + 1, 4, False), (1400, wire.MAX_PERIOD_GROUPS + 1, False),
])
def test_bounded_writer_keeps_the_normal_parent_even_outside_the_window(site, full_count, period_count, accepted):
    site.mp.setenv(witness.SWITCH, "1")
    _fill(site, full_count, period_count)
    feed(site, -91)
    path = site.dir / "offers.json"
    raw = path.read_bytes()
    latest = feed(site, 36)
    assert latest["research_prices"][nhl_full.BEFORE] == hashlib.sha256(raw).hexdigest()
    assert (witness.FIELD in latest) is accepted


def test_corrupt_middle_neither_reopens_file_nor_suppresses_new_immediate_proof(gap):
    worker(gap)
    data = feed(gap, 36)
    path = gap.dir / "offers.json"
    data[witness.FIELD][0] = "bad"
    member.write(path, data)
    raw = path.read_bytes()
    count = []
    original = Path.open
    def once(f, *a, **kw):
        if f == path:
            count.append(f)
        return original(f, *a, **kw)
    gap.mp.setattr(Path, "open", once)
    latest = feed(gap, 162)
    assert len(count) == 1
    assert latest["research_prices"][nhl_full.BEFORE] == hashlib.sha256(raw).hexdigest()
    assert latest[witness.FIELD][1] is None
    assert not gap.board(239)["8000"]


def test_missing_worker_or_a_later_refusal_retire_the_witness(gap):
    original = worker(gap)
    feed(gap, 36)
    feed(gap, 162)
    assert gap.board(239)["8000"]
    del original[nhl_full.PASS]
    gap.worker(original)
    assert not gap.board(240)["8000"]


@pytest.mark.parametrize("prefix", [
    b'"research_prices":{},', b'"offers":[],', b'"inventory_rows":0,',
    b'"nhl_pp_continuity_v1":null,', b'"inventor\\u0079_rows":0,',
    b'"extra":{"state":1,"state":2},', None,
])
def test_conflicting_current_capture_keys_do_not_prove_continuity(gap, prefix):
    both(gap, mixed=True)
    worker(gap)
    feed(gap, 36)
    feed(gap, 162)
    path = gap.dir / "offers.json"
    raw = path.read_bytes()
    assert raw.startswith(b"{") and witness.MARKER in raw
    if prefix is None:
        nested = raw.index(b'{', raw.index(b'"research_prices"')) + 1
        altered = raw[:nested] + b'"seen":0,' + raw[nested:]
        assert json.loads(raw) == json.loads(altered)
    else:
        altered = b"{" + prefix + raw[1:]
    path.write_bytes(altered)
    restart()
    active = gap.read(239)
    got = gap.board(239)
    assert not got["8000"] and not got["8001"] and periods(got) == 4
    gap.mp.setenv(witness.SWITCH, "0")
    restart()
    assert active == gap.read(239)


def test_reader_refuses_a_changed_bitmap_even_with_valid_current_prices(gap):
    both(gap, mixed=True)
    worker(gap)
    feed(gap, 36, other=2.5)
    latest = feed(gap, 162)
    latest[witness.FIELD][1][2] = "30"  # mark the changed 8001 too
    member.write(gap.dir / "offers.json", latest)
    got = gap.board(239)
    assert not got["8000"] and not got["8001"] and periods(got) == 4


@pytest.mark.parametrize("extra", [-1, 0, 1])
def test_old_four_mib_read_bound_is_unchanged(gap, extra):
    reads = []
    class Stream(io.BytesIO):
        def read(self, count):
            reads.append(count)
            return super().read(count)
    limit = 4 * 1024 * 1024
    old = b"x" * (limit + extra)
    gap.mp.setattr(Path, "open", lambda *a: Stream(old))
    parsed = {"research_prices": {nhl_full.BEFORE: "forged"}, witness.FIELD: ["injected", None]}
    nhl_full.preceding(gap.dir, parsed)
    assert reads == [limit + 1] and witness.FIELD not in parsed
    assert parsed["research_prices"].get(nhl_full.BEFORE) == (
        hashlib.sha256(old).hexdigest() if extra <= 0 else None)


def test_invalidated_price_or_earlier_lock_cannot_get_renewed(gap):
    from tests.test_nhl_blink_1230 import lock_at
    original = worker(gap)
    lock_at(block(original), "first_period", 240)
    gap.worker(original)
    feed(gap, 36)
    feed(gap, 162)
    assert not gap.board(239)["8000"] and card()[2]["row"]["source_lock"] == at(240)
    assert "8000" not in (gap.board(240) or {})


def test_mixed_type_offer_id_collision_blocks_the_capture(gap):
    worker(gap)
    # The offer ID as an integer would collide under the public string row ID.
    gap.offers.append(dict(gap.offers[-1], offer_id=8000, player_id="nhl:prizepicks:9090"))
    feed(gap, 36)
    gap.offers.pop()
    feed(gap, 162)
    assert not gap.board(239)["8000"]


@pytest.mark.parametrize("peak,ok", [(110 * 1024 * 1024, True), (110 * 1024 * 1024 + 1, False),
                                      (0, False), (None, False), (True, False)])
def test_over_budget_or_unknown_headroom_keeps_the_original_predecessor(gap, peak, ok):
    worker(gap)
    gap.mp.setattr(witness, "_peak_bytes", lambda: peak)
    middle = feed(gap, 76)
    assert (witness.FIELD in middle) is ok
    assert gap.board(239)["8000"]
    feed(gap, 162)
    assert gap.board(239)["8000"] is ok


@pytest.mark.parametrize("fault", ["mask_bool", "mask_float", "line_bool", "line_float",
                                   "rung_mask_bool", "rung_line_float", "rung_mask_float", "bad_seal"])
def test_malformed_middle_before_the_writer_runs_never_proves_a_price(gap, fault):
    from tests import test_nhl_full_1230 as fixtures
    gap.offers[-1]["line"] = 1
    worker(gap)
    normal = fixtures.item
    def captured(o):
        row = normal(o)
        if o["offer_id"] != "8000":
            return row
        compact, prices, _ = row
        if fault.startswith("mask_"):
            compact[-1] = True if fault == "mask_bool" else 1.0
        elif fault.startswith("line_"):
            line = True if fault == "line_bool" else 1.0
            compact[wire.OFFER.index("line")] = line
            prices[0] = wire.seal(dict(o, line=line), prices[1])
        elif fault.startswith("rung_"):
            prices[1][0][1 if fault == "rung_line_float" else 2] = True if fault == "rung_mask_bool" else 1.0
            prices[0] = wire.seal(o, prices[1])
        else:
            prices[0] = "0"*32
        return row
    with gap.mp.context() as m:
        m.setattr(fixtures, "item", captured)
        feed(gap, 36)
    feed(gap, 162)
    restart()
    got = gap.board(239)
    assert not got["8000"] and periods(got) == 4


def test_nhl_members_share_one_complete_renewal_while_a_second_reader_waits(gap):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    both(gap, mixed=True)
    worker(gap, seen=-91)
    feed(gap, 36)
    feed(gap, 162)
    restart()
    entered, waiting, release = (threading.Event() for _ in range(3))
    lock = current_quotes._LOCKS["nhl"]
    actual, attempts = nhl_full.renew, []

    class Contended:
        def __enter__(self):
            if lock.locked():
                waiting.set()
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    def pause(*a, **kw):
        entered.set()
        assert release.wait(10)
        attempts.append(actual(*a, **kw))
        return attempts[-1]

    gap.mp.setitem(current_quotes._LOCKS, "nhl", Contended())
    gap.mp.setattr(nhl_full, "renew", pause)
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(gap.read, 221)
            assert entered.wait(10)
            second = pool.submit(gap.read, 221)
            assert waiting.wait(10) and not second.done()
            assert "nhl" not in current_quotes._CACHE
        finally:
            release.set()
        a, b = first.result(10), second.result(10)
    assert a is b and attempts == ["two_updates"]
    assert full.FIELD in block(a) and full.BOTH_FIELD in block(a)


def test_slow_reader_waits_a_second_after_cut_and_rechecks_time_under_lock(gap):
    from datetime import datetime, timedelta
    from tests.test_nhl_blink_1230 import ENV, NOW
    both(gap, mixed=True)
    worker(gap, seen=-91)
    feed(gap, 36)
    feed(gap, 162)
    restart()
    second = [221.]
    attempts, real = [], nhl_full.renew

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return NOW + timedelta(seconds=second[0])

    def slow(*a, **kw):
        attempts.append(a[3])
        if len(attempts) == 1:
            second[0] += 1.51
            kw["through"]["renew_cut"] = True
            return "budget"
        return real(*a, **kw)

    def current():
        return current_quotes.current(gap.path, "nhl", ENV)

    gap.mp.setattr(current_quotes, "datetime", Clock)
    gap.mp.setattr(nhl_full, "renew", slow)
    first = current()
    assert full.FIELD not in block(first)
    second[0] = 223.50
    assert current() is first and attempts == [C+221]

    class Waiting:
        def __enter__(self):
            second[0] = 224.

        def __exit__(self, *exc):
            pass

    gap.mp.setitem(current_quotes._LOCKS, "nhl", Waiting())
    restored = current()
    assert attempts == [C+221, C+224] and full.FIELD in block(restored)
    assert full.FIELD not in block(first)


def test_hockey_validation_rechecks_lock_and_price_expiry_after_renewal(gap):
    from datetime import datetime, timedelta
    from tests.test_nhl_blink_1230 import NOW
    rid = "n-" + "a"*24
    now = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now[0]

    def read(root, sport, env, when):
        assert when is None
        now[0] = NOW + timedelta(seconds=2)
        return {"rows": [dict(row_id=rid, offer=dict(sport="nhl", start=at(1), line=2.5, sides=["over"]),
                              quote=dict(observed_at=at(0), expires_at=at(1)))]}

    gap.mp.setattr(member, "member_on", lambda *a: True)
    gap.mp.setattr(member, "datetime", Clock)
    gap.mp.setattr(current_quotes, "current", read)
    status, response = member.validate(gap.path, "nhl", dict(id=rid, side="over", line=2.5))
    assert status == 200 and not response["ok"]
    assert {"started", "expired"} <= set(response["problems"])


@pytest.mark.parametrize("cut", ["read", "thread_time", "perf_counter"])
def test_interrupted_renewal_publishes_neither_packet_then_retries_once(gap, cut):
    both(gap, mixed=True)
    original = worker(gap, seen=-91)
    feed(gap, 36)
    feed(gap, 162)
    restart()
    with gap.mp.context() as mp:
        mp.setenv(witness.SWITCH, "0")
        plain = gap.read(221)

    attempts, sealed = [], []
    renew, seal = nhl_full.renew, full.seal

    def tracked(*args, through, **kwargs):
        renew(*args, through=through, **kwargs)
        if through is not None:
            attempts.append(through.get("renew_cut"))

    gap.mp.setattr(nhl_full, "renew", tracked)
    with gap.mp.context() as mp:
        if cut == "read":
            mp.setattr(witness, "READ_SECONDS", 0)
        else:
            # Only the last v2 row crosses the deadline. v1 has already
            # finished, so a per-field commit would leak its complete log.
            limit = witness.RENEW_SECONDS if cut == "thread_time" else witness.RENEW_WALL_SECONDS
            mp.setattr(witness, cut, lambda: limit if True in sealed else 0.)

            def last_row(*args, both=False):
                sealed.append(both)
                return seal(*args, both=both)

            mp.setattr(full, "seal", last_row)
        first = gap.read(221)
    assert attempts == [True] and sealed == ([] if cut == "read" else [False, True])
    assert first == plain
    assert gap.read(221.999) is first and attempts == [True]
    got = gap.board(222)
    assert attempts == [True, None] and got["8000"] and got["8001"] and periods(got) == 4
    restored = gap.read(239)
    assert attempts == [True, None] and first == plain
    for field in (full.FIELD, full.BOTH_FIELD):
        assert block(restored)[field][:2] == [original[nhl_full.PASS][0], at(162)]
    assert gap.board(299.999)["8000"] and not gap.board(300)["8000"]


@pytest.mark.parametrize("reset", ["stamp", "prior"])
def test_second_renewal_cut_stays_price_only_until_input_changes(gap, reset):
    both(gap, mixed=True)
    original = worker(gap, seen=-91)
    feed(gap, 36)
    feed(gap, 162)
    restart()
    attempts = []
    read = witness.read

    def counted(*args):
        attempts.append(1)
        return read(*args)

    gap.mp.setattr(witness, "read", counted)
    with gap.mp.context() as mp:
        mp.setattr(witness, "READ_SECONDS", 0)
        first = gap.read(221)
        assert gap.read(221.999) is first and len(attempts) == 1
        second = gap.read(222)
        assert len(attempts) == 2
    for t in (223, 241, 269):
        assert gap.read(t) is second
        assert full.FIELD not in block(second) and full.BOTH_FIELD not in block(second)
    assert len(attempts) == 2
    if reset == "stamp":
        gap.underdog(270)  # Different feed stamp. Same exact A, B and C remain required.
    else:
        gap.worker(original)  # Atomic worker replacement, no clock extension.
    got = gap.board(270)
    assert len(attempts) == 3 and got["8000"] and got["8001"]
    assert not gap.board(300)["8000"]


@pytest.mark.parametrize("gap_flag", ["0", "1"])
def test_new_capture_before_renewal_retry_cannot_inherit_the_cut_proof(gap, gap_flag):
    # G5 (SPORTS_NHL_GAP_HISTORY_0101): bounded multi-hop chain allows up to MAX_CHAIN witnessed
    # intermediate captures inside 300s (fixing >3 min restart loss); once the chain limit is
    # exceeded (3rd capture when OFF, past MAX_CHAIN when ON), the old cut retry MUST be discarded.
    gap.mp.setenv(witness.GAP_SWITCH, gap_flag)
    worker(gap, seen=-40)
    if gap_flag == "1":
        for step in range(witness.MAX_CHAIN + 2):
            feed(gap, 20 + step * 20)
    else:
        feed(gap, 36)
        feed(gap, 162)
    restart()
    with gap.mp.context() as mp:
        mp.setattr(witness, "READ_SECONDS", 0)
        first = gap.read(221)
    # The fresh price now has one too many captures between it and the
    # worker. Discard the old retry even though the ladder never changed.
    feed(gap, 221.5)
    later = gap.read(221.5)
    assert later is not first and block(later)["seen"] == at(221.5)
    assert full.FIELD not in block(later) and not gap.board(222)["8000"]
    assert gap.read(240) is later

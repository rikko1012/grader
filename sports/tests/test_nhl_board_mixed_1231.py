"""Existing full and first-period skater histories across unequal page occupancy."""
import json
from time import monotonic
from types import SimpleNamespace

import pytest

from sports.new_sports import member, member_research, nhl_board_facts as facts, nhl_refresh, store
from sports.tests.test_nhl_board_facts_1229 import run, seal, source
from sports.tests.test_nhl_pending_form_1226 import NOW, at


def prime(source, monkeypatch, direct_split=True):
    # Advance the worker clock explicitly so local filesystem scheduling
    # cannot consume the independent 150 ms planning allowance in these tests.
    clock = SimpleNamespace(wall=monotonic())
    timer = SimpleNamespace(monotonic=lambda: clock.wall)
    for module in (facts.pages, facts, member_research):
        monkeypatch.setattr(module, "time", timer)
    # A full source-window file cannot store another roster. The two
    # compressed board files have independent sizes and eviction points.
    monkeypatch.setattr(facts.pages.nhl_sources.Window, "flush", lambda self: None)
    monkeypatch.setenv(facts.MIXED, "1")
    monkeypatch.setenv("SPORTS_NHL_BOARD_PRIMARY_1229", "1")
    original = facts.pages.Pages.keep

    def keep(page, pid, rows, stop):
        if (page.path.parent.name == "splits") == direct_split and len(page.slots) >= 8:
            return "full"
        return original(page, pid, rows, stop)

    monkeypatch.setattr(facts.pages.Pages, "keep", keep)
    run(source, 0, handoff={})
    return clock


def test_stalled_first_read_no_longer_loses_proven_period_or_full_games(source, monkeypatch):
    clock = prime(source, monkeypatch)
    run(source, 60, publish=True, handoff={})
    original = facts.pages.Slate.read
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "0")
    direct, _, _ = run(source, 220, handoff={})
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "1")

    def stall(reader, path, pid):
        clock.wall += 25
        return original(reader, path, pid)

    monkeypatch.setattr(facts.pages.Slate, "read", stall)
    monkeypatch.setenv(facts.MIXED, "0")
    clock.wall = monotonic()
    baseline, before, _ = run(source, 220, handoff={})
    monkeypatch.setenv(facts.MIXED, "1")
    clock.wall = monotonic()
    recovered, after, _ = run(source, 220, handoff={})
    assert (before["nhl_board_fact_hits"], after["nhl_board_fact_hits"]) == (80, 400)
    assert (before["history_time_deferred"], after["history_time_deferred"]) == (399, 79)
    for old, new, fresh in zip(baseline, recovered, direct):
        assert old["offer"] == new["offer"] == fresh["offer"]
        if "research_log" in old:
            assert old == new
        if "research_log" in new:
            assert new["research_log"] == fresh["research_log"]
    assert sum(r["offer"]["scope"] == "first_period" and "research_log" in r for r in recovered) == 80


@pytest.mark.parametrize("direct_split", [True, False])
def test_complementary_reads_are_identical_and_retain_the_first_clock(source, monkeypatch, direct_split):
    root, _ = source
    prime(source, monkeypatch, direct_split)
    _, cold, p = run(source, 60, publish=True, handoff={})
    assert sorted([cold["nhl_board_boxes_hit"], cold["nhl_board_splits_hit"]]) == [8, 40]
    assert cold["nhl_board_fact_candidates"] == 400
    assert len(p.board.mixed) == 320
    assert (root / facts.NAME).stat().st_size <= facts.LIMIT

    monkeypatch.setenv(facts.MIXED, "0")
    baseline, old, _ = run(source, 205, handoff={})
    monkeypatch.setenv(facts.MIXED, "1")
    replay, new, proofs = run(source, 205, publish=True, handoff={})
    assert baseline == replay
    assert (old["nhl_board_fact_hits"], new["nhl_board_fact_hits"]) == (80, 400)
    assert (old["nhl_detail_reads"], new["nhl_detail_reads"]) == (32, 0)
    assert old["nhl_box_reads"] == new["nhl_box_reads"] == 40
    scopes = {r["offer"]["scope"] for r in replay if r.get("row_id") in proofs.board.used}
    assert scopes == {"first_period", "full_game"}
    assert set(p.board.mixed) <= proofs.board.used.keys()
    _, records = json.loads((root / nhl_refresh.NAME).read_bytes()[32:])
    assert all(records[rid][2] == NOW.timestamp() + facts.pages.LIFE for rid in p.board.mixed)
    # A hit did not create another lifetime or certify another publication.
    _, last, _ = run(source, 250, handoff={})
    assert not last["nhl_board_fact_hits"]


@pytest.mark.parametrize("change", ["box", "split", "age", "withdrawal"])
def test_either_changed_pin_or_original_expiry_falls_back(source, monkeypatch, change):
    root, _ = source
    prime(source, monkeypatch)
    _, _, p = run(source, 60, publish=True, handoff={})
    assert p.board.mixed
    age = 160
    if change == "age":
        age = facts.pages.LIFE - facts.WINDOW
    elif change == "withdrawal":
        member.write(root / member.SNAPSHOT_NAME, {"rows": []})
    else:
        path = root if change == "box" else root / "splits"
        store.coverage(path / "history.db", "unrelated", at(80), 1)
    rows, stats, _ = run(source, age, handoff={})
    assert not stats["nhl_board_fact_hits"]
    assert sum("research_log" in r for r in rows) == 480


def test_neither_a_hint_nor_conflicting_live_mark_proves_a_mixed_pair(source, monkeypatch):
    _, raw = source
    prime(source, monkeypatch)
    pids = [raw[i]["link"]["player_id"] for i in range(30, 42, 3)]
    original = facts.pages.Slate.read

    def read(slate, path, pid):
        rows = original(slate, path, pid)
        page = slate.files[path]
        if path.parent.name == "splits":
            if pid == pids[0]:
                page.direct.pop(pid)
            if pid == pids[1]:
                slate.history.nhl_board_marks[path].pop(pid)
        else:
            if pid == pids[2]:
                page.validated.discard(pid)
            if pid == pids[3]:
                page.source.marks[pid] = [100, 100, at(-1)]
        return rows

    monkeypatch.setattr(facts.pages.Slate, "read", read)
    rows, stats, p = run(source, 60, publish=True, handoff={})
    assert len(p.board.mixed) == 280, str(stats)
    assert all(r["link"]["player_id"] not in pids for r in rows[:480] if r["row_id"] in p.board.mixed)


def test_mutated_target_cannot_use_a_valid_mixed_pair(source, monkeypatch):
    prime(source, monkeypatch)
    _, _, p = run(source, 60, publish=True, handoff={})
    excluded = set()

    def mutate(rows, pending):
        rows[30]["offer"]["role"] = "C"
        rows[33]["offer"]["line"] = 1.5
        for i in (30, 33):
            seal(rows[i]["offer"])
        rows[36]["quote"]["fresh"] = False
        rows[39]["offer"]["revision"] = "e" * 64
        rows[42]["link"]["event_id"] = "nhl:nhl:404"
        rows[45]["source_lock"] = rows[45]["offer"]["start"]
        pending.wait[rows[48]["link"]["player_id"]] = []
        pending.game_proofs.links["player_id", rows[51]["offer"]["player_id"]] = None
        excluded.update(rows[i]["row_id"] for i in range(30, 54, 3))

    rows, _, proof = run(source, 120, handoff={}, mutate=mutate)
    assert excluded <= set(p.board.mixed)
    assert not excluded.intersection(proof.board.used)
    assert set(p.board.mixed).intersection(proof.board.used)
    assert "research_log" not in rows[42]


@pytest.mark.parametrize("limited", ["rows", "bytes"])
def test_mixed_entries_do_not_displace_existing_proofs(source, monkeypatch, limited):
    root, _ = source
    prime(source, monkeypatch)
    if limited == "rows":
        monkeypatch.setattr(facts, "COUNT", 100)
    else:
        monkeypatch.setattr(facts, "LIMIT", 35000)
    _, _, p = run(source, 60, publish=True, handoff={})
    packed = facts.Board(root, at(120), p.board_source).saved
    assert len(packed) <= facts.COUNT and (root / facts.NAME).stat().st_size <= facts.LIMIT
    assert 0 < len(p.board.mixed) < 320
    assert len(packed.keys() - set(p.board.mixed)) == 80
    _, metrics, proof = run(source, 120, handoff={})
    assert metrics["nhl_board_fact_hits"] == len(packed)
    assert list(proof.board.used)[:80] == [rid for rid in proof.board.used if rid not in p.board.mixed]

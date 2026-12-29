"""Terminal primary NHL reads are proofs only after an actual read and publication."""
import json
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member, member_research as research, nhl_board_facts as facts, nhl_refresh, store
from sports.tests.test_nhl_board_facts_1229 import run, source
from sports.tests.test_nhl_pending_form_1226 import NOW, at


SWITCH = "SPORTS_NHL_BOARD_PRIMARY_1229"


@pytest.fixture
def pressure(source, monkeypatch):
    # Allow the first skater to enter both page files. The other 39 have
    # complete primary reads on the same two pins but no compressed slots.
    monkeypatch.setattr(facts.pages, "MAX_PLAYERS", 1)
    monkeypatch.setenv(SWITCH, "1")
    return source


def primaries(root, proofs):
    entries = facts.Board(root, at(60), proofs.board_source).saved
    return {k for k, v in entries.items() if v.startswith(b"P")}


def test_terminal_primary_is_exact_once_with_no_new_reads_or_renewal(pressure, monkeypatch):
    root, _ = pressure
    first, stats, p = run(pressure, 0, publish=True, handoff={})
    assert stats["nhl_board_boxes_saved"] == stats["nhl_board_splits_saved"] == 1
    assert stats["nhl_board_fact_candidates"] == 400
    direct = primaries(root, p)
    assert len(direct) == 390
    assert (root / facts.NAME).stat().st_size <= facts.LIMIT
    assert sum("research_log" in row for row in first) == 480
    monkeypatch.setenv(SWITCH, "0")
    ordinary, old, _ = run(pressure, 205, handoff={})
    assert old["nhl_board_fact_hits"] == 10
    monkeypatch.setenv(SWITCH, "1")
    warm, stats, p = run(pressure, 205, publish=True, handoff={})
    assert warm == ordinary and warm[3]["quote"] != first[3]["quote"]
    assert stats["nhl_board_fact_hits"] == len(p.board.used) == 400
    assert stats["nhl_detail_reads"] == 0 < old["nhl_detail_reads"]
    assert direct.issubset(p.board.used) and not p.board.out
    _, records = json.loads((root / nhl_refresh.NAME).read_bytes()[32:])
    assert all(records[rid][2] == NOW.timestamp() + facts.pages.LIFE for rid in direct)
    last, metrics, _ = run(pressure, 300, handoff={})
    assert not metrics["nhl_board_fact_hits"]
    assert last[3]["research_log"] == warm[3]["research_log"]


@pytest.mark.parametrize("disable", [SWITCH, "SPORTS_NHL_BOARD_MARKS_1229", "handoff"])
def test_regular_frames_only_without_verified_primary(pressure, monkeypatch, disable):
    root, _ = pressure
    monkeypatch.setenv(disable, "0")
    first, stats, p = run(pressure, 0, publish=True, handoff=None if disable == "handoff" else {})
    assert not primaries(root, p)
    assert stats["nhl_board_fact_candidates"] == 10
    assert sum("research_log" in row for row in first) == 480


@pytest.mark.parametrize("invalidate", ["box", "split", "withdraw", "receipt", "expired"])
def test_changed_physical_evidence_or_generation_falls_back(pressure, invalidate):
    root, raw = pressure
    first, _, p = run(pressure, 0, publish=True, handoff={})
    direct = primaries(root, p)
    assert first[3]["row_id"] in direct
    age = 100
    if invalidate == "box":
        store.coverage(root / "history.db", "unrelated", at(2), 1)
    elif invalidate == "split":
        path = root / "splits" / "history.db"
        game, = store.history(path, "nhl", raw[3]["link"]["player_id"], 40, as_of=at(2))
        game.pop("_revision")
        game.update(observed_at=at(10), known_at=at(10))
        game["stats"]["full_game:first_goal_scorer"] = 1
        store.append(path, [game])
    elif invalidate == "withdraw":
        member.write(root / member.SNAPSHOT_NAME, {"rows": []})
    elif invalidate == "receipt":
        facts._publish(root / nhl_refresh.NAME, b"[]")
    else:
        age = facts.pages.LIFE - facts.WINDOW
    next_rows, stats, _ = run(pressure, age, handoff={})
    assert not stats["nhl_board_fact_hits"]
    assert next_rows[3]["research_log"]["games"][0][3] == int(invalidate == "split")


def test_direct_capture_still_requires_every_read_and_consistent_marks(pressure, monkeypatch):
    root, raw = pressure
    ids = [raw[i]["link"]["player_id"] for i in range(3, 21, 3)]
    real = facts.pages.Slate.read

    def read(slate, path, pid):
        rows = real(slate, path, pid)
        if path.parent.name == "splits" and pid in ids:
            page = slate.files[path]
            if pid == ids[0]:
                page.direct.pop(pid)  # a prime alone cannot certify a use
            elif pid == ids[1]:
                slate.history.nhl_board_marks[path].pop(pid)
            elif pid == ids[2]:
                page.source.marks[pid] = [2, 2, at(-2)]  # conflicting proof
            elif pid == ids[3]:
                slate.history.nhl_board_marks[path][pid][2] = at(1)
            elif pid == ids[4]:
                page.direct[pid] = 2  # fewer raw revisions than delivered games
            else:
                original = slate.history.nhl_fact_source
                def moved(db, when, **kw):
                    pin = original(db, when, **kw)
                    if db == path and pin:
                        pin[1][pid] = at(-10)
                    return pin
                slate.history.nhl_fact_source = moved
        return rows

    monkeypatch.setattr(facts.pages.Slate, "read", read)
    rows, _, p = run(pressure, 0, publish=True, handoff={})
    assert all(rows[i]["research_log"] for i in range(3, 21, 3))
    saved = primaries(root, p)
    assert len(saved) == 390 - len(ids) * 10
    assert not {r["row_id"] for r in rows if r.get("link", {}).get("player_id") in ids} & saved


def test_same_pins_do_not_override_live_offer_identity_or_pending_turn(pressure):
    root, _ = pressure
    _, _, p = run(pressure, 0, publish=True, handoff={})
    changed = set()

    def mutate(rows, pending):
        rows[3]["offer"]["line"] = 1.5
        rows[6]["offer"]["role"] = "C"
        rows[9]["offer"]["revision"] = "e" * 64
        rows[12]["quote"]["missing_reason"] = "refresh_pending"
        rows[15]["quote"]["fresh"] = False
        rows[18]["source_lock"] = rows[18]["offer"]["start"]
        rows[21]["link"]["event_id"] = "nhl:nhl:456"
        pending.wait[rows[24]["link"]["player_id"]] = []
        pending.game_proofs.links["player_id", rows[27]["offer"]["player_id"]] = None
        changed.update(rows[i]["row_id"] for i in range(3, 30, 3))

    direct = primaries(root, p)
    current, stats, proof = run(pressure, 80, handoff={}, mutate=mutate)
    assert changed.issubset(direct) and not changed.intersection(proof.board.used)
    assert 10 < stats["nhl_board_fact_hits"] < 400
    assert "research_log" not in current[21]


def test_page_reserve_still_protects_the_loaded_tail_and_only_direct_reads_can_survive(source, monkeypatch):
    root, _ = source
    monkeypatch.setenv(SWITCH, "1")
    read = facts.pages.Slate.read

    def reserve(slate, path, pid):
        rows = read(slate, path, pid)
        if len(slate.files) == 2 and all(p.slots for p in slate.files.values()):
            # The worker still owes time to an unvisited loaded player.
            slate.files[path].pending.add("nhl:nhl:800")
            slate.left = min(slate.left, facts.pages.CHECK_SECONDS / 2)
        return rows

    monkeypatch.setattr(facts.pages.Slate, "read", reserve)
    _, m, p = run(source, 0, publish=True, handoff={})
    assert m["nhl_board_boxes_saved"] == m["nhl_board_splits_saved"] == 1
    assert len(primaries(root, p)) == 390
    assert m["nhl_board_check_ms"] <= 1250

    clock = SimpleNamespace(wall=time.monotonic())
    monkeypatch.setattr(research, "time", SimpleNamespace(monotonic=lambda: clock.wall))

    def stall(slate, path, pid):
        clock.wall += 25
        return read(slate, path, pid)

    monkeypatch.setattr(facts.pages.Slate, "read", stall)
    monkeypatch.setenv(SWITCH, "0")
    _, before, _ = run(source, 205, handoff={})
    monkeypatch.setenv(SWITCH, "1")
    clock.wall = time.monotonic()
    rows, after, _ = run(source, 205, handoff={})
    assert (before["nhl_board_fact_hits"], after["nhl_board_fact_hits"]) == (10, 400)
    assert after["nhl_wall_deferred"] == after["history_time_deferred"] == 79
    assert sum("research_log" in row for row in rows) == 401


def test_failed_page_verification_is_not_a_capacity_miss(source, monkeypatch):
    root, _ = source
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setattr(facts.pages.Pages, "_mark", lambda *args, **kwargs: None)
    first, stats, _ = run(source, 0, publish=True, handoff={})
    assert not stats["nhl_board_fact_candidates"] and not (root / facts.NAME).exists()
    assert sum("research_log" in r for r in first) == 480


def test_no_lookups_reopen_source_or_accept_mismatched_marks(pressure, monkeypatch):
    root, _ = pressure
    _, _, p = run(pressure, 0, publish=True, handoff={})
    direct = primaries(root, p)
    original = facts.Board.lookup
    statements, checked = [], []

    def lookup(board, row, proof, players, events, proofs, slate, paths):
        if row["row_id"] not in direct:
            return original(board, row, proof, players, events, proofs, slate, paths)
        page, other = [slate.files[path] for path in paths]
        for view in (page, other):
            view.source.con.set_trace_callback(statements.append)
        try:
            def get():
                return original(board, row, proof, players, events, proofs, slate, paths)
            if not checked:
                assert get()
                with monkeypatch.context() as patch:
                    patch.setattr(other.source, "alive", lambda: False)
                    assert get() is None
                with monkeypatch.context() as patch:
                    patch.setattr(other, "origin", [*other.origin[:-1], 99])
                    assert get() is None
                with monkeypatch.context() as patch:
                    patch.setitem(page.source.marks, proof["player_id"], [99, 999, at(-5)])
                    assert get() is None
                checked.append(True)
            return get()
        finally:
            for view in (page, other):
                view.source.con.set_trace_callback(None)

    monkeypatch.setattr(facts.Board, "lookup", lookup)
    _, m, _ = run(pressure, 90, handoff={})
    assert checked and not statements and m["nhl_board_fact_hits"] == 400

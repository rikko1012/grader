"""Dec 30 UD board. All 74 period-only skaters can be primed but treated as cold."""
from contextlib import contextmanager
from types import SimpleNamespace
from time import monotonic

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member, member_research as mr, nhl_board_pages as pages, store
from sports.tests.test_nhl_middle_pages_1230 import board, build, NOW, seal  # noqa: F401


SWITCH = "SPORTS_NHL_UD_PRIMED_1230"
LATE = "SPORTS_NHL_UD_LATE_1230"


@pytest.fixture
def stalled(board, monkeypatch):
    return _stalled(board, monkeypatch)


def _stalled(board, monkeypatch, *, middle=False, short=False):
    root, raw, players = board
    added = []
    for row in raw[:285]:
        o = row["offer"]
        if o["stat"] != "plus_minus" or len(added) == 93:
            continue
        goal = dict(o, offer_id="goal-"+o["offer_id"], stat="goals", label="Goals", line=.5)
        seal(goal)
        added.append(dict(member._bare_row("nhl", wire.rid(goal), goal, NOW), link=row["link"]))
    if short:
        # Dec 31 at 02:03 UTC. 779 standard rows, 408 history turns, 115 first periods.
        rows = raw[:285]+added[:56]+raw[285:352]+raw[375:746]
        assert len(rows) == 779 and sum(r["offer"].get("scope") == "first_period" for r in rows[:408]) == 115
    elif middle:
        # Dec 31: 832 standard offers, 420 research rows, 126 first periods.
        rows = raw[:285]+added[:57]+raw[285:363]+raw[375:787]
        assert len(rows) == 832 and all("link" not in r for r in rows[342:420])
    else:
        rows = raw[:285]+added+raw[285:359]+raw[375:]
        rows.extend(dict(r, offer=dict(r["offer"], offer_id="more-"+r["offer"]["offer_id"])) for r in raw[375:449])
        assert len(rows) == 1024 and all("link" not in r for r in rows[378:452])
    active = root, rows, players
    n, reference, _ = build(active, 60)
    assert n == (408 if short else 420 if middle else 452)
    saved = {p: p.read_bytes() for p in (root/pages.NAME, root/"splits"/pages.NAME)}
    source, prime, plan = store.history_batch, pages.Slate.prime, pages.Pages.plan

    def replay(enabled=True, *, split_miss=(), stall_at=None, late=True, first_seek=1.05):
        block = players[:18] if stall_at is None else players[stall_at:stall_at+(4 if short else 24)]
        cold = {p["id"] for p in block}
        for name, data in saved.items():
            name.write_bytes(data)
        elapsed, reads, started = [0.], [], monotonic()
        planned = set()

        @contextmanager
        def delayed(**options):
            with source(**options) as original:
                def read(path, sport, pid, limit, *, as_of):
                    reads.append((path.parent.name, pid))
                    if pid in cold:
                        elapsed[0] += first_seek if len(reads) == 1 else 1.05
                    return original(path, sport, pid, limit, as_of=as_of)
                read.__dict__ = original.__dict__
                read.prime_nhl = lambda *args: None  # interrupted cold batch
                yield read

        def slow(self, path, roster, end):
            prime(self, path, roster, end)
            elapsed[0] += 1.85 if stall_at is None else .5

        def partial(self, roster, stop):
            planned.add(self.path)
            for pid in cold:
                self.slots.pop(pid, None)
            if self.path.parent.name == "splits":
                for pid in split_miss:
                    self.slots.pop(pid, None)
            plan(self, roster, stop)

        with monkeypatch.context() as mp:
            mp.setattr(store, "history_batch", delayed)
            mp.setattr(mr, "time", SimpleNamespace(monotonic=lambda: started+elapsed[0]))
            # Both planners must see the simulated delay. Real disk latency
            # can otherwise bypass partial() and leave the cold pages warm.
            mp.setattr(pages, "time", mr.time)
            mp.setattr(pages.Slate, "prime", slow)
            mp.setattr(pages.Pages, "plan", partial)
            mp.setenv(SWITCH, str(int(enabled)))
            mp.setenv(LATE, str(int(late)))
            n, current, metrics = build(active, 60)
        assert planned == {root / "history.db", root / "splits" / "history.db"}
        assert metrics["nhl_wall_deferred"]
        if stall_at is None:
            assert metrics["nhl_primed_reordered"] > 0
        return n, current, metrics, reads, elapsed[0]

    return replay, reference, players


def test_one_seek_crosses_normal_cutoff_during_the_same_productive_wait(board, monkeypatch):
    run, reference, _ = _stalled(board, monkeypatch, middle=True)
    switch = "SPORTS_NHL_UD_WAIT_1231"
    for player, delay, recover in ((72, 10.5, True), (72, 16.1, False), (44, 10.5, False)):
        monkeypatch.setenv(switch, "0")
        before, old, _, calls, wall = run(stall_at=player, first_seek=delay)
        monkeypatch.setenv(switch, "1")
        after, current, stats, reads, elapsed = run(stall_at=player, first_seek=delay)
        assert reads == calls and elapsed == wall
        assert stats["nhl_wait_limit_ms"] == 17_000 and "nhl_finish_limit_ms" not in stats
        if recover:
            assert after >= before + 78 and stats["nhl_primed_reordered"] > 0
            assert current[342:420] == reference[342:420]
            assert all(a == b or "research_log" not in a and b == c
                       for a, b, c in zip(old, current, reference, strict=True))
        else:
            assert current == old and "nhl_primed_reordered" not in stats


def test_period_hint_keeps_ready_full_groups_and_the_rotating_disk_turn(stalled):
    run, reference, _ = stalled
    before, old, prior, reads, wall = run(False)
    after, current, metrics, now, elapsed = run()
    assert before == 320 and after == 393 and reads == now and len(now) == 19 and wall == elapsed
    assert metrics["nhl_period_hints"] == prior["nhl_period_hints"] == 74
    assert sum("research_log" in r for r in old[378:452]) == 1
    assert current[378:452] == reference[378:452]
    assert all("research_log" in r and r["research_log"]["verified_splits"] for r in current[378:452])
    assert old[:378] == current[:378] and current[452:] == old[452:]
    for db in ("boxes", "splits"):
        key = "nhl_board_"+db+"_hit"
        assert metrics[key] == prior[key]+73


def test_a_period_hint_never_stands_in_for_identity_role_or_either_page(stalled):
    run, reference, players = stalled
    # The real reader must still prove the current role and a single
    # official player. The third player has no verified split page.
    players[191]["role"] = "C"
    players.append(dict(players[192], id="nhl:nhl:7900001"))
    lost = players[193]["id"]
    _, rows, _, reads, _ = run(split_miss=[lost])
    assert all("research_log" not in r for r in rows[448:451])
    assert not any(pid == lost for _, pid in reads)
    assert rows[451] == reference[451] and "research_log" in rows[451]


def test_fast_prefix_then_stalled_lookups_still_use_the_original_check_once(stalled):
    run, reference, _ = stalled
    # 264/452 histories are reached before the first scheduling check.
    # Until the interrupted batch, the pass paid for no individual seek.
    n, prior, old, calls, wall = run(stall_at=72, late=False)
    total, rows, new, now, elapsed = run(stall_at=72)
    assert "nhl_primed_reordered" not in old and new["nhl_primed_reordered"] > 0
    assert n == 295 and total == 414 and len(calls) == 21 and now == calls and elapsed == wall
    assert old["nhl_finish_limit_ms"] == new["nhl_finish_limit_ms"] == 23_000
    assert all(a == b or "research_log" not in a and b == c for a,b,c in zip(prior, rows, reference, strict=True))
    added = [b["offer"]["stat"] for a,b in zip(prior, rows, strict=True) if a != b]
    assert added.count("first_goal_scorer") == 25 and added.count("shots_on_goal") == 74
    assert added.count("plus_minus") == 20


def test_late_check_cannot_qualify_a_slow_pass_for_additional_time(stalled):
    run, _, _ = stalled
    before = run(stall_at=44, late=False)
    after = run(stall_at=44)
    assert before[0] < 226 and before[:2] == after[:2] and before[3:] == after[3:]
    assert "nhl_primed_reordered" not in after[2]


def test_short_1p_queue_can_read_primed_skaters_before_a_last_slow_seek(board, monkeypatch):
    run, reference, players = _stalled(board, monkeypatch, short=True)
    switch = "SPORTS_NHL_UD_SHORT_1231"
    # Only the board dimensions and total wait are observed. The seek location
    # and distribution of page hits split the four delays in this simulation.
    monkeypatch.setenv(switch, "0")
    n, old, prior, reads, wall = run(stall_at=181, first_seek=10.856)
    assert n == 404 and prior["nhl_wall_deferred"] == 4
    assert wall == pytest.approx(17.106) and "nhl_primed_reordered" not in prior
    monkeypatch.setenv(switch, "1")
    m, current, stats, now, elapsed = run(stall_at=181, first_seek=10.856)
    assert m == 407 and stats["nhl_wall_deferred"] == 1
    assert stats["nhl_wait_limit_ms"] == 17000 and "nhl_finish_limit_ms" not in stats
    assert now == reads and elapsed == wall
    assert current[:405] == old[:405] and current[408:] == old[408:]
    assert current[405:408] == reference[405:408]
    assert all("research_log" in r and r["research_log"]["verified_splits"] for r in current[405:408])
    # Losing the split pin cannot be excused by a valid box.
    k, fewer, _, still, delay = run(stall_at=181, first_seek=10.856, split_miss=[players[187]["id"]])
    assert k == 406 and "research_log" not in fewer[407] and reads == still and delay == wall
    # An unrelated role invalidates a hint. Preserve the unoptimized order.
    players[187]["role"] = "C"
    assert run(stall_at=181, first_seek=10.856)[0] == n


def test_short_1p_queue_never_reopens_a_closed_window(board, monkeypatch):
    run, _, _ = _stalled(board, monkeypatch, short=True)
    for wait, delay in (("0", 10.856), ("1", 16.1)):
        monkeypatch.setenv("SPORTS_NHL_UD_WAIT_1231", wait)
        monkeypatch.setenv("SPORTS_NHL_UD_SHORT_1231", "0")
        prior = run(stall_at=181, first_seek=delay)
        monkeypatch.setenv("SPORTS_NHL_UD_SHORT_1231", "1")
        after = run(stall_at=181, first_seek=delay)
        assert prior[:2] == after[:2] and prior[3:] == after[3:]
        assert "nhl_primed_reordered" not in after[2]

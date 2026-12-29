"""Finish the current worker's complete NHL pages despite an early slow read."""
from copy import deepcopy
from datetime import datetime, timedelta
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research as mr, nhl_sources, splits, store
from sports.tests.test_nhl_pending_form_1226 import ASOF, NEXT, facts
from sports.tests.test_nhl_window_1213 import IDS, NOW, game


def test_hints_cannot_open_read_or_reuse_another_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    other = path.parent / "splits" / "history.db"
    store.append(path, [game(p, 0) for p in IDS[:-1]])
    with store.history_batch(reuse_nhl=True) as reader:
        assert not reader.primed_nhl(path, NOW)
        reader.prime_nhl(path, IDS, NOW, time.monotonic() + 5)
        db = reader.rate_snapshot(path)
        calls = []
        db.set_trace_callback(calls.append)
        def unexpected(*a, **kw):
            pytest.fail("scheduling issued a query or decoded a game")
        monkeypatch.setattr(store, "_unpack", unexpected)
        monkeypatch.setattr(store.source_archive, "history_snapshot", unexpected)
        monkeypatch.setattr(nhl_sources.Window, "get", unexpected)
        assert reader.primed_nhl(path, NOW) == frozenset(IDS[:-1])
        assert not reader.primed_nhl(path, ASOF)
        assert not reader.primed_nhl(other, NOW)
        assert not calls
        db.rollback()
        assert not reader.primed_nhl(path, NOW)


def slate(tmp_path, monkeypatch):
    o, _, events, roster, games = facts()
    root = tmp_path / "nhl"
    (root / "splits").mkdir(parents=True)
    (root / "history.db").touch()
    (root / "splits" / "history.db").touch()
    people, rows, boxes, details = [], [], {}, {}
    for i in range(40):
        pid, player = f"nhl:nhl:{100+i}", f"Skater {i}"
        people.append(dict(roster[0], id=pid, name=player))
        box = dict(games[0], player_id=pid, stats=dict(games[0]["stats"], plus_minus=-1))
        boxes[pid] = [box]
        details[pid] = [splits._detail(box, {"full_game:first_goal_scorer":0, "full_game:power_play_points":1}, ASOF)]
        for stat in ("first_goal_scorer", "plus_minus", "power_play_points"):
            offer = dict(o, player=player, player_id=o["player_id"].replace("aa000011", f"{i:08x}"),
                         stat=stat, offer_id=f"{i}-{stat}")
            rows.append(dict(offer=offer, link={"event_id":events[0]["id"], "player_id":pid}))
    for i in range(280):
        rows.append(dict(offer=dict(o, player=f"Rated {i}", offer_id=f"rated-{i}"), forecast={"frozen":True},
                         identity={"player_id":f"nhl:nhl:{20000+i}", "event_id":events[0]["id"]}))
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, people))
    return root, rows, boxes, details


def run(monkeypatch, board, *, active=True, prime_seconds=2., seek_seconds=1.75, room=5_000_000, prices=False):
    root, original, boxes, details = board
    rows, seen, cold, primed, metrics = deepcopy(original), [], [], {}, {}
    clock = SimpleNamespace(wall=0.)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
    monkeypatch.setattr(mr, "process_time", lambda: 0.)
    monkeypatch.setenv("SPORTS_NHL_PRIMED_FIRST_1228", str(int(active)))

    class Reader:
        def prime_nhl(self, path, ids, at, deadline):
            assert at == ASOF and deadline <= 7 and path not in primed
            primed[path] = frozenset(list(dict.fromkeys(ids))[8:])
            clock.wall += prime_seconds

        def primed_nhl(self, path, at):
            assert at == ASOF
            seen.append(path)
            return primed[path]

        def __call__(self, path, sport, pid, limit, *, as_of):
            assert sport == "nhl" and as_of == ASOF and limit == 40
            if pid not in primed[path]:
                cold.append((path, pid))
                clock.wall += seek_seconds
            return (details if path.parent.name == "splits" else boxes)[pid]

    n = mr._attach(root, "nhl", rows, ASOF, room, 60, Reader(), metrics=metrics, nhl_prices=prices)
    assert [r["offer"] for r in rows] == [r["offer"] for r in original]
    assert rows[120:] == original[120:]
    assert all("forecast" not in r and "policy" not in r for r in rows[:120])
    assert metrics["nhl_wait_limit_ms"] == 11_000
    return n, rows, metrics, seen, cold


@pytest.mark.parametrize("prime_seconds,seek_seconds", [(2., 1.75), (0., 1.)])
def test_ready_full_games_finish_after_slow_batch_or_early_cold_stall(tmp_path, monkeypatch, prime_seconds, seek_seconds):
    board = slate(tmp_path, monkeypatch)
    args = dict(prime_seconds=prime_seconds, seek_seconds=seek_seconds)
    base, _, before, _, misses = run(monkeypatch, board, active=False, **args)
    n, rows, stats, hints, cold = run(monkeypatch, board, **args)
    assert n == base + 96 and stats["nhl_primed_reordered"] > 0
    assert stats["history_time_deferred"] == 120 - n
    assert len(hints) == len(set(hints)) == 2
    assert len(cold) == len(set(cold)) == len(misses)
    assert stats["nhl_elapsed_ms"] == before["nhl_elapsed_ms"]
    for r in rows[24:120]:
        log = r["research_log"]
        assert log["player_id"] == r["link"]["player_id"] and log["event_id"] == r["link"]["event_id"]
        assert log["games"][0][3] == {"first_goal_scorer":0, "plus_minus":-1, "power_play_points":1}[log["stat"]]
        assert bool(log.get("verified_splits")) == (log["stat"] != "plus_minus")


@pytest.mark.parametrize("changes", [
    {"prime_seconds":0., "seek_seconds":0.}, {"room":750_000}, {"prices":True},
])
def test_healthy_small_room_and_secondary_price_pass_preserve_sequence(tmp_path, monkeypatch, changes):
    board = slate(tmp_path, monkeypatch)
    assert run(monkeypatch, board, **changes) == run(monkeypatch, board, active=False, **changes)


def test_split_required_for_the_whole_group_and_cold_turn_rotates(tmp_path, monkeypatch):
    _, rows, boxes, details = slate(tmp_path, monkeypatch)
    missing = list(boxes)[:8]
    seen = set()
    for i in range(len(missing)):
        at = (datetime.fromisoformat(ASOF) + timedelta(minutes=i)).isoformat()
        ordered = mr._nhl_primed_first(rows[:120], at, set(boxes), set(details) - set(missing))
        assert ordered[:12] == rows[24:36]  # Four complete skaters, then a disk turn.
        pid = ordered[12]["link"]["player_id"]
        assert all(r["link"]["player_id"] == pid for r in ordered[12:15])
        assert sorted(map(id, ordered)) == sorted(map(id, rows[:120]))
        seen.add(pid)
    assert seen == set(missing)


def test_read_hint_cannot_supply_a_player_club_clock_or_split(tmp_path, monkeypatch):
    board = slate(tmp_path, monkeypatch)
    _, rows, boxes, details = board
    rows[24]["offer"]["team"] = "BBB"
    rows[25]["link"]["player_id"] = rows[27]["link"]["player_id"]
    rows[26]["link"]["event_id"] = "nhl:nhl:999"
    details[rows[27]["link"]["player_id"]][0]["context"]["base"] = "wrong"
    boxes[rows[30]["link"]["player_id"]][0]["known_at"] = NEXT
    _, result, stats, _, _ = run(monkeypatch, board)
    assert stats["nhl_primed_reordered"]
    assert all("research_log" not in result[i] for i in (24, 25, 26, 27, 29, 30, 31, 32))
    assert all("research_log" in result[i] for i in (28, 33, 34, 35))


def test_same_revision_proofs_on_real_pinned_snapshots(tmp_path, monkeypatch):
    from sports.new_sports import member, nhl_pending, nhl_refresh, nhl_window
    from sports.tests.test_nhl_pending_form_1226 import NOW as built, UD, at

    root, rows, boxes, details = slate(tmp_path, monkeypatch)
    for row in rows[:120]:
        o = row["offer"]
        rid = member.row_id("nhl", UD, o["offer_id"])
        row.update(member._bare_row("nhl", rid, o, built))
    # The previous pass saw only the last 32 skaters. Each new snapshot
    # validates the unchanged file and reranks those rows at today's cutoff.
    with store.history_batch(reuse_nhl=True) as read:
        for path, games in ((root / "history.db", boxes), (root / "splits/history.db", details)):
            store.append(path, [value[0] for value in games.values()])
            read.prime_nhl(path, list(games)[8:], ASOF, time.monotonic() + 5)
    clock = SimpleNamespace(wall=time.monotonic())
    prime, single = nhl_window.prime, nhl_sources.Window.single
    def slow_prime(*args, **kw):
        clock.wall += 2.
        return prime(*args, **kw)
    def slow_single(*args, **kw):
        clock.wall += 1.75
        return single(*args, **kw)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
    monkeypatch.setattr(nhl_window, "prime", slow_prime)
    monkeypatch.setattr(nhl_sources.Window, "single", slow_single)
    pending = nhl_pending.Pending(built)
    pending.game_proofs = nhl_refresh.Proofs()
    stats = {}
    n = mr.attach(root, "nhl", rows, ASOF, 5_000_000, 60, metrics=stats, pending_hockey=pending, nhl_handoff={})
    assert stats["nhl_primed_reordered"] and n == 100
    doc = {"built_at":ASOF, "rows":rows[:120], "feeds":{UD:{"state":"ok","at":at(-2)}},
           "source":{"last_success":at(-12)}}
    assert pending.game_proofs.publish(root, doc) == n
    # New prices have unchanged revisions. Only games from this worker qualify.
    current = [member._bare_row("nhl", r["row_id"], dict(r["offer"], observed_at=at(190)),
                                built + timedelta(seconds=191), pending=True) for r in rows[:120]]
    view = {"rows":current, "counts":{}, "feeds":{UD:{"state":"ok","at":at(190)}}}
    nhl_refresh.restore(root, view, ASOF, built + timedelta(seconds=191))
    assert view["counts"]["nhl_verified_history"] == n
    for old, new in zip(doc["rows"], current):
        assert new["offer"]["revision"] == old["offer"]["revision"]
        assert "forecast" not in new and "policy" not in new
        if "research_log" in old:
            assert new["research_log"]["games"] == old["research_log"]["games"]
            assert new["research_log"]["history_at"] == ASOF
        else:
            assert "research_log" not in new

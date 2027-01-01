"""G2 (SPORTS_NHL_PREV_PRIORITY_0101): on a late NHL turn, serve histories the
last build already showed and primed position-sibling skaters first within the
same wall, CPU, and memory limits while keeping the rotating cold turn and
unfiltered prime_pair rosters.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_position as wire_pos
from sports.new_sports import member, member_research as mr, nhl_pending, nhl_refresh, splits
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, UD, facts
from sports.tests.test_nhl_primed_first_1228 import slate as base_slate


def _write_prev_shown(root, row_ids):
    payload = json.dumps([ASOF, {rid: [] for rid in row_ids}], separators=(",", ":")).encode()
    digest = hashlib.sha256(payload).digest()
    (root / nhl_refresh.NAME).write_bytes(digest + payload)


def _paired_slate(tmp_path, monkeypatch):
    """Build a realistic NHL board with 40 skaters (120 history rows + 280 forecasts):
    - Skaters 0..15: newly added extra offers (not shown in last build, unprimed/slow)
    - Skaters 16..39: previously shown on last build (primed in boxes/splits)
    """
    o, _, events, roster, games = facts()
    root = tmp_path / "nhl"
    (root / "splits").mkdir(parents=True)
    (root / "history.db").touch()
    (root / "splits" / "history.db").touch()
    people, rows, boxes, details = [], [], {}, {}
    prev_ids = []
    for i in range(40):
        pid, player = f"nhl:nhl:{500 + i}", f"Skater {i:02d}"
        people.append(dict(roster[0], id=pid, name=player))
        box = dict(games[0], player_id=pid, stats=dict(games[0]["stats"], plus_minus=1))
        boxes[pid] = [box]
        details[pid] = [splits._detail(box, {"full_game:first_goal_scorer": 0, "full_game:power_play_points": 1}, ASOF)]
        for stat in ("first_goal_scorer", "plus_minus", "power_play_points"):
            offer = dict(
                o,
                player=player,
                player_id=o["player_id"].replace("aa000011", f"{i:08x}"),
                stat=stat,
                offer_id=f"g2-{i:02d}-{stat}",
            )
            rid = member.row_id("nhl", UD, offer["offer_id"])
            row = dict(row_id=rid, offer=offer, link={"event_id": events[0]["id"], "player_id": pid})
            rows.append(row)
            if i >= 16:
                prev_ids.append(rid)
    for i in range(280):
        rows.append(dict(
            offer=dict(o, player=f"Rated {i}", offer_id=f"rated-{i}"),
            forecast={"frozen": True},
            identity={"player_id": f"nhl:nhl:{20000 + i}", "event_id": events[0]["id"]},
        ))
    _write_prev_shown(root, prev_ids)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, people))
    return root, rows, boxes, details, set(prev_ids)


def _run_load(monkeypatch, board, *, on: bool, budget_s: float, seek_s: float = 0.6):
    root, original, boxes, details, prev_ids = board
    rows = deepcopy(original)
    clock = SimpleNamespace(wall=0.0)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
    monkeypatch.setattr(mr, "process_time", lambda: 0.0)
    monkeypatch.setenv("SPORTS_NHL_PREV_PRIORITY_0101", "1" if on else "0")

    primed = {}
    prime_args = []

    class Reader:
        def prime_nhl(self, path, ids, at, deadline):
            prime_args.append((path.parent.name, list(ids)))
            # Previously shown skaters (16..39) are warm/primed; brand-new extras (0..15) are cold
            primed[path] = frozenset(f"nhl:nhl:{500 + i}" for i in range(16, 40))

        def primed_nhl(self, path, at):
            return primed.get(path, frozenset())

        def __call__(self, path, sport, pid, limit, *, as_of):
            if pid not in primed.get(path, ()):
                clock.wall += seek_s
            else:
                clock.wall += 0.02
            return (details if path.parent.name == "splits" else boxes)[pid]

    metrics = {}
    n = mr._attach(root, "nhl", rows, ASOF, 5_000_000, budget_s, Reader(), metrics=metrics)
    # Wire order and forecasts are never altered
    assert [r["offer"] for r in rows] == [r["offer"] for r in original]
    assert rows[120:] == original[120:]
    got_prev = {r["row_id"] for r in rows[:120] if r["row_id"] in prev_ids and "research_log" in r}
    got_all = {r["row_id"] for r in rows[:120] if "research_log" in r}
    return n, got_prev, got_all, prime_args, metrics


@pytest.mark.parametrize("budget_s", [3.0, 6.0, 10.0, 25.0])
def test_paired_load_levels_preserve_previously_shown_histories_and_unfiltered_rosters(tmp_path, monkeypatch, budget_s):
    board = _paired_slate(tmp_path, monkeypatch)
    n_off, prev_off, all_off, prime_off, _ = _run_load(monkeypatch, board, on=False, budget_s=budget_s)
    n_on, prev_on, all_on, prime_on, metrics = _run_load(monkeypatch, board, on=True, budget_s=budget_s)

    # Roster passed to prime_nhl / prime_pair must NEVER be filtered or altered before priming
    assert prime_on == prime_off
    # Zero previously-shown rows lost relative to today
    lost_prev = prev_off - prev_on
    assert lost_prev == set()
    # Total histories attached never regresses; on tight budgets it strictly gains
    assert n_on >= n_off
    if budget_s <= 3.0:
        assert len(prev_on) > len(prev_off)
        assert n_on > n_off
        assert metrics.get("nhl_prev_prioritized", 0) > 0


def test_rotating_turn_preserves_unread_extra_rows_across_minutes(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PREV_PRIORITY_0101", "1")
    _, rows, boxes, details, prev_ids = _paired_slate(tmp_path, monkeypatch)
    hist_rows = rows[:120]
    primed_ids = {f"nhl:nhl:{500 + i}" for i in range(16, 40)}

    # Primed case: all 72 zero-seek previously-shown rows come first, then the rotating unread extra group
    rotated_primed = set()
    for minute in range(64):
        at = (datetime.fromisoformat(ASOF) + timedelta(minutes=minute)).isoformat()
        ordered = mr._nhl_prioritize_shown(hist_rows, at, primed_ids, primed_ids, prev_ids, frozenset())
        assert all(r["row_id"] in prev_ids for r in ordered[:72])
        assert ordered[72]["row_id"] not in prev_ids
        rotated_primed.add(ordered[72]["link"]["player_id"])
        assert sorted(map(id, ordered)) == sorted(map(id, hist_rows))
    assert len(rotated_primed) == 16

    # Cold case: first 4 previously-shown groups (12 rows), then rotating unread extra group
    rotated_cold = set()
    for minute in range(64):
        at = (datetime.fromisoformat(ASOF) + timedelta(minutes=minute)).isoformat()
        ordered = mr._nhl_prioritize_shown(hist_rows, at, frozenset(), frozenset(), prev_ids, frozenset())
        # Every fourth minute the new group comes after four shown groups, else after all of them
        spot = 12 if (int(datetime.fromisoformat(at).timestamp()) // 60) % 4 == 0 else 72
        assert all(r["row_id"] in prev_ids for r in ordered[:spot])
        assert ordered[spot]["row_id"] not in prev_ids
        if spot == 12:
            rotated_cold.add(ordered[12]["link"]["player_id"])
    assert len(rotated_cold) == 16


def test_ready_rows_the_last_build_dropped_never_wait_behind_slow_reads(tmp_path, monkeypatch):
    """One bad build drops rows from the saved list. Their pages are ready again in
    the next build, so they must not be treated like slow new rows."""
    monkeypatch.setenv("SPORTS_NHL_PREV_PRIORITY_0101", "1")
    _, rows, _, _, _ = _paired_slate(tmp_path, monkeypatch)
    hist = rows[:120]
    skater = lambda r: int(r["link"]["player_id"].rsplit(":", 1)[1]) - 500
    prev = {r["row_id"] for r in hist if skater(r) < 20}
    warm = {f"nhl:nhl:{500 + i}" for i in range(10, 30)}          # 10 shown and 10 dropped skaters are ready
    for minute in range(8):
        at = (datetime.fromisoformat(ASOF) + timedelta(minutes=minute)).isoformat()
        order = [skater(r) for r in mr._nhl_prioritize_shown(hist, at, warm, warm, prev, frozenset())]
        assert set(order[:30]) == set(range(10, 20)) and set(order[30:60]) == set(range(20, 30))
        assert sorted(order) == sorted(map(skater, hist))


def test_switch_off_is_byte_identical_to_baseline(tmp_path, monkeypatch):
    board = base_slate(tmp_path, monkeypatch)
    root, original, boxes, details = board

    def run_once(flag):
        rows = deepcopy(original)
        monkeypatch.setenv("SPORTS_NHL_PREV_PRIORITY_0101", flag)
        clock = SimpleNamespace(wall=0.0)
        monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
        monkeypatch.setattr(mr, "process_time", lambda: 0.0)
        primed = {}

        class Reader:
            def prime_nhl(self, path, ids, at, deadline):
                primed[path] = frozenset(list(dict.fromkeys(ids))[8:])
                clock.wall += 2.0

            def primed_nhl(self, path, at):
                return primed[path]

            def __call__(self, path, sport, pid, limit, *, as_of):
                if pid not in primed[path]:
                    clock.wall += 1.75
                return (details if path.parent.name == "splits" else boxes)[pid]

        m = {}
        n = mr._attach(root, "nhl", rows, ASOF, 5_000_000, 60, Reader(), metrics=m)
        return n, rows, m

    assert run_once("0") == run_once("0")
    # With no prev_shown file and no sibling_keys, ON also produces 0 losses
    n0, r0, _ = run_once("0")
    n1, r1, _ = run_once("1")
    assert n1 == n0 and r1 == r0


def test_pending_publish_prioritizes_verified_position_forms_ahead_of_peer_hints(monkeypatch):
    # Under a tight byte budget, verified split nhl_position_form wins over optional nhl_peer
    pending = nhl_pending.Pending(NOW)
    row_form = {"row_id": "n-form00000000000000000001", "offer": {"platform": "underdog", "event_id": "e1"}}
    row_peer = {"row_id": "n-peer00000000000000000002", "offer": {"platform": "underdog", "event_id": "e2"}}
    form_pkt = ["sig", [wire_pos.SPLIT, "p1", [["g1", ASOF, "OPP", 2]]], 9999999999]
    peer_pkt = ["psig", ["p2", "e2", "C"], 9999999999]
    pending.position_forms.append((row_form, form_pkt))
    pending.peers.append((row_peer, peer_pkt))

    doc = {"rows": [dict(row_form), dict(row_peer)], "counts": {}, "research_prices": {"prizepicks": [1]}}
    # Tight budget: enough for 1 packet (~90 bytes) + 512 margin, not both
    base_doc_size = len(json.dumps(doc, separators=(",", ":")))
    form_size = len(member._canon({"nhl_position_form": form_pkt}))
    tight_max = base_doc_size + 512 + form_size + 300  # allows 1 packet after 256 guard, rejects 2nd

    monkeypatch.setenv("SPORTS_NHL_PREV_PRIORITY_0101", "1")
    pending.position_forms = [(doc["rows"][0], form_pkt)]
    pending.peers = [(doc["rows"][1], peer_pkt)]
    pending.publish(doc, max_rows=10, max_bytes=tight_max)
    assert "nhl_position_form" in doc["rows"][0]
    assert doc["counts"].get("nhl_position_forms") == 1

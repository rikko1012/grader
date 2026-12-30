"""Dec 30 NHL shape. 873 standard offers, 375 history turns, 90 late first-period skaters without main links."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import time
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from offer_contracts import nhl_position as role_wire
from sports.new_sports import member, member_research as mr, nhl_board_pages, nhl_window, splits, store
from sports.new_sports import nhl_pending, nhl_sources
from sports.tests import test_nhl_position_1227 as roles
from sports.tests.test_nhl_board_facts_1229 import seal
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, at, facts
from sports.tests.test_nhl_pending_warm_1226 import _queue

SWITCH = "SPORTS_NHL_MIDDLE_PAGES_1230"


@pytest.fixture
def board(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    template, _, events, roster, games = facts()
    rows, players, boxes, details = [], [], [], []
    for i in range(211):
        pid, name = f"nhl:nhl:{1000+i}", f"Player {i}"
        players.append(dict(roster[0], id=pid, name=name))
        box = dict(games[0], player_id=pid, stats=dict(games[0]["stats"], plus_minus=-1))
        detail = splits._detail(box, {"full_game:first_goal_scorer":0, "full_game:power_play_points":1}, ASOF)
        detail["stats"]["first_period:shots_on_goal"] = 1
        detail["context"]["first_period"] = [240, 2, 6, "D"]
        boxes.append(box)
        details.append(detail)
        markets = []
        if i < 116:
            markets.append(("plus_minus", "Plus Minus"))
        if i < 44:
            markets.append(("power_play_points", "Power Play Points"))
        if 44 <= i < 121:
            markets.append(("first_goal_scorer", "First Goalscorer"))
        if i < 48 or i >= 121:
            markets.append(("shots_on_goal", "1st Period Shots on Goal"))
        for stat, label in markets:
            o = dict(template, player=name, player_id=template["player_id"].replace("aa000011", f"{i:08x}"),
                     stat=stat, label=label, offer_id=f"{i}-{stat}", observed_at=at(-26),
                     scope="first_period" if stat == "shots_on_goal" else "full_game")
            seal(o)
            row = member._bare_row("nhl", wire.rid(o), o, NOW)
            if i < 121:
                row["link"] = dict(event_id=events[0]["id"], player_id=pid)
            rows.append(row)
    assert len(rows) == 375
    rows.extend(dict(offer=dict(template, player=f"Rated {i}", offer_id=f"rated-{i}"),
                     forecast={"untouched":True}, identity={"player_id":f"nhl:nhl:{20000+i}", "event_id":events[0]["id"]})
                for i in range(498))
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", details)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players))
    return root, rows, players


def build(board, seconds=0):
    directory, raw, _ = board
    rows, m = deepcopy(raw), {}
    count = sum("forecast" not in r for r in rows)
    if seconds:
        for i, r in enumerate(rows[:count]):
            o = dict(r["offer"], observed_at=at(seconds-26))
            rows[i] = member._bare_row("nhl", wire.rid(o), o, NOW+timedelta(seconds=seconds))
            if "link" in r:
                rows[i]["link"] = r["link"]
    original = deepcopy(rows)
    n = mr.attach(directory, "nhl", rows, at(seconds), 8_000_000, 30, metrics=m,
                  form_deadline=time.monotonic()+30, nhl_handoff={})
    assert n == sum("research_log" in r for r in rows)
    assert rows[count:] == raw[count:]
    assert [r["offer"] for r in rows] == [r["offer"] for r in original]
    return n, rows, m


def coverage(board, n):
    # The normal feed writer advances coverage even when no player's games changed.
    root, _, _ = board
    for path in (root, root / "splits"):
        store.coverage(path / "history.db", "coverage", ASOF, n)


def test_rechecking_the_same_board_avoids_the_unnecessary_second_slow_read(board, monkeypatch):
    baseline, original, _ = build(board)
    assert baseline == 375
    source, called, offsets = store.history_batch, [], [0.]

    @contextmanager
    def delayed(**kwargs):
        with source(**kwargs) as reader:
            def read(path, sport, pid, limit, *, as_of):
                if path.parent.name == "splits":
                    called.append(pid)
                    if len(called) == 90:
                        offsets[0] += 24  # Simulate an exhausted read allowance without waiting.
                return reader(path, sport, pid, limit, as_of=as_of)
            read.__dict__ = reader.__dict__
            yield read

    monkeypatch.setattr(store, "history_batch", delayed)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: time.monotonic()+offsets[0]))
    monkeypatch.setenv(SWITCH, "0")
    coverage(board, 1)
    n, raw, stats = build(board)
    assert n < baseline and stats["nhl_wall_deferred"]
    assert all("research_log" not in r for r in raw[285:375])
    called.clear()
    offsets[0] = 0.
    monkeypatch.setenv(SWITCH, "1")
    coverage(board, 2)
    n, warm, m = build(board)
    assert n == baseline and warm == original
    assert not called and m["nhl_board_splits_hit"] == m["nhl_board_boxes_hit"] == 211
    assert m["nhl_board_check_ms"] <= 1250 and "history_time_deferred" not in m


def test_fresh_quote_has_identical_results_without_repeating_the_bulk_payloads(board, monkeypatch):
    source, batches = nhl_window._read, []
    def trace(con, group, *args, **kwargs):
        batches.extend(group)
        return source(con, group, *args, **kwargs)
    monkeypatch.setattr(nhl_window, "_read", trace)
    n, first, stats = build(board)
    assert n == 375 and batches
    assert stats["nhl_board_boxes_saved"] == stats["nhl_board_splits_saved"] == 211
    monkeypatch.setenv(SWITCH, "0")
    batches.clear()
    coverage(board, 1)
    n, ordinary, before = build(board, 60)
    assert n == 375 and batches and "nhl_board_check_ms" not in before
    batches.clear()
    monkeypatch.setenv(SWITCH, "1")
    coverage(board, 2)
    n, warm, stats = build(board, 60)
    assert n == 375 and not batches and warm == ordinary
    assert stats["nhl_board_boxes_prime_skipped"] == stats["nhl_board_splits_prime_skipped"] == 211
    assert warm[0]["quote"] != first[0]["quote"]


def test_ordinary_verification_still_blocks_a_changed_source_and_a_duplicate_identity(board):
    root, _, players = board
    assert build(board)[0] == 375
    players.append(dict(players[-1], id="nhl:nhl:900001"))
    path = root / "splits" / "history.db"
    detail, = store.history(path, "nhl", players[-3]["id"], 40, as_of=ASOF)
    detail.update(known_at=at(5), observed_at=at(5))
    detail["context"]["base"] = "0"*64
    store.append(path, [detail])
    n, rows, metrics = build(board, 60)
    assert n == 373 and metrics["nhl_board_splits_changed"] == 1
    assert rows[372]["research_log"]["verified_splits"]
    assert all("research_log" not in r for r in rows[373:375])


def test_small_unlinked_tail_and_disabled_plan_keep_the_ordinary_path(board, monkeypatch):
    root, raw, players = board
    assert mr._period_batch(raw[351:375])
    assert not mr._period_batch(raw[352:375])
    for switch in ("SPORTS_NHL_BOARD_PAGES_1229", "SPORTS_NHL_MIDDLE_1227", SWITCH):
        with monkeypatch.context() as mp:
            mp.setenv(switch, "0")
            count, _, stats = build(board)
            assert count == 375 and "nhl_board_check_ms" not in stats
    for r, p in zip(raw[285:352], players[121:188]):
        r["link"] = dict(event_id="nhl:nhl:900", player_id=p["id"])
    count, _, stats = build(board)
    assert count == 375 and "nhl_board_check_ms" not in stats
    assert not (root / nhl_board_pages.NAME).exists()


def test_895_standard_offers_still_keep_the_existing_shorter_budget_above_400_histories(board):
    _, rows, _ = board
    extra = []
    for row in [r for r in rows if r["offer"]["stat"] == "plus_minus"][:39]:
        o = dict(row["offer"], stat="goals", label="Anytime Goalscorer", offer_id="goals-"+row["offer"]["offer_id"])
        seal(o)
        extra.append(dict(member._bare_row("nhl", wire.rid(o), o, NOW), link=row["link"]))
    rows[375:392] = extra
    assert len(rows) == 895
    assert build(board)[0] == 414
    n, _, m = build(board, 60)
    assert n == 414 and m["nhl_board_splits_hit"] == 211
    assert m["nhl_wait_limit_ms"] == 17_000 and "nhl_finish_limit_ms" not in m


def save_pages(pid, *paths):
    with store.history_batch(reuse_nhl=True) as read:
        slate = nhl_board_pages.Slate(read, ASOF, time.monotonic()+10)
        for path in paths:
            assert slate.read(path, pid)
    slate.finish({})


def with_pending(board, queue, *extra):
    root, raw, _ = board
    rows, metrics = deepcopy(list(extra) + raw), {}
    count = mr.attach(root, "nhl", rows, ASOF, 8_000_000, 30, metrics=metrics, pending_hockey=queue,
                      form_deadline=time.monotonic()+30, nhl_handoff={})
    assert count == 375
    return metrics


def test_skipping_a_duplicate_prime_preserves_the_original_position_reference_and_expiry(board, monkeypatch):
    root, _, players = board
    events, skaters, proof, base, detail = roles.fixture(root.parent, monkeypatch)
    main, period = roles.build(root.parent, on="0")["rows"][:2]
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players+skaters))
    save_pages(skaters[0]["id"], base, detail)

    def run(enabled):
        monkeypatch.setenv(SWITCH, str(enabled))
        coverage(board, enabled+1)
        # Force the successful 150 ms planning turn. A scheduler pause can
        # otherwise test the ordinary bulk read twice on a busy test drive.
        tick = time.monotonic()
        monkeypatch.setattr(nhl_board_pages, "time", SimpleNamespace(monotonic=lambda: tick))
        queue = nhl_pending.Pending(NOW)
        queue.position_links = {main["row_id"]: proof}
        metrics = with_pending(board, queue, main, period)
        assert len(queue.position_forms) == 1, (queue.remaining, metrics)
        (row, packet), = queue.position_forms
        assert row == period
        if enabled:
            assert metrics["nhl_board_splits_prime_skipped"] == metrics["nhl_board_splits_hit"] == 1
        return dict(row, nhl_position_form=packet)

    ordinary = run(0)
    assert run(1) == ordinary
    games, stop = role_wire.checked(ordinary, main, NOW.timestamp())
    assert games["games"] and stop == NOW.timestamp()+180
    assert role_wire.checked(ordinary, main, stop-.01)
    assert not role_wire.checked(ordinary, main, stop)


def test_a_repriced_goal_without_a_sibling_uses_only_an_already_pinned_box(board, monkeypatch):
    root, _, players = board
    queue, events, skaters, boxes = _queue()
    base = root / "history.db"
    store.append(base, boxes)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players+skaters))
    # The generic window has evicted this skater. Only the regular board has his page.
    monkeypatch.setattr(nhl_sources.Window, "flush", lambda *a: None)
    save_pages(skaters[0]["id"], base)
    monkeypatch.setenv(SWITCH, "0")
    assert with_pending(board, queue)["nhl_pending_box_unseen"] == 1 and not queue.done
    monkeypatch.setenv(SWITCH, "1")
    queue = _queue()[0]
    assert with_pending(board, queue)["nhl_pending_warm"] == 1
    row, = queue.done
    assert row["offer"]["sides"]["over"]["multiplier"] == 1.26
    assert row["research_log"]["games"][0][3] == 1 and row["research_log"]["stat"] == "goals"
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["quote"]["expires_at"] == at(298)
    assert not {"forecast", "join", "policy"} & row.keys() and "point" not in row["research_log"]
    # A coverage write removes the exact stamp. No sibling requested this player's mark.
    coverage(board, 1)
    queue = _queue()[0]
    assert with_pending(board, queue)["nhl_pending_box_unseen"] == 1 and not queue.done


def test_optional_pinned_lookups_do_no_sql_and_reject_expired_corrected_or_closed_pages(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    _, _, skaters, boxes = _queue()
    base, pid = root / "history.db", skaters[0]["id"]
    store.append(base, boxes)
    monkeypatch.setattr(nhl_sources.Window, "flush", lambda *a: None)
    save_pages(pid, base)

    def peek(seconds, *, plan=False):
        when = at(seconds)
        with store.history_batch(reuse_nhl=True) as read:
            slate = nhl_board_pages.Slate(read, when, time.monotonic()+10)
            page = slate.files[base] = slate._open(base)
            if plan:
                page.plan([pid], time.monotonic()+2)
            calls = []
            page.source.con.set_trace_callback(calls.append)
            result = slate.warm_nhl(base, pid, as_of=when)
            assert not slate.warm_nhl(base, pid, as_of=when, period=True)
            assert not slate.warm_nhl(base, pid, as_of=at(seconds+1))
            assert not slate.warm_nhl(base, "nhl:nhl:00001", as_of=when)
            slate.left = 0
            assert not slate.warm_nhl(base, pid, as_of=when)
            assert not calls
        slate.left = 1
        assert not slate.warm_nhl(base, pid, as_of=when)
        return result

    assert peek(nhl_board_pages.LIFE-1)
    assert not peek(nhl_board_pages.LIFE)
    store.coverage(base, "coverage", ASOF, 1)
    assert not peek(60)
    assert peek(60, plan=True)
    newer = deepcopy(boxes[0])
    newer["stats"]["goals"] = 0
    store.append(base, [newer])
    assert not peek(60, plan=True)

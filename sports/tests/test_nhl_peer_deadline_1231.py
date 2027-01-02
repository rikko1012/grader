"""An unrelated last read cannot erase already available UD-only 1P identity evidence."""
from copy import deepcopy
from types import SimpleNamespace
import time

import pytest

from offer_contracts import new_sports_prices as wire, nhl_peer
from sports.new_sports import identity, member, member_research as mr, nhl_pending, store
from sports.tests import test_nhl_position_1227 as roles
from sports.tests.test_nhl_middle_pages_1230 import board, save_pages, with_pending
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, at, facts
from sports.tests.test_nhl_pending_warm_1226 import _queue
from sports.tests.test_nhl_position_1227 import seal

SWITCH = "SPORTS_NHL_PEER_EARLY_1231"


def forward(i=0):
    source, _, events, players, _ = facts()
    player = dict(players[0], id=f"nhl:nhl:{i+4}", name=f"Skater {i+4}", role="C")
    o = seal(dict(source, offer_id=f"peer-{i}", player=player["name"], stat="shots_on_goal",
                  player_id=source["player_id"].replace("aa000011", f"3a0000{i:02d}"),
                  identity_status="provider_only", scope="first_period", role="LW",
                  label="1st Period Shots on Goal", sides={"over":source["sides"]["over"]}))
    row = member._bare_row("nhl", wire.rid(o), o, NOW)
    return row, identity.resolve(o, events, [player], now=ASOF), events, player


def pending():
    task = nhl_pending.Pending(NOW)
    task.position_links = {}
    return task


@pytest.mark.parametrize("size, ordinary, peers, tail_n, deferred, stall", [
    (679, 302, 5, 1, 0, 17.362),
    (779, 375, 5, 28, 4, 17.106),
    (913, 375, 3, 99, 11, 17.081),
])
@pytest.mark.parametrize("early", [False, True])
def test_forward_receipts_before_a_late_unrelated_read(board, monkeypatch, size, ordinary, peers, tail_n, deferred, stall, early):
    monkeypatch.setenv(SWITCH, str(int(early)))
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, "0")
    root, raw, players = board
    extras = [forward(i) for i in range(peers)]
    events = extras[0][2]
    players.extend(p for _, _, _, p in extras)
    # Measured row counts and interruption times, synthetic source records.
    tail = []
    late = tail_n - deferred - 1
    for j in range(tail_n):
        i = 121 + j % 90
        first = next(r for r in raw if r["offer"]["player"] == f"Player {i}")["offer"]
        stat = "plus_minus" if j < 90 else "power_play_points"
        o = dict(first, scope="full_game", stat=stat, label=stat.replace("_", " ").title(), offer_id=f"more-{j}")
        if j >= late:
            o["player_id"] = o["player_id"].replace(f"{i:08x}", f"ee0000{j:02d}")
        tail.append(member._bare_row("nhl", wire.rid(o), seal(o), NOW))
    count = ordinary + peers + tail_n
    inputs = raw[:ordinary] + [x[0] for x in extras] + tail + raw[375:375+size-count]
    assert len(inputs) == size
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players))
    start, tick = time.monotonic(), [0.]
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: start + tick[0]))
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: start + tick[0]))
    resolve = identity.resolve

    def delayed(o, *args, **kwargs):
        if o["player"] == "Player 30" and not tick[0]:
            tick[0] = 11.4
        if o["offer_id"] == f"more-{late}":
            tick[0] = stall
        return resolve(o, *args, **kwargs)

    monkeypatch.setattr(identity, "resolve", delayed)
    queue, rows, metrics = pending(), deepcopy(inputs), {}
    n = mr.attach(root, "nhl", rows, ASOF, 8_000_000, 30, metrics=metrics, pending_hockey=queue,
                  form_deadline=start+30, nhl_handoff={})
    assert n == ordinary + tail_n - deferred and metrics.get("history_time_deferred", 0) == deferred
    assert [r["offer"] for r in rows] == [r["offer"] for r in inputs]
    assert rows[count:] == inputs[count:]
    assert rows[ordinary:ordinary+peers] == inputs[ordinary:ordinary+peers]
    assert [r for r, _ in queue.peers] == (rows[ordinary:ordinary+peers] if early else [])
    for row, packet in queue.peers:
        sealed = dict(row, nhl_peer=packet)
        assert nhl_peer.read(sealed, NOW.timestamp()+179.99)
        assert not nhl_peer.read(sealed, NOW.timestamp()+180)


@pytest.mark.parametrize("early", [True, False])
def test_original_final_sweep_keeps_missed_reserve_in_order(board, monkeypatch, early):
    monkeypatch.setenv(SWITCH, str(int(early)))
    root, raw, players = board
    extras = [forward(i) for i in range(3)]
    players.extend(item[3] for item in extras)
    queue, tick, seen = pending(), [0.], []
    start = time.monotonic()
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: start + tick[0]))
    resolve, issue = identity.resolve, queue.forward_peer

    def delay(o, *args, **kwargs):
        if o["offer_id"] == "peer-0":
            tick[0] = 10.95
        if o["offer_id"] == "peer-1":
            tick[0] = 11.2
        return resolve(o, *args, **kwargs)

    def check(rows, row, proof, events, roster, at, end):
        assert end == start+17
        seen.append(row)
        return issue(rows, row, proof, events, roster, at, end)

    monkeypatch.setattr(identity, "resolve", delay)
    monkeypatch.setattr(queue, "forward_peer", check)
    expected = [item[0] for item in extras]
    rows = deepcopy(raw[:24]) + expected
    assert mr.attach(root, "nhl", rows, ASOF, 8_000_000, 30, metrics={}, pending_hockey=queue,
                     form_deadline=start+30, nhl_handoff={}) == 24
    assert seen == expected == [r for r, _ in queue.peers]


@pytest.mark.parametrize("priority", ["warm", "primary", "later", "position"])
def test_sixty_ms_peer_stall_does_not_take_a_prior_turn(board, monkeypatch, priority):
    root, _, players = board
    peer, _, _, player = forward(2)
    extras = [peer]
    if priority == "position":
        events, skaters, proof, base, detail = roles.fixture(root.parent, monkeypatch)
        main, period = roles.build(root.parent, on="0")["rows"][:2]
        extras.extend([main, period])
        queue = pending()
        queue.position_links[main["row_id"]] = proof
        save_pages(skaters[0]["id"], base, detail)
    else:
        queue, events, skaters, boxes = _queue()
        queue.position_links = {}
        pid = skaters[0]["id"]
        if priority == "warm":
            store.append(root / "history.db", boxes)
            save_pages(pid, root / "history.db")
        else:
            if priority == "later":
                queue._later[pid] = queue.wait.pop(pid)
            # The skater's ordinary page becomes available after the UD-only row.
            def last(*args):
                queue.observe(pid, boxes, events, skaters, ASOF, {}, time.monotonic()+1)
            monkeypatch.setattr(queue, "finish_warm", last)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players+skaters+[player]))
    queue.remaining = .04
    tick, stalled = [time.monotonic()], []
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    packet = nhl_peer.packet

    def pause(*args):
        stalled.append(len(queue.position_forms or queue.done))
        tick[0] += .060
        return packet(*args)

    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setattr(nhl_peer, "packet", pause)
    with_pending(board, queue, *extras)
    assert stalled == [1] and not queue.peers and queue.remaining <= 0


@pytest.mark.parametrize("fault", ["none", "duplicate", "partial", "timeout", "budget",
                                   "namesake", "revision", "late_lock", "no_pp", "bytes"])
def test_one_scan_no_retry_and_publication_guards(monkeypatch, fault):
    first, second = forward(), forward(1)
    rows = [first[0], second[0]]
    players = [first[-1], second[-1]]
    queue, scans, tick = pending(), [], [0.]
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: tick[0]))

    def snapshot():
        scans.append(1)
        yield from rows
        if fault == "duplicate":
            yield deepcopy(rows[0])
        if fault == "partial":
            yield {"offer":{"platform":"underdog"}}
        if fault == "timeout":
            tick[0] = .08

    if fault == "namesake":
        players.append(dict(players[0], id="nhl:nhl:999"))
    if fault == "revision":
        rows[0]["offer"]["revision"] = "0"*64
    if fault == "budget":
        queue.remaining = 0.
    for row, proof, events, _ in [first, first, second]:
        queue.forward_peer(snapshot(), row, proof, events, players, ASOF, 1.)
    assert len(scans) == int(fault != "budget")
    if fault == "late_lock":
        rows[1]["source_lock"] = at(20)
    prices = {} if fault == "no_pp" else {"prizepicks":{"fixture":True}}
    doc = dict(rows=rows, counts={}, research_prices=prices)
    queue.publish(doc, member.MAX_ROWS, 1 if fault == "bytes" else member.MAX_BYTES)
    expected = 2 if fault == "none" else int(fault in ("duplicate", "namesake", "revision"))
    assert doc["counts"].get("nhl_peers", 0) == expected
    assert ("nhl_peer" in rows[0]) == (fault == "none")
    assert ("nhl_peer" in rows[1]) == bool(expected)


@pytest.mark.parametrize("on, most", [("1", 23), ("0", 16)])
def test_the_whole_reader_keeps_every_one_of_a_full_slate(board, monkeypatch, on, most):
    """Live 2027-01-02: 23 offers, and the reader itself stopped collecting at 16 before the sender's limit was ever asked."""
    monkeypatch.setenv(nhl_peer.ROOM_SWITCH, on)
    root, raw, players = board
    extras = [forward(i) for i in range(23)]
    events = extras[0][2]
    players.extend(p for _, _, _, p in extras)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players))
    start = time.monotonic()
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: start))
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: start))
    queue, rows = pending(), deepcopy(raw[:60] + [x[0] for x in extras])
    mr.attach(root, "nhl", rows, ASOF, 8_000_000, 30, metrics={}, pending_hockey=queue, form_deadline=start+30, nhl_handoff={})
    assert [r for r, _ in queue.peers] == rows[60:60+most]

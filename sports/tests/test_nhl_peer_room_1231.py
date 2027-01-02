"""Reserve sealed UD identities in the PP spare-room check without changing publication."""
from copy import deepcopy
from datetime import timedelta
import time

import pytest

from offer_contracts import new_sports_prices as wire, nhl_peer
from sports.new_sports import identity, member, nhl_pending, price_options as prices
from sports.tests.test_nhl_peer_deadline_1231 import NOW, forward, seal
from sports.tests.test_nhl_pp_pending_room_1229 import pending_row


def issued(n, now=NOW, *, namesake=False):
    task = nhl_pending.Pending(now)
    task.position_links = {}
    inputs = [forward(i) for i in range(n)]
    players = [player for _, _, _, player in inputs]
    events = inputs[0][2]
    rows = [member._bare_row("nhl", r["row_id"], r["offer"], now) for r, *_ in inputs]
    if namesake:
        rows[1]["offer"]["player"] = rows[0]["offer"]["player"]
        rows[1]["offer"]["revision"] = seal(dict(rows[1]["offer"], identity_status="provider_only"))["revision"]
    at = member._iso(now)
    for row in rows:
        proof = identity.resolve(row["offer"], events, players, now=at)
        task.forward_peer(rows, row, proof, events, players, at, time.monotonic()+1)
    assert len(task.peers) == n
    feed = dict(state="ok", at=rows[0]["offer"]["observed_at"])
    return task, dict(sport="nhl", rows=rows, counts={}, feeds={wire.UD:feed})


@pytest.mark.parametrize("n", [1, 5, 16, 23, 32])
def test_peer_charge_and_publication_are_exact(n, monkeypatch):
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, "0")
    pending, doc = issued(n)
    pending.done = [pending_row(i) for i in range(3)]
    pending.position_forms = [(pending.done[0], ["form", ["packet"]])]
    need = sum(len(member._canon({"nhl_peer": packet})) for _, packet in pending.peers)
    forms = len(member._canon({"nhl_position_form": pending.position_forms[0][1]}))
    available = wire.MAX_WIRE + 16_384 + need + forms + sum(prices._size(r)+1 for r in pending.done)
    before = deepcopy(doc)
    tag = {}
    room = prices._nhl_size_room
    assert not room(available-1, pending, True, tag, doc, NOW)
    assert not room(available, pending, False, tag, doc, NOW)
    assert not room(available, pending, True, tag)
    assert tag == {} and doc == before
    assert room(available, pending, True, tag, doc, NOW) and tag == {"size_tail_1p":True}
    assert doc == before
    doc["research_prices"] = {wire.PP:tag}
    pending.publish(doc, 7000, available, priced_size=lambda d: wire.MAX_WIRE)
    assert doc["counts"]["nhl_peers"] == n and doc["counts"]["nhl_pending_logs"] == 3
    assert doc["counts"]["nhl_position_forms"] == 1
    assert doc["rows"][n:] == pending.done
    for r in doc["rows"][:n]:
        assert nhl_peer.read(r, NOW.timestamp()+179.99)
        assert not nhl_peer.read(r, NOW.timestamp()+180)


@pytest.mark.parametrize("case", [
    "bad", "repeat", "cut", "17", "unissued", "seal", "replaced", "new_price", "deleted", "duplicate",
    "late_lock", "quote", "no_feed", "old_feed", "expired", "link", "withdrawn", "already", "other_build",
    "same_athlete", "pending", "form", "disabled",
])
def test_invalid_or_unissued_peer_keeps_original_veto(case, monkeypatch):
    task, doc = issued(2, namesake=case == "same_athlete")
    now = NOW
    row, packet = task.peers[0]
    if case == "bad": task.peers[0] = object()
    if case == "repeat": task.peers[1] = task.peers[0]
    if case == "cut": task.peers.pop()
    if case == "17": task.peers.extend(task.peers[:1]*15)
    if case == "unissued": task._peer_seals.clear()
    if case == "seal": packet[0] = "a"*64
    if case == "replaced": doc["rows"][0] = deepcopy(row)
    if case == "new_price": row["offer"]["line"] = 2.5
    if case == "deleted": doc["rows"].pop(0)
    if case == "duplicate": doc["rows"].append(deepcopy(row))
    if case == "late_lock": doc["rows"].append(dict(deepcopy(row), source_lock=member._iso(NOW)))
    if case == "quote": row["quote"]["fresh"] = False
    if case == "no_feed": doc["feeds"][wire.UD]["state"] = "unavailable"
    if case == "old_feed": doc["feeds"][wire.UD]["at"] = member._iso(NOW)
    if case == "expired": now = task.now = NOW + timedelta(seconds=180)
    if case == "link": row["link"] = {}
    if case == "withdrawn": task.position_links = None
    if case == "already": row["nhl_peer"] = packet
    if case == "other_build": now += timedelta(seconds=1)
    if case == "pending": task.done = [dict(row, research_log={"games":[1]})]
    if case == "form": task.position_forms = [(row, ["form", ["packet"]])]
    if case == "disabled": monkeypatch.setenv("SPORTS_NHL_PP_PENDING_ROOM_1229", "0")
    tag = {}
    assert not prices._nhl_size_room(9_000_000, task, True, tag, doc, now)
    assert not tag


@pytest.mark.parametrize("on, most", [("1", 32), ("0", 16)])
def test_a_full_slate_sends_every_offer_it_has_room_for(monkeypatch, on, most):
    monkeypatch.setenv(nhl_peer.ROOM_SWITCH, on)
    task = nhl_pending.Pending(NOW)
    task.position_links, task.remaining = {}, 60.       # the time limit has its own tests
    inputs = [forward(i) for i in range(40)]
    players, events = [p for _, _, _, p in inputs], inputs[0][2]
    rows = [member._bare_row("nhl", r["row_id"], r["offer"], NOW) for r, *_ in inputs]
    at = member._iso(NOW)
    for row in rows:
        task.forward_peer(rows, row, identity.resolve(row["offer"], events, players, now=at), events, players, at,
                          time.monotonic() + 60)
    assert [r for r, _ in task.peers] == rows[:most]

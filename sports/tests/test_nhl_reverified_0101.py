"""Exact UD price, expired model. Only currently observed NHL boxes can supply comparisons."""
from copy import deepcopy
import hashlib
import json
import time

import pytest

from sports.new_sports import forecast, identity, member, nhl_pending, shadow, underdog
from sports.tests.test_nhl_exact_1226 import SOURCE
from sports.tests.test_nhl_pending_form_1226 import ASOF, NEXT, NOW, UD, at, facts


def case(stat="goals", title="Anytime Goalscorer"):
    _, receipt, events, players, boxes = facts()
    raw = json.loads((SOURCE / "ud_nhl.json").read_text(encoding="utf8"))
    raw["games"][0]["scheduled_at"] = NEXT
    item = raw["over_under_lines"][0]
    item["over_under"]["appearance_stat"].update(stat=stat, display_stat=title)
    item.update(stat_value=.5, updated_at=at(-12001))
    item["options"] = item["options"][:1]
    old, = underdog.parse(raw, "nhl", at(-12000))["offers"]
    offer, = underdog.parse(raw, "nhl", at(-2))["offers"]
    events[0].update(id="nhl:nhl:2025020900", observed_at=at(-12100))
    events[0]["teams"] = [dict(id=i, aliases=[t]) for i, t in zip((26, 28), offer["teams"])]
    players[0].update(id="nhl:nhl:8484801", name=offer["player"], role="C", team_id=28, observed_at=at(-12100))
    made = at(-11995)
    proof = identity.resolve(old, events, players, now=made)
    assert proof["resolved"]
    quote, digest, known = forecast.quote_of(old, made)
    receipt.update(offer_id=old["offer_id"], market=old["stat"], line=.5, identity=proof, player_id=proof["player_id"],
                   event_id=proof["event_id"], forecast_at=made, captured_at=at(-11994),
                   quote=quote, quote_hash=digest, quote_known_at=known)
    receipt["shadow"]["offer"] = {k: old.get(k) for k in shadow.OFFER_KEYS}
    events[0]["observed_at"] = players[0]["observed_at"] = at(-30)
    boxes[0].update(player_id=proof["player_id"], team=28, opponent=26)
    boxes[0]["context"].update(position="C", opponent_id=26)
    boxes[0]["stats"].update(goals=1, assists=2, shots_on_goal=4, points=3, blocked_shots=0)
    boxes[0]["_revision"] = hashlib.sha256(json.dumps(boxes[0], sort_keys=True).encode()).hexdigest()
    assert member.join_problem(offer, receipt, NOW) is None
    return offer, receipt, events, players, boxes


def staged(data):
    offer, receipt, *_ = data
    task = nhl_pending.Pending(NOW)
    task.game_proofs = object()  # no game_proofs.observe call on the comparison path
    rid = member.row_id("nhl", UD, offer["offer_id"])
    task.stage_stale(rid, offer, receipt)
    assert not task.n and not task.wait and not task.done
    return task, rid


def run(data):
    task, rid = staged(data)
    offer, receipt, events, players, boxes = data
    stop = time.monotonic() + 1
    task.observe(receipt["player_id"], boxes, events, players, ASOF, {}, stop)
    assert not task.reverified and not task.done
    task.finish_stale(stop)
    assert not task.has_stale and not task._pages and not task.done and not task.wait
    return task.reverified.get(rid)


@pytest.mark.parametrize("stat,title,value", [
    ("goals", "Anytime Goalscorer", 1), ("assists", "Assists", 2), ("points", "Points", 3),
    ("shots", "Shots on Goal", 4), ("blocked_shots", "Blocked Shots", 0),
])
def test_rechecked_boxes_only_and_no_normal_outputs(stat, title, value):
    from offer_contracts import nhl_reverified as wire
    data = case(stat, title)
    original = deepcopy(data)
    offer, receipt, _, _, boxes = data
    packet = run(data)
    assert packet and data == original
    row = member._bare_row("nhl", member.row_id("nhl", UD, offer["offer_id"]), offer, NOW, pending=True)
    log, _, _ = wire.checked(row, packet, ASOF, offer["observed_at"], NOW.timestamp())
    assert log["games"] == [[boxes[0]["event_id"], boxes[0]["start"], 26, value]]
    assert log["player_id"] == receipt["player_id"] and log["event_id"] == receipt["event_id"]
    assert log["stat"] == offer["stat"] and log["scope"] == "full_game"


@pytest.mark.parametrize("fault", [
    "repriced", "revision", "captured", "wrong_offer", "wrong_label", "refusal", "quote_hash",
    "team", "skater", "role", "ambiguous", "inferred", "start", "roster_clock", "foreign",
    "missing_revision", "late", "unplayed", "period", "other_stat", "duplicate", "current", "dnp",
])
def test_failed_checks_cannot_supply_games(fault):
    data = case()
    o, receipt, events, players, boxes = data
    if fault == "repriced": o["sides"]["over"]["multiplier"] += 1
    if fault == "revision": o["revision"] = "b" * 64
    if fault == "captured": receipt["captured_at"] = at(-1)
    if fault == "wrong_offer": receipt["shadow"]["offer"]["event_id"] = "nhl:underdog:55"
    if fault == "wrong_label": o["label"] = "First Goalscorer"
    if fault == "refusal": receipt["status"] = "refused"
    if fault == "quote_hash": receipt["quote_hash"] = "0" * 64
    if fault == "team": players[0]["team_id"] = 26
    if fault == "skater": players[0]["id"] = "nhl:nhl:8484002"
    if fault == "role": players[0]["role"] = "L"
    if fault == "ambiguous": players.append(players[0].copy())
    if fault == "inferred": players[0]["roster_basis"] = ["not_current"]
    if fault == "start": events[0]["start"] = at(150)
    if fault == "roster_clock": players[0]["observed_at"] = at(-21599)
    if fault == "foreign": boxes[0]["player_id"] = "nhl:nhl:8484002"
    if fault == "missing_revision": boxes[0].pop("_revision")
    if fault == "late": boxes[0]["known_at"] = at(1)
    if fault == "unplayed": boxes[0]["context"]["completed"] = False
    if fault == "dnp": boxes[0]["context"]["did_not_play"] = True
    if fault == "period": boxes[0]["scope"] = "first_period"
    if fault == "other_stat": boxes[0]["stats"].pop("goals")
    if fault == "duplicate": boxes.append(boxes[0].copy())
    if fault == "current": boxes[0]["event_id"] = events[0]["id"]
    assert run(data) is None


@pytest.mark.parametrize("reason", ["never_seen", "warm", "late_read", "late_finish", "spent", "slow_issue",
                                    "old_cutoff", "offer_clock_changed", "oversized"])
def test_no_extra_reads_and_no_late_packets(monkeypatch, reason):
    from sports.new_sports import nhl_reverified
    data = case()
    task, _ = staged(data)
    assert task.has_stale
    offer, receipt, events, players, boxes = data
    end = time.monotonic() + 1
    if reason == "oversized": boxes *= 41
    if reason != "never_seen":
        task.observe(receipt["player_id"], boxes, events, players, at(-1) if reason == "old_cutoff" else ASOF, {},
                     0 if reason == "late_read" else end, primary=reason != "warm")
    if reason == "offer_clock_changed": offer["observed_at"] = at(-1)
    if reason in ("old_cutoff", "oversized", "late_read", "warm"): assert not task._pages
    if reason == "spent": task.remaining = 0
    if reason == "slow_issue":
        def slow(*args):
            monkeypatch.setattr(nhl_pending, "perf_counter", lambda: 1e15)
            return ["late"]
        monkeypatch.setattr(nhl_reverified, "issue", slow)
    task.finish_stale(0 if reason == "late_finish" else end)
    assert not task.reverified and not task._pages and not task.has_stale


def test_checks_are_capped_and_never_schedule_work(monkeypatch):
    from sports.new_sports import nhl_reverified
    task = nhl_pending.Pending(NOW)
    calls = []
    def bind(rid, *_):
        calls.append(rid)
        return (rid,)
    monkeypatch.setattr(nhl_reverified, "binding", bind)
    for i in range(66):
        task.stage_stale(i, {}, {"player_id": i})
    assert calls == list(range(64)) and len(task._stale) == 64
    assert task.remaining == .08 and not task.wait and not task.n
    task.finish_stale(time.monotonic() + 1)
    assert not task.has_stale and not task.reverified and not task._pages

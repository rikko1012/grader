"""Two fresh prices for one player. Use the true UD parser and trimmed shadow fields."""
import json
import time

import pytest

from sports.new_sports import identity, member, shadow, underdog
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_exact_1226 import SOURCE
from sports.tests.test_nhl_pending_form_1226 import ASOF, NEXT, NOW, UD, at, facts


def _attempt(*, official="L", current="L", book="C", original="C", fault=None):
    _, receipt, events, players, boxes = facts()
    src = json.loads((SOURCE / "ud_nhl.json").read_text(encoding="utf8"))
    src["players"][0].update(position_name=original)
    src["games"][0]["scheduled_at"] = NEXT
    item = src["over_under_lines"][0]
    item["over_under"]["appearance_stat"].update(stat="goals", display_stat="Anytime Goalscorer")
    item.update(stat_value=.5, updated_at=at(-121))
    old, = underdog.parse(src, "nhl", at(-120))["offers"]
    item["options"][0]["payout_multiplier"] = 2.1
    item["updated_at"] = at(-3)
    src["players"][0]["position_name"] = book
    offer, = underdog.parse(src, "nhl", at(-2))["offers"]
    assert old["sides"] != offer["sides"]
    players[0].update(name=old["player"], role=official)
    boxes[0]["context"]["position"] = official
    for team, key in zip(events[0]["teams"], ("team", "opponent")):
        team["aliases"] = [old[key]]
    proof = identity.resolve(old, events, players, now=at(-115))
    assert proof["resolved"]
    receipt.update(offer_id=old["offer_id"], line=.5, identity=proof)
    receipt["quote"].update({k: old[k] for k in receipt["quote"] if k != "fresh"})
    receipt["shadow"]["offer"] = {k: old.get(k) for k in shadow.OFFER_KEYS}
    assert member.join_problem(receipt["shadow"]["offer"], receipt, NOW) is None
    players[0]["role"] = current
    if fault == "role": offer["role"] = "RW"
    if fault == "label": offer["label"] = "First Goalscorer"
    if fault == "team": offer["team_name"] = "Unrelated Team"
    if fault == "id": offer["player_id"] = "nhl:underdog:121de35d-d4f0-4ca1-a801-8bed7807c99d"
    if fault == "old_revision":
        receipt["shadow"]["offer"]["revision"] = receipt["quote"]["revision"] = "b"*64
    if fault == "revision": offer["revision"] = "d"*64
    if fault == "version": receipt["version"] = "archived"
    if fault == "clock": offer["observed_at"] = at(-115)
    if fault == "roster": players[0]["id"] = "nhl:nhl:60"
    if fault == "stale": players[0]["observed_at"] = at(-21590)
    if fault == "event": events[0]["id"] = "nhl:nhl:555"
    if fault == "foreign": boxes[0]["player_id"] = "nhl:nhl:60"
    if fault == "unplayed": boxes[0]["context"]["completed"] = False
    task = Pending(NOW)
    task.stage(member.row_id("nhl", UD, offer["offer_id"]), offer, receipt)
    task.observe("nhl:nhl:4", boxes, events, players, ASOF, {}, time.monotonic() + .5)
    doc = {"rows": [], "counts": {}}
    task.publish(doc, 10, 20000)
    return doc["rows"]


def test_priced_again_with_stable_forward_proof_only_keeps_results():
    row, = _attempt()
    assert row["research_log"]["games"][0][3] == 1
    assert set(row) == {"row_id", "no_forecast", "offer", "quote", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"


@pytest.mark.parametrize("change", [
    dict(official="D", current="D"), dict(official="G", current="G"),
    dict(current="R"), dict(official="C"), dict(official="R"),
    dict(original="D", book="D"), dict(original="RW"),
    dict(original="G", book="G"), dict(original="LW", book="C"),
])
def test_hockey_pending_rejects_role_migration(change):
    assert not _attempt(**change)


@pytest.mark.parametrize("fault", [
    "role", "label", "team", "id", "old_revision", "revision", "version", "clock",
    "roster", "stale", "event", "foreign", "unplayed",
])
def test_pending_role_exception_still_requires_all_guards(fault):
    assert not _attempt(fault=fault)

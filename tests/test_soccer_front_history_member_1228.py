"""Verify the extra soccer history reaches cards and ages out without funding slips."""
from datetime import datetime, timezone
from types import SimpleNamespace
import hashlib
import json

import pytest
import grade_every as g
import history_point
import workspace_api as api
import workspace_expansion as web
from offer_contracts import expansion_context
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_own_form_1228 import soccer_doc


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    g.reset()
    yield
    g.reset()


def front(soccer, monkeypatch, n=8):
    q, now, build = soccer_doc(soccer, monkeypatch)
    doc = soccer[0]
    fields, rungs = doc["pp_ladder"]["extra"][0]
    doc["research"].pop(web._key(fields))
    fields.update(competition_code="eng.1", label="Fouls", stat="fouls")
    for row in rungs:
        kind, line, mask, native, _ = row
        sides = {key:{"multiplier":None} for key, bit in (("over",1),("under",2)) if mask & bit}
        offer = dict(fields, offer_id=native, variant=kind, line=line, sides=sides,
                     identity_status="provider_only", forecast=None)
        row[-1] = hashlib.sha256(json.dumps(offer, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    q.pop("scope_rule")
    q["fixture_binding"] = expansion_context.binding(fields)
    q["games"] = q["games"][:n]
    q["point"] = history_point.estimate([(a["event_id"],a["date"],a["value"]) for a in q["games"]],
                                         q["identity"]["event_id"], before=q["checked_at"])
    doc["pp_ladder"]["alternate_history"] = {web._key(fields): q}
    return q, now, build


@pytest.mark.parametrize("units", ["0","1"])
def test_soccer_league_cards_keep_real_prices_and_zero_units(soccer, monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    q, now, build = front(soccer, monkeypatch)
    snap, board = build()
    base, alt = board["records"]
    assert alt["point_estimate"]["projection"] == q["point"]["projection"]
    assert alt["history"]["verified_regulation"] and alt["history"]["l5"]["n"] == 5
    assert alt["market"]["stat"] == "fouls" and base["market"]["stat"] == "shots"
    assert not base.get("point_estimate")
    srv = SimpleNamespace(shared=lambda key, fn, **kwargs:fn())
    rid = alt["offer"]["offer_id"]
    code, card = api._line_for(srv,"soccer","prizepicks",rid)
    assert code == 200
    card = json.loads(card)
    assert not card.get("forecast")
    shown = json.loads(g.board_body("soccer",json.dumps(board).encode()))["records"][-1]
    for rec in (g.view(alt), shown, g.member_row("soccer",card["record"])):
        s = rec["scout"]
        assert s["projection"] == q["point"]["projection"] and s["model_grade"]
        assert s.get("grade") is None and s["units"] == 0 and not rec["slip_ok"]
        assert not g.for_slips("soccer", [rec])[0]["slip_ok"]
        assert s["alternate_until"] == now+298
        assert not g.view(rec, now=now+298)["scout"].get("model_grade")


@pytest.mark.parametrize("n", [2,3,4])
def test_short_sample_only_displays_verified_form(soccer, monkeypatch, n):
    q, now, build = front(soccer, monkeypatch, n)
    _, board = build()
    shown = g.view(board["records"][-1], now=now)
    s = shown["scout"]
    assert not s.get("units") and not s.get("model_grade") and not s.get("p_side")
    if n >= 3:
        assert shown["point_estimate"]["n"] == n and s["alternate_until"] == now+298
        assert not g.view(shown, now=now+298).get("point_estimate")
    else:
        assert "point_estimate" not in shown


@pytest.mark.parametrize("bad", ["old", "future", "tampered", "known_late", "role", "contest", "comp",
                                 "cup", "kickoff", "opponent", "game", "player", "empty", "malformed"])
def test_wrong_or_incomplete_context_cannot_license_a_point(soccer, monkeypatch, bad):
    q, now, build = front(soccer, monkeypatch)
    def stamp(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()
    if bad == "old": q.update(checked_at=stamp(now-600))
    if bad == "future": q.update(checked_at=stamp(now+1))
    if bad == "tampered": q["point"]["projection"] += 1
    if bad == "known_late": q["games"][0]["known_at"] = stamp(now)
    if bad == "role": q.update(fixture_binding="changed")
    if bad == "contest": q["event"]["event_id"] += "1"
    if bad == "comp": q["identity"]["competition"] = "eng.2"
    if bad == "cup": q.update(scope_rule={"version":"sg-scope-1","extra_time":"possible"})
    if bad == "kickoff": q["event"].update(start=stamp(now+3500))
    if bad == "opponent": q["fixture_binding"] = None
    if bad == "game": q["games"][0]["event_id"] = "soccer:espn:eng.2:1:1"
    if bad == "player": q["identity"]["player_id"] = None
    if bad == "empty": q.update(games=[])
    if bad == "malformed": q.clear()
    _, board = build()
    assert len(board["records"]) == 2
    shown = g.view(board["records"][-1])
    assert not shown.get("point_estimate") and not shown["scout"].get("p_side")
    assert not shown["slip_ok"]


def test_log_lifetime_may_end_before_the_quote(soccer,monkeypatch):
    q, now, build = front(soccer,monkeypatch)
    q.update(checked_at=datetime.fromtimestamp(now-598, timezone.utc).isoformat())
    _, board = build()
    shown = g.view(board["records"][-1])
    assert shown["scout"]["alternate_until"] == now+2 < shown["inventory_until"]
    assert not g.view(shown, now=now+2).get("point_estimate")

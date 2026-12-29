"""Withheld soccer probabilities never enter the independent history estimate."""
from copy import deepcopy
import json

import pytest

import grade_every as grades
import history_point
from offer_contracts import expansion_reliability as rel
from tests.test_soccer_prior_form_1228 import fixture, _bind, soccer  # noqa: F401


def held(soccer, monkeypatch, stat="shots", label="Shots"):
    monkeypatch.setenv("EXPANSION_RELIABILITY", "1")
    r, o, q, f, now = fixture(soccer, monkeypatch, stat, label)
    rule = dict(version="sg-scope-1", extra_time="none", basis="stage_draws",
                stage="regular-season", stage_type="11")
    q["scope_rule"].update(rule)
    f.update(history_scope="regulation", scope_rule=rule, side="under", projection=3.25,
             model_version=rel.COUNT, p_side=.9, p_under=.9, p_over=.1, p_push=0, grade="A", units=1)
    return r, o, q, f, now


@pytest.mark.parametrize("stat,label", [("shots", "Shots"), ("passes_attempted", "Passes Attempted"),
                                       ("clearances", "Clearances")])
@pytest.mark.parametrize("units", ["0", "1"])
def test_publish_regulation_proof_only(soccer, monkeypatch, stat, label, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    r, o, q, f, now = held(soccer, monkeypatch, stat, label)
    saved = deepcopy(f)
    published = rel.publication({"forecasts": {"k": f}})["forecasts"]["k"]
    assert rel.protected(published) and published.get("scope_rule") == f["scope_rule"]
    assert f == saved and published["id"] == f["id"] and published["units"] == 0
    assert not set(rel.PROBS).intersection(published) and published["grade"] == "Lean"
    _bind(r, o, q, published, now)
    wire = json.dumps({"records":[r]}).encode()
    shown, = json.loads(grades.build("soccer", wire, now=now)[0])["records"]
    assert shown["point_estimate"] == q["point"] and not shown["slip_ok"]
    assert shown["research_only"] and grades._form(shown) is None
    s = shown["scout"]
    assert s["units"] == s["units_model"] == 0
    assert all(s.get(k) is None for k in (*rel.PROBS, "projection", "side", "grade"))
    assert "point_estimate" not in grades.view(shown, now=s["alternate_until"])


@pytest.mark.parametrize("bad", ["extra_time", "scope", "crosses", "nested", "sub", "unbound", "empty",
                                 "bad_rev", "late", "other_game", "stage", "fraction", "player", "stat", "zero"])
def test_reject_inexact_or_unsafe_receipts(soccer, monkeypatch, bad):
    r, o, q, f, now = held(soccer, monkeypatch)
    game = q["games"][1]
    if bad == "extra_time":
        f["scope_rule"]["extra_time"] = "possible"
    elif bad == "scope":
        f["settlement_scope"] = "full_game"
    elif bad == "crosses":
        f["stat"] = "crosses"
    elif bad == "nested":
        f["scope_rule"]["p_side"] = .9
    elif bad == "sub":
        game["starter"] = "no"
    elif bad == "unbound":
        q.pop("fixture_binding")
    elif bad == "empty":
        f.pop("scope_rule")
    elif bad == "bad_rev":
        f["offer_revision"] = "changed"
    elif bad == "late":
        game["known_at"] = o["start"]
    elif bad == "other_game":
        game["event_id"] = "soccer:espn:esp.1:2:2"
    elif bad == "stage":
        q["scope_rule"]["stage_type"] = "12"
    elif bad == "fraction":
        game["value"] = .5
    elif bad == "player":
        game["player_id"] = "soccer:player:espn:333"
    elif bad == "stat":
        game["stat"] = "clearances"
    elif bad == "zero":
        game["zero_filled"] = True
    q["point"] = history_point.estimate([(g["event_id"], g["date"], g["value"]) for g in q["games"]],
                                        q["identity"]["event_id"], before=q["checked_at"])
    public = rel.member_copy(f)
    assert rel.protected(public)
    if bad in ("extra_time", "scope", "crosses", "nested", "empty"):
        assert "scope_rule" not in public
    assert not rel.protected(dict(public, scope_rule={"nested": f}))
    _bind(r, o, q, public, now)
    assert "soccer_form" not in r

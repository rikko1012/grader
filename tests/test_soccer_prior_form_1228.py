"""A real first-issue hold and a separate recent player log have different jobs."""
from copy import deepcopy
import json

import pytest

import grade_every as grades
import soccer_form
import workspace_expansion as web
from offer_contracts import expansion_context
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_own_form_1228 import soccer_doc


def fixture(soccer, monkeypatch):
    q, now, _ = soccer_doc(soccer, monkeypatch)
    offer = deepcopy(soccer[0]["offers"][0])
    offer.update(stat="saves", label="Goalie Saves", role="Goalkeeper", revision="a"*64,
                 player_id="soccer:prizepicks:102", player="Test Keeper")
    q.update(stats_complete=True, fixture_binding=expansion_context.binding(offer))
    q["event"]["start"] = offer["start"]
    r = web._record(offer, q)
    r.update(slip_ok=False, research_only=True)
    f = dict(offer, id="b"*64, sample=0, settlement_scope="regulation", identity=q["identity"].copy(),
             scope_rule=q["scope_rule"].copy(), made_at=q["checked_at"], offer_revision=offer["revision"])
    r["scout"].update(chance_withheld=True, read_rev=f["id"], model_version="expansion-count-predictive-v1.1",
                      forecast_at=f["made_at"], grade="Lean", side="under", units=0, projection=3.25,
                      hold=dict(short="Model used 0 past games", reason="No player games in the first forecast."))
    return r, offer, q, f, now


def _bind(r, o, q, f, now):
    soccer_form.bind(r, o, q, f, web.member_games(q), o["observed_at"], now, web.PUBLICATION_FRESH_S)


@pytest.mark.parametrize("units", ["1","0"])
def test_held_point_is_not_a_probability(soccer, monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    r, o, q, f, now = fixture(soccer, monkeypatch)
    baseline = grades.view(deepcopy(r), now=now)
    _bind(r, o, q, f, now)
    assert "point_estimate" not in r and grades._form(r) is None
    receipts = json.dumps({"records":[r]}).encode()
    shown, = json.loads(grades.build("soccer", receipts, now=now)[0])["records"]
    assert shown["point_estimate"] == q["point"]
    assert grades._form(shown) is None
    s = shown["scout"]
    assert (s["units"], s["grade"], s["side"], s["p_side"], s["projection"]) == (0,None,None,None,None)
    assert shown["research_only"] and not shown["slip_ok"]
    assert grades.view(shown, now=now+1) == shown
    assert grades.view(shown, now=s["alternate_until"]) == baseline
    assert grades.view(r, now=now-.1) == baseline
    for key, field, value in (("offer","revision","new"), ("player","id","other"), ("event","status","cancelled"),
                              ("market","stat","goals"), ("event","lock_utc",o["observed_at"])):
        rec = deepcopy(shown)
        rec[key][field] = value
        assert "point_estimate" not in grades.view(rec, now=now)
    assert not grades.view(dict(shown, stale=True),now=now).get("point_estimate")
    clean = deepcopy(shown)
    for k in ("soccer_form","history_until","point_estimate"):
        clean.pop(k)
    clean["scout"].pop("alternate_until")
    assert clean == baseline


@pytest.mark.parametrize("case", [
    "late", "different", "scope", "sub", "future", "stale", "signal", "zero", "mixed",
    "duplicate", "one_way", "bad_value", "late_lock", "revision", "clock", "incomplete", "other_role",
])
def test_unverified_log_cannot_supply_a_point(soccer, monkeypatch, case):
    r,o,q,f,now = fixture(soccer,monkeypatch)
    if case == "late": q["games"][1]["known_at"] = o["start"]
    if case == "different": q["identity"]["player_id"] = "soccer:player:espn:123"
    if case == "scope": q["scope_rule"]["extra_time"] = "possible"
    if case == "sub": q["context_rows"] = [dict(q["identity"], starter="no")]
    if case == "future": q["checked_at"] = o["start"]
    if case == "stale": now += 300
    if case == "signal": f["sample"] = 2
    if case == "zero": q["games"][0]["zero_filled"] = True
    if case == "mixed": q["games"][0]["stat"] = "shots"
    if case == "duplicate": q["games"][0]["event_id"] = q["games"][1]["event_id"]
    if case == "one_way": r["offer"]["under"]["offered"] = False
    if case == "bad_value": q["point"]["projection"] += 1
    if case == "late_lock": r["event"]["lock_utc"] = o["observed_at"]
    if case == "revision": f["offer_revision"] = "x"
    if case == "clock": q["event"]["start"] = q["checked_at"]
    if case == "incomplete": q["stats_complete"] = False
    if case == "other_role": o["role"] = "Midfielder"
    _bind(r,o,q,f,now)
    assert "soccer_form" not in r

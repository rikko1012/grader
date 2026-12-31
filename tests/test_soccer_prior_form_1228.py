"""A real first-issue hold and a separate recent player log have different jobs."""
from copy import deepcopy
import json

import pytest

import grade_every as grades
import soccer_form
import history_point
import workspace_expansion as web
from offer_contracts import expansion_context
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_own_form_1228 import soccer_doc


def fixture(soccer, monkeypatch, stat="saves", label="Goalie Saves"):
    q, now, _ = soccer_doc(soccer, monkeypatch)
    offer = deepcopy(soccer[0]["offers"][0])
    offer.update(stat=stat, label=label, role="Goalkeeper" if stat == "saves" else "Defender",
                 revision="a"*64, player_id="soccer:prizepicks:102", player="Test Player")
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


_FIELD_COUNTS = [("passes_attempted", "Passes Attempted"), ("shots", "Shots")]


@pytest.mark.parametrize("stat,label", [("saves", "Goalie Saves"), *_FIELD_COUNTS])
@pytest.mark.parametrize("units", ["1","0"])
def test_held_point_is_not_a_probability(soccer, monkeypatch, units, stat, label):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    r, o, q, f, now = fixture(soccer, monkeypatch, stat, label)
    baseline = grades.view(deepcopy(r), now=now)
    _bind(r, o, q, f, now)
    assert "point_estimate" not in r and grades._form(r) is None
    receipts = json.dumps({"records":[r]}).encode()
    shown, = json.loads(grades.build("soccer", receipts, now=now)[0])["records"]
    assert shown["point_estimate"] == q["point"]
    assert grades._form(shown) is None
    s = shown["scout"]
    assert (s["units"], s["grade"], s["side"], s["p_side"], s["projection"]) == (0,None,None,None,None)
    assert s["units_model"] == 0 and s.get("p_over") is None and s.get("p_under") is None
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


@pytest.mark.parametrize("stat,label", _FIELD_COUNTS)
@pytest.mark.parametrize("bad", ["fraction", "player", "label", "scope", "zero", "clock", "other_stat"])
def test_field_count_needs_an_exact_regulation_log(soccer, monkeypatch, stat, label, bad):
    r, o, q, f, now = fixture(soccer, monkeypatch, stat, label)
    game = q["games"][0]
    if bad == "fraction":
        # Even a matching weighted estimate cannot make a fractional count possible.
        game["value"] = 1.5
        q["point"] = history_point.estimate(
            [(g["event_id"], g["date"], g["value"]) for g in q["games"]],
            q["identity"]["event_id"], before=q["checked_at"])
        assert q["point"]
    elif bad == "player":
        game["player_id"] = "soccer:player:espn:999"
    elif bad == "label":
        o["label"] = r["market"]["stat_label"] = "Shots on Target"
    elif bad == "scope":
        f.pop("scope_rule")
    elif bad == "zero":
        game["zero_filled"] = True
    elif bad == "clock":
        r["event"]["start_utc"] = q["checked_at"]
    elif bad == "other_stat":
        game["stat"] = "shots_on_target"
    _bind(r, o, q, f, now)
    assert "soccer_form" not in r and "point_estimate" not in grades.view(r, now=now)


def test_the_card_finds_its_own_row_for_lineups_and_box_scores(soccer, monkeypatch):
    """The served row carries the end of its own form; the snapshot keeps it inside the form. The card's research must find the row by
    the identity it was served with (SOC-2, Dec 31, 2026), and never another end, revision or player."""
    import player_research as pr
    r, o, q, f, now = fixture(soccer, monkeypatch)
    _bind(r, o, q, f, now)
    snap = {"index": {(r["offer"]["platform"], r["offer"]["offer_id"]): dict(rec=r, offer=o, research=q, forecast=f)}}
    shown = grades.view(r, now=now)
    ident = pr.identity(shown)
    assert ident["history_until"] and pr.bound(snap, ident) is snap["index"][(ident["book"], ident["id"])]
    assert not pr.bound(snap, dict(ident, history_until=ident["history_until"] + 1))
    assert not pr.bound(snap, dict(ident, revision="other")) and not pr.bound(snap, dict(ident, player="other"))
    plain = pr.identity(grades.view(r, now=shown["history_until"]))
    assert "history_until" not in plain and pr.bound(snap, plain)
    bare = {k: v for k, v in r.items() if k != "soccer_form"}
    assert not pr.bound({"index": {(ident["book"], ident["id"]): {"rec": json.dumps(bare)}}}, ident)

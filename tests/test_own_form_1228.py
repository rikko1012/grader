"""Exercise actual member adapters, both stake behaviors and the live-clock cache."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

import grade_every as grades
import history_point
import workspace_expansion as web
from offer_contracts import expansion_context
from tests.test_tennis_player_log_1226 import data as singles  # noqa: F401
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401


def document(singles, monkeypatch, values=(23, 25, 26, 12, 28, 19, 27, 30)):
    o, proof, now, at = singles
    o.update(teams=[o["team"],o["opponent"]])
    proof["binding"] = expansion_context.binding(o)
    proof["games"] = [dict(proof["games"][0], value=x, date=at(-86400*i),
                           known_at=at(-86400*i+3600), event_id=f"atp:espn:atp:339-2026:{12500+i}")
                      for i,x in enumerate(values, 1)]
    facts = dict(identity=None, scope="full_game", games=[], fixture_binding=proof["binding"],
                 checked_at=at(-9), athlete_log=proof)
    doc = dict(offers=[o], research={web._key(o):facts}, research_at=at(-4), built_at=at(-2),
               forecasts={}, sport="tennis", sources={"prizepicks":dict(ok=True, checked_at=at(-5))})
    monkeypatch.setattr(web, "_current_document", lambda *args, **k: (doc, False))
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    return doc


def copies():
    code, body = web._build(None, "tennis")
    assert code == 200
    row, = json.loads(grades.build("tennis", body)[0])["records"]
    rid = row["offer"]["offer_id"]
    code, card = web.line_doc(None, "tennis", "prizepicks", rid)
    assert code == 200
    raw = json.dumps(card, separators=(",", ":")).encode()
    return row, json.loads(grades.card_body("tennis", "prizepicks", rid, raw)), raw


@pytest.mark.parametrize("units", ["0", "1"])
def test_form_is_specific_to_athlete_and_cutoff_not_an_entry(singles, monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    doc = document(singles, monkeypatch)
    row, card, raw = copies()
    assert row["scout"] == card["record"]["scout"]
    s = row["scout"]
    assert s["side"] == "over" and s["model_grade"] == grades.letter("tennis", .625, 1.)
    assert s["p_side"] == .625 and s["p_push"] == 0 and s["p_under"] == .375
    assert s["grade"] is None and s["units"] == s["units_model"] == 0
    assert s["projection"] == round(history_point.weighted([23,25,26,12,28,19,27,30]),2)
    assert not row["slip_ok"] and not card["forecast"] and "Recent form" in card["history"]["research_note"]
    assert row["event"]["id_kind"] == "prizepicks"
    raw_rec = next(iter(web._SNAP["tennis"]["index"].values()))["rec"]
    assert "form_projection" not in raw_rec and not raw_rec["scout"]["side"] and not raw_rec["slip_ok"]
    assert not doc["forecasts"]
    monkeypatch.setattr(grades.time, "time", lambda: s["alternate_until"])
    clean = json.loads(grades.card_body("tennis", "prizepicks", row["offer"]["offer_id"], raw))["record"]
    assert not clean.get("point_estimate") and not clean["scout"].get("model_grade")
    assert clean["scout"]["p_side"] is None and clean["scout"]["projection"] is None


@pytest.mark.parametrize("key,field,change", [
    ("offer", "line", 21.5), ("offer", "revision", "moved"), ("offer", "platform", "underdog"),
    ("offer", "over", {"offered":False}), ("player", "opponent", "Different Person"),
    ("event", "status", "live"), ("event", "lock_utc", "2020-01-01T00:00:00Z"),
    ("market", "period", "set1"), ("market", "stat", "games_won"),
    ("form_projection", "under", 16), ("form_projection", "until", float("nan")),
    ("scout", "chance_withheld", True),
])
def test_changes_void_the_receipt(singles, monkeypatch, key, field, change):
    document(singles, monkeypatch)
    row, _, _ = copies()
    assert row["scout"].get("model_grade")
    row[key][field] = change
    out = grades.view(row)
    assert out["scout"]["p_side"] is None and "form_projection" not in out and not out.get("slip_ok")


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("line", [23, 23.0, 22.5])
def test_tennis_exact_key_tracks_the_wire_and_preserves_pushes(singles, monkeypatch, units, line):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    singles[0]["line"] = line
    document(singles, monkeypatch)
    row, card, _ = copies()
    assert row["key"].split("|")[-1] == str(line)
    sc = row["scout"]
    assert sc["projection"] == round(history_point.weighted([23,25,26,12,28,19,27,30]),2)
    assert sc["p_push"] == (1/8 if line == 23 else 0)
    assert sc["side"] == "over" and sc["p_side"] == (.6 if line == 23 else .625)
    assert sc == card["record"]["scout"] and sc["units"] == sc["units_model"] == 0
    assert not row["slip_ok"] and not card["forecast"]
    # A key from another publication or a formatted near-match is never a receipt.
    for suffix in ("23.00", "23.00001", "2.3e1", "23.5"):
        moved = deepcopy(row)
        moved["key"] = row["key"].rsplit("|",1)[0] + "|" + suffix
        assert grades.view(moved)["scout"]["projection"] is None


def test_ties_and_known_nondecision_rules(singles, monkeypatch):
    doc = document(singles, monkeypatch, values=(24,25,23,18,22,14))
    row, _, _ = copies()
    assert row["scout"]["projection"] is not None and row["scout"]["side"] is None
    assert not row["scout"].get("model_grade")
    doc["sources"]["prizepicks"]["carried"] = True
    doc["sources"]["prizepicks"]["ok"] = False
    _, body = web._build(None, "tennis")
    assert b"form_projection" not in body


def soccer_doc(soccer, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    doc, now, build = soccer
    offer = doc["pp_ladder"]["extra"][0][0]
    research = doc["research"][web._key(offer)]
    ident = research["identity"]
    eid = "soccer:espn:eng.1:441:441"
    ident.update(event_id=eid, player_id="soccer:player:espn:102")
    research["event"].update(event_id=eid,start=offer["start"])
    research["scope_rule"] = dict(version="sg-scope-1",extra_time="none",basis="stage_draws",draws=3,finals=6)
    def dt(t):
        return datetime.fromtimestamp(t,timezone.utc).isoformat()
    games = research["games"] = [dict(event_id=f"soccer:espn:eng.1:{i}:{i}", date=dt(now-86400*i),
                                   known_at=dt(now-86400*i+7200), value=x, opponent="Other", source="espn")
                              for i,x in enumerate((1,0,2,3,4,2,4,3),1)]
    research["point"] = history_point.estimate([(g["event_id"],g["date"],g["value"]) for g in games],
                                                eid,before=research["checked_at"])
    return research, now, build


def test_soccer_regulation_and_expiry(soccer, monkeypatch):
    facts, now, build = soccer_doc(soccer, monkeypatch)
    _, doc = build()
    extra = doc["records"][-1]
    assert extra["history"]["verified_regulation"] and extra["history_until"] == pytest.approx(now+298, abs=.001)
    shown = grades.view(extra, now=now)
    assert shown["scout"]["side"] == "under" and shown["scout"]["model_grade"]
    assert shown["scout"]["grade"] is None and not shown["slip_ok"]
    assert not grades.view(shown, now=now+298)["scout"].get("model_grade")
    assert all(r["market"]["line_type"] != "goblin" for r in doc["records"])
    facts.update(context_rows=[dict(source="espn", starter="no", known_at=facts["checked_at"],
                                    event_id=facts["identity"]["event_id"], player_id=facts["identity"]["player_id"])])
    _, doc = build()
    assert not any(r["scout"].get("model_grade") or r.get("point_estimate") for r in doc["records"])


@pytest.mark.parametrize("bad", ["ambiguous_scope","possible_et","stale_point","repeat","future","wrong_comp","role"])
def test_bad_soccer_regulation_proof_keeps_listing_without_borrowing_side(soccer, monkeypatch, bad):
    f, now, build = soccer_doc(soccer, monkeypatch)
    if bad=="ambiguous_scope":
        del f["scope_rule"]
    elif bad=="possible_et":
        f["scope_rule"]["extra_time"]="possible"
    elif bad=="stale_point":
        f["point"]["projection"] += 1
    elif bad=="repeat":
        f["games"][1] = deepcopy(f["games"][0])
    elif bad=="future":
        f["games"][0]["known_at"]=f["event"]["start"]
    elif bad=="role":
        f["games"][0]["starter"]="no"
    else:
        f["games"][0]["event_id"]="soccer:espn:aus.1:88:88"
    _, doc = build()
    extra = doc["records"][-1]
    assert extra["price_ladder_only"] and not extra.get("point_estimate")
    assert not grades.view(extra, now=now)["scout"].get("model_grade")

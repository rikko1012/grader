"""The signed estimate belongs to the player's workload, never a line transform."""
import copy
import json
from datetime import datetime

import pytest

import grade_every as ge
import offer_sizing
from tests.test_nba_starter_web_1216 import board, rows, NOW

AT = datetime.fromisoformat(NOW).timestamp()


@pytest.fixture(autouse=True, params=("0", "1"))
def switches(request, monkeypatch):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", request.param)
    monkeypatch.setattr(ge.time, "time", lambda: AT)
    ge.reset()
    yield
    ge.reset()


def sample(changed=False, conflict=False):
    d = board()
    if not changed:
        d.pop("nba_starter_changes")
    if conflict:
        q = d["markets"][0]["q"][0]
        q["ca"].update(po=.63, pu=.313)
        q["x"].update(ln="over", gr="A")
    (row, _), = rows(d)
    return row


def surfaces(row):
    wire = json.dumps(dict(records=[row]), separators=(",", ":")).encode()
    board_bytes, _, _ = ge.build(row["sport"], wire, now=AT)
    yield json.loads(board_bytes)["records"][0]
    yield ge.view(row, now=AT)
    yield ge.view(ge.view(row, now=AT), now=AT)
    o = row["offer"]
    body = json.dumps(dict(record=row), separators=(",", ":")).encode()
    yield json.loads(ge.card_body(row["sport"], o["platform"], o["offer_id"], body))["record"]
    # The selection path intentionally skips fallback grades. Check the
    # final pricing pass used by _slip_pool_of, not the pre-price row.
    selection = offer_sizing.for_selection(ge.for_slips(row["sport"], [row])[0], row)
    assert not selection["scout"].get("units")
    if row["scout"].get("hold"):
        assert not selection["scout"].get("grade") and not selection["scout"].get("side")


@pytest.mark.parametrize("role", ("recent", "starter", "bench"))
def test_source_projection_does_not_flip_to_match_under(role):
    r = sample()
    r["scout"]["rotation"]["role"] = role
    original = copy.deepcopy(r)
    for out in surfaces(r):
        s = out["scout"]
        assert s["projection"] == 8.235494 and s["rotation"]["role"] == role
        assert s["projection_at"] == r["scout"]["projection_at"]
        assert s.get("rotation_split") and s["hold"]["short"] == "Models differ"
        assert "Under" in s["hold"]["reason"] and "8.24" in s["hold"]["reason"]
        assert not s.get("side") and not s.get("grade") and not s.get("p_side")
        assert (s.get("p_over"), s.get("p_under"), s.get("p_push")) == (.420401, .522599, .057)
        assert not s["units"] and out["slip_ok"] is False
    assert r == original


@pytest.mark.parametrize("conflict", (False, True))
def test_starter_substitution_does_not_release_a_replacement_pick(conflict):
    r = sample(changed=True, conflict=conflict)
    assert not r["scout"]["side"]
    for out in surfaces(r):
        s = out["scout"]
        assert s["projection"] == 7.060453 and not s.get("rotation")
        assert not s.get("side") and not s.get("grade") and not s.get("p_side")
        assert not s["units"] and out["slip_ok"] is False
        if conflict:
            assert s["hold"]["short"] == "Starting lineup changed" and s.get("chance_withheld")
            assert s.get("p_over") is None and s.get("p_under") is None


@pytest.mark.parametrize("sport", ("cbb", "nhl", "cfb"))
def test_signed_workload_point_has_one_value_across_books(sport):
    r = sample()
    r["sport"] = sport
    s = r["scout"]
    s.pop("rotation")
    s.update(projection_model="workload-1@abc", workload_games=18, model_version="ns-base-3",
             projection=8.235494, rotation_split=True)
    s["hold"].update(short="Models differ", reason="Workload favors Over. The probability favors Under.")
    for out in surfaces(r):
        p = out["scout"]
        assert p["projection"] == s["projection"] and p["rotation_split"]
        assert p["hold"]["reason"] == s["hold"]["reason"] and not p["units"] and not out["slip_ok"]


def test_aligned_native_record_keeps_its_grade_and_price():
    r = sample(conflict=True)
    s = r["scout"]
    assert s["side"] == "over" and s["grade"] == "A"
    for out in surfaces(r):
        v = out["scout"]
        assert v["side"] == s["side"] and v["grade"] == s["grade"] and v["p_side"] == s["p_side"]
        assert v["projection"] == s["projection"] and not v.get("rotation_split")
        assert not v.get("units")


def test_aligned_fallback_cannot_replace_the_role_estimate():
    r = sample()
    r["scout"]["projection"] = 7.060453
    for out in surfaces(r):
        s = out["scout"]
        assert s.get("side") == "under" and s["projection"] == 7.060453
        assert not s.get("rotation_split") and not s["units"]


def test_split_alternate_keeps_standard_reference_but_never_borrows_a_grade():
    primary = sample()
    alt = copy.deepcopy(primary)
    alt["market"]["line_type"] = "alternate"
    alt["offer"].update(offer_id="alt", platform="underdog")
    for pair in ([alt, primary], [primary, alt]):
        wire = json.dumps(dict(records=pair), separators=(",", ":")).encode()
        result = json.loads(ge.build("nba", wire, now=AT)[0])["records"]
        comp = next(x for x in result if x["offer"]["offer_id"] == "alt")
        assert comp["market"]["line_type"] == "alternate"
        assert comp["scout"]["std"] == {"line": 8.0, "grade": None}
        assert comp["scout"]["rotation_split"] and not comp["scout"]["side"]
        assert not comp["scout"]["units"] and comp["slip_ok"] is False


def test_source_hold_keeps_its_reason_instead_of_inventing_a_probability():
    r = sample()
    r["scout"].update(chance_withheld=True, p_over=None, p_under=None, p_push=None,
                      projection=8.235494, hold={"short": "Last 10 games disagree", "reason": "Form conflict."})
    r["scout"].pop("shown")
    r["history"].update(l20={"over": 3, "under": 17, "n": 20}, avg=6.1)
    r["market_chance"] = dict(p_over=.4, p_under=.6, sources=3)
    for out in surfaces(r):
        s = out["scout"]
        assert s["projection"] == 8.235494 and not s.get("units")
        assert s.get("point_hold") and not s.get("rotation_split")
        assert s["hold"]["reason"] == "Form conflict."
        assert not s.get("p_side") and not s.get("p_over") and not s.get("p_under")


def test_card_removes_obsolete_side_and_stake_from_same_quote_only():
    r = sample()
    o = r["offer"]
    entry = dict(platform=o["platform"], row_id=o["offer_id"], line=o["line"], revision=o["revision"],
                 grade="A", units=1., side="under", p_side=.74, featured=True)
    doc = dict(record=r, forecast=dict(entry, projection=7.96), books=[dict(entry), dict(entry, row_id="other")])
    answer = json.loads(ge.card_body("nba", o["platform"], o["offer_id"], json.dumps(doc).encode()))
    assert answer["record"]["scout"]["rotation_split"] and answer["forecast"]["projection"] == 8.235494
    for s in (answer["forecast"], answer["books"][0]):
        assert not s["units"] and not s["side"] and not s["grade"] and not s["p_side"]
        assert not s.get("featured")
    assert answer["books"][1] == doc["books"][1]

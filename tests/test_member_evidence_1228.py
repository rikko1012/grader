"""Raw projection losses must remain visible when a separate form display exists."""
from copy import deepcopy
import json

import pytest

import member_coverage as monitor
from tests.test_nhl_ladder_watch_1227 import _board, _lose, _observe
from tests.test_member_watch_1226 import NOW, pack, sample


def estimate():
    r = sample("nba")
    r["event"].update(status="scheduled", lock_utc=NOW+60)
    r.update(inventory_until=NOW+50, history_until=NOW+40, slip_ok=False, research_only=True,
             view_only=True, price_ladder_only=True,
             point_estimate={"model":"history-p1", "n":8, "projection": 4.5})
    r["scout"] = {"units":0, "units_model":0, "projection":None, "alternate_until": NOW+30}
    return r


def binary(triple=False):
    r = estimate()
    r.pop("point_estimate")
    r["offer"].update(line=.5, under={"offered":False})
    r["market"].update(stat="pp_81edc39ed44cc71a" if triple else "pp_a8a21b1a15eddda6",
                        stat_label="Triple-Double" if triple else "Double-Double", line_type="demon", period="full_game")
    r["history"].update(l20=dict(n=20, over=0, push=0, under=20))
    r["scout"].update(offered_estimate=dict(kind="binary", side="over", n=20, until=NOW+30,
                                            p=round(.5/21 if triple else 4/28, 6)))
    return r


def tally(r, at=NOW):
    b = pack(r, sport=r["sport"])
    return monitor.measure(r["sport"], b, b, issued_at=at)["counts"]


@pytest.mark.parametrize("triple", [False,True])
def test_binary_clock_and_metric_are_checked_separately(triple):
    r = binary(triple)
    c = tally(r)
    assert c["no_projection"] == c["binary_display"] == 1
    assert not c.get("eligible_projected") and not c.get("form_display")
    assert tally(r, NOW+30)["no_secondary"] == 1
    r["market"]["stat_label"] = "Double-Double" if triple else "Triple-Double"
    assert tally(r)["no_secondary"] == 1
    r = binary(triple)
    r["scout"]["offered_estimate"]["p"] += .003
    assert tally(r)["no_secondary"] == 1


@pytest.mark.parametrize("place,key,val", [
    ("event","lock_utc",NOW), ("event","status","cancelled"), ("offer","seen_at",NOW+1),
    ("offer","expires_at","invalid"), ("scout","alternate_until",NOW), ("scout","chance_withheld",True),
    ("point_estimate","projection",False), ("point_estimate","n",2), ("point_estimate","model","other"),
    ("", "price_pending",True), ("","stale",True), ("","inventory_until",NOW), ("","history_until",NOW),
])
def test_held_forms_and_clock_boundary(place,key,val):
    r=estimate()
    c=tally(r)
    assert c["form_display"] == c["no_projection"] == 1
    assert tally(r,None)["unverified_display"] == 1
    (r[place] if place else r)[key] = val
    c=tally(r)
    assert c["no_projection"] == c["no_secondary"] == 1 and "form_display" not in c


def test_pair_or_dota_does_not_mask_raw_loss():
    r=estimate()
    r.pop("point_estimate")
    r.update(inventory_only=True, pair_form={"model":"paired-p1","valid_until":NOW+1,"projection":8.5,
             "components":[{"name":name,"team":"unit", "mean":4.25, "n":8} for name in ("A","B")]})
    assert tally(r)["paired_display"] == tally(r)["no_projection"] == 1
    assert tally(r,NOW+1)["no_secondary"] == 1
    r["pair_form"]["components"][0].update(mean=6)
    assert tally(r)["no_secondary"] == 1
    r.update(sport="dota", dota_estimate={"projection":3.5})
    assert tally(r)["dota_display"] == tally(r)["no_projection"] == 1


@pytest.mark.parametrize("period", ["first_half","full_game"])
def test_cfb_same_quotes_lost_history_is_detected_and_cleared(period):
    rows, mem = _board(n=48,sport="cfb",period=period), {}
    clean = deepcopy(rows)
    _observe(rows, mem, 0)
    _lose(rows[:16])
    for t in (60, 360):
        tree = json.dumps(mem)
        assert "private-" not in tree and "skater-" not in tree and len(tree) < 4000
        mem = json.loads(tree)
        state, text, page = _observe(rows[::-1], mem, t)
        assert page and state=="wrong" and "Unchanged PrizePicks ladder offers that lost history 16" in text
    state, text, page = _observe(clean, mem, 720)
    assert state != "wrong" and not page and "lost history" not in text


@pytest.mark.parametrize("key,field", [("market","line_type"), ("offer","revision"), ("player","opponent")])
def test_cfb_changed_receipts_are_not_claimed_as_same_offer(key,field):
    rows, mem = _board(sport="cfb",period="first_half"), {}
    _observe(rows, mem, 0)
    _lose(rows[:12])
    for r in rows[:12]:
        r[key][field] = "changed"
    state, text, page = _observe(rows, mem, 60)
    assert not page and state != "wrong" and "Unchanged PrizePicks" not in text

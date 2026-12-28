"""An alternate NFL first-half FG line can carry a separate, scoped form point."""
import json
from datetime import datetime, timezone

import pytest

import grade_every
import workspace_ladders as cards
import workspace_listings as web
from history_point import ladders, nfl_ladder_periods as wire, offer_stats

AT = 1798423661
APP = "prizepicks"


def fixture(values=(1, 1, 0, 1, 1, 2, 2, 1, 1)):
    start = AT + 50000
    stamp = web._iso(start)
    event = dict(id="nfl:espn:401873155", id_kind="canonical", status="scheduled",
                 teams=["NYG", "DET"], start_utc=stamp, lock_utc=stamp)
    row = ["18506296", start, "207495", "211779", "Jake Bates", "DET", "NYG",
           "K", "field_goals", "FG Made", "first_half", .5, True, None, 0]
    games = [[str(100 + i), AT - (i+1)*604800, AT - (i+1)*604800 + 15000, "DET", "MIN", count]
             for i, count in enumerate(values)]
    calendar = [[datetime.fromtimestamp(g[1], timezone.utc).date().isoformat(), "MIN", 4] for g in games]
    if len(calendar) > 5:
        calendar.insert(5, ["2026-11-20", "NE", 0])
    full = list(row)
    full[10] = "full_game"
    key = wire.key(row)
    reference = ["4689936", calendar, None]
    proof = dict(v=1, league="nfl", at=AT, series={offer_stats.binding("nfl", full): reference},
                 nfl_ladder_periods={key: wire.pack(key, AT, reference[0], games)})
    return row, event, proof, reference


def render(monkeypatch, row, event, proof, *, now=AT, ruled=None):
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setattr(web.time, "time", lambda: now)
    source = dict(v=1, league="nfl", book=APP, at=now, rows=[], ladders=ladders.pack([("goblin", row)], []))
    events = {(row[1], ("DET", "NYG")): event}
    links, extra, *_ = cards.collect("nfl", source, {}, events, proof, now, {}, ruled or {}, {}, {}, 100000)
    assert len(extra) == 1
    r = json.loads(extra[0])
    rid = r["offer"]["offer_id"]
    resolved = cards.resolve(dict(at=now, stop=now+web.FRESH, ladders=links), rid, now)
    assert json.loads(resolved["cards"][APP, rid][0]) == r
    return r


@pytest.mark.parametrize("values,expected", [([1,1,0,1,1,2,2,1,1], .8), ([0,3,1,1], 1.24), ([0,0,0], 0.)])
def test_exact_recent_period_only(monkeypatch, values, expected):
    row, event, proof, ref = fixture(values)
    rec = render(monkeypatch, row, event, proof)
    assert rec["point_estimate"] == dict(model="history-p1", n=min(len(values), 5),
                                          through=ref[1][0][0], projection=expected)
    assert rec["history"]["l10"]["n"] == len(values)
    assert rec["history"]["l10"]["over"] == sum(v > .5 for v in values)
    for prior in ref[1]:
        prior[2] += 8
    assert rec == render(monkeypatch, row, event, proof)
    row[11] = 2.5
    assert render(monkeypatch, row, event, proof)["point_estimate"] == rec["point_estimate"]
    card = json.loads(grade_every._card("nfl", json.dumps(dict(record=rec)).encode()))["record"]
    for r in [grade_every.view(rec, now=AT), card, *grade_every.for_slips("nfl", [rec])]:
        s = r["scout"]
        assert r["research_only"] and r["view_only"] and not r["slip_ok"]
        assert s["units"] == 0 and not s.get("grade") and not s.get("model_grade")
        assert s["side"] is None and s["p_side"] is None and s["projection"] is None
        assert s["alternate_until"] == r["inventory_until"]
        assert not grade_every.view(r, now=s["alternate_until"]).get("point_estimate")


@pytest.mark.parametrize("case", [
    "gap", "opponent", "other_player", "sibling_missing", "wrong_team", "wrong_start",
    "provider_event", "stale", "off", "bad_seal", "second_half", "thin", "malformed",
])
def test_unproved_period_does_not_reprice_or_hide_quote(monkeypatch, case):
    row, event, proof, ref = fixture()
    now = AT
    if case == "gap":
        ref[1].pop(1)
    elif case == "opponent":
        ref[1][1][1] = "NYJ"
    elif case == "other_player":
        ref[0] = "4566158"
    elif case == "sibling_missing":
        proof["series"] = {}
    elif case == "wrong_team":
        event["teams"][0] = "MIN"
    elif case == "wrong_start":
        event["start_utc"] = web._iso(row[1]-1)
    elif case == "provider_event":
        event["id_kind"] = "provider"
    elif case == "stale":
        now = AT + wire.AGE
    elif case == "off":
        monkeypatch.setenv("SPORTS_NFL_LADDER_PERIODS_1226", "0")
    elif case == "bad_seal":
        proof[wire.FIELD][wire.key(row)][2][0][-1] += 1
    elif case == "second_half":
        row[10] = "second_half"
    elif case == "thin":
        row, event, proof, ref = fixture((1, 0))
    elif case == "malformed":
        ref[1][0] = None
    rec = render(monkeypatch, row, event, proof, now=now)
    assert rec["offer"]["line"] == .5 and rec["offer"]["over"]["offered"]
    assert not rec.get("point_estimate") and not rec["scout"].get("alternate_until")


def test_price_outlives_proof_without_carrying_point(monkeypatch):
    row, event, proof, ref = fixture()
    t = AT + wire.AGE - 1
    ready = render(monkeypatch, row, event, proof, now=t)
    shown = grade_every.view(ready, now=t)
    assert t + 1 == shown["scout"]["alternate_until"] < shown["inventory_until"]
    assert grade_every.view(shown, now=t+1).get("point_estimate") is None
    assert render(monkeypatch, row, event, proof, now=t+1).get("point_estimate") is None

"""A confirmed game disagreement must veto a player-name or prop-key match."""
from datetime import datetime, timezone
from itertools import permutations
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, on, row


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


KICK = (NOW // 600 + 15) * 600


def line(n, sport="nba", *, book="fanduel", value=11.5, p=None, age=1, provider=False):
    stat = "points" if sport == "nba" else "rec_yds"
    sc = {"projection": 9.894738, "chance_withheld": True}
    if p is not None:
        sc = dict(side="over" if p > .5 else "under", grade="Lean", units=0., p_over=p, p_under=1-p, p_side=max(p, 1-p),
                  p_push=0., hold=None, projection=9.894738, model_version="sm-1", forecast_at=stamp(NOW-3000))
    r = row(n, line=value, sport=sport, app=book, stat=stat, scout=sc, over=2.02, under=1.735294,
            slip_ok=False, research_only=True)
    r["offer"].update(revision=f"r{n}", seen_at=stamp(NOW-age))
    if book == "polymarket":
        r["offer"]["over"].update(price=None, ask=.62)
        r["offer"]["under"].update(offered=False, price=None)
    r["event"].update(id=f"{sport}:espn:11", teams=["T", "Q"], start_utc=stamp(KICK), lock_utc=stamp(KICK))
    pid = f"{sport}:underdog:58" if provider else f"{sport}:player:espn:9"
    r["player"].update(id=pid, key=pid.replace(":", ""), name="Sample Name", opponent="Q")
    r["key"] = f"{sport}.{sport}:espn:11.{r['player']['key']}.{stat}.full_game.{value}"
    return r


def render(*rows, base=None):
    errors = g.STATS["errors"]
    wire, reads, _ = g.build(rows[0]["sport"], json.dumps(dict(records=rows)).encode(),
                             now=NOW, drop=False, report=False, base=base)
    got = json.loads(wire)["records"]
    assert g.STATS["errors"] == errors
    assert [r["offer"] for r in rows] == [r["offer"] for r in got]
    return {r["offer"]["offer_id"]: r["scout"].get("p_over") for r in got}, reads


def change(r, reason):
    ev, pl = r["event"], r["player"]
    if reason == "event":
        ev["id"] = ev["id"].replace(":11", ":12")
        r["key"] = r["key"].replace("espn:11", "espn:12")
    elif reason == "start":
        ev.update(start_utc=stamp(KICK+60), lock_utc=stamp(KICK+60))
    elif reason == "team":
        pl.update(team="Q", opponent="T")
    elif reason == "opponent":
        pl["opponent"] = "X"
        ev["teams"] = ["T", "X"]
    elif reason == "fixture":
        ev["teams"] = ["T", "X"]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("reason", ["event", "start", "team", "opponent", "fixture"])
def test_keep_prices_on_exact_game(sport, reason):
    target = line(1, sport, book="polymarket", value=9.5, age=737)
    src = line(2, sport, p=.473965)
    expected = render(target)[0]["o1"]
    assert render(target, src)[0]["o1"] != expected
    change(src, reason)
    for rows in ((src, target), (target, src)):
        p, reads = render(*rows)
        assert p == {"o1": expected, "o2": .473965}
        assert reads[g.prop_key(src)] is not reads[g.prop_key(target)]
    base = render(src)[1]
    assert render(target, base=base)[0]["o1"] == expected
    assert g._member_read(sport, target, {"reads": base})[0] is None


@pytest.mark.parametrize("reason", ["event", "start", "team", "opponent"])
def test_no_cross_game_slip_chance(reason):
    a = line(1, book="prizepicks", p=.61)
    b = line(2, book="underdog", p=.56)
    change(a, reason)
    for rows in ((a,b), (b,a)):
        out = g.for_slips("nba", rows)
        assert [r["scout"]["p_over"] for r in out] == [r["scout"]["p_over"] for r in rows]
        assert g.for_slips("nba", rows, comparison_tail=1)[0]["scout"]["p_over"] == rows[-1]["scout"]["p_over"]


def test_valid_id_alias_earlier_lock_and_utc_offset():
    src = line(2, p=.473965)
    target = line(1, book="polymarket", value=9.5, age=737)
    expected = render(src, target)[0]["o1"]
    assert expected != render(target)[0]["o1"]
    target["event"].update(lock_utc=stamp(KICK-600), teams=["Q","T"], start_utc=stamp(KICK).replace("Z", "+00:00"))
    assert g.prop_key(target) == g.prop_key(src)
    assert render(target, src)[0]["o1"] == expected
    alias = line(3, book="polymarket", value=9.5, provider=True, age=737)
    alias["player"]["name"] = "Sámple Name Jr."
    alias["event"].update(id="nba:fixture:provider", start_utc=stamp(KICK+60))
    assert render(src, alias)[0]["o3"] == render(alias, src)[0]["o3"] == expected
    conflicting = line(4, p=.41)
    change(conflicting, "event")
    separate = render(alias)[0]["o3"]
    for rows in permutations((src, alias, conflicting)):
        p, reads = render(*rows)
        assert p["o3"] == separate
        assert len(set(map(id,reads.values()))) == 3

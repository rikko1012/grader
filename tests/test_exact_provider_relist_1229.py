"""The same PP/UD start can be earlier than ESPN. Match only the exact single-player receipt."""
import json
from datetime import datetime, timezone

import pytest

import workspace_listings as wl
import workspace_sports as ws
from tests.test_confirmed_multiplier_1229 import fixture
from tests.test_current_sports_card_1228 import publish


def earlier(monkeypatch, sport="nba", app="underdog"):
    p = fixture(monkeypatch, sport) if app == "underdog" else publish(monkeypatch, lg=sport, book=app)
    x = p.x
    p.cutoff = p.now + 3000
    p.before = json.loads(x["rec"])
    p.before["offer"]["expires_at"] = p.before["event"]["lock_utc"] = x["lock_utc"] = wl._iso(p.cutoff)
    x["rec"] = wl._dump(p.before)
    p.snap["body"] = b'{"records":[' + x["rec"] + b']}'
    p.listed = ["offer1", p.cutoff, "g", "p", x["name"], "POR", "DEN", "G",
                x["st"], "Points", x["scope"], x["l"], True, True, 0]
    if app == "underdog":
        p.listed[12:14] = [1.13, .82]
    return p


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
def test_exact_relisted_provider_start_does_not_replace_the_primary_grade(monkeypatch, sport, app):
    p = earlier(monkeypatch, sport, app)
    src = {"books": [dict(v=1, league=sport, at=p.now-6, rows=[p.listed], book=app)]}
    wl.LIVE[sport] = view = wl.build(sport, p.snap, src, p.now-1)
    assert not view["omit"] and not view["cards"]
    assert view["stats"][app]["again"] == 1
    r, = json.loads(view["body"])["records"]
    assert r["offer"]["offer_id"] == p.key[1]
    assert r["event"] == p.before["event"] and r["player"] == p.before["player"]
    assert r["offer"]["seen_at"] == wl._iso(p.now-6)
    assert r["offer"]["expires_at"] == wl._iso(p.cutoff)
    if app == "underdog":
        rev = ws.offer_rev(dict(p.quote, m=[1.13, .82]))
        assert r["offer"]["revision"] == rev != p.leg["rev"]
        leg = dict(p.leg, rev=rev)
        got = ws.check_leg(p.srv, leg, sport, datetime.fromtimestamp(p.now, timezone.utc))
        assert got["ok"] and got["_ev"]["multiplier"] == 1.13
        monkeypatch.setattr(ws.time, "time", lambda: p.cutoff)
        assert not ws.check_leg(p.srv, leg, sport, datetime.fromtimestamp(p.cutoff, timezone.utc))["ok"]


@pytest.mark.parametrize("index,value", [
    (0, "offer2"), (1, 0), (4, "Other Player"), (5, "DEN"), (6, "PHX"), (8, "rebounds"),
    (10, "q1"), (11, 2.5), (12, False), (14, 1),
])
def test_an_earlier_timestamp_alone_cannot_renew_a_primary_grade(monkeypatch, index, value):
    p = earlier(monkeypatch)
    p.listed[index] = value if index != 1 else p.cutoff + 1
    assert not wl._same(p.x, p.listed, p.snap, p.book)


@pytest.mark.parametrize("change", ["later", "other_clock", "expiry", "missing", "malformed", "different_provider"])
def test_relist_requires_the_exact_earlier_start_on_both_receipts(monkeypatch, change):
    p = earlier(monkeypatch)
    if change == "later":
        p.listed[1] = p.now+3700
        p.x["lock_utc"] = wl._iso(p.listed[1])
    elif change == "other_clock":
        p.before["event"]["lock_utc"] = p.x["start"]
        p.x["rec"] = wl._dump(p.before)
    elif change == "expiry":
        p.listed.append(p.cutoff-20)
    elif change == "missing":
        p.x.pop("lock_utc")
    elif change == "malformed":
        p.x["lock_utc"] = "bad"
    else:
        p.x["p"] = "prizepicks"
    assert not wl._same(p.x, p.listed, p.snap, p.book)

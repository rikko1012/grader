"""Underdog's own full-game Fantasy Points listing, with and without scored history."""
import json
import time
from types import SimpleNamespace

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as sports
from history_point import offer_stats
from tests.test_fantasy_parts_view_1226 import NOW, UD, source


def _slate(mp, lg, stale=False):
    mp.setattr(time, "time", lambda: NOW)
    for name in ("SCOUT_FOREGROUND_UD_POINTS_1229", "SCOUT_PERIOD_LISTINGS", "SCOUT_RESEARCH_1220",
                 "SPORTS_LISTED_NFL_BOXES"):
        mp.setenv(name, "1")
    mp.setattr(grades, "enabled", lambda: True)
    mp.setattr(grades.standard_line, "on", lambda: True)
    mp.setattr(self_audit, "holds_of", lambda *a: {})
    mp.setattr(grades, "_CARDS", grades._CARDS.copy())
    mp.setattr(listings, "LIVE", {})
    src = source(lg, UD)
    row = src["books"][0]["rows"][0]
    if lg == "nfl":
        # The component receipt is valid. No summed fantasy sample exists.
        row[3], row[7], row[11] = "abcd1234-5678-4901-abc0-123456789abc", "RB", 9.35
        boxes = [[listings._iso(NOW-i*86400)[:10], "TEN", [17, 23, None, 0, 0, 0]] for i in range(1, 11)]
        src["research"] = dict(v=1, league=lg, at=NOW-5, series={},
                               supporting={listings._binding(lg, row): ["11", "runner", row[2], row[3], boxes]})
    teams = sorted(listings._team(lg, x) for x in row[5:7])
    event = dict(id=lg+":espn:12", id_kind="canonical", teams=teams, status="scheduled",
                 start_utc=listings._iso(row[1]), lock_utc=listings._iso(row[1]))
    mp.setattr(listings, "_maps", lambda *a: {(row[1], tuple(teams)): event})
    snap = dict(gen=4, at=NOW-1, body=b'{"records":[]}', index={}, feeds={}, ua=sports.units_all.key(),
                exchange_on=sports._exchange_on())
    view = listings.build(lg, snap, src, NOW)
    key, = view["cards"]
    raw = listings.line(view, *key)[1]
    old = {"id": 18, "funding": {"donor_until": NOW-1}, "rows": {key: ("A", .97, "over")}}
    mp.setattr(grades, "_OUT", {(lg, None): old})
    assert grades.regrading(lg)
    mp.setitem(sports._SNAP, lg, snap)
    listings.LIVE[lg] = view
    assert sports.current_line(lg, *key) is not None
    if stale:
        sports._SNAP[lg] = dict(snap, at=NOW-sports.BOARD_TTL)
        listings.LIVE[lg] = dict(view, at=NOW-listings.READ_TTL)
        assert sports.current_line(lg, *key) is None
    calls = []

    def snapshot(*args):
        calls.append("snapshot")
        sports._SNAP[lg] = snap
        return snap

    def refresh(*args):
        calls.append("listing")
        listings.LIVE[lg] = view
        return view

    mp.setattr(sports, "snapshot", snapshot)
    mp.setattr(listings, "view", refresh)
    return SimpleNamespace(lg=lg, key=key, snap=snap, view=view, raw=raw, old=old, calls=calls)


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("stale", [True, False])
def test_identical_to_full_board_without_league_wait(monkeypatch, lg, stale):
    p = _slate(monkeypatch, lg, stale)
    before = grades._CARDS.copy()
    with monkeypatch.context() as mp:
        def reject(*a, **kw):
            pytest.fail("joined the full league or consulted a prior grade")
        mp.setattr(api, "std_ready", reject)
        mp.setattr(grades, "_read_of", reject)
        result = api._line_answer(None, lg, *p.key, foreground=True)
    assert p.calls == (["snapshot", "listing"] if stale else [])
    assert grades._OUT[lg, None] is p.old and grades._CARDS == before
    grades.board_body(lg, p.view["body"], wait=True)
    assert result == (200, grades.card_body(lg, *p.key, p.raw))
    doc = json.loads(result[1])
    r = doc["record"]
    assert r["market"]["stat"] == offer_stats.UD_POINTS and r["offer"] == json.loads(p.raw)["record"]["offer"]
    if lg == "nfl":
        assert r["view_only"] and r["research_only"] and r["slip_ok"] is False
        assert not doc["history"]["series"] and len(doc["related_boxes"]["games"]) == 10
        assert r["scout"]["units"] == 0 and r["scout"]["grade"] is r["scout"]["projection"] is None
    else:
        assert r["player"]["id"] == "nba:player:espn:101" and doc["history"]["series"]


@pytest.mark.parametrize("reason", ["off", "missing", "withdrawn", "stale", "hold", "generation", "proof",
                                    "price", "background", "first_grade", "other_market", "audit"])
def test_ordinary_path_stays_in_charge_without_receipt(monkeypatch, reason):
    p = _slate(monkeypatch, "nba", True)
    if reason == "off":
        monkeypatch.setenv("SCOUT_FOREGROUND_UD_POINTS_1229", "0")
    elif reason == "missing":
        p.view["missing"][p.key] = NOW
    elif reason == "withdrawn":
        p.view["omit"].add(p.key)
    elif reason == "stale":
        p.view["at"] = NOW-listings.READ_TTL
    elif reason == "hold":
        p.view["hold"] = NOW
    elif reason == "generation":
        p.snap["gen"] += 1
    elif reason == "proof":
        p.view["proof_until"] = NOW
    elif reason == "price":
        p.snap["price_due"] = NOW
    elif reason == "first_grade":
        grades._OUT.clear()
    elif reason == "other_market":
        d = json.loads(p.raw)
        d["record"]["market"]["stat"] = "points"
        monkeypatch.setattr(listings, "line", lambda *a: (200, listings._dump(d)))
    elif reason == "audit":
        monkeypatch.setattr(self_audit, "card_body", lambda *a: bytes(bytearray(a[-1])))
    monkeypatch.setattr(grades, "current_player_card", lambda *a: pytest.fail("unexpected shortcut"))
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: p.calls.append("normal") or False)
    assert api._line_answer(None, p.lg, *p.key, foreground=reason != "background") is None
    assert p.calls == ["snapshot", "listing", "normal"]


@pytest.mark.parametrize("change", ["off", "identity", "team", "clock", "component", "book", "point", "game",
                                    "scored", "average", "sides", "role", "peer", "other_tab", "hold", "overrun", "decision"])
def test_native_identity_never_authorizes_a_projection(monkeypatch, change):
    p = _slate(monkeypatch, "nfl")
    v = p.view
    d = json.loads(p.raw)
    r = d["record"]
    if change == "off":
        monkeypatch.setenv("SCOUT_FOREGROUND_UD_POINTS_1229", "0")
    if change == "identity":
        r["player"]["key"] = "another"
    if change == "team":
        r["player"]["team"] = "ATL"
    if change == "clock":
        v["stats"][UD]["read_at"] -= 1
    if change == "component":
        v["supporting"].clear()
    if change == "book":
        d["books"][0]["platform"] = "prizepicks"
    if change == "point":
        r["point_estimate"] = {"projection": 19.5}
    if change == "game":
        r["event"]["id"] = "nfl:fixture:other"
    if change == "scored":
        d["history"]["series"] = [{"value": 9}]
    if change == "average":
        r["history"]["avg"] = d["history"]["avg"] = 7.5
    if change == "sides":
        r["offer"]["under"]["offered"] = False
    if change == "role":
        r["player"]["role"] = "K"
    if change == "other_tab":
        grades._OUT[p.lg, "other"] = {"reads": {grades.prop_key(r): object()}}
    if change == "hold":
        r["scout"]["hold"]["code"] = "ruled_out"
    if change in ("overrun", "decision"):
        real = grades._card

        def finish(*args, **kwargs):
            out = json.loads(real(*args, **kwargs))
            if change == "overrun":
                v["proof_until"] = NOW
            else:
                out["record"]["scout"]["grade"] = "A"
            return listings._dump(out)

        monkeypatch.setattr(grades, "_card", finish)
    v["cards"][p.key] = (listings._dump(r), *v["cards"][p.key][1:])
    group = [r]
    if change == "peer":
        group.append(dict(r, offer=dict(r["offer"], offer_id="other")))
    v["body"] = listings._dump({"records": group})
    groups = listings._card_groups(p.lg, v["body"], [listings._dump(q) for q in group], [], {}, set(), {})
    assert grades.current_player_card(p.lg, *p.key, listings._dump(d), v["body"], groups) is None


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_recheck_discards_a_mid_read_withdrawal(monkeypatch, lg):
    p = _slate(monkeypatch, lg, True)
    grade = grades.current_player_card

    def withdraw(*args, **kwargs):
        result = grade(*args, **kwargs)
        assert result
        p.view["omit"].add(p.key)
        return result

    monkeypatch.setattr(grades, "current_player_card", withdraw)
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: pytest.fail("graded a withdrawn listing"))
    assert api._line_answer(None, lg, *p.key, foreground=True) is None
    assert grades._OUT[lg, None] is p.old

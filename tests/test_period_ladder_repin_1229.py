"""An ordinary merge may finish during a tap on a virtual PrizePicks lead."""
import collections
import json
import time

import pytest

import grade_every as g
import workspace_listings as wl
import workspace_sports as ws
import workspace_api as api
from history_point import ladders, period_forecast as pf
from tests.test_fantasy_parts_view_1226 import NOW, PP, UD


def _pin(mp, sport="nba", period="q1"):
    mp.setattr(time, "time", lambda: NOW)
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_PERIOD_LISTINGS", "SCOUT_PP_LADDERS",
                 "SCOUT_FOREGROUND_ALT_1229", "SCOUT_FOREGROUND_ALT_UD_1229", "SCOUT_RESEARCH_1220",
                 "SPORTS_PROJ_PERIOD_1227", "SCOUT_FOREGROUND_ALT_PERIOD_1229", "SCOUT_FOREGROUND_LADDER_REPIN_1229"):
        mp.setenv(flag, "1")
    mp.setattr(g, "_OUT", {})
    mp.setattr(g, "_CARDS", collections.OrderedDict())
    mp.setattr(wl, "LIVE", {})
    role, stat, name = ("F", "rebounds", "Rebounds") if sport == "nba" else ("WR", "rec", "Receptions")
    teams = ["DAL", "MIA"] if sport == "nba" else ["IND", "TEN"]
    row = ["primary", NOW+3600, "fixture", "one", "One Player", *teams, role, stat, name, period, 2.5, 1.1, .79, 0]
    alt = ["special", *row[1:11], 1.5, True, None, 0]
    event = dict(id=sport+":espn:518", id_kind="canonical", teams=teams, start_utc=wl._iso(NOW+3600),
                 lock_utc=wl._iso(NOW+3600), status="scheduled")
    games = [[wl._iso(NOW-i*86400)[:10], teams[1], 2] for i in range(1, 21)]
    point = dict(model="history-p1", n=20, through=games[0][0], projection=2.)
    bindings = {wl._binding(sport, r): ["101", games, point] for r in (alt, row)}
    src = dict(books=[dict(book=PP, league=sport, at=NOW-5, rows=[], v=1, ladders=ladders.pack([("goblin", alt)], [])),
                      dict(book=UD, league=sport, at=NOW-7, rows=[row], v=1)],
               research=dict(v=1, league=sport, at=NOW-5, series=bindings, period_sums={k: [160, 80, 40] for k in bindings}))
    snap = dict(gen=3, at=NOW-1, body=b'{"records":[]}', index={}, feeds={}, ua=ws.units_all.key(),
                exchange_on=ws._exchange_on())
    mp.setattr(wl, "_maps", lambda *_: {(NOW+3600, tuple(sorted(teams))): event})
    mp.setattr(pf, "full_games", lambda *_: {(event["id"], sport+":player:espn:101", stat): 8.})
    view = wl.build(sport, snap, src, NOW)
    mp.setitem(ws._SNAP, sport, snap)
    wl.LIVE[sport] = view
    key, = view["ladder_cards"]
    donor, = view["cards"]
    raw = wl.line(view, *key)[1]
    assert ws.current_line(sport, *key)
    assert pf.read(json.loads(view["cards"][donor][0])["scout"]["period_forecast"])
    prop = g.prop_key(json.loads(raw)["record"])
    g._OUT[sport, None] = {"id": 1, "funding": {"donor_until": NOW-1}, "reads": {prop: object()}}
    assert g.regrading(sport)
    return snap, view, key, donor, raw


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("period", ["q1", "first_half"])
def test_reacquire_after_merge_and_rebuild_one_exact_period(monkeypatch, sport, period):
    snap, v, key, _, raw = _pin(monkeypatch, sport, period)
    wl.LIVE.clear()
    calls = []
    old = g._OUT[sport, None]
    original = api._line_for

    def detail(*args):
        calls.append(len(args) == 5)
        return original(*args)

    def publish(*args):
        wl.LIVE[sport] = v
        return v

    with monkeypatch.context() as mp:
        mp.setattr(ws, "snapshot", lambda *_: snap)
        mp.setattr(wl, "view", publish)
        mp.setattr(api, "_line_for", detail)
        mp.setattr(api, "std_ready", lambda *a, **k: pytest.fail("joined whole board"))
        mp.setattr(g, "_read_of", lambda *_: pytest.fail("consulted a previous grade"))
        fast = api._line_answer(None, sport, *key, foreground=True)
    assert calls == [False, True] and not g._CARDS and g._OUT[sport, None] is old
    g._OUT.clear()
    whole = g.board_body(sport, v["body"], wait=True)
    assert fast == (200, g.card_body(sport, *key, raw))
    r = json.loads(fast[1])["record"]
    assert r == next(r for r in json.loads(whole)["records"] if r["offer"]["offer_id"] == key[1])
    assert r["view_only"] and r["research_only"] and r["slip_ok"] is False
    assert r["scout"]["grade"] is None and r["scout"]["units"] == 0
    assert r["scout"]["std"]["line"] == 2.5 and r["offer"]["line"] == 1.5


@pytest.mark.parametrize("why", ["proof", "hold", "stale", "omitted", "withdrawal", "revision", "period", "input",
                                 "previous_fit", "no_period", "disabled", "changed_body", "held", "tab", "period_off"])
def test_refuse_missing_changed_or_held_period_sources(monkeypatch, why):
    _, v, key, donor, raw = _pin(monkeypatch)
    rebuild = g.build
    prop = g.prop_key(json.loads(raw)["record"])

    def changed(*a, **kw):
        out, reads, rows = rebuild(*a, **kw)
        read = reads[prop]
        if why == "proof":
            v["proof_until"] = NOW
        if why == "hold":
            v["hold"] = NOW
        if why == "stale":
            v["stats"][UD]["read_at"] -= 1
        if why == "omitted":
            v["omit"] = {donor}
        if why == "withdrawal":
            v["cards"].pop(donor)
        if why == "revision":
            row = json.loads(v["cards"][donor][0])
            row["offer"]["revision"] = "changed"
            v["cards"][donor] = (wl._dump(row),)
        if why == "period":
            read.period = False
        if why == "input":
            read.period_inputs.pop(key)
        if why == "previous_fit":
            read.period = ("nba|rebounds|first_half", 3.)
        if why == "no_period":
            read.period = None
        if why == "disabled":
            monkeypatch.setenv("SCOUT_FOREGROUND_ALT_PERIOD_1229", "0")
        if why == "changed_body":
            wl.LIVE["nba"] = dict(v, body=bytes(bytearray(v["body"])))
        if why == "held":
            v["pair_refresh"], v["hold"] = (NOW, NOW+5), NOW
        if why == "tab":
            g._OUT["nba", "extra"] = {"reads": {prop: object()}}
        if why == "period_off":
            monkeypatch.setenv("SPORTS_PROJ_PERIOD_1227", "0")
        return out, reads, rows

    monkeypatch.setattr(g, "build", changed)
    monkeypatch.setattr(g, "_read_of", lambda *_: pytest.fail("used a saved grade"))
    assert g.current_player_card("nba", *key, raw, v["body"], v["card_groups"]) is None


@pytest.mark.parametrize("why", ["no_history", "no_model", "wrong_model", "other_period", "no_scope",
                                 "source_hold", "other_player", "other_team", "other_game", "expired"])
def test_require_a_real_same_period_and_player_on_both_apps(monkeypatch, why):
    _, v, key, donor, raw = _pin(monkeypatch)
    own = json.loads(raw)["record"]
    peer = json.loads(v["cards"][donor][0])
    assert g._alternate_peer_end("nba", own, peer, v["body"], NOW) > NOW
    if why == "no_history":
        own.pop("point_estimate")
    if why == "no_model":
        peer["scout"].pop("period_forecast")
    if why == "wrong_model":
        peer["scout"]["period_forecast"]["part"] = "nba|points|q1"
    if why == "other_period":
        peer["market"]["period"] = "first_half"
    if why == "no_scope":
        own["history"]["scope"] = "full_game"
    if why == "source_hold":
        peer["scout"]["source_hold"] = True
    if why == "other_player":
        peer["player"]["id"] += "1"
    if why == "other_team":
        peer["player"]["team"] = "NY"
    if why == "other_game":
        peer["event"]["id"] += "9"
    if why == "expired":
        peer["history_until"] = NOW
    v["cards"][donor] = (wl._dump(peer),)
    assert g._alternate_peer_end("nba", own, peer, v["body"], NOW) <= NOW


@pytest.mark.parametrize("why", ["rollback", "background", "no_pin", "no_prior_grade", "role_hold"])
def test_do_not_shortcut_unverified_or_background_reads(monkeypatch, why):
    snap, v, key, _, _ = _pin(monkeypatch)
    wl.LIVE.clear()
    called = []

    def publish(*a):
        wl.LIVE["nba"] = v
        if why == "no_pin":
            v["hold"] = NOW
        return v

    if why == "rollback":
        monkeypatch.setenv("SCOUT_FOREGROUND_LADDER_REPIN_1229", "0")
    if why == "no_prior_grade":
        g._OUT.clear()
    if why == "role_hold":
        import self_audit
        monkeypatch.setattr(self_audit, "card_body", lambda *a: bytes(bytearray(a[-1])))
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: called.append(kw.get("card")) or False)
    monkeypatch.setattr(g, "current_player_card", lambda *a: pytest.fail("unexpected shortcut"))
    monkeypatch.setattr(ws, "snapshot", lambda *_: snap)
    monkeypatch.setattr(wl, "view", publish)
    assert api._line_answer(None, "nba", *key, foreground=why != "background") is None
    assert called == [key if why == "role_hold" else None]


def test_removed_after_repin_never_returns_the_unverified_or_pinned_bytes(monkeypatch):
    snap, v, key, _, _ = _pin(monkeypatch)
    wl.LIVE.clear()
    live = [v]
    original = g.current_player_card

    def publish(*a):
        wl.LIVE["nba"] = live[0]
        return live[0]

    def remove(*a):
        got = original(*a)
        assert got
        live[0] = dict(v, ladder_cards={}, ladders={})
        publish()
        return got

    monkeypatch.setattr(ws, "snapshot", lambda *_: snap)
    monkeypatch.setattr(wl, "view", publish)
    monkeypatch.setattr(g, "current_player_card", remove)
    assert api._line_answer(None, "nba", *key, foreground=True) is None
    assert live[0] is not v

"""Auto-build R2 (2026-11-30): the eligibility stages, the member market filter, each sport's own age rule in the pool (W11), one CS2
match under two identities (W12), and the acceptance rules of brief section 4 pinned as tests (order invariance, no-repeat by
canonical identity, unavailable Demon / Goblin sides, mixed-sport platform rules, same-match payouts, 8 asked -> 8 when feasible).
Root tests only: no sports/ or lol/ import, no network, no production data. No grading change: chances, sides, ranks, letters and
stakes are the records' own."""
import json
import random
import time
from datetime import datetime, timezone

import pytest

import slip_quality as sq
import workspace_api
from tests.test_audit1128_autobuild import _Srv, _nba_snap, rec


def _opts(**kw):
    o = {"platform": "prizepicks", "entry_type": "power", "count": 4, "size": 2, "sports": ("nba",), "mix": "any", "same_match": False,
         "no_repeat": False, "lines": "no_goblins", "research": True, "exclude": (), "side": "any", "awp_hs": "out", "stats": ()}
    o.update(kw)
    return o


def _board(now):
    """A small NBA board on both platforms: eligible legs on six games and stats, plus one of each kind that is left out."""
    rows = []
    for i, (stat, side, p) in enumerate([("points", "under", 0.62), ("assists", "over", 0.66), ("rebounds", "under", 0.6),
                                         ("threes", "over", 0.58), ("assists", "under", 0.64), ("points", "over", 0.61)]):
        for book in ("prizepicks", "underdog"):
            rows.append((rec("nba", book=book, rid=f"{book}-{i}", event=f"g{i}", player=f"pl{i}", team=f"T{i}", stat=stat, side=side, p=p, now=now), "f", True))
    held = rec("nba", rid="held", event="g9", player="h", team="TH", now=now)
    held["scout"]["hold"] = {"label": "held"}
    lean = rec("nba", rid="lean", event="g8", player="l", team="TL", grade="Lean", now=now)
    soon = rec("nba", rid="soon", event="g7", player="s", team="TS", start_h=0.01, now=now)        # starts within LEAD_S
    goblin = rec("nba", rid="gob", event="g6", player="gb", team="TG", side="over", line_type="goblin", now=now)
    noforecast = rec("nba", rid="nofc", event="g5", player="nf", team="TN", now=now)
    rows += [(held, "f", True), (lean, "f", True), (soon, "f", True), (goblin, "f", True), (noforecast, None, True)]
    return _nba_snap(rows)


@pytest.fixture
def pool_env(monkeypatch):
    now = datetime.now(timezone.utc)
    snap = _board(now)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap if sport == "nba" else None)
    monkeypatch.setattr(workspace_api, "_slip_table", lambda srv: None)
    for k in ("AUTOBUILD_POOL_AGE", "AUTOBUILD_POOL_AGE_MORE", "AUTOBUILD_POOL_AGE_LOL", "AUTOBUILD_UNTRACKABLE_OUT", "AUTOBUILD_CS2_CANON"):
        monkeypatch.delenv(k, raising=False)
    workspace_api._SLIP_POOL.clear()
    yield snap
    workspace_api._SLIP_POOL.clear()


def _gen(o):
    st, body = workspace_api._generate(_Srv(), o, log=False)
    assert st == 200
    return json.loads(body)


# ------------------------------------------------------------------------------------------------ stages

@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_pool_stages_add_up_per_platform(pool_env, platform):
    o = _opts(platform=platform, entry_type="power" if platform == "prizepicks" else "standard", side="over", count=3)
    doc = _gen(o)
    st = doc["pool"]["stages"]
    assert [s["key"] for s in st] == ["source", "readable", "eligible", "trackable", "fresh", "filters", "line_rule"]
    for a, b in zip(st, st[1:]):
        assert b["kept"] == a["kept"] - sum(b["dropped"].values()), (a, b)
    src = sum(1 for (bk, _r) in pool_env["index"] if bk == platform)
    assert st[0]["kept"] == src
    by = {s["key"]: s for s in st}
    if platform == "prizepicks":
        assert by["eligible"]["dropped"].get("held") == 1 and by["eligible"]["dropped"].get("grade") == 1
        assert by["trackable"]["dropped"] == {"no_forecast": 1}
        assert by["line_rule"]["dropped"] == {"line_rule": 1}                       # the goblin under No goblins
    assert by["filters"]["dropped"].get("side", 0) > 0
    assert by["eligible"]["dropped"].get("started", 0) == (1 if platform == "prizepicks" else 0)       # starts within LEAD_S
    assert by["filters"]["kept"] == doc["pool"]["legs"]                             # the pool count the page already shows
    assert st[-1]["kept"] == doc["pool"]["eligible"]["legs"]
    assert doc["pool"]["eligible"]["need"] == {"legs": 2, "matches": 2}


def test_stages_do_not_change_slips(pool_env, monkeypatch):
    o = _opts(count=6)
    with_stages = _gen(o)["slips"]
    monkeypatch.setattr(workspace_api, "_stages", lambda *a, **k: [])
    monkeypatch.setattr(workspace_api, "_eligible", lambda *a, **k: {})
    workspace_api._SLIP_POOL.clear()
    assert _gen(o)["slips"] == with_stages


def test_need_names_props_for_no_repeat_batches(pool_env):
    doc = _gen(_opts(count=8, no_repeat=True))
    assert doc["pool"]["eligible"]["need"] == {"legs": 16, "matches": 2}
    assert doc["pool"]["eligible"]["props"] < 16 and len(doc["slips"]) < 8 and doc["shortage"]


# ------------------------------------------------------------------------------------------------ member market filter

def test_market_filter_combines_with_side_book_and_line_rule(pool_env):
    doc = _gen(_opts(stats=("nba:assists",), side="over", lines="standard", count=4))
    legs = [l for s in doc["slips"] for l in s["legs"]]
    assert all(l["stat"] == "assists" and l["side"] == "over" and l["line_type"] == "standard" and l["book"] == "prizepicks" for l in legs)
    assert {s["key"]: s for s in doc["pool"]["stages"]}["filters"]["dropped"].get("market", 0) > 0
    # one assists Over on the board: a 2-pick slip cannot be formed, and the shortage names the member's filters
    assert not doc["slips"] and "in the chosen markets" in doc["shortage"] and "Overs only" in doc["shortage"]
    two = _gen(_opts(stats=("nba:assists", "nba:points"), count=8))
    assert two["slips"] and all(l["stat"] in ("assists", "points") for s in two["slips"] for l in s["legs"])


def test_market_filter_options_are_validated():
    allowed = {s: True for s in workspace_api.SLIP_SPORTS}
    o, why = workspace_api._gen_opts({"sports": "nba", "stats": "nba:points,nba:assists"}, allowed)
    assert why is None and o["stats"] == ("nba:assists", "nba:points")
    assert workspace_api._gen_opts({"sports": "nba"}, allowed)[0]["stats"] == ()
    for bad in ("points", "darts:points", "nba:<b>", "nba:" + "x" * 41, ",".join(f"nba:s{i}" for i in range(workspace_api.STATS_MAX + 1))):
        assert workspace_api._gen_opts({"sports": "nba", "stats": bad}, allowed)[0] is None, bad
    assert workspace_api._gen_opts({"sports": "nba", "stats": "cs2:kills"}, allowed)[1] == "Choose at least one market of a ticked sport."


# ------------------------------------------------------------------------------------------------ W11: each sport's own age rule

def _sport_snap_of(sport, age, now):
    rows = [(rec(sport, rid=f"{sport}-{i}", event=f"e{i}", player=f"p{i}", team=f"T{i}", p=0.6 + i / 100, now=now), "f", True) for i in range(4)]
    return _nba_snap(rows, age=age)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_expansion_pool_hides_lines_check_leg_would_refuse(monkeypatch, sport):
    now = datetime.now(timezone.utc)
    snap = _sport_snap_of(sport, 600, now)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: snap)
    for k in ("AUTOBUILD_POOL_AGE_MORE", "AUTOBUILD_UNTRACKABLE_OUT"):
        monkeypatch.delenv(k, raising=False)
    workspace_api._SLIP_POOL.clear()
    stages = {}
    legs, why = workspace_api._slip_pool(_Srv(), sport, None, stages=stages)
    assert legs == [] and why.get("stale") == 4
    assert stages[sport]["aged"] == {"prizepicks": {"stale": 4}}
    snap["at"] = time.time()                                    # healthy: identical to the rule switched off
    on = workspace_api._slip_pool(_Srv(), sport, None)
    monkeypatch.setenv("AUTOBUILD_POOL_AGE_MORE", "0")
    off = workspace_api._slip_pool(_Srv(), sport, None)
    assert on == off and len(on[0]) == 4 and not on[1].get("stale")
    snap["at"] = time.time() - 600                              # rollback: the old pool even when stale
    assert len(workspace_api._slip_pool(_Srv(), sport, None)[0]) == 4
    workspace_api._SLIP_POOL.clear()


def test_cs2_pool_applies_the_30_second_snapshot_rule(monkeypatch):
    now = datetime.now(timezone.utc)
    snap = _cs2_snap([_cs2_row("a", "m1", "slug-1", "p1"), _cs2_row("b", "m2", "slug-2", "p2")], now)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: snap)
    monkeypatch.setattr(workspace_api, "record_of", lambda x: x["_rec"])
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_MORE", raising=False)
    workspace_api._SLIP_POOL.clear()
    snap["at"] = time.time() - 5                                # a healthy CS2 board is rebuilt every 5 s
    assert len(workspace_api._slip_pool(_Srv(), "cs2", None)[0]) == 2
    snap["at"] = time.time() - (workspace_api.SNAP_MAX_AGE_S + 5)
    legs, why = workspace_api._slip_pool(_Srv(), "cs2", None)
    assert legs == [] and why.get("stale") == 2
    workspace_api._SLIP_POOL.clear()


def test_lol_quote_age_rule_is_on_by_default_and_matches_check_leg(monkeypatch):
    now = datetime.now(timezone.utc)
    rows = [(rec("lol", rid=f"l{i}", event=f"e{i}", player=f"p{i}", team=f"T{i}", grade="A", now=now), "f", True) for i in range(3)]
    snap = _nba_snap(rows)
    snap["index"][("prizepicks", "l0")]["checked"] = datetime.fromtimestamp(time.time() - 1200, timezone.utc).isoformat()   # 20 min
    snap["index"][("prizepicks", "l1")]["checked"] = datetime.fromtimestamp(time.time() - 60, timezone.utc).isoformat()
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: snap)
    monkeypatch.setenv("AUTOBUILD_UNTRACKABLE_OUT", "0")
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_LOL", raising=False)
    workspace_api._SLIP_POOL.clear()
    legs, why = workspace_api._slip_pool(_Srv(), "lol", None)                  # default on (unpark-1220)
    assert [l["row_id"] for l in legs] == ["l1"] and why.get("stale") == 2       # 20 min old, and no re-read time at all
    for off in ("0", "false", "off"):                                           # rollback: the pool as before
        monkeypatch.setenv("AUTOBUILD_POOL_AGE_LOL", off)
        workspace_api._SLIP_POOL.clear()
        assert len(workspace_api._slip_pool(_Srv(), "lol", None)[0]) == 3, off
    workspace_api._SLIP_POOL.clear()


def test_a_lol_slate_with_fresh_quotes_still_fills_by_default(monkeypatch):
    """unpark-1220: the LoL worker re-reads each open market about every 2 minutes, so a healthy slate keeps every leg with the
    rule on (no live LoL slate was open on 2026-12-20 07:15Z to show it on production)."""
    now = datetime.now(timezone.utc)
    rows = [(rec("lol", rid=f"l{i}", event=f"e{i}", player=f"p{i}", team=f"T{i}", grade="A", now=now), "f", True) for i in range(6)]
    snap = _nba_snap(rows)
    for i in range(6):
        snap["index"][("prizepicks", f"l{i}")]["checked"] = datetime.fromtimestamp(time.time() - 30 * (i + 1), timezone.utc).isoformat()
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: snap)
    monkeypatch.setenv("AUTOBUILD_UNTRACKABLE_OUT", "0")
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_LOL", raising=False)
    workspace_api._SLIP_POOL.clear()
    legs, why = workspace_api._slip_pool(_Srv(), "lol", None)
    assert len(legs) == 6 and not why.get("stale")
    workspace_api._SLIP_POOL.clear()


# ------------------------------------------------------------------------------------------------ W12: one CS2 match, two identities

def _cs2_row(rid, match_id, slug, player, stat="kills", line_type="standard", book="prizepicks", p=0.62):
    now = datetime.now(timezone.utc)
    r = rec("cs2", book=book, rid=rid, event=match_id or slug, player=player, team="TA" if player in ("p1", "p3") else "TB", stat=stat, p=p,
            line_type=line_type, now=now)
    # Match the native proof that the publisher and the final slip recheck both require.
    return {"match_id": match_id, "match_slug": slug, "_rec": r, "p": p,
            "line": r["offer"]["line"], "graded_line": r["offer"]["line"], "graded_model": "test-version"}


def _cs2_snap(rows, now):
    return {"body": object(), "index": {(x["_rec"]["offer"]["platform"], x["_rec"]["offer"]["offer_id"]): x for x in rows},
            "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}, "at": time.time()}


@pytest.mark.parametrize("canon", ["1", "0"])
def test_same_cs2_match_under_slug_and_id_is_one_match(monkeypatch, canon):
    now = datetime.now(timezone.utc)
    rows = [_cs2_row("a", "m1", "slug-x", "p1"), _cs2_row("b", None, "slug-x", "p2"),          # one match: id on a, slug only on b
            _cs2_row("c", None, "slug-x", "p1", line_type="standard", p=0.6)]                 # p1's kills again under the slug
    rows[2]["line"] = rows[2]["graded_line"] = rows[2]["_rec"]["offer"]["line"] = 21.5
    snap = _cs2_snap(rows, now)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: snap)
    monkeypatch.setattr(workspace_api, "record_of", lambda x: x["_rec"])
    monkeypatch.setenv("AUTOBUILD_CS2_CANON", canon)
    workspace_api._SLIP_POOL.clear()
    legs, _why = workspace_api._slip_pool(_Srv(), "cs2", None)
    events = {l["row_id"]: l["event"] for l in legs}
    props = {l["row_id"]: l["prop"] for l in legs}
    if canon == "1":
        assert set(events.values()) == {"m1"} and props["a"] == props["c"]
        b = sq.build(workspace_api._ranked(legs), {"platform": "prizepicks", "entry_type": "power", "count": 2, "size": 2, "lines": "all"})
        assert b["slips"] == [] and b["shortage"]                                            # one match: no 2-pick spread slip
    else:
        assert events["b"] == "slug-x" and props["a"] != props["c"]
    workspace_api._SLIP_POOL.clear()


# ------------------------------------------------------------------------------------------------ acceptance rules (brief section 4)

def _legs(records, now):
    return sq.pool(records, now=now, research_ok=True)[0]


def _many(now, n=12, sports=("nba",), book="prizepicks"):
    out = []
    for sp in sports:
        for i in range(n):
            out.append(rec(sp, book=book, rid=f"{sp}-{book}-{i}", event=f"{sp}-e{i}", player=f"{sp}p{i}", team=f"{sp}T{i}",
                           stat=("points", "assists", "rebounds")[i % 3], side=("over", "under")[i % 2], p=0.56 + (i % 7) / 100, now=now))
    return out


def test_pool_and_build_ignore_record_order():
    now = datetime.now(timezone.utc)
    records = _many(now, 10, ("nba", "nfl")) + _many(now, 10, ("nba", "nfl"), "underdog")
    base = None
    for seed in range(5):
        recs = list(records)
        random.Random(seed).shuffle(recs)
        legs = _legs(recs, now)
        got = []
        for platform, et in (("prizepicks", "power"), ("underdog", "standard")):
            for size in (2, 3, 4, 5, 6):
                for no_repeat in (False, True):
                    for mix in (("any", "mixed", "single") if platform == "prizepicks" else ("any",)):
                        b = sq.build(legs, {"platform": platform, "entry_type": et, "count": 4, "size": size, "no_repeat": no_repeat, "mix": mix,
                                            "lines": "all"})
                        got.append(([sorted(l["key"] for l in s["legs"]) for s in b["slips"]], b["shortage"]))
        if base is None:
            base = got
        assert got == base, seed


def test_no_repeat_holds_across_the_whole_batch_by_canonical_prop():
    now = datetime.now(timezone.utc)
    b = sq.build(_legs(_many(now, 18), now), {"platform": "prizepicks", "entry_type": "power", "count": 8, "size": 2, "no_repeat": True, "lines": "all"})
    props = [l["prop"] for s in b["slips"] for l in s["legs"]]
    assert len(b["slips"]) == 8 and len(props) == len(set(props)) == 16            # 8 asked -> 8 valid when feasible


def test_eight_asked_and_not_feasible_returns_only_valid_slips_and_the_constraint():
    now = datetime.now(timezone.utc)
    b = sq.build(_legs(_many(now, 5), now), {"platform": "prizepicks", "entry_type": "power", "count": 8, "size": 2, "no_repeat": True, "lines": "all"})
    props = [l["prop"] for s in b["slips"] for l in s["legs"]]
    assert len(b["slips"]) == 2 and len(set(props)) == len(props)                    # 5 props hold 2 prop-disjoint 2-pick slips
    assert b["shortage"].startswith("No props were repeated")
    for s in b["slips"]:
        assert not sq.problems(s["legs"], "prizepicks", "power")


def test_unavailable_demon_and_goblin_sides_never_enter_the_pool():
    now = datetime.now(timezone.utc)
    demon = rec("nba", rid="dem", event="e1", player="d", team="TD", side="under", line_type="demon", now=now)
    demon["offer"]["under"]["offered"] = False                       # PrizePicks demons are Over only
    goblin = rec("nba", rid="gob", event="e2", player="g", team="TG", side="under", line_type="goblin", now=now)
    goblin["offer"]["under"]["offered"] = False
    ok = rec("nba", rid="ok", event="e3", player="o", team="TO", side="over", line_type="goblin", now=now)
    ok["offer"]["under"]["offered"] = False                          # the offered side of a goblin stays a leg
    legs, why = sq.pool([demon, goblin, ok], now=now, research_ok=True)
    assert [l["row_id"] for l in legs] == ["ok"] and why == {"side": 2}


def test_mixed_sports_follow_each_platforms_rules():
    now = datetime.now(timezone.utc)
    legs = _legs(_many(now, 6, ("nba", "nfl")) + _many(now, 6, ("nba", "nfl"), "underdog"), now)
    pp = sq.build(legs, {"platform": "prizepicks", "entry_type": "power", "count": 4, "size": 3, "mix": "mixed", "lines": "all"})
    assert pp["slips"] and all(len({l["sport"] for l in s["legs"]}) >= 2 for s in pp["slips"])
    assert all(not sq.problems(s["legs"], "prizepicks", "power") for s in pp["slips"])
    ud = sq.build(legs, {"platform": "underdog", "entry_type": "standard", "count": 6, "size": 3, "mix": "any", "lines": "all"})
    assert ud["slips"] and all(len({l["sport"] for l in s["legs"]}) == 1 for s in ud["slips"])     # Underdog: no mixed-sport entry
    allowed = {s: True for s in workspace_api.SLIP_SPORTS}
    assert workspace_api._gen_opts({"platform": "underdog", "type": "standard", "sports": "nba,nfl", "mix": "mixed"}, allowed)[0] is None


def test_same_match_legs_and_modified_lines_print_no_payout_or_all_hit():
    now = datetime.now(timezone.utc)
    a = rec("nba", book="underdog", rid="a", event="e1", player="a", team="TA", side="over", now=now)
    b = rec("nba", book="underdog", rid="b", event="e1", player="b", team="TB", side="over", stat="assists", now=now)
    legs = _legs([a, b], now)
    for l in legs:
        l["multiplier"] = 1.0
    s = sq.build(legs, {"platform": "underdog", "entry_type": "standard", "count": 1, "size": 2, "same_match": True, "lines": "all"})["slips"]
    assert s and s[0]["same_match"] and s[0]["all_hit"] is None and s[0]["payout"] is None
    g1 = rec("nba", rid="g1", event="e5", player="x", team="TX", line_type="goblin", now=now)
    g2 = rec("nba", rid="g2", event="e6", player="y", team="TY", now=now)
    assert sq.payout("prizepicks", "power", _legs([g1, g2], now)) is None                       # a goblin modifies the payout: none printed


# ------------------------------------------------------------------------------------------------ over HTTP: the shared build key

from tests.test_slip_generate_api import gen  # noqa: E402
from tests.test_workspace_api import env  # noqa: E402,F401  (the fixture)


def test_market_filter_is_part_of_the_shared_build_key(env):
    """Two members asking within GEN_TTL with different markets never receive each other's batch."""
    st, all_markets = gen(env, slips=2)
    st2, kills = gen(env, user="u2", slips=2, stats="cs2:kills")
    assert st == st2 == 200
    assert all_markets["options"]["stats"] == [] and kills["options"]["stats"] == ["cs2:kills"]
    assert all(l["stat"] == "kills" for s in kills["slips"] for l in s["legs"])
    stages = {s["key"]: s for s in kills["pool"]["stages"]}
    assert stages["line_rule"]["kept"] == kills["pool"]["eligible"]["legs"]
    st3, hs = gen(env, user="u4", slips=2, stats="cs2:hs")                     # the fixture's eligible legs are all kills lines
    assert st3 == 200 and hs["options"]["stats"] == ["cs2:hs"] and not hs["slips"] and "in the chosen markets" in hs["shortage"]
    assert {s["key"]: s for s in hs["pool"]["stages"]}["filters"]["dropped"].get("market", 0) > 0
    assert gen(env, user="u3", stats="cs2:<x>")[0] == 400

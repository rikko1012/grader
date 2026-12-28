"""gen-2: the released sports in the slip generator with the letters members read on the board (gen_sports.board_row). Real routes over HTTP on
the stub NBA board: made slip -> recheck -> Track -> receipt -> shared slip, the forged and moved legs, and every reason that still keeps a line off."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

import gen_sports
import grade_every
import picklog
import server
import slip_quality as sq
import workspace_api
import workspace_sports
from tests import test_dota_grades_on as dota
from tests.test_dota_forecast_show import journal, show  # noqa: F401
from tests.test_every_track_1223 import mine, setup
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_slip_expansion_1126 import exp  # noqa: F401
from tests.test_workspace_all_sports import env, fresh, get, idem, track  # noqa: F401
from tests.test_workspace_api import API, call, fresh as fresh_board
from tests.test_workspace_dota_ud import isolated, join_ud_threads, ud_loaded  # noqa: F401  (autouse there)
from tests.workspace_other_fixture import event, forecast, market, quote

OWN = {"v": "cf-2", "ln": "over", "pl": .66, "gr": "A", "e": 9.0, "g": 9.0, "c": 3, "cw": [], "s": 3.0}


def rows(n=6, own=0, p=.72, first=10, stat="assists", pays=1.0, **kw):
    """n players in n games, both apps, both sides offered, a forecast; the first `own` with the sport's own live A, the others held back."""
    markets, events, fcs, start = [], {}, {}, datetime.now(timezone.utc) + timedelta(hours=3)
    for i in range(first, first + n):
        home, away, eid = f"H{i}", f"A{i}", f"nba:espn:40{i}"
        events[eid] = event(home, away, start + timedelta(minutes=5 * i))
        a, b = f"fc-dddddddd{2 * i:08x}", f"fc-dddddddd{2 * i + 1:08x}"
        fcs[a] = forecast(p, round(1 - p, 4), 9.6, line=7.5, iv=[5.0, 14.0])
        fcs[b] = dict(fcs[a])
        x = {"x": dict(OWN, pl=p)} if i < first + own else {}
        markets.append(market("nba", eid, f"nba:player:espn:{i}", f"Player {i}", "G", home, f"nba:team:espn:{home}", stat,
                              [quote("underdog", f"ud:g{i}", 7.5, a, mult=[pays, 1.0], **x, **kw), quote("prizepicks", f"pp:g{i}", 7.5, b, **x, **kw)]))
    return markets, events, fcs


def put(fx, *parts):
    doc, view = fx.sports.boards["nba"]
    doc.update(markets=[m for p in parts for m in p[0]], events={k: v for p in parts for k, v in p[1].items()}, fc={k: v for p in parts for k, v in p[2].items()},
               built_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    view["rows"] = {}
    fresh()
    workspace_api.reset()
    grade_every.reset()


@pytest.fixture
def nba(env, monkeypatch):  # noqa: F811
    setup(env, monkeypatch)
    env.src = {"books": []}
    for k in ("SLIP_QUALITY_V2", "SLIP_DROP_C", "SLIP_SKIP_MARKETS", "SLIP_BOOK_CHECK", "SLIP_FILL_EMPTY", "SCOUT_GEN_BOARD_LETTERS"):       # as live
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    put(env, rows())
    yield env
    grade_every.reset()


def make(fx, user="u1", **q):
    q = dict({"platform": "underdog", "type": "standard", "slips": 2, "picks": 2, "sports": "nba"}, **q)
    return call(fx, "GET", API + "generate?" + "&".join(f"{k}={v}" for k, v in q.items()), user=user)


def picks(doc):
    return [l for s in doc["slips"] for l in s["legs"]]


def seen(fx, l=None, **by):
    st, doc = get(fx, "board?sport=nba")
    assert st == 200, doc
    if l is None:
        return next(r for r in doc["records"] if r["player"]["name"] == by["who"] and r["offer"]["platform"] == by.get("book", "underdog"))
    return next(r for r in doc["records"] if (r["offer"]["platform"], r["offer"]["offer_id"]) == (l["book"], l["row_id"]))


def wire(r, **kw):
    """The leg the page sends for a generated pick (web/upgrade.js makeLeg + wireLeg)."""
    s, o = r["scout"], r["offer"]
    return dict({"id": "|".join(str(x) for x in (r["sport"], r["event"]["id"], r["player"]["id"], r["market"]["stat"], r["market"]["period"], o["platform"], s["side"], o["line"])),
                 "sport": r["sport"], "book": o["platform"], "row_id": o["offer_id"], "side": s["side"], "line": o["line"], "rev": o["revision"], "read_rev": s["read_rev"],
                 "shown_p": s["p_side"], "shown_grade": s["grade"], "shown_units": s["units"], "team": r["player"]["team"], "player": r["player"]["name"],
                 "event": r["event"]["id"]}, **kw)


def recheck(fx, legs, automated=True):
    st, doc = call(fx, "POST", API + "recheck", {"idem": idem(), "legs": legs, "automated": automated, "entry_types": {legs[0]["book"]: "standard"}}, user="u1")
    assert st == 200, doc
    return doc["legs"]


def snap_of(fx, sport="nba"):
    return workspace_api._sport_snap(server, sport)


def pool(sport="nba", books=None):
    """(legs, excluded per app) of the shared pool, read as a build reads it."""
    snap, books = workspace_api._sport_snap(server, sport), {}
    legs, _why = workspace_api._slip_pool_of(snap, sport, None, books, srv=server)
    return legs, books


# ------------------------------------------------------------------------------------------------------------- the whole way
@pytest.mark.parametrize("app, kind", [("underdog", "standard"), ("prizepicks", "power")])
def test_a_made_pick_is_the_boards_own_grade_through_check_track_receipt_and_share(nba, app, kind):
    import community_slips as cs
    import distinct_api
    st, doc = make(nba, platform=app, type=kind)
    assert st == 200 and len(doc["slips"]) == 2 and not doc.get("note"), json.dumps(doc)[:2500]
    assert doc["pool"]["eligible"]["legs"] == 6 and len({l["row_id"] for l in picks(doc)}) == 4
    made = doc["slips"][0]["legs"]
    shown = [seen(nba, l) for l in made]
    for l, r in zip(made, shown):
        s = r["scout"]
        assert s["ap"] and s["grade"] in sq.NEWER_GRADES and s["units"] > 0 and (l["side"], l["p"], l["line"]) == (s["side"], s["p_side"], r["offer"]["line"])
    legs = [wire(r) for r in shown]
    got = recheck(nba, legs)
    for l, r in zip(legs, shown):
        s, v = r["scout"], got[l["id"]]
        assert v["ok"], v["problems"]
        assert (v["current"]["shown"]["grade"], v["current"]["shown"]["units"], v["current"]["shown"]["p"]) == (s["grade"], s["units"], s["p_side"])
    st, out = track(nba, legs, app, kind)
    assert st == 200, out
    kept = {x["id"]: x for x in mine(nba)["receipts"]}
    for rc, r in zip(out["receipts"], shown):
        s, v = r["scout"], kept[rc["id"]]
        assert (v["grade"], v["units"], v["displayed_p"], v["line"]) == (s["grade"], s["units"], s["p_side"], r["offer"]["line"])
        assert v["every"]["settles"] is True and v["forecast_id"].startswith("fc-dddddddd")
    raw = distinct_api.board(server, "nba")[0].by_offer                       # what a share reads: the board without the layer's own numbers
    for l, r in zip(legs, shown):
        rec = raw[(app, l["row_id"])]
        assert not rec["scout"].get("ga") and cs._why_not(rec, l["side"], datetime.now(timezone.utc).timestamp()) is None
        card = cs._leg(rec, l["side"])
        assert (card["grade"], card["units"], card["chance"]) == (r["scout"]["grade"], r["scout"]["units"], round(r["scout"]["p_side"], 6))


def test_forged_moved_and_turned_legs_are_refused(nba, monkeypatch):
    good = wire(seen(nba, who="Player 10"))

    def codes(l):
        v = recheck(nba, [l])[l["id"]]
        return [] if v["ok"] else [p["code"] for p in v["problems"]]
    assert codes(good) == []
    for change in (dict(shown_grade="A+"), dict(shown_units=5.0), dict(shown_p=.91)):
        assert "display_mismatch" in codes(dict(good, **change)), change
    assert codes(dict(good, line=8.5)) and codes(dict(good, side="under")) and codes(dict(good, row_id="s-000000000000000000000000"))
    # Prop of the Day calls the same check without the generator's word: as before
    ask = lambda **kw: workspace_api._check_one(server, good, None, {}, datetime.now(timezone.utc), {"nba": True}, automated=True, **kw)
    assert ask(generated=True)["ok"] and not ask()["ok"]
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    assert not ask(generated=True)["ok"] and codes(good)


def test_a_pick_whose_grade_fell_or_whose_player_was_ruled_out_is_refused(nba):
    good = wire(seen(nba, who="Player 10"))
    put(nba, rows(p=.52))                                              # the same offers, a chance the board calls no B
    s = seen(nba, who="Player 10")["scout"]
    assert s["grade"] not in sq.NEWER_GRADES
    v = recheck(nba, [dict(good, shown_p=s["p_side"], shown_grade=s["grade"], shown_units=s["units"], read_rev=s["read_rev"], side=s["side"])])
    assert not next(iter(v.values()))["ok"]
    put(nba, rows(x={"b": "av_out", "t": "Ruled out of this game"}))
    assert not recheck(nba, [good])[good["id"]]["ok"] and not pool()[0]


# ------------------------------------------------------------------------------------------------------------- which lines
def change(raw, **kw):
    out = json.loads(json.dumps(raw))
    for path, v in kw.items():
        at, keys = out, path.split("__")
        for k in keys[:-1]:
            at = at.setdefault(k, {})
        at[keys[-1]] = v
    return out


@pytest.mark.parametrize("why, kw", [
    ("side", dict(offer__under={"offered": False})),
    ("held", dict(state={"kind": "unavailable", "reason": "x"})),
    ("held", dict(scout__hold={"label": "No grade", "reason": "Out", "short": "Ruled out"})),
    (None, dict(event__lock_utc="2020-01-01T00:00:00Z", event__start_utc="2020-01-01T00:00:00Z")),
    ("side", dict(scout__offer_fact={"actionable": False, "kind": "model_side_not_offered"})),
    ("degenerate", dict(scout__p_side=.97, scout__p_over=.97, scout__p_under=.03)),
    ("degenerate", dict(scout__projection=.2)),
    (None, dict(market__line_type="demon")), (None, dict(market__line_type="goblin")), (None, dict(extra=True)),
])
def test_every_real_reason_still_keeps_a_line_off(nba, why, kw):
    get(nba, "board?sport=nba")
    snap = snap_of(nba)
    x = next(v for k, v in snap["index"].items() if k[0] == "underdog")
    raw, now = gen_sports.raw_of("nba", x), datetime.now(timezone.utc)
    good, _ = gen_sports.board_row("nba", x, raw, snap)
    assert good and sq.exclusion(good, now, None, True) is None
    bad = change(raw, **kw)
    new, got = gen_sports.board_row("nba", x, bad, snap)
    assert (new is None or sq.exclusion(new, now, None, True) is not None), (why, new and new["scout"])
    left, = gen_sports.with_board("nba", [bad], [(x, bad)], snap, now)
    assert sq.exclusion(left, now, None, True) is not None
    if why:
        assert sq.exclusion(left, now, None, True) == why, sq.exclusion(left, now, None, True)


def test_a_stale_feed_a_side_the_books_oppose_and_a_result_nobody_can_read_stay_out(nba):
    get(nba, "board?sport=nba")
    snap, now = snap_of(nba), datetime.now(timezone.utc)
    x = next(v for k, v in snap["index"].items() if k[0] == "underdog")
    raw = gen_sports.raw_of("nba", x)
    good, _ = gen_sports.board_row("nba", x, raw, snap)
    assert sq.exclusion(good, now, {"underdog": {"state": "stale"}}, True) == "feed"
    against = dict(good, market_chance={"p_over": .40, "p_under": .60, "sources": 3})
    assert sq.exclusion(against, now, None, True) == "sharp_disagree"
    spare = []
    assert sq.pool([against], None, now, reserve=spare)[0] == [] and spare == []          # nor as a pick for an empty batch
    assert gen_sports.board_row("nba", dict(x, fid=None, g=None), change(raw, event__id="nba:underdog:g1", player__id="nba:underdog:p1"), snap) == (None, "settle")


@pytest.mark.parametrize("historical_floor", [False,True])
@pytest.mark.parametrize("own, kind", [(dict(pe=False), "no_edge"), (dict(pb=True), "push_basis"), (dict(ga="ga-1"), "grade_only"), (dict(pe=False, ga="ga-1"), "no_edge"), (dict(pb=True, ga="ga-1"), "push_basis")])
def test_the_sports_own_letter_at_no_stake_of_its_own_goes_on_with_the_boards(nba, own, kind, historical_floor, monkeypatch):
    """Luka Doncic Under 7.5 assists, Dec 24: the sport's own A, opened without a stake of its own (scout.ga, no ap), 1U on the board."""
    import community_slips as cs
    import distinct_api
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0" if historical_floor else "1")
    put(nba, rows(x=dict(OWN, pl=.72, **own)))
    snap = snap_of(nba)
    raw = gen_sports.raw_of("nba", next(v for k, v in snap["index"].items() if k[0] == "underdog"))
    assert raw["scout"]["grade"] == "A" and raw["scout"]["no_stake"] == kind and bool(raw["scout"].get("ga")) == bool(own.get("ga")) and sq.exclusion(raw, datetime.now(timezone.utc), None, True) == "no_stake"
    st, doc = make(nba)
    if kind in ("no_edge", "push_basis"):
        # A conflicting cached letter must obey the price veto, even on a
        # board built before the worker started demoting this quote to Lean.
        assert st == 200 and not doc["slips"]
        shown = grade_every.member_row("nba", raw)["scout"]
        # The raw price veto stays binding. Where the same opened letter also
        # has no history, the member receives the missing-sample warning first.
        missing = bool(own.get("ga")) and not historical_floor
        if missing:
            assert all(raw["history"][k] is None for k in ("l5", "l10", "l20"))
        assert shown["grade"] == "A" and shown["units"] == 0
        assert shown["no_stake"] == ("missing_history" if missing else kind)
        assert not shown.get("stake_basis") and not shown.get("stake_until")
        return
    if kind == "grade_only" and not historical_floor:
        assert all(raw["history"][k] is None for k in ("l5","l10","l20"))
        assert st == 200 and not doc["slips"] and doc["pool"]["excluded"]["grade"] == 12
        shown = grade_every.member_row("nba", raw)["scout"]
        assert shown["grade"] == "A" and shown["units"] == 0 and shown["no_stake"] == "missing_history"
        return
    assert len(doc["slips"]) == 2 and all(l.get("board") for l in picks(doc)), doc["pool"]
    rs = [seen(nba, l) for l in doc["slips"][0]["legs"]]
    assert all(r["scout"]["grade"] == "A" and r["scout"]["units"] > 0 for r in rs)
    assert all(r["scout"]["stake_basis"] == "board" and r["scout"]["units_model"] == 0 for r in rs)
    legs = [wire(r) for r in rs]
    got = recheck(nba, legs)
    assert all(v["ok"] for v in got.values()), got
    st, out = track(nba, legs, "underdog", "standard")
    assert st == 200, out
    v = {i["id"]: i for i in mine(nba)["receipts"]}[out["receipts"][0]["id"]]
    assert (v["grade"], v["units"], v["displayed_p"]) == ("A", rs[0]["scout"]["units"], rs[0]["scout"]["p_side"]) and not v.get("no_result")
    assert not any(r["scout"].get("ap") for r in rs)
    by = distinct_api.board(server, "nba")[0].by_offer
    for l, r in zip(legs, rs):
        rec = by[("underdog", l["row_id"])]
        assert cs._why_not(rec, l["side"], datetime.now(timezone.utc).timestamp()) is None
        card = cs._leg(rec, l["side"])
        assert (card["grade"], card["units"]) == ("A", r["scout"]["units"])
    forged = dict(legs[0], shown_units=9)
    assert not recheck(nba, [forged])[forged["id"]]["ok"]


# ------------------------------------------------------------------------------------------------------------- order
def test_the_sports_own_letters_come_first_and_leans_only_when_nothing_is_left(nba):
    put(nba, rows(6, own=4))
    st, doc = make(nba, slips=2)
    assert not any(l.get("board") for l in picks(doc)) and {l["player"] for l in picks(doc)} == {f"Player {i}" for i in range(10, 14)}
    st, doc = make(nba, slips=3, repeats="none")                                      # four of its own, six places
    got = picks(doc)
    assert len(got) == 6 and [bool(l.get("board")) for l in got] == [False] * 4 + [True] * 2 and not doc.get("note")
    legs, _ = pool()
    assert sorted({sq.last_of(l) for l in legs}) == [0.0, sq.BOARD_LAST] and sq.LAST > sq.BOARD_LAST


@pytest.mark.parametrize("own", [1, 2])
def test_one_player_is_not_on_every_slip_while_fresh_letters_are_left(nba, own):
    """Independent check, Dec 24: one letter of its own and twelve usable players = that player on 6 of 6 slips; one miss lost the batch."""
    put(nba, rows(12, own=own))
    st, doc = make(nba, slips=6, picks=3)
    slips = [[l["player"] for l in s["legs"]] for s in doc["slips"]]
    assert len(slips) == 6 and all(len(set(s)) == 3 for s in slips), slips
    first = {l["player"] for l in doc["slips"][0]["legs"] if not l.get("board")}
    assert len(first) == own, slips                                                   # its own letters still open the batch ...
    most = max(sum(x in s for s in slips) for x in {x for s in slips for x in s})
    assert most <= 3, slips                                                           # ... 18 places, 12 or more players: nobody carries it


def test_a_line_the_board_calls_a_lean_is_counted_as_graded_below_the_cut(nba):
    put(nba, rows(6, p=.52))
    legs, books = pool()
    assert not legs and books["underdog"]["why"] == {"grade": 6}
    st, doc = make(nba)
    assert st == 200 and not doc["slips"]


# ------------------------------------------------------------------------------------------------------------- a short batch
def short(board, c, lean):
    """`board` letters only the board shows, then the sport's own reserve: `c` C's and `lean` B's that are Leans because their side pays 0.8x."""
    return [rows(board), rows(c, first=40, p=.57, x=dict(OWN, pl=.57, gr="C")), rows(lean, first=60, p=.60, x=dict(OWN, pl=.60, gr="B"), pays=.8)]


@pytest.mark.parametrize("app, kind, board, c, lean, size", [("prizepicks", "power", 2, 6, 0, 2), ("prizepicks", "power", 3, 6, 0, 3), ("prizepicks", "power", 4, 6, 0, 3),
                                                             ("underdog", "standard", 3, 0, 8, 3), ("underdog", "standard", 3, 4, 4, 3)])
def test_a_few_board_letters_never_make_a_batch_shorter(nba, monkeypatch, app, kind, board, c, lean, size):
    put(nba, *short(board, c, lean))
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    before = make(nba, platform=app, type=kind, slips=6, picks=size)[1]
    assert len(before["slips"]) == 6 and not any(l.get("board") for l in picks(before)), before["shortage"]
    monkeypatch.delenv("SCOUT_GEN_BOARD_LETTERS")
    fresh()
    doc = make(nba, platform=app, type=kind, slips=6, picks=size)[1]
    assert len(doc["slips"]) == 6 and doc["shortage"] is None, (len(doc["slips"]), doc["shortage"])
    grade = {(r["offer"]["platform"], r["offer"]["offer_id"]): r["scout"]["grade"] for r in get(nba, "board?sport=nba")[1]["records"]}
    got = [[("board" if l.get("board") else grade[(l["book"], l["row_id"])]) for l in s["legs"]] for s in doc["slips"]]
    assert set(got[0]) == {"board"} and {x for s in got for x in s} <= {"board", "C", "Lean"}, got       # letters first ...
    if c and not lean:
        assert "Lean" not in {x for s in got for x in s} and "C grades" in doc["note"], (got, doc["note"])
    for kinds, s in zip(got, doc["slips"]):                                                              # ... and only the slips that hold one say so
        said = workspace_api.LEAN_NOTE if "Lean" in kinds else workspace_api.RESERVE_NOTE if "C" in kinds else ""
        assert s["why"].endswith(said) and ("Too few" in s["why"]) == bool(said)
    st = doc["pool"]["stages"]
    assert st and st[-1]["kept"] == doc["pool"]["eligible"]["legs"] and all(v > 0 for x in st for v in x["dropped"].values()), st


def test_the_switch_never_returns_fewer_slips_on_any_board(nba, monkeypatch):
    """Random pools through slip_quality.build itself: with the letters on, no request comes back shorter than without them."""
    import random
    rnd, tried = random.Random(1224), 0
    for _ in range(40):
        put(nba, *short(rnd.randint(0, 4), rnd.randint(0, 5), rnd.randint(0, 4)), rows(rnd.randint(0, 3), own=3, first=80))
        app, kind = rnd.choice((("prizepicks", "power"), ("underdog", "standard")))
        q = dict(platform=app, type=kind, slips=rnd.randint(1, 8), picks=rnd.randint(2, 4), repeats=rnd.choice(("allow", "none", "players")), side=rnd.choice(("any", "any", "over")))
        n = []
        for on in ("0", "1"):
            monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", on)
            fresh()
            st, doc = make(nba, user=f"u{_}{on}", **q)
            assert st == 200, doc
            n.append(len(doc["slips"]))
        assert n[1] >= n[0], (q, n)
        tried += n[1] > 0
    assert tried > 20


# ------------------------------------------------------------------------------------------------------------- lines only the apps' newest lists have
def newest(fx, n=4, line=4.5, at=None, first=10, stat="rebounds", shift=0, logs=True, **kw):
    """The apps' newest PrizePicks list over the stub board: n players of the board's games with a stat the full board has not got, and their last games."""
    import workspace_listings as wl
    from tests.test_every_track_1223 import item, listing
    now, ev = datetime.now(timezone.utc), fx.sports.boards["nba"][0]["events"]
    out, series = [], {}
    for i in range(first, first + n):
        start = int(datetime.fromisoformat(ev[f"nba:espn:40{i}"]["start_utc"].replace("Z", "+00:00")).timestamp()) + shift
        r = item(f"77{i}", start, stat=stat, line=line, scope="full_game", who=f"Player {i}", club=f"H{i}", opp=f"A{i}", **kw)
        out.append(r)
        series[wl._binding("nba", r)] = [str(i), [[(now - timedelta(days=2 * k + 1)).strftime("%Y-%m-%d"), "MIA", v] for k, v in enumerate((9, 8, 7, 9, 8, 10, 9, 7, 8, 9))], None]
    fx.src = listing(at or now.timestamp() - 5, *out, series=series if logs else None)
    wl.LIVE.clear()
    wl._SOURCES.clear()
    fresh()
    workspace_api.reset()
    grade_every.reset()
    return [r for r in get(fx, "board?sport=nba")[1]["records"] if r["offer"]["offer_id"].startswith("i-")]


@pytest.fixture
def legacy_inventory_policy(monkeypatch):
    """Keep the full pre-veto lifecycle under the documented rollback."""
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")


@pytest.mark.parametrize("opts", [{}, {"shift": 600}, {"logs": False}, {"line": 8.5}, {"u": False}])
def test_new_list_entries_stay_visible_but_out_of_automatic_slips(nba, opts, monkeypatch):
    monkeypatch.delenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", raising=False)
    put(nba, rows(4, p=.52))
    recs = newest(nba, **opts)
    assert len(recs) == 4
    for r in recs:
        assert r["inventory_only"] and r["research_only"] and r["slip_ok"] is False
        assert r["scout"]["units"] == 0
    legs, books = pool()
    assert not legs and books["prizepicks"]["source"] == 8
    st, d = make(nba, mode="around", around=f"nba|prizepicks|{recs[0]['offer']['offer_id']}",
                 platform="prizepicks", type="power")
    assert st == 200 and not d["slips"]


def test_legacy_line_only_the_newest_list_has_goes_the_whole_way(nba, monkeypatch, legacy_inventory_policy):
    """Keep the rollback path covered through tracked results and sharing."""
    import community_slips as cs
    import distinct_api
    import every_track
    import workspace_listings as wl
    put(nba, rows(4, p=.52))                                              # nothing of the full board is a B
    recs = newest(nba)
    assert len(recs) == 4 and all(r["inventory_only"] and r["scout"]["ap"] and r["scout"]["grade"] in sq.NEWER_GRADES and r["scout"]["units"] > 0 for r in recs), [r["scout"] for r in recs]
    q = dict(platform="prizepicks", type="power")
    st, doc = make(nba, **q)
    assert len(doc["slips"]) == 2 and all(l["row_id"].startswith("i-") and l["board"] for l in picks(doc)), (doc["shortage"], doc["pool"]["stages"])
    stages = doc["pool"]["stages"]
    assert stages[0]["kept"] == 8 and stages[-1]["kept"] == doc["pool"]["eligible"]["legs"] == 4 and stages[2]["dropped"] == {"grade": 4}, stages
    shown = [seen(nba, l) for l in doc["slips"][0]["legs"]]
    for l, r in zip(doc["slips"][0]["legs"], shown):
        assert (l["side"], l["p"], l["line"]) == (r["scout"]["side"], r["scout"]["p_side"], r["offer"]["line"])
    st, around = make(nba, mode="around", around=f"nba|prizepicks|{recs[0]['offer']['offer_id']}", **q)
    assert st == 200 and around["slips"] and all(any(l["row_id"] == recs[0]["offer"]["offer_id"] for l in s["legs"]) for s in around["slips"]), around.get("mode")
    legs = [wire(r) for r in shown]
    got = recheck(nba, legs)
    assert all(v["ok"] for v in got.values()), {k: v["problems"] for k, v in got.items()}
    for change in (dict(shown_grade="C"), dict(shown_units=5.0), dict(shown_p=.51), dict(line=legs[0]["line"] + 1), dict(rev="d-0"),
                   dict(side="under" if legs[0]["side"] == "over" else "over"), dict(row_id="i-000000000000000000000000")):
        assert not next(iter(recheck(nba, [dict(legs[0], **change)]).values()))["ok"], change
    ask = lambda **kw: workspace_api._check_one(server, legs[0], None, {}, datetime.now(timezone.utc), {"nba": True}, automated=True, **kw)
    assert ask(generated=True)["ok"] and not ask()["ok"]                   # Prop of the Day never takes one
    st, out = track(nba, legs, "prizepicks", "power")
    assert st == 200, out
    kept = {x["id"]: x for x in mine(nba)["receipts"]}
    for rc, r in zip(out["receipts"], shown):
        v, s = kept[rc["id"]], r["scout"]
        assert (v["grade"], v["units"], v["displayed_p"], v["line"]) == (s["grade"], s["units"], s["p_side"], r["offer"]["line"]) and v["every"]["settles"] is True
    leg = next(l for l in pool()[0] if l["row_id"] == legs[0]["row_id"])
    ref = workspace_api._settle_of(leg, {"nba": dict(snap_of(nba))})
    assert ref["ref"]["kind"] == every_track.BOX and ref["ref"]["line"] == leg["line"] and ref["start"]
    # shared, and read again by the Community tab while only that list has it
    now, by = datetime.now(timezone.utc).timestamp(), distinct_api.board(server, "nba")[0]
    rec = cs._row(by, "nba", "prizepicks", legs[0]["row_id"])
    assert cs._why_not(rec, legs[0]["side"], now) is None
    card = cs._leg(rec, legs[0]["side"])
    assert (card["grade"], card["units"]) == (shown[0]["scout"]["grade"], shown[0]["scout"]["units"])
    old, lines = dict(card, app="prizepicks"), {"nba": (by, {})}
    ok = lambda *_: True
    assert cs._leg_now(old, lines, ok, now) == {"st": "open"}
    assert cs._leg_now(dict(old, line=card["line"] + 1), lines, ok, now)["now"] == card["line"]
    assert cs._leg_now(dict(old, id="i-000000000000000000000000", stat="none"), lines, ok, now) == {"st": "closed"}
    monkeypatch.setattr(wl, "LIVE", {})
    assert cs._leg_now(old, lines, ok, now) == {}                          # the list was not read: nothing is said


def test_a_listed_line_leaves_the_pool_with_its_list(nba, monkeypatch, legacy_inventory_policy):
    import workspace_listings as wl
    put(nba, rows(4, p=.52))
    recs = newest(nba)
    legs = pool()[0]
    assert len(legs) == 4
    live = wl.LIVE["nba"]
    k = ("prizepicks", legs[0]["row_id"])
    moved = json.loads(live["cards"][k][0])
    moved["offer"].update(line=5.5, revision="d-new")
    monkeypatch.setitem(live["cards"], k, (wl._dump(moved),) + tuple(live["cards"][k][1:]))      # the app moved it
    assert len(workspace_api._held_legs("nba", legs)) == 3
    monkeypatch.delitem(live["cards"], k)                                                        # took it down
    assert len(workspace_api._held_legs("nba", legs)) == 3
    monkeypatch.setitem(live, "stop", 1)                                                         # its list is too old to be tracked
    assert workspace_api._held_legs("nba", legs) == []
    assert recs


@pytest.mark.parametrize("kw, why", [(dict(u=False), "side"), (dict(line=8.5), "grade"), (dict(shift=600), "settle"), (dict(logs=False), "held")])
def test_a_listed_line_without_both_sides_a_letter_or_a_result_stays_out(nba, kw, why, legacy_inventory_policy):
    """shift: a game Grader cannot match to its own; logs False: no game log, so no letter either."""
    put(nba, rows(4, p=.52))
    recs = newest(nba, **kw)
    if why == "settle":
        assert all(r["scout"]["grade"] in sq.NEWER_GRADES and r["scout"]["units"] > 0 for r in recs)         # the letter alone is not enough
    if why == "held":
        assert len(recs) == 4
        for r in recs:
            s = r["scout"]
            assert all(s.get(k) is None for k in ("side", "p_side", "p_over", "p_under", "grade"))
            assert s["units"] == 0 and s["hold"]["code"] == "no_side"
            assert r["research_only"] and not r["slip_ok"]
    legs, books = pool()
    if why == "held":
        assert books["prizepicks"]["why"] == {"grade": 4, "held": 4}
    assert not legs and books["prizepicks"]["source"] == 8 and books["prizepicks"]["why"].get(why, 0) == (8 if why == "grade" else 4), books


def test_with_the_switch_off_the_newest_lists_give_no_pick(nba, monkeypatch):
    put(nba, rows(4, p=.52))
    recs = newest(nba)
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    fresh()
    get(nba, "board?sport=nba")
    legs, books = pool()
    assert not legs and books["prizepicks"]["source"] == 4
    st, doc = make(nba, platform="prizepicks", type="power", mode="around", around=f"nba|prizepicks|{recs[0]['offer']['offer_id']}")
    assert not doc["slips"] and doc["mode"]["blocked"] == "gone"


# ------------------------------------------------------------------------------------------------------------- the edges
def test_the_apps_newest_lists_over_the_board_cost_one_pool_and_no_second_grading(env, monkeypatch):  # noqa: F811
    """NBA members read the apps' newest lists laid over the board. The pool has to grade that very body: another one would give the grades a
    new number on every read in turn, and each of those a new pool."""
    import distinct_api
    import workspace_listings
    setup(env, monkeypatch)
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setattr(workspace_listings, "TTL", 0, raising=False)
    doc = env.sports.boards["nba"][0]
    base = (list(doc["markets"]), dict(doc["events"]), dict(doc["fc"]))
    put(env, rows(6), base)
    snap = snap_of(env)
    laid = workspace_listings.view(server, "nba", snap)
    assert laid and laid["body"] is not snap["body"]                    # the lists really stand over this board
    made, real = [], sq.pool
    monkeypatch.setattr(sq, "pool", lambda *a, **k: made.append(1) or real(*a, **k))
    marks = []

    def round_():
        get(env, "board?sport=nba")
        marks.append(grade_every.mark("nba"))
        st, d = make(env, slips=1 + len(marks) % 3)
        marks.append(grade_every.mark("nba"))
        legs = [wire(seen(env, l)) for l in d["slips"][0]["legs"]]
        assert all(v["ok"] for v in recheck(env, legs).values())
        for l in legs:
            assert get(env, f"line?sport=nba&book={l['book']}&id={l['row_id']}")[0] == 200
        distinct_api.board(server, "nba")
        marks.append(grade_every.mark("nba"))
    for _ in range(3):
        round_()
    assert len(set(marks)) == 1 and marks[0] is not None and len(made) == 1, (marks, len(made))
    env.src = {"books": [dict(b, at=b["at"] + 1, rows=[r[:11] + [r[11] + 1] + r[12:] for r in b["rows"]]) for b in env.src["books"]]}     # the app moved its lines
    monkeypatch.setattr(workspace_listings, "_SOURCES", {})
    fresh()
    round_()
    round_()
    assert len(set(marks)) == 2 and len(made) == 2, (marks, len(made))


def test_the_switch_brings_every_sport_back_to_its_own_letters(nba, monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    workspace_api.reset()
    legs, books = pool()
    assert legs == [] and set(books["underdog"]["why"]) == {"held"}
    assert not make(nba)[1]["slips"] and "gen_board" not in get(nba, "me")[1]["features"]
    monkeypatch.delenv("SCOUT_GEN_BOARD_LETTERS")
    fresh()                                                            # the shared answer of these very options, a few seconds old
    assert len(make(nba)[1]["slips"]) == 2 and get(nba, "me")[1]["features"]["gen_board"] is True      # read per build, no restart
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")                       # no letters on the board: none here
    fresh()
    assert not make(nba)[1]["slips"]


def test_price_based_slips_keep_to_the_sports_own_letters(nba):
    import workspace_price_slips as ps
    legs, _ = pool()
    assert legs and all(l["board"] for l in legs)
    from workspace_ev import price_limits
    kind, now = max(price_limits().items(), key=lambda kv: kv[1])[0], datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"as_of": now, "rows": [{"key": "|".join((l["sport"], l["book"], str(l["row_id"]))), "side": l["side"], "line": l["line"], "basis": "market", "ev": .05,
                                   "p_market": .6, "sources": [{"kind": kind, "age_s": 1}]} for l in legs]}
    got = ps.positive_pool(legs, doc)
    assert got == [] and len(ps.positive_pool([{k: v for k, v in l.items() if k != "board"} for l in legs], doc)) == len(legs)


def test_slip_advice_knows_a_made_pick(nba):
    made = make(nba)[1]["slips"][0]["legs"]
    legs = [dict(wire(seen(nba, l)), stat=l["stat"], period=l["period"], player_key=l["player_key"]) for l in made]
    st, doc = call(nba, "POST", API + "slip-advice", {"legs": legs, "entry_types": {"underdog": "standard"}}, user="u1")
    assert st == 200 and all(l["in_pool"] for l in doc["legs"]), doc


def test_a_new_grade_run_makes_one_new_pool_and_700_members_share_it(nba, monkeypatch):
    made, real, lock = [], sq.pool, threading.Lock()

    def counted(*a, **k):
        with lock:
            made.append(1)
        return real(*a, **k)
    monkeypatch.setattr(sq, "pool", counted)
    snap = snap_of(nba)
    gate, out = threading.Barrier(700), []

    def ask():
        gate.wait()
        out.append(id(workspace_api._slip_pool_of(snap, "nba", None, srv=server)[0]))
    threading.stack_size(262144)
    try:
        ts = [threading.Thread(target=ask) for _ in range(700)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    finally:
        threading.stack_size(0)
    assert len(out) == 700 and len(set(out)) == 1 and len(made) == 1
    hit = workspace_api._SLIP_POOL["nba"]
    assert hit[6] == grade_every.mark("nba") and not any(isinstance(v, (bytes, bytearray)) for v in hit[1:])
    monkeypatch.setitem(grade_every._MARK, "nba", grade_every.mark("nba") + 1) if hasattr(grade_every, "_MARK") else grade_every.reset()
    workspace_api._slip_pool_of(snap, "nba", None, srv=server)
    assert len(made) == 2


# ------------------------------------------------------------------------------------------------------------- the other released sports
def through(fx, sport, app, kind, n=2, **q):
    """made slip -> recheck -> Track -> receipt, each with the letter, chance and stake the board prints; a forged stake is refused."""
    st, doc = make(fx, platform=app, type=kind, sports=sport, slips=1, picks=n, **q)
    assert st == 200 and doc["slips"], json.dumps(doc)[:2500]
    made = doc["slips"][0]["legs"]
    assert any(l.get("board") for l in made), made
    recs = {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in get(fx, f"board?sport={sport}")[1]["records"]}
    shown = [recs[(l["book"], l["row_id"])] for l in made]
    for l, r in zip(made, shown):
        s = r["scout"]
        assert s["grade"] in sq.NEWER_GRADES and s["units"] > 0 and l["side"] == s["side"] and l["p"] == pytest.approx(s["p_side"], abs=1e-6), s
        assert r["offer"]["over"]["offered"] and r["offer"]["under"]["offered"]
    legs = [wire(r) for r in shown]
    got = recheck(fx, legs)
    assert all(v["ok"] for v in got.values()), {k: v["problems"] for k, v in got.items()}
    i = next(i for i, l in enumerate(made) if l.get("board"))
    assert not recheck(fx, [dict(legs[i], shown_units=9)])[legs[i]["id"]]["ok"]
    st, out = track(fx, legs, app, kind)
    assert st == 200, out
    kept = {x["id"]: x for x in mine(fx)["receipts"]}
    for rc, r in zip(out["receipts"], shown):
        v, s = kept[rc["id"]], r["scout"]
        assert (v["grade"], v["units"]) == (s["grade"], s["units"]) and not v.get("no_result"), v
    return shown


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_soccer_and_tennis(exp, every, sport, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    for f in exp.exp["docs"][sport]["forecasts"].values():
        f["grade"] = None                                               # the sport's own letters are held back
    shown = through(exp, sport, "prizepicks", "power")
    assert all(r["scout"]["ap"] for r in shown)
    snap = workspace_api._sport_snap(server, sport)
    legs, _ = workspace_api._slip_pool_of(snap, sport, None, srv=server)
    one_sided = [r["offer"]["offer_id"] for r in get(exp, f"board?sport={sport}")[1]["records"] if not r["offer"]["under"]["offered"]]
    assert one_sided and not {l["row_id"] for l in legs} & set(one_sided)


def test_cs2_with_the_models_own_stake_at_zero(env, every, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    with sqlite3.connect(picklog.DB) as con:
        con.execute("UPDATE picks SET units = 0")
        con.execute("UPDATE forecasts SET units = 0")
    con.close()
    for x in env.rows:
        x["units"] = 0.0
    fresh()
    workspace_api.reset()
    shown = through(env, "cs2", "underdog", "standard")
    assert {r["scout"]["units_model"] for r in shown} == {0.0}
    for x in env.rows:                                                  # its HLTV page could not be read: held, as before
        x["hltv_retry"] = True
    fresh_board()
    workspace_api.reset()
    assert not workspace_api._slip_pool_of(workspace_api.snapshot(server), "cs2", None, srv=server)[0]


def test_lol_line_held_by_the_sports_own_rules(env, every, monkeypatch):  # noqa: F811
    import workspace_lol
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    snap, now = workspace_lol.snapshot(server), datetime.now(timezone.utc)
    key = next(k for k, x in snap["index"].items() if k[0] == "underdog" and all(json.loads(x["rec"])["offer"][s]["offered"] for s in ("over", "under")))
    x = snap["index"][key]
    rec = json.loads(x["rec"])
    rec["scout"].update(side="over", grade=None, model_grade=None, p_side=.85, p_over=.85, p_under=.15, projection=rec["offer"]["line"] * 1.4, units=0.0,
                        hold={"label": "No grade", "reason": "x"})
    monkeypatch.setitem(x, "rec", json.dumps(rec).encode())
    body = json.loads(snap["body"])
    body["records"] = [rec if (r["offer"]["platform"], r["offer"]["offer_id"]) == key else
                       dict(r, scout=dict(r["scout"], grade="A", **{k: rec["scout"][k] for k in ("p_side", "p_over", "p_under", "projection")})) if r["player"]["name"] == rec["player"]["name"] else r
                       for r in body["records"]]
    monkeypatch.setitem(snap, "body", json.dumps(body).encode())
    gen_sports.board_mark(server, "lol", dict(snap))
    row, why = gen_sports.board_row("lol", x, rec, snap)
    assert row and sq.exclusion(rec, now, None, True) == "held" and sq.exclusion(row, now, None, True) is None, why
    l = wire(row)
    ask = lambda l, **kw: workspace_api._check_one(server, l, None, {}, now, {"lol": True}, automated=True, **kw)
    got = ask(l, generated=True)
    assert got["ok"] and got["current"]["shown"]["units"] == row["scout"]["units"], got["problems"]
    assert not ask(l)["ok"] and not ask(dict(l, shown_grade="A+"), generated=True)["ok"] and not ask(dict(l, line=l["line"] + 1), generated=True)["ok"]
    monkeypatch.setitem(x, "fid", None)                                  # no saved forecast: no result, no pick
    assert gen_sports.board_row("lol", x, rec, snap) == (None, "settle") and not ask(l, generated=True)["ok"]


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("have_history", [True, False])
@pytest.mark.parametrize("dated", [True, False])
def test_dota_only_where_the_apps_rule_is_known(show, env, every, monkeypatch, known, have_history, dated):  # noqa: F811
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    records, snap = dota._http_snap(monkeypatch, show)
    for r in records:
        if not dated:
            # A standalone research estimate does not have a dated 0U decision.
            r["scout"].pop("model_version", None)
        # _http_snap ships a warm log. Explicitly simulate the cold card
        # while keeping the same price and the original decision.
        if have_history:
            r["history"] = {"l10":{"n":10, "over":7, "under":3, "push":0}, "avg":7.0}
        else:
            r["history"] = {"l5": None, "l10": None, "l20": None, "avg": None}
        assert bool(r["history"]["l10"]) is have_history
        r["scout"].update(side=None, grade=None, model_grade=None, p_side=None, p_over=.85, p_under=.15, projection=7.0, units=None, offer_fact=None)
        r["offer"]["under"] = dict(r["offer"]["over"])
        r.update(slip_ok=False, research_only=True)
    if not known:
        for e in snap["estimates"].values():
            e["settle"] = dict(e["settle"], graded_by=None)
    snap["body"] = json.dumps(dict(json.loads(snap["body"]), records=records)).encode()
    workspace_api.reset()
    grade_every.reset()
    gen_sports.board_mark(server, "dota", snap)
    now, seen_ = datetime.now(timezone.utc), 0
    for r in records:
        row, why = gen_sports.board_row("dota", r, r, snap)
        shown = grade_every.member_row("dota", r)["scout"]
        if shown.get("grade") not in sq.NEWER_GRADES:
            assert row is None
            continue
        seen_ += 1
        l = dict(dota.wire(r, shown["side"]), shown_p=shown["p_side"], shown_grade=shown["grade"], shown_units=shown["units"])
        got = workspace_api._check_one(server, l, None, {}, now, {"dota": True}, automated=True, generated=True)
        if dated or not have_history:
            assert shown["units"] == 0 and shown["no_stake"] == ("model_zero" if dated and have_history else "missing_history")
            assert row is None and why == ("no_stake" if dated and not have_history else "grade")
            assert not got["ok"]
            continue
        assert (row is not None, got["ok"]) == (known, known), (why, got["problems"])
        assert known or why == "settle"
    assert seen_

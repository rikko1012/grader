"""gen-1: every sport of the board in the slip generator (gen_sports.py). Real routes over HTTP, the real newer-sport snapshots
(test_workspace_newsports_1211's fixture): made slip -> recheck -> Track -> receipt -> result."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

import every_track
import gen_sports
import grade_every
import server
import slip_quality as sq
import workspace_api
import workspace_newsports as wn
from sports.new_sports import forecast as fc, settle
from tests.test_every_track_1223 import mine, played
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_workspace_all_sports import env, get, idem, track  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, now, offer, publish  # noqa: F401
from tests.test_workspace_api import API, call

STAT = {"cfb": ("rec", 2.5), "nhl": ("points", .5), "cbb": ("points", 12.5), "wnba": ("points", 14.5), "mlb": ("hits", 1.5)}
STRONG = {"cbb": .95}                      # the board draws CBB's chance half-way to even: .95 is a letter there, .7 a Lean
CLUBS = [("AAA", "BBB"), ("CCC", "DDD"), ("EEE", "FFF"), ("GGG", "HHH"), ("III", "JJJ"), ("KKK", "LLL")]
NAMES = ["Robin Vale", "Casey Moor", "Jordan Pike", "Taylor Reed", "Morgan Lake", "Avery Holt"]


def lines(sport, n=6, **kw):
    """n players in n games, both sides offered."""
    stat, line = STAT[sport]
    return [offer(sport, f"{sport}{i}", stat=kw.get("stat", stat), line=kw.get("line", line), team=a, team_name=a.title(), opponent=b, teams=[a, b],
                  match=f"{a} @ {b}", player=NAMES[i], **{k: v for k, v in kw.items() if k not in ("stat", "line")})
            for i, (a, b) in enumerate(CLUBS[:n])]


def up(fx, monkeypatch, sport, n=6, p_over=.7, platform="prizepicks", **kw):
    publish(fx, monkeypatch, sport, lines(sport, n, platform=platform, **kw), p_over=p_over, platform=platform)
    monkeypatch.setenv(SW[sport], "1")


def make(fx, sports, user="u1", **q):
    q = dict({"platform": "prizepicks", "type": "power", "slips": 2, "picks": 2}, **q)
    return call(fx, "GET", API + "generate?" + "&".join(f"{k}={v}" for k, v in dict(q, sports=sports).items()), user=user)


def board_row(fx, leg):
    st, doc = get(fx, f"board?sport={leg['sport']}")
    assert st == 200, doc
    return next(r for r in doc["records"] if (r["offer"]["platform"], r["offer"]["offer_id"]) == (leg["book"], leg["row_id"]))


def wire(fx, leg, automated=True):
    """The leg the page sends for a generated pick: the board row's own numbers (web/upgrade.js makeLeg + wireLeg)."""
    r, side = board_row(fx, leg), leg["side"]
    s, o = r["scout"], r["offer"]
    assert side == s["side"], "a generated pick is Grader's own side"
    return {"id": "|".join(str(x) for x in (r["sport"], r["event"]["id"], r["player"]["id"], r["market"]["stat"], r["market"]["period"], o["platform"], side, o["line"])),
            "sport": r["sport"], "book": o["platform"], "row_id": o["offer_id"], "side": side, "line": o["line"], "rev": o["revision"],
            "read_rev": s["read_rev"], "shown_p": s["p_side"], "shown_grade": s["grade"], "shown_units": s["units"],
            "team": r["player"]["team"], "player": r["player"]["name"], "event": r["event"]["id"]}


def recheck(fx, legs, automated=True, user="u1"):
    st, doc = call(fx, "POST", API + "recheck", {"idem": idem(), "legs": legs, "automated": automated, "entry_types": {legs[0]["book"]: "power"}}, user=user)
    assert st == 200, doc
    return doc


@pytest.fixture
def gen(ns, every, monkeypatch):  # noqa: F811
    # The generic receipt projects 15.2 for all sports. Positive CFB controls
    # need a comparable projection for 2.5 receptions. The old outlier is
    # exercised separately in test_gen_native_holds_1226.
    from sports.tests import test_new_sports_member_1211 as source
    receipt = source.receipt

    def projected(o, *args, **kwargs):
        if o["sport"] == "cfb" and o["stat"] == "rec" and o["line"] == 2.5:
            kwargs.setdefault("projection", 3.2)
        return receipt(o, *args, **kwargs)

    monkeypatch.setattr(source, "receipt", projected)
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    return ns


# ------------------------------------------------------------------------------------------------------------- the whole way
@pytest.mark.parametrize("sport", ["cfb", "nhl", "cbb", "wnba"])
def test_a_made_pick_goes_through_check_track_receipt_and_result(gen, monkeypatch, sport):
    up(gen, monkeypatch, sport, p_over=STRONG.get(sport, .7))
    st, doc = make(gen, sport)
    assert st == 200, doc
    assert len(doc["slips"]) == 2 and not doc.get("note"), json.dumps(doc)[:3000]
    slip = doc["slips"][0]
    legs = [wire(gen, l) for l in slip["legs"]]
    rows = [board_row(gen, l) for l in slip["legs"]]
    assert all(r["scout"]["grade"] in sq.NEWER_GRADES and r["scout"].get("ga") == "ga-1" and not r["scout"].get("std") for r in rows)
    chk = recheck(gen, legs)
    assert all(v["ok"] for v in chk["legs"].values()), chk["legs"]
    st, got = track(gen, legs, "prizepicks", "power")
    assert st == 200, got
    v = {x["id"]: x for x in mine(gen)["receipts"]}[got["receipts"][0]["id"]]
    s = rows[0]["scout"]
    assert (v["grade"], v["units"], v["displayed_p"]) == (s["grade"], s["units"], s["p_side"]) and s["units"] > 0
    assert v["every"]["settles"] is True and v["forecast_id"]
    with sqlite3.connect(gen.root / fc.DB_NAME) as con:
        f = json.loads(con.execute("SELECT payload FROM forecasts WHERE id=?", (v["forecast_id"],)).fetchone()[0])
    settle.record(gen.root / settle.DB_NAME, {
        "settle_version": settle.VERSION, "sport": sport, "platform": f["platform"], "offer_id": f["offer_id"], "line": f["line"],
        "stat": f["market"], "scope": f["period"], "event_id": f["identity"]["event_id"], "player_id": f["identity"]["player_id"],
        "outcome": legs[0]["side"], "reason": None, "rule": None, "revisions": [], "rules_applied": [], "member_visible": False,
        "side": legs[0]["side"], "status": "win", "value": 40.0, "settled_at": now().isoformat()})
    played()
    v = next(x for x in mine(gen)["receipts"] if x["id"] == got["receipts"][0]["id"])
    assert v["status"] == "hit" and v["final"] == 40


# ------------------------------------------------------------------------------------------------------------- which lines
def picks(doc):
    return [l for s in doc["slips"] for l in s["legs"]]


def letters(fx, doc):
    """The grade the board prints for each pick."""
    return [board_row(fx, l)["scout"]["grade"] for l in picks(doc)]


def test_only_standard_lines_with_both_sides_open_and_a_readable_result(gen, monkeypatch):
    rows = lines("nhl", 6)
    rows[0]["variant"] = "demon"
    rows[1]["variant"] = "goblin"
    rows[2]["sides"] = {"over": {}}
    rows[3].update(stat="saves", line=24.5)                      # PrizePicks publishes no rule for a goalie who may not start
    publish(gen, monkeypatch, "nhl", rows, p_over=.7)
    monkeypatch.setenv(SW["nhl"], "1")
    for asked in ("",) + sq.LINE_RULES:
        st, doc = make(gen, "nhl", **({"lines": asked} if asked else {}))
        assert st == 200 and doc["options"]["lines"] == "standard", (asked, doc)
        assert doc["slips"] and {l["player"] for l in picks(doc)} == set(NAMES[4:6]), asked
    assert make(gen, "nhl", lines="nonsense")[0] == 400


def test_one_pick_per_game_and_never_the_same_player_twice(gen, monkeypatch):
    same = lines("nhl", 4, platform="underdog") + [offer("nhl", "again", stat="shots", line=2.5, team="AAA", team_name="Aaa", opponent="BBB", teams=["AAA", "BBB"],
                                    match="AAA @ BBB", player=NAMES[0], player_id="nhl:underdog:p-nhl0", event_id="nhl:underdog:g-nhl0", platform="underdog")]
    publish(gen, monkeypatch, "nhl", same, p_over=.7, platform="underdog")
    monkeypatch.setenv(SW["nhl"], "1")
    for extra in ({}, {"games": "stacks"}):
        st, doc = make(gen, "nhl", platform="underdog", type="standard", picks=3, slips=4, **extra)
        assert st == 200 and doc["slips"], doc
        for s in doc["slips"]:
            assert len({l["player"] for l in s["legs"]}) == 3
            if not extra:
                assert len({l["event"] for l in s["legs"]}) == 3


def test_a_short_payout_counts_before_a_line_is_a_pick(gen, monkeypatch):
    rows = lines("nhl", 4, platform="underdog")
    for o in rows[:2]:
        o["sides"] = {"over": {"multiplier": .7}, "under": {"multiplier": 1.3}}
    publish(gen, monkeypatch, "nhl", rows, p_over=.7, platform="underdog")
    monkeypatch.setenv(SW["nhl"], "1")
    st, doc = make(gen, "nhl", platform="underdog", type="standard", slips=1)
    assert st == 200 and {l["player"] for l in picks(doc)} == set(NAMES[2:4]), doc


# ------------------------------------------------------------------------------------------------------------- a short batch
def test_leans_fill_a_sport_with_no_letter_and_the_batch_says_so_once(gen, monkeypatch):
    up(gen, monkeypatch, "cbb", p_over=.64)
    st, doc = make(gen, "cbb", slips=3)
    assert st == 200 and len(doc["slips"]) == 3, doc
    assert set(letters(gen, doc)) == {"Lean"}
    assert doc["note"] == "Too few CBB picks have a B or better right now, so these slips also use Leans, some of them below break-even."
    assert all("Too few" not in s["why"] for s in doc["slips"])
    chk = recheck(gen, [wire(gen, l) for l in doc["slips"][0]["legs"]])
    assert all(v["ok"] for v in chk["legs"].values()), chk["legs"]


def test_a_batch_that_letters_can_fill_never_holds_a_lean(gen, monkeypatch):
    rows = lines("nhl", 6)
    publish(gen, monkeypatch, "nhl", rows[:4], p_over=.7)
    S_put(gen, rows[4:], .56)
    publish_again(gen, monkeypatch, "nhl", rows)
    monkeypatch.setenv(SW["nhl"], "1")
    st, doc = make(gen, "nhl", slips=2, repeats="none")
    assert st == 200 and len(doc["slips"]) == 2 and "note" not in doc, doc
    assert set(letters(gen, doc)) <= set(sq.NEWER_GRADES)
    st, doc = make(gen, "nhl", slips=3, repeats="none")          # a third slip needs the two Leans
    assert len(doc["slips"]) == 3 and letters(gen, doc).count("Lean") == 2, doc
    assert doc["note"].startswith("Too few NHL picks have a B or better right now, so these slips also use Leans")


def S_put(fx, rows, p):
    from sports.tests import test_new_sports_member_1211 as S
    for o in rows:
        S.put(fx.root, S.receipt(o, p_over=p, inputs_hash="h-" + o["offer_id"] + str(o["line"])))


def publish_again(fx, monkeypatch, sport, rows):
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as S
    from tests.test_workspace_newsports_1211 import fresh
    S.offers_file(fx.root, sport, rows)
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    assert member.run(fx.root, sports=[sport])["sports"][sport]["status"] == "ok"
    fresh()


def test_the_steps_of_the_reserve():
    def leg(p, grade="Lean", mult=None, k="k"):
        l = {"book": "prizepicks", "p": p, "grade": grade, "multiplier": mult, "key": k}
        tier, margin = sq.fill_of(l)
        return dict(l, fill=tier, margin=margin)
    c, over, near, far, short = leg(.55, "C"), leg(.60), leg(.57), leg(.51), leg(.62, mult=.8)
    assert [x["fill"] for x in (c, over, near, far, short)] == ["c", "over", "near", "near", "near"]
    got = gen_sports.steps([far, near, over, c, short])
    assert [t for t, _ in got] == ["c", "over", "near"] and got[2][1] == [near, far, short]
    slips = [{"legs": [dict(c, sport="nhl"), dict(over, sport="cfb")]}]
    assert gen_sports.note_of(slips) == "Too few CFB and NHL picks have a B or better right now, so these slips also use C grades and Leans."
    assert gen_sports.note_of([{"legs": [{"sport": "nhl"}]}]) is None


def test_a_sport_with_nothing_to_pick_says_why_and_the_rest_still_builds(gen, monkeypatch):
    one_side = lines("cfb", 4)
    for o in one_side:
        o["sides"] = {"over": {}}
    publish(gen, monkeypatch, "cfb", one_side, p_over=.7)
    monkeypatch.setenv(SW["cfb"], "1")
    st, doc = make(gen, "cfb")
    assert st == 200 and doc["slips"] == [] and doc["note"] == "PrizePicks offers one side only on every CFB line right now, so none of them can go on a slip.", doc["pool"]
    assert make(gen, "cfb", platform="underdog", type="standard")[1]["note"] == "Underdog has no CFB lines right now."
    monkeypatch.setenv(SW["wnba"], "1")                            # its board was never made
    assert make(gen, "wnba")[1]["note"] == "Grader could not read the WNBA board just now."
    up(gen, monkeypatch, "nhl")
    st, doc = make(gen, "nhl,cfb")
    assert len(doc["slips"]) == 2 and {l["sport"] for l in picks(doc)} == {"nhl"} and doc["note"].startswith("PrizePicks offers one side only on every CFB")


# ------------------------------------------------------------------------------------------------------------- mixing
def test_prizepicks_mixes_the_newer_sports_and_underdog_stays_one_sport(gen, monkeypatch):
    for s in ("nhl", "cfb"):
        up(gen, monkeypatch, s)
    st, doc = make(gen, "nhl,cfb", slips=4, mix="mixed")
    assert st == 200 and len(doc["slips"]) == 4 and all({l["sport"] for l in s["legs"]} == {"nhl", "cfb"} for s in doc["slips"]), doc
    assert make(gen, "nhl,cfb", platform="underdog", type="standard", mix="mixed")[0] == 400
    for s in ("nhl", "cfb"):
        publish(gen, monkeypatch, s, lines(s, 6, platform="underdog"), p_over=.7, platform="underdog")
    st, doc = make(gen, "nhl,cfb", platform="underdog", type="standard", slips=4)
    assert st == 200 and len(doc["slips"]) == 4 and all(len({l["sport"] for l in s["legs"]}) == 1 for s in doc["slips"]), doc


@pytest.mark.parametrize("mode", ["mixed", "soon", "around", "watch"])
def test_the_build_buttons_take_the_newer_sports(gen, monkeypatch, mode):
    for s in ("nhl", "cfb"):
        up(gen, monkeypatch, s, start=now() + timedelta(hours=2))
    q = {"mode": mode}
    first = picks(make(gen, "nhl,cfb")[1])[0]
    if mode == "soon":
        q["window"] = 3
    elif mode == "around":
        q["around"] = f"{first['sport']}|{first['book']}|{first['row_id']}"
    elif mode == "watch":
        monkeypatch.setattr(workspace_api.build_modes, "watched", lambda state, sports: {f"{first['sport']}|{first['player_key']}"})
    st, doc = make(gen, "nhl,cfb", **q)
    assert st == 200, doc
    if mode == "watch":
        return                                                     # one watched player makes no slip; the mode itself is accepted
    assert doc["slips"], doc
    if mode == "around":
        assert all(any((l["sport"], l["row_id"]) == (first["sport"], first["row_id"]) for l in s["legs"]) for s in doc["slips"])


# ------------------------------------------------------------------------------------------------------------- the boundary
def test_only_the_generators_own_leg_of_a_newer_sport_passes_the_automated_check(gen, monkeypatch):
    rows = lines("nhl", 6)
    rows[1]["sides"] = {"over": {}}
    rows[2].update(stat="saves", line=24.5)
    publish(gen, monkeypatch, "nhl", rows, p_over=.7)
    monkeypatch.setenv(SW["nhl"], "1")
    recs = {r["player"]["name"]: r for r in get(gen, "board?sport=nhl")[1]["records"]}

    def leg(i, side="over", **kw):
        r = recs[NAMES[i]]
        return dict(wire(gen, {"sport": "nhl", "book": "prizepicks", "row_id": r["offer"]["offer_id"], "side": "over"}), side=side, **kw)

    def ask(l, **kw):
        return workspace_api._check_one(server, l, None, {}, datetime.now(timezone.utc), {"nhl": True}, automated=True, **kw)
    good = leg(0)
    assert ask(good, generated=True)["ok"]
    assert not ask(good)["ok"]                                       # Prop of the Day's own call: as before
    assert recheck(gen, [good])["legs"][good["id"]]["ok"]
    for bad in (leg(0, "under"), leg(1), leg(2)):                  # the other side, a one-sided line, a stat with no published rule
        res = ask(bad, generated=True)
        assert not res["ok"] and res["problems"], bad
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")
    assert not ask(good, generated=True)["ok"]


def test_the_released_sports_keep_their_automated_check(monkeypatch):
    seen = []
    monkeypatch.setattr(every_track, "picked", lambda *a: seen.append(a) or {"ok": True, "problems": [], "current": None})
    for sport in workspace_api.SLIP_SPORTS:
        assert not gen_sports.is_newer(sport)
    monkeypatch.setattr(workspace_api, "_adapter", lambda s: type("A", (), {"check_leg": staticmethod(lambda *a, **k: "own")}))
    assert workspace_api._check_one(server, {"sport": "nba"}, None, {}, now(), {"nba": True}, automated=True, generated=True) == "own" and not seen


def test_a_line_that_became_a_side_line_is_refused(gen, monkeypatch):
    up(gen, monkeypatch, "nhl")
    l = wire(gen, picks(make(gen, "nhl")[1])[0])
    real = grade_every.member_row

    def side_line(sport, rec):
        r = real(sport, rec)
        return dict(r, scout=dict(r["scout"], std=1))
    monkeypatch.setattr(grade_every, "member_row", side_line)
    got = every_track.picked(server, l, datetime.now(timezone.utc))
    assert not got["ok"] and got["problems"][0]["text"] == "This is no longer the standard line for the prop."


# ------------------------------------------------------------------------------------------------------------- the rest of the page
def test_me_the_adder_and_the_log_know_the_newer_sports(gen, monkeypatch):
    up(gen, monkeypatch, "nhl")
    me = get(gen, "me")[1]["features"]
    assert me["gen_all"] is True and "nhl" in me.get("view_build", ["nhl"])
    doc = make(gen, "nhl")[1]
    l = doc["slips"][0]["legs"][0]
    ref = workspace_api._settle_of(l, {"nhl": wn._SNAP["nhl"]})
    assert ref["key"].startswith("nhl|") and ref["ref"] and ref["start"]
    st, adv = call(gen, "POST", API + "slip-advice", {"legs": [dict(wire(gen, x), stat=x["stat"], period=x["period"]) for x in doc["slips"][0]["legs"]]}, user="u1")
    assert st == 200 and len(adv["legs"]) == 2, adv


def test_switched_off_everything_is_as_before(gen, monkeypatch):
    up(gen, monkeypatch, "nhl")
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")
    assert make(gen, "nhl")[0] == 400
    me = get(gen, "me")[1]["features"]
    assert "gen_all" not in me and "nhl" not in me.get("view_build", [])
    assert workspace_api._gen_opts({"platform": "prizepicks", "type": "power", "sports": "cs2"}, {"cs2": True})[0]["lines"] == "no_goblins"
    assert sq.gen_sports() == sq.SPORTS


# ------------------------------------------------------------------------------------------------------------- 700 at once
def test_700_members_share_one_pool_and_one_answer_per_leg(gen, monkeypatch):
    for s in ("nhl", "cfb"):
        up(gen, monkeypatch, s)
    make(gen, "nhl,cfb")
    legs = [wire(gen, l) for l in picks(make(gen, "nhl,cfb")[1])]
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()
    server._RESULTS.clear()
    built, real = [], sq.pool
    monkeypatch.setattr(sq, "pool", lambda recs, *a, **k: built.append(1) or real(recs, *a, **k))
    gen.ns["calls"].clear()
    asked = {"nhl": True, "cfb": True}
    o = workspace_api._gen_opts({"platform": "prizepicks", "type": "power", "slips": "2", "picks": "2", "sports": "nhl,cfb"}, asked)[0]
    assert o
    out, errs, gate = [], [], threading.Event()

    def member(i):
        gate.wait()
        try:
            for s in ("nhl", "cfb"):
                out.append(len(workspace_api._slip_pool(server, s, None)[0]))
            l = legs[i % len(legs)]
            out.append(workspace_api._check_one(server, l, None, {}, datetime.now(timezone.utc), asked, automated=True, generated=True)["ok"])
        except Exception as e:                                       # noqa: BLE001
            errs.append(repr(e))
    threads = [threading.Thread(target=member, args=(i,)) for i in range(700)]
    [t.start() for t in threads]
    gate.set()
    [t.join() for t in threads]
    assert not errs and len(out) == 2100 and all(out), errs[:3]
    assert len(built) == 2, len(built)                               # one pool per sport
    asks = [p for p, _ in gen.ns["calls"] if p.endswith("/validate")]
    assert len(asks) <= 3 * len(legs), len(asks)                     # not one per member


def test_the_pool_holds_legs_only(gen, monkeypatch):
    up(gen, monkeypatch, "nhl")
    make(gen, "nhl")
    hit = workspace_api._SLIP_POOL["nhl"]
    assert hit[5] == grade_every.mark("nhl") and isinstance(hit[5], (int, float))
    held = json.dumps(hit[2])                                        # plain numbers and words: no row, no board
    assert len(held) < 1500 * max(1, len(hit[2]))
    grade_every.reset()                                              # new grades: the pool is made again
    assert not workspace_api._pool_matches(hit, workspace_api._sport_snap(server, "nhl"), "nhl")


# ------------------------------------------------------------------------------------------------------------- sharing a made slip
@pytest.fixture
def shares(gen, monkeypatch):
    import community_slips as cs
    import league_ready
    league_ready.reset()                                             # the kept board answer of the test before
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    for k in ("SCOUT_COMMUNITY_SLIPS", "SCOUT_RESEARCH_1220"):
        monkeypatch.delenv(k, raising=False)
    cs.reset()
    yield gen
    cs.reset()


def share(fx, action, legs, user="u1", **more):
    from tests.test_community_slips_1223 import origin
    ls = [{"sport": l["sport"], "app": l["book"], "id": l["row_id"], "side": l["side"]} for l in legs]
    return call(fx, "POST", API + "community-slips", dict({"action": action, "legs": ls}, **more), user=user, headers=origin(fx))


@pytest.mark.parametrize("sport,app", [("nhl", "prizepicks"), ("cfb", "prizepicks"), ("cbb", "prizepicks"), ("nhl", "underdog")])
def test_a_made_slip_of_a_newer_sport_can_be_shared_with_the_boards_numbers(shares, monkeypatch, sport, app):
    up(shares, monkeypatch, sport, p_over=STRONG.get(sport, .7), platform=app)
    st, doc = make(shares, sport, platform=app, type="power" if app == "prizepicks" else "standard")
    assert st == 200 and doc["slips"], doc
    legs = doc["slips"][0]["legs"]
    st, pre = share(shares, "preview", legs)
    assert st == 200, pre
    st, out = share(shares, "share", legs, proof=pre["proof"], first=False)
    assert st == 200, out
    st, feed = get(shares, "community-slips", user="u2")
    slip = next(s for s in feed["slips"] if s["id"] == out["id"])
    assert slip["open"] == len(legs), slip
    for l, g in zip(slip["legs"], legs):
        s = board_row(shares, g)["scout"]
        assert (l["player"], l["line"], l["side"]) == (g["player"], g["line"], s["side"]) and l["st"] == "open"
        assert (l["grade"], l["units"]) == (s["grade"], s["units"]) and l["chance"] == pytest.approx(s["p_side"], abs=.0006)


def test_the_shares_rule_is_the_slips_rule(shares, monkeypatch):
    """What the slip refuses stays refused: a one-sided line's closed side, a line without a stake, every-line picks switched off."""
    import community_slips as cs
    import distinct_api
    rows = lines("nhl", 3)
    rows[0]["sides"] = {"over": {}}
    publish(shares, monkeypatch, "nhl", rows, p_over=.7)
    monkeypatch.setenv(SW["nhl"], "1")
    recs = {r["player"]["name"]: r for r in get(shares, "board?sport=nhl")[1]["records"]}
    at = datetime.now(timezone.utc).timestamp()
    board, _snap = distinct_api.board(server, "nhl")
    raw = lambda i: board.by_offer[("prizepicks", recs[NAMES[i]]["offer"]["offer_id"])]      # noqa: E731
    assert cs._why_not(raw(1), "over", at) is None
    assert cs._why_not(raw(0), "under", at)[0] in ("side", "one_side")
    real = grade_every.member_row
    monkeypatch.setattr(grade_every, "member_row", lambda s, r: dict(real(s, r), scout=dict(real(s, r)["scout"], units=0)))
    assert cs._why_not(raw(1), "over", at)[0] == "view_only"
    monkeypatch.setattr(grade_every, "member_row", real)
    monkeypatch.setattr(grade_every, "mark", lambda sport: None)                   # just after a restart: a shared pick is not called closed
    monkeypatch.setattr(grade_every, "member_row", lambda s, r: r)
    assert cs._why_not(raw(1), "over", at)[0] == "held"


def test_graders_own_community_card_keeps_its_sports():
    import community_slips as cs
    cs.reset()
    o = {"platform": "prizepicks", "sports": ("cs2", "nhl"), "lines": "standard", "awp_hs": workspace_api.AWP_HS_DEFAULT}
    leg = lambda s, i: {"sport": s, "row_id": i, "side": "over", "line": 1.5}               # noqa: E731
    doc = {"slips": [{"legs": [leg("nhl", "a"), leg("cs2", "b")]}, {"legs": [leg("cs2", "c"), leg("cs2", "d")]}]}
    cs.note_build(o, (200, json.dumps(doc)))
    (_key, kept), = cs._builds()
    assert [[p[0] for p in s] for s in kept[2]] == [["cs2", "cs2"]]
    cs.reset()


# ------------------------------------------------------------------------------------------------------------- letters before Leans
def a_leg(i, p, sport="cfb", fill=None, event=None):
    l = {"key": f"underdog|{sport}{i}|over", "sport": sport, "book": "underdog", "row_id": f"{sport}{i}", "side": "over", "line": 1.5, "line_type": "standard",
         "event": event or f"g{i}", "event_label": "", "start": None, "player": f"P{i}", "nick": f"P{i}", "pkey": f"p{i}", "team": f"T{i}", "stat": "rec",
         "stat_label": "Rec", "period": "full", "period_label": "Full", "p": p, "p_push": 0.0, "rank_p": .5 + (p - .5) / 2, "band": None, "research": True,
         "grade": "Lean" if fill else "B", "multiplier": 1.0, "prop": (sport, f"p{i}", "rec"), "rank": i + 1}
    return dict(l, fill=fill, reserve="grade", worth=l["rank_p"] * sq.FILL_WEIGHT[fill]) if fill else l


def test_a_lean_only_fills_the_place_no_letter_can():
    """Live, Dec 24: 6 letters and 210 Leans gave one slip of letters and seven of Leans."""
    letters_ = [a_leg(i, .56 + i * .03) for i in range(6)]
    leans = [a_leg(100 + i, .5 + .04 / (i + 1), fill="near", event=f"g{i % 14}") for i in range(200)]
    o = {"platform": "underdog", "entry_type": "standard", "count": 8, "size": 6, "mix": "any", "same_match": False, "no_repeat": False, "lines": "standard"}
    b = sq.build(workspace_api._ranked(letters_ + leans), o)
    had = [sum(1 for l in s["legs"] if not l.get("fill")) for s in b["slips"]]
    assert had == [6] + [5] * 7, had
    assert all(l["rank"] <= 6 for s in b["slips"] for l in s["legs"] if not l.get("fill"))                # and it is ranked behind them
    two = sq.build(workspace_api._ranked(letters_[:1] + leans), dict(o, size=2, count=12))                   # one letter, the most slips there are
    assert len(two["slips"]) == 12 and all(any(not l.get("fill") for l in s["legs"]) for s in two["slips"])
    none = sq.build(workspace_api._ranked(letters_ + leans), dict(o, no_repeat=True, count=3))["slips"]       # used up: Leans alone, as asked
    assert [sum(1 for l in s["legs"] if not l.get("fill")) for s in none] == [6, 0, 0]


def test_the_older_sports_reserve_is_ranked_as_before():
    l = a_leg(1, .56, sport="nba", fill="near")
    assert sq.last_of(l) == 0 and sq.order_key(l)[1:] == (-l["worth"], -l["p"], l["key"]) and not sq.order_key(l)[0]
    assert sq.last_of(a_leg(1, .56)) == 0 and sq.last_of(a_leg(1, .56, fill="c")) > 0


def test_too_few_games_is_the_reason_that_is_said(gen, monkeypatch):
    more = [offer("cbb", f"cbb-b{i}", stat="points", line=12.5, team=b, team_name=b.title(), opponent=a, teams=[a, b], match=f"{a} @ {b}", player=NAMES[i + 3]) for i, (a, b) in enumerate(CLUBS[:3])]
    publish(gen, monkeypatch, "cbb", lines("cbb", 3) + more, p_over=.64)                                 # six Leans, three games
    monkeypatch.setenv(SW["cbb"], "1")
    real = gen_sports.row_of

    def one_id_a_game(sport, x):                                    # the fixture gives every line a game id of its own
        r = real(sport, x)
        return dict(r, event=dict(r["event"], id="-".join(sorted((r["player"]["team"], r["player"]["opponent"])))))
    monkeypatch.setattr(gen_sports, "row_of", one_id_a_game)
    st, doc = make(gen, "cbb", picks=4)
    assert st == 200 and doc["slips"] == [] and "note" not in doc, doc
    assert doc["shortage"] == "The eligible legs on PrizePicks come from 3 matches; a 4-pick slip needs 4 different matches."
    assert (doc["pool"]["eligible"]["legs"], doc["pool"]["eligible"]["matches"]) == (6, 3)                # the page offers 3-pick slips from this
    st, doc = make(gen, "cbb", picks=3)
    assert len(doc["slips"]) == 2 and doc["note"].startswith("Too few CBB picks")


# ------------------------------------------------------------------------------------------------------------- made behind the readers
def test_a_new_boards_picks_are_made_before_a_member_asks(gen, monkeypatch):
    monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", "1")
    up(gen, monkeypatch, "nhl")
    workspace_api.POOL_TIMES.clear()
    assert workspace_api.keep_pools(server) == []                    # no board in memory: nothing is read for it
    assert workspace_api.keep_pools(server, read=True) == ["nhl"]
    assert workspace_api.keep_pools(server) == []                    # the same board: nothing is done again
    made = []
    real = sq.pool
    monkeypatch.setattr(sq, "pool", lambda *a, **k: made.append(threading.current_thread().name) or real(*a, **k))
    assert make(gen, "nhl")[1]["slips"] and made == []               # the member's build finds it ready
    workspace_api._POOLS_DUE.clear()
    up(gen, monkeypatch, "nhl", p_over=.72)
    server._RESULTS.clear()
    wn.snapshot(server, "nhl")
    assert workspace_api._POOLS_DUE.is_set()                         # a new board wakes the warm thread
    assert workspace_api.keep_pools(server) == ["nhl"] and len(made) == 1
    t = workspace_api.gen_timings()["pools"]["nhl"]
    assert t["made"] == 1 and {"wait", "grades", "rows", "pool", "s", "slowest", "by"} <= set(t)
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")
    assert workspace_api.keep_pools(server, read=True) == []


def test_the_warm_thread_does_not_wait_out_its_rest_when_a_board_comes(gen, monkeypatch):
    monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", "1")
    monkeypatch.setattr(workspace_api, "AUTOBUILD_WARM_DELAY_S", 0)
    monkeypatch.setattr(workspace_api, "autobuild_warm_refresh", lambda srv: False)
    monkeypatch.setattr(workspace_api, "community_keep", lambda srv: False)
    workspace_api.AUTOBUILD_WARM["boot_done"] = True
    seen, twice = [], threading.Event()

    class Stop(BaseException):
        pass

    def keep(srv):
        seen.append(1)
        if len(seen) == 2:
            twice.set()
            raise Stop
    monkeypatch.setattr(workspace_api, "keep_pools", keep)

    def run():
        try:
            workspace_api.autobuild_warm_forever(server)
        except Stop:
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    until = datetime.now() + timedelta(seconds=10)
    while not seen and datetime.now() < until:
        threading.Event().wait(.01)
    workspace_api.pools_due()
    assert twice.wait(10)                                            # not after 30 seconds
    t.join(5)

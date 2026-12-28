"""et-1 (every_track): a line the every-line layer graded is a full slip pick - added, checked, opened in its app, tracked, settled -
with the grade, chance and stake the board shows, worked out on the server. The pickers still never take one."""
import contextlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

import every_track as et
import grade_every
import server
import workspace_api
import workspace_listings as wl
import workspace_sports
from tests.test_workspace_all_sports import call, env, fresh, get, idem, mine, track  # noqa: F401  (env is the fixture)
from tests.workspace_other_fixture import leg, quote


def listing(at, *rows, book="prizepicks", series=None):
    src = {"books": [dict(v=1, league="nba", at=at, rows=list(rows), book=book)]}
    if series:
        src["research"] = dict(v=1, at=int(at), league="nba", series=series)
    return src


def item(key, start, stat="points", line=7.5, o=True, u=True, scope="q1", combo=0, who="Karl Anders", club="NYK", opp="BOS"):
    return [key, start, "g" + key, "p" + key, who, club, opp, "C", stat, stat.capitalize(), scope, line, o, u, combo]


@pytest.fixture
def ap(env, monkeypatch):
    setup(env, monkeypatch)
    yield env
    grade_every.reset()


def setup(env, monkeypatch):
    """The stub board with the every-line layer on, two lines without a forecast (one Over only) and the apps' own newest lists."""
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(wl, "_SOURCES", {})
    grade_every.reset()
    doc, view = env.sports.boards["nba"]
    towns = doc["markets"][0]
    for n, (stat, over, under) in enumerate((("rebounds", 1, 1), ("assists", 1, 0))):
        doc["markets"].append(dict(json.loads(json.dumps(towns)), k=towns["k"].replace("points", stat), st=stat, mk=None, sc=0, q=[
            quote("underdog", f"ud:x{n}", 4.5, None, over=over, under=under, mult=[1.1, .9] if under else [1., None]),
            quote("prizepicks", f"pp:x{n}", 4.5, None, over=over, under=under)]))
    start = int(datetime.fromisoformat(doc["events"]["nba:espn:1"]["start_utc"].replace("Z", "+00:00")).timestamp())
    now = datetime.now(timezone.utc).timestamp()
    rows = [item("9001", start), item("9002", start, combo=1, who="Karl Anders + Jay Brown", club="NYK/BOS", opp="NYK vs BOS", scope="full_game"),
            item("9003", start, stat="steals", line=1.5)]
    games = [[(datetime.now(timezone.utc) - timedelta(days=2 * i + 1)).strftime("%Y-%m-%d"), "MIA" if i % 2 else "CHI", v] for i, v in enumerate((9, 8, 6, 11, 9, 10))]
    steals = [[d, opponent, n % 2] for n, (d, opponent, _) in enumerate(games)]
    env.src = listing(now - 5, *rows, series={wl._binding("nba", rows[0]): ["301", games, None],
                                               wl._binding("nba", rows[2]): ["301", steals, None]})
    env.values = {}                       # (event, player, stat, scope) -> answer
    env.asked = []
    route = env.sports.route

    def answer(path, q):
        if path == "/api/sports/board" and q.get("part") == "inventory":
            return env.src if q.get("league") == "nba" else {"books": []}
        if path == "/api/sports/results/values":
            items = json.loads(q["items"])
            env.asked.append((q["sport"], items))
            return {"sport": q["sport"], "values": [env.values.get(tuple(i[1:5]), {"status": "open"}) for i in items]}
        return route(path, q)
    env.sports.route = answer


def board(fx, sport="nba"):
    st, doc = get(fx, f"board?sport={sport}")
    assert st == 200, doc
    return [r for r in doc["records"] if r["scout"].get("ap") and r["offer"]["platform"] in ("prizepicks", "underdog")]


def pick(fx, stat, book, sport="nba", **market):
    out = [r for r in board(fx, sport) if r["market"]["stat"] == stat and r["offer"]["platform"] == book
           and r["player"]["name"] == "Karl Anders" and all(r["market"].get(k) == v for k, v in market.items())]
    assert len(out) == 1, [(r["market"]["stat"], r["offer"]["platform"], r["market"]["period"]) for r in board(fx, sport)]
    return out[0]


def wire(r, side=None):
    """The leg upgrade.js sends for a line this layer graded (makeLeg + wireLeg)."""
    s, side = r["scout"], side or r["scout"]["side"]
    return dict(leg(r, side), shown_grade=s["grade"] if side == s["side"] else None, shown_units=s["units"] if side == s["side"] else 0)


def check(fx, legs, types=None, user="u1"):
    return call(fx, "POST", "recheck", {"idem": idem(), "legs": legs, "entry_types": types or {}}, user=user)


def one(fx, r, side=None, **change):
    l = dict(wire(r, side), **change)
    st, doc = check(fx, [l])
    assert st == 200, doc
    return doc["legs"][l["id"]]


KIND = {"prizepicks": "power", "underdog": "standard"}


def mate_of(fx, l):
    """An entry needs two picks: the first other row of the board that makes one with this leg."""
    seen = []
    for r in get(fx, f"board?sport={l['sport']}")[1]["records"]:
        if r["offer"]["platform"] != l["book"] or r["player"]["name"] in l["player"] or l["player"] in r["player"]["name"] or not r["scout"]["side"]:
            continue
        w = wire(r) if r["scout"].get("ga") else leg(r)
        st, doc = check(fx, [l, w], KIND)
        if st == 200 and doc["entries"][l["book"]]["trackable"]:
            return r, w
        seen.append((r["player"]["name"], doc))
    raise AssertionError(f"no second pick: {json.dumps(seen, default=str)[:3000]}")


def tracked(fx, l, user="u1"):
    st, doc = track(fx, [l, mate_of(fx, l)[1]], l["book"], KIND[l["book"]], user=user)
    assert st == 200, doc
    return doc["receipts"][0]["id"]


# ---------------------------------------------------------------------------------------------------------------- the check
@pytest.mark.parametrize("historical_floor", [True, False], ids=["legacy", "default"])
def test_every_graded_line_passes_with_the_boards_own_numbers(ap, monkeypatch, historical_floor):
    if historical_floor:
        monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
    else:
        monkeypatch.delenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", raising=False)
    personal = []
    rows = board(ap)
    assert {r["offer"]["offer_id"][:2] for r in rows} >= {"i-"} and len(rows) >= 7
    for r in rows:
        got, s = one(ap, r), r["scout"]
        assert got["ok"], (r["market"]["stat"], got["problems"])
        assert got["current"]["shown"] == dict(grade=s["grade"], units=s["units"], p=s["p_side"], side=s["side"], projection=s["projection"],
                                               stake_reason=s["stake_reason"], version=grade_every.VERSION)
        if not historical_floor and s.get("no_stake") in ("missing_history", "pair_research", "unmatched_forecast"):
            personal.append(r)
            assert s["units"] == 0 and s["units_model"] == 0 and et._personal_only(r)
            if s.get("no_stake") == "missing_history":
                assert all(not r["history"][k] for k in ("l5", "l10", "l20"))
                if s["ap"] == "usual":
                    assert s["projection"] is None
            elif s.get("no_stake") == "unmatched_forecast":
                assert r["inventory_only"] and s["read_rev"] == "line-only" and not s.get("forecast_at")
                assert s["validation"]["label"] == "Research grade"
            else:
                assert r["inventory_only"] and " + " in r["player"]["name"]
            assert r["research_only"] is True and r["slip_ok"] is False
        else:
            assert s["units"] > 0
    assert bool(personal) is not historical_floor


def test_zero_prior_logs_only_a_personal_pick_without_ev(ap, monkeypatch):
    monkeypatch.delenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", raising=False)
    r = pick(ap, "rebounds", "underdog")
    assert r["scout"]["no_stake"] == "missing_history" and r["scout"]["units"] == 0
    leg, now = wire(r), datetime.now(timezone.utc)
    mine_only = workspace_api._check_one(server, leg, None, {}, now, {"nba": True})
    assert mine_only["ok"] and mine_only["_ev"]["p"] is None
    assert mine_only["current"]["shown"]["units"] == 0
    for generated in (False, True):
        assert not workspace_api._check_one(server, leg, None, {}, now, {"nba": True},
                                            automated=True, generated=generated)["ok"]
    assert not one(ap, r, shown_units=0.5)["ok"]
    rid = tracked(ap, leg)
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["units"] == v["units_model"] == 0 and v["every"]["settles"] is True
    assert v["every"]["no_stake"] == "missing_history" and "no_result" not in v
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
    assert not one(ap, r)["ok"]


def test_the_phones_numbers_are_only_compared(ap):
    r = pick(ap, "rebounds", "underdog")
    second = mate_of(ap, wire(r))[1]
    for change in (dict(shown_grade="A+"), dict(shown_units=5), dict(shown_p=.99), dict(shown_grade=None)):
        got = one(ap, r, **change)
        assert [p["code"] for p in got["problems"]] == ["display_mismatch"] and got["problems"][0]["swap"]
        assert got["current"]["shown"]["units"] == r["scout"]["units"] and got["current"]["shown"]["grade"] == r["scout"]["grade"]
        assert f"{r['scout']['p_side'] * 100:.1f}%" in got["problems"][0]["text"]
        assert track(ap, [dict(wire(r), **change), second], "underdog", "standard")[0] == 409
    assert [p["code"] for p in one(ap, r, rev="d-other")["problems"]] == ["moved"]
    assert one(ap, r, line=9.5)["problems"][0]["code"] == "moved"
    assert call(ap, "POST", "recheck", {"idem": idem(), "legs": [dict(wire(r), shown_units="x")], "entry_types": {}})[0] == 400
    old = {k: v for k, v in wire(r).items() if not k.startswith("shown_g") and k != "shown_units"}        # a page from before this release
    st, doc = check(ap, [old])
    assert st == 200 and doc["legs"][old["id"]]["ok"]
    assert track(ap, [wire(r), second], "underdog", "standard")[0] == 200


def test_the_other_side_is_the_members_own_and_carries_no_grade_or_stake(ap):
    r = pick(ap, "rebounds", "prizepicks")
    side = "under" if r["scout"]["side"] == "over" else "over"
    got = one(ap, r, side)
    assert got["ok"] and got["current"]["shown"]["grade"] is None and got["current"]["shown"]["units"] is None
    rid = tracked(ap, wire(r, side))
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["side"] == side and v["scout_side"] == r["scout"]["side"] and v["units"] is None and not v["on_side"]


def test_one_sided_line_takes_its_offered_side_only(ap):
    r = pick(ap, "assists", "underdog")
    assert r["scout"]["side"] == "over" and not r["offer"]["under"]["offered"]
    assert one(ap, r)["ok"]
    assert "side" in [p["code"] for p in one(ap, r, "under")["problems"]]


def test_started_gone_and_unreadable_lines_are_refused(ap, monkeypatch):
    r, i = pick(ap, "rebounds", "underdog"), pick(ap, "points", "prizepicks", period="q1")
    monkeypatch.setattr(wl, "gone", lambda lg, book, rid: rid == r["offer"]["offer_id"])
    assert not one(ap, r)["ok"]
    monkeypatch.setattr(wl, "gone", lambda *a: False)
    monkeypatch.setattr(wl, "view", lambda *a: None)
    got = one(ap, i)
    assert [p["code"] for p in got["problems"]] == ["retry"]


def test_a_line_on_hold_is_checked_with_what_the_board_shows_for_it(ap, monkeypatch):
    """A held forecast is hidden before the layer reads the row, on the board and in the check alike: never the held numbers."""
    import self_audit
    r = pick(ap, "rebounds", "underdog")
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: {("underdog", r["offer"]["offer_id"]): {}} if sport == "nba" else {})
    grade_every.reset()
    fresh()
    held = next(x for x in get(ap, "board?sport=nba")[1]["records"] if x["offer"]["offer_id"] == r["offer"]["offer_id"])
    got = one(ap, held)
    if held["scout"].get("ga"):
        assert got["ok"] and got["current"]["shown"]["p"] == held["scout"]["p_side"] and got["current"]["shown"]["grade"] == held["scout"]["grade"]
    else:
        assert not got["ok"]


# ---------------------------------------------------------------------------------------------------------------- nothing picks one
def test_automated_legs_stay_refused_and_the_switch_brings_every_refusal_back(ap, monkeypatch):
    rows = board(ap)
    now = datetime.now(timezone.utc)
    srv = server
    for r in rows:
        assert not workspace_api._check_one(srv, wire(r), None, {}, now, {"nba": True}, automated=True)["ok"]
    on = {r["offer"]["offer_id"]: one(ap, r) for r in rows}
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
    assert "every_track" not in get(ap, "me")[1]["features"]
    off = {r["offer"]["offer_id"]: one(ap, r) for r in rows}
    assert {k: v["ok"] for k, v in off.items()} == {r["offer"]["offer_id"]: False for r in rows} and all(v["ok"] for v in on.values())
    assert all("shown" not in (v["current"] or {}) for v in off.values())


def test_the_page_is_told_once_the_layer_is_on(ap, monkeypatch):
    assert get(ap, "me")[1]["features"]["every_track"] is True
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    assert "every_track" not in get(ap, "me")[1]["features"]


# ---------------------------------------------------------------------------------------------------------------- the entry and its link
def test_a_two_pick_entry_opens_in_prizepicks_with_the_apps_own_ids(ap, monkeypatch):
    srv = server
    q1 = pick(ap, "points", "prizepicks", period="q1")
    st, doc = get(ap, "board?sport=nba")
    other = next(r for r in doc["records"] if r["player"]["name"] == "Jay Brown" and r["offer"]["platform"] == "prizepicks")
    legs = [wire(q1), wire(other) if other["scout"].get("ap") else leg(other)]
    built = []
    monkeypatch.setattr(srv.pplink, "pp_link", lambda pl: built.append(pl) or ("https://app.prizepicks.com/board?projections=1-o-1,2-o-2", None))
    st, doc = check(ap, legs, {"prizepicks": "power"})
    e = doc["entries"]["prizepicks"]
    assert st == 200 and e["ok"], doc
    if e.get("open"):
        assert built[0][0] == {"book": "prizepicks", "projection_id": "9001", "side": q1["scout"]["side"], "line": 7.5, "odds_type": "standard"}
    r = pick(ap, "rebounds", "underdog")
    assert et.links(r, {"x": None, "listing": True, "key": "abc"}, "over") == {"ud": None, "pp": None}        # Underdog: no link is made up


# ---------------------------------------------------------------------------------------------------------------- the receipt
def test_the_receipt_keeps_the_shown_numbers_and_says_which_layer_they_came_from(ap):
    for r in (pick(ap, "rebounds", "underdog"), pick(ap, "points", "prizepicks", period="q1")):
        rid = tracked(ap, wire(r))
        v, s = next(x for x in mine(ap)["receipts"] if x["id"] == rid), r["scout"]
        assert (v["grade"], v["units"], v["displayed_p"], v["scout_side"], v["on_side"]) == (s["grade"], s["units"], s["p_side"], s["side"], True)
        assert v["model_version"] == grade_every.VERSION and v["units_model"] == 0 and v["forecast_grade"] is None
        assert v["every"]["version"] == grade_every.VERSION and v["every"]["how"] == s["ap"] and v["every"]["settles"] is True
        assert v["status"] == "pending" and "no_result" not in v
    d = mine(ap)
    assert grade_every.VERSION in {g["name"] for g in d["by_version"]}


def test_a_line_no_box_score_carries_says_so_and_is_never_watched(ap):
    r = next(x for x in board(ap) if " + " in x["player"]["name"])
    got = one(ap, r)
    assert got["ok"] and got["current"]["no_result"] == et.PAIR
    rid = tracked(ap, wire(r))
    d = mine(ap)
    v = next(x for x in d["receipts"] if x["id"] == rid)
    assert v["no_result"] == et.PAIR and v["every"]["settles"] is False and v["timeline"][-1]["text"] == et.PAIR
    assert d["record"]["pending"] == 1 and d["record"]["picks"] == 2                                # no result will come: only the other is pending
    with contextlib.closing(sqlite3.connect(workspace_api.store().path)) as con:
        assert con.execute("SELECT COUNT(*) FROM leg_watch").fetchone()[0] == 1


# ---------------------------------------------------------------------------------------------------------------- the result
def played(hours=8):
    """The tracked games started eight hours ago; then one settlement pass."""
    con = sqlite3.connect(workspace_api.store().path)
    con.execute("UPDATE leg_watch SET start_utc = ?", ((datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
    con.commit()
    con.close()
    return workspace_api.store().settle_once()


def test_research_pick_stays_manual_at_zero_through_track_and_result(ap, monkeypatch):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "1")
    r = pick(ap, "points", "prizepicks", period="q1")
    assert r["scout"]["units"] == 0 and r["scout"]["sizing"]["manual"]
    assert one(ap,r)["ok"]
    got = et.picked(server, wire(r), datetime.now(timezone.utc))
    assert got is None or not got["ok"]
    assert not one(ap, r, shown_units=1)["ok"]
    rid = tracked(ap, wire(r))
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["units"] == v["units_model"] == 0
    ids = ("nba:espn:1", "nba:player:espn:301", "points", "q1")
    ap.values[ids] = {"status":"final", "value":9, "at":"2026-12-24T05:00:00Z"}
    played()
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["final"] == 9 and v["units"] == 0


def test_a_listed_period_line_settles_from_the_final_box_by_the_bound_ids(ap):
    r = pick(ap, "points", "prizepicks", period="q1")
    side = r["scout"]["side"]
    rid = tracked(ap, wire(r))
    ids = ("nba:espn:1", "nba:player:espn:301", "points", "q1")
    played()
    assert ap.asked and ap.asked[0][0] == "nba" and [i for i in ap.asked[0][1] if i[:5] == ["prizepicks", *ids]]
    assert next(x for x in mine(ap)["receipts"] if x["id"] == rid)["status"] == "pending"          # the game is not final
    ap.values[ids] = {"status": "final", "value": 9, "at": "2026-12-24T05:00:00Z"}
    played()
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["status"] == ("hit" if side == "over" else "miss") and v["final"] == 9
    ap.values[ids] = {"status": "final", "value": 7, "at": "2026-12-24T07:00:00Z"}                  # a corrected box adds a revision
    played()
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert (v["final"], v["corrected"], v["status"]) == (7, True, "miss" if side == "over" else "hit")


def test_an_app_offer_keeps_the_settlement_every_nba_pick_uses(ap):
    r = pick(ap, "rebounds", "underdog")
    rid = tracked(ap, wire(r))
    ap.sports.settled[("ud:x0", r["scout"]["side"])] = {"status": "win", "value": 6}
    played()
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert v["status"] == "hit" and v["final"] == 6 and v["every"]["settles"]


def test_results_follow_the_picks_own_side_and_line():
    assert [et.leg_result(v, s, 4.0) for v, s in ((5, "over"), (3, "over"), (4, "over"), (3, "under"), (5, "under"))] == ["hit", "miss", "push", "hit", "miss"]


def box_row(**kw):
    ref = dict(kind="box", sport="nba", platform="prizepicks", event="nba:espn:1", player="nba:player:espn:301", stat="points", scope="q1", side="over",
               line=7.5, row_id="i-1")
    ref.update(kw)
    return {"settle_key": et.box_key(ref), "ref": ref, "start_utc": "2026-12-01T00:00:00Z", "sport": ref["sport"]}


def test_one_side_failing_never_costs_the_other_its_results(monkeypatch):
    offer = {"settle_key": "nba|underdog|1|over|2.5", "ref": {"league": "nba"}, "start_utc": "2026-12-01T00:00:00Z"}
    ok, bad = (lambda rows: {w["settle_key"]: "R" for w in rows}), (lambda rows: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(et, "settle", lambda srv, sport, rows: {w["settle_key"]: "B" for w in rows})
    b = box_row()
    assert et.reader("nba", ok, lambda: 1)([offer, b]) == {offer["settle_key"]: "R", b["settle_key"]: "B"}
    assert et.reader("nba", bad, lambda: 1)([offer, b]) == {b["settle_key"]: "B"}
    with pytest.raises(RuntimeError):
        et.reader("nba", bad, lambda: 1)([offer])
    monkeypatch.setattr(et, "settle", lambda *a: bad(a))
    assert et.reader("nba", ok, lambda: 1)([offer, b]) == {offer["settle_key"]: "R"}
    ok.page = 7
    assert et.reader("nba", ok, lambda: 1).page == 7


def test_settle_asks_in_bounded_pages_after_the_game_and_reads_only_whole_answers(monkeypatch):
    asked = []

    def service(srv, path, q, **kw):
        items = json.loads(q["items"])
        asked.append(len(items))
        return {"sport": "nba", "values": [{"status": "final", "value": True}, {"status": "void"}, {"status": "final", "value": 8, "at": "t"}][:len(items)]
                + [{"status": "open"}] * max(0, len(items) - 3)}, None
    monkeypatch.setattr(workspace_sports, "call", service)
    rows = [box_row(player=f"nba:player:espn:{i}") for i in range(100, 103)]
    got = et.settle(None, "nba", rows, now=1_900_000_000)
    assert sorted(v["result"] for v in got.values()) == ["hit", "void"] and asked == [3]
    assert et.settle(None, "nba", [dict(rows[0], start_utc="2030-03-17T17:00:00Z")], now=1_900_000_000) == {} and asked == [3]       # 47 minutes in
    asked.clear()
    et.settle(None, "nba", [box_row(player=f"nba:player:espn:{i}") for i in range(500)], now=1_900_000_000)
    assert asked == [40] * et.CALLS
    monkeypatch.setattr(workspace_sports, "call", lambda *a, **k: ({"sport": "nba", "values": []}, None))
    with pytest.raises(workspace_sports.Down):
        et.settle(None, "nba", rows, now=1_900_000_000)


def test_a_box_reference_is_the_receipts_own_leg_or_nothing():
    w = dict(box_row(), sport="nba")
    receipt = dict(sport="nba", platform="prizepicks", side="over", line=7.5, row_id="i-1", settle_key=w["settle_key"])
    assert et.same_box(receipt, w)
    for change in (dict(side="under"), dict(line=8.5), dict(platform="underdog"), dict(sport="nfl"), dict(row_id="i-2"), dict(settle_key="every|x")):
        assert not et.same_box(dict(receipt, **change), w), change
    for change in (dict(player="nba:player:espn:9"), dict(event="nba:espn:2"), dict(stat="rebounds"), dict(scope="full_game"), dict(line="7.5")):
        assert not et.same_box(receipt, dict(w, ref=dict(w["ref"], **change))), change


# ---------------------------------------------------------------------------------------------------------------- 700 members
def test_many_members_checking_at_once_share_one_board(ap, monkeypatch):
    rows = board(ap)
    legs = [wire(r) for r in rows]
    builds, real = [], grade_every.board_body
    monkeypatch.setattr(grade_every, "board_body", lambda *a, **k: builds.append(1) or real(*a, **k))
    srv, out, errs = __import__("server"), [], []

    def member(i):
        try:
            for l in (legs[i % len(legs)], legs[(i + 3) % len(legs)]):
                out.append(et.check(srv, l, datetime.now(timezone.utc))["ok"])
        except Exception as e:                                # noqa: BLE001
            errs.append(repr(e))
    threads = [threading.Thread(target=member, args=(i,)) for i in range(700)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errs and len(out) == 1400 and all(out)
    assert len(builds) <= 3, len(builds)                      # the shared board, never one per member


def test_the_first_check_after_a_restart_grades_the_board_itself(ap):
    r = pick(ap, "rebounds", "underdog")
    grade_every.reset()
    fresh()
    assert one(ap, r)["ok"]


# ---------------------------------------------------------------------------------------------------------------- the slip's advice
def test_advice_never_calls_a_line_with_a_smaller_chance_a_replacement(ap):
    import slip_quality as sq
    from tests.test_slip_quality import legs_of, rec
    r = pick(ap, "points", "prizepicks", period="q1")
    side, p = r["scout"]["side"], r["scout"]["p_side"]
    assert et.chance(server, wire(r)) == p and et.chance(server, wire(r, "under" if side == "over" else "over")) == pytest.approx(1 - p)
    assert et.chance(server, dict(wire(r), row_id="i-gone")) is None and et.chance(server, dict(wire(r), sport="cs2")) is None
    pool = legs_of([rec("s", "e4", .57)])[0]
    mine_ = {"id": "a", "sport": "nba", "book": "prizepicks", "row_id": r["offer"]["offer_id"], "side": side, "line": r["offer"]["line"],
             "player": r["player"]["name"], "event": r["event"]["id"], "stat": "points", "period": "q1"}
    assert "replacement" not in sq.advise([dict(mine_, shown=.95)], {}, pool)[0]
    assert sq.advise([dict(mine_, shown=.20)], {}, pool)[0]["replacement"]["key"] == pool[0]["key"]
    assert sq.advise([mine_], {}, pool)[0]["replacement"]["key"] == pool[0]["key"]          # a leg nobody graded: as before


# ---------------------------------------------------------------------------------------------------------------- CS2 and LoL
def test_a_cs2_line_without_a_pick_in_the_log_is_a_pick_without_a_result(ap):
    for x in ap.rows:
        if x["nick"] == "vargo" and x["book"] == "underdog":
            x.update(state="SCOUT", side=None, p=None, grade=None, model_grade=None, units=0.0, model_outcomes=None)
    fresh()
    workspace_api.reset()
    grade_every.reset()
    r = next(x for x in get(ap, "board")[1]["records"] if x["player"]["name"] == "vargo" and x["offer"]["platform"] == "underdog")
    s = r["scout"]
    assert s.get("ap") and s["units"] > 0, s
    got = one(ap, r)
    assert got["ok"], got["problems"]
    assert got["current"]["no_result"] == et.NO_LOG and got["current"]["shown"]["grade"] == s["grade"] and got["current"]["shown"]["units"] == s["units"]
    assert [p["code"] for p in one(ap, r, shown_units=9)["problems"]] == ["display_mismatch"]
    rid = tracked(ap, wire(r))
    v = next(x for x in mine(ap)["receipts"] if x["id"] == rid)
    assert (v["grade"], v["units"], v["displayed_p"]) == (s["grade"], s["units"], s["p_side"]) and v["no_result"] == et.NO_LOG
    assert v["model_version"] == grade_every.VERSION and v["every"]["settles"] is False
    with contextlib.closing(sqlite3.connect(workspace_api.store().path)) as con:
        assert con.execute("SELECT COUNT(*) FROM pick_watch WHERE pick_id < 0").fetchone()[0] == 0
    workspace_api.store().settle_once()
    assert next(x for x in mine(ap)["receipts"] if x["id"] == rid)["status"] == "pending"


def test_a_lol_line_the_layer_graded_keeps_its_result_only_with_a_saved_forecast(ap, monkeypatch):
    import workspace_lol
    snap = workspace_lol.snapshot(server)
    x = snap["index"][next(k for k in snap["index"] if k[0] == "underdog" and b"Guigo" in snap["index"][k]["rec"])]
    rec = json.loads(x["rec"])
    rec["scout"].update(side=None, grade=None, model_grade=None, p_side=None, p_over=None, p_under=None, units=0.0)     # no grade of its own
    monkeypatch.setitem(x, "rec", json.dumps(rec).encode())
    s = et.member_record(server, "lol", rec, snap)["scout"]
    assert s["ap"] and s["units"] > 0 and s["p_side"]
    l = dict(leg(rec, s["side"]), shown_grade=s["grade"], shown_units=s["units"], shown_p=s["p_side"])

    def look(l=l):
        return et.esport(server, l, workspace_lol.check_leg(server, l, datetime.now(timezone.utc)))
    got = look()
    assert got["ok"], got["problems"]
    assert (got["current"]["shown"]["grade"], got["current"]["shown"]["units"]) == (s["grade"], s["units"]) and "no_result" not in got["current"]
    assert [p["code"] for p in look(dict(l, shown_units=9))["problems"]] == ["display_mismatch"]
    assert "moved" in {p["code"] for p in look(dict(l, line=l["line"] + 1))["problems"]}         # a fact about the line itself stays
    monkeypatch.setitem(x, "fid", None)
    got = look()
    assert got["ok"] and got["current"]["no_result"] == et.NO_LOG and got["_settle"]["kind"] is None, got["problems"]
    f = et.esport_fields(None, l, got, {"entry_type": "standard"})
    assert f["model_version"] == grade_every.VERSION and f["payload"]["units"] == s["units"] and f["payload"]["grade"] == s["grade"]


def test_a_lol_line_the_layer_graded_is_tracked_over_http_and_watched(ap, monkeypatch):
    import workspace_lol
    snap = workspace_lol.snapshot(server)
    x = snap["index"][next(k for k in snap["index"] if k[0] == "underdog" and b"Guigo" in snap["index"][k]["rec"])]
    rec = json.loads(x["rec"])
    rec["scout"].update(side=None, grade=None, model_grade=None, p_side=None, p_over=None, p_under=None, units=0.0)
    monkeypatch.setitem(x, "rec", json.dumps(rec).encode())
    seen = dict(rec, scout=et.member_record(server, "lol", rec, snap)["scout"])
    rid = tracked(ap, wire(seen))
    v = next(r for r in mine(ap)["receipts"] if r["id"] == rid)
    s = seen["scout"]
    assert (v["grade"], v["units"], v["displayed_p"], v["model_version"]) == (s["grade"], s["units"], s["p_side"], grade_every.VERSION)
    assert not v.get("no_result")
    with contextlib.closing(sqlite3.connect(workspace_api.store().path)) as con:
        key, fid = con.execute("SELECT settle_key, forecast_id FROM receipts WHERE receipt_id = ?", (rid,)).fetchone()
        assert str(fid) == str(x["fid"]) and con.execute("SELECT active FROM leg_watch WHERE settle_key = ?", (key,)).fetchone()[0] == 1


def test_which_apps_have_lines_is_still_answered_from_the_apps_own_lists(ap, monkeypatch):
    """The lists' entries carry the app's own offer id now; this route reads them only while the board does not show both apps."""
    doc = ap.sports.boards["nba"][0]
    for m in doc["markets"]:
        m["q"] = [q for q in m["q"] if "prizepicks" not in json.dumps(q)]
    fresh()
    workspace_api.reset()
    st, got = get(ap, "sport-lines?sport=nba")
    assert st == 200 and "prizepicks" in got["books"], got


# ---------------------------------------------------------------------------------------------------------------- the watch on tracked picks
def test_the_watch_and_the_slips_facts_read_the_row_members_see(ap, monkeypatch):
    """Found on a screenshot: a tracked first quarter line was called "no longer listed" while the board showed it."""
    import distinct_api
    r = pick(ap, "points", "prizepicks", period="q1")
    rid = tracked(ap, wire(r))
    with contextlib.closing(sqlite3.connect(workspace_api.store().path)) as con:
        member = con.execute("SELECT member FROM receipts WHERE receipt_id = ?", (rid,)).fetchone()[0]
    events = lambda: [e for e in distinct_api.events_for(server, member) if e["receipt_id"] == rid]
    assert events() == []
    legs = [dict(wire(r), event_id=r["event"]["id"], player_key=r["player"]["key"], stat="points", period="q1")]
    fact = distinct_api._facts(server, legs)[0]["legs"][0]
    assert fact["state"] == "same" and fact["on_side"] and fact["chance"] == r["scout"]["p_side"]
    real = et._find

    def moved(srv, sport, book, row):
        got = real(srv, sport, book, row)
        return dict(got, rec=dict(got["rec"], offer=dict(got["rec"]["offer"], line=8.5))) if row == r["offer"]["offer_id"] else got
    monkeypatch.setattr(et, "_find", moved)
    assert [(e["kind"], e["line_now"]) for e in events()] == [("line_moved", 8.5)]
    monkeypatch.setattr(et, "_find", lambda *a: False)                       # the app's list cannot be read: nothing is said
    assert events() == [] and distinct_api._facts(server, legs)[0]["legs"][0]["state"] == "unknown"
    monkeypatch.setattr(et, "_find", lambda *a: None)                        # the app took it down
    assert distinct_api._facts(server, legs)[0]["legs"][0]["state"] == "gone"
    monkeypatch.setattr(et, "_find", real)
    grade_every.reset()                                                      # after a restart the grades are made first
    fact = distinct_api._facts(server, legs)[0]["legs"][0]
    assert events() == [] and fact["state"] == "same" and fact["chance"] == r["scout"]["p_side"]
    grade_every.reset()
    monkeypatch.setattr(et, "_warm", lambda *a: None)                        # they cannot be made: the row as it is, never a silent sport
    fact = distinct_api._facts(server, legs)[0]["legs"][0]
    assert events() == [] and fact["state"] == "same" and fact["chance"] is None

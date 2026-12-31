"""Private NHL spelling checks only add game logs on the exact original prices."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_names
from sports.new_sports import forecast, identity, member, member_research, nhl_named_games, splits, store
from sports.tests.test_nhl_pending_form_1226 import NOW, at, facts
from sports.tests.test_nhl_position_1227 import seal

UD, PP = wire.UD, wire.PP
FIELD = nhl_names.FIELD
A = "nhl:underdog:1589db27-ada9-4611-951e-c74ee51dd4b1"
IDS = ("nhl:prizepicks:348301", "nhl:prizepicks:348817", "nhl:prizepicks:371216", A, A)
PEOPLE = [("Jeff Viel", "Jeffrey Viel", 8479705, "L"), ("Jacob Middleton", "Jake Middleton", 8478136, "D"),
          ("Nicholas Abruzzese", "Nick Abruzzese", 8481720, "C")]


def data():
    template, receipt, _, _, boxes = facts()
    events, players, offers = [], [], []
    for eid, clubs in [(644, [(8, "MTL", "Canadiens"), (14, "TBL", "Lightning")]),
                       (648, [(52, "WPG", "Jets"), (20, "CGY", "Flames")])]:
        events.append(dict(sport="nhl", id=f"nhl:nhl:2026020{eid}", source="nhl", start=template["start"],
                           observed_at=at(-160), status="scheduled",
                           teams=[dict(id=tid, aliases=[code, nickname]) for tid,code,nickname in clubs]))
    for j, (_, name, pid, role) in enumerate(PEOPLE):
        players.append(dict(sport="nhl", name=name, id=f"nhl:nhl:{pid}", role=role, observed_at=at(-150),
                            team_id=20 if j == 1 else 14))
    for j, who in enumerate(IDS):
        pp, cgy = j < 3, j == 1
        label = "Goals" if pp else "First Goalscorer" if j == 4 else "Anytime Goalscorer"
        o = dict(template, platform=PP if pp else UD, player_id=who, player=PEOPLE[min(j,2)][0], offer_id=str(101+j),
                 role="D" if cgy else "F" if pp else "C", team="CGY" if cgy else "TB", opponent="WPG" if cgy else "MTL",
                 team_name="Flames" if cgy else "Lightning" if pp else "Tampa Bay Lightning",
                 teams=["WPG","CGY"] if cgy else ["MTL","TB"], match="WPG @ CGY" if cgy else "MTL @ TB",
                 opponent_name="Winnipeg Jets" if cgy else "Montreal Canadiens", label=label,
                 event_id="nhl:prizepicks:208229" if cgy else "nhl:prizepicks:207947" if pp else template["event_id"],
                 stat="first_goal_scorer" if j == 4 else "goals", variant="demon" if pp else "standard",
                 sides={"over":{"multiplier":None if pp else 17.22 if j == 4 else 2.81}}, identity_status="provider_only")
        if pp:
            o.update(source_description=o["opponent"])
        offers.append(seal(o))
    anchor = seal(dict(offers[3], player="Teammate", offer_id="a", role="D",
                       player_id=template["player_id"], sides=template["sides"], line=1.5))
    players.append(dict(players[0], id="nhl:nhl:4", name="Teammate", role="D"))
    proof = identity.resolve(anchor, events, players, now=at(-115))
    assert proof["resolved"]
    quote = {k:anchor[k] for k in receipt["quote"] if k != "fresh"}
    receipt.update(shadow={"offer":anchor,"clock":"wall"}, identity=proof, event_id=proof["event_id"],
                   quote=dict(quote,fresh=True))
    assert member.join_problem(anchor, receipt, NOW) is None
    return events, players, offers, anchor, receipt, boxes[0]


def compact(o):
    quotes = [["demon",o["line"],1]]
    return [wire.pack(o), [wire.seal(o, quotes), quotes], None]


@pytest.fixture
def slate(tmp_path, monkeypatch):
    events, players, offers, anchor, receipt, box = data()
    boxes, details = [], []
    for j, person in enumerate(players[:3]):
        for i in range(11):
            value = int(i % (j + 2) == 0)
            b = dict(box, player_id=person["id"], event_id=f"nhl:nhl:2026020{501+i}", start=at(-(i+1)*86400),
                     team=person["team_id"], stats=dict(box["stats"], goals=value, points=value, pp_goals=0),
                     context=dict(box["context"], position=person["role"]))
            boxes.append(b)
            details.append(splits._detail(b, {"full_game:first_goal_scorer":int(i == 4 and value)}, at(-2)))
    store.append(tmp_path/"nhl/history.db",boxes)
    store.append(tmp_path/"nhl/splits/history.db",details)
    with closing(sqlite3.connect(tmp_path/forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("nsf-"+"f"*32, json.dumps(receipt), "nhl", UD, "a", forecast.VERSION, "ok", at(-115)))

    def read(root, sport, now, counts, feeds, sources):
        feeds.update({app:dict(state="ok",at=at(-2)) for app in (PP,UD)})
        sources[PP] = dict(sport="nhl", platform=PP, seen=at(-2), main={}, other=list(map(compact,offers[:3])))
        return [(UD,o) for o in [anchor,*offers[3:]]]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a,**kw: (events,players))
    clock = [NOW.timestamp()+1]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda:clock[0]))
    for key in ("SCOUT_NHL_LINKED_GAMES_1229", "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS",
                "SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GEN_SOURCE_HOLDS",
                "SCOUT_GEN_BOARD_LETTERS", "SCOUT_ZERO_UNSUPPORTED"):
        monkeypatch.setenv(key,"1")

    def build(on="1", **kw):
        return member.build(tmp_path, "nhl", now=NOW, env={"SPORTS_NHL_NAMED_GAMES_1231":on,
                                                          "SCOUT_MEMBER_WORKLOAD":"0"}, **kw)

    def snapshot(doc):
        monkeypatch.setattr(web, "_SNAP", {})
        monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (deepcopy(doc), "etag"))
        assert web._build(None, "nhl")[0] == 200
        return web._SNAP["nhl"]

    return build, snapshot, clock, offers, events, players


def test_five_game_logs_preserve_current_eligibility_quotes_and_grade(slate):
    build, snapshot, clock, offers, events, players = slate
    for o in offers:
        assert identity.resolve(o,events,players,now=at(0))["reason"] == "unverified_player_event_team"
    assert identity.resolve(dict(offers[0],opponent_name="Montréal Canadiens"),events,players,now=at(0))["resolved"]
    before, doc = build("0"), build()
    assert FIELD not in before and len(doc.get(FIELD, {})) == 5, (doc["counts"],doc["rows"],doc.get(FIELD))
    for key in ("rows","research_prices","feeds","model","source","built_at","expires_at"):
        assert before[key] == doc[key]
    old, new = snapshot(before), snapshot(doc)
    graded = [json.loads(ge.build("nhl", s["body"], now=clock[0], report=False)[0])["records"] for s in (old,new)]
    assert len(graded[0]) == len(graded[1]) == 6
    for original, changed in zip(*graded):
        for field in ("offer", "event", "player", "market", "slip_ok", "research_only", "key", "inventory_until"):
            assert original.get(field) == changed.get(field)
        for field in ("projection", "grade", "units", "units_model", "side", "p_over", "p_under", "p_side", "p_push",
                      "ap", "donor_until", "alternate_until", "stake_until", "read_rev", "no_stake"):
            assert original["scout"].get(field) == changed["scout"].get(field)
    assert new["index"].keys() == old["index"].keys()
    assert new["coverage"]["with_history"] == old["coverage"]["with_history"]+5
    for j,o in enumerate(offers):
        key = o["platform"], wire.rid(o)
        b, a = (s["index"][key]["rec"] for s in (old,new))
        assert not b["history"].get("l10") and a["history"]["nhl_linked_games"]
        assert a["history"]["l10"]["n"] == 10 and a["history"]["l10"]["over"] == [5,4,3,3,1][j]
        assert {k:v for k,v in a.items() if k not in ("history","history_until")} == {k:v for k,v in b.items() if k!="history"}
        assert not ge._form(a) and ge._donor_until(a,clock[0]) == ge._donor_until(b,clock[0])
        first, second = [ge.view(r, now=clock[0]) for r in (b,a)]
        assert first["research_only"] and second["research_only"] and not first["slip_ok"] and not second["slip_ok"]
        assert first["scout"]["units"] == second["scout"]["units"] == 0
        for field in ("projection","grade","units","units_model","side","p_over","p_under","p_side","no_stake",
                      "ap","donor_until","read_rev"):
            assert first["scout"].get(field) == second["scout"].get(field), (field, first["scout"], second["scout"])
        status, card = web.line_doc(None, "nhl", *key, new)
        assert status == 200 and card["forecast"] is None and card["record"] == a
        assert card["history"]["tally"] == a["history"]["l10"]
        assert any(a["offer"]["platform_label"] in c["value"] for c in card["context"]["rows"] if c["label"]=="NHL game log")


@pytest.mark.parametrize("bad", [
    "id", "wrong-team", "role", "wrong-source", "book-role", "book-name", "book-team", "opponent", "fixture",
    "duplicate-player", "namesake", "alias", "duplicate-event", "second-event", "event-id", "other-book",
    "roster-basis", "event-player", "stale-roster", "future-roster", "stale-event", "future-event", "stale-quote",
    "future-quote", "expires", "started", "delayed", "postponed", "line", "other-stat", "other-period", "lock",
    "forecast", "linked", "inferred", "refresh", "wrong-revision", "time-limit", "wrong-box", "wrong-split",
])
def test_rejects_missing_or_conflicting_identity_and_facts(bad):
    events, players, offers, _, _, box = data()
    o, player, e = offers[4], players[2], events[0]
    original = deepcopy(player)
    if bad == "id": player["id"] += "1"
    if bad == "wrong-team": player["team_id"] = 20
    if bad == "role": player["role"] = "L"
    if bad == "wrong-source": e["source"] = "espn"
    if bad == "book-role": o["role"] = "L"
    if bad == "book-name": o["player"] = "N. Abruzzese"
    if bad == "book-team": o["team_name"] = "Tampa Lightning"
    if bad == "opponent": o["opponent_name"] = "Montreal"
    if bad == "fixture": o["teams"].reverse()
    if bad == "duplicate-player": players.append(dict(player, observed_at=at(-21601)))
    if bad == "namesake": players.append(dict(player, id="nhl:nhl:8400000", name=o["player"], observed_at=at(-21601)))
    if bad == "alias": players[0]["aliases"] = [o["player"]]
    if bad == "duplicate-event": events.append(dict(e, observed_at=at(-21601)))
    if bad == "second-event": events.append(dict(e, id="nhl:nhl:2026020999"))
    if bad == "event-id": o["event_id"] = "nhl:underdog:abc"
    if bad == "other-book": o["player_id"] = IDS[2]
    if bad == "roster-basis": player["roster_basis"] = ["source",o["event_id"],o["start"]]
    if bad == "event-player": player["event_id"] = e["id"]
    if bad == "stale-roster": player["observed_at"] = at(-21600)
    if bad == "future-roster": player["observed_at"] = at(.0001)
    if bad == "stale-event": e["observed_at"] = at(-21600)
    if bad == "future-event": e["observed_at"] = at(.0001)
    if bad == "stale-quote": o["observed_at"] = at(-300)
    if bad == "future-quote": o["observed_at"] = at(.0001)
    if bad == "started": e["start"] = o["start"] = at(0)
    if bad == "delayed": e["start"] = at(9999)
    if bad == "postponed": e["status"] = "postponed"
    if bad == "line": o["line"] = 1.5
    if bad == "other-stat": o["stat"] = "points"
    if bad == "other-period": o["scope"] = "first_period"
    seal(o)
    if bad == "wrong-revision": o["revision"] = "b"*64
    row = member._bare_row("nhl",wire.rid(o),o,NOW)
    row["link"] = {"event_id": e["id"]}
    if bad == "lock": row["source_lock"] = at(120)
    if bad == "expires": row["quote"]["expires_at"] = at(0)
    if bad == "forecast": row["forecast"] = {}
    if bad == "linked": row["link"]["player_id"] = player["id"]
    if bad == "inferred": row["inferred_roster"] = True
    if bad == "refresh": row["quote"]["missing_reason"] = "refresh_pending"
    box.update(player_id=original["id"], _revision="r", team=14)
    detail = splits._detail(box, {"full_game:first_goal_scorer":1}, at(-2))
    if bad == "wrong-box": box["player_id"] = players[1]["id"]
    if bad == "wrong-split": detail["context"]["base"] = "unrelated"
    result = {}
    def prior(pid):
        assert bad in ("wrong-box", "wrong-split") and pid == original["id"]
        return [box]
    nhl_named_games.collect([row], [], result, events, players, at(0), prior, lambda pid:[detail],
                            0 if bad == "time-limit" else float("inf"))
    assert result == {}


@pytest.mark.parametrize("source", ["player", "event", "analysis"])
def test_exact_expiry_drops_only_history_on_board_and_card(slate,source):
    build, snapshot, clock, offers, events, players = slate
    if source == "player":
        for p in players[:3]:
            p["observed_at"] = at(-21570)
    if source == "event":
        for e in events:
            e["observed_at"] = at(-21570)
    before, doc = build("0"), build()
    base = snapshot(before)
    snap = snapshot(doc)
    stop = NOW.timestamp() + (180 if source == "analysis" else 30)
    assert snap["history_until"] == stop
    for o in offers:
        key = o["platform"],wire.rid(o)
        active = snap["index"][key]["rec"]
        assert active["history_until"] == stop
        clock[0] = stop - .0001
        assert web.line_doc(None,"nhl",*key,snap)[1]["history"]["series"]
        clock[0] = stop
        status, card = web.line_doc(None,"nhl",*key,snap)
        assert status == 200 and not card["history"]["series"]
        assert card["record"] == base["index"][key]["rec"]
    restored = web._retire_periods(None)
    assert restored["coverage"] == base["coverage"] and "history_until" not in restored
    for k in base["index"]:
        assert base["index"][k]["rec"] == restored["index"][k]["rec"]


def test_unsupported_records_never_gain_extra_time(slate):
    build,snapshot,clock,offers,*_ = slate
    o = offers[0]
    r = snapshot(build())["index"][PP,wire.rid(o)]["rec"]
    stop = r["history_until"]
    assert ge._donor_until(r,clock[0]) > stop
    for part,key,value in [
        ("", "view_only", False), ("","slip_ok",True), ("","price_ladder_only",False),
        ("","research_only",False), ("","point_estimate",{"projection":1}),
        ("history","nhl_named_games",1), ("history","nhl_linked_games",False), ("event","id_kind","canonical"),
        ("market","stat","points"), ("market","line_type","goblin"), ("market","period","first_period"),
        ("player","id","nhl:nhl:8479705"), ("offer","line",1.5), ("offer","under",{"offered":True}),
        ("scout","units",.1), ("scout","units_model",.1), ("scout","grade","A"),
        ("scout","projection",1.), ("scout","p_over",.75), ("scout","read_rev","published"),
    ]:
        changed = deepcopy(r)
        (changed[part] if part else changed)[key] = value
        assert ge._donor_until(changed,clock[0]) == stop, (part,key,value)
    for part,key,value in [
        ("", "inventory_until",clock[0]+5), ("event","lock_utc",at(6)), ("offer","expires_at",at(6)),
        ("scout","stake_until",clock[0]+5), ("scout","donor_until",clock[0]+5),
    ]:
        changed = deepcopy(r)
        (changed[part] if part else changed)[key] = value
        assert ge._donor_until(changed,clock[0]) == clock[0]+5
    assert ge._donor_until(dict(r, stale=True),clock[0]) == 0


def test_renewal_rechecks_every_quote_without_moving_evidence_clocks(slate, tmp_path, monkeypatch):
    from sports.new_sports import current_quotes
    build, snapshot, clock, offers, *_ = slate
    base = build()
    original = deepcopy(base)
    mark = at(31)
    updated = [dict(o, observed_at=mark) for o in offers]
    ud = {r["row_id"]:dict(r["offer"], observed_at=mark) for r in base["rows"]}
    def capture(path, sport, app, now, base_at, *, repair, price_sources):
        if app == PP:
            price_sources[PP] = dict(sport="nhl", platform=PP, seen=mark, main={}, other=list(map(compact,updated[:3])))
        return member._instant(mark), ud if app == UD else {}
    monkeypatch.setattr(member, "_load_snapshot", lambda *a:base)
    monkeypatch.setattr(current_quotes, "_stamp", lambda path:1)
    monkeypatch.setattr(current_quotes, "_capture", capture)
    monkeypatch.setattr(current_quotes, "_CACHE", {})
    env = {member.SNAPSHOT_ENV:"1"}
    clock[0] = NOW.timestamp()+34
    doc = current_quotes.current(tmp_path,"nhl",env,now=at(34))
    assert doc[FIELD] == base[FIELD] and doc["analysis_at"] == at(0)
    good = snapshot(doc)
    for o in updated:
        item = good["index"][o["platform"], wire.rid(o)]["rec"]
        assert item["offer"]["seen_at"] == mark
        assert item["history_until"] == NOW.timestamp()+180
    changed = deepcopy(doc)
    pp = seal(dict(updated[0], offer_id="999"))
    changed["research_prices"][PP]["other"][0] = compact(pp)
    u = next(r for r in changed["rows"] if r["row_id"]==wire.rid(updated[3]))
    u["offer"]["sides"]["over"]["multiplier"] = 3.01
    other = snapshot(changed)
    assert not other["index"][PP, wire.rid(pp)]["rec"]["history"].get("l10")
    assert not other["index"][UD, u["row_id"]]["rec"]["history"].get("l10")
    for o in updated[1:3]:
        assert other["index"][PP,wire.rid(o)]["rec"]["history"]["l10"]
    clashing = deepcopy(doc)
    conflict = next(r for r in clashing["rows"] if r["row_id"] == wire.rid(updated[3]))
    conflict["offer"]["role"] = "G"
    assert not snapshot(clashing)["index"][UD, wire.rid(updated[4])]["rec"]["history"].get("l10")
    assert base == original
    for flag in ("SCOUT_QUOTE_HISTORY", "SCOUT_RESEARCH_1220"):
        assert FIELD not in current_quotes.current(tmp_path,"nhl",dict(env, **{flag:"0"}),now=at(34))


def test_corrupt_receipt_or_replayed_price_does_not_hide_the_offer(slate):
    build,snapshot,clock,offers,*_ = slate
    doc = build()
    for pos in (0,3):
        o = offers[pos]
        k = o["platform"],wire.rid(o)
        for problem in ("clock","expiry","future","stale","wrong-player","wrong-event","bad-count","game","duplicate","tamper"):
            changed = deepcopy(doc)
            saved = changed[FIELD][k[1]]
            p = saved[1]
            log = p[-1]
            if problem == "clock": p[0] = at(-1)
            if problem == "expiry": p[2] = at(1)
            if problem == "future": p[3] = at(.5)
            if problem == "stale": p[4] = at(-21599)
            if problem == "wrong-player": log["player_id"] = "nhl:nhl:1111111"
            if problem == "wrong-event": log["games"][0][0] = log["event_id"]
            if problem == "bad-count": log["games"][0][3] = -1
            if problem == "game": log["games"][0][1] = at(0)
            if problem == "duplicate": log["games"][1][0] = log["games"][0][0]
            saved[0] = nhl_names.seal(o,p)
            if problem == "tamper": log["games"][1][3] += 1
            after = snapshot(changed)
            assert not after["index"][k]["rec"]["history"].get("l10"), problem
            assert web.line_doc(None,"nhl",*k,after)[0] == 200


def test_current_worker_switches_and_cached_rollback(slate, tmp_path, monkeypatch):
    from sports.new_sports import current_quotes
    build, snapshot, clock, offers, *_ = slate
    base = build()
    monkeypatch.setattr(member, "_BOARD", {})
    monkeypatch.setattr(current_quotes, "current", lambda *a:base)
    env = {member.switch_name("nhl"):"1"}
    def read(**extra):
        code, raw = member.board(tmp_path, "nhl", dict(env, **extra), now=NOW)
        assert code == 200
        return json.loads(raw)
    assert read()[FIELD] == base[FIELD]
    for flag in ("SCOUT_RESEARCH_1220","SCOUT_QUOTE_HISTORY","SPORTS_NHL_NAMED_GAMES_1231"):
        doc = read(**{flag:"0"})
        assert FIELD not in doc
        assert read()[FIELD] == base[FIELD]
    monkeypatch.setenv("SCOUT_NHL_LINKED_GAMES_1229","0")
    assert not any(v["rec"]["history"].get("nhl_linked_games") for v in snapshot(base)["index"].values())


def test_no_room_never_displaces_quotes(slate):
    build, *_ = slate
    plain = build("0")
    limit = member._size(plain) + 1200
    off, on = [build(v,max_bytes=limit) for v in ("0","1")]
    assert FIELD not in on and on["research_prices"] == off["research_prices"] and on["rows"] == off["rows"]


def test_large_pp_mixed_slate_retains_verified_names(slate, monkeypatch):
    build, snapshot, clock, offers, events, players = slate
    original, collect = member.read_offers, nhl_named_games.collect
    captured = []

    def read(root, sport, now, counts, feeds, sources):
        result = original(root, sport, now, counts, feeds, sources)
        for i in range(398):
            o = dict(offers[1], offer_id=str(200+i), player_id=f"nhl:prizepicks:{500000+i}", player=f"Test Player {i}")
            if i == 397:
                o["scope"] = "first_period"
            sources[PP]["other"].append(compact(seal(o)))
        return result

    def inspect(primary, extra, *args):
        row, = [r for r in extra if r["offer"]["player_id"] == IDS[1]]
        before = deepcopy(row)
        collect(primary, extra, *args)
        assert row == before
        captured.append(row)

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(nhl_named_games, "collect", inspect)
    monkeypatch.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
    control = build()
    monkeypatch.setenv("SPORTS_NHL_PP_COLUMNS_1230", "1")
    doc = build()
    assert doc["counts"]["nhl_pp_candidates"] == 401 and doc["counts"]["nhl_pp_1p_candidates"] == 1
    plain, marked = captured
    assert marked == dict(plain, _nhl_attempted=True) and marked["_nhl_attempted"] is True
    assert nhl_names.target(plain) and not nhl_names.target(marked)
    assert len(control[FIELD]) == 5 and doc[FIELD] == control[FIELD]
    assert doc["rows"] == control["rows"] and doc["research_prices"] == control["research_prices"]


def test_busy_pp_marker_is_private_and_exact(slate, monkeypatch):
    build, snapshot, clock, offers, events, players = slate
    original = nhl_named_games.collect
    checks = []

    def inspect(primary, extra, result, *args):
        original(primary, extra, result, *args)
        row, = [r for r in extra if r["offer"]["player_id"] == IDS[1]]
        marked = dict(row, _nhl_attempted=True)
        assert not nhl_names.target(marked)
        for prim, more in [
                ([marked], []), ([], [dict(marked, _nhl_attempted=1)]),
                ([], [dict(marked, _nhl_attempted=False)]), ([], [dict(marked, inferred_roster=True)]),
                ([], [dict(marked, _ladder_key="")]), ([], [dict(marked, _ladder_key=None)]),
                ([], [dict(marked, link={})]),
                ([], [dict(marked, offer=dict(marked["offer"], revision="0"*64))]),
                ([], [dict(marked, quote=dict(marked["quote"], missing_reason="refresh_pending"))]),
                ([], [marked, row])]:
            blocked = {}
            original(prim, more, blocked, *args)
            assert not blocked
        ok = {}
        original([], [marked], ok, *args)
        assert ok == {row["row_id"]: result[row["row_id"]]}
        assert marked == dict(row, _nhl_attempted=True)
        checks.append(True)

    monkeypatch.setattr(nhl_named_games, "collect", inspect)
    build()
    assert checks == [True]

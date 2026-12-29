"""A hidden reception belongs on the opened card only."""
import base64
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import time
import zlib

import pytest

import grade_every
from history_point import ladders, nfl_catch as contract
from sports import listed, listed_research, names, nfl_catch as worker
from sports.tests.test_nfl_period_gaps_1220 import build, NOW as CLOCK, PID, WHO
import workspace_ladders
import workspace_listings as web


NOW = int(CLOCK)
TIP = NOW + 14400
PP, UD = "prizepicks", "underdog"
FLAG = "SPORTS_NFL_CATCH_LOGS_1229"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for flag in (FLAG, "SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_PP_LADDERS",
                 "SPORTS_NFL_PERIOD_GAP_GUARD", "SPORTS_PERIOD_SUMMARIES_1213", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(web.time, "time", lambda: NOW)
    monkeypatch.setattr(grade_every, "_OUT", {})


def quotes(book):
    rows = []
    for quarter in (True, False):
        for yards in (True, False):
            rows.append([str(301 + len(rows)), TIP, "711", "802" if quarter else "803", WHO, "IND", "TEN",
                         "QB", "pass_yds" if yards else "pass_td", "Pass Yards" if yards else "Pass TDs",
                         "q1" if quarter else "first_half", 11 if yards else .5, True, True if book == UD else None, 0])
    if book == UD:
        rows.append(["309", TIP, "711", "812", "Other Catch", "IND", "TEN", "TE",
                     "rush_rec_td", "Rush + Rec TDs", "first_half", .5, 1.8, None, 0])
    return rows


def plays(hidden=True):
    log = []

    def add(q, kind, yards, **actors):
        i = len(log) + 1
        log.append(dict(seq=i, period=q, type=kind, play_id=str(i), team_id="h", offense_id="h", defense_id="v",
                        yards=yards, scoring=0, penalty=0, turnover=int("Recovery" in kind), scoring_type=None,
                        athletes=json.dumps([dict(id=pid, role=k) for k, pid in actors.items()])))

    add(1, "Pass Reception", 11, passer=PID, receiver="21")
    if hidden:
        add(2, "Fumble Recovery (Opponent)", 0, passer=PID, receiver="22", fumbler="22", recoverer="31")
    else:
        add(2, "Pass Reception", 7, passer=PID, receiver="22")
    add(3, "Pass Incompletion", 0, passer=PID)
    add(4, "Pass Reception", 8, passer=PID, receiver="21")
    if hidden:
        # Later QB recovery obscures a pass attempt, but no catch.
        add(4, "Fumble Recovery (Own)", 0, passer=PID, fumbler=PID, recoverer=PID, receiver="21")
        log[-1]["turnover"] = 0
    else:
        add(4, "Pass Incompletion", 0, passer=PID)
    return log


def seed(tmp_path, change=None):
    qb = {"passing.passingAttempts": 5, "passing.completions": 3, "passing.passingYards": 26,
          "passing.passingTouchdowns": 0, "passing.interceptions": 0, "passing.sackYardsLost": 0}
    db, logs = build([(qb, plays(n == 0)) for n in range(4)])
    with closing(db):
        db.execute("CREATE TABLE sports_game_plays_z(league,event_id,cols,data)")
        for eid, log in logs.items():
            first = int(eid == "1")
            target = {"receiving.receptions": 1, "receiving.receivingYards": 7, "receiving.longReception": 7,
                      "receiving.receivingTargets": 1, "receiving.receivingTouchdowns": 0,
                      "fumbles.fumbles": first, "fumbles.fumblesLost": first}
            other = {"receiving.receptions": 2, "receiving.receivingYards": 19, "receiving.longReception": 11,
                     "receiving.receivingTargets": 2, "receiving.receivingTouchdowns": 0}
            defense = {"fumbles.fumblesRecovered": first}
            totals = dict(completions=3, passingAttempts=5, rushingAttempts=0, netPassingYards=26, fumblesLost=first)
            if change:
                change(db, eid, log, target, other, defense, totals)
            for pid, name, team, facts in (("22", "Other Catch", "h", target), ("21", "More Catches", "h", other),
                                           ("31", "Test Defender", "v", defense)):
                db.execute("INSERT INTO sports_game_players VALUES ('nfl',?,?,?,?,?,?,?,?,1)",
                           (eid, names.key(name), name, pid, team, "v" if team == "h" else "h", 1, json.dumps(facts)))
            for tid, oid, data in (("h", "v", totals), ("v", "h", {"fumblesLost": 0})):
                db.execute("INSERT INTO sports_game_teams VALUES ('nfl',?,?,?,?)", (eid, tid, oid, json.dumps(data)))
            cols = list(log[0])
            raw = json.dumps([[p[k] for k in cols] for p in log]).encode()
            db.execute("INSERT INTO sports_game_plays_z VALUES('nfl',?,?,?)",
                       (eid, ",".join(cols), base64.b64encode(zlib.compress(raw)).decode()))
        db.commit()
        with closing(sqlite3.connect(tmp_path / "games.db")) as target_db:
            db.backup(target_db)
    root = tmp_path / "feed"
    root.mkdir()
    for book in (PP, UD):
        doc = dict(v=1, league="nfl", at=NOW, book=book, rows=quotes(book) if book == UD else [])
        if book == PP:
            doc["ladders"] = ladders.pack([("demon", r) for r in quotes(PP)], [])
        listed.write(root, "nfl", book, doc)
    return root


def read(root):
    report = listed_research.run(root, NOW, seconds=4)
    assert isinstance(report["nfl"], int), report
    return json.loads(listed.response(root, "nfl", NOW)[1])


def board(src, **kw):
    event = dict(id="nfl:espn:977", id_kind="canonical", teams=["IND", "TEN"], status="scheduled",
                 start_utc=listed.iso(TIP), lock_utc=listed.iso(TIP))
    event.update(kw)
    entry = dict(e=event["id"], start=listed.iso(TIP), rec=web._dump(dict(event=event)))
    return web.build("nfl", dict(index={(PP, "native"): entry}), src, NOW)


def card(view, book, r):
    if book == PP:
        rid = workspace_ladders._id("nfl", r, "demon")
    else:
        rid, = [rid for (app, rid), item in view["cards"].items() if app == book and item[2] == r[0]]
    status, data = web.line(view, book, rid)
    assert status == 200
    return json.loads(grade_every._card("nfl", data))


def test_exact_history_in_card_no_board_or_grade_changes(tmp_path, monkeypatch):
    root = seed(tmp_path)
    monkeypatch.setenv(FLAG, "0")
    baseline = read(root)
    before = board(baseline)
    monkeypatch.setenv(FLAG, "1")
    src = read(root)
    assert src["research"]["series"] == baseline["research"]["series"]
    assert len(src["research"][contract.FIELD]) == 9
    after = board(src)
    assert after["body"] == before["body"] and after["cards"] == before["cards"]
    assert len(after["nfl_catch_games"]) == 9
    for book in (UD, PP):
        for r in quotes(book):
            doc = card(after, book, r)
            old = card(before, book, r)
            assert doc["record"] == old["record"]
            assert not old["history"]["series"]
            assert not doc["record"].get("point_estimate") and not doc["record"]["history"]["l10"]
            assert doc["record"]["research_only"] and not doc["record"]["slip_ok"]
            value = (11 if r[10] == "q1" else 18) if r[8] == "pass_yds" else 0
            assert [v["value"] for v in doc["history"]["series"]] == [value] * 4
            assert doc["history"]["avg"] == value
            assert doc["history"]["tally"]["n"] == 4
            assert doc["history"]["tally"]["push"] == 4 * (value == r[11])
            assert doc["history"]["scope"] == r[10]
            assert any("fumble" in x["value"] for x in doc["context"]["rows"] if x["label"] == "Latest game")


@pytest.mark.parametrize("fault", [
    "gain", "targets", "longest", "loss", "defender", "qb", "other", "net", "receiver", "scorer", "late",
    "turnover", "penalty", "team", "duplicate", "ambiguous", "low", "after", "order", "gaps", "nopbp",
])
def test_missing_or_contradictory_facts_leave_holds_unchanged(tmp_path, fault):
    def alter(db, eid, log, target, other, defense, totals):
        if fault == "gaps" and eid in ("2", "3"):
            db.execute("UPDATE sports_game_games SET participants=0 WHERE event_id=?", (eid,))
        if eid != "1":
            return
        p = log[1]
        if fault == "gain":
            target["receiving.receivingYards"] = 2
        elif fault == "targets":
            target["receiving.receivingTargets"] = 2
        elif fault == "longest":
            target.pop("receiving.longReception")
        elif fault == "loss":
            target["fumbles.fumblesLost"] = 0
        elif fault == "defender":
            defense["fumbles.fumblesRecovered"] = 0
        elif fault == "qb":
            totals["passingAttempts"] += 1
        elif fault == "other":
            other["receiving.longReception"] = 12
        elif fault == "net":
            totals["netPassingYards"] += 1
        elif fault == "receiver":
            p["athletes"] = p["athletes"].replace("22", "21", 1)
        elif fault == "scorer":
            p["scoring"] = 1
        elif fault == "turnover":
            p["turnover"] = 0
        elif fault == "penalty":
            p["penalty"] = 1
        elif fault == "team":
            p["offense_id"] = "v"
        elif fault in ("duplicate", "ambiguous"):
            p["athletes"] = json.dumps([*json.loads(p["athletes"]),
                                         dict(id="22", role="receiver" if fault == "duplicate" else "lateral")])
        elif fault == "low":
            db.execute("UPDATE sports_game_games SET fetched_at=start WHERE event_id='1'")
        elif fault == "after":
            p["period"] = 3
            log[0]["period"] = 2
        elif fault == "order":
            log[2]["seq"] = 2
        elif fault == "nopbp":
            db.execute("UPDATE sports_game_games SET participants=0 WHERE event_id='1'")
        elif fault == "late":
            log[-1]["athletes"] = log[-1]["athletes"].replace("21", "22")
    assert contract.FIELD not in read(seed(tmp_path, alter))["research"]


@pytest.mark.parametrize("change", ["game", "name", "role", "player", "scope", "label", "withdraw", "signature",
                                     "team", "lock", "status", "age", "capture", "flag", "duplicate", "clock"])
def test_receipt_is_specific_to_a_current_player_and_period(tmp_path, monkeypatch, change):
    src = read(seed(tmp_path))
    raw = next(v for v in src["books"] if v["book"] == UD)["rows"]
    row = raw[0]
    packet = src["research"][contract.FIELD]
    key = contract.key(UD, row)
    event = {}
    if change in ("game", "player", "name", "role", "label", "scope", "team"):
        index = dict(game=2, player=3, name=4, role=7, label=9, scope=10, team=5)[change]
        row[index] += "X"
    elif change == "withdraw":
        packet.pop(key)
    elif change == "signature":
        packet[key][2][0][-1] += 1
    elif change == "lock":
        event["lock_utc"] = listed.iso(NOW)
    elif change == "status":
        event["status"] = "in_play"
    elif change == "age":
        src["research"]["at"] -= 2400
    elif change == "capture":
        src["research"]["at"] += 1
    elif change == "flag":
        monkeypatch.setenv(FLAG, "0")
    elif change == "duplicate":
        raw.append(deepcopy(row))
    elif change == "clock":
        event["start_utc"] = listed.iso(TIP + 60)
    view = board(src, **event)
    assert (UD, row[0]) not in (view or {}).get(contract.FIELD, {})


def test_no_extension_when_deadline_or_size_budget_is_exhausted(tmp_path, monkeypatch):
    append = worker.Review.append
    calls = []

    def exhausted(self, data, series, at, deadline, limit, team):
        calls.append(True)
        assert append(self, data, series, at, deadline, len(data), team) == data
        return append(self, data, series, at, time.monotonic(), limit, team)

    monkeypatch.setattr(worker.Review, "append", exhausted)
    assert contract.FIELD not in read(seed(tmp_path))["research"] and calls


def test_identical_history_recounts_a_new_line_and_drops_at_expiry(tmp_path, monkeypatch):
    src = read(seed(tmp_path))
    row = next(v for v in src["books"] if v["book"] == UD)["rows"][0]
    row[11] -= 1
    view = board(src)
    assert card(view, UD, row)["history"]["tally"] == dict(n=4, over=4, push=0, under=0)
    monkeypatch.setattr(web.time, "time", lambda: NOW + 1)
    view["proof_until"] = NOW + 1
    assert not card(view, UD, row)["history"]["series"]


def test_existing_q1_balance_wins_without_a_fresh_claim(tmp_path):
    def repair_later_attempt(db, eid, log, *unused):
        if eid == "1":
            log[-1].update(type="Pass Incompletion", athletes=log[2]["athletes"])
    src = read(seed(tmp_path, repair_later_attempt))
    row = quotes(UD)[0]
    assert listed_research.binding("nfl", row) in src["research"]["series"]
    assert contract.key(UD, row) not in src["research"][contract.FIELD]
    assert len(card(board(src), UD, row)["history"]["series"]) == 4


@pytest.mark.parametrize("clock", ["offer", "source", "proof"])
def test_retained_card_loses_only_the_extra_games_at_exact_expiry(tmp_path, monkeypatch, clock):
    src = read(seed(tmp_path))
    book = next(v for v in src["books"] if v["book"] == UD)
    row = book["rows"][0]
    if clock == "offer":
        row.append(NOW + 30)
    if clock == "source":
        book["at"] = NOW - web.FRESH + 30
    view = board(src)
    # Even if the underlying view remains otherwise usable on a repeat read.
    view["stop"] = NOW + web.FRESH
    if clock == "proof":
        view["proof_until"] = NOW + 30
    for offset in (29, 30, 31):
        monkeypatch.setattr(web.time, "time", lambda: NOW + offset)
        if clock == "offer" and offset >= 30:
            rid, = [rid for (app, rid), item in view["cards"].items() if app == UD and item[2] == row[0]]
            assert web.line(view, UD, rid) is None
        else:
            assert bool(card(view, UD, row)["history"]["series"]) == (offset < 30)


def test_no_game_reused_when_raw_source_player_or_offer_changes(tmp_path):
    src = read(seed(tmp_path))
    view = board(src)
    row = quotes(UD)[0]
    app, rid = next(key for key, item in view["cards"].items() if key[0] == UD and item[2] == row[0])
    prior, _, native = view["cards"][app, rid]
    actor = json.loads(prior)
    actor["player"]["id"] = "nfl:underdog:999"
    view["cards"][app, rid] = (web._dump(actor), b"[]", native)
    assert not card(view, UD, row)["history"]["series"]


def test_cached_game_receipt_cannot_replace_an_existing_game_log(tmp_path):
    src = read(seed(tmp_path))
    row = quotes(UD)[0]
    src["research"]["series"][listed_research.binding("nfl", row)] = [PID, [["2026-11-04", "TEN", 20]], None]
    view = board(src)
    assert (UD, row[0]) not in view[contract.FIELD]
    assert [x["value"] for x in card(view, UD, row)["history"]["series"]] == [20]

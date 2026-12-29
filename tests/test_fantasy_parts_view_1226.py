"""Player-card provenance is optional and cannot change a grade, line or receipt."""

import copy
import json
import time

import pytest

from history_point import estimate, fantasy, offer_stats as rules, weighted
import workspace_listings as listings


NOW = 1798244321
PP, UD = "prizepicks", "underdog"
NBA = [[28,8,4,0,1,3], [18,6,2,1,1,2], [4,4,2,3,1,0], [0,0,0,0,0,1]]
NFL = [[0,0,0,-1,0,2,30,1,1,0,0,1], [0,0,0,0,0,2,30,1,0,0,0,0], [0,0,0,0,0,0,0,0,0,0,0,0]]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(listings.time, "time", lambda: NOW)
    monkeypatch.setattr(listings, "pulled_on", lambda: False)
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")


def source(lg="nba", app=PP, role=None, scope="full_game", n=4, *, start=None):
    pp = app == PP
    label = "Fantasy Score" if pp else "Fantasy Points"
    if lg == "nba":
        stat, role, club, opp = rules.PP_NBA if pp else rules.UD_POINTS, role or "G", "GSW", "DEN"
        raw, vals = NBA, [43.6, 32.2, 23.8, -1]
    else:
        stat, role, club, opp = rules.PP_NFL if pp else rules.UD_POINTS, role or "WR", "IND", "TEN"
        if role == "K":
            raw, vals = [[1,1,1,1,1,1], [0,0,0,1,0,0], [0,0,0,0,1,0]], [11,1,-1]
        elif pp:
            raw, vals = NFL, [15.9,11,0]
        else:
            raw, vals = [v[:-1] for v in NFL], [7.9,10,0]
    row = ["quote",NOW+3600 if start is None else start,"game","native","One Player",club,opp,role,stat,label,scope,19.5,True,True,0]
    pid, at = "101", NOW-5
    samples, games, parts = [], [], []
    for i, v in enumerate(vals[:n]):
        stamp, eid = NOW - (i+1)*86400, str(400+i)
        date = listings._iso(stamp)
        samples.append((eid, date, v))
        games.append([date[:10],opp,v])
        parts.append([eid, stamp, stamp+8200, *raw[i]])
    series = {rules.binding(lg, row): [pid, games, estimate(samples,"new",before=listings._iso(at))]}
    suffix = fantasy.extension(lg, {app:[row]}, series, {(pid,scope,stat):parts}, at,
                               time.monotonic()+3, fantasy.MAX_BYTES)
    proof = dict(league=lg, at=at, v=1, series=series)
    if suffix:
        proof.update(json.loads(b'{"v":1' + suffix))
    book = dict(book=app, league=lg, at=NOW-1, v=1, rows=[row])
    return dict(books=[book], research=proof)


def card(src, *, event_id=None):
    book = src["books"][0]
    snap = None
    if event_id:
        event = dict(id=event_id, id_kind="canonical", start_utc=listings._iso(NOW+3600),
                     teams=["GS", "DEN"], status="scheduled")
        snap = dict(index={(PP,"existing"):dict(e=event_id, start=event["start_utc"],
                                                 rec=listings._dump(dict(event=event)))})
    view = listings.build(book["league"], snap, src, NOW)
    slot, = view["cards"]
    status, data = listings.line(view, *slot)
    assert status == 200
    return view, slot, json.loads(data)


@pytest.mark.parametrize("lg,app,scope,role,raw", [
    ("nba", PP, "full_game", "G", NBA[0]), ("nba", PP, "first_half", "C-F", NBA[0]),
    ("nba", UD, "full_game", "SG", NBA[0]), ("nfl", PP, "full_game", "WR", NFL[0]),
    ("nfl", UD, "full_game", "WR", NFL[0][:-1]), ("nfl", PP, "first_half", "K", [1]*6),
    ("nfl", PP, "q1", "K", [1]*6)])
def test_raw_components_explain_the_actual_weighted_estimate_without_changing_board(lg, app, scope, role, raw):
    src = source(lg, app, role, scope)
    view, _, doc = card(src)
    record, history = doc["record"], doc["history"]
    detail, games = history["fantasy"], history["series"]
    assert detail["player_id"] == record["player"]["id"] == lg+":player:espn:101"
    assert detail["event_id"] == record["event"]["id"]
    assert detail["stat"] == record["market"]["stat"]
    assert (detail["book"], detail["role"], detail["scope"], detail["sport"]) == (app, role, scope, lg)
    assert len(games) == detail["n"] == record["point_estimate"]["n"]
    assert detail["model"] == "history-p1"
    assert games[0]["parts"] == raw and games[0]["event_id"] == lg+":espn:400"
    columns = detail["components"]
    for i, c in enumerate(columns):
        avg = weighted([g["parts"][i] for g in games])
        assert c["mean"] == pytest.approx(avg, abs=.000001)
        assert c["points"] == pytest.approx(avg*c["weight"], abs=.000001)
    for game in games:
        assert sum(x*c["weight"] for x,c in zip(game["parts"], columns)) == pytest.approx(game["value"])
    assert round(sum(c["points"] for c in columns), 2) == detail["projection"] == record["point_estimate"]["projection"]
    assert not record["slip_ok"] and not record["scout"]["grade"]
    old = copy.deepcopy(src)
    old["research"].pop("fantasy_parts")
    old_view, _, prior = card(old)
    assert old_view["body"] == view["body"] and prior["record"] == record
    assert "fantasy" not in prior["history"] and all("parts" not in g for g in prior["history"]["series"])


def test_thin_history_describes_completed_games_only():
    _, _, doc = card(source(n=2))
    detail = doc["history"]["fantasy"]
    assert detail["n"] == 2 and "projection" not in detail and "model" not in detail
    assert not any("mean" in c or "points" in c for c in detail["components"])
    assert doc["history"]["series"][1]["parts"] == NBA[1]
    assert "point_estimate" not in doc["record"]


@pytest.mark.parametrize("bad", ["value", "date", "projection", "player", "known", "vector", "deleted",
                                 "old", "tampered", "mixed", "role", "lock", "schedule", "athlete",
                                 "period", "team", "opponent", "fixture", "wrong_label"])
def test_stale_or_mixed_components_never_rebind(bad):
    # Keep the scheduled tip unchanged from the original proof. PP only
    # publishes early locks on verified, minute-aligned short tip shifts.
    src = source(start=NOW//60*60+3600) if bad == "lock" else source()
    proof = src["research"]
    row = src["books"][0]["rows"][0]
    key = rules.binding("nba",row)
    entry, sealed = proof["series"][key], proof["fantasy_parts"][key]
    if bad == "value":
        entry[1][0][2] += 1
    elif bad == "date":
        entry[1][0][0] = entry[1][1][0]
    elif bad == "projection":
        entry[2]["projection"] += 1
    elif bad == "player":
        entry[0] = "222"
    elif bad == "old":
        proof["at"] -= 3000
    elif bad == "known":
        sealed[1][0][2] = NOW + 500
    elif bad == "vector":
        sealed[1][0][4] -= 1
    elif bad == "deleted":
        sealed[1].pop()
    elif bad == "tampered":
        proof["fantasy_parts"][key] = "damaged"
    elif bad == "mixed":
        proof["fantasy_parts"][key] = next(iter(source(app=UD)["research"]["fantasy_parts"].values()))
    elif bad == "lock":
        row.append(row[1]-600)
        src["books"][0]["prior_locks"] = {row[2]: [row[-1], row[1]]}
    else:
        i, v = {"role":(7,"F"), "schedule":(1,NOW+4000), "athlete":(3,"other"), "period":(10,"first_half"),
                "team":(5,"LAL"), "opponent":(6,"PHX"), "fixture":(2,"other"), "wrong_label":(9,"Fantasy Points")}[bad]
        row[i] = v
    _, _, doc = card(src)
    assert "fantasy" not in doc["history"]
    assert not any("parts" in g for g in doc["history"]["series"])


def test_unverified_early_lock_removes_fantasy_card():
    src = source()
    src["books"][0]["rows"][0].append(NOW+1800)
    assert listings.build("nba", None, src, NOW) is None


def test_price_alone_can_move_but_target_event_is_never_a_historical_result():
    src = source()
    src["books"][0]["rows"][0][11] = 23.5
    view, slot, doc = card(src, event_id="nba:espn:123")
    assert doc["history"]["fantasy"]["event_id"] == "nba:espn:123"
    assert doc["record"]["offer"]["line"] == 23.5
    _, _, bad = card(src, event_id="nba:espn:400")
    assert not bad["history"].get("fantasy")
    other, other_slot, _ = card(source(app=UD))
    view["fantasy_details"][slot] = other["fantasy_details"][other_slot]
    assert not json.loads(listings.line(view, *slot)[1])["history"].get("fantasy")


@pytest.mark.parametrize("bad", ["unknown_role", "unsupported_book", "late", "thin_vector", "negative",
                                 "bool", "duplicate", "gapped", "off_by_cent", "mixed_period"])
def test_malformed_games_are_not_even_cached(bad):
    src = source()
    key, entry = next(iter(src["research"]["series"].items()))
    row = src["books"][0]["rows"][0]
    data = src["research"]["fantasy_parts"][key][1]
    app = PP
    if bad == "unknown_role":
        row[7] = "QB"
    elif bad == "unsupported_book":
        app = UD
    elif bad == "late":
        data[0][2] = NOW+2
    elif bad == "thin_vector":
        data[0].pop()
    elif bad == "negative":
        data[0][3] = -4
    elif bad == "bool":
        data[0][6] = False
    elif bad == "duplicate":
        data[0][0] = data[1][0]
    elif bad == "gapped":
        data.pop()
    elif bad == "off_by_cent":
        entry[1][0][2] += .01
    elif bad == "mixed_period":
        row[10] = "first_half"
    assert not fantasy.extension("nba", {app:[row]}, {rules.binding("nba",row):entry},
                                 {("101","full_game",row[8]):data}, NOW-5, time.monotonic()+1, 10000)

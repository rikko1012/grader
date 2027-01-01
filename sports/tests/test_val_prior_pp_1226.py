"""A full shared lineup can support prior VAL logs without an event join."""
from copy import deepcopy
import json
import pytest

import grade_every
import workspace_newsports
from sports.new_sports import member, store, vlr_history
from sports.new_sports.identity import instant

AS_OF = "2026-12-26T06:26:55+00:00"
START = "2026-12-27T11:30:00+00:00"
VLR = "2026-12-27T16:00:00+00:00"
OLD = "2026-12-17T14:30:00+00:00"


def data():
    event = dict(id="valorant:vlr:802310", sport="valorant", source="vlr", status="scheduled",
                 start=VLR, observed_at=AS_OF, context=dict(best_of=5),
                 teams=[dict(id="1184", aliases=["FUT Esports"], history_tag="FUT"),
                        dict(id="6392", aliases=["Eternal Fire"], history_tag="EF")])
    players, rows, games = [], [], []
    for i in range(10):
        side = i // 5
        club, other = event["teams"][side], event["teams"][1-side]
        handle = ("Wo0t" if not i else f"player-{i}")
        pid = "valorant:vlr:" + str(21328+i)
        players.append(dict(id=pid, team_id=club["id"], name=handle, sport="valorant",
                            event_id=event["id"], observed_at=AS_OF))
        o = dict(sport="valorant", platform="prizepicks", offer_id=str(18496885+i),
                 event_id="valorant:prizepicks:213361", player_id="valorant:prizepicks:"+str(356998+i),
                 player=handle, team=club["aliases"][0], team_name=club["aliases"][0],
                 teams=[], opponent=other["aliases"][0], start=START, observed_at=AS_OF,
                 line=52.5, variant="standard", revision="v1", label="MAPS 1-3 Kills", stat="kills",
                 scope="maps1_3", sides={"over": {"multiplier": None}, "under": {"multiplier": None}})
        rid = member.row_id("valorant", "prizepicks", o["offer_id"])
        rows.append(member._bare_row("valorant", rid, o, instant(AS_OF)))
        for n in (1, 2, 3, 4, 5):
            games.append(dict(sport="valorant", source="vlr", event_id="valorant:vlr:802307",
                              player_id=pid, name=handle, team=club["history_tag"], opponent=other["history_tag"],
                              start=OLD, observed_at=AS_OF, known_at=AS_OF, scope=f"map{n}",
                              context={"map_position": n, "completed": True},
                              stats={"kills": 10+n, "rounds": 21}))
    return event, players, rows, games


def attach(folder, event, players, rows, games, *, budget=1, room=50000, duplicate=False):
    upcoming = folder / "upcoming"
    upcoming.mkdir()
    index = dict(observed_at=AS_OF, ids=["802310", "802311"] if duplicate else ["802310"])
    (upcoming/"index.json").write_text(json.dumps(index))
    for ident in index["ids"]:
        body = dict(event=dict(event, id=f"valorant:vlr:{ident}"), players=players)
        (upcoming/(ident+".json")).write_text(json.dumps(body))
    store.append(folder/"history.db", games)
    return vlr_history.attach(folder, rows, AS_OF, room, budget)


def test_previous_three_maps_keep_member_identity_prices_and_grade(tmp_path, monkeypatch):
    e, ps, rows, games = data()
    before = deepcopy(rows)
    assert attach(tmp_path, e, ps, rows, games) == 10
    for old, row in zip(before, rows):
        assert {k: v for k, v in row.items() if k != "research_log"} == old
        log = row["research_log"]
        assert log["prior_only"] is True and "point" not in log and log["event_id"] == old["offer"]["event_id"]
        assert len(log["games"]) == 1 and log["games"][0][3] == 36
        rec = workspace_newsports._bare_record(row, "valorant")
        bare = workspace_newsports._bare_record(old, "valorant")
        assert rec["history"]["l10"]["n"] == 1 and rec["history"]["prior_only"] is True
        assert not rec["slip_ok"] and rec["research_only"] and "point_estimate" not in rec
        assert rec["event"] == bare["event"] and rec["player"] == bare["player"] and rec["offer"] == bare["offer"]
        assert "different start times" in rec["scout"]["validation"]["detail"]
        prev, after = (grade_every.view(r, now=instant(AS_OF).timestamp())["scout"] for r in (bare, rec))
        assert after["validation"]["detail"] == "Player history only. Match details are unverified."
        assert after["hold"]["reason"] == "Player history only. Match details are unverified."
        assert "Player history only. Match details are unverified." in after["stake_reason"]
        assert after["no_stake"] == "missing_history"
        assert {k: v for k, v in prev.items() if k not in ("validation", "hold", "stake_reason", "no_stake")} == {
            k: v for k, v in after.items() if k not in ("validation", "hold", "stake_reason", "no_stake")}
        assert after["side"] is None and after["grade"] is None and after["units"] == 0.0 and after["p_side"] is None
    monkeypatch.setattr(workspace_newsports.time, "time", lambda: instant(AS_OF).timestamp())
    snap = dict(index={(rows[0]["offer"]["platform"], rows[0]["row_id"]): dict(rec=workspace_newsports._bare_record(rows[0], "valorant"),
                row=rows[0], offer=rows[0]["offer"])}, props={}, feeds={"prizepicks": {"state": "ok", "at": AS_OF}},
                built_at=instant(AS_OF).timestamp(), at=instant(AS_OF).timestamp())
    st, card = workspace_newsports.line_doc(None, "valorant", "prizepicks", rows[0]["row_id"], snap)
    assert st == 200 and any("different start times" in str(c.get("value") or "") for c in card["context"]["rows"])
    assert not vlr_history.attach(tmp_path, rows, AS_OF, 50000, 1)


@pytest.mark.parametrize("bad", ["player", "handle", "source", "status", "team", "scope", "pid", "id",
    "one_side", "label", "price", "revision", "stale", "earlier", "future", "expired", "stale_roster",
    "fewer", "repeat", "format", "teammate", "provider_team", "duplicated_game", "linked", "forecast",
    "stale_index", "missing", "budget", "room", "rollback"])
def test_unproven_fixture_cannot_supply_even_a_partial_match(tmp_path, monkeypatch, bad):
    event, players, rows, games = data()
    player, row = players[0], rows[0]
    o = row["offer"]
    if bad == "player": player["name"] += "."
    if bad == "handle": o["player"] = "Wo0t!"
    if bad == "source": event["source"] = "provider"
    if bad == "status": event["status"] = "live"
    if bad == "team": player["team_id"] = "6392"
    if bad == "scope": o["scope"] = "maps1_2"
    if bad == "pid": o["player_id"] = rows[1]["offer"]["player_id"]
    if bad == "id": player["id"] = players[1]["id"]
    if bad == "one_side": del o["sides"]["under"]
    if bad == "label": o["label"] = "MAPS 1-2 Kills"
    if bad == "price": o["line"] = float("nan")
    if bad == "revision": o["revision"] = None
    if bad == "stale": row["quote"]["fresh"] = False
    if bad == "earlier": event["start"] = "2026-12-27T10:30:00+00:00"
    if bad == "future": o["observed_at"] = START
    if bad == "expired": row["quote"]["expires_at"] = AS_OF
    if bad == "stale_roster": player["observed_at"] = OLD
    if bad == "fewer": players.pop()
    if bad == "repeat": rows[-1] = rows[0]
    if bad == "format": event["context"]["best_of"] = 1
    if bad == "teammate": o["player"] = rows[1]["offer"]["player"]
    if bad == "provider_team": o["team_name"] = "Other"
    if bad == "linked": row["link"] = {"event_id": event["id"]}
    if bad == "forecast": row["forecast"] = {}
    if bad == "stale_index": event["observed_at"] = OLD
    if bad == "missing": rows.pop()
    if bad == "rollback": monkeypatch.setenv("SPORTS_VAL_PRIOR_ONLY", "0")
    assert attach(tmp_path, event, players, rows, games, budget=0 if bad=="budget" else 1,
                  room=100 if bad=="room" else 50000, duplicate=bad=="duplicated_game") == 0
    assert all("research_log" not in r for r in rows)


@pytest.mark.parametrize("bad", ["short", "changed_club", "wrong_map", "incomplete", "recent", "handle"])
def test_unverified_previous_series_stays_out(tmp_path, bad):
    e, ps, rows, games = data()
    for g in games:
        if bad == "changed_club": g["team"] = "OLD"
        if bad == "handle": g["name"] += "."
        if bad == "recent": g["start"] = "2026-12-26T00:01:00+00:00"
        if bad == "wrong_map" and g["scope"] == "map3": g["context"]["map_position"] = 1
        if bad == "incomplete" and g["scope"] == "map2": g["context"]["completed"] = False
    if bad == "short": games = [g for g in games if g["scope"] in ("map1","map2")]
    assert attach(tmp_path, e, ps, rows, games)==0


def _after_withdrawal(tmp_path, seconds=90):
    from datetime import timedelta
    e, ps, original, games = data()
    assert attach(tmp_path, e, ps, deepcopy(original), games) == 10
    now = instant(AS_OF) + timedelta(seconds=seconds)
    current = [member._bare_row("valorant", row["row_id"],
               dict(row["offer"], observed_at=now.isoformat()), now) for row in original[:-1]]
    return e, ps, current, now.isoformat()


def test_withdrawal_rechecks_current_ids_only_and_never_renews_complete_sheet(tmp_path):
    e, ps, current, now = _after_withdrawal(tmp_path)
    before = deepcopy(current)
    assert vlr_history.attach(tmp_path, current, now, 50000, 1) == 9
    assert len(current) == 9
    for row, raw, player in zip(current, before, ps):
        assert {k:v for k,v in row.items() if k != "research_log"} == raw
        log = row["research_log"]
        assert log["player_id"] == player["id"] and log["event_id"] == row["offer"]["event_id"]
        assert log["prior_only"] and log["games"] == [["valorant:vlr:802307", OLD, log["games"][0][2], 36]]
        rec = workspace_newsports._bare_record(row, "valorant")
        assert rec["event"]["id"] == raw["offer"]["event_id"] and rec["event"]["start_utc"] == START
        assert not rec["slip_ok"] and not rec.get("point_estimate")
        assert rec["history"]["l10"]["n"] == 1
    later = "2026-12-26T06:57:00+00:00"
    last = [member._bare_row("valorant", r["row_id"], dict(r["offer"], observed_at=later), instant(later))
            for r in before]
    assert not vlr_history.attach(tmp_path, last, later, 50000, 1)


@pytest.mark.parametrize("bad", ["renamed", "id", "other_team", "repeat", "extra", "second_game",
    "player", "roster_id", "withdrawn", "corrupt", "stale", "clock", "match", "earlier",
    "duplicate", "different_scope", "returned", "partial", "late", "future", "deadline"])
def test_incomplete_sheet_is_never_an_identity_source(tmp_path, bad):
    from sports.new_sports import vlr_pp
    e, ps, current, now = _after_withdrawal(tmp_path)
    o = current[0]["offer"]
    if bad == "renamed": o["player"] += "."
    if bad == "id": o["player_id"] = "valorant:prizepicks:1"
    if bad == "other_team": o["opponent"] = "OTHER"
    if bad == "repeat": current[0] = current[1]
    if bad == "extra": current.append(deepcopy(current[0]))
    if bad == "second_game":
        another = deepcopy(current[0])
        another["offer"]["event_id"] = "valorant:prizepicks:213362"
        current.append(another)
    if bad == "player": ps[0]["name"] += "!"
    if bad == "roster_id": ps[0]["id"] = "valorant:vlr:1"
    if bad == "withdrawn": ps[-1]["id"] = "valorant:vlr:2"
    if bad == "corrupt": (tmp_path / vlr_pp.SEEN).write_bytes(b"{")
    if bad == "stale": o["observed_at"] = OLD
    if bad == "clock": e["start"] = "2026-12-27T16:01:00+00:00"
    if bad == "match":
        e["id"] = "valorant:vlr:999999"
        for p in ps: p["event_id"] = e["id"]
    if bad == "earlier":
        for r in current: r["offer"]["start"] = "2026-12-27T11:29:00+00:00"
    if bad == "duplicate":
        later = dict(e, id="valorant:vlr:802311", start="2026-12-28T14:00:00+00:00")
        (tmp_path / "upcoming/802311.json").write_text(json.dumps({"event":later, "players":[]}))
        (tmp_path / "upcoming/index.json").write_text(json.dumps(dict(observed_at=AS_OF, ids=["802310","802311"])))
    if bad == "different_scope":
        another = deepcopy(current[0])
        another["offer"]["scope"] = "maps1_2"
        current.append(another)
    if bad == "returned": current[0]["join"] = {}
    if bad == "partial": current.pop()
    if bad == "late": current[0]["quote"]["expires_at"] = now
    if bad == "future": e["observed_at"] = START
    (tmp_path / "upcoming/802310.json").write_text(json.dumps(dict(event=e,players=ps)))
    assert vlr_history.attach(tmp_path, current, now, 50000, 0 if bad=="deadline" else 1) == 0
    assert not any("research_log" in r for r in current)

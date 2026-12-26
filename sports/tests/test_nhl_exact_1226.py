"""Public contract shapes, synthetic games. No network calls or release state."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_market as market
from sports import results_values as rv
from sports.new_sports import handoff, member, member_research, nhl_first_period as period
from sports.new_sports import offers, split_collect, splits, store, underdog
from sports.tests.test_verified_splits_1213 import _nhl, AT, ASOF, NEXT, START


GAME = 2025020412
EID = "nhl:nhl:" + str(GAME)
PREFIX = "https://www.nhl.com/scores/htmlreports/20252026/"
PP = "prizepicks"
UD = "underdog"
SOURCE = Path(__file__).parent / "fixtures" / "new_sports_1210"


def fixture():
    game, boxes = _nhl()
    game.update(id=GAME, season=20252026, gameType=2)
    game["homeTeam"]["sog"] = 2
    game["awayTeam"]["sog"] = 0
    for box in boxes:
        box["event_id"] = EID
        box["context"]["position"] = "D"
        box["stats"].update(shifts=6, shots_on_goal=2 if box["player_id"].endswith(":4") else 0,
                            hits=3, blocked_shots=2)
    boxes[2].update(team=2, opponent=1)
    feed = deepcopy(game)
    feed["rosterSpots"] = [dict(teamId=b["team"], playerId=p, sweaterNumber=p + 10, positionCode="D")
                           for b, p in zip(boxes, (4, 3, 6))]
    def play(i, n, kind, code, clock, **details):
        return dict(eventId=i, periodDescriptor=dict(number=n, periodType="REG"), timeInPeriod=clock,
                    typeCode=code, typeDescKey=kind, details=details)
    feed["plays"] = [play(1, 1, "period-start", 520, "00:00"),
                     play(2, 1, "goal", 505, "04:10", scoringPlayerId=4, eventOwnerTeamId=1),
                     play(3, 1, "blocked-shot", 508, "05:30", shootingPlayerId=3, eventOwnerTeamId=2),
                     play(4, 1, "missed-shot", 507, "08:30", shootingPlayerId=3, eventOwnerTeamId=1),
                     play(5, 1, "period-end", 521, "20:00"),
                     play(6, 3, "shot-on-goal", 506, "14:20", shootingPlayerId=4, eventOwnerTeamId=1)]
    rail = dict(shotsByPeriod=[dict(periodDescriptor=dict(number=i, periodType="REG"), home=int(i != 2), away=0)
                               for i in (1, 2, 3)], gameReports=dict(toiHome=PREFIX+"TH020412.HTM", toiAway=PREFIX+"TV020412.HTM"))

    def report(side, nums):
        lines = [["TOI Shift Report"], ["Wednesday, December 10, 2025"], ["Game 0412"], ["Final"],
                 ["AWAY CLUB Game 10 Away Game 4"], ["HOME CLUB Game 10 Home Game 6"], [side + " CLUB"]]
        for num, secs in nums:
            lines.append([str(num) + " EXAMPLE"])
            lines.append(period.HEAD)
            parts = (0, 7, 7) if num == 16 else (4, 4, secs - 8)
            for ix, minutes in enumerate(parts, 1):
                if minutes:
                    lines.append([str(ix), "3" if num == 16 else "2", "-", f"{minutes:02}:00", "-", "-", "-"])
            lines.append(["TOT", "6", "-", str(secs) + ":00", "-", "-", "-"])
        return lines
    reports = {"home": report("HOME", [(14, 12), (13, 13)]), "away": report("AWAY", [(16, 14)])}
    return game, boxes, feed, rail, reports


def details():
    game, boxes, feed, rail, reports = fixture()
    proof = period.reconcile(game, feed, rail, reports)
    return boxes, splits.hockey(game, boxes, ASOF, first_period=proof)


def read(boxes, extra, *, who=3, stat=market.STAT, app=PP, scope="full_game"):
    return splits.games("nhl", dict(sport="nhl", platform=app, scope=scope, stat=stat, start=NEXT),
                        dict(player_id=f"nhl:nhl:{who}", event_id="nhl:nhl:900", source_start=NEXT), boxes, extra, ASOF)


def test_active_market_shapes_without_promoting_unsupported_forecasts():
    pp = json.loads((SOURCE / "pp_nhl.json").read_text(encoding="utf8"))
    pp["data"] = [pp["data"][0]]
    a = pp["data"][0]["attributes"]
    ref = pp["data"][0]["relationships"]["stat_type"]["data"]
    linked = next(r["attributes"] for r in pp["included"] if (r["type"],r["id"]) == ("stat_type",ref["id"]))
    for title, stat in ((market.TITLE, market.STAT), ("Power Play Points", "power_play_points")):
        a.update(stat_type=title, odds_type="standard", allowed_wager_types=None)
        linked["name"] = title
        row, = offers.prizepicks(pp, "nhl", AT)["offers"]
        assert (row["scope"], row["stat"]) == ("full_game", stat)
        assert member.coverage("nhl", stat, "full_game") == "stat_not_graded"
        a["odds_type"] = "demon"
        assert not offers.prizepicks(pp, "nhl", AT)["offers"]
    assert offers.period("nhl", market.TITLE, "1H") == (None, None)
    assert offers.period("wnba", market.TITLE, "Full") == (None, "full_game")
    assert offers.period("nhl", "Goalie Fantasy Score", "Full") == (None, "full_game")
    ud = json.loads((SOURCE / "ud_nhl.json").read_text(encoding="utf8"))
    s = ud["over_under_lines"][0]["over_under"]["appearance_stat"]
    s.update(stat="period_1_shots", display_stat="1st Period Shots on Goal")
    row, = underdog.parse(ud, "nhl", AT)["offers"]
    assert row["stat"] == "shots_on_goal" and row["scope"] == "first_period"
    assert member.coverage("nhl", "shots_on_goal", "first_period") == "line_not_graded"
    s.update(display_stat="Shots on Goal")
    assert not underdog.parse(ud, "nhl", AT)["offers"]
    s.update(display_stat="1st Period Shots on Goal")
    ud["players"][0]["team_id"] = "other"
    assert not underdog.parse(ud, "nhl", AT)["offers"]


def test_skater_assist_bonus_counts_with_no_pp_goal_and_no_assumed_zero():
    boxes, extra = details()
    item, = read(boxes, extra)
    assert item["parts"] == [0, 1, 1, 0, 3, 2] and item["value"] == 8
    assert read(boxes, extra, who=4)[0]["value"] == 12
    assert read(boxes, extra, who=6)[0]["value"] == 3.5
    assert not read(boxes, extra, app=UD)
    assert not read(boxes, extra, scope="first_period")
    assert not read(boxes, extra + extra)
    assert not read(boxes, [])
    assert read(boxes, extra, stat="power_play_points")[0]["value"] == 1


@pytest.mark.parametrize("fault", [
    "hits", "blocked_shots", "shots_on_goal", "points", "pp_goals", "goals", "assists", "minutes",
    "unmatched", "future", "changed_box", "bad_pp", "wrong_source", "position", "zero_time", "bool", "fraction",
])
def test_incomplete_skater_parts_never_score(fault):
    boxes, extra = details()
    b, f = boxes[1], extra[1]
    if fault == "unmatched":
        f["player_id"] = "nhl:nhl:999"
    elif fault == "future":
        f["known_at"] = NEXT
    elif fault == "changed_box":
        f["context"]["base"] = "broken"
    elif fault == "bad_pp":
        f["stats"]["full_game:power_play_points"] = 2
    elif fault == "wrong_source":
        b["source"] = "espn"
    elif fault == "position":
        b["context"]["position"] = "G"
    elif fault == "zero_time":
        b["stats"]["minutes"] = 0
    elif fault == "bool":
        b["stats"]["hits"] = True
    elif fault == "fraction":
        b["stats"]["hits"] = 1.1
    else:
        del b["stats"][fault]
    assert not read(boxes, extra)


def test_first_period_counts_goals_not_blocked_or_late_attempts():
    boxes, extra = details()
    def val(pid, app=UD):
        return read(boxes, extra, who=pid, app=app, stat="shots_on_goal", scope="first_period")
    assert val(4)[0]["value"] == 1 and val(3)[0]["value"] == 0
    assert not val(6) and not val(4, PP)
    boxes[0]["stats"]["shots_on_goal"] = 1
    boxes[1]["stats"]["shifts"] = 8
    assert not val(4) and not val(3)


@pytest.mark.parametrize("fault", [
    "wrong_event", "different_team", "different_time", "not_final", "duplicate_shot", "missing_end", "wrong_scorer",
    "duplicate_player", "wrong_header", "team_total", "shot_period", "duplicate_period", "wrong_date", "other_side",
    "broken_total", "shifts",
])
def test_period_proof_rejects_partial_or_wrong_reports(fault):
    game, _, feed, rail, reports = fixture()
    if fault == "wrong_event":
        feed["id"] += 1
    elif fault == "different_team":
        feed["homeTeam"]["id"] = 77
    elif fault == "different_time":
        feed["startTimeUTC"] = NEXT
    elif fault == "not_final":
        feed["gameState"] = "LIVE"
    elif fault == "duplicate_shot":
        feed["plays"].append(feed["plays"][-1])
    elif fault == "missing_end":
        del feed["plays"][4]
    elif fault == "wrong_scorer":
        feed["plays"][1]["details"]["scoringPlayerId"] = 6
    elif fault == "duplicate_player":
        feed["rosterSpots"].append(feed["rosterSpots"][0])
    elif fault == "wrong_header":
        reports["home"][2] = ["Game 0422"]
    elif fault == "team_total":
        rail["shotsByPeriod"][0]["home"] = 0
    elif fault == "shot_period":
        feed["plays"][-1]["periodDescriptor"]["number"] = 1
    elif fault == "duplicate_period":
        rail["shotsByPeriod"].append(rail["shotsByPeriod"][0])
    elif fault == "wrong_date":
        reports["home"][1] = ["Thursday, December 11, 2025"]
    elif fault == "other_side":
        reports["home"] = reports["away"]
    elif fault == "broken_total":
        reports["home"][-1][3] = "12:59"
    else:
        reports["home"][-1][1] = "5"
    with pytest.raises(ValueError):
        period.reconcile(game, feed, rail, reports)


def test_period_transport_and_capped_resume(tmp_path):
    game, boxes, feed, rail, reports = fixture()
    store.append(tmp_path / "nhl" / "history.db", boxes)
    class Client:
        remaining = 7
        def get(self, url):
            self.remaining -= 1
            if "/score/" in url:
                return json.dumps(dict(currentDate=game["gameDate"], games=[game]))
            if "/skater/faceoffwins?" in url:
                return json.dumps(dict(total=0, data=[]))
            if url.endswith("/play-by-play"):
                return json.dumps(feed)
            if url.endswith("/right-rail"):
                return json.dumps(rail)
            assert url in rail["gameReports"].values()
            rows = reports["home" if "TH020412" in url else "away"]
            return "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in rows) + "</table>"
    client = Client()
    result = split_collect.batch("nhl", None, tmp_path, client=client, max_details=1,
                                 clock=lambda:datetime.fromisoformat(ASOF))
    assert result["new_rows"] == 3 and client.remaining == 1
    records = store.history(tmp_path/"nhl"/"splits"/"history.db", "nhl", "nhl:nhl:3", 40, as_of=ASOF)
    assert records[0]["stats"][period.FIELD] == 0
    rail["gameReports"]["toiHome"] = "https://example.invalid/archive"
    client.remaining = 4
    assert not period.collect(game, client) and client.remaining == 2


@pytest.mark.parametrize("bad", [None, "no_proof", "reused_totals", "bad_role", "void_with_shots", "wrong_stat"])
def test_handoff_accepts_only_verified_period_facts(tmp_path, bad):
    path = tmp_path / "source.db"
    _, facts = details()
    if bad == "no_proof":
        facts[0]["context"].pop("first_period")
    elif bad == "reused_totals":
        facts[0]["context"]["first_period"][1] = 0
    elif bad == "bad_role":
        facts[0]["context"]["first_period"][-1] = "G"
    elif bad == "void_with_shots":
        facts[-1]["stats"][period.FIELD] = 0
    elif bad == "wrong_stat":
        facts[0]["stats"]["first_period:hits"] = 3
    store.append(path, facts)
    with store.open_store(path) as db:
        body = handoff.pack("nhl", db.execute("SELECT * FROM observations").fetchall())
    if bad:
        with pytest.raises(ValueError):
            handoff.decode(body)
        return
    assert handoff.decode(body)["version"] == 2
    inbox, destination = tmp_path / "inbox", tmp_path / "processed"
    handoff.flush(body, inbox)
    assert not handoff.drain(inbox, destination)["errors"]
    target = destination/"nhl"/"splits"/"history.db"
    assert not store.history(target, "nhl", "nhl:nhl:4", as_of=NEXT)
    assert store.history(target, "nhl", "nhl:nhl:4")[0]["stats"][period.FIELD] == 1


def test_values_use_identical_split_and_echo_only_the_exact_nhl_question(tmp_path, monkeypatch):
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "new_sports" / "nhl"
    boxes, extra = details()
    store.append(path/"history.db", boxes)
    store.append(path/"splits"/"history.db", extra)
    rv.reset()
    def ask(pid, stat, scope, app):
        return [app, EID, "nhl:nhl:"+str(pid), stat, scope, START]
    items = [ask(i, "shots_on_goal", "first_period", UD) for i in (4, 3, 6)]
    items += [ask(3, stat, "full_game", PP) for stat in (market.STAT, "power_play_points")]
    items += [ask(3, market.STAT, "full_game", UD), ask(3, "shots_on_goal", "first_period", PP),
              ask(3, "shots_on_goal", "q1", UD), ask(3, market.STAT, "full_game", PP)[:-1]+[NEXT]]
    now = datetime.fromisoformat(ASOF).timestamp()
    monkeypatch.setattr(rv.time, "time", lambda: now + 4)
    status, out = rv.values(SimpleNamespace(query=dict(sport="nhl", items=json.dumps(items))))
    assert status == 200
    got = out["values"]
    assert [(r["status"], r.get("value")) for r in got[:5]] == [
        ("final",1), ("final",0), ("void",None), ("final",8), ("final",1)]
    for r, question in zip(got[:5], items):
        assert r["source"] == question and r["at"] == ASOF
    assert got[5:] == [rv.OPEN] * 4
    rv.reset()
    assert rv.answers("nhl", items[:2], root=path.parent, now=now-1) == [rv.OPEN] * 2
    rv.reset()


def test_member_reconciles_current_source_role_before_parts(tmp_path, monkeypatch):
    game, boxes, _, _, _ = fixture()
    for n in range(3):
        start = (datetime.fromisoformat(START)-timedelta(days=n)).isoformat()
        game.update(id=GAME-n, startTimeUTC=start)
        for b in boxes:
            b.update(event_id=f"nhl:nhl:{GAME-n}", start=start)
        store.append(tmp_path/"history.db", boxes)
        store.append(tmp_path/"splits"/"history.db", splits.hockey(game, boxes, AT))
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id="nhl:nhl:3", name="Example", team_id=1, observed_at=AT, role="D")
    monkeypatch.setattr(member_research.discover, "load", lambda *args:([event], [player]))
    offer = dict(sport="nhl", platform=PP, event_id="nhl:prizepicks:8", player_id="nhl:prizepicks:3",
                 start=NEXT, player="Example", team="AAA", opponent="BBB", teams=["AAA","BBB"],
                 stat=market.STAT, scope="full_game", line=7.5, role="D", variant="standard", label=market.TITLE)
    row = dict(row_id="example", offer=offer)
    for changed in [dict(role="F"), dict(label="Fantasy Score"), dict(platform=UD), dict(scope="first_period")]:
        other = dict(row, offer=dict(offer, **changed))
        assert member_research.attach(tmp_path, "nhl", [other], ASOF, 50000, 2) == 0
    assert member_research.attach(tmp_path, "nhl", [row], ASOF, 50000, 2) == 1
    assert market.checked(row) == [[0,1,1,0,3,2]] * 3
    assert row["research_log"]["point"]["projection"] == 8
    assert "forecast" not in row and "policy" not in row

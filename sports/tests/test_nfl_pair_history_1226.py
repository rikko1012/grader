"""Only exact, non-price identities and final appearances supply NFL pair histories."""
from copy import deepcopy
import json
import sqlite3
import time

import pytest

from history_point import paired, paired_games as cards
from sports import listed, listed_research as research, listed_stats, paired_games as worker
from sports.games import store

NOW = 1_798_272_089
START = NOW + 10_800


def pair(label="Punts", role="P", scope="full_game"):
    label += " (Combo)"
    stat = listed.stat_key("nfl", label, label, True, True)
    return ["303", START, "111", "801", "One Punter + Two Punter", "IND/CIN", "CIN @ IND",
            role, stat, label, scope, 7.5, True, True, 1]


def single(i):
    return [str(301 + i), START, "111", str(201 + i), ("One Punter", "Two Punter")[i],
            ("IND", "CIN")[i], ("CIN", "IND")[i], "P", "punts", "Punts", "full_game", 3.5, True, True, 0]


def appearance(db, i, event, punts):
    who, a, b = ("One Punter", "a", "b") if not i else ("Two Punter", "b", "a")
    start = NOW - (2 if event == "701" else 1) * 86400
    db.execute("""INSERT OR IGNORE INTO sports_game_games
        (league,event_id,start,ended_at,fetched_at,home_id,away_id,home_abbr,away_abbr,
         completed,state,season_type,box_source)
        VALUES ('nfl',?,?,?,?,'a','b','IND','CIN',1,'post',2,'full')""",
        (event, listed.iso(start), listed.iso(start + 9000), listed.iso(start + 9500)))
    db.execute("""INSERT INTO sports_game_players
        (league,event_id,athlete_id,team_id,opp_id,player,player_key,played,stats)
        VALUES ('nfl',?,?,?,?,?,?,1,?)""",
        (event, str(91 + i), a, b, who, who.lower(), json.dumps({"punting.punts": punts, "punting.touchbacks": i})))


@pytest.fixture()
def feed(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    with sqlite3.connect(tmp_path / "games.db") as db:
        db.row_factory = sqlite3.Row
        db.executescript(store.SCHEMA.format(ID="INTEGER PRIMARY KEY", REAL="REAL"))
        for i in range(2):
            appearance(db, i, "701", i + 3)
            appearance(db, i, str(702 + i), i + 6)
        rows = [single(0), single(1), pair(), pair("Punt Touchbacks")]
        rows[-1][0] = "304"
        info = {research.binding("nfl", rows[i]): [str(91 + i), [["2026-12-09", "CIN", i + 2]], None]
                for i in range(2)}
        yield db, rows, info
    db.close()


def evidence(db, rows, series, people=()):
    extra = worker.extension(db, rows, series, NOW, time.monotonic() + 3, research.team, "nfl", {}, people)
    doc = dict(v=1, league="nfl", at=NOW, series=series)
    if extra:
        doc.update(json.loads(b'{"v":1' + extra))
    return doc


def render(rows, proof, people=(), index=None, at=NOW, event=None):
    game = dict(id="nfl:espn:999", id_kind="canonical", status="scheduled", start_utc=listed.iso(START),
                lock_utc=listed.iso(START))
    game.update(event or {})
    entry = dict(v=1, league="nfl", book="prizepicks", at=NOW, rows=rows, nfl_punters=people)
    return cards.cards(rows, proof, index or {}, {(START, ("CIN", "IND")): game}, at, str,
                       listed.timestamp, "nfl", entry)


def test_same_game_only_and_independent_price(feed):
    db, rows, series = feed
    before = deepcopy((rows, series))
    proof = evidence(*feed)
    assert (rows, series) == before
    assert len(render(rows, proof)) == 2
    pulls = render(rows, proof)[paired.signature("nfl", rows[2])][1]
    assert [p["games"][0]["value"] for p in pulls["players"]] == [6, 7]
    # The newest appearances share a date, but not an event.
    assert len(pulls["common"]) == 1 and pulls["common"][0]["parts"] == [3, 4]
    assert pulls["under"] == 1 and pulls["over"] == 0
    rows[2][11] = 7
    moved = render(rows, proof)[paired.signature("nfl", rows[2])][1]
    assert moved["equal"] == 1 and moved["line"] == 7
    assert "projection" not in moved and "grade" not in moved
    assert not paired.parse("nfl", rows[-1], NOW)


@pytest.mark.parametrize("case", ["missing", "role", "alias", "club", "opponent", "native", "combo_id",
                                   "previous", "player", "event", "late", "expired", "stamp", "malformed",
                                   "identity", "after", "period", "side", "name", "scope", "unknown"])
def test_fail_closed(feed, case):
    db, rows, series = feed
    proof = evidence(*feed)
    if case == "missing":
        rows.pop(0)
    elif case == "role":
        rows[0][7] = "K"
    elif case == "alias":
        rows.append(["500", START, "111", "515", *rows[0][4:]])
    elif case in ("club", "opponent", "native", "combo_id", "player"):
        i, v = {"club": (5, "CLE"), "opponent": (6, "CLE"), "native": (3, "555"),
                "combo_id": (3, "801"), "player": (4, "Only Punter")}[case]
        rows[0][i] = v
    elif case == "previous":
        series[research.binding("nfl", rows[1])][2] = {"previous_clubs_only": True}
    elif case == "event":
        assert not render(rows, proof, event={"id_kind": "provider"})
        return
    elif case == "late":
        assert not render(rows, proof, event={"lock_utc": listed.iso(START + 1)})
        return
    elif case == "expired":
        assert not render(rows, proof, at=NOW + paired.TTL)
        return
    elif case == "after":
        assert not render(rows, proof, at=NOW - 1)
        return
    elif case == "identity":
        assert not render(rows, proof, index={1: dict(e="nfl:espn:999", pid="nfl:player:espn:91",
                                                      name="One Punter", team="CLE")})
        return
    elif case in ("period", "side", "name", "scope", "unknown"):
        i, value = {"period": (10, "first_half"), "side": (12, None), "name": (4, "One Punter + Other"),
                    "scope": (6, "Cross-game combo"), "unknown": (9, "First FG Distance (Combo)")}[case]
        for row in rows[2:]:
            row[i] = value
    else:
        for item in proof["pair_games"].values():
            if case == "stamp":
                item[1][0][0][-1] += 1
            else:
                item[2][0][1] = "92"
    assert not render(rows, proof)


@pytest.mark.parametrize("bad", ["dnp", "partial", "preseason", "club", "missing", "late", "never_ended"])
def test_no_unverified_appearances(feed, bad):
    db, rows, series = feed
    if bad in ("dnp", "club", "missing"):
        field, value = {"dnp": ("played", 0), "club": ("team_id", "b"), "missing": ("stats", "{}")}[bad]
        db.execute(f"UPDATE sports_game_players SET {field}=? WHERE athlete_id='91'", (value,))
    else:
        field, value = {"partial": ("box_source", "partial"), "preseason": ("season_type", 1),
                        "late": ("fetched_at", listed.iso(NOW + 1)), "never_ended": ("ended_at", None)}[bad]
        db.execute(f"UPDATE sports_game_games SET {field}=?", (value,))
    assert not render(rows, evidence(*feed))


def test_no_side_player_reference_has_no_quote(feed):
    db, rows, series = feed
    player = rows.pop(0)
    series.pop(research.binding("nfl", player))
    blank = [player[1:7]]
    proof = evidence(db, rows, series, blank)
    assert len(render(rows, proof, blank)) == 2
    assert not render(rows, proof, [])
    assert not any(r[3] == player[3] for r in rows)
    db.execute("UPDATE sports_game_players SET athlete_id='777' WHERE athlete_id='91' AND event_id='701'")
    assert not render(rows, evidence(db, rows, series, blank), blank)


def test_suspended_punt_never_becomes_an_offer(feed):
    _, rows, _ = feed
    ob = listed.Observer("prizepicks")
    identity = dict(league="91", new_player="201", game="111", duration="11")
    a = dict(league_ppid="NFL", status="pre_game", game_id="NFL_game_strict", start_time=listed.iso(START),
             projection_type="Single Stat", is_live=False, in_game=False, is_promo=False,
             stat_type="Punts", stat_display_name="Punts", event_type="team", odds_type="demon")
    ob.accept("data", dict(id="309", attributes=a, relationships={
        k: dict(data=dict(type=k, id=v)) for k, v in identity.items()}))
    game = dict(status="scheduled", is_live=False, start_time=a["start_time"], external_game_id=a["game_id"],
                metadata=dict(status="scheduled", league_name="NFL", game_id=a["game_id"],
                              game_info=dict(teams=dict(home=dict(abbreviation="IND"), away=dict(abbreviation="CIN")))))
    for k, attrs in dict(league=dict(name="NFL"), duration=dict(name="Full"), game=game,
                         new_player=dict(name="One Punter", league="NFL", team="IND", combo=False, position="P")).items():
        ob.accept("included", dict(type=k, id=identity[k], attributes=attrs))
    assert not ob.buffer and not ob.ladder_buffer and not any(result for _, result in ob.records(NOW))
    assert ob.punters(NOW) == [tuple(rows[0][1:7])]
    assert not ob.punters(START)
    ob.nfl_clocks[("game", "111")] = "other"
    assert not ob.punters(NOW)


def kicker(ot=False):
    stats = dict(field_goals=2 + int(ot), fg_att=2 + int(ot), extra_points=0, xp_att=0, kicking_points=6 + 3*int(ot))
    plays = [dict(period=q, type="Field Goal Good", yards=v,
                  athletes=json.dumps([dict(id="1", role=role) for role in ("kicker", "scorer")]))
             for q, v in [(1, 45), (4, 21), *([(5, 42)] if ot else [])]]
    out = {}
    listed_stats.football_scores(plays, {"1": stats}, out, parts=True)
    facts = {listed_stats.NFL_FIELDS[k]: v for k, v in stats.items()}
    facts["kicking.longFieldGoalMade"] = 45
    return facts, out["1"]["full_game"]["_fg"]


def test_makes_verified_by_role_box_count_and_distance():
    facts, ledger = kicker()
    expected = dict(field_goals=2, kicking_points=6, fg_long=45, fg_short=21, fg_yards=66, first_half=1, second_half=1)
    assert {k: worker._nfl(facts, k, ledger) for k in expected} == expected
    facts["kicking.longFieldGoalMade"] = 44
    assert worker._nfl(facts, "fg_yards", ledger) is None
    assert worker._nfl(facts, "fg_short", ledger) is None
    facts, ledger = kicker(True)
    assert worker._nfl(facts, "second_half", ledger) is None
    assert worker._nfl(facts, "first_half", ledger) == 1
    assert worker._nfl(facts, "fg_yards", ledger) == 108
    facts.update({"kicking.fieldGoalsMade": 0, "kicking.totalKickingPoints": 0})
    for key in ("fg_long", "fg_short", "fg_yards"):
        assert worker._nfl(facts, key, ledger) is None


@pytest.mark.parametrize("label", ["First FG Distance", "Last FG Distance", "Anytime TDs", "FG Attempts"])
def test_no_new_projection_or_event_order_rule(label):
    assert cards.parse("nfl", pair(label, "K"), NOW) is None


@pytest.mark.parametrize("scope", ["first_half", "second_half"])
def test_halves_have_distinct_non_projected_identities(scope):
    r = pair("FG Made", "K", scope)
    assert cards.parse("nfl", r, NOW)[0] == "field_goals"
    assert paired.parse("nfl", r, NOW) is None
    assert cards.key(r, "nfl") != cards.key(pair("FG Made", "K"), "nfl")

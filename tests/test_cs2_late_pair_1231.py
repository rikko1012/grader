"""Only a later, independent HLTV scoreboard can corroborate a delayed HS pair."""
from datetime import datetime, timezone
import json
import re
import sys
from types import SimpleNamespace

import pytest

import cs2_late_scores as late
import hltv
import research_cs2 as R
import research_focus as F
from tests.test_cs2_verified_scoreboards_1226 import MID, DAY, cur, games  # noqa: F401


NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
START = DAY + "T18:00:00Z"
CARD = dict(prop="hs", scope="12", opponent="Bravo")


def receipt(cur, monkeypatch, source="cito", book="underdog", k=15, hs=9):
    """Run the ten-player settlement check. Persist the shape from picklog._settle_hltv + _timed."""
    cur.db.execute("UPDATE feed_map_hs SET source=?", (source,))
    cur.db.execute("UPDATE feed_map_hs SET k=?,hs=? WHERE playerid=1", (k, hs))
    cur.db.execute("UPDATE player_stats SET k=? WHERE playerid=1 AND mapid=4", (k,))
    rows = games()
    rows[1]["kills"] = k
    monkeypatch.setattr(hltv, "_series_rows", lambda *_: rows)
    total = dict(found=True, maps=["de_cache", "de_dust2"], kills=15 + k, headshots=None)
    proof = {}
    assert late.pair(cur, [1], MID, total, proof) == 7 + hs
    assert proof == dict(headshot_sources=["hltv", source], per_map=[[15, 7], [k, hs]])
    ud = book == "underdog"
    schedule = dict(original=START, start_lo=START, start_hi=START,
                    source=f"HLTV schedule time of match {MID}", relisted=[],
                    decision="grade" if ud else "unchanged", rule_verified=ud)
    return dict(CARD, id=50, player="Ace", player_id=1, team="Alpha", match_slug=f"hltv-{MID}",
                match_start=START, logged_at=DAY + "T17:30:00Z", book=book, line_type="standard",
                actual=7 + hs, test=2, on_board=1, status="settled", line=15.5, **{"lambda": 15.9},
                actual_maps=json.dumps(total["maps"]),
                result=json.dumps(dict(schedule=schedule, hltv_match=MID, **proof)))


@pytest.fixture
def official(cur, monkeypatch):
    """Run the real primary query with SQLite parameters and a frozen date."""
    cur.db.executescript("""
        ALTER TABLE map_player_stats ADD COLUMN a;
        CREATE TABLE players(playerid,name);
        INSERT INTO players VALUES(1,'Ace'),(2,'Bee'),(3,'Cee'),(4,'Dee'),(5,'Eve');
        CREATE TABLE teams(teamid,name);
        INSERT INTO teams VALUES(5,'Alpha'),(6,'Bravo');
        CREATE TABLE scrape_queue(matchid,status);
        INSERT INTO scrape_queue VALUES(2401263,'done');
        INSERT INTO matches VALUES(2401263,0,0,5,2),(2401263,0,0,6,0);
    """)
    sql = re.sub(r"%\((\w+)\)s", r":\1", R._OPP_SQL).replace("current_date", ":today")

    def load(opponent, since):
        assert opponent == "Bravo"
        return 6, cur.db.execute(sql, dict(tid=6, since=since, today=NOW.date().isoformat(), lim=4000)).fetchall()

    monkeypatch.setattr(R, "OPP_LOADER", load)
    monkeypatch.setattr(R.cache, "fetch", lambda key, read, ttl: read())
    monkeypatch.setattr(R, "_same_team", lambda a, b: a == b)
    return lambda: R.opponent_rows("Bravo", today=NOW.date())


def publish(cur, k=15, hs=9):
    # Independent primary data. Never copy the fallback table into map_headshots.
    cur.db.execute("""INSERT INTO map_headshots SELECT matchid,247019,playerid,k,9
                      FROM player_stats WHERE mapid=4 AND playerid<>1""")
    cur.db.execute("INSERT INTO map_headshots VALUES(2401263,247019,1,?,?)", (k, hs))


@pytest.mark.parametrize("source,book,k,hs", [
    ("cito", "underdog", 15, 9), ("cs2observer", "prizepicks", 15, 9),
    ("cs2observer", "underdog", 8, 0),
])
def test_public_line_only_after_both_official_maps_agree(cur, official, monkeypatch, source, book, k, hs):
    p = receipt(cur, monkeypatch, source, book, k, hs)
    assert not F._verified(R, CARD, official(), [p], NOW)
    publish(cur, k, hs)
    doc = official()
    assert len(doc["series"]) == 5
    # Control: the exact same on-time offer already joins as an ordinary native pair.
    native = dict(p, result=json.dumps(dict(schedule=json.loads(p["result"])["schedule"])))
    assert F._verified(R, CARD, doc, [native], NOW)
    monkeypatch.setattr(R, "opponent_rows", lambda _: doc)
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(F, "_picks", lambda *a, **kw: [p])
    monkeypatch.setattr(F, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda tz: NOW)}))
    monkeypatch.setitem(sys.modules, "cs2_roles", SimpleNamespace(card_role=lambda *a, **kw: {}))
    answer = F._public(F._peer_doc(None, None, CARD), "cs2", "similar", {})
    row, = [r for r in answer["data"]["rows"] if r["player"] == "Ace"]
    assert row["value"] == 7 + hs
    assert not {"id", "player_id", "per_map", "headshot_sources", "schedule", "hltv_match"}.intersection(row)
    assert (row["line"], row["projection"], row["book"], row["at"]) == (15.5, 15.9, book, p["logged_at"])


@pytest.mark.parametrize("name", ["tbd", "default", "unknown", "forfeit"])
def test_matching_placeholders_are_not_map_identity(cur, official, monkeypatch, name):
    p = receipt(cur, monkeypatch)
    publish(cur)
    doc = official()
    assert F._verified(R, CARD, doc, [p], NOW)
    for row in doc["series"]:
        row["maps"][1][1] = name
    p["actual_maps"] = json.dumps(["de_cache", "de_" + name])
    assert not F._verified(R, CARD, doc, [p], NOW)


def test_zero_placeholder_is_not_official_corroboration(cur, official, monkeypatch):
    p = receipt(cur, monkeypatch, hs=0)
    publish(cur, hs=0)
    assert not F._verified(R, CARD, official(), [p], NOW)


def test_same_total_is_insufficient_and_older_guards_still_apply(cur, official, monkeypatch):
    p = receipt(cur, monkeypatch)
    publish(cur)
    doc = official()
    detail = json.loads(p["result"])
    for change in (
        dict(hltv_match=MID + 1), dict(per_map=[[15, 8], [15, 8]]), dict(per_map=[[15, 9], [15, 7]]),
        dict(per_map=[[14, 7], [16, 9]]), dict(per_map=[[15, 7]]), dict(per_map=[[15, 7], [15, 9.0]]),
        dict(headshot_sources=["hltv", "unverified"]), dict(headshot_sources=["cito"]),
        dict(rule_pending=True), dict(forfeited_maps=[2]), dict(identity="date window"),
        dict(schedule=dict(detail["schedule"], original=DAY + "T17:59:59Z")),
        dict(schedule=dict(detail["schedule"], source="HLTV schedule time of match 1")),
    ):
        assert not F._verified(R, CARD, doc, [dict(p, result=json.dumps(dict(detail, **change)))], NOW), change
    for change in (
        dict(player_id=2), dict(player="Bee"), dict(match_slug="hltv-1"), dict(team="Bravo"),
        dict(opponent="Alpha"), dict(logged_at=DAY + "T17:30:01Z"), dict(test=1), dict(on_board=0),
        dict(actual_maps=json.dumps(["de_dust2", "de_cache"])), dict(status="open"), dict(actual=15),
    ):
        assert not F._verified(R, CARD, doc, [dict(p, **change)], NOW), change
    cur.db.execute("UPDATE matches SET score=12 WHERE mapid=4 AND teamid=6")
    assert not F._verified(R, CARD, official(), [p], NOW)

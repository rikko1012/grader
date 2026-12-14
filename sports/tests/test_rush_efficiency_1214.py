"""Only point-error research. No player on the production board receives this value."""
from contextlib import closing
import sqlite3

import pytest

from sports.model import rush_efficiency as eff, rvs2


LOCK = "2026-12-20T18:00:00Z"
NOW = "2026-12-18T12:00:00Z"
EVENT = dict(start_utc=LOCK, team="A", opp="B", player_id="p")


def boxes(*, offense=100, against=120, future=250, pos="RB"):
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE games(game_id,league,status,start_utc,season);
            CREATE TABLE nfl_tg(game_id,team,opp,home,plays,carries,pass_att,targets,rush_plays);
            CREATE TABLE nfl_pg(game_id,team,player_id,espn_id,name,position,carries,targets,
                                rec,rec_yds,pass_att,pass_yds,offense_snaps,rush_yds);
        """)
        for i, (team, opp, yds, date) in enumerate((
            ("A","D",offense,1), ("A","C",offense,10), ("C","B",against,10), ("E","F",80,1),
            ("G","C",80,2), ("K","G",80,3), ("A","D",future,18), ("H","U",future,19)
        )):
            when = f"2026-12-{date:02d}T11:00:00Z"
            con.execute("INSERT INTO games VALUES(?, 'nfl','final',?,2026)", (i, when))
            con.execute("INSERT INTO nfl_tg VALUES(?,?,?,1,60,20,40,39,20)", (i,team,opp))
            con.execute("INSERT INTO nfl_pg VALUES(?,?,?,'id','player',?,20,0,0,0,20,0,60,?)",
                        (i, team, "p" if team == "A" else team, pos, yds))
        bx = rvs2.Boxes(con)
        eff.attach(bx, con, "2026-10-10")
        return bx


def test_efficiency_and_volume_are_separate():
    carry = dict(ok=True, flags=[], mean=15, components={"x": 1}, box_known_at="2026-12-15T18:00:00Z")
    pred = lambda b, ev=EVENT, base=carry: eff.with_yards(b, ev, NOW, base)
    ref = pred(boxes())
    assert ref["point_only"] and ref["mean"] > 15*4 and "pmf" not in ref
    assert pred(boxes(offense=85))["mean"] < ref["mean"]
    assert pred(boxes(against=40))["mean"] < ref["mean"]
    assert pred(boxes(), base=dict(carry, mean=7.5))["mean"] == pytest.approx(ref["mean"]/2)
    assert pred(boxes(future=-200)) == ref
    assert pred(boxes(offense=None))["reason"] == "insufficient_rushing_exposure"
    assert pred(boxes(pos="QB"))["components"]["role"] == "qb"
    assert pred(boxes(pos="TE"))["reason"] == "unverified_rushing_role"
    assert pred(boxes(), ev=dict(EVENT, team="new"))["reason"] == "insufficient_rushing_exposure"
    assert pred(boxes(), base={"ok": False, "reason": "target_ruled_out"})["reason"] == "target_ruled_out"
    assert "rush_yds" in rvs2.Recorder.MARKETS
    assert "rush_yds" not in rvs2.load()["params"]["level"]

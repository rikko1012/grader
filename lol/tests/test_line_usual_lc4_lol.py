"""lc-4 (owner 2026-11-29 round 4) for LoL (lol/center/line_usual_store.py): items 1 (available side on one-sided standard
lines), 3 (did-not-play / ineligible series kept out of the usual line and the closing comparison, originals kept) and 7
(actual coverage: DISTINCT eligible prior series). Every name / number is a TEST FIXTURE."""
import json
import sqlite3
from datetime import timedelta

import pytest

from lol.center import line_usual_store as L
from lol.tests.test_line_usual_lol import NOW, db, event, iso, link, series, world  # noqa: F401
from lol.tests.test_line_usual_lu2_lol import KEY, SID, close, graded, side_rows, start_of

PP_OVER_ONLY = {"higher": {"offered": True}, "lower": {"offered": False}}
UD_OVER_ONLY = {"higher": {"status": "active"}}


def set_sides(db, key, sides):
    db.execute("UPDATE market_events SET sides = ? WHERE market_key = ?", (json.dumps(sides), key))
    db.commit()


def settle(db, unit, sid, status, pid="lol:player:7", version=1):
    db.execute("INSERT INTO lol_settlements (unit_key, version, settled_at, platform, sid, pid, stat, scope, line, status) "
               "VALUES (?, ?, ?, 'prizepicks', ?, ?, 'kills', 'maps_1_2_3', 20.5, ?)", (unit, version, iso(NOW), sid, pid, status))
    db.commit()


# ------------------------------------------------------------------------------------------------ item 1

def test_offered_sides_reads_the_feeds_own_fields():
    assert L.offered_sides("prizepicks", PP_OVER_ONLY) == "over"
    assert L.offered_sides("prizepicks", json.dumps({"higher": {"offered": True}, "lower": {"offered": True}})) == "over,under"
    assert L.offered_sides("underdog", UD_OVER_ONLY) == "over"
    assert L.offered_sides("underdog", {"lower": {"status": "active"}}) == "under"
    assert L.offered_sides("prizepicks", "{}") is None and L.offered_sides("prizepicks", "not json") is None


def test_one_sided_standard_closings_are_kept_with_their_side(db, tmp_path):
    world(db)
    set_sides(db, "pp:7|Kills|standard|g1", PP_OVER_ONLY)       # a More-only standard line of a past series
    st = L.cycle(db, path=tmp_path / "lu.db")
    con = sqlite3.connect(tmp_path / "lu.db")
    got = {r for r in con.execute("SELECT sides FROM closings WHERE market_key = 'pp:7|Kills|standard|g1'")}
    cats = {r for r in con.execute("SELECT c.market_key, s.category FROM closing_sides s JOIN closings c ON c.id = s.closing_id")}
    con.close()
    assert got == {("over",)}                                    # kept, with its side
    assert ("pp:7|Kills|standard|g1", "one_sided_over") in cats
    # lc-6 (owner 2026-11-30): a one-sided closing never counts toward a two-sided line's usual line (2 series left: no block)
    assert "prizepicks|pp:7|Kills|standard|g9" not in L.LAST["blocks"]
    assert st["coverage"]["side_excluded"]["other_side_category"] == 1 and st["coverage"]["fewer_than_3_events"] == 1


def test_a_shown_side_the_line_does_not_offer_is_never_the_original_side(db, tmp_path):
    world(db)
    for k in (KEY,) + tuple(f"pp:7|Kills|standard|g{i}" for i in (1, 2, 3)):   # lc-6: one category throughout (Over only)
        set_sides(db, k, PP_OVER_ONLY)
    db.execute("UPDATE lol_forecasts SET p_over = 0.4, p_under = 0.6, model_version = 'lpf-test' WHERE market_key = ?", (KEY,))
    db.commit()
    p = tmp_path / "lu.db"
    L.cycle(db, path=p)
    r = side_rows(p)[-1]
    assert (r["side"], r["offered_sides"]) == (None, "over") and r["forecast_id"] is not None
    assert L.LAST["blocks"][f"prizepicks|{KEY}"]["forecast_id"] is not None      # the member block is unchanged


def test_a_pre_lc4_null_sides_row_is_not_rewritten(db, tmp_path):
    world(db)
    p = tmp_path / "lu.db"
    L.cycle(db, path=p)
    ul = L.connect(p)
    with ul:                                                # rows written before lc-4: no sides recorded
        ul.execute("UPDATE closings SET sides = NULL")
    eid = event(db, "prizepicks", KEY, 24.5, NOW - timedelta(minutes=5))      # same line, now listed More-only
    db.execute("UPDATE market_events SET sides = ? WHERE id = ?", (json.dumps(PP_OVER_ONLY), eid))
    db.commit()
    assert L.collect(db, ul)[0] == 0                        # NULL -> value: no rewrite burst
    eid = event(db, "prizepicks", KEY, 24.5, NOW - timedelta(minutes=4))      # two-sided again: the stored row is NULL
    db.execute("UPDATE market_events SET sides = ? WHERE id = ?", (json.dumps({"higher": {"offered": True},
                                                                              "lower": {"offered": True}}), eid))
    db.commit()
    assert L.collect(db, ul)[0] == 0
    with ul:
        ul.execute("UPDATE closings SET sides = 'over,under' WHERE market_key = ?", (KEY,))
    eid = event(db, "prizepicks", KEY, 24.5, NOW - timedelta(minutes=3))
    db.execute("UPDATE market_events SET sides = ? WHERE id = ?", (json.dumps(PP_OVER_ONLY), eid))
    db.commit()
    assert L.collect(db, ul)[0] == 1                        # a recorded side change on the same line is a new row
    ul.close()


# ------------------------------------------------------------------------------------------------ item 3

def test_a_did_not_play_prior_series_never_counts_toward_the_usual(db, tmp_path):
    world(db)
    settle(db, "prizepicks|pp:7|Kills|standard|g1|20.5", "lol:series:000001", "dnp")
    st = L.cycle(db, path=tmp_path / "lu.db")
    assert st["with_usual"] == 0 and st["coverage"]["ineligible_events"] == {"player_did_not_play": 1}
    # one played unit of that player in that series = not a did-not-play
    settle(db, "underdog|ud:7|kills|g1|20.5", "lol:series:000001", "graded")
    assert L.cycle(db, path=tmp_path / "lu.db")["with_usual"] == 1


@pytest.mark.parametrize("status,unit,why", [("scheduled", None, "not_completed"), ("complete", "dnp", "player_did_not_play"),
                                             ("complete", "void", "void_settlement"), ("complete", "link_mismatch", "link_mismatch"),
                                             ("complete", "graded", None)])
def test_closing_comparison_excludes_ineligible_lines_and_keeps_the_original(db, tmp_path, status, unit, why):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    db.execute("UPDATE c_series SET status = ? WHERE sid = ?", (status, SID))
    if unit:
        settle(db, f"prizepicks|{KEY}|24.5", SID, unit)
    db.commit()
    res = []
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)), results_out=res)
    (r,) = res
    assert (r["status"], r["closing"], r["movement"], r["excluded"]) == ("available", 25.5, 1.0, why)
    assert out["available"] == 1 and out["counted"] == (1 if why is None else 0) and out["excluded"] == (0 if why is None else 1)
    assert out["toward_side"]["n"] == (1 if why is None else 0)
    assert L.compare_write(ul, res, iso(st + timedelta(hours=1))) == 1
    assert ul.execute("SELECT status, excluded, closing FROM closing_compare").fetchall() == [("available", why, 25.5)]
    ul.close()


def test_an_original_side_the_line_did_not_offer_is_excluded(db, tmp_path):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    res = []
    L.closing_compare(db, ul, iso(st + timedelta(hours=1)), results_out=res)
    r = dict(res[0], offered_sides="over")                # the original side is "under"
    assert L.exclusion(r, None) == "side_not_offered" and L.exclusion(res[0], None) is None
    ul.close()


# ------------------------------------------------------------------------------------------------ item 7

def test_relisted_markets_and_revisions_of_one_series_count_once(db, tmp_path):
    world(db)
    # series 1 and 2 relisted under 3 more markets each, every one with 2 revisions: still 3 distinct prior series
    for i in (1, 2):
        s = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = ?", (f"lol:series:00000{i}",)).fetchone()[0]
        from datetime import datetime
        start = datetime.fromisoformat(s.replace("Z", "+00:00"))
        for m in range(3):
            key = f"pp:7|Kills|standard|g{i}-relist{m}"
            link(db, "prizepicks", key, f"lol:series:00000{i}")
            event(db, "prizepicks", key, 30.5, start - timedelta(hours=3))
            event(db, "prizepicks", key, 20.5, start - timedelta(hours=2))
    db.commit()
    st = L.cycle(db, path=tmp_path / "lu.db")
    a = st["coverage"]["actual"]["prizepicks"]
    assert a["prior_events"] == {"0": 0, "1": 0, "2": 0, "3+": 1} and a["keys"] == 1 and a["lines"] == 1
    assert a["qualifying_lines"] == 1 and a["moved_lines"] == 1 and a["players_with_line"] == 1
    assert L.LAST["blocks"][f"prizepicks|{KEY}"]["n"] == 3


def test_two_prior_series_stay_below_the_minimum_however_many_rows(db, tmp_path):
    world(db)
    db.execute("UPDATE c_series SET nullified = 1 WHERE sid = 'lol:series:000003'")
    for i in (1, 2):                                       # many more rows on the two remaining series
        s = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = ?", (f"lol:series:00000{i}",)).fetchone()[0]
        from datetime import datetime
        start = datetime.fromisoformat(s.replace("Z", "+00:00"))
        for h in range(2, 8):
            event(db, "prizepicks", f"pp:7|Kills|standard|g{i}", 18.5 + h, start - timedelta(hours=h))
    db.commit()
    st = L.cycle(db, path=tmp_path / "lu.db")
    a = st["coverage"]["actual"]["prizepicks"]
    assert st["coverage"]["fewer_than_3_events"] == 1 and st["with_usual"] == 0
    assert a["prior_events"] == {"0": 0, "1": 0, "2": 1, "3+": 0} and a["qualifying_lines"] == 0
    s = L.summary(tmp_path / "lu.db")
    assert s["coverage"]["actual"]["prizepicks"]["prior_events"]["2"] == 1 and "DISTINCT" in s["coverage"]["actual_rule"]

"""lu-1 for LoL (lol/center/line_usual_store.py): closings from the market_events archive, the usual line per canonical player x
stat x scope x platform (standard lines only, current series excluded, relinks counted once), reasons from the saved pre-start
forecast records only, the side store, and the board.json rows. Every name and number is a TEST FIXTURE (off-season: no live lines).
Nothing here writes lol.db: forecasts and their state_sha stay byte-identical."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from lol import line_usual as lu
from lol.center import line_usual_store as L, store


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "lol.db"))
    monkeypatch.delenv("SCOUT_LINE_USUAL", raising=False)
    con = store.connect()
    L.LAST.update(blocks={}, at=None)
    yield con
    con.close()


EV = [0]


def event(con, platform, key, line, seen, odds="standard", event="open", scope="maps_1_2_3", stat="kills", promo=None):
    EV[0] += 1
    data = {"market_key": key, "line": line, "odds_type": odds, "extra": {"is_promo": promo}}
    cur = con.execute("INSERT INTO market_events (sport, platform, market_key, event, observed_at, stat, scope, market_type, odds_type, "
                      "line, sides, status, data) VALUES ('lol', ?, ?, ?, ?, ?, ?, 'single', ?, ?, '{}', 'pre_game', ?)",
                      (platform, key, event, iso(seen), stat, scope, odds, line, json.dumps(data)))
    return cur.lastrowid


def series(con, sid, start, bo):
    con.execute("INSERT INTO c_series (sid, best_of, team1, team2, scheduled_utc, status) VALUES (?, ?, 'lol:team:1', 'lol:team:2', ?, ?)",
                (sid, bo, iso(start), "complete" if start < NOW else "scheduled"))


def link(con, platform, key, sid, pid="lol:player:7", tid="lol:team:1"):
    con.execute("INSERT OR REPLACE INTO market_links (platform, market_key, status, sid, tid, opp_tid, pid, linked_at) "
                "VALUES (?, ?, 'matched', ?, ?, 'lol:team:2', ?, ?)", (platform, key, sid, tid, pid, iso(NOW)))


def forecast(con, platform, key, sid, at, start, bo, elo, mkt=None, role="mid", tid="lol:team:1", opp_factor=1.0, line=20.5):
    inputs = {"opp_factor": opp_factor, "team_win": {"elo": elo, "market": {"found": True, "p": mkt} if mkt is not None else None}}
    con.execute("INSERT INTO lol_forecasts (forecast_at, state_sha, sport, platform, market_key, stat, scope, odds_type, line, sid, pid, "
                "tid, opp_tid, role, best_of, series_start, inputs) VALUES (?, 'sha', 'lol', ?, ?, 'kills', '123', 'standard', ?, ?, "
                "'lol:player:7', ?, 'lol:team:2', ?, ?, ?, ?)",
                (iso(at), platform, key, line, sid, tid, role, bo, iso(start), json.dumps(inputs)))


def world(con, tonight_line=24.5, tonight_bo=5, tonight_elo=0.75):
    """Three past best-of-3 series (Maps 1-3 lines 20.5 / 19.5 / 21.5 at close) and one best-of-5 series tonight."""
    for i, (line, early) in enumerate(((20.5, 18.5), (19.5, 19.5), (21.5, 20.5)), 1):
        start = NOW - timedelta(days=30 - 7 * i)
        sid, key = f"lol:series:00000{i}", f"pp:7|Kills|standard|g{i}"
        series(con, sid, start, 3)
        link(con, "prizepicks", key, sid)
        event(con, "prizepicks", key, early, start - timedelta(hours=6))
        event(con, "prizepicks", key, line, start - timedelta(hours=1))
        event(con, "prizepicks", key, line + 9, start + timedelta(minutes=30))           # seen after the start: never a closing
        event(con, "prizepicks", key, line, start + timedelta(hours=3), event="removed")
        event(con, "prizepicks", f"pp:7|Kills|demon|g{i}", line + 6, start - timedelta(hours=1), odds="demon")
        forecast(con, "prizepicks", key, sid, start - timedelta(hours=2), start, 3, elo=0.5 + 0.02 * i, mkt=0.5)
    start = NOW + timedelta(hours=5)
    series(con, "lol:series:000009", start, tonight_bo)
    link(con, "prizepicks", "pp:7|Kills|standard|g9", "lol:series:000009")
    eid = event(con, "prizepicks", "pp:7|Kills|standard|g9", tonight_line, NOW - timedelta(minutes=20))
    con.execute("INSERT INTO market_state (platform, market_key, state_sha, open, last_event_id, first_seen, last_seen) VALUES "
                "('prizepicks', 'pp:7|Kills|standard|g9', 'x', 1, ?, ?, ?)", (eid, iso(NOW), iso(NOW)))
    forecast(con, "prizepicks", "pp:7|Kills|standard|g9", "lol:series:000009", NOW - timedelta(minutes=10), start, tonight_bo,
             elo=tonight_elo, mkt=0.80, line=tonight_line)
    con.commit()


def test_usual_from_closings_with_format_and_favourite_reasons(db, tmp_path):
    world(db)
    before = [tuple(r) for r in db.execute("SELECT * FROM lol_forecasts ORDER BY id")]
    st = L.cycle(db, path=tmp_path / "lu.db")
    b = L.LAST["blocks"]["prizepicks|pp:7|Kills|standard|g9"]
    assert b["usual"] == 20.5 and b["n"] == 3 and b["dir"] == "above" and b["gap"] == 4.0
    codes = [r["code"] for r in b["reasons"]]
    assert codes == ["format_longer", "favourite_more"] and b["explained"] is True
    assert "Team win chance 80% (market) vs a median of 50% in those 3 series" in [r["text"] for r in b["reasons"]]
    assert b["headline"] == "Line 24.5 is 4 above his usual 20.5 (avg closing line, last 3)"
    assert not any(L.HEDGE.search(r["text"]) for r in b["reasons"]) and not L.HEDGE.search(b["headline"])
    assert st["with_usual"] == 1 and st["moved"] == 1 and st["explained"] == 1 and st["side_written"] == 1
    # nothing in lol.db changed (no forecast, no state_sha)
    assert [tuple(r) for r in db.execute("SELECT * FROM lol_forecasts ORDER BY id")] == before
    # the second cycle writes no new closing and no duplicate side row
    st2 = L.cycle(db, path=tmp_path / "lu.db")
    assert st2["closings_written"] == 0 and st2["side_written"] == 0
    s = L.summary(tmp_path / "lu.db")
    assert s["moved"] == 1 and s["unexplained"] == 0 and s["codes"] == {"format_longer": 1, "favourite_more": 1}


def test_deaths_favourite_points_down_and_unexplained_is_logged(db, tmp_path):
    world(db, tonight_bo=3, tonight_elo=0.5)
    db.execute("UPDATE lol_forecasts SET inputs = json_set(inputs, '$.team_win.market', NULL)")
    db.commit()
    L.cycle(db, path=tmp_path / "lu.db")
    b = L.LAST["blocks"]["prizepicks|pp:7|Kills|standard|g9"]
    assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False
    s = L.summary(tmp_path / "lu.db")
    assert s["unexplained"] == 1 and s["latest_unexplained"][0]["event"] == "lol:series:000009"
    f = L.facts("deaths", "12", {"elo": 0.8, "at": "x"}, [{"elo": 0.5}] * 3, 3, "below")
    assert f[0]["code"] == "favourite_more" and f[0]["points"] == "down"
    assert lu.block(10, {"usual": 13.0, "n": 3}, f)["reasons"][0]["code"] == "favourite_more"


def test_a_relinked_market_counts_once_under_its_final_series(db, tmp_path):
    world(db)
    # the first past market was at first linked to series 2 and later corrected to series 1: still one event
    db.execute("INSERT INTO market_link_history (platform, market_key, at, status, sid, pid) VALUES "
               "('prizepicks', 'pp:7|Kills|standard|g1', '2026-01-01T00:00:00Z', 'matched', 'lol:series:000002', 'lol:player:7')")
    # a second market on series 2 for the same player (a PrizePicks relist): the latest closing of the series wins
    s2 = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = 'lol:series:000002'").fetchone()[0]
    start = datetime.fromisoformat(s2.replace("Z", "+00:00"))
    link(db, "prizepicks", "pp:7|Kills|standard|g2b", "lol:series:000002")
    event(db, "prizepicks", "pp:7|Kills|standard|g2b", 22.5, start - timedelta(minutes=10))
    db.commit()
    L.cycle(db, path=tmp_path / "lu.db")
    b = L.LAST["blocks"]["prizepicks|pp:7|Kills|standard|g9"]
    assert b["n"] == 3 and b["usual"] == 21.5                 # (20.5 + 22.5 + 21.5) / 3: series 2 once, at its latest closing


def test_alternates_promos_and_the_current_series_never_count(db, tmp_path):
    world(db)
    ul = L.connect(tmp_path / "lu.db")
    assert L.collect(db, ul)[0] > 0
    types = {r[0] for r in ul.execute("SELECT DISTINCT odds_type FROM closings")}
    assert types == {"standard"}
    ul.close()
    assert L.standard("balanced") and not L.standard("demon") and not L.standard("standard", promo=True)
    assert not L.standard("standard", flash=12.5)


def test_flag_off_writes_nothing_and_leaves_the_board(db, tmp_path, monkeypatch):
    world(db)
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert L.cycle(db, path=tmp_path / "lu.db") == {"off": True}
    assert not (tmp_path / "lu.db").exists()
    b = {"rows": [{"platform": "prizepicks", "market_key": "pp:7|Kills|standard|g9", "line": 24.5}]}
    before = json.dumps(b, sort_keys=True)
    L.LAST["blocks"] = {"prizepicks|pp:7|Kills|standard|g9": {"line": 24.5, "version": "lu-1"}}
    assert json.dumps(L.attach_board(b), sort_keys=True) == before


def test_board_rows_get_the_block_only_at_the_same_line(db, tmp_path):
    world(db)
    L.cycle(db, path=tmp_path / "lu.db")
    b = {"rows": [{"platform": "prizepicks", "market_key": "pp:7|Kills|standard|g9", "line": 24.5},
                  {"platform": "prizepicks", "market_key": "pp:7|Kills|standard|g9", "line": 25.5},
                  {"platform": "underdog", "market_key": "ud:x|balanced", "line": 3.5}]}
    L.attach_board(b)
    assert b["rows"][0]["line_vs_usual"]["usual"] == 20.5
    assert "line_vs_usual" not in b["rows"][1] and "line_vs_usual" not in b["rows"][2]


def test_thin_history_gives_no_block(db, tmp_path):
    world(db)
    db.execute("DELETE FROM market_links WHERE market_key = 'pp:7|Kills|standard|g1'")
    db.commit()
    st = L.cycle(db, path=tmp_path / "lu.db")
    assert st["with_usual"] == 0 and L.LAST["blocks"] == {}


def test_the_hedge_list_is_card_grade_inputs_word_for_word():
    from pathlib import Path
    import re
    src = (Path(__file__).resolve().parents[2] / "card_grade_inputs.py").read_text(encoding="utf-8")
    pat = re.search(r'^HEDGE = re\.compile\(r"(.*)", re\.I\)$', src, re.M).group(1)
    assert L.HEDGE.pattern == pat and L.HEDGE.flags & re.I


def test_no_block_while_the_archive_is_still_being_read_back(db, tmp_path):
    world(db)
    st = L.cycle(db, path=tmp_path / "lu.db", chunk=5)                # a full chunk: still back-filling
    assert st.get("backfilling") and L.LAST["blocks"] == {}
    for _ in range(20):
        st = L.cycle(db, path=tmp_path / "lu.db", chunk=5)
        if not st.get("backfilling"):
            break
    assert L.LAST["blocks"]["prizepicks|pp:7|Kills|standard|g9"]["usual"] == 20.5

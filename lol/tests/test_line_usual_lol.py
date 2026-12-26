"""lu-1 for LoL (lol/center/line_usual_store.py): closings from the market_events archive, the usual line per canonical player x
stat x scope x platform (standard lines only, current series excluded, relinks counted once), reasons from the saved pre-start
forecast records only, the side store, and the board.json rows. Every name and number is a TEST FIXTURE (off-season: no live lines).
Nothing here writes lol.db: forecasts and their state_sha stay byte-identical."""
import json
import re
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


def test_summary_escapes_sqlite_uri_fragment_in_directory(tmp_path):
    path = tmp_path / "LoL #1" / "line usual.db"
    path.parent.mkdir()
    L.connect(path).close()
    assert L.summary(path)["rows"] == 0
    assert [p.name for p in tmp_path.iterdir()] == ["LoL #1"]


TWO_SIDES = {"prizepicks": {"higher": {"offered": True}, "lower": {"offered": True}, "basis": "standard line, no restriction sent"},
             "underdog": {"higher": {"status": "active"}, "lower": {"status": "active"}}}


def event(con, platform, key, line, seen, odds="standard", event="open", scope="maps_1_2_3", stat="kills", promo=None, sides=None):
    """One market_events revision. sides: the stored sides field (default: both sides listed, as the feed stores a two-sided line;
    lc-6 reads every line's side category from it)."""
    EV[0] += 1
    data = {"market_key": key, "line": line, "odds_type": odds, "extra": {"is_promo": promo}}
    sides = TWO_SIDES.get(platform, {}) if sides is None else sides
    cur = con.execute("INSERT INTO market_events (sport, platform, market_key, event, observed_at, stat, scope, market_type, odds_type, "
                      "line, sides, status, data) VALUES ('lol', ?, ?, ?, ?, ?, ?, 'single', ?, ?, ?, 'pre_game', ?)",
                      (platform, key, event, iso(seen), stat, scope, odds, line, json.dumps(sides), json.dumps(data)))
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
    assert "Team win chance 80.0% (market) vs a median of 50.0% in those 3 series" in [r["text"] for r in b["reasons"]]
    assert b["headline"] == "Line 24.5 is 4 above usual 20.5 (avg closing line, last 3)"
    assert "Best of 5 for this match (all 3 maps played); the last 3 usual-line matches were best of 3" in [r["text"] for r in b["reasons"]]
    assert not any(re.search(r"(his|her|tonight)", t) for t in [r["text"] for r in b["reasons"]] + [b["headline"]])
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
    # deaths: a bigger favourite / a stronger opponent points against the code's registered direction; the card
    # (card_grade_inputs.line_vs_usual) drops a code in the opposite registered set, so the store never emits it - the side row
    # and the card agree (the gap alone). (lol tests import no hub module: the rule is checked against line_usual's sets.)
    for now, prior, d in (({"elo": 0.8, "at": "x"}, [{"elo": 0.5}] * 3, "below"), ({"opp_factor": 1.3}, [{"opp_factor": 1.0}] * 3, "above"),
                          ({"opp_factor": 0.7}, [{"opp_factor": 1.0}] * 3, "below")):
        f = L.facts("deaths", "12", now, prior, 3, d)
        assert f == [] and lu.block(10 if d == "below" else 16, {"usual": 13.0, "n": 3}, f)["explained"] is False
    for stat in ("kills", "assists", "deaths"):
        for d in ("above", "below"):
            wrong = lu.DOWN if d == "above" else lu.UP
            for now in ({"elo": 0.8, "mkt": 0.8}, {"elo": 0.2, "mkt": 0.2}, {"opp_factor": 1.3}, {"opp_factor": 0.7}):
                prior = [{"elo": 0.5, "mkt": 0.5, "opp_factor": 1.0}] * 3
                kept = lu.block(16 if d == "above" else 10, {"usual": 13.0, "n": 3}, L.facts(stat, "12", now, prior, 3, d))["reasons"]
                assert not [x for x in kept if x["code"] in wrong]      # what the side store logs, the card keeps
    f = L.facts("kills", "12", {"elo": 0.8, "at": "x"}, [{"elo": 0.5}] * 3, 3, "above")
    assert [r["code"] for r in lu.block(16, {"usual": 13.0, "n": 3}, f)["reasons"]] == ["favourite_more"]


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


# ------------------------------------------------------------------------------------------------ lu-1 review fixes (lufix)

TONIGHT = "prizepicks|pp:7|Kills|standard|g9"


def _codes(fs, prefix=""):
    return [f["code"] for f in fs if f["code"].startswith(prefix)]


def test_format_reason_only_when_every_usual_line_series_shares_one_known_format():
    now = {"bo": 5, "at": "x"}
    assert _codes(L.facts("kills", "123", now, [{"bo": 3}, {"bo": 3}, {"bo": 5}], 3, "above"), "format") == []   # mixed: none
    assert _codes(L.facts("kills", "123", now, [{"bo": 3}, {"bo": 3}, None], 3, "above"), "format") == []        # one unknown: none
    assert _codes(L.facts("kills", "123", now, [{"bo": 3}, {"bo": 3}, {}], 3, "above"), "format") == []
    assert _codes(L.facts("kills", "123", now, [{"bo": 3}] * 3, 4, "above"), "format") == []                  # count must match
    assert _codes(L.facts("kills", "12", now, [{"bo": 3}] * 3, 3, "above"), "format") == []                   # Maps 1-2: no change
    f = L.facts("kills", "123", now, [{"bo": 3}] * 4, 4, "above")
    assert f[0]["code"] == "format_longer"
    assert f[0]["text"] == "Best of 5 for this match (all 3 maps played); the last 4 usual-line matches were best of 3"
    f = L.facts("kills", "123", {"bo": 3}, [{"bo": 5}] * 3, 3, "below")
    assert f[0]["code"] == "format_shorter"
    assert f[0]["text"] == "Best of 3 for this match (Map 3 only if needed); the last 3 usual-line matches were best of 5"


def test_team_changed_is_never_emitted_in_either_direction():
    prior = [{"tid": "lol:team:1", "bo": 3}] * 3
    for d in ("above", "below"):
        fs = L.facts("kills", "123", {"tid": "lol:team:9", "bo": 3}, prior, 3, d)
        assert "team_changed" not in _codes(fs)


def test_role_up_only_against_one_role_shared_by_every_usual_line_series():
    now = {"role": "mid", "bo": 3}
    assert _codes(L.facts("kills", "12", now, [{"role": "top"}, {"role": "top"}, {"role": "support"}], 3, "above"), "role") == []
    assert _codes(L.facts("kills", "12", now, [{"role": "top"}, {"role": "top"}, None], 3, "above"), "role") == []
    f = L.facts("kills", "12", now, [{"role": "top"}] * 3, 3, "above")
    assert f == [{"code": "role_up", "source": "lineup", "used": False,
                  "text": "Plays mid for this match; top in each of the last 3 usual-line matches"}]


def test_opponent_reason_is_labelled_as_the_grader_opponent_factor():
    f = L.facts("kills", "12", {"opp_factor": 1.25, "at": "2026-11-20T10:00:00Z"}, [{"opp_factor": 1.0}] * 3, 3, "above")
    assert f[0]["code"] == "opponent_weaker" and f[0]["source"] == "Grader opponent factor"
    assert f[0]["text"] == "Grader opponent factor 1.25 for this match vs a median of 1.00 in those 3 usual-line matches"


def test_budget_hit_builds_no_block_and_writes_no_row(db, tmp_path):
    world(db)
    st = L.cycle(db, path=tmp_path / "lu.db", budget_s=0)
    assert st.get("budget_hit") and L.LAST["blocks"] == {} and st["side_written"] == 0 and st["with_usual"] == 0
    s = L.summary(tmp_path / "lu.db")
    assert s["rows"] == 0 and s["unexplained"] == 0


def _side(path):
    import sqlite3
    con = sqlite3.connect(path)
    rows = con.execute("SELECT dir, explained, codes, start FROM side ORDER BY id").fetchall()
    con.close()
    return rows


def test_side_store_a_b_a_writes_three_rows_and_carries_the_series_start(db, tmp_path):
    world(db)
    p = tmp_path / "lu.db"
    start = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = 'lol:series:000009'").fetchone()[0]
    L.cycle(db, path=p)                                                               # A: format_longer + favourite_more
    forecast(db, "prizepicks", "pp:7|Kills|standard|g9", "lol:series:000009", NOW - timedelta(minutes=5),
             datetime.fromisoformat(start.replace("Z", "+00:00")), 3, elo=0.75, mkt=0.80, line=24.5)
    db.commit()
    L.cycle(db, path=p)                                                               # B: favourite_more only
    forecast(db, "prizepicks", "pp:7|Kills|standard|g9", "lol:series:000009", NOW - timedelta(minutes=2),
             datetime.fromisoformat(start.replace("Z", "+00:00")), 5, elo=0.75, mkt=0.80, line=24.5)
    db.commit()
    st = L.cycle(db, path=p)                                                          # A again: a third row
    assert st["side_written"] == 1
    rows = _side(p)
    assert [r[2] for r in rows] == ["format_longer,favourite_more", "favourite_more", "format_longer,favourite_more"]
    assert all(r[3] == start for r in rows)
    assert L.cycle(db, path=p)["side_written"] == 0                                    # unchanged: no row


def test_side_store_a_line_that_stops_being_moved_gets_a_row(tmp_path):
    ul = L.connect(tmp_path / "lu.db")
    row = {"version": "lu-1", "sport": "lol", "key": "k", "event": "e", "start": "2026-12-01T10:00:00Z", "line": 24.5,
           "usual": 20.5, "n": 3, "gap": 4.0, "dir": "above", "explained": False, "codes": "", "at": "t1"}
    assert L.side_write(ul, [row]) == 1
    assert L.side_write(ul, [dict(row, at="t2")]) == 0
    assert L.side_write(ul, [dict(row, usual=24.0, gap=0.5, dir=None, explained=None, at="t3")]) == 1
    assert [r[0] for r in _side(tmp_path / "lu.db")] == ["above", None]
    ul.close()
    s = L.summary(tmp_path / "lu.db")
    assert s["moved"] == 0 and s["unexplained"] == 0 and s["rows"] == 1


def test_a_started_series_gets_no_block_and_no_row(db, tmp_path):
    world(db)
    db.execute("UPDATE c_series SET scheduled_utc = ? WHERE sid = 'lol:series:000009'", (iso(NOW - timedelta(minutes=1)),))
    db.commit()
    st = L.cycle(db, path=tmp_path / "lu.db")
    assert L.LAST["blocks"] == {} and st["side_written"] == 0 and st["open_prestart"] == 0


def test_nullified_or_forfeited_series_never_count_toward_the_usual(db, tmp_path):
    world(db)
    db.execute("UPDATE c_series SET nullified = 1 WHERE sid = 'lol:series:000001'")
    db.commit()
    assert L.cycle(db, path=tmp_path / "lu.db")["with_usual"] == 0                 # two series left: no usual line


def test_closing_is_the_last_quote_before_the_earlier_of_scheduled_and_first_game(db, tmp_path):
    world(db)
    s3 = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = 'lol:series:000003'").fetchone()[0]
    began = datetime.fromisoformat(s3.replace("Z", "+00:00")) - timedelta(hours=3)        # the series began 3 h early
    db.execute("UPDATE c_series SET first_game_utc = ? WHERE sid = 'lol:series:000003'", (iso(began),))
    db.commit()
    L.cycle(db, path=tmp_path / "lu.db")
    assert L.LAST["blocks"][TONIGHT]["usual"] == round((20.5 + 19.5 + 20.5) / 3, 2)     # series 3 closes at its -6 h quote 20.5


def test_card_doc_runs_the_card_contract_after_grade_inputs():
    src = (__import__("pathlib").Path(__file__).resolve().parents[2] / "workspace_lol.py").read_text(encoding="utf-8")
    body = src.split("def line_doc(", 1)[1].split("\ndef ", 1)[0]
    assert body.index('doc["grade_inputs"] = gin') < body.index("card_grade_inputs.attach_line_vs_usual(doc)")
    src = (__import__("pathlib").Path(__file__).resolve().parents[2] / "workspace_expansion.py").read_text(encoding="utf-8")
    body = src.split("def line_doc(", 1)[1].split("\ndef ", 1)[0]
    assert body.index("doc['line_vs_usual'] = x['lu']") < body.index("card_grade_inputs.attach_line_vs_usual(doc)")

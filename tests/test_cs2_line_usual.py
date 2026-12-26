"""lu-1 CS2 (cs2_line_usual.py): the usual line IS the card's "Avg closing line" tile (computed once, in the background pass, with
the tile's own code), reasons as dated changes vs the usual-line matches, the card block (served unchanged from the pass), the
append-only insert-on-change side store, the admin doc / route and the background thread's reads. Temporary databases and
fixture rows only; nothing here reaches the network."""
import http.client
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone

import pytest

import card_grade_inputs
import closing_lines as cl
import cs2_line_usual as clu
import line_usual as lu
import server
import workspace_api
import workspace_linehist as wl
from tests.test_workspace_api import ADMIN, env, fresh, get  # noqa: F401  (env = the workspace fixture)

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400.0
PICK_COLS = ("player_id", "player", "team", "opponent", "match_slug", "match_start", "prop", "scope", "book", "line_type", "line",
             "logged_at", "actual", "result", "factors", "test", "status")
GENDERED = re.compile(r"\b(his|her|he|she|him)\b", re.I)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(clu.FLAG, "1")
    clu.reset()
    yield tmp_path
    clu.reset()


def quote_doc(over, under):
    """A forecasts.quote as server.py stores it (top-level over_available / under_available = the adapter's listed-sides flags;
    a None flag = a quote that does not state that side)."""
    return {"price_over": None, "price_under": None, "payout_over": 1.0 if over else None, "payout_under": 1.0 if under else None,
            "feed_odds_type": "standard", "over_available": over, "under_available": under, "updated_at": None, "board_at": None}


def picks_db(tmp, rows):
    con = sqlite3.connect(str(tmp / "fx_picks.db"))
    con.execute("DROP TABLE IF EXISTS picks")
    con.execute(f"CREATE TABLE picks (id INTEGER PRIMARY KEY, {', '.join(PICK_COLS)})")
    # lc-6: each pick's forecast revision with the board quote it was graded on (forecasts.quote: the sides the feed listed);
    # quote=None on a pick = no stored quote (its sides are not established)
    con.execute("DROP TABLE IF EXISTS forecasts")
    con.execute("CREATE TABLE forecasts (id INTEGER PRIMARY KEY, pick_id INTEGER, kind TEXT, logged_at TEXT, line REAL, pick TEXT, "
                "model_version TEXT, quote TEXT)")
    for r in rows:
        cur = con.execute(f"INSERT INTO picks ({', '.join(PICK_COLS)}) VALUES ({', '.join('?' * len(PICK_COLS))})",
                          tuple(r.get(c) for c in PICK_COLS))
        q = r.get("quote", (True, True))
        if q is not None:
            con.execute("INSERT INTO forecasts (pick_id, kind, logged_at, line, quote) VALUES (?,?,?,?,?)",
                        (cur.lastrowid, "first", r.get("logged_at"), r.get("line"),
                         json.dumps(quote_doc(*q))))
    con.commit()
    return con


def pick(slug, start, line, pid=77, nick="vargo", team="Halcyon", opp="Norrland", prop="kills", book="underdog", p_team=None,
         actual=None, src="hltv", logged=None, test=2, status=None, result=None):
    f = {"p_team_market": p_team}
    return {"player_id": pid, "player": nick, "team": team, "opponent": opp, "match_slug": slug, "match_start": iso(start), "prop": prop,
            "scope": "12", "book": book, "line_type": "standard", "line": line, "logged_at": iso(logged if logged is not None else start - 3600),
            "actual": actual, "result": json.dumps(result) if result is not None else json.dumps({"source": src}) if actual is not None else None,
            "factors": json.dumps(f), "test": test, "status": status}


def closing_db(tmp, rows):
    for f in ("closing_lines.db", "closing_lines.db-wal", "closing_lines.db-shm"):
        (tmp / f).unlink(missing_ok=True)                                   # the table is append-only: a fresh file per pass
    con = sqlite3.connect(str(tmp / "closing_lines.db"))
    con.executescript(cl.SCHEMA)
    for i, r in enumerate(rows):
        base = {"ident": f"id{i}", "version": "cl-1", "sport": "cs2", "book": "underdog", "player_key": "vargo", "prop": "kills",
                "scope": "12", "line_type": "standard"}
        base.update(r)
        base.setdefault("last_seen_at", iso(cl._ts(base["lock_utc"]) - 60))
        base.setdefault("start_utc", base["lock_utc"])
        keys = list(base)
        con.execute(f"INSERT INTO closing_lines ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})", tuple(base[k] for k in keys))
    con.commit()
    con.close()


def crow(i, line, **kw):
    """A prior closing row for match i (i + 1 days before NOW), the HLTV match hltv:<100 + i>, pick-log slug m<i>."""
    t = NOW - (i + 1) * DAY
    r = {"event_id": f"hltv:{100 + i}", "match_slug": f"m{i}", "settle_slug": f"m{i}", "line": line, "lock_utc": iso(t),
         "over_offered": 1, "under_offered": 1}                         # lc-6: a two-sided standard closing (as written at lock)
    r.update(kw)
    return r


def series(games, closing=(), player_key="vargo", prop="kills", book="underdog"):
    """The card's tile inputs: games = [(hltv match id, value)] newest first; closing = rows as closing_lines.rows_for returns them
    for this player / stat / platform / standard line (newest lock first)."""
    rows = [dict(c, open_line=None) for c in closing if c.get("player_key", "vargo") == player_key and c.get("prop", "kills") == prop
            and c.get("book", "underdog") == book and c.get("line_type", "standard") == "standard"]
    for c in rows:
        c.setdefault("last_seen_at", iso(cl._ts(c["lock_utc"]) - 60))
    rows.sort(key=lambda c: c["lock_utc"], reverse=True)
    return {"ser": [{"date": "2026-11-01", "opponent": "T", "value": v} for _, v in games], "mids": [m for m, _ in games], "closing": rows}


def games(n, value=30.0, first=100):
    return [(f"hltv-{first + i}", value) for i in range(n)]


def board_row(line=38.5, rid="u1", book="underdog", pid=77, nick="vargo", prop="kills", match="hltv:900", slug="tonight", **kw):
    r = {"id": rid, "book": book, "player_id": pid, "nick": nick, "player": nick, "prop": prop, "scope": "12", "line": line,
         "match_id": match, "match_slug": slug, "settle_slug": slug, "graded_at": iso(NOW - 600), "team_name": "Halcyon",
         "start": iso(NOW + 3 * 3600), "over_available": True, "under_available": True}   # lc-6: a two-sided offer
    r.update(kw)
    return r


def run(tmp, board, picks=(), closing=(), hist=None, write=True, now=NOW):
    """One pass. hist: {nick: tile inputs} (None for a nick = its series is not cached); default = every row's games are the
    closing rows' matches."""
    closing_db(tmp, closing)
    con = picks_db(tmp, picks)

    def hist_fn(x):
        if hist is not None:
            return hist.get(x["nick"])
        own = [c for c in closing if c.get("player_key", "vargo") == x["nick"]]
        return series([(c["event_id"].replace(":", "-"), 30.0) for c in sorted(own, key=lambda c: c["lock_utc"], reverse=True)],
                      own, player_key=x["nick"], prop=x["prop"], book=x.get("book", "underdog"))
    try:
        return clu.refresh({"underdog": [b for b in board if b.get("book", "underdog") == "underdog"],
                            "prizepicks": [b for b in board if b.get("book") == "prizepicks"]},
                           now=now, picks_con=con, closing_path=tmp / "closing_lines.db", write=write, hist_fn=hist_fn)
    finally:
        con.close()


def block(x):
    e = clu.get(x)
    return e and e["block"]


def side_rows(tmp):
    con = sqlite3.connect(str(tmp / "line_usual.db"))
    try:
        return con.execute("SELECT line, usual, n, gap, dir, explained, codes, basis, start FROM line_usual ORDER BY id").fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------------- usual line = the tile
def test_usual_is_the_tile_computed_by_the_tile_code(data, monkeypatch):
    data = data / "Closing history #1"
    data.mkdir()
    monkeypatch.setenv("CS2_DATA_DIR", str(data))
    closing = [crow(i, 30.5 + i) for i in range(4)]
    closing += [crow(5, 99.5, last_seen_at=iso(NOW - 6 * DAY - 3 * 3600)),          # stale: the tile drops it
                crow(6, 99.5, line_type="demon")]                                   # not a standard line: rows_for never returns it
    inp = series(games(8), closing)                                                   # 8 games played, closings on 4 (+1 stale)
    run(data, [board_row()], closing=closing, hist={"vargo": inp})
    b = block(board_row())
    want = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale)
    assert (b["usual"], b["n"]) == (want["avg_l10"], want["n_l10"]) == (32.0, 4)
    assert b["basis"] == "closing_tile" and b["dir"] == "above" and b["gap"] == 6.5


def test_tile_counts_only_the_last_ten_games_played(data):
    closing = [crow(i, 30.5) for i in range(12)]
    run(data, [board_row()], closing=closing, hist={"vargo": series(games(12), closing)})
    assert block(board_row())["n"] == 10


def test_one_or_two_tile_games_give_no_block_and_none_gives_the_pick_log(data):
    closing = [crow(i, 30.5) for i in range(2)]
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(4)]   # lc-3: scored results only
    run(data, [board_row()], picks=picks, closing=closing, hist={"vargo": series(games(5), closing)})
    assert block(board_row()) is None                                                 # the card shows a 2-game tile: no second number
    run(data, [board_row()], picks=picks + [pick("p9", NOW - 9 * DAY, 99.5, logged=NOW - 9 * DAY + 60)],   # logged after start
        closing=[], hist={"vargo": series(games(5), [])})
    b = block(board_row())
    assert b["basis"] == "pick_log" and b["usual"] == 30.5 and b["n"] == 4


def cold(closing):
    """hist_fn's answer when the card's HLTV year is not cached (lc-3): the closing rows only."""
    return {"cold": True, "closing": series([], closing)["closing"]}


def test_series_not_cached_serves_the_validated_baseline_and_writes_nothing(data):
    # lc-3 replaces the same-line carry (no age limit) with the persisted tile baseline, re-validated each pass
    closing = [crow(i, 30.5) for i in range(4)]
    run(data, [board_row()], closing=closing)
    before = block(board_row())
    st = run(data, [board_row()], closing=closing, hist={"vargo": cold(closing)})
    assert block(board_row()) == before and st["series_not_cached"] == 0 and st["side_written"] == 0
    assert st["coverage"]["with_usual_by_source"] == {"series": 0, "baseline": 1}
    st = run(data, [board_row(line=39.5)], closing=closing, hist={"vargo": cold(closing)})
    assert block(board_row(line=39.5))["usual"] == 30.5                              # the baseline is the tile, not one line
    st = run(data, [board_row()], closing=closing, hist={"vargo": None})              # nothing to re-validate it against
    assert clu.get(board_row()) is None and st["series_not_cached"] == 1 and st["carried"] == 0 and st["side_written"] == 0
    assert st["coverage"]["detail"]["series_not_cached"] == 1


# ---------------------------------------------------------------------------------------------------- reasons
def _prior_picks(**kw):
    return [pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, **kw) for i in range(4)]


def _closing4():
    return [crow(i, 30.5) for i in range(4)]


def test_favourite_more_is_a_dated_change_vs_the_tile_matches(data):
    picks = _prior_picks(p_team=0.45) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.70, logged=NOW - 600)]
    run(data, [board_row()], picks=picks, closing=_closing4())
    b = block(board_row())
    r = b["reasons"][0]
    assert b["explained"] and r["code"] == "favourite_more" and r["used"] is False and r["as_of"] == iso(NOW - 600)
    assert "70.0%" in r["text"] and "45.0%" in r["text"] and "4 of the matches behind the usual line" in r["text"]


def test_wrong_way_gives_no_reason_and_counts_unexplained(data):
    picks = _prior_picks(p_team=0.65) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.40, logged=NOW - 600)]   # underdog: points down
    st = run(data, [board_row()], picks=picks, closing=_closing4())
    b = block(board_row())
    assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False
    assert st["moved"] == 1 and st["explained"] == 0
    doc = clu.admin_doc()
    assert doc["unexplained_rate"]["cs2"] == {"moved": 1, "unexplained": 1, "rate": 1.0}
    assert doc["latest_unexplained"][0]["row_id"] == "u1" and doc["latest_unexplained"][0]["basis"] == "closing_tile"


def test_a_fact_logged_after_the_pass_is_never_used(data):
    picks = _prior_picks(p_team=0.45) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.80, logged=NOW + 60)]
    run(data, [board_row()], picks=picks, closing=_closing4())
    assert block(board_row())["reasons"] == []


def test_form_up_uses_hltv_settled_results_only(data):
    picks = [pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, actual=40.0) for i in range(3)]
    picks += [pick(f"b{i}", NOW - (i + 5) * DAY, 30.5, actual=10.0, src="bo3") for i in range(3)]   # BO3.gg results: never counted
    run(data, [board_row()], picks=picks, closing=_closing4())
    r = block(board_row())["reasons"]
    assert [x["code"] for x in r] == ["form_up"] and "Averaged 40 kills over the last 3 matches" in r[0]["text"] and "HLTV" in r[0]["text"]
    assert r[0]["as_of"] == clu._iso(NOW - DAY)


def test_stand_in_and_role_facts_are_not_built(data):
    """picks.factors is frozen at a pick's first log: a stand-in or a role read from it can be stale at grade time."""
    src = open(clu.__file__, encoding="utf-8").read()
    assert '"opponent_standin"' not in src and '"role_up"' not in src


def test_slate_repriced_from_the_same_pass(data):
    board, closing, hist = [], [], {}
    for k in range(6):
        nick = f"p{k}"
        board.append(board_row(line=34.5, rid=f"u{k}", pid=k + 1, nick=nick))
        mine = [crow(i, 30.5, player_key=nick, event_id=f"hltv:{k}{i}", match_slug=f"s{k}{i}", settle_slug=f"s{k}{i}") for i in range(3)]
        closing += mine
        hist[nick] = series([(f"hltv-{k}{i}", 30.0) for i in range(3)], mine, player_key=nick)
    run(data, board, closing=closing, hist=hist)
    b = block(board[0])
    assert b["reasons"][0]["code"] == "slate_repriced" and "5 other players" in b["reasons"][0]["text"]


def test_member_text_never_hedges_and_is_neutral(data):
    picks = _prior_picks(p_team=0.45, actual=40.0) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.7, logged=NOW - 600)]
    run(data, [board_row()], picks=picks, closing=_closing4())
    b = clu.card_block(board_row())
    texts = [b["headline"]] + [r["text"] for r in b["reasons"]]
    assert len(texts) == 3 and not any(card_grade_inputs.HEDGE.search(t) for t in texts)
    assert not any(GENDERED.search(t) for t in texts[1:])                          # the headline is the core's (lu.headline)
    assert b["headline"] == lu.headline(b, unit="kills")


# ---------------------------------------------------------------------------------------------------- card block
def test_card_serves_the_pass_block_only_when_it_is_the_tile_number(data):
    run(data, [board_row()], closing=_closing4())
    assert clu.card_block(board_row(line=39.5)) is None                        # moved since the pass: nothing stale shown
    b = clu.card_block(board_row())
    assert b["usual"] == 30.5 and b["n"] == 4 and b["headline"] == lu.headline(b, unit="kills")
    same = {"avg_closing_l10": 30.5, "closing_n_l10": 4, "closing_marks": [{"closing": 30.5}] * 4}
    assert clu.card_block(board_row(), same) == b                                 # the tile shows the same number: the same block
    other = {"avg_closing_l10": 34.0, "closing_n_l10": 4, "closing_marks": [{"closing": 34.0}] * 4}
    assert clu.card_block(board_row(), other) is None                            # a newer tile than the pass saw: none until next pass
    assert clu.card_block(board_row(), {"avg_closing_l10": 30.5, "closing_n_l10": 3}) is None
    assert clu.card_block(board_row(), {"avg_closing_l10": None, "closing_n_l10": 0}) == b   # no tile on the card


def test_pick_log_headline_is_neutral_and_names_its_sample(data):
    run(data, [board_row()], picks=[pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(3)], hist={"vargo": series(games(4))})
    b = clu.card_block(board_row())
    assert b["basis"] == "pick_log"
    assert b["headline"] == "Line 38.5 is 8 kills above usual 30.5 (avg of the last 3 lines before start)"
    assert not GENDERED.search(b["headline"]) and "closing" not in b["headline"]
    assert card_grade_inputs.line_vs_usual(b)["basis"] in ("pick_log", "Board lines before start")   # core label once merged
    run(data, [board_row()], picks=[pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(3)], hist={"vargo": series(games(4))})
    assert side_rows(data)[-1][7] == "pick_log"                                   # stored with its basis


# ---------------------------------------------------------------------------------------------------- side store
def test_side_store_a_to_b_to_a_records_three_rows_and_the_latest_is_the_card(data):
    fav = _prior_picks(p_team=0.45)
    a = fav + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.70, logged=NOW - 900)]
    b_ = fav + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.50, logged=NOW - 900)]
    assert run(data, [board_row()], picks=a, closing=_closing4())["side_written"] == 1
    assert run(data, [board_row()], picks=a, closing=_closing4())["side_written"] == 0      # nothing changed: no row
    assert run(data, [board_row()], picks=b_, closing=_closing4())["side_written"] == 1     # the reason went away
    assert run(data, [board_row()], picks=a, closing=_closing4())["side_written"] == 1      # ... and came back
    rows = side_rows(data)
    assert [(r[4], r[5], r[6]) for r in rows] == [("above", 1, "favourite_more"), ("above", 0, ""), ("above", 1, "favourite_more")]
    card = clu.card_block(board_row())
    last = rows[-1]
    assert (last[1], last[2], last[4], bool(last[5])) == (card["usual"], card["n"], card["dir"], card["explained"])
    assert clu.admin_doc()["unexplained_rate"]["cs2"] == {"moved": 1, "unexplained": 0, "rate": 0.0}
    assert last[8] == clu._iso(NOW + 3 * 3600)                                    # the event start rides on the row


def test_side_store_moved_to_unmoved_gets_a_dir_null_row_and_is_append_only(data):
    run(data, [board_row()], closing=_closing4())                                 # 38.5 vs 30.5: above
    newer = [crow(0, 37.5, event_id=f"hltv:{200 + k}") for k in range(5)]
    hist = {"vargo": series([(f"hltv-{200 + k}", 30.0) for k in range(5)], newer)}  # five newer games closed at 37.5
    run(data, [board_row(), board_row(rid="u2", line=33.5)], closing=_closing4(), hist=hist)
    rows = side_rows(data)
    assert rows[0][:5] == (38.5, 30.5, 4, 8.0, "above")
    assert [r[:6] for r in rows[1:]] == [(38.5, 37.5, 5, 1.0, None, None),         # no longer moved: a dir NULL row
                                         (33.5, 37.5, 5, -4.0, "below", 0)]       # another line: its own first row
    b = clu.card_block(board_row())
    assert b["dir"] is None and card_grade_inputs.line_vs_usual(b) is None        # unmoved: the member card shows nothing
    assert clu.admin_doc()["unexplained_rate"]["cs2"]["moved"] == 1               # latest rows only: 33.5 is the one moved line
    con = sqlite3.connect(str(data / "line_usual.db"))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE line_usual SET line = 1")
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("DELETE FROM line_usual")
    finally:
        con.close()


def test_a_line_that_loses_its_usual_line_gets_a_null_row_only_if_it_had_one(data):
    run(data, [board_row()], closing=_closing4())
    run(data, [board_row(), board_row(rid="u2", line=20.5, pid=78, nick="other")], closing=[],
        hist={"vargo": series(games(5), [crow(0, 30.5)]), "other": series(games(5), [])})
    rows = side_rows(data)
    assert len(rows) == 2 and rows[-1][0] == 38.5 and rows[-1][1] is None and rows[-1][4] is None


def test_a_failed_side_store_write_keeps_the_old_index(data, monkeypatch):
    run(data, [board_row()], closing=_closing4())
    before = block(board_row())
    monkeypatch.setattr(clu, "_write", lambda rows: (_ for _ in ()).throw(sqlite3.OperationalError("disk")))
    st = run(data, [board_row(line=36.5)], closing=_closing4())
    assert "error" in st and block(board_row()) == before and clu.get(board_row(line=36.5)) is None


def test_flag_off_nothing(data, monkeypatch):
    run(data, [board_row()], closing=_closing4(), write=False)
    monkeypatch.setenv(clu.FLAG, "0")
    assert clu.get(board_row()) is None and clu.card_block(board_row()) is None and clu.start(lambda: {}) is False
    assert not (data / "line_usual.db").exists()
    monkeypatch.delenv(clu.FLAG)
    assert clu.card_block(board_row()) is None and "SCOUT_LINE_USUAL" in server.DEFAULT_ON


# ---------------------------------------------------------------------------------------------------- reads of the pass
def test_picks_read_is_by_primary_key_and_filtered_in_python(data):
    rows = [pick("older", NOW - 300 * DAY, 30.5), pick("old", NOW - 200 * DAY, 30.5)]      # lower ids = logged earlier
    rows += [pick(f"m{i}", NOW - (i + 1) * DAY, 30.5) for i in range(3)] + [pick("member", NOW - DAY, 30.5, test=0)]
    con = picks_db(data, rows)
    seen = []
    con.set_trace_callback(seen.append)
    try:
        got = list(clu._read_picks(NOW, con))
    finally:
        con.close()
    assert sorted(r[3] for r in got) == ["m0", "m1", "m2"]
    sql = " ".join(s for s in seen if "FROM picks" in s)
    assert "ORDER BY id DESC LIMIT" in sql and "WHERE" not in sql


def test_board_rows_come_from_the_fresh_shared_copy_only(monkeypatch):
    calls = [0]
    monkeypatch.setattr(server, "board_payload", lambda *a, **k: calls.__setitem__(0, calls[0] + 1) or {"rows": []})
    monkeypatch.setattr(server, "_GB", {})
    assert server.line_usual_rows() is None
    t = time.time()
    server._GB["underdog"] = (t - server.BOARD_TTL - 1, {"rows": [{"id": 1}]})
    assert server.line_usual_rows(now=t) is None                                  # older than the board TTL: the pass waits
    server._GB["prizepicks"] = (t - 1, {"rows": [{"id": 2}]})                       # copies stamped seconds apart: each judged alone
    assert server.line_usual_rows(now=t) == {"prizepicks": [{"id": 2}]}
    server._GB["underdog"] = (t, {"rows": [{"id": 1}]})
    assert server.line_usual_rows(now=t) == {"underdog": [{"id": 1}], "prizepicks": [{"id": 2}]}
    assert calls[0] == 0                                                          # never a board rebuild


def test_a_book_without_a_fresh_copy_or_a_failed_read_keeps_its_entries(data):
    pp = board_row(rid="p1", book="prizepicks")
    run(data, [board_row(), pp], closing=_closing4())
    before_u, before_p = block(board_row()), block(pp)
    con = picks_db(data, [])
    try:
        st = clu.refresh({"underdog": [board_row()]}, now=NOW, picks_con=con, closing_path=data / "closing_lines.db",
                         hist_fn=lambda x: (_ for _ in ()).throw(RuntimeError("cache")))
    finally:
        con.close()
    assert block(pp) == before_p and block(board_row()) == before_u and st["side_written"] == 0


def test_thread_waits_for_the_warm_start_and_a_fresh_copy(data, monkeypatch):
    monkeypatch.setattr(clu, "POLL_S", 0.01)
    monkeypatch.setattr(clu, "_THREAD", [None])
    ready, asked, passes = [False], [0], [0]
    monkeypatch.setattr(clu, "refresh", lambda rows, **k: passes.__setitem__(0, passes[0] + 1))

    def rows_fn():
        asked[0] += 1
        return None if asked[0] < 3 else {"underdog": []}
    assert clu.start(rows_fn, ready_fn=lambda: ready[0])
    time.sleep(0.2)
    assert asked[0] == 0 and passes[0] == 0                                       # warm start not finished: not even a read
    ready[0] = True
    deadline = time.time() + 3
    while passes[0] == 0 and time.time() < deadline:
        time.sleep(0.01)
    assert passes[0] == 1 and asked[0] == 3                                       # stale copies skipped, then one pass
    time.sleep(0.1)
    assert passes[0] == 1                                                         # the next pass waits REFRESH_S
    ready[0] = False


# ---------------------------------------------------------------------------------------------------- integration: /line
def lvu(doc):
    """The card's one member-safe copy: doc["line_vs_usual"], or inside grade_inputs (the core contract keeps one copy there)."""
    return doc.get("line_vs_usual") or (doc.get("grade_inputs") or {}).get("line_vs_usual")


def _tile_env(env, monkeypatch, n_closing=6):
    monkeypatch.setenv(clu.FLAG, "1")
    monkeypatch.setenv("SCOUT_LINE_HISTORY", "1")
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    clu.reset()
    maps = [{"match_id": f"hltv-{i}", "number": n, "date": f"2026-10-{20 - i:02d}", "kills": 15, "headshots": 8, "opponent": f"Team {i}",
             "map": "Mirage"} for i in range(10) for n in (1, 2)]
    monkeypatch.setattr(server.hltv, "recent_series", lambda *a, **k: maps)
    closing_db(env.tmp, [crow(i, 30.5, event_id=f"hltv:{i}", match_slug=f"m{i}", settle_slug=f"m{i}") for i in range(n_closing)])
    fresh()
    rows = {bk: list(server.graded_board(bk)["rows"]) for bk in ("underdog", "prizepicks")}
    x = next(r for r in rows["underdog"] if r.get("nick") == "vargo" or r.get("player") == "vargo")
    workspace_api._history(server, x, full=True)                                  # the card's cached year (any /line read warms it)
    return x, rows


def test_card_tile_and_side_store_agree_on_the_tile_path(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    snapshot = json.dumps(rows, sort_keys=True, default=str)
    st = clu.refresh(rows, now=NOW, hist_fn=lambda r: workspace_api.line_usual_inputs(server, r))
    assert st["basis"]["closing_tile"] >= 1
    s, doc = get(env, f"line?book=underdog&id={x['id']}")
    assert s == 200
    lh, item = doc["history"]["line_history"], lvu(doc)
    assert (lh["avg_closing_l10"], lh["closing_n_l10"]) == (30.5, 6)                 # the tile on the card
    assert (item["usual"], item["n"], item["dir"], item["weight"]) == (30.5, 6, "above", 0)
    assert item["headline"] == lu.headline(dict(item, basis="closing_tile"), unit="kills")
    assert item is not None and "explained" not in item and "line_vs_usual" in doc.get("grade_inputs", {})   # through attach
    con = sqlite3.connect(str(clu.db_path()))
    try:
        last = con.execute("SELECT usual, n, dir, explained, codes FROM line_usual WHERE row_id = ? AND line = ? ORDER BY id DESC LIMIT 1",
                           (str(x["id"]), float(x["line"]))).fetchone()
    finally:
        con.close()
    assert last[:3] == (item["usual"], item["n"], item["dir"]) and bool(last[3]) == bool(item.get("reasons"))
    assert last[4] == ",".join(r["code"] for r in item.get("reasons") or ())
    assert clu.admin_doc()["unexplained_rate"]["cs2"]["moved"] >= 1
    # weight 0: the same rows, compared row for row, are unchanged by the pass and the card
    assert json.dumps(rows, sort_keys=True, default=str) == snapshot
    now_row = next(r for r in server.graded_board("underdog")["rows"] if r["id"] == x["id"])
    for k in ("side", "p", "grade", "units", "line"):
        assert now_row.get(k) == x.get(k)
    clu.reset()


def test_flag_off_line_doc_has_no_block(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    clu.refresh(rows, now=NOW, hist_fn=lambda r: workspace_api.line_usual_inputs(server, r))
    monkeypatch.setenv(clu.FLAG, "0")
    s, off = get(env, f"line?book=underdog&id={x['id']}")
    assert s == 200 and "line_vs_usual" not in off and "line_vs_usual" not in (off.get("grade_inputs") or {})
    clu.reset()


def test_700_members_open_the_card_while_a_pass_runs(env, monkeypatch):
    """700 concurrent /line reads with the index populated and a refresh pass running at the same time: every answer 200 with the
    same block, one shared build per line (the lookup adds no read of its own)."""
    from concurrent.futures import ThreadPoolExecutor
    x, rows = _tile_env(env, monkeypatch)
    hist = lambda r: workspace_api.line_usual_inputs(server, r)                   # noqa: E731
    clu.refresh(rows, now=NOW, hist_fn=hist)
    calls = [0]
    real = clu.card_block

    def counted(*a, **k):
        calls[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(clu, "card_block", counted)
    bg = threading.Thread(target=lambda: [clu.refresh(rows, now=NOW, hist_fn=hist) for _ in range(3)])
    bg.start()
    def one(_):
        for _try in range(5):   # the test server keeps the default listen backlog of 5 (production sets 2048): a refused connect is retried
            try:
                return get(env, f"line?book=underdog&id={x['id']}")
            except (ConnectionResetError, ConnectionRefusedError):
                time.sleep(0.05)
        return get(env, f"line?book=underdog&id={x['id']}")
    with ThreadPoolExecutor(32) as ex:
        got = list(ex.map(one, range(700)))
    bg.join()
    assert all(s == 200 for s, _ in got)
    assert lvu(got[0][1]) is not None
    assert {json.dumps(lvu(d), sort_keys=True) for _, d in got} == {json.dumps(lvu(got[0][1]), sort_keys=True)}
    assert calls[0] <= 3                                                          # shared single flight: built once per LINE_TTL
    clu.reset()


def test_admin_route_needs_the_token_and_the_flag(env, monkeypatch):
    def admin(token=None):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
        c.request("GET", "/admin/line_usual.json" + (f"?token={token}" if token else ""))
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, None
    monkeypatch.setenv(clu.FLAG, "1")
    s, doc = admin(ADMIN)
    assert s == 200 and doc["version"] == clu.VERSION and "unexplained_rate" in doc
    s, doc = admin()
    assert not (s == 200 and isinstance(doc, dict) and doc.get("version") == clu.VERSION)
    s, doc = admin("wrong")
    assert not (s == 200 and isinstance(doc, dict) and doc.get("version") == clu.VERSION)
    monkeypatch.setenv(clu.FLAG, "0")
    s, doc = admin(ADMIN)
    assert not (s == 200 and isinstance(doc, dict) and doc.get("version") == clu.VERSION)

"""lu-1 CS2 (cs2_line_usual.py): usual line from closing_lines.db / the pick log, reasons as changes vs the usual-line matches,
the card block (one number with the "Avg closing line" tile), the append-only side store and the admin doc. Temporary databases
and fixture rows only; nothing here reaches the network."""
import json
import sqlite3
from datetime import datetime, timezone

import pytest

import card_grade_inputs
import closing_lines as cl
import cs2_line_usual as clu
import line_usual as lu
import server
import workspace_api
from tests.test_workspace_api import env, fresh, get  # noqa: F401  (env = the workspace fixture)

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400.0
PICK_COLS = ("player_id", "player", "team", "opponent", "match_slug", "match_start", "prop", "scope", "book", "line_type", "line",
             "logged_at", "actual", "result", "factors", "test")


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(clu.FLAG, "1")
    clu.reset()
    yield tmp_path
    clu.reset()


def picks_db(tmp, rows):
    con = sqlite3.connect(str(tmp / "fx_picks.db"))
    con.execute("DROP TABLE IF EXISTS picks")
    con.execute(f"CREATE TABLE picks (id INTEGER PRIMARY KEY, {', '.join(PICK_COLS)})")
    for r in rows:
        con.execute(f"INSERT INTO picks ({', '.join(PICK_COLS)}) VALUES ({', '.join('?' * len(PICK_COLS))})", tuple(r.get(c) for c in PICK_COLS))
    con.commit()
    return con


def pick(slug, start, line, pid=77, nick="vargo", team="Halcyon", opp="Norrland", prop="kills", book="underdog", p_team=None,
         standin=None, snip=None, actual=None, src="hltv", logged=None):
    f = {"p_team_market": p_team, "standin_for": standin, "sniping": snip}
    return {"player_id": pid, "player": nick, "team": team, "opponent": opp, "match_slug": slug, "match_start": iso(start), "prop": prop,
            "scope": "12", "book": book, "line_type": "standard", "line": line, "logged_at": iso(logged if logged is not None else start - 3600),
            "actual": actual, "result": json.dumps({"source": src}) if actual is not None else None, "factors": json.dumps(f), "test": 2}


def closing_db(tmp, rows):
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
    """A prior closing row for match i (i days before NOW)."""
    t = NOW - (i + 1) * DAY
    r = {"event_id": f"hltv:{100 + i}", "match_slug": f"m{i}", "settle_slug": f"m{i}", "line": line, "lock_utc": iso(t)}
    r.update(kw)
    return r


def board_row(line=38.5, rid="u1", book="underdog", pid=77, nick="vargo", prop="kills", match="hltv:900", slug="tonight", **kw):
    r = {"id": rid, "book": book, "player_id": pid, "nick": nick, "player": nick, "prop": prop, "scope": "12", "line": line,
         "match_id": match, "match_slug": slug, "settle_slug": slug, "graded_at": iso(NOW - 600), "team_name": "Halcyon"}
    r.update(kw)
    return r


def run(tmp, board, picks=(), closing=None, write=True):
    if closing is not None:
        closing_db(tmp, closing)
    con = picks_db(tmp, picks)
    try:
        return clu.refresh({"underdog": [b for b in board if b.get("book", "underdog") == "underdog"],
                            "prizepicks": [b for b in board if b.get("book") == "prizepicks"]},
                           now=NOW, picks_con=con, closing_path=tmp / "closing_lines.db", write=write)
    finally:
        con.close()


def entry(x):
    return clu.get(x)


# ---------------------------------------------------------------------------------------------------- usual line
def test_usual_from_closing_excludes_current_event_unlocked_stale_and_alternates(data):
    prior = [crow(i, 30.5) for i in range(4)]
    prior += [crow(0, 99.5, event_id="hltv:900", match_slug="x", settle_slug="x"),         # the current match under its HLTV id
              crow(1, 99.5, event_id="other", match_slug="tonight", settle_slug="tonight"),  # ... and under its slug
              {"event_id": "hltv:555", "match_slug": "f", "settle_slug": "f", "line": 99.5, "lock_utc": iso(NOW + 3600)},   # not locked
              crow(5, 99.5, event_id="hltv:556", last_seen_at=iso(NOW - 6 * DAY - 3 * 3600)),          # stale: the tile drops it
              crow(6, 99.5, event_id="hltv:557", line_type="demon")]                                    # not a standard line
    run(data, [board_row()], closing=prior)
    b = entry(board_row())["block"]
    assert b["usual"] == 30.5 and b["n"] == 4 and b["basis"] == "closing" and b["dir"] == "above" and b["gap"] == 8.0


def test_namesakes_are_never_mixed_and_ids_join_by_match(data):
    picks = [pick("m0", NOW - DAY, 30.5, pid=77), pick("m1", NOW - 2 * DAY, 30.5, pid=88)]   # two players called vargo
    prior = [crow(i, 30.5) for i in range(3)]
    run(data, [board_row()], picks=picks, closing=prior)
    assert entry(board_row()) is None        # m0 joins to 77, m1 to 88, m2 has no join and the name is ambiguous: 1 event only


def test_pick_log_fallback_with_fewer_than_three_closings(data):
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5) for i in range(4)]
    picks.append(pick("p9", NOW - 9 * DAY, 99.5, logged=NOW - 9 * DAY + 60))    # first logged after its start: never a prior line
    run(data, [board_row()], picks=picks, closing=[crow(0, 30.5)])
    b = entry(board_row())["block"]
    assert b["basis"] == "pick_log" and b["usual"] == 30.5 and b["n"] == 4


# ---------------------------------------------------------------------------------------------------- reasons
def _prior_picks(**kw):
    return [pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, **kw) for i in range(4)]


def test_favourite_more_is_a_change_vs_the_usual_line_matches(data):
    picks = _prior_picks(p_team=0.45) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.70, logged=NOW - 600)]
    run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    b = entry(board_row())["block"]
    assert b["explained"] and b["reasons"][0]["code"] == "favourite_more"
    assert "70%" in b["reasons"][0]["text"] and "45%" in b["reasons"][0]["text"] and b["reasons"][0]["used"] is False


def test_small_change_or_wrong_way_gives_no_reason_and_counts_unexplained(data):
    picks = _prior_picks(p_team=0.65) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.40, logged=NOW - 600)]   # underdog: points down
    st = run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    b = entry(board_row())["block"]
    assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False
    assert st["moved"] == 1 and st["explained"] == 0
    doc = clu.admin_doc()
    assert doc["unexplained_rate"]["cs2"] == {"moved": 1, "unexplained": 1, "rate": 1.0}
    assert doc["latest_unexplained"][0]["row_id"] == "u1" and doc["latest_unexplained"][0]["basis"] == "closing"


def test_a_fact_logged_after_the_grade_is_never_used(data):
    picks = _prior_picks(p_team=0.45) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.80, logged=NOW + 60)]   # after "now"
    run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    assert entry(board_row())["block"]["reasons"] == []


def test_form_up_uses_hltv_settled_results_only(data):
    picks = [pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, actual=40.0) for i in range(3)]
    picks += [pick(f"b{i}", NOW - (i + 5) * DAY, 30.5, actual=10.0, src="bo3") for i in range(3)]   # BO3.gg results: never counted
    run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    r = entry(board_row())["block"]["reasons"]
    assert [x["code"] for x in r] == ["form_up"] and "Averaged 40 kills over his last 3 matches" in r[0]["text"] and "HLTV" in r[0]["text"]


def test_role_up_for_headshots_and_opponent_standin(data):
    picks = [pick(f"m{i}", NOW - (i + 1) * DAY, 10.5, prop="hs", snip=100) for i in range(4)]
    picks += [pick("tonight", NOW + 3 * 3600, 14.5, prop="hs", snip=0, logged=NOW - 600),
              pick("tonight", NOW + 3 * 3600, 20.5, pid=5, nick="subby", team="Norrland", opp="Halcyon", standin="Norrland", logged=NOW - 900)]
    x = board_row(line=14.5, prop="hs")
    run(data, [x], picks=picks, closing=[crow(i, 10.5, prop="hs") for i in range(4)])
    codes = [r["code"] for r in entry(x)["block"]["reasons"]]
    assert codes == ["role_up", "opponent_standin"]
    assert "subby as a stand-in for this match" in entry(x)["block"]["reasons"][1]["text"]


def test_slate_repriced_from_the_same_pass(data):
    board, closing, picks = [], [], []
    for k in range(6):
        nick = f"p{k}"
        board.append(board_row(line=34.5, rid=f"u{k}", pid=k + 1, nick=nick))
        closing += [crow(i, 30.5, player_key=nick, event_id=f"hltv:{k}{i}", match_slug=f"s{k}{i}", settle_slug=f"s{k}{i}") for i in range(3)]
    run(data, board, picks=picks, closing=closing)
    b = entry(board[0])["block"]
    assert b["reasons"][0]["code"] == "slate_repriced" and "5 other players" in b["reasons"][0]["text"]


def test_no_member_text_ever_hedges(data):
    picks = _prior_picks(p_team=0.45, actual=40.0) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.7, logged=NOW - 600)]
    run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    b = clu.card_block(board_row())
    texts = [b["headline"]] + [r["text"] for r in b["reasons"]]
    assert len(texts) == 3 and not any(card_grade_inputs.HEDGE.search(t) for t in texts)


# ---------------------------------------------------------------------------------------------------- card block
def test_card_block_only_for_the_same_line_and_matches_the_tile(data):
    run(data, [board_row()], closing=[crow(i, 30.5) for i in range(4)])
    assert clu.card_block(board_row(line=39.5)) is None                        # moved since the pass: nothing stale shown
    b = clu.card_block(board_row())
    assert b["headline"] == lu.headline(b, unit="kills") and "avg closing line, last 4" in b["headline"]
    tile = {"avg_closing_l10": 34.0, "closing_n_l10": 3, "closing_marks": [{"closing": 33.0}, {"closing": 34.0}, {"closing": 35.0}]}
    t = clu.card_block(board_row(), tile)
    assert t["usual"] == 34.0 and t["n"] == 3 and t["basis"] == "closing_tile" and t["dir"] == "above"   # one number on the card
    assert clu.card_block(board_row(), {"avg_closing_l10": 30.0, "closing_n_l10": 2,
                                        "closing_marks": [{"closing": 30.0}, {"closing": 30.0}]}) is None   # tile under 3 games: none
    same = {"avg_closing_l10": 30.5, "closing_n_l10": 4, "closing_marks": [{"closing": 30.5}] * 4}
    assert clu.card_block(board_row(), same)["basis"] == "closing"


def test_tile_path_rebuilds_reasons_against_the_tile_usual(data):
    picks = _prior_picks(p_team=0.45, actual=40.0) + [pick("tonight", NOW + 3 * 3600, 38.5, p_team=0.70, logged=NOW - 600)]
    run(data, [board_row()], picks=picks, closing=[crow(i, 30.5) for i in range(4)])
    tile = {"avg_closing_l10": 37.0, "closing_n_l10": 3, "closing_marks": [{"closing": 37.0}] * 3}
    b = clu.card_block(board_row(), tile)
    assert b["basis"] == "closing_tile" and b["dir"] is None and b["reasons"] == [] and b["headline"] is None   # 38.5 vs 37: not moved
    tile = {"avg_closing_l10": 34.0, "closing_n_l10": 3, "closing_marks": [{"closing": 34.0}] * 3}
    b = clu.card_block(board_row(), tile)
    codes = {r["code"]: r["text"] for r in b["reasons"]}
    assert b["dir"] == "above" and set(codes) == {"favourite_more", "form_up"}
    assert "vs his usual line 34" in codes["form_up"] and "his last 4 matches with a saved line" in codes["favourite_more"]
    assert next(r for r in b["reasons"] if r["code"] == "favourite_more")["as_of"] == iso(NOW - 600)


def test_pick_log_headline_does_not_claim_closing_lines(data):
    run(data, [board_row()], picks=[pick(f"p{i}", NOW - (i + 1) * DAY, 30.5) for i in range(3)])
    h = clu.card_block(board_row())["headline"]
    assert "closing" not in h and "last 3 lines before start" in h


# ---------------------------------------------------------------------------------------------------- side store
def test_side_store_is_insert_on_change_and_append_only(data):
    closing = [crow(i, 30.5) for i in range(4)]
    assert run(data, [board_row()], closing=closing)["side_written"] == 1
    assert run(data, [board_row()])["side_written"] == 0                        # same line, same codes: nothing new
    assert run(data, [board_row(line=36.5)])["side_written"] == 1                # a new line is a new row
    assert run(data, [board_row(line=31.5)])["side_written"] == 0                # not moved: never logged
    con = sqlite3.connect(str(data / "line_usual.db"))
    try:
        rows = con.execute("SELECT sport, key, event, line, dir, explained, basis FROM line_usual ORDER BY id").fetchall()
        assert rows == [("cs2", "77|kills|12|underdog|standard", "hltv:900", 38.5, "above", 0, "closing"),
                        ("cs2", "77|kills|12|underdog|standard", "hltv:900", 36.5, "above", 0, "closing")]
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE line_usual SET line = 1")
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("DELETE FROM line_usual")
    finally:
        con.close()


def test_flag_off_nothing(data, monkeypatch):
    run(data, [board_row()], closing=[crow(i, 30.5) for i in range(4)], write=False)
    monkeypatch.setenv(clu.FLAG, "0")
    assert clu.get(board_row()) is None and clu.card_block(board_row()) is None and clu.start(lambda: {}) is False
    assert not (data / "line_usual.db").exists()
    monkeypatch.delenv(clu.FLAG)
    assert clu.card_block(board_row()) is None and "SCOUT_LINE_USUAL" in server.DEFAULT_ON


# ---------------------------------------------------------------------------------------------------- integration: /line
def test_line_doc_carries_the_block_from_the_background_pass(env, monkeypatch):
    monkeypatch.setenv(clu.FLAG, "1")
    clu.reset()
    x = env.by("vargo")
    closing_db(env.tmp, [crow(i, 30.5, player_key="vargo") for i in range(5)])
    fresh()
    rows = {bk: list(server.graded_board(bk)["rows"]) for bk in ("underdog", "prizepicks")}
    st = clu.refresh(rows, now=NOW)
    assert st["rows"] >= 1
    fresh()
    s, doc = get(env, f"line?book=underdog&id={x['id']}")
    assert s == 200
    b = doc["line_vs_usual"]
    assert b["usual"] == 30.5 and b["n"] == 5 and b["dir"] == "above" and b["headline"].startswith("Line 38.5 is 8 kills above his usual 30.5")
    assert not card_grade_inputs.HEDGE.search(b["headline"])
    for k in ("side", "p", "grade", "units"):                                    # weight 0: the row the member sees is unchanged
        assert server.graded_board("underdog")["rows"][0].get(k) == next(r for r in rows["underdog"] if r["id"] == x["id"]).get(k)
    monkeypatch.setenv(clu.FLAG, "0")
    fresh()
    s, off = get(env, f"line?book=underdog&id={x['id']}")
    assert s == 200 and "line_vs_usual" not in off
    clu.reset()


def test_700_members_open_the_card_while_a_pass_runs(env, monkeypatch):
    """700 concurrent /line reads with the index populated and a refresh pass running at the same time: every answer 200 with the
    same block, one shared build per line (the lookup adds no read of its own)."""
    from concurrent.futures import ThreadPoolExecutor
    import threading
    monkeypatch.setenv(clu.FLAG, "1")
    clu.reset()
    x = env.by("vargo")
    closing_db(env.tmp, [crow(i, 30.5, player_key="vargo") for i in range(5)])
    fresh()
    rows = {bk: list(server.graded_board(bk)["rows"]) for bk in ("underdog", "prizepicks")}
    clu.refresh(rows, now=NOW)
    fresh()
    calls = [0]
    real = clu.card_block

    def counted(*a, **k):
        calls[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(clu, "card_block", counted)
    bg = threading.Thread(target=lambda: [clu.refresh(rows, now=NOW) for _ in range(3)])
    bg.start()
    with ThreadPoolExecutor(64) as ex:
        got = list(ex.map(lambda _: get(env, f"line?book=underdog&id={x['id']}"), range(700)))
    bg.join()
    assert all(s == 200 for s, _ in got)
    assert {json.dumps(d["line_vs_usual"], sort_keys=True) for _, d in got} == {json.dumps(got[0][1]["line_vs_usual"], sort_keys=True)}
    assert calls[0] <= 3                                                          # shared single flight: built once per LINE_TTL
    clu.reset()

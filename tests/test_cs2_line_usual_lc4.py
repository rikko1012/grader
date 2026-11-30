"""lc-4 (owner 2026-11-29 round 4, items 2, 3, 7, 8) for the CS2 usual line (cs2_line_usual.py) and the card's "Avg closing line"
tile (workspace_linehist.py): ONE eligible baseline for the tile and the usual line (void / rescheduled games left out of both);
the closing comparison excludes units whose own event was void / not played / re-listed, with a rule tag and a reason, keeping
the earlier records; coverage counts distinct prior GAMES per like-for-like key (never rows, revisions, books or markets); an
invalidated baseline is recomputed by a bounded warm read and the line recovers. Weight 0: no side, chance, letter, stake or
settlement is read or written here. Temporary databases and fixture rows only."""
import json
import sqlite3

import pytest

import closing_lines as cl
import cs2_line_usual as clu
import server
import workspace_api
import workspace_linehist as wl
from tests.test_cs2_line_usual import (DAY, NOW, _tile_env, board_row, block, closing_db, cold, crow, data, games, iso,  # noqa: F401
                                       lvu, pick, picks_db, run, series)
from tests.test_workspace_api import env, fresh, get  # noqa: F401


def _db(tmp):
    return sqlite3.connect(str(tmp / "line_usual.db"))


def _base_rows(tmp):
    con = _db(tmp)
    try:
        return con.execute("SELECT bkey, status, reason FROM line_usual_baseline ORDER BY id").fetchall()
    finally:
        con.close()


def _five():
    return [crow(i, 30.0 + i) for i in range(5)]                                         # tile avg 32.0 over hltv:100..104


def run_w(tmp, board, picks=(), closing=(), hist=None, warm=None, now=NOW, calls=None):
    """run() with a warm_fn: warm = {nick: live inputs} (None for a nick = the warm read finds nothing)."""
    closing_db(tmp, closing)
    con = picks_db(tmp, picks)

    def hist_fn(x):
        return (hist or {}).get(x["nick"])

    def warm_fn(x):
        if calls is not None:
            calls.append(x["id"])
        return (warm or {}).get(x["nick"])
    try:
        return clu.refresh({"underdog": [b for b in board if b.get("book", "underdog") == "underdog"],
                            "prizepicks": [b for b in board if b.get("book") == "prizepicks"]},
                           now=now, picks_con=con, closing_path=tmp / "closing_lines.db", hist_fn=hist_fn,
                           warm_fn=warm_fn if warm is not None or calls is not None else None)
    finally:
        con.close()


def _live_inp(closing, n=None):
    own = sorted(closing, key=lambda c: c["lock_utc"], reverse=True)
    return series([(c["event_id"].replace(":", "-"), 30.0) for c in own][:n], closing)


# ==================================================================================================== item 2: one eligible baseline
def test_eligible_l10_is_the_one_function_and_leaves_ineligible_games_out():
    inp = series(games(5), _five())
    every = wl.eligible_l10(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale)
    assert (every["avg"], every["n"], every["excluded"]) == (32.0, 5, [])
    one = wl.eligible_l10(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale,
                          ineligible=lambda k: "void" if k == "hltv:104" else None)
    assert (one["avg"], one["n"], one["events"], one["excluded"]) == (31.5, 4, ["hltv:100", "hltv:101", "hltv:102", "hltv:103"],
                                                                       [("hltv:104", "void")])
    marks = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale,
                             ineligible=lambda k: "void" if k == "hltv:104" else None)
    assert (marks["avg_l10"], marks["n_l10"], marks["eligible"], marks["excluded_l10"]) == (31.5, 4, True, 1)
    assert len(marks["marks"]) == 5                                                      # every game keeps its closing tick


def test_without_a_lookup_the_tile_is_exactly_as_before():
    """Flag off / no pass yet: closing_marks gives the pre-lc-4 keys and numbers (no "eligible" field)."""
    inp = series(games(12), [crow(i, 30.0 + i % 3) for i in range(12)] + [crow(12, 99.5, last_seen_at=iso(NOW - 13 * DAY - 3 * 3600))])
    m = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale)
    assert set(m) == {"marks", "avg_l10", "n_l10"}
    l10 = [30.0 + i % 3 for i in range(10)]
    assert (m["avg_l10"], m["n_l10"], len(m["marks"])) == (round(sum(l10) / 10, 2), 10, 12)


def test_a_void_game_leaves_both_the_tile_and_the_usual_line_and_the_card_shows_the_block(data):
    picks = [pick("m4", NOW - 5 * DAY, 34.0, status="void")]                             # his line on hltv:104 settled void
    st = run(data, [board_row()], closing=_five(), picks=picks)
    b = block(board_row())
    assert (b["usual"], b["n"]) == (31.5, 4)
    assert st["coverage"]["ineligible_events_excluded"]["void"] == 1
    assert st["coverage"]["usual_differs_from_tile"] == 0                                # the safety net does not fire
    inp = series(games(5), _five())
    tile = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=clu.tile_ineligible(board_row()))
    assert (tile["avg_l10"], tile["n_l10"]) == (31.5, 4)                                 # the card's tile: same games, same count
    assert clu.card_block(board_row(), {"avg_closing_l10": tile["avg_l10"], "closing_n_l10": tile["n_l10"]}) is not None
    # the guard stays as a safety net: a tile that still counted the void game (32.0 over 5) gets no block beside it
    assert clu.card_block(board_row(), {"avg_closing_l10": 32.0, "closing_n_l10": 5}) is None


def test_a_rescheduled_game_is_left_out_of_both(data):
    picks = [pick("m0", NOW - DAY, 30.0, status="settled", result={"source": "hltv", "schedule": {"relisted": ["x"], "decision": "settle"}})]
    st = run(data, [board_row()], closing=_five(), picks=picks)
    inp = series(games(5), _five())
    tile = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=clu.tile_ineligible(board_row()))
    assert (block(board_row())["usual"], block(board_row())["n"]) == (tile["avg_l10"], tile["n_l10"]) == (32.5, 4)
    assert st["coverage"]["usual_differs_from_tile"] == 0


def test_the_usual_line_is_dated_by_its_newest_eligible_game(data):
    closing = _five()
    inp = series(games(5), closing)
    for i, s in enumerate(inp["ser"]):
        s["date"] = f"2026-11-{19 - i:02d}"                                              # hltv:100 newest (Nov 19)
    run(data, [board_row()], closing=closing, picks=[pick("m0", NOW - DAY, 30.0, status="void")], hist={"vargo": inp})
    b = block(board_row())
    assert (b["n"], b["last"], b["first"]) == (4, "2026-11-18", "2026-11-15")            # never the void game's Nov 19


def test_tile_lookup_is_none_with_the_flag_off_or_before_a_pass(data, monkeypatch):
    assert clu.tile_ineligible(board_row()) is None                                      # no pass yet
    run(data, [board_row()], closing=_five())
    assert clu.tile_ineligible(board_row()) is not None
    monkeypatch.setenv(clu.FLAG, "0")
    assert clu.tile_ineligible(board_row()) is None and wl._ineligible_for(board_row()) is None


def _void_reader(monkeypatch, tmp, x, slug, start):
    fx = picks_db(tmp, [pick(slug, start, 30.5, pid=x.get("player_id"), nick=x.get("nick") or x.get("player"), prop=x["prop"],
                             status="void")])
    real = clu._read_picks

    def read(now, con=None):                                                             # one connection per read (any thread)
        c = sqlite3.connect(str(tmp / "fx_picks.db"))
        try:
            yield from real(now, c)
        finally:
            c.close()
    monkeypatch.setattr(clu, "_read_picks", read)
    return fx


def test_card_tile_and_block_agree_through_line_with_a_void_game(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    fx = _void_reader(monkeypatch, env.tmp, x, "m0", NOW - DAY)                          # hltv:0 (the newest game) settled void
    try:
        st = clu.refresh(rows, now=NOW, hist_fn=lambda r: workspace_api.line_usual_inputs(server, r))
        assert st["coverage"]["usual_differs_from_tile"] == 0
        s, doc = get(env, f"line?book=underdog&id={x['id']}")
        assert s == 200
        lh, item = doc["history"]["line_history"], lvu(doc)
        assert (lh["avg_closing_l10"], lh["closing_n_l10"], lh["closing_eligible"], lh["closing_excluded_l10"]) == (30.5, 5, True, 1)
        assert item is not None and (item["usual"], item["n"]) == (30.5, 5)              # one number, one count: the block shows
        assert item["usual_as_of"] == "2026-10-19"                                       # never the void game's date (Oct 20)
        assert len(lh["closing_marks"]) == 6                                             # the void game keeps its closing tick
    finally:
        fx.close()
        clu.reset()


def test_flag_off_the_card_tile_is_unchanged(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    fx = _void_reader(monkeypatch, env.tmp, x, "m0", NOW - DAY)
    try:
        clu.refresh(rows, now=NOW, hist_fn=lambda r: workspace_api.line_usual_inputs(server, r))
        monkeypatch.setenv(clu.FLAG, "0")
        s, doc = get(env, f"line?book=underdog&id={x['id']}")
        lh = doc["history"]["line_history"]
        assert s == 200 and (lh["avg_closing_l10"], lh["closing_n_l10"]) == (30.5, 6)
        assert "closing_eligible" not in lh and "closing_excluded_l10" not in lh
    finally:
        fx.close()
        clu.reset()


def test_hub_tile_label_says_eligible_only_when_the_server_applied_the_rule():
    from pathlib import Path
    js = (Path(server.__file__).parent / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert js.count("${lh.closing_eligible?'eligible ':''}") == 2                       # "last 5 eligible games" (tile + note)


# ==================================================================================================== item 3: closing comparison
def _cmp_setup(tmp, picks):
    x = board_row(side="More", graded_model="m1", start=iso(NOW + 3600))
    run(tmp, [x], closing=_five())
    closing = _five() + [{"event_id": "hltv:900", "match_slug": "tonight", "settle_slug": "tonight", "line": 39.5,
                          "lock_utc": iso(NOW + 3600), "ident": clu._cl_ident(dict(x, book="underdog")), "last_seen_at": iso(NOW + 3000),
                          "over_offered": 1, "under_offered": 1}]
    closing_db(tmp, closing)
    return x


def _report(tmp, picks, now):
    con = picks_db(tmp, picks)
    try:
        return clu.closing_report(now=now, closing_path=tmp / "closing_lines.db", write=True, picks_con=con)
    finally:
        con.close()


def _cmp_rows(tmp):
    con = _db(tmp)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM line_usual_compare ORDER BY id")]
    finally:
        con.close()


def test_a_unit_voided_after_its_comparison_is_excluded_and_the_original_record_is_kept(data):
    _cmp_setup(data, [])
    played = [pick("tonight", NOW + 3600, 38.5, status="settled", actual=40, result={"source": "hltv"})]
    doc = _report(data, played, NOW + 7200)
    assert doc["by_sport"]["cs2"]["available"] == 1 and doc["records_appended"] == 1 and doc["rule"] == clu.CMP_RULE
    voided = [pick("tonight", NOW + 3600, 38.5, status="void")]                          # a forfeit: settled void, no maps
    doc = _report(data, voided, NOW + 7800)
    sp = doc["by_sport"]["cs2"]
    assert sp["available"] == 0 and sp["excluded"]["void_no_maps"] == 1 and sp["excluded_total"] == 1
    assert sp["toward_side"]["n"] == 0                                                   # never in the movement statistics
    rows = _cmp_rows(data)
    assert [(r["status"], r["reason"], r["detail"]) for r in rows] == [("available", None, None),
                                                                       ("excluded", "ineligible_outcome", "void_no_maps")]
    assert rows[0]["closing"] == 39.5 and rows[1]["rule"] == clu.CMP_RULE and rows[1]["eligibility"] == "void"
    assert _report(data, voided, NOW + 8400)["records_appended"] == 0                    # unchanged: not appended again


@pytest.mark.parametrize("status,result,maps,detail", [
    ("void", None, '["Mirage"]', "void_maps_played"),
    ("settled", {"source": "hltv", "schedule": {"decision": "void"}}, None, "void_reschedule_window"),
    ("settled", {"source": "hltv", "schedule": {"relisted": ["2026-11-21T10:00:00Z"], "decision": "settle"}}, None, "rescheduled")])
def test_each_ineligible_outcome_has_its_own_recorded_reason(data, status, result, maps, detail):
    _cmp_setup(data, [])
    p = pick("tonight", NOW + 3600, 38.5, status=status, result=result)
    con = picks_db(data, [p])
    if maps:
        con.execute("ALTER TABLE picks ADD COLUMN actual_maps TEXT")
        con.execute("UPDATE picks SET actual_maps = ?", (maps,))
        con.commit()
    try:
        doc = clu.closing_report(now=NOW + 7200, closing_path=data / "closing_lines.db", write=True, picks_con=con)
    finally:
        con.close()
    assert doc["by_sport"]["cs2"]["excluded"][detail] == 1 and doc["by_sport"]["cs2"]["available"] == 0
    assert _cmp_rows(data)[-1]["detail"] == detail


def test_open_and_scored_units_stay_in_the_comparison(data):
    _cmp_setup(data, [])
    for st_ in ("open", "settled", "push"):
        doc = _report(data, [pick("tonight", NOW + 3600, 38.5, status=st_)], NOW + 7200)
        assert doc["by_sport"]["cs2"]["available"] == 1 and doc["by_sport"]["cs2"]["excluded_total"] == 0


def test_compare_table_from_before_lc4_gets_its_columns_added(data):
    con = _db(data)
    con.executescript(clu.SCHEMA)
    con.execute("INSERT INTO line_usual_compare (version, record, side_row_id, status) VALUES ('lu-1-cs2', 'closing_comparison', 999, 'available')")
    con.commit()
    con.close()
    clu.reset()
    _cmp_setup(data, [])
    _report(data, [pick("tonight", NOW + 3600, 38.5, status="void")], NOW + 7200)
    rows = _cmp_rows(data)
    assert rows[0]["side_row_id"] == 999 and rows[0]["rule"] is None                     # the original row, untouched
    assert rows[-1]["rule"] == clu.CMP_RULE


# ==================================================================================================== item 7: distinct games
def test_revisions_books_and_markets_of_one_game_count_once(data):
    """Two games, each with three closing revisions on Underdog plus PrizePicks and headshot rows for the same games: the kills
    key on Underdog has 2 distinct prior games - below the 3-game minimum, so no usual line (thresholds unchanged)."""
    closing = []
    for i in range(2):
        for r in range(3):                                                               # 3 revisions / relinked offers of one game
            closing.append(crow(i, 30.5 + r, ident=f"k{i}{r}", lock_utc=iso(NOW - (i + 1) * DAY - r * 60)))
        closing.append(crow(i, 31.5, ident=f"pp{i}", book="prizepicks"))                 # another book
        closing.append(crow(i, 12.5, ident=f"hs{i}", prop="hs"))                         # another market
    inp = series(games(2), closing)
    assert len(inp["closing"]) == 6                                                      # 6 Underdog kills rows, 2 games
    st = run(data, [board_row()], closing=closing, hist={"vargo": inp})
    assert block(board_row()) is None
    k = st["coverage"]["keys"]
    assert k["prior_games"] == {"0": 0, "1": 0, "2": 1, "3+": 0, "not_read": 0} and k["qualifying_keys"] == 0
    assert (k["closing_rows_of_counted_games"], k["distinct_games_counted"]) == (6, 2)
    assert st["coverage"]["without_usual"]["fewer_than_3_events"] == 1


def test_one_match_under_two_slugs_counts_once_on_the_pick_log_basis(data):
    """The pick-log basis (no tile games): a match logged under its BO3.gg slug and its hltv-<id> slug is ONE prior event."""
    closing = [crow(i, 30.5) for i in range(2)]                                          # joins m0 / m1 to hltv:100 / hltv:101
    picks = []
    for i in range(2):
        picks.append(pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, status="settled"))
        picks.append(pick(f"hltv-{100 + i}", NOW - (i + 1) * DAY, 30.5, status="settled", logged=NOW - (i + 1) * DAY - 1800))
    empty = {"ser": [], "mids": [], "closing": []}
    st = run(data, [board_row()], picks=picks, closing=closing, hist={"vargo": empty})
    assert block(board_row()) is None                                                    # 2 events, not 4
    assert st["coverage"]["keys"]["prior_games"]["2"] == 1
    third = picks + [pick("m2", NOW - 3 * DAY, 30.5, status="settled")]
    st = run(data, [board_row()], picks=third, closing=closing, hist={"vargo": empty})
    b = block(board_row())
    assert (b["basis"], b["n"]) == ("pick_log", 3) and st["coverage"]["keys"]["prior_games"]["3+"] == 1


def test_coverage_reports_players_keys_distribution_and_qualifying_lines(data):
    closing = [crow(i, 30.5) for i in range(4)] + [crow(i, 30.5, player_key="zeus") for i in range(2)]
    board = [board_row(), board_row(rid="u2", match="hltv:901", slug="later"),            # one key, two lines (two events)
             board_row(rid="u3", nick="zeus", pid=88), board_row(rid="u4", nick="cold", pid=99)]
    hist = {"vargo": _live_inp(closing[:4]), "zeus": series(games(2), closing[4:], player_key="zeus"), "cold": cold([])}
    st = run(data, board, closing=closing, hist=hist)
    k = st["coverage"]["keys"]
    assert (k["players"], k["keys"]) == (3, 3)
    assert k["prior_games"] == {"0": 0, "1": 0, "2": 1, "3+": 1, "not_read": 1}         # a cold key is not_read, never 0
    assert (k["qualifying_lines"], k["qualifying_keys"]) == (2, 1) and k["moved_lines"] == 2
    assert st["coverage"]["by_book"]["underdog"]["keys"]["players"] == 3
    assert "distinct prior games" in k["rule"]


# ==================================================================================================== item 8: recompute
def test_an_invalidated_stable_line_recovers_in_the_same_pass(data):
    closing = [crow(i, 30.5) for i in range(4)]
    run(data, [board_row()], closing=closing)                                            # a live tile -> a valid baseline
    newer = [crow(-1, 34.5, event_id="hltv:150", match_slug="n1", settle_slug="n1", lock_utc=iso(NOW + 3600))] + closing
    later = NOW + 2 * 3600
    # cold year: the baseline is invalidated (a newer game) and the warm read recomputes it from the year that has the new game
    st = run_w(data, [board_row()], closing=newer, hist={"vargo": cold(newer)}, warm={"vargo": _live_inp(newer)}, now=later)
    rc = st["coverage"]["recompute"]
    assert (rc["attempted"], rc["recovered"], rc["recovered_with_usual"], rc["still_pending"]) == (1, 1, 1, 0)
    b = block(board_row())
    assert (b["usual"], b["n"]) == (31.3, 5)                                             # the new game is in the usual line
    assert [r[1:] for r in _base_rows(data)] == [("valid", None), ("invalidated", "newer_event"), ("valid", None)]
    # the next cold passes serve the recomputed baseline: no second invalidation, no warm read
    calls = []
    for k in range(3):
        st = run_w(data, [board_row()], closing=newer, hist={"vargo": cold(newer)}, now=later + (k + 1) * 180, calls=calls)
        assert st["coverage"]["with_usual_by_source"]["baseline"] == 1 and calls == []
    assert len(_base_rows(data)) == 3


def test_a_forfeit_match_missing_from_the_series_does_not_re_invalidate(data):
    """lc-3 re-fired 'newer_event' on every cold pass for a prior match that has a closing row but no HLTV series entry (a forfeit,
    an unlisted match): the recomputed baseline was dropped again at once. lc-4 counts as newer only what it did not have live."""
    closing = [crow(i, 30.5) for i in range(4)]
    forfeit = [crow(-1, 99.5, event_id="hltv:151", match_slug="ff", settle_slug="ff", lock_utc=iso(NOW - 3600))]
    rows = forfeit + closing
    live = _live_inp(closing)                                                            # HLTV has no maps for hltv:151
    live["closing"] = series([], rows)["closing"]
    run(data, [board_row()], closing=rows, hist={"vargo": live})
    for k in range(4):
        st = run(data, [board_row()], closing=rows, hist={"vargo": cold(rows)}, now=NOW + (k + 1) * 180)
        assert st["coverage"]["with_usual_by_source"]["baseline"] == 1
    assert [r[1] for r in _base_rows(data)] == ["valid"]
    # the same baseline written by lc-3 (no "others") fired on it - the loop lc-4 removes
    rec = dict(clu._BASE["rows"][clu._bkey(board_row())])
    rec.pop("rule")
    store = clu._fold(NOW + 900, picks_db(data, []), data / "closing_lines.db", {77})
    assert clu._base_check(store, rec, board_row(), cold(rows)["closing"], NOW + 900) == "newer_event"


def test_recovery_within_n_passes_under_the_per_pass_bound(data, monkeypatch):
    monkeypatch.setattr(clu, "RECOMPUTE_MAX", 1)
    nicks = ("vargo", "zeus", "kyo")
    closing = [crow(i, 30.5, player_key=n, ident=f"{n}{i}") for n in nicks for i in range(4)]
    board = [board_row(rid=f"u{j}", nick=n, pid=70 + j) for j, n in enumerate(nicks)]
    hist = {n: {"cold": True, "closing": series([], [c for c in closing if c["player_key"] == n], player_key=n)["closing"]}
            for n in nicks}                                                              # the year is never cached
    warm = {n: series(games(4), [c for c in closing if c["player_key"] == n], player_key=n) for n in nicks}
    calls, seen = [], []
    for k in range(3):
        st = run_w(data, board, closing=closing, hist=hist, warm=warm, now=NOW + k * 180, calls=calls)
        rc = st["coverage"]["recompute"]
        assert rc["attempted"] <= 1                                                      # bounded per pass
        seen.append((st["coverage"]["with_usual"], rc["still_pending"], rc["capped"]))
    assert seen == [(1, 2, 2), (2, 1, 1), (3, 0, 0)] and len(calls) == 3                 # every line recovers within 3 passes
    assert st["coverage"]["recompute"]["since_start"]["recovered_with_usual"] == 3


def test_a_failed_warm_read_stays_pending_and_is_retried_later(data):
    closing = [crow(i, 30.5) for i in range(4)]
    calls = []
    st = run_w(data, [board_row()], closing=closing, hist={"vargo": cold(closing)}, warm={"vargo": None}, calls=calls)
    rc = st["coverage"]["recompute"]
    assert (rc["read_failed"], rc["still_pending"], rc["recovered"]) == (1, 1, 0) and clu.get(board_row()) is None
    run_w(data, [board_row()], closing=closing, hist={"vargo": cold(closing)}, warm={"vargo": None}, now=NOW + 180, calls=calls)
    assert len(calls) == 1                                                               # not before RETRY_S
    st = run_w(data, [board_row()], closing=closing, hist={"vargo": cold(closing)}, warm={"vargo": _live_inp(closing)},
               now=NOW + clu.RETRY_S + 1, calls=calls)
    assert len(calls) == 2 and st["coverage"]["recompute"]["recovered_with_usual"] == 1 and block(board_row())["usual"] == 30.5


def test_after_a_restart_an_invalidated_line_is_recomputed(data):
    closing = [crow(i, 30.5) for i in range(4)]
    run(data, [board_row()], closing=closing)
    newer = [crow(-1, 34.5, event_id="hltv:150", match_slug="n1", settle_slug="n1", lock_utc=iso(NOW + 3600))] + closing
    run(data, [board_row()], closing=newer, hist={"vargo": cold(newer)}, now=NOW + 2 * 3600)   # invalidated, no warm_fn
    assert clu.get(board_row()) is None
    clu.reset()                                                                          # restart: the invalidated row is not loaded
    st = run_w(data, [board_row()], closing=newer, hist={"vargo": cold(newer)}, warm={"vargo": _live_inp(newer)}, now=NOW + 3 * 3600)
    assert st["coverage"]["recompute"]["recovered_with_usual"] == 1 and block(board_row())["n"] == 5


def test_a_baseline_with_an_unmatched_recent_event_is_rechecked_hourly(data):
    """A prior match newer than the newest tile game but not in the HLTV year yet (scrape lag) is re-read at RECHECK_S: once HLTV
    lists it, the usual line includes it."""
    closing = [crow(i, 30.5) for i in range(4)]
    lag = [crow(-1, 34.5, event_id="hltv:150", match_slug="n1", settle_slug="n1", lock_utc=iso(NOW - 600))] + closing
    live = _live_inp(closing)
    live["closing"] = series([], lag)["closing"]
    for s in live["ser"]:
        s["date"] = "2026-11-18"
    run(data, [board_row()], closing=lag, hist={"vargo": live})
    assert clu._BASE["rows"][clu._bkey(board_row())]["recheck"] is True
    calls = []
    run_w(data, [board_row()], closing=lag, hist={"vargo": cold(lag)}, warm={"vargo": _live_inp(lag)}, now=NOW + 180, calls=calls)
    assert calls == ["u1"] and block(board_row())["n"] == 5                              # HLTV lists it now: recomputed
    run_w(data, [board_row()], closing=lag, hist={"vargo": cold(lag)}, warm={"vargo": _live_inp(lag)}, now=NOW + 360, calls=calls)
    assert calls == ["u1"]                                                               # no longer flagged / not before RECHECK_S


def test_admin_doc_carries_recompute_and_key_coverage(data):
    closing = [crow(i, 30.5) for i in range(4)]
    run(data, [board_row()], closing=closing)
    a = clu.admin_cached(ttl=0)
    latest = a["coverage"]["latest"]
    assert "recompute" in latest and "keys" in latest and latest["keys"]["qualifying_lines"] == 1
    assert "profit" not in json.dumps(a).lower() and "accuracy" not in json.dumps(latest).lower()


def test_real_warm_path_recovers_a_line_after_the_year_cache_expires(env, monkeypatch):
    """The production warm_fn (workspace_api.line_usual_inputs(warm=True): the card's shared HLTV-year read) after the ws_hist
    entries expired and the process restarted with no baseline to fall back on: the line recovers in that pass and the card shows it."""
    x, rows = _tile_env(env, monkeypatch)
    hist = lambda r: workspace_api.line_usual_inputs(server, r)                          # noqa: E731
    with server._RG:
        for k in [k for k in server._RESULTS if isinstance(k, tuple) and k and k[0] == "ws_hist"]:
            server._RESULTS.pop(k)
    clu.reset()
    for f in ("line_usual.db", "line_usual.db-wal", "line_usual.db-shm"):
        (env.tmp / f).unlink(missing_ok=True)                                            # no persisted baseline either
    st = clu.refresh(rows, now=NOW, hist_fn=hist)
    assert clu.get(x) is None and st["coverage"]["recompute"]["still_pending"] >= 1      # lc-3: blank until a member opens it
    clu.reset()
    st = clu.refresh(rows, now=NOW, hist_fn=hist, warm_fn=lambda r: workspace_api.line_usual_inputs(server, r, warm=True))
    rc = st["coverage"]["recompute"]
    assert rc["recovered_with_usual"] >= 1 and rc["attempted"] <= clu.RECOMPUTE_MAX
    s, doc = get(env, f"line?book=underdog&id={x['id']}")
    assert s == 200 and (lvu(doc)["usual"], lvu(doc)["n"]) == (30.5, 6)
    clu.reset()


def test_a_baseline_read_with_an_empty_series_is_not_re_invalidated(data):
    """No HLTV games in the year (the pick-log basis) but closing rows on file: the live read carries the closing rows
    (line_usual_inputs), so the cold passes after it see no 'newer' event."""
    closing = [crow(i, 30.5) for i in range(3)]
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(3)]
    live = {"ser": [], "mids": [], "closing": series([], closing)["closing"]}
    run(data, [board_row()], picks=picks, closing=closing, hist={"vargo": live})
    assert block(board_row())["basis"] == "pick_log"
    for k in range(4):
        st = run(data, [board_row()], picks=picks, closing=closing, hist={"vargo": cold(closing)}, now=NOW + (k + 1) * 180)
        assert st["coverage"]["with_usual_by_source"]["baseline"] == 1
    assert [r[1] for r in _base_rows(data)] == ["valid"]


def test_the_line_inputs_carry_closing_rows_even_with_an_empty_series(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    monkeypatch.setattr(workspace_api, "_history", lambda *a, **k: {"ser": [], "mids": []})
    got = workspace_api.line_usual_inputs(server, x)
    assert got["ser"] == [] and len(got["closing"]) == 6


def test_the_tile_lookup_is_none_for_a_player_outside_the_fold(data):
    run(data, [board_row()], closing=_five())
    assert clu.tile_ineligible(board_row()) is not None
    assert clu.tile_ineligible(board_row(pid=12345, nick="other")) is None              # nothing checked: no "eligible" label


def test_coverage_is_not_stored_again_for_equal_passes_after_a_recompute(data):
    closing = [crow(i, 30.5) for i in range(4)]
    run_w(data, [board_row()], closing=closing, hist={"vargo": cold(closing)}, warm={"vargo": _live_inp(closing)})
    for k in range(3):
        run_w(data, [board_row()], closing=closing, hist={"vargo": cold(closing)}, warm={"vargo": _live_inp(closing)},
              now=NOW + (k + 1) * 180)
    con = _db(data)
    try:
        n = con.execute("SELECT COUNT(*) FROM line_usual_coverage").fetchone()[0]
    finally:
        con.close()
    assert n == 2                                                                        # the recovery pass, then the steady state


def test_700_members_open_cards_while_the_pass_runs_warm_recomputes_with_a_void_game(env, monkeypatch):
    """700 concurrent /line reads while background passes run with the warm recompute (the year cache dropped before each) and a
    void prior game: every answer 200, one block (the eligible baseline), the tile's numbers equal to it."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    x, rows = _tile_env(env, monkeypatch)
    fx = _void_reader(monkeypatch, env.tmp, x, "m0", NOW - DAY)
    hist = lambda r: workspace_api.line_usual_inputs(server, r)                          # noqa: E731
    warm = lambda r: workspace_api.line_usual_inputs(server, r, warm=True)               # noqa: E731
    clu.refresh(rows, now=NOW, hist_fn=hist, warm_fn=warm)

    def passes():
        for k in range(3):
            with server._RG:
                for key in [key for key in server._RESULTS if isinstance(key, tuple) and key and key[0] == "ws_hist"]:
                    server._RESULTS.pop(key)
            clu.refresh(rows, now=NOW + (k + 1) * clu.RETRY_S, hist_fn=hist, warm_fn=warm)
    bg = __import__("threading").Thread(target=passes)
    bg.start()

    def one(_):
        for _try in range(5):
            try:
                return get(env, f"line?book=underdog&id={x['id']}")
            except (ConnectionResetError, ConnectionRefusedError):
                time.sleep(0.05)
        return get(env, f"line?book=underdog&id={x['id']}")
    try:
        with ThreadPoolExecutor(32) as ex:
            got = list(ex.map(one, range(700)))
        bg.join()
    finally:
        fx.close()
    assert all(s == 200 for s, _ in got)
    blocks = {json.dumps(lvu(d), sort_keys=True) for _, d in got}
    assert len(blocks) == 1 and lvu(got[0][1])["n"] == 5
    lh = got[0][1]["history"]["line_history"]
    assert (lh["avg_closing_l10"], lh["closing_n_l10"]) == (lvu(got[0][1])["usual"], lvu(got[0][1])["n"])
    clu.reset()

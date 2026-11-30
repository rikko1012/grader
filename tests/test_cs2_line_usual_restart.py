"""lc-3 (owner 2026-11-29 items 2, 3, 5) for the CS2 usual line (cs2_line_usual.py): baselines that survive a restart or a cold HLTV
year cache and are invalidated on each named trigger; prior events that were not completed (void / rescheduled / not scored) never
count; the usual-line records and the closing-comparison records are separate, with their own labels and timestamps. Weight 0."""
import json
import sqlite3

import pytest

import cs2_line_usual as clu
import server
import workspace_api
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


CLOSING = [crow(i, 30.5 + (i % 2)) for i in range(4)]      # usual 31.0 over hltv:100..103


def _live(tmp, **kw):
    return run(tmp, [board_row(**kw)], closing=CLOSING)


# ---------------------------------------------------------------------------------------------------- item 3: restart keeps coverage
def test_restart_with_a_cold_series_keeps_coverage_from_the_persisted_baseline(data):
    st = _live(data)
    live = block(board_row())
    assert st["coverage"]["with_usual"] == 1 and st["coverage"]["with_usual_by_source"]["series"] == 1
    assert [r[1] for r in _base_rows(data)] == ["valid"]
    clu.reset()                                                                          # a restart: memory gone, store kept
    st = run(data, [board_row()], closing=CLOSING, hist={"vargo": cold(CLOSING)})
    b = block(board_row())
    assert (b["usual"], b["n"], b["dir"], b["basis"]) == (live["usual"], live["n"], live["dir"], live["basis"])
    assert st["coverage"]["with_usual"] == 1 and st["coverage"]["with_usual_by_source"] == {"series": 0, "baseline": 1}
    assert st["baselines"]["loaded_on_start"] == 1 and st["side_written"] == 0           # same block: no new usual-line record
    assert clu.get(board_row())["src"] == "baseline" and clu.get(board_row())["baseline_at"] == iso(NOW).replace("+00:00", "Z")


def test_an_unchanged_baseline_is_not_appended_every_pass(data):
    for k in range(5):
        _live(data) if k == 0 else run(data, [board_row()], closing=CLOSING, now=NOW + k * 180)
    assert len(_base_rows(data)) == 1                                                    # bounded: re-confirmed in memory only
    run(data, [board_row()], closing=CLOSING, now=NOW + clu.BASELINE_MAX_S / 2 + 1)
    assert len(_base_rows(data)) == 2                                                    # stored confirmation refreshed (6 h)


def test_without_closing_rows_to_check_against_the_baseline_is_not_served(data):
    _live(data)
    clu.reset()
    st = run(data, [board_row()], closing=CLOSING, hist={"vargo": None})
    assert clu.get(board_row()) is None and st["coverage"]["detail"]["series_not_cached"] == 1
    assert [r[1] for r in _base_rows(data)] == ["valid"]                                 # not invalidated either


# ---------------------------------------------------------------------------------------------------- item 3: each invalidation trigger
def _cold_after(tmp, now=NOW, closing=CLOSING, picks=(), **kw):
    return run(tmp, [board_row(**kw)], closing=closing, picks=picks, hist={"vargo": cold(closing)}, now=now)


def _invalid(tmp, st, reason):
    assert clu.get(board_row()) is None
    assert st["coverage"]["detail"]["baseline_" + reason] == 1 and st["coverage"]["without_usual"]["no_history_source"] == 1
    assert _base_rows(tmp)[-1][1:] == ("invalidated", reason)
    assert st["side_written"] == 0                                                       # unknown is not "no usual line"


def test_invalidated_when_older_than_the_max_age(data):
    _live(data)
    st = _cold_after(data, now=NOW + clu.BASELINE_MAX_S - 60)
    assert block(board_row())["usual"] == 31.0                                           # inside the max age: served
    clu.reset()
    st = _cold_after(data, now=NOW + clu.BASELINE_MAX_S + 60)
    _invalid(data, st, "expired")


def test_invalidated_when_the_player_identity_changes(data):
    _live(data)
    st = _cold_after(data, team_name="Another Team")
    assert clu.get(board_row(team_name="Another Team")) is None
    assert st["coverage"]["detail"]["baseline_identity_changed"] == 1 and _base_rows(data)[-1][1:] == ("invalidated", "identity_changed")


def test_a_different_scope_book_or_line_type_never_uses_the_baseline(data):
    _live(data)
    st = run(data, [board_row(scope="1"), board_row(rid="p1", book="prizepicks"), board_row(rid="p2", book="prizepicks", odds_type="goblin")],
             closing=CLOSING, hist={"vargo": cold(CLOSING)})
    assert all(clu.get(r) is None for r in (board_row(scope="1"), board_row(rid="p1", book="prizepicks")))
    assert st["coverage"]["detail"]["series_not_cached"] == 2                            # no baseline under those keys
    assert st["coverage"]["without_usual"]["alternate_line"] == 1                        # a goblin line is never a usual line


def test_invalidated_when_a_tile_closing_row_changes(data):
    _live(data)
    changed = [dict(c) for c in CLOSING]
    changed[1]["line"] = 35.5                                                            # a corrected / relinked closing row
    st = _cold_after(data, closing=changed)
    _invalid(data, st, "tile_rows_changed")


def test_invalidated_when_a_newer_prior_event_started(data):
    _live(data)
    newer = CLOSING + [crow(-1, 29.5, event_id="hltv:150", lock_utc=iso(NOW + 3600))]  # a match after the baseline locked
    st = _cold_after(data, closing=newer, now=NOW + 2 * 3600)
    _invalid(data, st, "newer_event")


def test_invalidated_when_a_newer_pick_log_event_started(data):
    _live(data)
    st = _cold_after(data, picks=[pick("other-match", NOW + 3600, 30.5)], now=NOW + 2 * 3600)
    _invalid(data, st, "newer_event")


def test_invalidated_when_a_prior_event_settles_void(data):
    _live(data, )
    st = _cold_after(data, picks=[pick("m1", NOW - 2 * DAY, 30.5, status="void")])
    _invalid(data, st, "settlement_changed")


def test_the_current_event_and_future_events_never_invalidate(data):
    _live(data)
    st = _cold_after(data, picks=[pick("tonight", NOW + 3 * 3600, 30.5), pick("later", NOW + 2 * DAY, 30.5)])
    assert block(board_row())["usual"] == 31.0 and st["coverage"]["with_usual_by_source"]["baseline"] == 1


def test_a_live_series_after_an_invalidation_stores_a_fresh_baseline(data):
    _live(data)
    _cold_after(data, now=NOW + clu.BASELINE_MAX_S + 60)
    run(data, [board_row()], closing=CLOSING, now=NOW + clu.BASELINE_MAX_S + 120)
    assert [r[1] for r in _base_rows(data)] == ["valid", "invalidated", "valid"]


def test_baseline_store_is_append_only(data):
    _live(data)
    con = _db(data)
    try:
        for q in ("UPDATE line_usual_baseline SET status = 'x'", "DELETE FROM line_usual_baseline",
                  "UPDATE line_usual_coverage SET at = 'x'", "DELETE FROM line_usual_coverage"):
            with pytest.raises(sqlite3.DatabaseError):
                con.execute(q)
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------------- item 3: coverage persists
def test_coverage_is_stored_on_change_and_reloaded_after_a_restart(data):
    _live(data)
    run(data, [board_row()], closing=CLOSING, now=NOW + 180)                             # equal numbers: not stored again
    con = _db(data)
    try:
        assert con.execute("SELECT COUNT(*) FROM line_usual_coverage").fetchone()[0] == 1
    finally:
        con.close()
    clu.reset()
    run(data, [board_row()], closing=CLOSING, hist={"vargo": cold(CLOSING)}, now=NOW + 360)
    passes = clu.admin_cached(ttl=0)["coverage"]["passes"]
    assert passes[0]["restored"] is True and passes[0]["with_usual"] == 1
    assert passes[-1].get("restored") is None and passes[-1]["with_usual_by_source"]["baseline"] == 1
    assert len(passes) <= clu.COVERAGE_KEEP


# ---------------------------------------------------------------------------------------------------- item 2: eligibility
@pytest.mark.parametrize("status,decision,relisted,code", [
    ("void", None, None, "void"), ("settled", "void", None, "void"), ("settled", "settle", 1, "rescheduled"),
    ("settled", None, 0, "played"), ("push", None, None, "played"), ("open", None, None, "open"), (None, None, None, "open")])
def test_settlement_code_exact_rules(status, decision, relisted, code):
    assert clu.settlement_code(status, decision, relisted) == code


def _five():
    return [crow(i, 30.0 + i) for i in range(5)]                                         # tile avg 32.0 over 5 games


def test_a_void_tile_game_is_left_out_and_a_tile_that_still_counts_it_shows_no_block(data):
    closing = _five()
    picks = [pick("m4", NOW - 5 * DAY, 34.0, status="void")]                             # his line on hltv:104 settled void
    st = run(data, [board_row()], closing=closing, picks=picks)
    b = block(board_row())
    assert (b["usual"], b["n"]) == (31.5, 4)                                             # 30, 31, 32, 33 - the original rows kept
    assert st["coverage"]["ineligible_events_excluded"]["void"] == 1 and st["coverage"]["usual_differs_from_tile"] == 0
    # lc-4: the card's tile leaves the void game out too (tests/test_cs2_line_usual_lc4.py); the guard stays as a safety net - a
    # tile that still averaged all 5 (32.0) would get no block beside it
    assert clu.card_block(board_row(), {"avg_closing_l10": 32.0, "closing_n_l10": 5}) is None
    con = _db(data)
    try:
        ev, ex = con.execute("SELECT usual_events, excluded_events FROM line_usual ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        con.close()
    assert ex == "hltv:104:void" and "hltv:104" not in ev.split(",")


def test_a_rescheduled_tile_game_is_left_out(data):
    picks = [pick("m0", NOW - DAY, 30.0, status="settled", result={"source": "hltv", "schedule": {"relisted": ["x"], "decision": "settle"}})]
    st = run(data, [board_row()], closing=_five(), picks=picks)
    assert (block(board_row())["usual"], block(board_row())["n"]) == (32.5, 4)
    assert st["coverage"]["ineligible_events_excluded"]["rescheduled"] == 1


def test_open_and_played_tile_games_count_and_the_number_is_the_tile(data):
    picks = [pick("m0", NOW - DAY, 30.0, status="open"), pick("m1", NOW - 2 * DAY, 31.0, status="settled")]
    run(data, [board_row()], closing=_five(), picks=picks)
    assert (block(board_row())["usual"], block(board_row())["n"]) == (32.0, 5)           # HLTV-played: counts
    assert clu.card_block(board_row(), {"avg_closing_l10": 32.0, "closing_n_l10": 5}) is not None


def test_ineligible_games_below_three_events_give_no_usual_line(data):
    closing = [crow(i, 30.5) for i in range(3)]
    st = run(data, [board_row()], closing=closing, picks=[pick("m0", NOW - DAY, 30.5, status="void")])
    assert block(board_row()) is None
    assert st["coverage"]["detail"]["after_ineligible_excluded"] == 1 and st["coverage"]["without_usual"]["fewer_than_3_events"] == 1


def test_pick_log_basis_counts_scored_events_only(data):
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(3)]
    picks += [pick("v", NOW - 5 * DAY, 99.5, status="void"), pick("o", NOW - 6 * DAY, 99.5, status="open"),
              pick("r", NOW - 7 * DAY, 99.5, status="settled", result={"schedule": {"relisted": ["t"]}})]
    st = run(data, [board_row()], picks=picks, hist={"vargo": series(games(4))})
    b = block(board_row())
    assert (b["basis"], b["usual"], b["n"]) == ("pick_log", 30.5, 3)
    assert st["coverage"]["ineligible_events_excluded"] == {"void": 1, "rescheduled": 1, "open": 1, "unverified_sides": 0,
                                                            "other_side_category": 0}
    run(data, [board_row()], picks=picks[1:], hist={"vargo": series(games(4))})          # 2 scored events left: no usual line
    assert block(board_row()) is None


def test_the_closing_rows_themselves_are_never_changed(data):
    closing = _five()
    run(data, [board_row()], closing=closing, picks=[pick("m4", NOW - 5 * DAY, 34.0, status="void")])
    con = sqlite3.connect(str(data / "closing_lines.db"))
    try:
        assert con.execute("SELECT COUNT(*) FROM closing_lines").fetchone()[0] == 5
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------------- item 5: two separate records
def test_usual_line_and_closing_comparison_have_separate_records_labels_and_timestamps(data):
    x = board_row(side="More", graded_model="m1", start=iso(NOW + 3600))
    run(data, [x], closing=CLOSING)
    con = _db(data)
    try:
        rec, bat, bsrc = con.execute("SELECT record, baseline_at, baseline_src FROM line_usual").fetchone()
    finally:
        con.close()
    assert (rec, bsrc) == ("usual_line", "series") and bat
    closing = CLOSING + [{"event_id": "hltv:900", "match_slug": "tonight", "settle_slug": "tonight", "line": 39.5,
                          "lock_utc": iso(NOW + 3600), "ident": clu._cl_ident(dict(x, book="underdog")), "last_seen_at": iso(NOW + 3000)}]
    closing_db(data, closing)
    doc = clu.closing_report(now=NOW + 7200, closing_path=data / "closing_lines.db", write=True)
    assert doc["record"] == "closing_comparison" and doc["records_appended"] == 1
    again = clu.closing_report(now=NOW + 7800, closing_path=data / "closing_lines.db", write=True)
    assert again["records_appended"] == 0                                                 # unchanged result: not appended
    con = _db(data)
    con.row_factory = sqlite3.Row
    try:
        c = dict(con.execute("SELECT * FROM line_usual_compare").fetchone())
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("DELETE FROM line_usual_compare")
    finally:
        con.close()
    assert c["record"] == "closing_comparison" and c["status"] == "available" and c["closing"] == 39.5 and c["line_at_grade"] == 38.5
    assert c["closing_last_seen_at"] and c["compared_at"] and c["side_row_at"] and c["lock_at"]
    a = clu.admin_cached(ttl=0)
    assert a["usual_line"]["label"] == clu.USUAL_LABEL and a["usual_line"]["record"] == "usual_line"
    assert clu.USUAL_LABEL != clu.CLOSE_LABEL and "prior games' closing lines" in clu.USUAL_LABEL
    assert "original line versus this event's closing line" in clu.CLOSE_LABEL
    assert "profit" not in json.dumps(a).lower()


def test_a_not_started_unit_is_not_recorded(data):
    run(data, [board_row(side="More", graded_model="m1")], closing=CLOSING)
    doc = clu.closing_report(now=NOW, closing_path=data / "closing_lines.db", write=True)
    assert doc["records_appended"] == 0 and doc["by_sport"]["cs2"]["unavailable"]["event_not_started"] == 1


# ---------------------------------------------------------------------------------------------------- integration: cold ws_hist
def test_card_keeps_its_block_after_the_hltv_year_cache_expires(env, monkeypatch):
    x, rows = _tile_env(env, monkeypatch)
    hist = lambda r: workspace_api.line_usual_inputs(server, r)                          # noqa: E731
    st = clu.refresh(rows, now=NOW, hist_fn=hist)
    with_live = st["coverage"]["with_usual"]
    assert with_live >= 1
    with server._RG:                                                                     # the 600 s ws_hist entries expire
        for k in [k for k in server._RESULTS if isinstance(k, tuple) and k and k[0] == "ws_hist"]:
            server._RESULTS.pop(k)
    clu.reset()                                                                          # and the process restarted
    st = clu.refresh(rows, now=NOW + 300, hist_fn=hist)
    assert st["coverage"]["with_usual"] == with_live and st["coverage"]["with_usual_by_source"]["baseline"] == with_live
    s, doc = get(env, f"line?book=underdog&id={x['id']}")                                # the card re-reads its year
    assert s == 200 and lvu(doc) and (lvu(doc)["usual"], lvu(doc)["n"]) == (30.5, 6)
    clu.reset()


# ---------------------------------------------------------------------------------------------------- review follow-ups
def test_a_pick_log_baseline_restores_on_a_cold_pass_with_real_dates(data):
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled") for i in range(3)]
    empty = {"ser": [], "mids": [], "closing": []}                                       # no tile games: the pick-log basis
    run(data, [board_row()], picks=picks, hist={"vargo": empty})
    assert block(board_row())["basis"] == "pick_log"
    clu.reset()
    st = run(data, [board_row()], picks=picks, hist={"vargo": cold([])})
    b = block(board_row())
    assert (b["basis"], b["usual"], b["n"]) == ("pick_log", 30.5, 3)
    assert st["coverage"]["with_usual_by_source"]["baseline"] == 1 and st["coverage"]["with_usual_by_basis"]["pick_log"] == 1
    st = run(data, [board_row()], picks=picks + [pick("p9", NOW + 600, 30.5)], hist={"vargo": cold([])}, now=NOW + 3600)
    assert st["coverage"]["detail"]["baseline_newer_event"] == 1                         # a match he started since


def test_a_tile_game_settling_open_to_played_does_not_invalidate(data):
    run(data, [board_row()], closing=CLOSING, picks=[pick("m1", NOW - 2 * DAY, 30.5, status="open")])
    st = _cold_after(data, picks=[pick("m1", NOW - 2 * DAY, 30.5, status="settled")])
    assert block(board_row())["usual"] == 31.0 and st["coverage"]["with_usual_by_source"]["baseline"] == 1


def test_a_pass_runs_on_a_side_store_from_before_lc3(data):
    con = _db(data)
    con.executescript("""CREATE TABLE line_usual (id INTEGER PRIMARY KEY, version TEXT, sport TEXT, key TEXT, event TEXT, line REAL,
        usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, basis TEXT, book TEXT, row_id TEXT, graded_at TEXT,
        start TEXT, at TEXT);
        INSERT INTO line_usual (version, sport, key, event, line, usual, n) VALUES ('lu-1-cs2', 'cs2', 'old', 'hltv:1', 20.5, 22.0, 4);""")
    con.commit()
    con.close()
    clu.reset()
    st = _live(data)
    assert st["side_written"] == 1 and st["coverage"]["with_usual"] == 1
    con = _db(data)
    try:
        assert con.execute("SELECT key, record FROM line_usual ORDER BY id").fetchall() == [("old", None), (clu._side_key(board_row()), "usual_line")]
        assert con.execute("SELECT COUNT(*) FROM line_usual_baseline").fetchone()[0] == 1
    finally:
        con.close()
    a = clu.admin_cached(ttl=0)
    assert a["usual_line"]["baselines"]["held"] == 1 and "error" not in a

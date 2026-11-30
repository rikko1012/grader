"""r5 (owner 2026-11-30): settlement corrections reach the CS2 usual line at ANY age - interrupted runs, restart / resume,
duplicate corrections and every downstream cache - exactly once per consumer, with every earlier revision kept.

How CS2 sees a correction (cs2_line_usual): picklog applies a correction in place on picks.status / result; the lu-1 fold
re-reads the pick log of the last WINDOW_D days in full every FOLD_S (no 4-day re-check window exists), and a tile game that
locked before that window has its own pick-log rows read by slug (_late_fill). Consumers: the side store (append on change),
the persisted baselines (settlement_changed), the card's tile / block / L10 vs closing (one published lookup) and the admin
reports. Every name and number is a TEST FIXTURE."""
import sqlite3

import pytest

import closing_lines as cl
import cs2_line_usual as clu
import workspace_linehist as wl
from tests.test_cs2_line_usual import (DAY, NOW, board_row, block, closing_db, cold, crow, data, pick, picks_db, run,  # noqa: F401
                                       series)


def _rows(tmp, table="line_usual", cols="n, usual, excluded_events"):
    con = sqlite3.connect(str(tmp / "line_usual.db"))
    try:
        return con.execute(f"SELECT {cols} FROM {table} ORDER BY id").fetchall()
    finally:
        con.close()


def _world(age_days):
    """Four prior games; the oldest locked age_days ago (hltv:<100 + age - 1>, slug m<age - 1>)."""
    old = age_days - 1
    closing = [crow(0, 30.0), crow(1, 31.0), crow(2, 32.0), crow(old, 40.0)]
    played = [pick(f"m{old}", NOW - age_days * DAY, 40.0, status="settled", actual=41, result={"source": "hltv"})]
    voided = [pick(f"m{old}", NOW - age_days * DAY, 40.0, status="void")]
    return closing, played, voided, f"hltv:{100 + old}"


def _card_tile(x, closing):
    """The card's own tile path with the published pass's lookup (workspace_linehist.block -> closing_marks)."""
    inp = series([(c["event_id"].replace(":", "-"), 35.0) for c in closing], closing)
    look = wl.sided(x, inp["closing"], clu.tile_ineligible(x), stale=cl.is_stale)
    m = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=look)
    l10 = cl.l10_vs_closing(inp["ser"], inp["mids"], inp["closing"], notes=False, ineligible=look)
    return m["avg_l10"], m["n_l10"], l10["n"]


@pytest.mark.parametrize("age", [5, 20, 60, 120])
def test_a_correction_at_any_age_reaches_every_consumer_exactly_once(data, age):
    closing, played, voided, key = _world(age)
    run(data, [board_row()], closing=closing, picks=played)
    assert (block(board_row())["usual"], block(board_row())["n"]) == (33.25, 4)
    assert _card_tile(board_row(), closing) == (33.25, 4, 4)
    st = run(data, [board_row()], closing=closing, picks=voided, now=NOW + 300)          # corrected to void (a forfeit), days later
    b = block(board_row())
    assert (b["usual"], b["n"]) == (31.0, 3)
    assert _card_tile(board_row(), closing) == (31.0, 3, 3)                                # tile == block == L10 vs closing
    rows = _rows(data)
    assert rows == [(4, 33.25, None), (3, 31.0, f"{key}:void")]                            # the earlier revision is kept
    if age > clu.WINDOW_D:
        assert st["coverage"]["settlement_read"]["late_games"]["games"] == 1               # read by slug, outside the fold window
    # the same correction seen again (a duplicate / re-applied correction): nothing appended
    for k in range(2):
        st = run(data, [board_row()], closing=closing, picks=voided, now=NOW + 600 + k)
        assert st["side_written"] == 0
    assert len(_rows(data)) == 2


def test_an_interrupted_pass_keeps_the_last_index_and_the_next_pass_appends_once(data, monkeypatch):
    closing, played, voided, _ = _world(20)
    run(data, [board_row()], closing=closing, picks=played)
    real = clu._write

    def boom(rows):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(clu, "_write", boom)
    st = run(data, [board_row()], closing=closing, picks=voided, now=NOW + 300)
    assert st.get("error") and block(board_row())["n"] == 4                                 # card and store never part
    monkeypatch.setattr(clu, "_write", real)
    st = run(data, [board_row()], closing=closing, picks=voided, now=NOW + 600)
    assert st["side_written"] == 1 and block(board_row())["n"] == 3 and len(_rows(data)) == 2


def test_a_correction_made_while_the_process_was_down_invalidates_the_baseline_once(data):
    closing, played, voided, _ = _world(20)
    run(data, [board_row()], closing=closing, picks=played)                                 # live: baseline stored
    clu.reset()                                                                             # restart: memory gone, store kept
    run(data, [board_row()], closing=closing, picks=voided, hist={"vargo": cold(closing)}, now=NOW + 300)
    assert block(board_row()) is None                                                        # never the stale 4-game baseline
    inv = [r for r in _rows(data, "line_usual_baseline", "status, reason") if r[0] == "invalidated"]
    assert inv == [("invalidated", "settlement_changed")]
    run(data, [board_row()], closing=closing, picks=voided, hist={"vargo": cold(closing)}, now=NOW + 600)
    assert [r for r in _rows(data, "line_usual_baseline", "status, reason") if r[0] == "invalidated"] == inv   # once
    run(data, [board_row()], closing=closing, picks=voided, now=NOW + 900)                  # the year read again: resumes
    assert block(board_row())["n"] == 3


def test_the_folded_pick_log_is_rebuilt_within_fold_s_and_the_admin_cache_within_its_ttl(data, monkeypatch):
    import picklog
    closing, played, voided, _ = _world(20)
    closing_db(data, closing)
    picks_db(data, played).close()
    monkeypatch.setattr(picklog, "DB", data / "fx_picks.db")
    monkeypatch.setattr(picklog, "_read_db", lambda: sqlite3.connect(str(data / "fx_picks.db")))

    def hist(x):
        return series([(c["event_id"].replace(":", "-"), 35.0) for c in closing], closing)
    clu.refresh({"underdog": [board_row()]}, now=NOW, hist_fn=hist)
    assert block(board_row())["n"] == 4
    doc = clu.admin_cached(ttl=3600)
    picks_db(data, voided).close()                                                          # the correction lands
    clu.refresh({"underdog": [board_row()]}, now=NOW + 60, hist_fn=hist)
    assert block(board_row())["n"] == 4                                                      # the fold is cached (FOLD_S)
    clu.refresh({"underdog": [board_row()]}, now=NOW + clu.FOLD_S + 1, hist_fn=hist)
    assert block(board_row())["n"] == 3                                                      # seen within FOLD_S
    assert clu.admin_cached(ttl=3600)["rows_total"] == doc["rows_total"] == 1               # the admin copy is cached ...
    assert clu.admin_cached(ttl=0)["rows_total"] == 2                                       # ... and rebuilt after its ttl


def test_the_closing_comparison_records_a_correction_once_and_keeps_the_first_record(data):
    from tests.test_cs2_line_usual_lc4 import _cmp_rows, _cmp_setup, _report
    _cmp_setup(data, [])
    played = [pick("tonight", NOW + 3600, 38.5, status="settled", actual=40, result={"source": "hltv"})]
    voided = [pick("tonight", NOW + 3600, 38.5, status="void")]
    assert _report(data, played, NOW + 7200)["records_appended"] == 1
    assert _report(data, voided, NOW + 5 * DAY)["records_appended"] == 1                   # corrected five days later
    assert _report(data, voided, NOW + 6 * DAY)["records_appended"] == 0                   # duplicate: nothing
    assert [(r["status"], r["detail"]) for r in _cmp_rows(data)] == [("available", None), ("excluded", "void_no_maps")]


def test_a_correction_back_to_played_beyond_the_fold_window_restores_the_game_once(data):
    closing, played, voided, key = _world(120)
    run(data, [board_row()], closing=closing, picks=voided)                                # first read: void (out)
    assert (block(board_row())["usual"], block(board_row())["n"]) == (31.0, 3)
    run(data, [board_row()], closing=closing, picks=played, now=NOW + 300)                 # corrected: the series was played
    assert (block(board_row())["usual"], block(board_row())["n"]) == (33.25, 4)
    assert _card_tile(board_row(), closing) == (33.25, 4, 4)
    run(data, [board_row()], closing=closing, picks=played, now=NOW + 600)                 # seen again: nothing appended
    assert _rows(data) == [(3, 31.0, f"{key}:void"), (4, 33.25, None)]


def test_the_late_read_cap_keeps_earlier_reads_and_rotates_to_unread_games(data, monkeypatch):
    """Past LATE_MAX known old games the reads rotate: a game read on an earlier fold keeps its read (never back to unread),
    a never-read game is read first, and a correction is seen once its game is read again (LATE_REREAD_S)."""
    monkeypatch.setattr(clu, "LATE_MAX", 1)
    # two players, each with one tile game older than the fold window (both void)
    pa = dict(board_row(), id="a1")
    pb = board_row(rid="b1", pid=78, nick="brisk")
    closing = [crow(0, 30.0), crow(1, 31.0), crow(2, 32.0), crow(119, 40.0)]
    closing += [crow(i, line, player_key="brisk") | {"event_id": f"hltv:{300 + i}", "match_slug": f"b{i}", "settle_slug": f"b{i}"}
                for i, line in ((0, 20.0), (1, 21.0), (2, 22.0), (119, 30.0))]
    voided = [pick("m119", NOW - 120 * DAY, 40.0, status="void"),
              pick("b119", NOW - 120 * DAY, 30.0, pid=78, nick="brisk", status="void")]
    st = run(data, [pa, pb], closing=closing, picks=voided)
    lg = st["coverage"]["settlement_read"]["late_games"]
    assert (lg["games"], lg["capped"], lg["unread"]) == (1, 1, 1)                         # one read, one left for a later fold
    assert block(pa)["n"] == 3 and block(pb)["n"] == 4                                     # brisk's old game not read yet
    st = run(data, [pa, pb], closing=closing, picks=voided, now=NOW + 300)
    lg = st["coverage"]["settlement_read"]["late_games"]
    assert (lg["games"], lg["kept"], lg["unread"]) == (1, 1, 0)                           # vargo's kept read, brisk's read now
    assert block(pa)["n"] == 3 and block(pb)["n"] == 3
    played = [pick("m119", NOW - 120 * DAY, 40.0, status="settled", actual=41, result={"source": "hltv"})] + voided[1:]
    run(data, [pa, pb], closing=closing, picks=played, now=NOW + 600)                      # vargo corrected: read not due yet
    assert block(pa)["n"] == 3
    st = run(data, [pa, pb], closing=closing, picks=played, now=NOW + clu.LATE_REREAD_S + 1)
    assert block(pa)["n"] == 4 and block(pb)["n"] == 3                                     # due again: the correction counts
    assert st["coverage"]["settlement_read"]["late_games"]["unread"] == 0

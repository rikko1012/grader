"""lu-1 CS2, lx-2 amendment 1 (cs2_line_usual.py): each side row is tied to the exact forecast revision and its ORIGINAL side; the
closing comparison ("line movement after the grade, relative to the original side") uses only the verified pre-lock closing line of
the same book / event / player / stat / maps / standard variant and says "unavailable" (with a reason) instead of zero movement;
coverage per pass puts every board line in exactly one bucket; the admin route is cached and never computes the comparison.
Temporary databases and fixture rows only; nothing here reaches the network."""
import json
import re
import sqlite3
import time

import pytest

import closing_lines as cl
import cs2_line_usual as clu
from tests.test_cs2_line_usual import (DAY, NOW, PICK_COLS, _closing4, board_row, closing_db, crow, data, iso, pick,  # noqa: F401
                                       run, series, games)

REV_PICK_COLS = PICK_COLS + ("pick", "model_version", "on_board")
MV = "perf-cm2-test"
LOCK = NOW + 3 * 3600
IDENT = "cs2|underdog|hltv:900|vargo|kills|12|standard"


def rev_picks_db(tmp, rows, forecasts=()):
    """A pick log with the revision columns and a forecasts table (rows: pick dicts + pick / model_version / on_board)."""
    con = sqlite3.connect(str(tmp / "fx_rev_picks.db"))
    con.execute("DROP TABLE IF EXISTS picks")
    con.execute("DROP TABLE IF EXISTS forecasts")
    con.execute(f"CREATE TABLE picks (id INTEGER PRIMARY KEY, {', '.join(REV_PICK_COLS)})")
    con.execute("CREATE TABLE forecasts (id INTEGER PRIMARY KEY, pick_id INTEGER, kind TEXT, logged_at TEXT, line REAL, pick TEXT, "
                "model_version TEXT)")
    for r in rows:
        con.execute(f"INSERT INTO picks ({', '.join(REV_PICK_COLS)}) VALUES ({', '.join('?' * len(REV_PICK_COLS))})",
                    tuple(r.get(c) for c in REV_PICK_COLS))
    for f in forecasts:
        con.execute("INSERT INTO forecasts (pick_id, kind, logged_at, line, pick, model_version) VALUES (?,?,?,?,?,?)", f)
    con.commit()
    return con


def rev_run(tmp, board, picks=(), forecasts=(), closing=(), seen=None, now=NOW):
    closing_db(tmp, closing or _closing4())
    con = rev_picks_db(tmp, picks, forecasts)
    own = closing or _closing4()

    def hist_fn(x):
        return series([(c["event_id"].replace(":", "-"), 30.0) for c in sorted(own, key=lambda c: c["lock_utc"], reverse=True)], own)
    try:
        return clu.refresh({"underdog": board, "prizepicks": []}, now=now, picks_con=con, closing_path=tmp / "closing_lines.db",
                           hist_fn=hist_fn, seen=seen if seen is not None else {"underdog": now - 3})
    finally:
        con.close()


def side_dicts(tmp):
    con = sqlite3.connect(str(tmp / "line_usual.db"))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM line_usual ORDER BY id")]
    finally:
        con.close()


def graded(line=38.5, side="More", **kw):
    kw.setdefault("graded_model", MV)
    return board_row(line=line, side=side, lock_at=iso(LOCK), **kw)


def tonight_pick(line=38.5, side="More", **kw):
    return dict(pick("tonight", LOCK, line, logged=NOW - 500, **kw), pick=side, model_version=MV, on_board=2)


# ---------------------------------------------------------------------------------------------------- forecast revision
def test_side_row_carries_the_exact_forecast_revision_and_original_side(data):
    picks = [tonight_pick()]
    fcs = [(1, "first", iso(NOW - 500), 38.5, "More", MV),
           (1, "update", iso(NOW + 60), 38.5, "Less", MV)]                       # logged after the pass: never this pass's revision
    rev_run(data, [graded()], picks=picks, forecasts=fcs, seen={"underdog": NOW - 3})
    r = side_dicts(data)[-1]
    assert (r["side"], r["model_version"], r["pick_id"], r["forecast_id"]) == ("More", MV, 1, 1)
    assert r["revision"] == "forecast:1" and r["revision_src"] == "forecast"
    assert r["offer_seen_at"] == iso(NOW - 3).replace("+00:00", "Z") and r["at"] == clu._iso(NOW)   # both timestamps kept
    assert r["graded_at"] == iso(NOW - 600) and r["lock_at"] == iso(LOCK) and r["cl_ident"] == IDENT
    assert (r["variant"], r["line_type"], r["scope"], r["player_key"], r["reasons_used"]) == ("standard", "standard", "12", "vargo", 0)


def test_revision_falls_back_to_the_board_row_when_no_forecast_matches_exactly(data):
    fcs = [(1, "first", iso(NOW - 500), 38.5, "Less", MV)]                        # the record holds the other side: not this grade
    rev_run(data, [graded()], picks=[tonight_pick(side="Less")], forecasts=fcs)
    r = side_dicts(data)[-1]
    assert r["revision_src"] == "board" and r["forecast_id"] is None and r["pick_id"] == 1
    assert r["revision"] == f"board:{MV}:{iso(NOW - 600)}" and r["side"] == "More"   # the board row's side, as graded
    clu.reset()
    rev_run(data, [graded(graded_model="other-model")], picks=[tonight_pick()], forecasts=[(1, "first", iso(NOW - 500), 38.5, "More", MV)])
    assert side_dicts(data)[-1]["forecast_id"] is None                            # model version differs: no forecast claimed


def test_an_older_pick_log_without_the_revision_columns_still_passes(data):
    st = run(data, [graded()], closing=_closing4())                               # the plain fixture: no pick / model_version / forecasts
    r = side_dicts(data)[-1]
    assert "error" not in st and r["side"] == "More" and r["revision_src"] == "board" and r["pick_id"] is None


def test_a_side_flip_appends_a_row_and_the_original_row_keeps_its_side(data):
    rev_run(data, [graded(side="More")], picks=[tonight_pick()])
    rev_run(data, [graded(side="More")], picks=[tonight_pick()])                  # nothing changed: no row
    rev_run(data, [graded(side="Less")], picks=[tonight_pick()])
    rows = side_dicts(data)
    assert [r["side"] for r in rows] == ["More", "Less"]
    con = sqlite3.connect(str(data / "line_usual.db"))
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE line_usual SET side = 'Less' WHERE id = 1")
    con.close()


def test_new_columns_are_added_and_rows_written_before_stay_as_they_were(data):
    old_cols = ("version", "sport", "key", "event", "line", "usual", "n", "gap", "dir", "explained", "codes", "basis", "book",
                "row_id", "graded_at", "start", "at")
    con = sqlite3.connect(str(data / "line_usual.db"))
    con.executescript(clu.SCHEMA)                                                 # the lu-1 schema (no revision columns)
    con.execute(f"INSERT INTO line_usual ({', '.join(old_cols)}) VALUES ({', '.join('?' * len(old_cols))})",
                ("lu-1-cs2", "cs2", "k", "e", 1.5, 1.0, 3, 0.5, None, None, "", "closing_tile", "underdog", "x", None, None, "t"))
    con.commit()
    before = con.execute("SELECT * FROM line_usual").fetchone()
    con.close()
    rev_run(data, [graded()], picks=[tonight_pick()])
    con = sqlite3.connect(str(data / "line_usual.db"))
    cols = [r[1] for r in con.execute("PRAGMA table_info(line_usual)")]
    first = con.execute(f"SELECT {', '.join(['id'] + list(old_cols))} FROM line_usual WHERE id = 1").fetchone()
    assert all(c in cols for c, _ in clu.REV_COLS) and first == before
    assert con.execute(f"SELECT {', '.join(c for c, _ in clu.REV_COLS)} FROM line_usual WHERE id = 1").fetchone() == (None,) * len(clu.REV_COLS)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM line_usual WHERE id = 1")
    con.close()


def test_every_reason_is_context_and_no_row_claims_a_model_contribution(data):
    picks = [dict(pick(f"m{i}", NOW - (i + 1) * DAY, 30.5, p_team=0.45), pick="More", model_version=MV, on_board=2) for i in range(4)]
    picks.append(dict(tonight_pick(), factors=json.dumps({"p_team_market": 0.7})))
    rev_run(data, [graded()], picks=picks)
    b = clu.get(graded())["block"]
    assert b["reasons"] and all(r["used"] is False for r in b["reasons"])
    assert all(r["reasons_used"] == 0 for r in side_dicts(data))


# ---------------------------------------------------------------------------------------------------- closing comparison
def unit(**kw):
    """A side-store row written at grade time (NOW), lock LOCK, original side More, line 38.5."""
    r = {c: None for c in clu.SIDE_COLS}
    r.update(version=clu.VERSION, sport="cs2", key="77|kills|12|underdog|standard", event="hltv:900", line=38.5, usual=32.0, n=4,
             gap=6.5, dir="above", explained=0, codes="", basis="closing_tile", book="underdog", row_id="u1", graded_at=iso(NOW - 600),
             start=iso(LOCK), at=clu._iso(NOW), side="More", model_version=MV, pick_id=1, forecast_id=1, revision="forecast:1",
             revision_src="forecast", offer_id="u1", offer_seen_at=clu._iso(NOW - 3), lock_at=iso(LOCK), cl_ident=IDENT,
             player_key="vargo", prop="kills", scope="12", line_type="standard", variant="standard", match_slug="tonight",
             settle_slug="tonight", reasons_used=0, side_category="two_sided_standard")   # lc-6: stored with the row
    r.update(kw)
    return r


def closing_row(line, **kw):
    r = {"ident": IDENT, "event_id": "hltv:900", "match_slug": "tonight", "settle_slug": "tonight", "line": line, "lock_utc": iso(LOCK),
         "last_seen_at": iso(LOCK - 60), "first_seen_at": iso(NOW - 3600), "offer_id": "u1", "start_utc": iso(LOCK),
         "over_offered": 1, "under_offered": 1}                     # lc-6: a two-sided closing as written at lock
    r.update(kw)
    return r


def report(tmp, units, closings, now=LOCK + 3600):
    closing_db(tmp, closings)
    clu._write(units)
    return clu.closing_report(now=now, closing_path=tmp / "closing_lines.db")


def test_toward_side_follows_the_original_side_for_over_and_under(data):
    doc = report(data, [unit(), unit(key="88|kills|12|underdog|standard", side="Less", cl_ident=IDENT.replace("vargo", "nordic"),
                                     player_key="nordic")],
                 [closing_row(40.0), closing_row(40.0, ident=IDENT.replace("vargo", "nordic"), player_key="nordic")])
    by = {s["side"]: s for s in doc["sample"]}
    assert by["More"]["movement"] == by["Less"]["movement"] == 1.5                 # closing 40 vs the graded 38.5
    assert by["More"]["toward_side"] == 1.5 and by["Less"]["toward_side"] == -1.5  # up = toward Over, against Under
    sp = doc["by_sport"]["cs2"]
    assert sp["available"] == 2 and sp["toward_side"]["n"] == 2 and sp["toward_side"]["mean"] == 0.0
    assert sp["by_dir_explained"]["above|unexplained"]["n"] == 2
    s = by["More"]
    assert (s["revision"], s["forecast_id"], s["closing_ident"], s["closing_last_seen_at"], s["offer_seen_at"]) == \
        ("forecast:1", 1, IDENT, iso(LOCK - 60), clu._iso(NOW - 3))               # both revisions and both timestamps kept
    assert doc["label"] == clu.CLOSE_LABEL


def test_the_latest_pre_lock_row_is_the_unit_and_its_side_is_never_switched(data):
    late = unit(side="Less", revision="forecast:2", forecast_id=2, at=iso(LOCK + 5))   # written after lock: never the unit
    doc = report(data, [unit(), late], [closing_row(37.5)])
    s = doc["sample"][0]
    assert s["side"] == "More" and s["toward_side"] == -1.0 and doc["excluded"]["rows_written_at_or_after_lock"] == 1
    clu.reset()
    (data / "line_usual.db").unlink()
    doc = report(data, [unit(), unit(side="Less", forecast_id=2, revision="forecast:2", at=clu._iso(NOW + 60))], [closing_row(37.5)])
    assert [(s["side"], s["toward_side"]) for s in doc["sample"]] == [("Less", 1.0)]   # the latest pre-lock revision, its own side


def test_missing_closing_is_unavailable_never_zero_movement(data):
    doc = report(data, [unit()], [])
    s, sp = doc["sample"][0], doc["by_sport"]["cs2"]
    assert s["status"] == "unavailable" and s["reason"] == "no_closing" and "movement" not in s and "toward_side" not in s
    assert sp["available"] == 0 and sp["unavailable"]["no_closing"] == 1 and sp["toward_side"]["n"] == 0
    assert sp["toward_side"]["mean"] is None                                      # no number at all, not 0


@pytest.mark.parametrize("u_kw,c_kw,now,reason,detail", [
    ({}, {}, LOCK - 60, "event_not_started", None),
    ({}, {"last_seen_at": iso(LOCK + 30)}, LOCK + 3600, "post_lock_only", None),
    ({"line_type": "goblin", "variant": "goblin", "book": "prizepicks"}, {}, LOCK + 3600, "alternate_only", None),
    ({"variant": "flex_ladder"}, {}, LOCK + 3600, "variant_unknown", None),
    ({"at": clu._iso(LOCK - 600), "offer_seen_at": clu._iso(LOCK - 600)}, {"last_seen_at": iso(LOCK - 900)}, LOCK + 3600,
     "no_closing", "closing_before_grade"),
    ({"cl_ident": None}, {}, LOCK + 3600, "no_closing", "identity_unresolved"),
])
def test_unavailable_reasons(data, u_kw, c_kw, now, reason, detail):
    doc = report(data, [unit(**u_kw)], [closing_row(40.0, **c_kw)], now=now)
    s = doc["sample"][0]
    assert (s["status"], s["reason"], s["detail"]) == ("unavailable", reason, detail) and "movement" not in s
    assert doc["by_sport"]["cs2"]["unavailable"][reason] == 1 and set(doc["by_sport"]["cs2"]["unavailable"]) == set(clu.CLOSE_REASONS)


def test_a_stale_closing_is_not_verified(data):
    doc = report(data, [unit(offer_seen_at=clu._iso(NOW - 7200), at=clu._iso(NOW - 7200))],
                 [closing_row(40.0, last_seen_at=iso(LOCK - 2 * 3600))])
    s = doc["sample"][0]
    assert (s["reason"], s["detail"]) == ("no_closing", "stale_closing")


def test_fallback_join_needs_exactly_one_same_identity_row(data):
    other = "cs2|underdog|bo3:55|vargo|kills|12|standard"                         # the event id switched before lock
    doc = report(data, [unit()], [closing_row(40.0, ident=other, event_id="bo3:55")])
    assert doc["sample"][0]["status"] == "available" and doc["sample"][0]["closing_ident"] == other
    clu.reset()
    (data / "line_usual.db").unlink()
    doc = report(data, [unit()], [closing_row(40.0, ident=other, event_id="bo3:55"), closing_row(41.0, ident=other + "x", event_id="bo3:56")])
    s = doc["sample"][0]
    assert (s["status"], s["reason"], s["detail"]) == ("unavailable", "no_closing", "fallback_ambiguous")
    clu.reset()
    (data / "line_usual.db").unlink()
    doc = report(data, [unit()], [closing_row(40.0, ident=other.replace("|12|", "|1|"), scope="1")])   # another maps scope: never
    assert doc["sample"][0]["reason"] == "no_closing"


def test_rows_from_before_the_revision_columns_are_counted_not_scored(data):
    doc = report(data, [unit(side=None), unit(side="Push")], [closing_row(40.0)])
    assert doc["excluded"]["rows_without_side"] == 1 and doc["excluded"]["unknown_side"] == 1 and doc["by_sport"] == {}


def test_end_to_end_pass_then_report_matches_like_for_like(data):
    rev_run(data, [graded()], picks=[tonight_pick()], forecasts=[(1, "first", iso(NOW - 500), 38.5, "More", MV)])
    closing_db(data, _closing4() + [closing_row(39.5)])
    doc = clu.closing_report(now=LOCK + 60, closing_path=data / "closing_lines.db")
    s = doc["sample"][0]
    assert (s["status"], s["movement"], s["toward_side"], s["revision"]) == ("available", 1.0, 1.0, "forecast:1")


# ---------------------------------------------------------------------------------------------------- coverage
def test_coverage_puts_every_line_in_exactly_one_place(data):
    board = [graded(rid="ok"),
             graded(rid="gob", book="prizepicks", odds_type="goblin"),           # a non-standard variant
             graded(rid="map2", scope="2"),
             graded(rid="noline", line=None),
             graded(rid="nonick", nick=None, player=None, player_id=None),
             dict(graded(rid="other", nick="nordic", player="nordic", pid=88))]
    closing_db(data, _closing4())
    con = rev_picks_db(data, [])

    def hist_fn(x):
        if x.get("nick") == "nordic":
            return None                                                           # series not cached
        if x.get("scope") == "2":
            return series([], [])
        return series(games(4), _closing4())
    try:
        st = clu.refresh({"underdog": board}, now=NOW, picks_con=con, closing_path=data / "closing_lines.db", hist_fn=hist_fn)
    finally:
        con.close()
    c = st["coverage"]
    assert c["lines_seen"] == 6 == c["with_usual"] + sum(c["without_usual"].values())
    assert c["standard_seen"] == c["lines_seen"] - c["without_usual"]["alternate_line"]
    assert c["without_usual"]["alternate_line"] == 1 and c["without_usual"]["unsupported_period"] == 1
    assert c["without_usual"]["stale_or_missing_price"] == 1 and c["without_usual"]["no_history_source"] == 1
    assert c["detail"]["series_not_cached"] == 1 and c["by_book"]["underdog"]["lines_seen"] == 6
    assert c["with_usual"] + c["without_usual"]["identity_unresolved"] + c["without_usual"]["fewer_than_3_events"] == 2
    assert c["moved_above"] + c["moved_below"] == c["explained"] + c["unexplained"]


# ---------------------------------------------------------------------------------------------------- admin: cached, background only
def test_admin_route_document_is_cached_and_never_computes_the_comparison(data, monkeypatch):
    calls = {"doc": 0, "close": 0}
    real = clu.admin_doc
    monkeypatch.setattr(clu, "admin_doc", lambda: calls.__setitem__("doc", calls["doc"] + 1) or real())
    monkeypatch.setattr(clu, "closing_report", lambda *a, **k: calls.__setitem__("close", calls["close"] + 1) or {})
    a = clu.admin_cached()
    b = clu.admin_cached()
    assert calls == {"doc": 1, "close": 0} and a["cached_at"] == b["cached_at"]
    assert a["closing_comparison"]["status"].startswith("not computed yet")
    clu.close_refresh()
    assert calls["close"] == 1 and clu.admin_cached()["closing_comparison"] == {}


def test_admin_wording_never_claims_profit_or_accuracy(data):
    rev_run(data, [graded()], picks=[tonight_pick()])
    closing_db(data, _closing4() + [closing_row(39.5)])
    clu._CLOSE.update(at=time.time(), doc=clu.closing_report(now=LOCK + 60, closing_path=data / "closing_lines.db"))
    text = json.dumps(clu.admin_cached()).lower()
    bad = re.compile(r"\b(profit\w*|roi|\+ev|ev\+|beats? the (close|closing|market)|winning|value bet|improv\w* accuracy|"
                     r"more accurate|influenced the projection)\b")
    assert not bad.findall(text), bad.findall(text)
    assert clu.CLOSE_LABEL in text and "weight 0" in text


def test_background_thread_builds_the_comparison_after_a_pass(data, monkeypatch):
    monkeypatch.setattr(clu, "POLL_S", 0.01)
    monkeypatch.setattr(clu, "_THREAD", [None])
    got = {"seen": None, "close": 0}
    monkeypatch.setattr(clu, "refresh", lambda rows, **k: got.__setitem__("seen", k.get("seen")))
    monkeypatch.setattr(clu, "close_refresh", lambda *a: got.__setitem__("close", got["close"] + 1) or clu._CLOSE.update(at=time.time()))
    live = [True]          # the daemon thread outlives this test: once it ends, rows_fn says "no fresh copy" so the thread never runs
    # the real refresh (restored by monkeypatch) REFRESH_S later and wipes a later test's index (offline-tests, run 46611777544)
    assert clu.start(lambda: {"underdog": []} if live[0] else None, seen_fn=lambda: {"underdog": 123.0})
    try:
        deadline = time.time() + 3
        while got["close"] == 0 and time.time() < deadline:
            time.sleep(0.01)
        assert got == {"seen": {"underdog": 123.0}, "close": 1}
    finally:
        live[0] = False


def test_an_id_that_only_became_unreadable_appends_no_row(data):
    fcs = [(1, "first", iso(NOW - 500), 38.5, "More", MV)]
    rev_run(data, [graded()], picks=[tonight_pick()], forecasts=fcs)
    run(data, [graded()], closing=_closing4())                                    # no pick log columns / forecasts this pass
    rows = side_dicts(data)
    assert len(rows) == 1 and rows[0]["forecast_id"] == 1


def test_a_promo_pick_row_is_the_standard_line_of_its_revision(data):
    p = dict(tonight_pick(book="prizepicks"), line_type="promo")
    rev_run(data, [], picks=[p], forecasts=[(1, "first", iso(NOW - 500), 38.5, "More", MV)])
    con = rev_picks_db(data, [p], [(1, "first", iso(NOW - 500), 38.5, "More", MV)])
    closing_db(data, _closing4())
    try:
        clu.refresh({"prizepicks": [graded(rid="pp1", book="prizepicks", odds_type="promo")]}, now=NOW, picks_con=con,
                    closing_path=data / "closing_lines.db", hist_fn=lambda x: series(games(4), [dict(c, book="prizepicks") for c in _closing4()],
                                                                                  book="prizepicks"))
    finally:
        con.close()
    r = side_dicts(data)[-1]
    assert (r["revision_src"], r["forecast_id"], r["variant"]) == ("forecast", 1, "promo")


def test_the_fallback_never_reads_another_sport(data):
    other = "lol|underdog|x|vargo|kills|12|standard"
    doc = report(data, [unit(cl_ident="cs2|underdog|bo3:55|vargo|kills|12|standard")],
                 [closing_row(40.0, ident=other, sport="lol")])
    assert doc["sample"][0]["reason"] == "no_closing"


def test_report_is_streamed_and_keeps_only_the_newest_samples(data):
    import tracemalloc
    units = [unit(key=f"{i}|kills|12|underdog|standard", cl_ident=IDENT.replace("vargo", f"p{i}"), player_key=f"p{i}") for i in range(3000)]
    closings = [closing_row(39.5 + (i % 3), ident=IDENT.replace("vargo", f"p{i}"), player_key=f"p{i}") for i in range(0, 3000, 2)]
    closing_db(data, closings)
    clu._write(units)
    tracemalloc.start()
    doc = clu.closing_report(now=LOCK + 3600, closing_path=data / "closing_lines.db")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    sp = doc["by_sport"]["cs2"]
    assert doc["units"] == sp["units"] == 3000 and sp["available"] == 1500 and sp["unavailable"]["no_closing"] == 1500
    assert sp["available"] + sp["unavailable_total"] == sp["units"]
    assert len(doc["sample"]) == clu.CLOSE_SAMPLE and doc["sample"][0]["side_row_id"] == 3000
    assert doc["fallback_reads"] == 1500 and peak < 8 * 1024 * 1024, peak

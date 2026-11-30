"""lu-2 for LoL (lol/center/line_usual_store.py): the side row names the forecast revision the board shows and its ORIGINAL
side, the closing comparison (same book / series / player / stat / scope / odds type, never after the series start,
"unavailable" with a reason - never zero movement - without a verified closing), coverage buckets, and the cached summary.
Owner 2026-11-29 (research/eval_1129/PREREG_LX2_AMEND1.md). Every name / number is a TEST FIXTURE."""
import re
import sqlite3
from datetime import timedelta

from lol.center import line_usual_store as L
from lol.tests.test_line_usual_lol import NOW, db, event, iso, link, series, world  # noqa: F401

KEY = "pp:7|Kills|standard|g9"
SID = "lol:series:000009"


def start_of(db):
    from datetime import datetime
    s = db.execute("SELECT scheduled_utc FROM c_series WHERE sid = ?", (SID,)).fetchone()[0]
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def side_rows(p):
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM side ORDER BY id")]
    con.close()
    return rows


def graded(db, tmp_path, p_over=0.4, p_under=0.6):
    world(db)
    db.execute("UPDATE lol_forecasts SET p_over = ?, p_under = ?, model_version = 'lpf-test', quote_event_id = 77 WHERE market_key = ?",
               (p_over, p_under, KEY))
    db.commit()
    p = tmp_path / "lu.db"
    L.cycle(db, path=p)
    return p


def close(db, p, line=25.5, before_min=30, last_seen_min=10, post=30.5):
    st = start_of(db)
    event(db, "prizepicks", KEY, line, st - timedelta(minutes=before_min))
    if post is not None:
        event(db, "prizepicks", KEY, post, st + timedelta(minutes=30))                  # after the start: never the closing
    db.execute("UPDATE market_state SET last_seen = ? WHERE market_key = ?", (iso(st + timedelta(minutes=last_seen_min)), KEY))
    # lc-4: the series was played to completion (an incomplete series is excluded from the comparison's movement stats)
    db.execute("UPDATE c_series SET status = 'complete' WHERE sid = 'lol:series:000009'")
    db.commit()
    ul = L.connect(p)
    L.collect(db, ul)
    return ul, st


def test_side_row_names_the_shown_forecast_revision_and_its_original_side(db, tmp_path):
    p = graded(db, tmp_path)
    fid = db.execute("SELECT MAX(id) FROM lol_forecasts WHERE market_key = ?", (KEY,)).fetchone()[0]
    r = side_rows(p)[-1]
    eid = db.execute("SELECT last_event_id FROM market_state WHERE market_key = ?", (KEY,)).fetchone()[0]
    assert (r["forecast_id"], r["side"], r["model_version"], r["quote_event_id"], r["offer_revision"], r["variant"], r["platform"],
            r["market_key"]) == (str(fid), "under", "lpf-test", "77", str(eid), "standard", "prizepicks", KEY)
    b = L.LAST["blocks"][f"prizepicks|{KEY}"]
    assert b["forecast_id"] == fid and all(x["used"] is False for x in b["reasons"])


def test_a_display_hold_or_a_forecast_at_another_line_names_no_side(db, tmp_path, monkeypatch):
    from lol.center import forecast as fc
    monkeypatch.setattr(fc, "avail_holds", lambda con: {f"prizepicks|{KEY}": {"his_last_game": None, "team_last_game": None}})
    p = graded(db, tmp_path)
    assert side_rows(p)[-1]["side"] is None and L.LAST["blocks"][f"prizepicks|{KEY}"]["forecast_id"] is None
    monkeypatch.setattr(fc, "avail_holds", lambda con: {})
    db.execute("UPDATE lol_forecasts SET line = 23.5 WHERE market_key = ?", (KEY,))
    db.commit()
    L.cycle(db, path=p)
    assert side_rows(p)[-1]["side"] is None


def test_closing_available_under_side_and_post_start_price_ignored(db, tmp_path):
    p = graded(db, tmp_path)
    ul, st = close(db, p)
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)))
    ul.close()
    (r,) = out["latest_available"]
    assert r["closing"] == 25.5 and r["movement"] == 1.0 and r["toward_side"] == -1.0 and r["side"] == "under"
    assert r["line_at_grade"] == 24.5 and r["lead_min"] == 0.0 and r["closing_seen"] == iso(st - timedelta(minutes=30))
    assert out["available"] == 1 and out["unavailable"] == 0 and out["label"] == L.LABEL


def test_unverified_closing_is_unavailable_never_zero(db, tmp_path):
    p = graded(db, tmp_path)
    ul = L.connect(p)                                  # no later quote; the market was last seen 5 h before the start
    st = start_of(db)
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)))
    ul.close()
    (r,) = out["latest_unavailable"]
    assert (r["reason"], r["detail"]) == ("no_closing", "not_seen_near_lock") and "movement" not in r
    assert out["toward_side"]["n"] == 0 and out["toward_side"]["mean"] is None


def test_a_market_removed_hours_before_the_start_is_not_verified(db, tmp_path):
    p = graded(db, tmp_path)
    st = start_of(db)
    event(db, "prizepicks", KEY, 24.5, st - timedelta(hours=3), event="removed")
    ul, st = close(db, p, before_min=240, post=None)
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)))
    ul.close()
    assert out["available"] == 0 and out["unavailable_detail"] == {"no_closing:not_seen_near_lock": 1}


def test_event_not_started_and_post_lock_only(db, tmp_path):
    p = graded(db, tmp_path)
    ul = L.connect(p)
    assert L.closing_compare(db, ul, iso(NOW))["unavailable_by_reason"]["event_not_started"] == 1
    ul.execute("DELETE FROM closings WHERE market_key = ?", (KEY,))                    # closings is not a side store
    st = start_of(db)
    ul.execute("INSERT INTO closings (platform, market_key, stat, scope, odds_type, line, seen, ev_id) VALUES "
               "('prizepicks', ?, 'kills', '123', 'standard', 28.5, ?, 999)", (KEY, iso(st + timedelta(minutes=5))))
    ul.commit()
    assert L.closing_compare(db, ul, iso(st + timedelta(hours=1)))["unavailable_by_reason"]["post_lock_only"] == 1
    ul.close()


def test_alternate_only_and_variant_unknown(db, tmp_path):
    p = graded(db, tmp_path)
    st = start_of(db)
    ul = L.connect(p)
    ul.execute("DELETE FROM closings WHERE market_key = ?", (KEY,))
    link(db, "prizepicks", "pp:7|Kills|demon|g9", SID)
    db.commit()
    ul.execute("INSERT INTO alt_seen (platform, market_key, odds_type, stat, scope, line, last_seen) VALUES "
               "('prizepicks', 'pp:7|Kills|demon|g9', 'demon', 'kills', '123', 30.5, ?)", (iso(st - timedelta(minutes=20)),))
    ul.commit()
    assert L.closing_compare(db, ul, iso(st + timedelta(hours=1)))["unavailable_by_reason"]["alternate_only"] == 1
    ul.execute("INSERT INTO closings (platform, market_key, stat, scope, odds_type, line, seen, ev_id) VALUES "
               "('prizepicks', ?, 'kills', '123', NULL, 25.5, ?, 998)", (KEY, iso(st - timedelta(minutes=20))))
    ul.commit()
    assert L.closing_compare(db, ul, iso(st + timedelta(hours=1)))["unavailable_by_reason"]["variant_unknown"] == 1
    ul.close()


def test_collect_records_alternate_sightings_and_never_a_closing(db, tmp_path):
    world(db)
    ul = L.connect(tmp_path / "lu.db")
    L.collect(db, ul)
    assert ul.execute("SELECT COUNT(*) FROM closings WHERE market_key LIKE '%demon%'").fetchone()[0] == 0
    assert ul.execute("SELECT COUNT(*) FROM alt_seen WHERE odds_type = 'demon'").fetchone()[0] == 3
    ul.close()


def test_coverage_puts_every_open_line_in_exactly_one_bucket(db, tmp_path):
    world(db)
    st = start_of(db)
    # an unmatched open market, an alternate open market on the same series, an open market of a started series
    for key, odds, sid in (("pp:8|Kills|standard|u", "standard", None), ("pp:7|Kills|demon|g9", "demon", SID),
                           ("pp:7|Kills|standard|g3", "standard", "lol:series:000003")):
        eid = event(db, "prizepicks", key, 22.5, NOW - timedelta(minutes=5), odds=odds)
        db.execute("INSERT OR REPLACE INTO market_state (platform, market_key, state_sha, open, last_event_id, first_seen, last_seen) "
                   "VALUES ('prizepicks', ?, 'x', 1, ?, ?, ?)", (key, eid, iso(NOW), iso(NOW)))
        if sid and odds == "demon":
            link(db, "prizepicks", key, sid)
    db.commit()
    stats = L.cycle(db, path=tmp_path / "lu.db")
    cov = stats["coverage"]
    assert cov["seen"] == 3 and cov["started"] == 1 and st > NOW
    assert sum(cov[k] for k in L.COVERAGE) == cov["seen"]
    assert (cov["with_usual"], cov["alternate_line"], cov["identity_unresolved"]) == (1, 1, 1)
    s = L.summary(tmp_path / "lu.db")
    assert s["coverage"]["passes"][-1]["seen"] == 3 and s["reasons_role"] == "context" and s["model_contribution_recorded"] is False


def test_summary_rebuilds_the_comparison_at_most_every_five_minutes(db, tmp_path, monkeypatch):
    p = graded(db, tmp_path)
    calls = []
    real = L.closing_compare
    monkeypatch.setattr(L, "closing_compare", lambda *a, **k: calls.append(1) or real(*a, **k))
    L.REPORT.update(mono=None, doc=None)
    a = L.summary(p, con=db)
    b = L.summary(p, con=db)
    assert len(calls) == 1 and a["closing_comparison"] == b["closing_comparison"]
    L.REPORT["mono"] -= L.REPORT_EVERY_S + 1
    L.summary(p, con=db)
    assert len(calls) == 2
    assert "closing_comparison" in L.summary(p)            # no con (the admin file reader): the cached one, never a rebuild
    assert len(calls) == 2
    L.REPORT.update(mono=None, doc=None)


def test_flag_off_creates_nothing(db, tmp_path, monkeypatch):
    world(db)
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert L.cycle(db, path=tmp_path / "lu.db") == {"off": True} and not (tmp_path / "lu.db").exists()


def test_the_two_closing_classifiers_give_one_answer():
    """sports/expansion_line_usual.classify and lol/center/line_usual_store.classify: the same spec in every service. LoL never
    imports sports (test_sports_isolation): the sports function is compared by its parsed code (docstring aside), and
    sports/tests/test_line_usual_lu2_expansion.py runs the same cases against its own copy."""
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "sports" / "expansion_line_usual.py").read_text(encoding="utf-8")

    def body(text, name):
        fn = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)
        stmts = fn.body[1:] if isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant) else fn.body
        return [ast.dump(x) for x in stmts], ast.dump(fn.args)
    mine = Path(L.__file__).read_text(encoding="utf-8")
    for name in ("classify", "_stats", "aggregate", "_minutes"):
        assert body(src, name) == body(mine, name), name
    def consts(text):
        names = ("UNAVAILABLE", "LABEL", "MOVEMENT_DEF", "VERIFY_MIN")
        return {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(text).body
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in names}
    assert consts(src) == consts(mine) and len(consts(mine)) == 4
    row = {"key": "k", "event": "e", "line": 9.5, "start": "2026-11-25T12:00:00Z", "side": "over", "variant": "standard",
           "dir": "above", "explained": False, "at": "2026-11-25T07:00:00Z"}
    near = {"standard": {"line": 10.5, "last_seen": "2026-11-25T11:30:00Z"}}
    pre = [{"variant": "standard", "line": 10.5, "seen": "2026-11-25T11:00:00Z", "revision": "r2", "id": 2}]
    cases = [(row, pre, near, "2026-11-25T13:00:00Z"),
             (dict(row, side="under"), pre, near, "2026-11-25T13:00:00Z"),
             (row, pre, near, "2026-11-25T11:00:00Z"),
             (row, pre, {"standard": {"line": 10.5, "last_seen": "2026-11-25T02:00:00Z"}}, "2026-11-25T13:00:00Z"),
             (row, [dict(pre[0], seen="2026-11-25T12:30:00Z")], {}, "2026-11-25T13:00:00Z"),
             (row, [dict(pre[0], variant=None)], {}, "2026-11-25T13:00:00Z"),
             (row, [], {"demon": {"line": 12.5, "last_seen": "2026-11-25T11:50:00Z"}}, "2026-11-25T13:00:00Z"),
             (row, [], {}, "2026-11-25T13:00:00Z"),
             (dict(row, variant=None), pre, near, "2026-11-25T13:00:00Z")]
    got = [L.classify(*c) for c in cases]
    assert [g.get("reason") or g["toward_side"] for g in got] == [
        1.0, -1.0, "event_not_started", "no_closing", "post_lock_only", "variant_unknown", "alternate_only", "no_closing",
        "variant_unknown"]


def test_a_hold_after_the_grade_withdraws_the_side_from_the_comparison(db, tmp_path, monkeypatch):
    from lol.center import forecast as fc
    p = graded(db, tmp_path)
    monkeypatch.setattr(fc, "avail_holds", lambda con: {f"prizepicks|{KEY}": {"his_last_game": None, "team_last_game": None}})
    L.cycle(db, path=p)
    ul, st = close(db, p)
    out = L.closing_compare(db, ul, iso(st + timedelta(hours=1)))
    ul.close()
    assert out["without_original_side"] == 1 and out["compared"] == 0 and out["available"] == 0


def test_a_comparison_past_its_budget_keeps_the_previous_one(db, tmp_path):
    p = graded(db, tmp_path)
    L.REPORT.update(mono=None, doc=None)
    first = L.summary(p, con=db)["closing_comparison"]
    L.REPORT["mono"] -= L.REPORT_EVERY_S + 1
    real = L.BUDGET_S
    try:
        L.closing_compare.__defaults__ = L.closing_compare.__defaults__[:-1] + (-1.0,)
        again = L.summary(p, con=db)["closing_comparison"]
    finally:
        L.closing_compare.__defaults__ = L.closing_compare.__defaults__[:-1] + (real,)
        L.REPORT.update(mono=None, doc=None)
    assert again["stale"] is True and again["available"] == first["available"]

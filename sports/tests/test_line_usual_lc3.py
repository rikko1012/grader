"""lc-3 (owner items 1, 2, 5 for NBA / NFL; sports/line_vs_usual.py): the closings fill finds its games inside its budget
through paged, persisted discovery cursors and advances pass after pass; only eligible prior games (el-1) feed the usual
line, with the closings rows left untouched; the admin report keeps the usual line and the closing comparison apart.
Weight 0 throughout: nothing here reaches a side, chance, letter, stake, settlement or record."""
import dataclasses
import time

import pytest

from sports import line_usual, line_vs_usual as lvu, store
from sports.contracts import Reschedule, Settlement
from sports.tests import helpers as h
from sports.tests.test_line_vs_usual import S2, KAT, NOW, TONIGHT, _elig_ok, _seed_prior, _t


def _games(con, n, per=5, gap_h=30.0, newest_h=10.0, status="final"):
    """n past games (newest started newest_h hours before NOW, then every gap_h hours back), per standard offers each."""
    evs = []
    for i in range(n):
        st = _t(NOW, -(newest_h + gap_h * i))
        eid = f"nba:espn:6{i:03d}"
        store.put(con, h.event(eid=eid, start=st, status="scheduled", observed_at=_t(st, -40), known_at=_t(st, -40)))
        store.put(con, h.event(eid=eid, start=st, status=status, observed_at=_t(st, 3), known_at=_t(st, 3)))
        for j in range(per):
            store.put(con, h.offer(oid=f"g{i}:{j}", line=10.5 + j, event_id=eid, player_id=f"nba:player:espn:{j}",
                                   observed_at=_t(st, -5)))
        evs.append((eid, st))
    con.commit()
    return evs


def _count_reads(monkeypatch):
    seen = []
    real = lvu._fill_identity

    def counted(*a, **k):
        seen.append((a[3], a[7]))                        # (event, identity key)
        return real(*a, **k)
    monkeypatch.setattr(lvu, "_fill_identity", counted)
    return seen


# ------------------------------------------------------------------------------------------- item 1: root cause + plan
def test_identity_listing_is_served_by_the_event_index_not_every_pickem_revision():
    """The 0-row passes of 2026-11-29: "platform IN (...)" let SQLite serve the hot arm from records_feed_seen (kind,
    platform) - every PrizePicks / Underdog revision of every league - for EACH event. +platform keeps the event index."""
    con = store.connect()
    plan = " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + lvu.IDENTS_SQL, ("nba:espn:1", *lvu.PICKEM)))
    assert "records_event" in plan and "records_feed_seen" not in plan
    assert "archive_rows_event" in plan or "arch_segs_event" in plan or "records_all" not in plan
    # the old text picks the platform index (the regression this guards against)
    old = lvu.IDENTS_SQL.replace("+platform", "platform")
    assert "records_feed_seen" in " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + old, ("x", *lvu.PICKEM)))
    con.close()


def test_discovery_reads_bounded_pages_and_resumes_from_its_persisted_cursor(monkeypatch):
    monkeypatch.setattr(lvu, "DISC_PAGE", 3)
    con = store.connect()
    _games(con, 6, per=1, gap_h=30.0, newest_h=60.0)    # all older than the head start (48 h): the back cursor finds them
    lc = lvu.connect()
    far = time.time() + 60
    assert lvu.discover(con, lc, "nba", NOW, far, "head")["rows"] == 0
    got, cursors = [], []
    while True:
        d = lvu.discover(con, lc, "nba", NOW, far, "back")
        assert d["rows"] <= 3                            # one bounded page per call
        got.append(d["rows"])
        cursors.append(lvu._cursor(lc, "nba", "back"))
        if d["done"]:
            break
    assert sum(got) == 12 and len(got) >= 4              # 6 games x 2 revisions, read in pages, none twice
    assert [c[0] for c in cursors] == sorted((c[0] for c in cursors), reverse=True)   # the back cursor only moves back
    assert lc.execute("SELECT COUNT(DISTINCT event_id) FROM fill_events").fetchone()[0] == 6
    with pytest.raises(Exception):
        lc.execute("UPDATE fill_cursor SET rid = 0")     # append-only
    lc.close()
    con.close()


def test_consecutive_passes_advance_newest_first_and_never_reread_an_identity(monkeypatch):
    """Item 1 proof: each pass discovers and reads inside its budget, the cursor moves, closings grow, the newest games
    are read first, and no identity is read twice across passes (lf-2 resume + closings_done)."""
    monkeypatch.setattr(lvu, "DISC_PAGE", 4)
    seen = _count_reads(monkeypatch)
    con = store.connect()
    _games(con, 12, per=3)
    lc = lvu.connect()
    totals, backs, firsts = [], [], []
    for _ in range(12):
        r = lvu.fill("nba", now=NOW, scon=con, max_events=2, lcon=lc)
        assert r["skipped"] == 0
        totals.append(lc.execute("SELECT COUNT(*) FROM closings").fetchone()[0])
        backs.append(lvu._cursor(lc, "nba", "back"))
        if r["events"]:
            firsts.append(lc.execute("SELECT start FROM closings_done ORDER BY rowid DESC LIMIT 1").fetchone()[0])
        if totals[-1] == 36:
            break
    assert totals[-1] == 36 and all(b > a for a, b in zip(totals, totals[1:]))        # every pass added closings
    assert firsts == sorted(firsts, reverse=True)                                      # newest games first
    assert [b[0] for b in backs] == sorted((b[0] for b in backs), reverse=True)
    assert len(seen) == len(set(seen)) == 36                                           # each identity read once
    assert lc.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == 0
    assert lc.execute("SELECT COUNT(*) FROM fill_cursor").fetchone()[0] > 2
    lc.close()
    con.close()


def test_a_new_final_game_is_read_before_the_older_backfill(monkeypatch):
    monkeypatch.setattr(lvu, "DISC_PAGE", 2)
    con = store.connect()
    _games(con, 8, per=1, gap_h=30.0, newest_h=60.0)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, max_events=1, lcon=lc)       # backfill under way
    st = _t(NOW, -4)                                                  # then a game that just ended
    store.put(con, h.event(eid="nba:espn:new", start=st, status="final", observed_at=_t(st, 3.5), known_at=_t(st, 3.5)))
    store.put(con, h.offer(oid="new:0", line=30.5, event_id="nba:espn:new", observed_at=_t(st, -5)))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con, max_events=1, lcon=lc)
    assert r["events"] == 1
    assert lc.execute("SELECT event_id FROM closings_done ORDER BY rowid DESC LIMIT 1").fetchone()[0] == "nba:espn:new"
    lc.close()
    con.close()


def test_a_final_revision_stored_late_with_an_earlier_known_time_is_still_found():
    """The head cursor pages on known_at: a revision stored after the cursor passed its known time is re-read by the
    pass's HEAD_OVERLAP_H re-read or by the lc-4 revisit queue (discovered, not final games), never lost."""
    con = store.connect()
    st = _t(NOW, -20)
    eid = "nba:espn:late"
    store.put(con, h.event(eid=eid, start=st, status="in_progress", observed_at=_t(st, 1), known_at=_t(st, 1)))
    store.put(con, h.offer(oid="late:0", line=12.5, event_id=eid, observed_at=_t(st, -5)))
    store.put(con, h.event(eid="nba:espn:other", start=_t(NOW, 30), observed_at=_t(NOW, -0.5), known_at=_t(NOW, -0.5)))
    con.commit()
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["events"] == 0                                          # not final: never read (el-1)
    head = lvu._cursor(lc, "nba", "head")
    assert head[0] == _t(NOW, -0.5)
    # the final revision arrives now, known 10 h BEFORE the head cursor (outside the 6 h overlap)
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(NOW, -10.5), known_at=_t(NOW, -10.5)))
    con.commit()
    r = lvu.fill("nba", now=_t(NOW, 1), scon=con, lcon=lc)          # lc-4: the revisit queue's next check is due
    assert r["events"] == 1 and r["closings"] == 1 and r["revisit"]["found"] == 1
    lc.close()
    con.close()


def test_settle_post_slice_stays_bounded_and_reports_discovery(monkeypatch):
    from sports import worker
    from sports.model import learning
    monkeypatch.setattr(learning, "on_settled", lambda con, deadline=None: {})
    monkeypatch.setattr(lvu, "fill", lambda lg, _f=lvu.fill, **k: _f(lg, now=NOW, **k))
    con = store.connect()
    _games(con, 3, per=2)
    out = {}
    s = worker._line_closings(["nba", "nfl"], con, out, 600)
    assert s is not None and s <= worker.CLOSINGS_BUDGET_S
    c = worker._closings_counters(out["line_closings"])
    assert c["nba"]["closings"] == 6 and "discovery" in c["nba"] and c["nba"]["discovery"]["pages"] >= 1
    con.close()


# ---------------------------------------------------------------------------------------------- item 2: eligibility el-1
def _ev(status="final", start="2026-11-10T00:00:00Z", **kw):
    return h.event(eid="nba:espn:x", start=start, status=status, **kw)


@pytest.mark.parametrize("status,expected", [
    ("final", (1, None)),
    ("postponed", (0, "status_postponed")),
    ("cancelled", (0, "status_cancelled")),
    ("suspended", (0, "status_suspended")),
    ("scheduled", (0, "status_not_final")),
    ("in_progress", (0, "status_not_final")),
    ("unknown", (0, "status_not_final")),
])
def test_event_eligibility_counts_only_final_games(status, expected):
    assert lvu.event_eligibility(_ev(status), NOW) == expected


def test_event_eligibility_needs_a_real_espn_start_before_now():
    assert lvu.event_eligibility(None, NOW) == (0, "no_event_record")
    assert lvu.event_eligibility(dataclasses.replace(_ev(), start_source="listed"), NOW) == (0, "no_real_start")
    assert lvu.event_eligibility(dataclasses.replace(_ev(), start_utc=None), NOW) == (0, "no_real_start")
    assert lvu.event_eligibility(_ev(start=_t(NOW, 1)), NOW) == (0, "start_not_before_now")


def test_line_eligibility_follows_the_settlement_void_rule():
    assert lvu.line_eligibility(["void", "void"], {"played"}) == (0, "void_settlement")
    assert lvu.line_eligibility(["void", "win"], {"played"}) == (1, None)            # one side decided: not void
    assert lvu.line_eligibility([], {"did_not_play"}) == (0, "player_did_not_play")   # settlement.py voids exactly this
    assert lvu.line_eligibility([], {"did_not_play", "played"}) == (1, None)
    assert lvu.line_eligibility([], {"inactive"}) == (1, None)                       # settlement.py: unresolved, not void
    assert lvu.line_eligibility([], set()) == (1, None)                              # no settlement, no box score: counts


def _usual_now(con, lc=None):
    """The usual line of KAT points on PrizePicks as the board pass computes it now, plus its el-1 exclusions."""
    lc = lvu.connect(read_only=True)
    try:
        flt = lvu.eligible_filter(lvu._latest_elig(lc, "nba"))
        ex = {}
        prior = lvu.prior_rows(lc, KAT, "points", "full_game", "prizepicks", NOW, flt, ex)
        return line_usual.usual(prior, current_event="nba:espn:tonight", now=NOW), ex
    finally:
        lc.close()


def test_cancelled_after_the_read_leaves_usual_and_keeps_the_original_closings():
    con = store.connect()
    evs = _seed_prior(con)                                           # 4 final games, closings 20.5 / 21.5 / 20.5 / 21.0
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 4
    u, ex = _usual_now(con)
    assert u["n"] == 4 and ex == {}
    lc = lvu.connect()
    before = [tuple(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")]
    lc.close()
    eid, st = evs[1]                                                 # the 21.5 game is later marked cancelled
    store.put(con, h.event(eid=eid, start=st, status="cancelled", observed_at=_t(NOW, -1), known_at=_t(NOW, -1)))
    con.commit()
    lvu.fill("nba", now=NOW, scon=con)                               # the head cursor sees the new revision
    u, ex = _usual_now(con)
    assert u is not None and u["n"] == 3 and u["usual"] == round((20.5 + 20.5 + 21.0) / 3, 2)
    assert ex == {"status_cancelled": 1}
    lc = lvu.connect()
    assert [tuple(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")] == before            # originals untouched
    rows = lc.execute("SELECT eligible, reason FROM closings_elig WHERE event_id = ? ORDER BY id", (eid,)).fetchall()
    assert [tuple(r) for r in rows] == [(1, None), (0, "status_cancelled")]                         # appended, not edited
    with pytest.raises(Exception):
        lc.execute("UPDATE closings_elig SET eligible = 1")
    lc.close()
    con.close()


def test_postponed_and_suspended_games_are_never_read_and_logged_as_excluded():
    con = store.connect()
    for i, status in enumerate(("postponed", "suspended", "in_progress")):
        st = _t(NOW, -30 - 10 * i)
        eid = f"nba:espn:p{i}"
        store.put(con, h.event(eid=eid, start=st, status=status, observed_at=_t(st, -1), known_at=_t(st, -1)))
        store.put(con, h.offer(oid=f"p{i}", line=20.5, event_id=eid, observed_at=_t(st, -5)))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["events"] == 0 and r["closings"] == 0
    lc = lvu.connect()
    got = dict(lc.execute("SELECT event_id, reason FROM closings_elig WHERE offer_id = ''").fetchall())
    assert got == {"nba:espn:p0": "status_postponed", "nba:espn:p1": "status_suspended", "nba:espn:p2": "status_not_final"}
    assert lvu.elig_counts(lc, "nba")["events"] == {"status_postponed": 1, "status_suspended": 1, "status_not_final": 1}
    lc.close()
    con.close()


def test_a_rescheduled_game_counts_at_its_new_start_once_final():
    con = store.connect()
    old, new = _t(NOW, -100), _t(NOW, -30)
    eid = "nba:espn:moved"
    store.put(con, h.event(eid=eid, start=old, status="postponed", observed_at=_t(old, -1), known_at=_t(old, -1)))
    con.commit()
    lvu.fill("nba", now=NOW, scon=con)                               # postponed: excluded, nothing read
    moved = h.event(eid=eid, start=new, status="final", observed_at=_t(new, 3), known_at=_t(new, 3),
                    reschedules=(Reschedule(from_utc=old, to_utc=new, seen_at=_t(old, 1), source="espn"),))
    store.put(con, moved)
    store.put(con, h.offer(oid="mv:0", line=22.5, event_id=eid, observed_at=_t(new, -5)))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["closings"] == 1
    lc = lvu.connect()
    assert lc.execute("SELECT start FROM closings WHERE event_id = ?", (eid,)).fetchone()[0] == new
    last = lvu._latest_elig(lc, "nba", [eid])[(eid, "", "")]
    assert (last["eligible"], last["real_start"], last["evidence"]) == (1, new, '{"rescheduled": 1}')
    assert lvu.eligible_filter(lvu._latest_elig(lc, "nba"))({"event": eid, "start": new, "platform": "prizepicks",
                                                             "offer_id": "mv:0"}) is None
    lc.close()
    con.close()


def test_a_closing_read_against_another_start_is_never_counted():
    con = store.connect()
    evs = _seed_prior(con)
    lvu.fill("nba", now=NOW, scon=con)
    eid, st = evs[2]
    store.put(con, h.event(eid=eid, start=_t(st, 2), status="final", observed_at=_t(NOW, -1), known_at=_t(NOW, -1)))
    con.commit()
    lvu.fill("nba", now=NOW, scon=con)
    u, ex = _usual_now(con)
    assert u["n"] == 3 and ex == {"start_changed": 1}
    con.close()


def test_void_settlement_and_did_not_play_lines_are_excluded_line_by_line():
    con = store.connect()
    evs = _seed_prior(con)
    lvu.fill("nba", now=NOW, scon=con)
    (e0, s0), (e1, s1) = evs[0], evs[1]
    for side in ("over", "under"):                                    # game 0: the PrizePicks offer settled void
        store.put(con, Settlement(settlement_id=f"st-{side}", platform="prizepicks", offer_id="pp:0", side=side, line=20.5,
                                  event_id=e0, player_id=KAT, stat="points", status="void", outcome=None, source_value=None,
                                  source="espn", source_ref=None, rule_version="test", settled_at=_t(s0, 4),
                                  observed_at=_t(s0, 4), known_at=_t(s0, 4)))
    store.put(con, h.stat(pid=KAT, part="pts", value=None, participation="did_not_play", observed_at=_t(s1, 3), eid=e1))
    con.commit()
    lc = lvu.connect()
    for e in (e0, e1):
        lvu.check_event(con, lc, "nba", e, NOW)
    lc.close()
    u, ex = _usual_now(con)
    assert ex == {"void_settlement": 1, "player_did_not_play": 1}
    assert u is None                                                 # 2 eligible games left: fewer than 3, no usual line
    con.close()


def test_a_closing_with_no_el1_row_is_never_counted():
    con = store.connect()
    _seed_prior(con)
    lvu.fill("nba", now=NOW, scon=con)
    flt = lvu.eligible_filter({})                                    # e.g. a store made before el-1
    assert flt({"event": "nba:espn:90", "start": "x", "platform": "prizepicks", "offer_id": "pp:0"}) == "not_checked"
    con.close()


def test_board_pass_on_a_store_without_the_el1_table_shows_no_usual_line(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE closings (id INTEGER PRIMARY KEY, league TEXT, platform TEXT, offer_id TEXT, player_id TEXT, "
              "stat TEXT, scope TEXT, variant TEXT, event_id TEXT, start TEXT, line REAL, known_at TEXT, revision INTEGER, "
              "filled_at TEXT)")
    for i in range(4):
        c.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
                  "known_at, revision, filled_at) VALUES ('nba','prizepicks',?,?,'points','full_game','standard',?,?,20.5,?,1,?)",
                  (f"o{i}", KAT, f"nba:espn:o{i}", _t(NOW, -50 - i), _t(NOW, -51 - i), NOW))
    c.commit()
    c.close()
    monkeypatch.setenv("SCOUT_LINE_USUAL_DB", str(db))
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    rows = {"r": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [{"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 26.5, "forecast_id": None}]}}
    p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {}, lambda x: x).load(rows)
    assert p.keys == {} and p.cov["with_usual"] == 0 and p.cov["prior_excluded"] == {"not_checked": 4}


# ------------------------------------------------------------------------------------- item 5: two comparisons, apart
def test_admin_keeps_the_usual_line_and_the_closing_comparison_apart():
    con = store.connect()
    _seed_prior(con)
    lvu.fill("nba", now=NOW, scon=con)
    k = (KAT, "points", "full_game", "prizepicks", "nba:espn:cmp", 26.5)
    ev = {"nba:espn:cmp": ("rid", h.event(eid="nba:espn:cmp", start="2026-11-20T23:00:00Z"), {})}
    b = line_usual.block(26.5, {"usual": 21.0, "n": 4}, [])
    lvu.write_side("nba", [(k, b)], ev, "2026-11-20T20:00:00Z", {k: ("fc-1", "sm-1", "over")},
                   {k: {"offer_id": "pp:c", "offer_revision": 2, "offer_observed_at": "2026-11-20T19:59:00Z",
                        "variant": "standard", "sides_available": "over,under"}},
                   {k: (["nba:espn:90", "nba:espn:91", "nba:espn:92", "nba:espn:93"], "2026-11-07T23:00:00Z")})
    lc = lvu.connect()
    lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
               "known_at, revision, filled_at, sides_available) VALUES ('nba','prizepicks','pp:c',?,'points','full_game',"
               "'standard','nba:espn:cmp','2026-11-20T23:00:00Z',27.5,'2026-11-20T22:50:00Z',3,?,'over,under')", (KAT, NOW))
    lc.execute("INSERT INTO closings_done (league, event_id, start, offers, closings, done_at) VALUES "
               "('nba','nba:espn:cmp','2026-11-20T23:00:00Z',1,1,?)", (NOW,))
    _elig_ok(lc, [("nba:espn:cmp", "2026-11-20T23:00:00Z")])
    lc.commit()
    lvu.compare_done(lc, "nba", NOW)
    lc.close()
    s = lvu.admin_summary(days=36500)
    u, c = s["usual_line"], s["closing_comparison"]
    assert u["label"] == "current line vs prior games' closing lines"
    assert c["label"] == lvu.CMP_LABEL and "original line at grade" in c["compares"] and "closing line" in c["compares"]
    assert "usual_line" not in c and "sports" in u and "closings" in u and "coverage" in u
    row = u["latest_unexplained"][0]
    assert (row["current_line"], row["usual_line"], row["prior_events_n"], row["usual_as_of"], row["prior_through_start"]) == \
        (26.5, 21.0, 4, "2026-11-20T20:00:00Z", "2026-11-07T23:00:00Z")
    assert row["prior_events"] == ["nba:espn:90", "nba:espn:91", "nba:espn:92", "nba:espn:93"]
    cr = c["latest"][0]
    assert (cr["line_at_grade"], cr["graded_at"], cr["original_side"], cr["closing_line"], cr["closing_known_at"]) == \
        (26.5, "2026-11-20T20:00:00Z", "over", 27.5, "2026-11-20T22:50:00Z")
    usual_only = {"current_line", "usual_line", "prior_events_n", "prior_events", "usual_as_of", "prior_through_start"}
    cmp_only = {"line_at_grade", "graded_at", "original_side", "closing_line", "closing_known_at", "movement", "toward_side"}
    assert not usual_only & set(cr) and not cmp_only & set(row)
    con.close()


def test_an_interrupted_eligibility_check_leaves_the_game_unread_and_the_next_pass_finishes_it(monkeypatch):
    """check_event runs BEFORE the done mark: a deadline inside it leaves the game not done, so its void / did-not-play
    line rows are never skipped for a backfilled game outside the re-check window."""
    import sqlite3
    con = store.connect()
    evs = _seed_prior(con, n=1)
    eid, st = evs[0]
    store.put(con, h.stat(pid=KAT, part="pts", value=None, participation="did_not_play", observed_at=_t(st, 3), eid=eid))
    con.commit()
    real = lvu.check_event
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("interrupted")
        return real(*a, **k)
    monkeypatch.setattr(lvu, "check_event", flaky)
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["events"] == 0 and r["stopped"] and r["stopped_event"]["at"] == "eligibility"
    assert not lc.execute("SELECT 1 FROM closings_done WHERE event_id = ?", (eid,)).fetchone()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["events"] == 1 and r["closings"] == 1
    got = lc.execute("SELECT reason FROM closings_elig WHERE event_id = ? AND offer_id != ''", (eid,)).fetchall()
    assert [g[0] for g in got] == ["player_did_not_play"]
    assert lc.execute("SELECT COUNT(*) FROM closings").fetchone()[0] == 1           # read once, kept
    lc.close()
    con.close()


def test_a_period_line_gets_its_usual_line_from_closings_of_that_period_only():
    """Periods are matched scope-exact (the coverage relabel of lc-3 is a label correction, not a looser match)."""
    con = store.connect()
    _seed_prior(con, oid_pre="q1", lines=(5.5, 6.5, 5.5, 6.0))
    for i in range(4):                                               # the same games' first-quarter lines, other offers
        st = _t("2026-11-01T23:00:00Z", 48 * i)
        store.put(con, h.offer(oid=f"pq:{i}", line=7.5, scope="q1", event_id=f"nba:espn:9{i}", observed_at=_t(st, -3)))
    con.commit()
    lvu.fill("nba", now=NOW, scon=con)
    lc = lvu.connect(read_only=True)
    flt = lvu.eligible_filter(lvu._latest_elig(lc, "nba"))
    q1 = line_usual.usual(lvu.prior_rows(lc, KAT, "points", "q1", "prizepicks", NOW, flt), current_event="x", now=NOW)
    fg = line_usual.usual(lvu.prior_rows(lc, KAT, "points", "full_game", "prizepicks", NOW, flt), current_event="x", now=NOW)
    lc.close()
    assert q1["usual"] == 7.5 and q1["n"] == 4 and fg["usual"] == round((5.5 + 6.5 + 5.5 + 6.0) / 4, 2)
    con.close()

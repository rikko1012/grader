"""arch-1 (PLAN B5, SCOUT_ARCHIVE_1220): the line archive's data layer - pure tests (no server, no playwright).

- the chance band = the saved forecasts exactly (10 sampled points), at the chance members were shown (ec-1 mapping), never 0;
- bounded series (<= 200 points, every line change kept), events newest first, first-to-move only when the order is known;
- calls = the Public Record's own rows for this player (same count as rule_picks on them), pushes apart, summary from 5 only;
- odds = this match's stored exchange prices + baseline before the start; exact score not stored;
- no banned member words in any answer."""
import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import archive_cs2 as A


def _iso(t):
    return t.isoformat(timespec="seconds")


T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _export_from_srv(monkeypatch):
    """The calls index reads the export through A._load_export (a thin SQLite read of learning's store on the server); here the
    stub server hands it over directly. test_thin_export_* cover the thin read itself."""
    monkeypatch.setattr(A, "_load_export", lambda srv: srv._p1_export_printed())


# ------------------------------------------------------------------------------------------------------------ pure helpers

def test_downsample_keeps_first_last_and_every_change():
    pts = [{"at": _iso(T0 + timedelta(minutes=i)), "line": 20.5 + (1 if i % 97 == 0 and i else 0), "side": "over"} for i in range(1000)]
    out = A.downsample(pts)
    assert len(out) <= A.MAX_POINTS and out[0] is pts[0] and out[-1] is pts[-1]
    changes = [i for i in range(1, 1000) if pts[i]["line"] != pts[i - 1]["line"]]
    kept = {id(p) for p in out}
    assert all(id(pts[i]) in kept for i in changes)
    many = [{"at": str(i), "line": float(i)} for i in range(900)]          # every point a change: newest win, first kept
    out = A.downsample(many)
    assert len(out) == A.MAX_POINTS and out[0] is many[0] and out[-1] is many[-1]
    assert [p["at"] for p in out] == sorted((p["at"] for p in out), key=int)


def test_rows_to_points_never_invents_a_chance():
    rows = [("2026-12-20T12:00:00+00:00", 20.5, "More", 0.61, 0.61), ("2026-12-20T11:00:00+00:00", 20.5, "Less", 0.58, None),
            ("2026-12-20T13:00:00+00:00", 20.5, "More", None, None), ("", 20.5, "More", 0.6, 0.6),
            ("2026-12-20T14:00:00+00:00", None, "More", 0.6, 0.6), ("2026-12-20T15:00:00+00:00", 20.5, "More", 0.0, 0.0),
            ("2026-12-20T16:00:00+00:00", 20.5, "Sideways", 0.6, 0.6)]
    pts = A.rows_to_points(rows)
    assert [(p["side"], p["p"], p["p_over"]) for p in pts] == [("under", 0.58, pytest.approx(0.42)), ("over", 0.61, 0.61)]


def test_printed_maps_through_the_records_calibration_same_side():
    pts = A.rows_to_points([(_iso(T0 + timedelta(hours=h)), 20.5, "More" if h % 2 else "Less", 0.6 + h / 100, None) for h in range(6)])

    def mapper(export):                                    # a stand-in for esports_cal.forward_export: rows from T0+3h calibrated
        out = []
        for r in export["rows"]:
            if r["logged"] >= _iso(T0 + timedelta(hours=3)):
                r = dict(r, p=0.5 + (r["p"] - 0.5) * 0.5, p_raw=r["p"], cal_v="t1")
            out.append(r)
        return dict(export, rows=out)
    got = A.printed(pts, "kills", mapper)
    assert [g["side"] for g in got] == [p["side"] for p in pts]
    for g, p in zip(got, pts):
        po = p["p_over"] if g["at"] < _iso(T0 + timedelta(hours=3)) else 0.5 + (p["p_over"] - 0.5) * 0.5
        assert g["p"] == round(po if g["side"] == "over" else 1 - po, 3)
    assert A.printed(pts, "kills", lambda e: e) == [{"at": p["at"], "line": p["line"], "side": p["side"], "p": round(p["p"], 3)} for p in pts]


# ------------------------------------------------------------------------------------------------------------ chance band

@pytest.fixture
def picklog_db(monkeypatch, tmp_path):
    import picklog
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    picklog._db().close()
    return picklog


def _seed(con, slug, pid, nick, prop, scope, book, line, regrades, lt="standard", t0=T0, opp="Norrland", pslug=None, test=2,
          on_board=1):
    cur = con.execute("INSERT INTO picks(key, logged_at, player, slug, player_id, team, opponent, match_slug, match_start, prop, line, "
                      "line_type, pick, p_pick, grade, units, status, test, scope, book, on_board) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?,?,?)",
                      (f"{slug}|{pid}|{prop}|{scope}|{book}|{line}|{lt}|{pslug}|{test}", _iso(t0), nick,
                       pslug or f"hltvp-{pid}", pid, "Halcyon", opp, slug,
                       _iso(t0 + timedelta(hours=6)), prop, line, lt, "More", 0.6, "B", 0.5, test, scope, book, on_board))
    out = []
    for i, (side, p) in enumerate(regrades):
        at = _iso(t0 + timedelta(minutes=7 * i))
        c = con.execute("INSERT INTO forecasts(pick_id, kind, logged_at, match_start, line, pick, p_pick, p_more, grade) VALUES(?,?,?,?,?,?,?,?,?)",
                        (cur.lastrowid, "first" if i == 0 else "update", at, _iso(t0 + timedelta(hours=6)), line, side, p,
                         p if side == "More" else 1 - p, "B"))
        out.append((c.lastrowid, at, line, side, p))
    return cur.lastrowid, out


def test_band_points_equal_the_saved_forecasts(picklog_db):
    con = sqlite3.connect(picklog_db.DB)
    rnd = random.Random(7)
    saved = []
    for line in (38.5, 37.5):
        _, rows = _seed(con, "slug-900", 4242, "vargo", "kills", "12", "prizepicks", line,
                        [(rnd.choice(("More", "Less")), round(rnd.uniform(0.51, 0.8), 4)) for _ in range(30)])
        saved += rows
    _seed(con, "slug-900", 4242, "vargo", "kills", "12", "underdog", 38.5, [("More", 0.7)])          # another app: not in this band
    _seed(con, "slug-900", 4242, "vargo", "kills", "1", "prizepicks", 19.5, [("More", 0.7)])        # other maps: not in it
    con.commit()
    con.close()
    rd = picklog_db._read_db()
    try:
        pts = A.read_chance(rd, "slug-900", 4242, "kills", "12", "standard", "prizepicks")
    finally:
        rd.close()
    band = A.printed(pts, "kills", lambda e: e)
    assert len(band) == 60
    by = {(b["at"], b["line"]): b for b in band}
    for fid, at, line, side, p in random.Random(3).sample(saved, 10):
        b = by[(at, line)]
        assert b["side"] == ("over" if side == "More" else "under") and b["p"] == round(p, 3)


# ------------------------------------------------------------------------------------------------------------ moves

def _app(platform, pts, full=True, lt="standard"):
    pts = [{"at": _iso(T0 + timedelta(minutes=m)), "line": ln, "kind": k} for m, ln, k in pts]
    return {"platform": platform, "line_type": lt, "label": A._label(platform, lt), "full_series": full, "points": pts,
            "opened": next(({"at": p["at"], "line": p["line"]} for p in pts if p["line"] is not None), None)}


def test_events_newest_first_with_direction():
    apps = [_app("prizepicks", [(0, 25.5, "open"), (60, 24.5, "move"), (90, None, "pulled")]),
            _app("underdog", [(5, 25.5, "open"), (80, 25.5, "payout")])]
    apps[1]["points"][1].update(higher=0.86, lower=1.06)
    ev = A.events(apps)
    assert [e["kind"] for e in ev] == ["pulled", "payout", "move", "open", "open"]
    mv = next(e for e in ev if e["kind"] == "move")
    assert (mv["from"], mv["to"], mv["dir"], mv["toward"]) == (25.5, 24.5, "down", "under")
    assert next(e for e in ev if e["kind"] == "payout")["higher"] == 0.86


def test_first_to_move_only_when_the_order_is_known():
    pp = _app("prizepicks", [(0, 25.5, "open"), (60, 24.5, "move")])
    ud = _app("underdog", [(5, 25.5, "open"), (75, 24.5, "move")])
    f = A.first_to_move([pp, ud])
    assert f["platform"] == "prizepicks" and f["followed"][0]["platform"] == "underdog" and f["followed"][0]["lag_s"] == 900
    ud_close = _app("underdog", [(5, 25.5, "open"), (62, 24.5, "move")])
    assert A.first_to_move([pp, ud_close]) is None                                   # 2 minutes apart: inside one read gap
    assert A.first_to_move([pp, _app("underdog", [(5, 25.5, "open")], full=False)]) is None   # no full move log to compare
    late = _app("underdog", [(70, 24.5, "open")])                                     # listed after the move: not compared
    assert A.first_to_move([pp, late]) is None
    still = _app("underdog", [(5, 25.5, "open")])
    now = (T0 + timedelta(minutes=60)).timestamp()
    assert A.first_to_move([pp, still], now=now + 300) is None                        # not moved, but not read long enough after
    f = A.first_to_move([pp, still], now=now + 700)
    assert f["platform"] == "prizepicks" and f["followed"] == []


def test_first_to_move_respects_the_followers_read_gap():
    """review #4: Underdog is read every 300 s (600 s on backoff) and a move is stamped with Grader's read time - a PrizePicks move
    read at 12:01 and an Underdog move read at 12:05 are not ordered (Underdog may have moved at 12:00:30)."""
    pp = _app("prizepicks", [(0, 25.5, "open"), (61, 24.5, "move")])
    ud = _app("underdog", [(5, 25.5, "open"), (65, 24.5, "move")])
    assert A.first_to_move([pp, ud]) is None
    # ...unless Underdog was READ at its old line after the PrizePicks move (a stored payout change at 25.5 at 12:02)
    ud_seen = _app("underdog", [(5, 25.5, "open"), (62, 25.5, "payout"), (65, 24.5, "move")])
    f = A.first_to_move([pp, ud_seen])
    assert f["platform"] == "prizepicks" and f["followed"][0]["lag_s"] == 240
    # a sighting at the NEW line proves nothing; a platform without a known read gap needs the sighting
    ud_new = _app("underdog", [(5, 25.5, "open"), (62, 24.5, "move"), (70, 24.5, "payout")])
    assert A.first_to_move([pp, ud_new]) is None
    far = _app("underdog", [(5, 25.5, "open"), (90, 24.5, "move")])
    assert A.first_to_move([pp, far])["platform"] == "prizepicks"
    assert A.first_to_move([pp, far], gaps={}) is None
    # every follower must be proven, not just the second mover
    sb = _app("sleeper", [(1, 25.5, "open"), (100, 24.5, "move")])
    assert A.first_to_move([pp, far, sb]) is None                                     # Sleeper: no known read gap, no sighting
    assert A.first_to_move([pp, far, sb], gaps={"prizepicks": 660, "underdog": 660, "sleeper": 660})["platform"] == "prizepicks"


# ------------------------------------------------------------------------------------------------------------ calls

class _Srv:
    def __init__(self, export, picklog):
        self._export, self.picklog = export, picklog

    def _p1_export_printed(self):
        return self._export


def _export_for(rows_meta, pushes_meta=()):
    rows = [{"match": m, "p": p, "over": o, "actual": a, "line": ln, "prop": "kills", "scope": sc, "version": "V", "start": st,
             "logged": lg, "units": 0.5, "forecast_id": fid, "book": "prizepicks"} for fid, m, p, o, a, ln, sc, st, lg in rows_meta]
    pushes = [{"match": m, "p": p, "prop": "kills", "scope": "12", "version": "V", "start": st, "logged": st, "units": 0.5,
               "forecast_id": fid} for fid, m, p, st in pushes_meta]
    return {"at": "2026-12-20T00:00:00+00:00", "rows": rows, "pushes": pushes}


def test_calls_are_the_records_rows_for_this_player(picklog_db, monkeypatch):
    import results_stated as rs
    con = sqlite3.connect(picklog_db.DB)
    meta, mine = [], set()
    rnd = random.Random(11)
    for i in range(24):
        pid, nick = (4242, "vargo") if i % 2 == 0 else (5151, "brandr")
        _, fc = _seed(con, f"hltv-{1000 + i}", pid, nick, "kills", "12", "prizepicks", 30.5 + i % 3, [("More", 0.6)],
                      t0=T0 - timedelta(days=30 - i), opp=f"Team{i}")
        fid = fc[0][0]
        p = rnd.choice((0.52, 0.56, 0.6, 0.66, 0.42, 0.35))
        o = rnd.choice((0, 1))
        meta.append((fid, f"hltv-{1000 + i}", p, o, 30.5 + i % 3 + (2 if o else -2), 30.5 + i % 3, "12",
                     _iso(T0 - timedelta(days=30 - i, hours=-6)), _iso(T0 - timedelta(days=30 - i, hours=-1))))
        if pid == 4242:
            mine.add(fid)
    _, pfc = _seed(con, "hltv-2000", 4242, "vargo", "kills", "12", "prizepicks", 33.0, [("More", 0.6)])
    con.commit()
    con.close()
    export = _export_for(meta, [(pfc[0][0], "hltv-2000", 0.61, _iso(T0))])
    srv = _Srv(export, picklog_db)
    A.reset()
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    x = {"player_id": 4242, "player": "vargo", "nick": "vargo", "prop": "kills", "scope": "12"}
    doc = A.calls_doc(srv, x)
    picks, pushed, _ = rs.rule_picks({"rows": [r for r in export["rows"] if r["forecast_id"] in mine],
                                      "pushes": export["pushes"]})
    counted = [c for c in doc["calls"] if c["counted"] and c["result"] in ("over", "under")]
    assert len(counted) == len(picks)
    assert sum(1 for c in counted if c["grader_side_won"]) == sum(p["win"] for p in picks)
    assert [c for c in doc["calls"] if c["result"] == "push"][0]["line"] == 33.0
    assert all(c["opponent"] and c["opponent"].startswith("Team") for c in doc["calls"] if c["result"] != "push")
    assert [c["start"] for c in doc["calls"]] == sorted((c["start"] for c in doc["calls"]), reverse=True)
    for c in doc["calls"]:
        if c["call"] and c["call"]["p"] < 0.55:
            assert c["call"]["letter"] == "Lean" and not c["counted"]
    if len(counted) >= 5:
        s = doc["summary"]
        assert s["calls"] == len(counted) and s["grader_side"] + s["other_side"] == len(counted)
    else:
        assert doc["summary"] is None
    body = json.dumps(doc).lower()
    assert "hit rate" not in body and "sharp" not in body and "brandr" not in body


def test_calls_summary_needs_five_settled_counted_calls(picklog_db, monkeypatch):
    con = sqlite3.connect(picklog_db.DB)
    meta = []
    for i in range(4):
        _, fc = _seed(con, f"hltv-{3000 + i}", 77, "solo", "kills", "12", "prizepicks", 30.5, [("More", 0.6)], t0=T0 - timedelta(days=i + 1))
        meta.append((fc[0][0], f"hltv-{3000 + i}", 0.62, 1, 33.0, 30.5, "12", _iso(T0 - timedelta(days=i)), _iso(T0 - timedelta(days=i + 1))))
    con.commit()
    con.close()
    A.reset()
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    doc = A.calls_doc(_Srv(_export_for(meta), picklog_db), {"player_id": 77, "nick": "solo", "prop": "kills", "scope": "12"})
    assert len(doc["calls"]) == 4 and doc["summary"] is None and doc["summary_min"] == 5


# ------------------------------------------------------------------------------------------------------------ odds

def test_quote_series_change_points_only():
    rows = [("polymarket", "2026-12-20T10:00:00Z", "Halcyon", 0.55, None, None, 1),
            ("polymarket", "2026-12-20T10:02:00Z", "Halcyon", 0.55, None, None, 1),
            ("polymarket", "2026-12-20T10:04:00Z", "Halcyon", None, 0.56, 0.6, 1),
            ("polymarket", "2026-12-20T10:06:00Z", "Halcyon", 0.9, None, None, 0),
            ("kalshi", "2026-12-20T10:00:00Z", "Norrland", 0.0, None, None, 1)]
    s = A.quote_series(rows)
    assert s == {("polymarket", "Halcyon"): [{"at": "2026-12-20T10:00:00Z", "p": 0.55}, {"at": "2026-12-20T10:04:00Z", "p": 0.58}]}


def test_no_banned_words_in_reasons():
    for text in (A.NO_EXACT_SCORE, json.dumps(A.first_to_move.__doc__)):
        assert "hit rate" not in text.lower() and "sharp" not in text.lower()


def test_index_rebuilt_only_when_the_stored_export_changes(picklog_db, monkeypatch):
    loads = []
    keys = [("2026-12-20T00:00:00+00:00", 100)]

    class Srv(_Srv):
        def _p1_export_printed(self):
            loads.append(1)
            return self._export
    monkeypatch.setattr(A, "_export_key", lambda srv: keys[0])
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    A.reset()
    srv = Srv(_export_for([]), picklog_db)
    t = 1_000_000.0
    A.p1_index(srv, now=t)
    A.p1_index(srv, now=t + 10)                            # inside the check window: nothing read
    A.p1_index(srv, now=t + A.CALLS_CHECK_S + 1)          # looked at again, same stored export: not loaded again
    assert len(loads) == 1
    keys[0] = ("2026-12-20T01:00:00+00:00", 120)
    A.p1_index(srv, now=t + 2 * A.CALLS_CHECK_S + 2)
    assert len(loads) == 2


def test_band_only_when_it_ends_on_the_printed_chance():
    band = [{"at": "a", "line": 20.5, "side": "over", "p": 0.6}, {"at": "b", "line": 21.5, "side": "over", "p": 0.58}]
    rec = {"scout": {"side": "over", "p_side": 0.5804}}
    assert A.verify(rec, {"line": 21.5}, band)
    assert not A.verify({"scout": {"side": "over", "p_side": 0.571}}, {"line": 21.5}, band)    # a later layer: no band
    assert not A.verify({"scout": {"side": "under", "p_side": 0.58}}, {"line": 21.5}, band)
    assert not A.verify({"scout": {"side": None, "p_side": None}}, {"line": 21.5}, band)       # prints no chance
    assert not A.verify(rec, {"line": 22.5}, band)                                              # nothing saved at its line


def test_a_failing_calibration_layer_gives_no_band():
    pts = A.rows_to_points([(_iso(T0), 20.5, "More", 0.6, 0.6)])

    def broken(export):
        raise ValueError("artifact unreadable")
    assert A.printed(pts, "kills", broken) == []


def test_first_to_move_needs_two_platforms_not_two_line_types():
    pp = _app("prizepicks", [(0, 25.5, "open"), (60, 24.5, "move")])
    gob = _app("prizepicks", [(0, 22.5, "open"), (90, 21.5, "move")], lt="goblin")
    assert A.first_to_move([pp, gob]) is None


def test_calls_index_never_built_and_busy_is_a_retry(monkeypatch):
    class Busy:
        def acquire(self, timeout=None):
            return False
    A.reset()
    monkeypatch.setitem(A._IDX, "lock", Busy())
    with pytest.raises(RuntimeError):                     # -> the route's 503 with Retry-After, never an empty list cached
        A.p1_index(object(), now=1.0)


# ------------------------------------------------------------------------------------------------------------ review fixes

def test_whole_line_under_prints_the_logged_side_chance(picklog_db):
    """review #5: a 26.0 Under logged at p_pick 0.58 with p_more 0.36 (push share 0.06) was shown at 58.0% - never 64.0%."""
    con = sqlite3.connect(picklog_db.DB)
    pk, _ = _seed(con, "slug-26", 4242, "vargo", "hs", "12", "prizepicks", 26.0, [])
    con.execute("INSERT INTO forecasts(pick_id, kind, logged_at, line, pick, p_pick, p_more) VALUES(?,?,?,?,?,?,?)",
                (pk, "first", _iso(T0), 26.0, "Less", 0.58, 0.36))
    con.execute("INSERT INTO forecasts(pick_id, kind, logged_at, line, pick, p_pick, p_more) VALUES(?,?,?,?,?,?,?)",
                (pk, "update", _iso(T0 + timedelta(minutes=9)), 26.0, "Less", 0.6, 0.35))
    con.commit()
    con.close()
    rd = picklog_db._read_db()
    try:
        pts = A.read_chance(rd, "slug-26", 4242, "hs", "12", "standard", "prizepicks")
    finally:
        rd.close()
    band = A.printed(pts, "hs", lambda e: e)
    assert [(b["side"], b["p"]) for b in band] == [("under", 0.58), ("under", 0.6)]


def test_band_reads_board_grades_of_this_platform_only(picklog_db):
    """review #11: a member-typed line (test 0, no board provenance) or a NULL-book row never enters an Underdog band."""
    con = sqlite3.connect(picklog_db.DB)
    _seed(con, "slug-77", 4242, "vargo", "kills", "12", "underdog", 30.5, [("More", 0.61)])
    _seed(con, "slug-77", 4242, "vargo", "kills", "12", "underdog", 29.5, [("More", 0.7)], test=0, on_board=0)
    pk, _ = _seed(con, "slug-77", 4242, "vargo", "kills", "12", "underdog", 28.5, [("More", 0.8)])
    con.execute("UPDATE picks SET book = NULL WHERE id = ?", (pk,))
    con.commit()
    con.close()
    rd = picklog_db._read_db()
    try:
        pts = A.read_chance(rd, "slug-77", 4242, "kills", "12", "standard", "underdog")
    finally:
        rd.close()
    assert [(p["line"], p["p"]) for p in pts] == [(30.5, 0.61)]


def _calls_fixture(picklog_db, seeds):
    """seeds: [(pid, nick, pslug, prop, scope, match, p, over)] -> export (Record rows for each)."""
    con = sqlite3.connect(picklog_db.DB)
    meta = []
    for i, (pid, nick, pslug, prop, scope, match, p, o) in enumerate(seeds):
        _, fc = _seed(con, match.replace(":", "-"), pid, nick, prop, scope, "prizepicks", 20.5 + i % 3, [("More", 0.6)],
                      t0=T0 - timedelta(days=40 - i), opp=f"Team{i}", pslug=pslug)
        meta.append((fc[0][0], match, p, o, 25.0 if o else 15.0, 20.5 + i % 3, scope,
                     _iso(T0 - timedelta(days=40 - i, hours=-6)), _iso(T0 - timedelta(days=40 - i, hours=-1))))
    con.commit()
    con.close()
    rows = []
    for (fid, m, p, o, a, ln, sc, st, lg), sd in zip(meta, seeds):
        rows.append({"match": m, "p": p, "over": o, "actual": a, "line": ln, "prop": sd[3], "scope": sc, "start": st, "logged": lg,
                     "units": 0.5, "forecast_id": fid, "book": "prizepicks"})
    return {"at": "2026-12-20T00:00:00+00:00", "rows": rows, "pushes": []}


def test_calls_never_attach_another_players_calls(picklog_db, monkeypatch):
    """review #1: id 17497 is YEKINDAR's BO3.gg id and may be another player's HLTV id - a pre-switch row (BO3.gg slug) or a row
    whose nick differs never shows under this player."""
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    ex = _calls_fixture(picklog_db, [
        (17497, "vargo", None, "kills", "12", "hltv:9001", 0.62, 1),                      # this player (HLTV-keyed)
        (17497, "YEKINDAR", "yekindar", "kills", "12", "hltv:9002", 0.62, 1),             # BO3.gg-era row, same number
        (17497, "vargo", "vargo", "kills", "12", "hltv:9003", 0.62, 1),                   # BO3.gg-era slug, even the same nick
        (17497, "otherguy", None, "kills", "12", "hltv:9004", 0.62, 1),                   # HLTV slug, another nick
    ])
    A.reset()
    doc = A.calls_doc(_Srv(ex, picklog_db), {"player_id": 17497, "nick": "vargo", "prop": "kills", "scope": "12"})
    assert [c["match"] for c in doc["calls"]] == ["hltv:9001"]
    c = doc["calls"][0]
    assert c["player_source"] == "hltv" and c["player_id"] == 17497 and c["line_type"] == "standard" and c["forecast_id"]
    assert c["call"]["grade"] == "B" and c["call"]["grade_saved"] is True


def test_calls_summary_counts_the_rows_own_market_only(picklog_db, monkeypatch):
    """review #2: 5 Kills Maps 1-2 calls and 5 HS Map 1 calls - the summary of a Kills Maps 1-2 row averages its own 5 only."""
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    seeds = [(55, "solo", None, "kills", "12", f"hltv:{700 + i}", 0.62, 1) for i in range(5)]
    seeds += [(55, "solo", None, "hs", "1", f"hltv:{800 + i}", 0.62, 0) for i in range(5)]
    ex = _calls_fixture(picklog_db, seeds)
    import results_view
    monkeypatch.setattr(results_view, "MAP1_RESULTS_MIN_STAKED", 0)
    import results_stated
    monkeypatch.setattr(results_stated, "MAP1_RESULTS_MIN_STAKED", 0)
    A.reset()
    doc = A.calls_doc(_Srv(ex, picklog_db), {"player_id": 55, "nick": "solo", "prop": "kills", "scope": "12"})
    assert len(doc["calls"]) == 10 and sum(c["same_market"] for c in doc["calls"]) == 5
    s = doc["summary"]
    kills = [r for r in ex["rows"] if r["prop"] == "kills"]
    assert (s["stat"], s["scope"], s["calls"]) == ("kills", "12", 5)
    assert s["avg_line"] == round(sum(r["line"] for r in kills) / 5, 2) and s["avg_result"] == 25.0
    A.reset()
    hs = A.calls_doc(_Srv(ex, picklog_db), {"player_id": 55, "nick": "solo", "prop": "hs", "scope": "12"})
    assert hs["summary"] is None                                       # no HS Maps 1-2 calls: no summary at all


def test_potd_flag_matches_the_records_match_key(picklog_db, monkeypatch):
    """review #3: the pick log says hltv-<id>, the Record's export hltv:<id> - unstubbed, the POTD call is flagged."""
    import potd
    ex = _calls_fixture(picklog_db, [(88, "ace", None, "kills", "12", "hltv:5555", 0.62, 1),
                                     (88, "ace", None, "kills", "12", "hltv:5556", 0.62, 0)])
    con = sqlite3.connect(picklog_db.DB)
    pick_id = con.execute("SELECT id FROM picks WHERE match_slug = 'hltv-5555'").fetchone()[0]
    con.close()
    monkeypatch.setattr(potd, "picks", lambda sport: [{"settle": {"pick_id": pick_id}}] if sport == "cs2" else [])
    A.reset()
    doc = A.calls_doc(_Srv(ex, picklog_db), {"player_id": 88, "nick": "ace", "prop": "kills", "scope": "12"})
    assert {c["match"]: c["potd"] for c in doc["calls"]} == {"hltv:5555": True, "hltv:5556": False}


def test_sel1_calls_show_as_lean_by_logged_time(picklog_db, monkeypatch):
    """review #14: CS2 kills letters show as Lean on the board since sel-1 (2026-12-18 03:02 UTC); the count is unchanged."""
    c = A._call({"p": 0.7, "over": 1, "prop": "kills", "scope": "12", "logged": "2026-12-19T00:00:00+00:00", "line": 20.5,
                 "actual": 25.0}, False, {"grade": "A-"})
    assert (c["letter"], c["grade"], c["counted"]) == ("Lean", "Lean", True)
    c = A._call({"p": 0.7, "over": 1, "prop": "kills", "scope": "12", "logged": "2026-12-17T00:00:00+00:00", "line": 20.5,
                 "actual": 25.0}, False, {"grade": "A-"})
    assert (c["letter"], c["grade"]) == ("A-", "A-")
    c = A._call({"p": 0.7, "over": 1, "prop": "hs", "scope": "12", "logged": "2026-12-19T00:00:00+00:00", "line": 8.5,
                 "actual": 9.0}, False, {"grade": "LEAN"})
    assert (c["letter"], c["grade"]) == ("A-", "Lean")


# a live P1 row's shape (Dec 20, ~1.7 KB): the challengers / candidates the calls index never reads ride along
_LIVE_ROW = {"match": "hltv:2401199", "p": 0.499, "over": 1, "lam": 8.78, "actual": 11.0, "line": 8.5, "prop": "hs", "scope": "12",
             "version": "d8e6aa621b", "revision": "N0 pinned (n0-r4)", "units": 0, "forecast_id": 311218,
             "logged": "2026-12-19T10:03:09+00:00", "start": "2026-12-19T12:00:00+00:00", "book": "prizepicks",
             "challengers": {f"ch-{i:03d}-abcdef12": {"p": 0.507534713420603, "p_base": 0.499, "lam": 8.570754067636212,
                                                       "lam_base": 8.783} for i in range(7)},
             "lm0": {"id": "lm-0", "version": "lm-0/2026-10-23", "live_source": "perf-cm2", "eligible": False,
                     "reason": "live grade not on the old pipeline (the margin never applies)"},
             "cands": {k: {"id": k, "version": f"{k}/2026-10-23", "constants_sha": "3d00b8c801fb160f96368e8e5b743f4d699fbac2fd920a"
                                                                                  "610febef0db0744b33",
                           "prop": "hs", "scope": "12", "live_source": "perf-cm2", "live": {"p_more": 0.499}, "eligible": False,
                           "reason": f"not a {k} cell (hs 12)"} for k in ("rm1", "th1")}}


def _learning_db(path, export):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    con.execute("INSERT INTO meta VALUES ('p1_units', ?)", (json.dumps(export),))
    con.commit()
    con.close()


def test_thin_export_gives_the_records_own_filtered_rows(tmp_path):
    """review #6: the thin SQLite read and the full export give the Record the same rows (rec-b1 hidden rows - lm0 as an object
    and as a JSON string - and the Map 1 hold included)."""
    import results_stated as rs
    rows = []
    for i in range(60):
        r = json.loads(json.dumps(_LIVE_ROW))
        r.update(forecast_id=1000 + i, scope="1" if i % 5 == 0 else "12", units=0.5 if i % 3 else 0,
                 logged=f"2026-{10 + i % 3:02d}-2{i % 9}T10:00:00+00:00", p=0.4 + (i % 7) / 20, over=i % 2)
        if i % 4 == 0:
            r["lm0"] = dict(r["lm0"], live_source="perf-cm2-bo3 (x)")
        if i % 8 == 1:
            r["lm0"] = json.dumps({"live_source": "perf-cm2-bo3"})
        if i % 11 == 0:
            r.pop("lm0")
        rows.append(r)
    pushes = [{"match": "hltv:1", "p": 0.61, "prop": "kills", "scope": "12", "start": "2026-12-01T00:00:00+00:00",
               "logged": "2026-11-30T00:00:00+00:00", "units": 1, "forecast_id": 99, "version": "v"}]
    full = {"at": "2026-12-20T00:00:00+00:00", "rows": rows, "pushes": pushes, "challengers": ["x"]}
    _learning_db(tmp_path / "learning.db", full)
    thin = A.thin_export(tmp_path / "learning.db")
    assert thin["at"] == full["at"] and len(thin["rows"]) == 60 and len(thin["pushes"]) == 1
    for mi in (0, 10 ** 6):
        a, b = rs.rule_picks(full, mi), rs.rule_picks(thin, mi)
        assert a[0] == b[0] and a[1] == b[1]
    assert [r["forecast_id"] for r in A._filtered(full)[0]] == [r["forecast_id"] for r in A._filtered(thin)[0]]
    assert sum(rs.hidden_from_members(r) for r in thin["rows"]) == sum(rs.hidden_from_members(r) for r in rows) > 0
    assert A.thin_export(tmp_path / "missing.db") == {}


def test_index_memory_at_live_size_with_live_row_shapes(picklog_db, tmp_path):
    """review #6: 17,234 Record rows of the live shape (~1.7 KB each, ~29 MB stored): the thin read + index stay small."""
    import time
    import tracemalloc
    n = 17234
    con = sqlite3.connect(picklog_db.DB)
    rows = []
    for i in range(n):
        pid = 1000 + i % 900
        cur = con.execute("INSERT INTO picks(key, player, slug, player_id, team, opponent, match_slug, prop, scope, book, test) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,2)", (f"k{i}", f"nick{pid}", f"hltvp-{pid}", pid, "Team A", f"Opp {i % 300}",
                                                             f"hltv-{i}", "hs", "12", "prizepicks"))
        f = con.execute("INSERT INTO forecasts(pick_id, logged_at, line, pick, p_pick, grade) VALUES(?,?,?,?,?,?)",
                        (cur.lastrowid, "2026-12-06T00:00:00+00:00", 8.5, "More", 0.6, "B"))
        r = dict(_LIVE_ROW, forecast_id=f.lastrowid, match=f"hltv:{i}", p=0.6, over=i % 2)
        rows.append(r)
    con.commit()
    con.close()
    export = {"at": "2026-12-20T00:00:00+00:00", "rows": rows, "pushes": []}
    _learning_db(tmp_path / "learning.db", export)
    stored = (tmp_path / "learning.db").stat().st_size
    del rows, export
    tracemalloc.start()
    t0 = time.time()
    thin = A.thin_export(tmp_path / "learning.db")
    by_id = A.build_index(thin, picklog_db._read_db)
    del thin
    took = time.time() - t0
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert sum(len(v) for v in by_id.values()) == n
    print(f"thin read + index of {n:,} live-shaped rows ({stored / 1e6:.1f} MB stored): {took:.2f}s, "
          f"retained {cur / 1e6:.1f} MB, Python peak {peak / 1e6:.1f} MB")
    assert cur < 40e6 and peak < 60e6


def test_odds_keep_the_newest_prices_past_the_cap(tmp_path, monkeypatch):
    """review #7: a match listed for days keeps its NEWEST quotes past the read cap (complete=false says so)."""
    db = tmp_path / "ml.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE ml_quotes (match_id TEXT, platform TEXT, received_ts TEXT, team_name TEXT, prob REAL, bid REAL, "
                "ask REAL, usable INTEGER)")
    con.execute("CREATE TABLE ml_forecasts (match_id TEXT, logged_ts TEXT, prob_a REAL, team_a TEXT, team_b TEXT, platform TEXT, "
                "available INTEGER, model_version TEXT)")
    for i in range(50):
        con.execute("INSERT INTO ml_quotes VALUES (?,?,?,?,?,?,?,?)", ("hltv:1", "polymarket", f"2026-12-{1 + i // 24:02d}T{i % 24:02d}:00:00Z",
                                                                       "Halcyon", 0.40 + i / 200, None, None, 1))
    con.execute("INSERT INTO ml_quotes VALUES (?,?,?,?,?,?,?,?)", ("hltv:1", "polymarket", "2026-12-09T00:00:00Z", "Halcyon", 0.99, None, None, 0))
    con.commit()
    con.close()
    import workspace_api as wa
    monkeypatch.setattr(wa, "event_id", lambda x: ("hltv:1", "canonical"))
    monkeypatch.setattr(wa, "record_of", lambda x: {"event": {"teams": ["Halcyon", "Norrland"], "start_utc": "2026-12-10T00:00:00Z"}})
    monkeypatch.setattr(A, "QUOTES_MAX", 10)
    doc = A.odds_doc(None, {}, path=db)
    pts = doc["series"][0]["points"]
    assert doc["complete"] is False and len(pts) == 10 and pts[-1]["p"] == round(0.40 + 49 / 200, 3)
    assert all(p["p"] != 0.99 for p in pts)                          # unusable rows never count toward the cap or the series

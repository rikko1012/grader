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
                r = dict(r, p=0.5 + (r["p"] - 0.5) * 0.5, p_raw=r["p"])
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


def _seed(con, slug, pid, nick, prop, scope, book, line, regrades, lt="standard", t0=T0, opp="Norrland"):
    cur = con.execute("INSERT INTO picks(key, logged_at, player, slug, player_id, team, opponent, match_slug, match_start, prop, line, "
                      "line_type, pick, p_pick, grade, units, status, test, scope, book) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',2,?,?)",
                      (f"{slug}|{pid}|{prop}|{scope}|{book}|{line}|{lt}", _iso(t0), nick, nick, pid, "Halcyon", opp, slug,
                       _iso(t0 + timedelta(hours=6)), prop, line, lt, "More", 0.6, "B", 0.5, scope, book))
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
    assert A.first_to_move([pp, ud_close]) is None                                   # 2 minutes apart: inside one poll window
    assert A.first_to_move([pp, _app("underdog", [(5, 25.5, "open")], full=False)]) is None   # no full move log to compare
    late = _app("underdog", [(70, 24.5, "open")])                                     # listed after the move: not compared
    assert A.first_to_move([pp, late]) is None
    still = _app("underdog", [(5, 25.5, "open")])
    f = A.first_to_move([pp, still])
    assert f["platform"] == "prizepicks" and f["followed"] == []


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
    x = {"player_id": 4242, "player": "vargo", "nick": "vargo"}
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
    doc = A.calls_doc(_Srv(_export_for(meta), picklog_db), {"player_id": 77, "nick": "solo"})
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


def test_index_memory_at_live_size(picklog_db):
    """17,216 Record rows on live (Dec 20): the compact index stays small and builds fast."""
    import time
    import tracemalloc
    con = sqlite3.connect(picklog_db.DB)
    meta = []
    for i in range(17216):
        pid = 1000 + i % 900
        cur = con.execute("INSERT INTO picks(key, player, player_id, team, opponent, match_slug, prop, scope, book, test) "
                          "VALUES(?,?,?,?,?,?,?,?,?,2)", (f"k{i}", f"nick{pid}", pid, "Team A", f"Opp {i % 300}", f"hltv-{i}", "kills", "12", "prizepicks"))
        f = con.execute("INSERT INTO forecasts(pick_id, logged_at, line, pick, p_pick) VALUES(?,?,?,?,?)", (cur.lastrowid, "2026-12-01T00:00:00+00:00", 30.5, "More", 0.6))
        meta.append((f.lastrowid, f"hltv-{i}", 0.6, i % 2, 32.0, 30.5, "12", f"2026-11-{1 + i % 28:02d}T10:00:00+00:00", "2026-12-06T00:00:00+00:00"))
    con.commit()
    con.close()
    export = _export_for(meta)
    tracemalloc.start()
    t0 = time.time()
    by_id = A.build_index(export, picklog_db._read_db)
    took = time.time() - t0
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert sum(len(v) for v in by_id.values()) == 17216
    print(f"index of 17,216 calls: {took:.2f}s, retained {cur / 1e6:.1f} MB, peak {peak / 1e6:.1f} MB")
    assert cur < 40e6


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

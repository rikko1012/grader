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


def _settled(con, i, *, pid=4242, nick="vargo", p=.62, actual=33, line=30.5, book="prizepicks",
             variant="standard", scope="12", when=None):
    when = when or T0 - timedelta(hours=8 + i % 220)
    match = 7000000 + i
    slug = f"hltv-{match}"
    side = "More" if p >= .5 else "Less"
    pk, fc = _seed(con, slug, pid, nick, "kills", scope, book, line, [(side, max(p, 1 - p))],
                   lt=variant, t0=when, opp=f"Team{i}")
    parts = [actual // len(scope)] * (len(scope) - 1)
    parts.append(actual - sum(parts))
    detail = {"source": "hltv", "identity": "hltv id", "hltv_match": match, "maps_used": [int(n) for n in scope],
              "per_map": [[k, k // 2] for k in parts]}
    con.execute("UPDATE picks SET test=?,on_board=1,status=?,actual=?,result=? WHERE id=?",
                (2 if i % 2 else 0, "push" if actual == line else "settled", actual, json.dumps(detail), pk))
    con.execute("UPDATE forecasts SET units=.5 WHERE pick_id=?", (pk,))
    row = {"forecast_id": fc[0][0], "match": slug, "prop": "kills", "scope": scope, "version": "V",
           "start": _iso(when + timedelta(hours=6)), "logged": _iso(when), "units": .5, "p": p}
    if actual != line:  # product_units intentionally leaves these fields off a push
        row.update(actual=actual, book=book, line=line, over=int(actual > line))
    return row


def _board(**kw):
    return dict({"player_id": 4242, "nick": "vargo", "player": "vargo", "prop": "kills", "scope": "12",
                 "book": "prizepicks", "match_id": "hltv:900", "start": _iso(T0 + timedelta(hours=5))}, **kw)


def _doc(picklog_db, monkeypatch, rows, pushes=(), **kw):
    export = {"at": _iso(T0), "rows": rows, "pushes": list(pushes)}
    A.reset()
    monkeypatch.setattr(A, "_potd_keys", lambda reader: set())
    return A.calls_doc(_Srv(export, picklog_db), _board(**kw), now=T0.timestamp())


def test_calls_are_the_records_rows_for_this_player(picklog_db, monkeypatch):
    import results_stated as rs
    con = sqlite3.connect(picklog_db.DB)
    rows, mine = [], []
    rnd = random.Random(11)
    for i in range(24):
        pid, nick = (4242, "vargo") if i % 2 == 0 else (5151, "brandr")
        p = rnd.choice((0.52, 0.56, 0.6, 0.66, 0.42, 0.35))
        rows.append(_settled(con, i, pid=pid, nick=nick, p=p, line=30.5 + i % 3, actual=rnd.choice((28, 35))))
        if pid == 4242:
            mine.append(rows[-1])
    pushes = [_settled(con, 25, line=33, actual=33)]
    con.commit()
    con.close()
    doc = _doc(picklog_db, monkeypatch, rows, pushes)
    picks, pushed, _ = rs.rule_picks({"rows": mine, "pushes": pushes})
    counted = [c for c in doc["calls"] if c["counted"] and c["result"] in ("over", "under")]
    assert len(counted) == len(picks) > 0
    assert sum(1 for c in counted if c["grader_side_won"]) == sum(p["win"] for p in picks)
    assert [c for c in doc["calls"] if c["result"] == "push"][0]["line"] == 33.0
    assert all(c["opponent"] and c["opponent"].startswith("Team") for c in doc["calls"] if c["result"] != "push")
    assert [c["start"] for c in doc["calls"]] == sorted((c["start"] for c in doc["calls"]), reverse=True)
    for c in doc["calls"]:
        if c["call"]["p"] < 0.55:
            assert c["call"]["letter"] is None and not c["call"]["grade_saved"] and not c["counted"]
    if len(counted) >= 5:
        s = doc["summary"]
        assert s["calls"] == len(counted) and s["grader_side"] + s["other_side"] == len(counted)
    else:
        assert doc["summary"] is None
    body = json.dumps(doc).lower()
    assert "hit rate" not in body and "sharp" not in body and "brandr" not in body


def test_calls_summary_needs_five_settled_counted_calls(picklog_db, monkeypatch):
    con = sqlite3.connect(picklog_db.DB)
    rows = [_settled(con, i) for i in range(5)]
    con.commit()
    con.close()
    doc = _doc(picklog_db, monkeypatch, rows[:4])
    assert len(doc["calls"]) == 4 and doc["summary"] is None and doc["summary_min"] == 5
    assert _doc(picklog_db, monkeypatch, rows)["summary"]["calls"] == 5


def test_calls_cache_is_scoped_to_requested_offer(monkeypatch):
    import archive_api as api
    import workspace_api as wa
    monkeypatch.setattr(api, "_cs2_row", lambda srv, q: q)
    monkeypatch.setattr(api, "_serve", lambda h, srv, key, fn, ttl: key)
    monkeypatch.setattr(wa, "record_of", lambda x: {})
    board = _board(id="abc", line=32.5)
    key = api._cs2(None, None, board, "calls")
    for change in ({"prop": "hs"}, {"scope": "123"}, {"book": "underdog"}, {"player_id": 1234},
                   {"odds_type": "goblin"}, {"match_id": "hltv:901"}, {"line": 31.5}, {"nick": "other"}):
        assert api._cs2(None, None, dict(board, **change), "calls") != key


def test_14_rows_do_not_join_wrong_player_or_market(picklog_db, monkeypatch):
    con = sqlite3.connect(picklog_db.DB)
    all_rows = [_settled(con, i, pid=4242 if i != 12 else 5633,
                         when=T0 - timedelta(days=40 if i == 12 else 4, minutes=i),
                         p=.53 if i == 8 else .38 if i == 13 else .62, line=33 if i == 7 else 30.5,
                         book="underdog" if i == 9 else "prizepicks", variant="goblin" if i == 10 else "standard",
                         scope="123" if i == 11 else "12") for i in range(14)]
    con.commit()
    con.close()
    doc = _doc(picklog_db, monkeypatch, all_rows[:7] + all_rows[8:], [all_rows[7]])
    assert doc["total"] == 10  # the name-only join used to return 14, including another player's match
    assert {c["match"] for c in doc["calls"]} == {A._hltv_key(all_rows[i]["match"]) for i in (*range(9), 13)}
    assert all(c["player_source"] == "hltv" and c["player_id"] == 4242 and c["line_type"] == "standard"
               and c["forecast_id"] and c["pick_id"] and c["logged_at"] < c["start"] for c in doc["calls"])
    active = [c for c in doc["calls"] if c["call"]["side"] == "over"]
    assert len(active) == 9 and sum(c["result"] == "push" for c in active) == 1
    assert sum(c["counted"] and c["result"] != "push" for c in active) == 7
    assert sum(c["call"]["grade_saved"] for c in active) == 8


def test_logged_hold_exact_source_and_frozen_pick_id(picklog_db, monkeypatch):
    con = sqlite3.connect(picklog_db.DB)
    held, other, wrong_source = [_settled(con, i) for i in range(3)]
    pk = con.execute("SELECT pick_id FROM forecasts WHERE id=?", (held["forecast_id"],)).fetchone()[0]
    con.execute("UPDATE picks SET slug='bo3-4242' WHERE id=(SELECT pick_id FROM forecasts WHERE id=?)",
                (wrong_source["forecast_id"],))
    con.commit()
    con.close()
    held.update(match="hltv:7000000")
    A.reset()
    monkeypatch.setattr(A, "_potd_keys", lambda reader: {pk})
    export = {"at": _iso(T0), "rows": [held, other, wrong_source], "pushes": []}
    calls = A.calls_doc(_Srv(export, picklog_db), _board(), now=T0.timestamp())["calls"]
    assert [(c["match"], c["potd"]) for c in calls] == [("hltv:7000000", True), ("hltv:7000001", False)]
    assert all(not c["call"]["grade_saved"] and c["call"]["letter"] is None for c in calls)
    assert len(calls) == sum(c["counted"] for c in calls)



@pytest.mark.parametrize("row_patch", [
    {"logged": "2026-12-20T04:00:00"}, {"start": "2026-12-21T10:00:00Z"}, {"line": 31.5},
    {"actual": 25}, {"over": 0}, {"p": .39}, {"p": .63}, {"book": "underdog"}, {"prop": "hs"}, {"scope": "123"},
    {"match": "hltv-07000000"}, {"lm0": {"live_source": "held-bo3"}}, {"forecast_id": True},
])
def test_inconsistent_record_is_omitted(picklog_db, monkeypatch, row_patch):
    con = sqlite3.connect(picklog_db.DB)
    row = _settled(con, 0)
    con.commit()
    con.close()
    assert not _doc(picklog_db, monkeypatch, [dict(row, **row_patch)])["calls"]


@pytest.mark.parametrize("action", [
    "UPDATE picks SET status='open'", "UPDATE picks SET test=1", "UPDATE picks SET line_type=NULL",
    "UPDATE picks SET line=29.5", "UPDATE picks SET on_board=0", "UPDATE picks SET on_board=2",
    "UPDATE picks SET player_id=1234", "UPDATE picks SET team=opponent", "UPDATE picks SET actual=40",
    "UPDATE picks SET result=NULL", "UPDATE picks SET result='{'", "UPDATE forecasts SET pick='Less'",
    "UPDATE forecasts SET logged_at=match_start", "UPDATE forecasts SET match_start=NULL",
    "UPDATE picks SET result=json_set(result,'$.source','other')",
    "UPDATE picks SET result=json_set(result,'$.hltv_match',999)",
    "UPDATE picks SET result=json_set(result,'$.identity','date window')",
    "UPDATE picks SET result=json_set(result,'$.maps_used[1]',3)",
    "UPDATE picks SET result=json_set(result,'$.per_map[0][0]',8)",
])
def test_unverified_forecasts_are_omitted(picklog_db, monkeypatch, action):
    con = sqlite3.connect(picklog_db.DB)
    row = _settled(con, 0)
    con.execute(action)
    con.commit()
    con.close()
    assert not _doc(picklog_db, monkeypatch, [row])["calls"]


def test_ambiguous_units_and_inexact_grades(picklog_db, monkeypatch):
    con = sqlite3.connect(picklog_db.DB)
    one = _settled(con, 0)
    other = _settled(con, 0, book="underdog")
    legacy = _settled(con, 1, when=T0 - timedelta(days=40))
    future = _settled(con, 2, when=T0 - timedelta(hours=1))
    con.commit()
    con.close()
    for rows in ([one, one], [one, other], [legacy], [future]):
        assert not _doc(picklog_db, monkeypatch, rows)["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], match_id="hltv:7000000")["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], match_id=None)["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], match_id="legacy:1234")["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], odds_type="demon")["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], book="underdog")["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], prop="hs")["calls"]
    assert not _doc(picklog_db, monkeypatch, [one], scope="123")["calls"]
    adjusted = _doc(picklog_db, monkeypatch, [dict(one, p=.59, p_raw=.62, cal_v="ec-1:fixture")])["calls"][0]
    assert adjusted["call"] == {"side": "over", "p": .59, "grade_saved": False, "letter": None}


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


def test_index_memory_at_live_size(picklog_db):
    """17,216 Record rows on live (Dec 20): the compact index stays small and builds fast."""
    import time
    import tracemalloc
    con = sqlite3.connect(picklog_db.DB)
    rows = [_settled(con, i, pid=1000 + i % 900, nick=f"nick{1000 + i % 900}") for i in range(17216)]
    con.commit()
    con.close()
    export = {"at": _iso(T0), "rows": rows, "pushes": []}
    tracemalloc.start()
    t0 = time.time()
    by_id = A.build_index(export, picklog_db._read_db)
    took = time.time() - t0
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert sum(len(v) for v in by_id.values()) == 17216
    print(f"index of 17,216 calls: {took:.2f}s, retained {cur / 1e6:.1f} MB, peak {peak / 1e6:.1f} MB")
    assert cur < 40e6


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

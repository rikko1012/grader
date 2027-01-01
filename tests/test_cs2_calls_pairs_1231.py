"""Offline replay of the existing scheduled settlement + player research reads."""
from datetime import timedelta
import json
import sqlite3
from types import SimpleNamespace

import pytest

import archive_cs2 as A
import learning
import matchid
import membudget
import player_research_cs2 as P
from tests.test_archive_1220 import _iso, _seed, picklog_db  # noqa: F401
from tests.test_cs2_calls_cold_1231 import T0, ready, request_calls, slate, verify  # noqa: F401


MID, PID = 8100000, 4040
START = T0 - timedelta(hours=30)


def test_unpublished_index_keeps_one_single_flight_key_until_real_export(slate, tmp_path, monkeypatch):
    srv, board, ids = slate
    first = A.calls_generation(board)
    with monkeypatch.context() as m:
        m.setattr(learning, "DB_PATH", tmp_path / "not-yet-published.db")
        for _ in range(3):
            A._IDX["checked"] = float("-inf")
            state = A.p1_index(srv, market=("hs", "12"))
            assert not state["at"] and A.calls_generation(board) == first
    A._IDX["checked"] = float("-inf")
    verify(A.calls_doc(srv, board, bounded=True), ids)
    assert A.calls_generation(board) != first


def _receipt(db, mid=MID, book="underdog", start=START):
    s = dict(original=_iso(start), start_lo=_iso(start), start_hi=_iso(start), relisted=[],
             decision="grade" if book == "underdog" else "unchanged", rule_verified=book == "underdog",
             source=f"HLTV schedule time of match {mid}")
    db.execute("UPDATE picks SET result=?, actual_maps=?, settled_at=?, lambda=18 WHERE match_slug=? AND book=?",
               (json.dumps(dict(schedule=s)), '["de_mirage","de_ancient"]', _iso(start+timedelta(hours=2)), f"hltv-{mid}", book))


def _game(mid=MID, start=START, *, status="done", source_rows=False):
    rows, board = [], []
    for n, name, k, hs, lose in [(1, "Mirage", 16, 9, 7), (2, "Ancient", 15, 8, 11)]:
        rows.append([mid, start.date(), "Fixture", False, "bo3", n, mid*2+n, name, 101, 202,
                     "Halcyon", "Norrland", 13, lose, 2, 0, 13+lose, 5, 11, status])
        board.append([mid*2+n, mid, PID, "SkaterX", 101, k, 10, None, None, None, hs, 6,
                      None, None, None, None, None, None, 13, lose, 202])
    if source_rows:
        return rows, board
    games = P._games(rows)
    P._boards(games, board)
    return games


@pytest.fixture
def pair(slate, request_calls, monkeypatch):
    srv, _, ids = slate
    clock = [50.]
    monkeypatch.setattr(P, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(P, "_MEM", membudget.BudgetLRU("fixture", 1))
    monkeypatch.setattr(P, "_CALL_BATCH", membudget.BudgetLRU("fixture_refs", 1))
    monkeypatch.setattr(P.source, "_run", lambda *a: pytest.fail("no extra reads"))
    monkeypatch.setattr(P.hltv, "_connect", lambda *a: pytest.fail("no production reads"))
    monkeypatch.setattr(matchid, "_ensure", lambda: pytest.fail("no implicit refresh"))
    monkeypatch.setitem(matchid._S, "index", None)
    with sqlite3.connect(srv.picklog.DB) as db:
        _receipt(db)
    db.close()
    def put(games, *extra):
        clock[0] += 1
        P._cached(("games", *games, *extra), P.TTL, lambda: games)
    return srv, ids, clock, put


def test_late_proof_never_reloads_p1_and_expires_from_shared_answers(pair, request_calls, monkeypatch):
    srv, ids, clock, put = pair
    shared, joins = {}, []
    query = A._meta_for
    def once(key, fn, **kw):
        if key not in shared:
            v = fn()
            if v[0] == 200:
                shared[key] = v
            return v
        return shared[key]
    def track(*args):
        joins.append(1)
        return query(*args)
    srv.shared = once
    monkeypatch.setattr(A, "_meta_for", track)
    cold = ready(request_calls)
    assert cold["total"] == 6 and cold["complete"] is False
    assert cold["summary"] is None
    assert ready(request_calls) == cold
    put(_game())
    doc = ready(request_calls)
    verify(doc, ids)
    assert all(k not in json.dumps(doc) for k in ("schedule", "actual_maps", "lambda", "_completed", "Mirage"))
    assert ready(request_calls) == doc
    clock[0] += P.TTL
    assert ready(request_calls) == cold and len(joins) == 1


@pytest.mark.parametrize("change", [
    {}, {"hltv_match": MID+1}, {"hltv_match": str(MID)}, {"headshot_sources": ["unknown", "hltv"]},
    {"headshot_sources": ["hltv", "hltv"]}, {"headshot_sources": ["cito"]},
    {"per_map": [[16, 8], [15, 9]]}, {"per_map": [[15, 9], [16, 8]]},
    {"per_map": [[16, 9], [15, 8.0]]}, {"per_map": [[16, 9], [15, None]]},
    {"rule_pending": True}, {"forfeited_maps": [1]}, {"source": "hltv"},
])
def test_delayed_headshots_need_two_exact_official_maps(pair, request_calls, change):
    srv, ids, _, put = pair
    with sqlite3.connect(srv.picklog.DB) as db:
        where = " WHERE match_slug='hltv-8100000'"
        receipt = json.loads(db.execute("SELECT result FROM picks" + where).fetchone()[0])
        receipt.update(hltv_match=MID, headshot_sources=["cito", "hltv"], per_map=[[16,9], [15,8]])
        receipt.update(change)
        db.execute("UPDATE picks SET result=?" + where, (json.dumps(receipt),))
    db.close()
    assert [r["forecast_id"] for r in ready(request_calls)["calls"]] == ids[1:]
    put(_game())
    doc = ready(request_calls)
    if change:
        assert [r["forecast_id"] for r in doc["calls"]] == ids[1:]
    else:
        verify(doc, ids)
        assert not any(f in json.dumps(doc) for f in ("per_map", "headshot_sources", "cito", "schedule"))


@pytest.mark.parametrize("margin,accepted", [(1800, True), (1799, False), (-1, False)])
def test_revision_must_clear_original_as_well_as_actual_start(pair, request_calls, margin, accepted):
    srv, ids, _, put = pair
    logged = START - timedelta(hours=6)
    original = logged + timedelta(seconds=margin)
    with sqlite3.connect(srv.picklog.DB) as db:
        db.execute("UPDATE picks SET logged_at=?,result=json_set(result,'$.schedule.original',?) "
                   "WHERE match_slug='hltv-8100000'", (_iso(logged-timedelta(hours=2)), _iso(original)))
    db.close()
    put(_game())
    assert [r["forecast_id"] for r in ready(request_calls)["calls"]] == (ids if accepted else ids[1:])


def test_budget_exhaustion_preserves_direct_calls_only(pair, request_calls, monkeypatch):
    import archive_cs2_pairs as pairs
    _, ids, _, put = pair
    put(_game())
    monkeypatch.setattr(pairs, "PAIR_BYTES", 8)
    doc = ready(request_calls)
    assert [c["forecast_id"] for c in doc["calls"]] == ids[1:]
    assert doc["complete"] is False and doc["summary"] is None
    index = A._IDX["markets"]["hs", "12"]
    assert not index.pairs and index.room < 0


@pytest.mark.parametrize("change", ["unfinished", "swapped", "nickname", "alias", "wrong_team", "date", "wrong_mid",
                                    "missing_hs", "wrong_total", "missing_player", "duplicate", "score", "source"])
def test_wrong_or_incomplete_game_fails_closed(pair, request_calls, change):
    _, ids, _, put = pair
    games = _game(status="pending" if change == "unfinished" else "done")
    g = games[MID]
    a, b = g["maps"]
    player = a["players"][PID]
    if change == "swapped": a["name"], b["name"] = b["name"], a["name"]
    if change == "nickname": player["name"] = "Someone"
    if change == "alias": a["players"][123] = dict(player)
    if change == "wrong_team": player["team"] = 202
    if change == "date": g["date"] = "2026-12-05"
    if change == "wrong_mid": g["mid"] += 1
    if change == "missing_hs": player.pop("hs")
    if change == "wrong_total": player["hs"] += 1
    if change == "missing_player": a["players"].pop(PID)
    if change == "duplicate": b["n"] = 1
    if change == "score": a["score"] = (10,11)
    if change == "source": g.pop("_completed")
    put(games)
    assert [r["forecast_id"] for r in ready(request_calls)["calls"]] == ids[1:]


@pytest.mark.parametrize("sql", [
    "UPDATE picks SET result=json_set(result,'$.schedule.source','unknown')",
    "UPDATE picks SET result=json_set(result,'$.schedule.start_lo',logged_at)",
    "UPDATE picks SET result=json_set(result,'$.schedule.decision','pending')",
    "UPDATE picks SET result=json_set(result,'$.rule_pending',1)",
    "UPDATE picks SET result=json_set(result,'$.per_map',json('[]'))",
    "UPDATE picks SET result=json_set(result,'$.headshot_sources',json('[\"cito\",\"cs2observer\"]'))",
    "UPDATE picks SET actual_maps='[1,2]'",
    "UPDATE picks SET actual_maps='[\"de_ancient\",\"de_mirage\"]'",
    "UPDATE picks SET lambda=NULL", "UPDATE picks SET settled_at=logged_at",
    "UPDATE picks SET test=1", "UPDATE picks SET on_board=0", "UPDATE picks SET team='Elsewhere'",
    "UPDATE picks SET status='push'", "UPDATE picks SET player_id=99", "UPDATE picks SET line=line+.5",
    "UPDATE forecasts SET p_more=.501 WHERE pick_id IN (SELECT id FROM picks",
])
def test_unproven_schedule_never_repairs_a_rejected_forecast(pair, request_calls, sql):
    srv, ids, _, put = pair
    with sqlite3.connect(srv.picklog.DB) as db:
        db.execute(sql + " WHERE match_slug='hltv-8100000'" + (")" if "forecasts" in sql else ""))
    db.close()
    put(_game())
    assert [r["forecast_id"] for r in ready(request_calls)["calls"]] == ids[1:]


def test_overlapping_batch_markers_are_ordered_before_read(pair, monkeypatch):
    put = P._CALL_BATCH.put
    marked = []

    def publish(mid, marker, **kwargs):
        assert P._MARKERS.locked()
        marked.append(mid)
        return put(mid, marker, **kwargs)

    def read():
        assert not P._MARKERS.locked()
        return _game()

    monkeypatch.setattr(P._CALL_BATCH, "put", publish)
    P._cached(("games", MID, 41), P.TTL, read)
    first = P.call_game(MID)[0]
    P._cached(("games", 42, MID), P.TTL, read)
    assert marked == [MID, 41, 42, MID]
    assert first and P.call_game(MID)[0] > first


def test_new_failed_or_evicted_batch_cannot_fall_back_to_old_duplicate(pair, request_calls):
    _, ids, _, put = pair
    put(_game())
    verify(ready(request_calls), ids)
    with pytest.raises(OSError):
        P._cached(("games", MID, 2), P.TTL, lambda: (_ for _ in ()).throw(OSError()))
    assert ready(request_calls)["total"] == 6
    put(_game(), 3)
    verify(ready(request_calls), ids)
    P._MEM.pop(("games", MID, 3))
    assert ready(request_calls)["total"] == 6


def _other_book(srv, other_receipt):
    record = A._load_export(srv)
    with sqlite3.connect(srv.picklog.DB) as db:
        pk, fs = _seed(db, f"hltv-{MID}", PID, "SkaterX", "hs", "12", "prizepicks", 15.5,
                       [("More", .63)], t0=START-timedelta(hours=6))
        db.execute("UPDATE picks SET status='settled',actual=17, result=(SELECT result FROM picks WHERE match_slug='hltv-8100001') WHERE id=?", (pk,))
        db.execute("UPDATE picks SET result=json_set(result,'$.hltv_match',?) WHERE id=?", (MID,pk))
        if other_receipt != "direct":
            _receipt(db, book="prizepicks")
        if other_receipt == "unresolved":
            db.execute("UPDATE picks SET actual_maps='[\"de_ancient\",\"de_mirage\"]' WHERE id=?", (pk,))
    db.close()
    record["rows"].append(dict(record["rows"][0], book="prizepicks", forecast_id=fs[0][0]))
    with sqlite3.connect(learning.DB_PATH) as db:
        db.execute("UPDATE meta SET v=? WHERE k='p1_units'", (json.dumps(record),))
    db.close()


@pytest.mark.parametrize("other_receipt", ["direct", "pair"])
def test_unit_collision_precedes_book_selection(pair, request_calls, other_receipt):
    srv, ids, _, put = pair
    _other_book(srv, other_receipt)
    if other_receipt == "direct":
        before = ready(request_calls, book="prizepicks")
        assert before["total"] == 1 and before["complete"] is False
        assert before["summary"] is None
    put(_game())
    assert [r["forecast_id"] for r in ready(request_calls)["calls"]] == ids[1:]
    assert ready(request_calls, book="prizepicks")["calls"] == []


@pytest.mark.parametrize("first", ["prizepicks", "underdog"])
def test_unresolved_other_book_keeps_a_proven_pair_partial_in_either_order(pair, request_calls, first):
    srv, ids, _, put = pair
    _other_book(srv, "unresolved")
    put(_game())
    index = A.p1_index(srv, market=("hs", "12"))["by_id"]
    rows = index.pairs[str(PID), "hs"][MID]
    rows.sort(key=lambda row: json.loads(row)[2]["book"] != first)
    assert len(rows) == 2 and json.loads(rows[0])[2]["book"] == first
    doc = ready(request_calls)
    assert [r["forecast_id"] for r in doc["calls"]] == ids
    assert doc.get("complete") is False and doc["summary"] is None
    other = ready(request_calls, book="prizepicks")
    assert other["total"] == 0 and other["complete"] is False


def test_unresolved_other_book_does_not_hide_an_unrelated_summary(pair, request_calls):
    srv, ids, _, put = pair
    _other_book(srv, "unresolved")
    with sqlite3.connect(srv.picklog.DB) as db:
        db.execute("UPDATE picks SET test=1 WHERE match_slug=? AND book='underdog'", (f"hltv-{MID}",))
    db.close()
    put(_game())
    doc = ready(request_calls)
    assert [r["forecast_id"] for r in doc["calls"]] == ids[1:]
    assert doc.get("complete", True) and doc["summary"]["calls"] == 5
    assert ready(request_calls, book="prizepicks")["complete"] is False


@pytest.mark.parametrize("book,push", [("prizepicks", False), ("prizepicks", True), ("underdog", True)])
def test_kills_and_bookless_push_retain_the_exact_saved_measures(pair, request_calls, book, push):
    srv, ids, _, put = pair
    record = A._load_export(srv)
    row = record["rows"].pop(0)
    line = 31 if push else 29.5
    row.update(prop="kills", book=book, line=line, actual=31, over=1)
    if push:
        for name in ("book", "line", "actual", "over"):
            row.pop(name)
    record["pushes" if push else "rows"].append(row)
    with sqlite3.connect(learning.DB_PATH) as db:
        db.execute("UPDATE meta SET v=? WHERE k='p1_units'", (json.dumps(record),))
    db.close()
    with sqlite3.connect(srv.picklog.DB) as db:
        db.execute("UPDATE picks SET prop='kills', book=?, line=?, actual=31, status=? WHERE match_slug='hltv-8100000'",
                   (book, line, "push" if push else "settled"))
        db.execute("UPDATE forecasts SET line=? WHERE id=?", (line, ids[0]))
        _receipt(db, book=book)
    db.close()
    game = _game()
    game[MID]["maps"][1]["players"][PID].pop("hs")
    put(game)
    doc = ready(request_calls, book=book, prop="kills")
    assert doc["total"] == 1
    call, = doc["calls"]
    assert call["forecast_id"] == ids[0] and call["actual"] == 31 and call["line"] == line
    assert call["result"] == ("push" if push else "over")
    assert call["call"]["p"] == .63 and call["call"]["side"] == "over"


def test_changed_canonical_id_invalidates_even_a_warm_answer(pair, request_calls, monkeypatch):
    _, ids, _, put = pair
    known = {"halcyon": {101}, "norrland": {202}}
    monkeypatch.setitem(matchid._S, "index", {"exact":known})
    put(_game())
    verify(ready(request_calls), ids)
    srv_board = {"player_id": PID, "prop": "hs", "scope": "12"}
    key = A.calls_generation(srv_board)
    known["halcyon"] = {140}
    assert A.calls_generation(srv_board) != key
    assert ready(request_calls)["total"] == 6


def test_expiry_during_last_read_returns_progress_instead_of_stale_prices(pair, request_calls, monkeypatch):
    _, ids, clock, put = pair
    put(_game())
    verify(ready(request_calls), ids)
    def expire(*args):
        clock[0] += P.TTL
        return {}
    monkeypatch.setattr(A, "_closing_by", expire)
    status, doc, _ = request_calls(defer="1")
    assert status == 202 and "calls" not in doc
    assert ready(request_calls)["total"] == 6


def test_feature_off_never_overrides_existing_verified_calls(pair, request_calls, monkeypatch):
    _, _, _, put = pair
    put(_game())
    monkeypatch.setenv("SCOUT_CS2_PAIR_CALLS", "0")
    assert ready(request_calls)["total"] == 6


def test_same_three_research_statements_only_and_no_dependency_on_loading_matchid(pair, request_calls, monkeypatch):
    _, ids, _, _ = pair
    rows, board = _game(source_rows=True)
    seen = []
    class Cursor:
        def execute(self, sql, params):
            seen.append(sql)
        def fetchall(self):
            return (rows, board, [])[len(seen)-1]
    assert "sq.status" in P._MAPS and P._MAPS.count("JOIN scrape_queue") == 1
    assert "mo.source='hltv'" in P._MAPS and "mo.forfeited_maps=0" in P._MAPS
    monkeypatch.setattr(P.source, "_run", lambda fn: fn(Cursor()))
    P._archive([MID])
    verify(ready(request_calls), ids)
    assert seen == [P._MAPS, P.source._BOARD_SQL + " LIMIT 3601", P._VETOES]


def test_replaced_p1_cannot_reuse_a_proven_candidate(pair, request_calls, monkeypatch):
    srv, ids, _, put = pair
    put(_game())
    verify(ready(request_calls), ids)
    record = A._load_export(srv)
    record["at"] = _iso(T0 + timedelta(minutes=1))
    record["rows"][0]["p"] = .71
    with sqlite3.connect(learning.DB_PATH) as db:
        db.execute("UPDATE meta SET v=? WHERE k='p1_units'", (json.dumps(record),))
    db.close()
    monkeypatch.setitem(A._IDX, "checked", float("-inf"))
    doc = ready(request_calls)
    assert doc["as_of"] == record["at"]
    assert [row["forecast_id"] for row in doc["calls"]] == ids[1:]

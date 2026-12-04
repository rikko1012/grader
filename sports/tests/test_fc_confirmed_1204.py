"""fc-confirm-1204: a forecast re-made by a later forward run from the SAME inputs is not stored again (input-key dedup), so
its forecast_at stays the first made time and NBA / NFL cards read "Forecast saved 28 h ago" although the last run (30 min
ago) re-confirmed it. The store now records that re-confirmation (forecast_keys.confirmed_at, additive migration 9) without
touching the saved forecast; the board picks the forecast the latest run confirmed (SPORTS_FC_CONFIRMED_1204, default on;
"0" = newest forecast_at as before) and carries the time to the card. Every name, line and probability is a TEST FIXTURE."""
import json
import sqlite3
from dataclasses import replace

import pytest

from sports import snapshots, store
from sports.tests import slip_world as sw

T1, T2, T3, T4 = "2026-10-23T20:00:00Z", "2026-10-23T20:01:00Z", "2026-10-23T20:02:00Z", "2026-10-23T20:03:00Z"
NOW = "2026-10-23T20:05:00Z"


@pytest.fixture
def con():
    c = store.connect()
    store.put(c, sw.ev(1))
    yield c
    c.close()


def _offer(c):
    o = sw.offer("1", "A1", 1, platform="prizepicks")
    return o, store.put(c, o)["record_id"]


def _fc(rid, o, at, p=0.6):
    return sw.forecast(rid, o, p=p, model="sm-1", research_only=True, grade=None, stake=None, forecast_at=at)


def _payloads(c):
    return c.execute("SELECT record_id, content_hash, known_at, payload FROM records WHERE kind='forecast' "
                     "ORDER BY rid").fetchall()


def _key_row(c, fc):
    return c.execute("SELECT forecast_id, known_at, confirmed_at FROM forecast_keys WHERE input_key=?",
                     (store.forecast_key(fc),)).fetchone()


def test_a_rerun_with_the_same_inputs_records_its_time_and_leaves_the_forecast_as_saved(con):
    o, rid = _offer(con)
    a = _fc(rid, o, T1)
    assert store.put(con, a)["status"] == "inserted"
    before = [tuple(r) for r in _payloads(con)]
    assert store.confirmed_at(con, a) is None                                     # never re-confirmed: made time stands
    r = store.put(con, _fc(rid, o, T3))                                           # same inputs, a later run
    assert r == {"status": "unchanged", "record_id": a.forecast_id, "revision": 1}
    assert [tuple(r) for r in _payloads(con)] == before                           # forecast, forecast_at, hash untouched
    assert tuple(_key_row(con, a)) == (a.forecast_id, T1, T3)
    stored = store.get(con, a.forecast_id)
    assert stored.forecast_at == T1 and store.confirmed_at(con, stored) == T3      # read back from the stored payload
    # a replayed / out-of-order older run never moves it back; a run that skips the player leaves it as it was
    assert store.put(con, _fc(rid, o, T2))["status"] == "unchanged"
    assert store.confirmed_at(con, a) == T3
    # as-of reads: a re-confirmation after as_of is not known yet
    assert store.confirmed_at(con, a, as_of=T2) is None and store.confirmed_at(con, a, as_of=NOW) == T3
    # changed inputs: a new forecast with its own forecast_at, never re-confirmed yet; the old key keeps its time
    b = _fc(rid, o, T4, p=0.55)
    assert store.put(con, b)["status"] == "inserted"
    assert store.get(con, b.forecast_id).forecast_at == T4 and store.confirmed_at(con, b) is None
    assert store.confirmed_at(con, a) == T3


def test_migration_9_is_additive_on_an_existing_store(con):
    o, rid = _offer(con)
    a = _fc(rid, o, T1)
    store.put(con, a)
    before = [tuple(r) for r in _payloads(con)]
    # a level-8 store (before this change): forecast_keys without the column
    con.execute("CREATE TABLE fk8 AS SELECT input_key, forecast_id, league, known_at FROM forecast_keys")
    con.execute("ALTER TABLE forecast_keys RENAME TO fk_new")    # test setup only (migrations never rename)
    con.execute("ALTER TABLE fk8 RENAME TO forecast_keys")
    con.execute("DROP TABLE fk_new")
    con.execute("UPDATE meta SET v='8' WHERE k='schema_level'")
    con.commit()
    assert store.confirmed_at(con, a) is None                    # no column yet: read cleanly, made time stands
    assert store.migrate(con) == store.MIGRATIONS[-1][0]
    assert tuple(_key_row(con, a)) == (a.forecast_id, T1, None)  # existing keys: NULL = never re-confirmed
    assert [tuple(r) for r in _payloads(con)] == before
    # a level-8 store that somehow already has the column: the ADD COLUMN guard keeps it, the level still moves
    con.execute("UPDATE meta SET v='8' WHERE k='schema_level'")
    con.commit()
    assert store.migrate(con) == store.MIGRATIONS[-1][0]


def test_a_store_without_forecast_keys_reads_no_confirmation():
    c = sqlite3.connect(":memory:")
    assert store.confirmed_at(c, sw.forecast("offer:x", sw.offer("1", "A1", 1))) is None


def _board(c, base):
    snapshots.build(c, "nba", now=NOW, base=base, history=False)
    q, fc = {}, {}
    for n in ("board.json", "board_more.json"):
        p = base / "nba" / n
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            fc.update(d.get("fc") or {})
            for row in d["markets"]:
                for x in row["q"]:
                    q[x["r"]] = x.get("f")
    return q, fc


def _player_forecasts(base):
    out = {}
    for p in (base / "nba" / "players").glob("*.json"):
        out.update(json.loads(p.read_text(encoding="utf-8")).get("forecasts") or {})
    return out


def _flap(c):
    """Inputs A at T1, B at T2, A again at T3 (the T3 run re-confirms A; B is what the T2 run made)."""
    o, rid = _offer(c)
    a, b = _fc(rid, o, T1, p=0.6), _fc(rid, o, T2, p=0.55)
    store.put(c, a)
    store.put(c, b)
    assert store.put(c, _fc(rid, o, T3, p=0.6))["status"] == "unchanged"
    return rid, a, b


def test_board_attaches_the_forecast_the_latest_run_confirmed(con, monkeypatch, tmp_path):
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    rid, a, b = _flap(con)
    q, fc = _board(con, tmp_path / "s")
    assert q[rid] == a.forecast_id
    assert fc[a.forecast_id]["at"] == T1 and fc[a.forecast_id]["rc"] == T3        # made time kept, re-check time added
    pf = _player_forecasts(tmp_path / "s")[a.forecast_id]
    assert pf["forecast_at"] == T1 and pf["confirmed_at"] == T3


def test_switch_off_restores_newest_forecast_at_and_still_shows_the_time(con, monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    rid, a, b = _flap(con)
    q, fc = _board(con, tmp_path / "s")
    assert q[rid] == b.forecast_id                                                # main's rule: newest forecast_at
    assert fc[b.forecast_id]["at"] == T2 and "rc" not in fc[b.forecast_id]         # B was never re-confirmed


def test_a_forecast_never_re_confirmed_carries_no_recheck_time(con, monkeypatch, tmp_path):
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    o, rid = _offer(con)
    a = _fc(rid, o, T1)
    store.put(con, a)
    q, fc = _board(con, tmp_path / "s")
    assert q[rid] == a.forecast_id and "rc" not in fc[a.forecast_id]
    assert "confirmed_at" not in _player_forecasts(tmp_path / "s")[a.forecast_id]


def test_same_line_borrow_follows_the_last_confirmation(monkeypatch):
    a = {"forecast_id": "fa", "model_version": "sm-1", "forecast_at": T1, "confirmed_at": T3}
    b = {"forecast_id": "fb", "model_version": "sm-1", "forecast_at": T2}
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    assert snapshots.newest_view([a, b]) is a and snapshots.newest_view([b, a]) is a
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    assert snapshots.newest_view([a, b]) is b and snapshots.newest_view([b, a]) is b
    assert snapshots.newest_view([]) is None


@pytest.mark.parametrize("flag", ["1", "0"])
def test_borrow_and_line_reads_never_promote_a_reconfirmed_model_over_a_newer_one(monkeypatch, flag):
    """A re-confirmed sm-1 (made T1, re-run T3) and an informed forecast made T2 at the same line: main's pick (the
    newer model) stays, on the same-line borrow and the sheet / board line-read source alike."""
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", flag)
    s1 = {"forecast_id": "fs", "model_version": "sm-1", "kind": "scout", "forecast_at": T1, "confirmed_at": T3}
    mi = {"forecast_id": "fm", "model_version": "mi-1", "kind": "informed", "forecast_at": T2}
    s1b = {"forecast_id": "fs2", "model_version": "sm-1", "kind": "scout", "forecast_at": "2026-10-23T20:00:30Z"}
    assert snapshots.newest_view([s1, mi]) is mi and snapshots.newest_view([mi, s1]) is mi
    assert snapshots.newest_view([s1, s1b]) is (s1 if flag == "1" else s1b)
    row = {"quotes": [{"line": 20.5, "forecast_id": "fs"}, {"line": 20.5, "forecast_id": "fm"},
                      {"line": 20.5, "forecast_id": None, "gradable": True}]}
    assert snapshots.same_line_forecasts(row, {"fs": s1, "fm": mi}) == 1 and row["quotes"][2]["forecast_id"] == "fm"


def test_choose_without_a_confirmation_map_is_the_old_rule():
    o = sw.offer("1", "A1", 1, platform="prizepicks")
    a, b = _fc("r1", o, T1), _fc("r1", o, T2, p=0.55)
    assert snapshots._choose([(a, "r1", None), (b, "r1", None)])[0][0] is b
    assert snapshots._choose([(a, "r1", None), (b, "r1", None)], {a.forecast_id: T3})[0][0] is a
    assert snapshots._choose([(a, "r1", None), (b, "r1", None)], {})[0][0] is b


def test_store_reader_ignores_a_key_that_indexes_another_forecast(con):
    o, rid = _offer(con)
    a = _fc(rid, o, T1)
    store.put(con, a)
    store.put(con, _fc(rid, o, T3))
    other = replace(a, forecast_id="fc-other")             # same input key, a different stored id (pre-backfill duplicate)
    assert store.confirmed_at(con, other) is None


def _pool_leg_forecast(c, o):
    from sports.slips import pool
    st = pool.offer_state(pool.build(c, "nba", "prizepicks", now=sw.NOW, policy="research"), o.offer_id)
    assert st is not None and st[5] is not None, st
    return st[5]["forecast_id"]


def test_slip_pool_leg_carries_the_forecast_the_board_attaches(con, monkeypatch):
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    rid, a, b = _flap(con)
    o = store.get(con, rid)
    assert _pool_leg_forecast(con, o) == a.forecast_id
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    assert _pool_leg_forecast(con, o) == b.forecast_id                            # switch off: newest forecast_at


# ------------------------------------------------------------------------------- review round 2 (2026-12-04)
def _leg_forecast(c, o, policy):
    from sports.slips import pool
    st = pool.offer_state(pool.build(c, "nba", "prizepicks", now=sw.NOW, policy=policy), o.offer_id)
    return (st[5] or {}).get("forecast_id") if st else None


def _graded(rid, o, at, p, model):
    return sw.forecast(rid, o, p=p, model=model, research_only=False, grade="B", stake=1.0, forecast_at=at)


@pytest.mark.parametrize("flag", ["1", "0"])
@pytest.mark.parametrize("policy", ["member", "research"])
def test_pool_reconfirmation_never_promotes_one_model_over_another(con, monkeypatch, flag, policy):
    """Default pool (SPORTS_POOL_BOARD_MODEL off) takes the newest forecast across models: a re-confirmed sm-1 (made T1,
    re-run T3) must not outrank a market forecast made at T2 - the leg's model stays main's, with the switch on or off."""
    monkeypatch.delenv("SPORTS_POOL_BOARD_MODEL", raising=False)
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", flag)
    o, rid = _offer(con)
    s1, mk = _graded(rid, o, T1, 0.62, "sm-1"), _graded(rid, o, T2, 0.45, "mkt-fanduel")
    store.put(con, s1)
    store.put(con, mk)
    assert store.put(con, _graded(rid, o, T3, 0.62, "sm-1"))["status"] == "unchanged"
    assert _leg_forecast(con, o, policy) == mk.forecast_id


@pytest.mark.parametrize("policy", ["member", "research"])
def test_pool_flap_within_the_model_main_picks_keeps_the_reconfirmed_forecast(con, monkeypatch, policy):
    monkeypatch.delenv("SPORTS_POOL_BOARD_MODEL", raising=False)
    o, rid = _offer(con)
    a, mk, b = (_graded(rid, o, T1, 0.62, "sm-1"), _graded(rid, o, "2026-10-23T20:00:30Z", 0.45, "mkt-fanduel"),
                _graded(rid, o, T2, 0.55, "sm-1"))
    for f in (a, mk, b):
        store.put(con, f)
    assert store.put(con, _graded(rid, o, T3, 0.62, "sm-1"))["status"] == "unchanged"
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    assert _leg_forecast(con, o, policy) == a.forecast_id                          # sm-1 (main's model), its latest run
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    assert _leg_forecast(con, o, policy) == b.forecast_id                          # main exactly


def test_switch_off_restores_main_no_recheck_time_and_no_store_write(con, monkeypatch, tmp_path):
    """Integration 2026-12-04: =0 is main exactly. The board's rc fed the classic board's 24 h stale-input cap
    (table.js lastRun), so with the switch off no re-check time is attached anywhere and none is written."""
    o, rid = _offer(con)
    a = _fc(rid, o, T1)
    store.put(con, a)
    assert store.put(con, _fc(rid, o, T2))["status"] == "unchanged"          # switch on: written
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    assert store.put(con, _fc(rid, o, T3))["status"] == "unchanged"          # switch off: nothing written
    assert con.execute("SELECT confirmed_at FROM forecast_keys").fetchone()[0] == T2
    q, fc = _board(con, tmp_path / "s")
    assert q[rid] == a.forecast_id and fc[a.forecast_id]["at"] == T1 and "rc" not in fc[a.forecast_id]
    assert "confirmed_at" not in _player_forecasts(tmp_path / "s")[a.forecast_id]


class _Src(Exception):
    pass


@pytest.mark.parametrize("flag,want", [("1", "fa"), ("0", "fb")])
def test_sheet_line_read_source_follows_the_board_rule(monkeypatch, flag, want):
    from sports import sheets
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", flag)

    def stop(src, *a):
        raise _Src(src)
    monkeypatch.setattr(sheets, "_reader", stop)
    pf = {"forecasts": {"fa": {"forecast_id": "fa", "kind": "scout", "forecast_at": T1, "confirmed_at": T3},
                        "fb": {"forecast_id": "fb", "kind": "scout", "forecast_at": T2}},
          "markets": [{"event_id": "e1", "key": "k|full_game",
                       "quotes": [{"platform": "prizepicks", "forecast_id": "fa", "line": 20.5},
                                  {"platform": "underdog", "forecast_id": "fb", "line": 20.5}]}]}
    with pytest.raises(_Src) as got:
        sheets.sheet_markets(pf, None, "prizepicks", {"e1": {"start_utc": "2026-10-24T23:00:00Z"}}, NOW)
    assert got.value.args[0] == want


# ---- public record: the forecast the board attached is the one scored (A -> B -> A keeps A)
def _settled_flap(con):
    from sports import settlement
    from sports.tests import helpers as h
    eid = "nba:espn:1"
    ev = h.event(eid=eid, start="2026-10-23T23:00:00Z", status="final")
    store.put(con, ev)
    o = h.offer(oid="pp:1", event_id=eid, listed_start_utc="2026-10-23T23:00:00Z")
    orid = store.put(con, o)["record_id"]
    kw = dict(event_id=eid, line=20.5, offer_snapshot_ids=(orid,), model_version="sm-1", chosen_side="over", p_push=0.0)
    a = h.forecast(forecast_at=T1, p_over=0.6, p_under=0.4, p_over_given_no_push=0.6, p_under_given_no_push=0.4,
                   projection_mean=22.0, **kw)
    b = h.forecast(forecast_at=T2, p_over=0.4, p_under=0.6, p_over_given_no_push=0.4, p_under_given_no_push=0.6,
                   projection_mean=19.0, **kw)
    store.put(con, a)
    store.put(con, b)
    a3 = h.forecast(forecast_at=T3, p_over=0.6, p_under=0.4, p_over_given_no_push=0.6, p_under_given_no_push=0.4,
                    projection_mean=22.0, **kw)
    assert store.put(con, a3)["status"] == "unchanged"
    settlement.record(con, settlement.settle_offer(o, {"pts": h.stat(value=25.0, eid=eid)}, ev, "2026-10-24T03:00:00Z"))
    return a, b


@pytest.mark.parametrize("flag", ["1", "0"])
def test_public_record_scores_the_forecast_the_board_attached(monkeypatch, flag):
    from sports import results_public as rp
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", flag)
    with store.opened() as c:
        a, b = _settled_flap(c)
        rows = rp.rows_for(c, "nba")
    by = {r["forecast_id"]: r for r in rows}
    assert by[a.forecast_id]["lean"] == "over" and by[b.forecast_id]["lean"] == "under"           # both scoreable leans
    assert set(by) == {a.forecast_id, b.forecast_id} and by[a.forecast_id]["forecast_at"] == T1   # made time kept
    want = a if flag == "1" else b
    assert by[a.forecast_id].get("confirmed_at") == (T3 if flag == "1" else None)
    assert [r["forecast_id"] for r in rp.representative(rows)] == [want.forecast_id]
    assert [r["forecast_id"] for r in rp.recent(rows, league="nba")] == [want.forecast_id]
    newest = {}
    for r in rows:
        rp._hh_newest_add(newest, r)
    assert [r["forecast_id"] for r in newest.values()] == [want.forecast_id]


@pytest.mark.parametrize("latest", ["0", "1"])
def test_record_spill_build_equals_the_list_rules_with_reconfirmed_rows(monkeypatch, latest):
    """The streamed (SQL spill) build and the list functions choose the same rows when some rows carry confirmed_at."""
    import random

    from sports import results_public as rp
    from sports.tests import ref_results_public_ecfa81a as rp_ref
    from sports.tests.test_sports_jobs_1108 import _built, _hand_rows
    monkeypatch.setenv("SPORTS_LATEST_LINE", latest)
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    rows = _hand_rows(5)
    rng = random.Random(11)
    for r in rows:
        if rng.random() < 0.4:                            # re-run later with the same inputs (some past the newer rev)
            r["confirmed_at"] = f"2026-11-01T0{rng.choice([1, 2, 3, 4])}:30:00Z"
    monkeypatch.setattr(rp, "settlement_chunks", lambda con, lg: iter([[1], [2]] if lg == "nba" else []))
    halves = iter([rows[:70], rows[70:]])
    monkeypatch.setattr(rp, "_rows_from", lambda con, lg, setts: next(halves))
    monkeypatch.setattr(rp_ref, "rows_for", lambda con, lg: list(rows) if lg == "nba" else [])
    for name in ("representative", "recent", "head_to_head", "grades"):
        monkeypatch.setattr(rp_ref, name, getattr(rp, name))
    new = _built(None, monkeypatch, old=False)
    old = _built(None, monkeypatch, old=True)
    assert new == old
    stripped = [{k: v for k, v in r.items() if k != "confirmed_at"} for r in rows]
    ids = (lambda rs: sorted(r["forecast_id"] for r in rp.representative(rs)))
    assert ids(rows) != ids(stripped)                                         # the confirmations do move choices


def test_record_rows_one_run_re_made_together_keep_main_order(monkeypatch):
    """Every forecast the last pre-game run re-made shares that run's time: the record then ranks them by made time
    (= snapshots.fresh_key), i.e. exactly main's choices - list and spill builds equal the unpatched ecfa81a build."""
    from sports import results_public as rp
    from sports.tests import ref_results_public_ecfa81a as rp_ref
    from sports.tests.test_sports_jobs_1108 import _built, _hand_rows
    monkeypatch.setenv("SPORTS_LATEST_LINE", "0")
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    rows = _hand_rows(3)
    plain = [dict(r) for r in rows]
    for r in rows:
        r["confirmed_at"] = "2026-11-01T09:30:00Z"       # later than every made time in the hand rows
    monkeypatch.setattr(rp, "settlement_chunks", lambda con, lg: iter([[1], [2]] if lg == "nba" else []))
    halves = iter([rows[:70], rows[70:]])
    monkeypatch.setattr(rp, "_rows_from", lambda con, lg, setts: next(halves))
    monkeypatch.setattr(rp_ref, "rows_for", lambda con, lg: list(plain) if lg == "nba" else [])
    assert _built(None, monkeypatch, old=False) == _built(None, monkeypatch, old=True)
    ids = (lambda rs: sorted(r["forecast_id"] for r in rs))
    assert ids(rp.representative(rows)) == ids(rp_ref.representative(plain))
    assert ids(rp.recent(rows, league="nba")) == ids(rp_ref.recent(plain, league="nba"))
    new, old = {}, {}
    for r in rows:
        rp._hh_newest_add(new, r)
    for r in plain:
        rp._hh_newest_add(old, r)
    assert ids(new.values()) == ids(old.values())


def test_record_same_run_tie_goes_to_the_newer_made_forecast():
    from sports import results_public as rp
    base = dict(event_id="nba:1", player_id="p", stat="points", model="sm-1", line=20.5, platforms=["prizepicks"],
                mean=22.0, status="settled", outcome="over", lean="over", lean_result="win", settled_at=T4,
                p_over=0.6, p_under=0.4, research_only=True)
    old = dict(base, forecast_id="fc-z-old", forecast_at=T1, confirmed_at=T3)
    new = dict(base, forecast_id="fc-a-new", forecast_at=T2, confirmed_at=T3)
    for order in ([old, new], [new, old]):
        assert [r["forecast_id"] for r in rp.representative(order)] == ["fc-a-new"]
        assert [r["forecast_id"] for r in rp.recent(order, league="nba")] == ["fc-a-new"]

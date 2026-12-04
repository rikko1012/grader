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
    a = {"forecast_id": "fa", "forecast_at": T1, "confirmed_at": T3}
    b = {"forecast_id": "fb", "forecast_at": T2}
    monkeypatch.delenv("SPORTS_FC_CONFIRMED_1204", raising=False)
    assert snapshots._fresher(a, b) and not snapshots._fresher(b, a)
    monkeypatch.setenv("SPORTS_FC_CONFIRMED_1204", "0")
    assert snapshots._fresher(b, a) and not snapshots._fresher(a, b)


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

"""storage-diet-1221: shadow.db texts stored once (byte-identical, readers unchanged) and research recorders off by default."""
from contextlib import closing
import json
import os
import random
import sqlite3

import pytest

from sports import capabilities, component_evidence, research_recorders, store, worker
from sports.model import (fwdrec, n8r1, nflv2, nmr1, nop1, nrm1, ro1, rvs1, rvs2, shadow, shadow_archive,
                          shadow_payload as sp, sn1)
from sports.tests import test_learning_current_1215 as learn
from sports.tests.test_fwd1214 import _world as fwd_world, hist, news_nfl      # noqa: F401 - fixtures
from sports.tests.test_ro1 import _news, _world, fitted                        # noqa: F401 - fixture
from sports.tests.test_shadow_dedupe_1209 import _hcon, _norm, _record_runs

NOW = "2026-12-21T00:00:00Z"
READ = {"sn-1": sn1._rows, "nrm-1": nrm1._rows, "sm-nfl-2": nflv2.book_rows}
TEXT = {("shadow_forecasts", "pmf_json"), ("sn1_inputs", "sm1_pmf_json"), ("nrm1_inputs", "sm1_pmf_json"),
        ("shadow_inputs", "row_json")}


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """The fixtures' texts are tiny; the disk guard is the test machine's business only in its own test."""
    monkeypatch.setattr(sp, "MIN_CHARS", 2)
    monkeypatch.setattr(sp, "FREE_MB", 0)


def _dump(path, original=False):
    """{table: rows with rowid}; texts resolved when original, left out otherwise."""
    out = {}
    with closing(sqlite3.connect(path)) as con:
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'shadow_blobs%'"
                                " AND name NOT LIKE 'sqlite_%'").fetchall():
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
            sql = f"SELECT {'rowid, ' if 'cold' not in t else ''}* FROM {t} ORDER BY 1"
            names = cols if "cold" in t else ["rowid", *cols]
            out[t] = [[sp.resolve(con, v) if original else v for n, v in zip(names, r) if original or (t, n) not in TEXT]
                      for r in con.execute(sql).fetchall()]
    return out


def _refs(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT COUNT(*) FROM shadow_forecasts WHERE pmf_json LIKE 'blob:%'").fetchone()[0]


@pytest.mark.parametrize("model", READ)
def test_texts_come_back_byte_identical_and_every_reader_answers_the_same(tmp_path, monkeypatch, model):
    p = tmp_path / "shadow.db"
    _record_runs(p, model)
    before, plain = _dump(p, True), _dump(p)
    with closing(_hcon()) as h:
        rows = _norm(READ[model](h, p))
    status = {"sn-1": sn1.status, "nrm-1": nrm1.status}.get(model, lambda q: shadow.status(q)["counts"])(p)
    monkeypatch.setattr(sp, "BATCH_ROWS", 3)                      # several transactions, a cursor between them
    out = sp.run(p, now=NOW)
    assert out["state"] == "current" and out["texts"] == 16 and out["rows_left_upper"] == 0, out
    assert _refs(p) == 8
    assert _dump(p) == plain                                      # rowids, ids, chances, factors, shadow_last: untouched
    assert _dump(p, True) == before                               # and every text is exactly the original
    with closing(_hcon()) as h:
        assert rows and _norm(READ[model](h, p)) == rows
    assert {"sn-1": sn1.status, "nrm-1": nrm1.status}.get(model, lambda q: shadow.status(q)["counts"])(p) == status
    assert sp.run(p, now=NOW)["texts"] == 0                       # a second pass finds nothing
    with closing(sqlite3.connect(p)) as con:                      # equal texts are stored once
        assert con.execute("SELECT COUNT(*) FROM shadow_blobs_v1").fetchone()[0] < 8


def test_recent_rows_keep_their_texts_and_the_switch_restores_todays_behaviour(tmp_path, monkeypatch):
    p = tmp_path / "shadow.db"
    _record_runs(p, "sn-1")                                       # recorded 2026-11-07 10:00 - 12:30
    before = p.read_bytes()
    monkeypatch.setenv("SPORTS_SHADOW_PAYLOAD", "0")
    assert sp.run(p, now=NOW) == {"state": "off"} and p.read_bytes() == before
    monkeypatch.delenv("SPORTS_SHADOW_PAYLOAD")
    assert sp.run(p, now="2026-11-10T09:00:00Z")["texts"] == 0
    assert 0 < sp.run(p, now="2026-11-10T11:00:00Z")["texts"] < 16
    monkeypatch.setenv("SPORTS_SHADOW_PAYLOAD_DAYS", "30")
    assert sp.run(p, now="2026-11-12T00:00:00Z")["texts"] == 0
    moved = _refs(p)
    monkeypatch.setenv("SPORTS_SHADOW_PAYLOAD", "0")              # off after a partial move: still readable, nothing more
    assert sp.run(p, now=NOW) == {"state": "off"} and _refs(p) == moved
    with closing(_hcon()) as h:
        assert sn1._rows(h, p)[0]


def test_a_failed_check_leaves_the_original_in_place(tmp_path, monkeypatch):
    p = tmp_path / "shadow.db"
    _record_runs(p, "sn-1")
    before = _dump(p)
    good = sp.zlib.compress
    monkeypatch.setattr(sp.zlib, "compress", lambda raw, level: good(raw[:-1] + b" ", level))
    out = sp.run(p, now=NOW)
    assert out["state"] == "error" and "invalid shadow blob" in out["error"]
    assert _refs(p) == 0 and _dump(p) == before
    with closing(sqlite3.connect(p)) as con:
        assert con.execute("SELECT COUNT(*) FROM shadow_blobs_v1").fetchone()[0] == 0
    monkeypatch.undo()
    monkeypatch.setattr(sp, "MIN_CHARS", 2)
    monkeypatch.setattr(sp, "BUSY_S", 0.05)
    if sp.shutil.disk_usage(tmp_path).free < sp.FREE_MB * 10**6:
        assert sp.run(p, now=NOW) == {"state": "insufficient_room"}
    monkeypatch.setattr(sp, "FREE_MB", 0)
    with closing(sqlite3.connect(p)) as other:                    # another writer holds the file: skipped, no wait
        other.execute("BEGIN IMMEDIATE")
        assert sp.run(p, now=NOW)["state"] == "error"
    assert _refs(p) == 0
    monkeypatch.setattr(sp, "FREE_MB", 10**9)
    assert sp.run(p, now=NOW) == {"state": "insufficient_room"}


def test_blobs_are_append_only_and_a_missing_one_is_an_error_not_a_null(tmp_path):
    p = tmp_path / "shadow.db"
    _record_runs(p, "sn-1")
    sp.run(p, now=NOW)
    with closing(sqlite3.connect(p)) as con:
        for sql in ("UPDATE shadow_blobs_v1 SET raw_bytes = 1", "DELETE FROM shadow_blobs_v1",
                    "INSERT OR REPLACE INTO shadow_blobs_v1 SELECT * FROM shadow_blobs_v1"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                con.execute(sql)
            con.rollback()
        with pytest.raises(ValueError, match="missing"):
            sp.resolve(con, sp.PREFIX + "00" * 32)
        assert sp.resolve(con, None) is None and sp.resolve(con, "[1]") == "[1]"


def test_restore_copy_puts_every_text_back_also_after_whole_row_rotation(tmp_path, monkeypatch):
    p, back, dst = (tmp_path / f"{n}.db" for n in ("s", "backup", "restored"))
    monkeypatch.setattr(shadow_archive.config, "DATA_DIR", tmp_path / "live")
    monkeypatch.setattr(shadow_archive, "_room", lambda: True)
    monkeypatch.setattr(shadow_archive.shutil, "disk_usage", lambda _: type("D", (), {"free": 10**12}))
    monkeypatch.setattr(shadow_archive, "MAX_ROWS", 3)
    _record_runs(p, "sn-1")
    with closing(sqlite3.connect(p)) as con:
        con.execute("UPDATE shadow_forecasts SET forecast_at = '2023' || substr(forecast_at, 5)")
        con.commit()
        before = [con.execute(f"SELECT * FROM {t} ORDER BY shadow_id").fetchall() for t in ("shadow_forecasts", "sn1_inputs")]
    sp.run(p, now=NOW)
    with closing(shadow.db(p)) as con:
        assert shadow_archive.rotate(con, NOW, 180)["rotated"] == 3
        with closing(sqlite3.connect(back)) as d:
            con.backup(d)
    assert shadow_archive.restore_copy(back, dst) == 3
    with closing(sqlite3.connect(dst)) as con:
        assert [con.execute(f"SELECT * FROM {t} ORDER BY shadow_id").fetchall()
                for t in ("shadow_forecasts", "sn1_inputs")] == before


def test_settlement_and_a_later_correction_score_the_same_after_the_move(monkeypatch, tmp_path):
    path = tmp_path / "model" / "shadow.db"

    def go(move):
        with store.opened() as con:
            offer = learn._fixture(con)
            with closing(shadow.db()) as db:
                db.execute("UPDATE shadow_forecasts SET forecast_at = '2026-10-20T00:00:00Z', pmf_json = '[0.25,0.75]'")
                db.commit()
            learn._result(con, offer, 24, 4)
            learn._score(con)
            with closing(shadow.db()) as db:
                sigs = db.execute("SELECT * FROM shadow_events").fetchall()
            if move:
                assert sp.run(now=NOW)["texts"] == 1 and _refs(path) == 1
            assert learn._score(con)["shadow"]["shadow_scored"] == 0
            with closing(shadow.db()) as db:
                assert db.execute("SELECT * FROM shadow_events").fetchall() == sigs      # no event is read again
            ids = learn._result(con, offer, 17, 6)
            learn._score(con)
            learn._check(offer, ids, 17, 2)
            return learn._pairs(offer)
    a = go(False)
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "b")
    path = tmp_path / "b" / "model" / "shadow.db"
    assert go(True) == a


def test_owner_component_page_is_identical_after_the_move(tmp_path):
    p = tmp_path / "model" / "shadow.db"
    with closing(shadow.db(p)) as con:
        for i in range(5):
            fac = {k: 1 for k in component_evidence.CONTEXT}
            con.execute("INSERT INTO shadow_forecasts VALUES (" + ",".join("?" * 24) + ")",
                        (f"{i:024x}", "nba8-1", "a", "nba", "pra", "e", "p", f"r{i}", "prizepicks", 21.5, "2026-12-12T12:00:00Z",
                         "2026-12-12T19:00:00Z", 21.7, .5, .4, .1, "over,under", "over", .5, "B", json.dumps(fac), 0,
                         "[0.5,0.5]", None))
        con.commit()
    a = component_evidence.page(tmp_path, {"day": "2026-12-12"})
    assert sp.run(p, now=NOW)["texts"] == 5
    assert a["rows"] and component_evidence.page(tmp_path, {"day": "2026-12-12"}) == a


def test_the_space_of_long_texts_is_really_freed_and_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "MIN_CHARS", 256)
    p, rnd = tmp_path / "shadow.db", random.Random(1)
    with closing(shadow.db(p)) as con:
        for i in range(1200):                                     # three lines of one player read one 671-value PMF
            rnd.seed(i // 3)
            pmf = json.dumps([round(rnd.random() / 300, 12) for _ in range(671)], separators=(",", ":"))
            con.execute("INSERT INTO shadow_forecasts (shadow_id, model_version, forecast_at, pmf_json) VALUES (?,?,?,?)",
                        (f"s{i}", "sm-2", "2026-12-01T00:00:00Z", pmf))
        con.commit()
    size = os.path.getsize(p)
    out = sp.run(p, now=NOW)
    print(out, size)
    assert out["state"] == "current" and out["free_mb"] * 1e6 > 0.5 * size
    assert os.path.getsize(p) < 1.35 * size                       # freed pages are reused batch by batch
    with closing(sqlite3.connect(p)) as con:
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_settle_post_slice_uses_only_spare_time_and_never_raises(monkeypatch):
    import time
    calls = []
    monkeypatch.setattr(sp, "run", lambda budget_s: calls.append(budget_s) or {"state": "current"})
    assert worker._shadow_payload(time.time() + 600) == {"state": "current"} and calls == [40.0]
    assert worker._shadow_payload(time.time() + 3) is None
    monkeypatch.setattr(sp, "run", lambda budget_s: 1 / 0)
    assert worker._shadow_payload(None)["state"] == "error"


# ------------------------------------------------------------------------------------------- recorders
RECORDERS = {"SPORTS_SHADOW": shadow.enabled, "SPORTS_SHADOW_NFLV2": nflv2.enabled, "SPORTS_SHADOW_SN1": sn1.enabled,
             "SPORTS_SHADOW_NRM1": nrm1.enabled, "SPORTS_SHADOW_RO1": ro1.enabled, "SPORTS_SHADOW_RVS1": rvs1.enabled,
             "SPORTS_SHADOW_RVS2": rvs2.enabled, "SPORTS_SHADOW_N8R1": n8r1.Recorder.enabled,
             "SPORTS_SHADOW_NOP1": nop1.enabled, "NBA_STATS8_SHADOW": capabilities.nba_stats8_shadow_on}


def test_research_recorders_are_off_by_default_and_each_switch_is_the_way_back(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv")                # nop-1 records on the deployed service only
    for k in (research_recorders.ENV, "SPORTS_SHADOW_NMR1", *RECORDERS):
        monkeypatch.delenv(k, raising=False)
    assert not any(on() for on in RECORDERS.values())
    assert nmr1.enabled()                                          # feeds the NBA projection members see
    assert fwdrec.settle_enabled()                                 # rows already sealed still get their results
    for k, on in RECORDERS.items():
        monkeypatch.setenv(k, "1")
        assert [n for n, f in RECORDERS.items() if f()] == [k] and on()
        monkeypatch.delenv(k)
    monkeypatch.setenv(research_recorders.ENV, "1")                # one switch: every previous default
    assert all(on() for on in RECORDERS.values())
    monkeypatch.setenv("SPORTS_SHADOW_RO1", "0")
    assert not ro1.enabled()


def test_forecasts_inputs_and_member_board_are_byte_identical_with_the_recorders_off(tmp_path, monkeypatch, fitted):   # noqa: F811
    news = _news(tmp_path / "pgn.db")
    on = _world(tmp_path, monkeypatch, "on", "1", news, fitted)
    monkeypatch.setenv(research_recorders.ENV, "0")
    off = _world(tmp_path, monkeypatch, "off", "0", news, fitted)
    assert on["ro1"] and "shadow_nba8" in on["res"] and "shadow_nmr1" in on["res"]
    assert not off["ro1"] and "shadow_nba8" not in off["res"] and "shadow_nmr1" in off["res"]
    assert off["res"]["written"].get("sm-1") == 2
    for k in ("fcs", "inputs", "files", "summary"):
        assert off[k] == on[k], k
    for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
        assert off["res"][k] == on["res"][k] and off["res2"][k] == on["res2"][k], k


def test_nfl_forecasts_and_member_board_are_byte_identical_with_every_nfl_recorder_off(tmp_path, monkeypatch, hist, news_nfl):   # noqa: F811
    monkeypatch.setattr(shadow, "RETENTION_DAYS", 100000)
    names = ("SPORTS_SHADOW", "SPORTS_SHADOW_NFLV2", "SPORTS_SHADOW_SN1", "SPORTS_SHADOW_NRM1", "SPORTS_SHADOW_RO1",
             "SPORTS_SHADOW_NOP1")
    on, off = (fwd_world(tmp_path, monkeypatch, hist, news_nfl, "nfl", f"diet{v}", v, rvs1_on=v == "1",
                         env=[(k, v) for k in names]) for v in "10")
    ran = {k for k in on["res"][0] if k.startswith("shadow")}
    assert {"shadow_nflv2", "shadow_sn1", "shadow_nrm1", "shadow_ro1", "shadow_rvs1", "shadow_rvs2"} <= ran, ran
    assert on["res"][0]["shadow_sn1"]["written"] + on["res"][0]["shadow_nflv2"]["written"] > 0
    assert not {k for k in off["res"][0] if k.startswith("shadow")}
    assert off["fcs"] and off["files"]
    for k in ("fcs", "inputs", "files", "summary"):
        assert on[k] == off[k], k
    for a, b in zip(on["res"], off["res"]):
        for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
            assert a[k] == b[k], k


def test_nop1_rows_already_sealed_still_get_results_while_the_recorder_is_off(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv")
    monkeypatch.delenv(research_recorders.ENV, raising=False)
    monkeypatch.delenv("SPORTS_SHADOW_NOP1", raising=False)
    assert not nop1.enabled() and nop1.settle_on()
    monkeypatch.setenv("SPORTS_SHADOW_NOP1", "0")
    assert not nop1.settle_on()


def test_a_wrong_day_setting_never_raises(tmp_path, monkeypatch):
    p = tmp_path / "shadow.db"
    _record_runs(p, "sn-1")
    for v in ("inf", "nan", "-4", "x", ""):
        monkeypatch.setenv("SPORTS_SHADOW_PAYLOAD_DAYS", v)
        assert 1 <= sp.keep_days() <= 3650 and sp.run(p, now="2026-11-07T00:00:00Z")["state"] == "current"

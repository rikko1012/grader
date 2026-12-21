"""sd-1209 (sports storage): a shadow forecast made again from the same inputs is stored ONCE (store.put "unchanged"
rule for sm-1), not every 30-min forward run. Proves: identical second run writes 0 rows; a change in any stored
column (shadow row or its inputs-table row) writes 1; A -> B -> A writes 3; the off switch restores a row per run;
the held-out readers (A6 H2-book, A11, A12: last pre-start row per key) return the same output with the switch on and
off; and the sm-1 forecasts, saved inputs and every served board file are byte-identical with the switch on and off."""
import json
import sqlite3

import numpy as np
import pytest

from sports.model import nflv2, nrm1, shadow, sn1
from sports.tests.test_ro1 import _news, _world, fitted  # noqa: F401 - fitted is a fixture

ROW_KEYS = ("shadow_id", "model_version", "artifact_sha", "league", "stat", "event_id", "player_id", "offer_record_id",
            "platform", "line", "forecast_at", "event_start", "projection_mean", "p_over", "p_under", "p_push",
            "sides", "chosen_side", "p_side", "band", "factors_json", "pmf_lo", "pmf_json", "sm1_p_side")


def _row(sid, at, rid="r1", po=0.55, mv="sn-1", line=4.5, stat="rec", platform="prizepicks", player="pl:1",
         start="2026-11-08T18:00:00Z"):
    return (sid, mv, "artsha", "nfl", stat, "ev:1", player, rid, platform, line, at, start, 4.9, po, 1 - po, 0.0,
            "over,under", "over" if po >= 0.5 else "under", max(po, 1 - po), "Lean", "{}", 0,
            json.dumps([0.25, 0.25, 0.25, 0.25]), 0.5)


def _sn1_in(sid, g="g1", p="p1", base=0.5):
    return ("sn1_inputs", (sid, g, p, 1, 0.1, 4.0, json.dumps([0.25] * 4), base, 1 - base, 0.0))


def _count(p, table="shadow_forecasts"):
    con = sqlite3.connect(p)
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def test_unchanged_row_is_written_once_and_any_change_writes(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTS_SHADOW_DEDUPE", raising=False)
    p = tmp_path / "shadow.db"
    con = sn1.db(p)
    t = [f"2026-11-07T{h:02d}:00:00Z" for h in range(10, 17)]
    assert shadow.put_row(con, _row("s0", t[0]), [_sn1_in("s0")])
    assert not shadow.put_row(con, _row("s1", t[1]), [_sn1_in("s1")])           # same content, later run: skipped
    assert not shadow.put_row(con, _row("s2", t[2]), [_sn1_in("s2")])
    assert shadow.put_row(con, _row("s3", t[3]), [_sn1_in("s3", base=0.6)])     # inputs-table change alone: written
    assert shadow.put_row(con, _row("s4", t[4], po=0.6), [_sn1_in("s4", base=0.6)])   # shadow-row change: written
    assert shadow.put_row(con, _row("s5", t[5]), [_sn1_in("s5", base=0.6)])     # back to the earlier content: written
    assert shadow.put_row(con, _row("s6", t[6], rid="r2"), [_sn1_in("s6", base=0.6)])  # another offer revision
    con.commit()
    assert [r[0] for r in con.execute("SELECT shadow_id FROM shadow_forecasts ORDER BY rowid")] == \
        ["s0", "s3", "s4", "s5", "s6"]
    assert [r[0] for r in con.execute("SELECT shadow_id FROM sn1_inputs ORDER BY rowid")] == ["s0", "s3", "s4", "s5", "s6"]
    last = con.execute("SELECT shadow_id, forecast_at, confirmed_at FROM shadow_last WHERE offer_record_id = 'r1'").fetchone()
    assert last == ("s5", t[5], t[5])
    assert con.execute("SELECT value FROM shadow_meta WHERE key = 'dedupe_since'").fetchone()[0] == t[0]
    # a re-confirmation moves confirmed_at only (monotonic) - the stored row and its forecast_at stay as first saved
    assert not shadow.put_row(con, _row("s7", "2026-11-07T20:00:00Z"), [_sn1_in("s7", base=0.6)])
    assert not shadow.put_row(con, _row("s8", "2026-11-07T19:00:00Z"), [_sn1_in("s8", base=0.6)])
    assert con.execute("SELECT shadow_id, forecast_at, confirmed_at FROM shadow_last WHERE offer_record_id = 'r1'"
                       ).fetchone() == ("s5", t[5], "2026-11-07T20:00:00Z")
    con.close()


def test_models_are_deduped_separately(tmp_path):
    con = sn1.db(tmp_path / "shadow.db")
    assert shadow.put_row(con, _row("a", "2026-11-07T10:00:00Z", mv="sn-1"))
    assert shadow.put_row(con, _row("b", "2026-11-07T10:00:00Z", mv="nrm-1"))   # same offer, other model
    assert not shadow.put_row(con, _row("c", "2026-11-07T10:30:00Z", mv="nrm-1"))
    con.commit()
    con.close()


def test_off_switch_writes_a_row_every_run(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", "0")
    p = tmp_path / "shadow.db"
    con = sn1.db(p)
    for i in range(4):
        assert shadow.put_row(con, _row(f"s{i}", f"2026-11-07T1{i}:00:00Z"), [_sn1_in(f"s{i}")])
    con.commit()
    assert con.execute("SELECT shadow_id FROM shadow_last").fetchall() == [("s3",)]     # kept current while off
    assert con.execute("SELECT COUNT(*) FROM shadow_meta WHERE key = 'dedupe_since'").fetchone()[0] == 0
    con.close()
    assert _count(p) == 4 and _count(p, "sn1_inputs") == 4


def test_switch_off_then_on_compares_with_the_row_stored_while_off(tmp_path, monkeypatch):
    con = sn1.db(tmp_path / "shadow.db")
    monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", "1")
    assert shadow.put_row(con, _row("a", "2026-11-07T10:00:00Z", po=0.55))        # on: A
    monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", "0")
    assert shadow.put_row(con, _row("b", "2026-11-07T10:30:00Z", po=0.60))        # off: B
    monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", "1")
    assert shadow.put_row(con, _row("c", "2026-11-07T11:00:00Z", po=0.55))        # on: A again is the latest -> stored
    assert not shadow.put_row(con, _row("d", "2026-11-07T11:30:00Z", po=0.55))
    con.commit()
    assert [r[0] for r in con.execute("SELECT shadow_id FROM shadow_forecasts ORDER BY rowid")] == ["a", "b", "c"]
    con.close()


# ----------------------------------------------------------- the real recorders: a run 30 min later writes nothing
@pytest.fixture(scope="module")
def hist_db(tmp_path_factory):
    import gzip
    import shutil
    from sports.model import forward
    gz = forward.ART_DIR / "history_ds1_2026-10-23.db.gz"
    if not gz.exists():
        pytest.skip("packaged history not present")
    db = tmp_path_factory.mktemp("sd1209") / "h.db"
    with gzip.open(gz, "rb") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst)
    shadow.install_extras(db)
    return db


class _O:
    def __init__(self, eid, pid, line):
        self.event_id, self.player_id, self.line, self.platform = eid, pid, line, "prizepicks"

    def offered_sides(self):
        return ("over", "under")


@pytest.mark.parametrize("model", ["sm-2", "sm-nfl-2", "sn-1", "nrm-1"])
def test_real_recorder_rerun_on_a_rebuilt_frame_writes_nothing(hist_db, tmp_path, monkeypatch, model):
    """Each recorder on the packaged history, the frame REBUILT at T and at T + 30 min (as the forward job does): the
    second run stores no row - every stored column (round-2 inputs, full feature row, base PMF, z values) repeats."""
    from sports.model import datasets, featurize, forward, study
    monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", "1")
    monkeypatch.setattr(shadow, "game_context", lambda *a, **k: {})
    hcon = datasets.connect(hist_db)
    pos, cond, mk, line, hl = {"sm-2": ("WR", "p.targets >= 6", "rec_yds", 55.5, None),
                               "sm-nfl-2": ("WR", "p.targets >= 6", "rec_yds", 55.5, (8, 8)),
                               "sn-1": ("WR", "p.targets >= 6", "rec_yds", 55.5, (8, 8)),
                               "nrm-1": ("RB", "p.carries >= 8", "rush_att", 12.5, (2, 2))}[model]
    if model == "sm-2":
        art = shadow.load("nfl")
        if art is None or mk not in art["markets"]:
            pytest.skip("no packaged sm-2 NFL rec_yds artifact")
        hl = tuple(art["markets"][mk]["half_lives"])
    r = hcon.execute(f"SELECT p.player_id, p.team, p.opp, p.home, p.position, MAX(g.start_utc) s FROM nfl_pg p JOIN "
                     f"games g ON g.game_id = p.game_id WHERE g.season = 2026 AND p.position = '{pos}' AND {cond} "
                     f"GROUP BY p.player_id ORDER BY s DESC, p.player_id LIMIT 6").fetchall()
    up = [{"game_id": f"UP_{i}", "player_id": x[0], "team": x[1], "opp": x[2], "home": x[3],
           "start_utc": "2026-10-26T17:00:00Z", "position": x[4], "season": 2026, "week": 8,
           "season_type": "regular"} for i, x in enumerate(r)]
    sm1 = forward.load_artifact("nfl")
    path, got = tmp_path / "shadow.db", []
    for at in ("2026-10-24T20:00:00Z", "2026-10-24T20:30:00Z"):
        df = study._nfl_fill(featurize.nfl_frame(hcon, h_opp=hl[0], upcoming=up, as_of=at, with_lags=False))
        upi = np.flatnonzero(np.asarray(df["is_up"], float) == 1)
        rowpos = {(df["game_id"][i], df["player_id"][i]): i for i in upi}
        base_of, pmf_of = {}, {}
        for gk, i in rowpos.items():
            p, mu = forward.pmf_from_row(sm1["markets"][mk], forward._row_dict(df, i), mk, "nfl")
            base_of[gk], pmf_of[gk] = p, (p, mu, True)
        items = [(f"offer:{k}", _O(f"ev:{k}", f"pl:{k}", line), gk, 0.6) for k, gk in enumerate(rowpos)]
        if model == "sm-2":
            rec = shadow.Recorder("nfl", hcon, at, path=path)
            rec.context = {}
            n = rec.market(mk, df, hl, rowpos, items, {})
        elif model == "sm-nfl-2":
            rec = nflv2.Recorder(hcon, at, path=path)
            n = rec.market(mk, df, hl, rowpos, items, {}, {rid: (0.4, 0.6, 0.0) for rid, *_ in items})
        elif model == "sn-1":
            rec = sn1.Recorder(at, path=path)
            n = rec.market(mk, df, hl, rowpos, items, {}, base_of, pmf_of)
        else:
            rec = nrm1.Recorder(at, path=path)
            n = rec.market(mk, df, hl, rowpos, items, {}, base_of, pmf_of)
        out = rec.close()
        assert not out["skipped"], out
        got.append((n, out["unchanged"]))
    hcon.close()
    assert got[0][0] == len(items) >= 3 and got[1] == (0, len(items)), got


# ------------------------------------------------------------------------------- held-out readers: same output
RUNS = [f"2026-11-07T{h:02d}:{m:02d}:00Z" for h in (10, 11, 12) for m in (0, 30)]     # 6 forward runs
SEQ = ["A", "A", "B", "B", "A", "A"]                                                     # content per run, per key
P = {"A": 0.55, "B": 0.62, "C": 0.41, "D": 0.47}


def _record_runs(path, model):
    """Six forward runs of three offers: two platforms at the SAME (game, player, stat, line) - same PMF and line, so the
    same content in every run, like the forward job - and one other line. Written through each model's own db()."""
    open_db = {"sn-1": sn1.db, "nrm-1": nrm1.db, "sm-nfl-2": nflv2._db}[model]
    con = open_db(path)
    other = ["C", "C", "C", "D", "D", "D"]
    for k, at in enumerate(RUNS):
        for rid, platform, line, stat, c in (("r1", "prizepicks", 4.5, "rec", SEQ[k]), ("r2", "underdog", 4.5, "rec", SEQ[k]),
                                             ("r3", "prizepicks", 3.5, "rec", other[k])):
            sid = f"{model}|{rid}|{at}"
            po = P[c]
            row = _row(sid, at, rid=rid, po=po, mv=model, line=line, stat=stat, platform=platform)
            if model == "sn-1":
                inp = [_sn1_in(sid, base=po - 0.01)]
            elif model == "nrm-1":
                inp = [("nrm1_inputs", (sid, "g1", "p1", 1, json.dumps({"z": 1.0}), 1.02, 4.0, json.dumps([0.25] * 4),
                                        po - 0.01, 1 - po + 0.01, 0.0, po - 0.02, 1 - po + 0.02, 0.0))]
            else:
                inp = [("shadow_inputs", (sid, model, "g1", "p1", json.dumps({"x": 1}), po - 0.01, 1 - po + 0.01, 0.0,
                                          0.9))]
            shadow.put_row(con, row, inp)
        con.commit()
    con.close()


def _hcon():
    h = sqlite3.connect(":memory:")
    h.execute("CREATE TABLE games (game_id TEXT, league TEXT, status TEXT)")
    h.execute("CREATE TABLE nfl_pg (game_id TEXT, player_id TEXT, pass_yds REAL, rush_yds REAL, rec_yds REAL, "
              "carries REAL, rec REAL)")
    h.execute("INSERT INTO games VALUES ('g1', 'nfl', 'final')")
    h.execute("INSERT INTO nfl_pg VALUES ('g1', 'p1', 0, 0, 61, 3, 6)")
    return h


def _norm(x):
    if isinstance(x, dict):
        return {k: _norm(v) for k, v in sorted(x.items())}
    if isinstance(x, (list, tuple)):
        return sorted((_norm(v) for v in x), key=repr)
    if isinstance(x, np.ndarray):
        return x.tolist()
    return x


@pytest.mark.parametrize("model", ["sn-1", "nrm-1", "sm-nfl-2"])
def test_heldout_rows_identical_with_dedupe_on_and_off(tmp_path, monkeypatch, model):
    out = {}
    for flag in ("1", "0"):
        monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", flag)
        p = tmp_path / f"shadow_{flag}.db"
        _record_runs(p, model)
        out[flag] = p
    assert _count(out["0"]) == 18 and _count(out["1"]) == 8      # 3 offers x 6 runs vs. distinct content only
    assert _last_per_key(out["1"]) == _last_per_key(out["0"])     # the registered unit, every column but the times
    h = _hcon()
    if model == "sn-1":
        a, b = sn1._rows(h, out["1"]), sn1._rows(h, out["0"])
    elif model == "sm-nfl-2":
        a, b = nflv2.book_rows(h, out["1"], "2026-11-01T00:00:00Z"), nflv2.book_rows(h, out["0"], "2026-11-01T00:00:00Z")
    else:
        a, b = nrm1._rows(h, out["1"]), nrm1._rows(h, out["0"])
        assert a[1] == RUNS[0]
        assert sorted((r["line"], r["mean"], r["sm1_mean"], r["p_over"], r["y"]) for r in a[0]) == [
            (3.5, 4.9, 4.0, P["D"], 6.0), (4.5, 4.9, 4.0, P["A"], 6.0)]
    h.close()
    assert a[0] if isinstance(a, tuple) else a                    # the readers really return rows
    assert _norm(a) == _norm(b)


@pytest.mark.parametrize("model", ["sn-1", "nrm-1", "sm-nfl-2"])
def test_compact_shadow_json_preserves_ids_hashes_scores_and_companion_rows(tmp_path, monkeypatch, model):
    legacy, current = tmp_path / "legacy.db", tmp_path / "current.db"
    with monkeypatch.context() as m:
        m.setattr(shadow, "_compact_pmf", lambda values, _: values)
        _record_runs(legacy, model)
    _record_runs(current, model)
    h = _hcon()
    try:
        read = {"sn-1": sn1._rows, "nrm-1": nrm1._rows, "sm-nfl-2": nflv2.book_rows}[model]
        assert _norm(read(h, legacy)) == _norm(read(h, current))
    finally:
        h.close()
    a, b = sqlite3.connect(legacy), sqlite3.connect(current)
    try:
        q = "SELECT * FROM shadow_last ORDER BY model_version, offer_record_id"
        assert a.execute(q).fetchall() == b.execute(q).fetchall()
        queries = ["SELECT shadow_id, pmf_json FROM shadow_forecasts ORDER BY shadow_id"]
        if model in ("sn-1", "nrm-1"):
            table = "sn1_inputs" if model == "sn-1" else "nrm1_inputs"
            queries.append(f"SELECT shadow_id, sm1_pmf_json FROM {table} ORDER BY shadow_id")
        for q in queries:
            original, compact = a.execute(q).fetchall(), b.execute(q).fetchall()
            assert len(original) == len(compact) == 8
            for (sid, raw), (cid, stored) in zip(original, compact):
                assert sid == cid and len(stored) < len(raw)
                assert json.dumps(json.loads(stored)) == raw
                assert b.execute("SELECT json_type(?), json_array_length(?)", (stored, stored)).fetchone() == ("array", 4)
    finally:
        a.close()
        b.close()


def test_pmf_whitespace_preserves_signed_zeros_tails_and_non_numeric_strings():
    raw = json.dumps([0.0, -0.0, 1e-12, 0.123456789123] + [0.0] * 667)
    stored = shadow._compact_pmf((raw,), 0)[0]
    assert len(stored) == len(raw) - 670
    assert json.dumps(json.loads(stored)) == raw
    for other in (None, '[1, "a, b"]', '{"a": "b, c"}'):
        assert shadow._compact_pmf((other,), 0)[0] == other


def test_nrm1_reader_closes_even_on_query_error(tmp_path, monkeypatch):
    p = tmp_path / "shadow.db"
    con = shadow.db(p)      # missing nrm1_inputs
    monkeypatch.setattr(nrm1, "db", lambda _: con)
    with pytest.raises(sqlite3.OperationalError, match="nrm1_inputs"):
        nrm1._rows(None, p)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        con.execute("SELECT 1")


def _last_per_key(p):
    """Last pre-start row per (game, player, stat, line) - A6 3 / A11 5 / A12 5 - with its inputs row, minus the
    shadow_id and forecast_at columns (the only ones that differ between a stored row and its skipped repeats)."""
    con = sqlite3.connect(p)
    tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    tab = next(t for t in ("sn1_inputs", "nrm1_inputs", "shadow_inputs") if t in tables)
    rows = con.execute(f"SELECT i.ds1_game_id, i.ds1_player_id, f.*, i.* FROM shadow_forecasts f JOIN {tab} i ON "
                       f"i.shadow_id = f.shadow_id WHERE f.forecast_at < f.event_start ORDER BY f.rowid").fetchall()
    con.close()
    last = {}
    for r in rows:
        f = r[2:2 + len(ROW_KEYS)]
        k = (r[0], r[1], f[4], f[9])
        if k not in last or f[10] > last[k][0]:
            last[k] = (f[10], f[1:10] + f[11:] + r[3 + len(ROW_KEYS):])
    return {k: v[1] for k, v in last.items()}


# ------------------------------------------------------------------- end to end: sm-1 forecasts and board unchanged
def _sm2_from_sm1(monkeypatch):
    """An sm-2 'artifact' equal to the fitted sm-1 test artifact, so the sm-2 recorder really records in the test world
    (the packaged sm-2 needs the round-2 columns of the real history)."""
    from sports.model import featurize2, forward
    art = forward.load_artifact("nba")
    fake = {"sha": "sd1209test", "markets": art["markets"]}
    monkeypatch.setattr(shadow, "load", lambda sport: fake if sport == "nba" else None)
    monkeypatch.setattr(featurize2, "augment", lambda *a, **k: None)
    monkeypatch.setattr(shadow, "RETENTION_DAYS", 100000)      # the test world is dated Jan 2026 (> 180 days ago)


def test_sm1_forecasts_inputs_and_board_byte_identical_with_dedupe_on_and_off(tmp_path, monkeypatch, fitted):  # noqa: F811
    _sm2_from_sm1(monkeypatch)
    news = _news(tmp_path / "pgn.db")
    w = {}
    for flag in ("0", "1"):
        monkeypatch.setenv("SPORTS_SHADOW_DEDUPE", flag)
        w[flag] = _world(tmp_path, monkeypatch, f"dd{flag}", "0", news, fitted)
        con = sqlite3.connect(tmp_path / f"dd{flag}" / "model" / "shadow.db")
        w[flag]["shadow"] = [r for r in con.execute(
            "SELECT offer_record_id, forecast_at, p_over, p_under, p_push, pmf_json FROM shadow_forecasts "
            "WHERE model_version = 'sm-2' ORDER BY rowid")]
        con.close()
    off, on = w["0"], w["1"]
    n = off["res"]["shadow"]["written"]
    assert n >= 2 and not off["res"]["shadow"]["skipped"], off["res"]["shadow"]   # the shadow really records
    assert off["res2"]["shadow"]["written"] == n and len(off["shadow"]) == 2 * n    # before: a full row every run
    assert on["res"]["shadow"]["written"] == n
    assert on["res2"]["shadow"]["written"] == 0 and on["res2"]["shadow"]["unchanged"] == n   # sd-1209: none again
    assert len(on["shadow"]) == n and on["shadow"] == off["shadow"][:n]
    assert {r[0]: r[2:] for r in off["shadow"][n:]} == {r[0]: r[2:] for r in on["shadow"]}   # same values per offer
    assert on["fcs"] == off["fcs"]                                  # sm-1 forecast ids, payloads, revisions, times
    assert on["inputs"] == off["inputs"]                            # saved model inputs (forecasts.db)
    assert on["files"] == off["files"]                              # every served board file, byte for byte
    assert on["summary"] == off["summary"]
    for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
        assert on["res"][k] == off["res"][k] and on["res2"][k] == off["res2"][k], k

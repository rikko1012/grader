"""nic-1 NBA input capture (sports/model/nba_capture.py): flag default OFF, forecasts identical with it on, captured
content (own status, Out ids, offer, row subset, report time), change-only + append-only, byte budget, errors never
reach sm-1, and the paged admin read."""
import json
import sqlite3

import pytest

from sports import api_model, config, store, web
from sports.contracts import ContextSnapshot
from sports.model import datasets, forward, nba_capture
from sports.tests.test_model import _hist, _store_world

FAT = "2026-01-31T21:00:00Z"
CFG = {"markets": {mk: {"market": mk, "half_lives": [5, 20], "features": ["nba.home"], "family": fam,
                        "cal": [1.0, 1.05]} for mk, fam in (("points", "negbin"), ("rebounds", "mixture"),
                                                            ("assists", "poisson"), ("threes", "ratio"))}}


def _injury(pid, status, at, present="yes", espn_date=None):
    """One ESPN report entry read at `at`; espn_date = ESPN's own entry date (unchanged on a plain re-read)."""
    d = espn_date or at
    return ContextSnapshot(league="nba", kind="injury", subject_id=pid, event_id=None, status=status, present=present,
                           detail="Knee", source="espn", source_updated_at=d, as_of=d, observed_at=at, known_at=at,
                           source_time_unknown=False)


def _world(base, monkeypatch):
    """History + artifact + store world under `base` (own DATA_DIR); returns the open store connection's path."""
    base.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "DATA_DIR", base)
    hcon = _hist(base)
    monkeypatch.setattr(datasets, "db_path", lambda: base / "history.db")
    art = base / "artifacts"
    art.mkdir(exist_ok=True)
    monkeypatch.setattr(forward, "ART_DIR", art)
    (art / "model_config_nba.json").write_text(json.dumps(CFG))
    forward.fit("nba", hcon, as_of="2026-01-31T20:00:00Z")
    return hcon


def _seed_injuries(scon):
    store.put(scon, _injury("nba:player:espn:0", "questionable", "2026-01-31T20:30:00Z"))   # the offered player
    store.put(scon, _injury("nba:player:espn:1", "out", "2026-01-31T20:30:00Z"))            # a teammate
    store.put(scon, _injury("nba:player:espn:100", "out", "2026-01-31T20:30:00Z"))          # an opponent


def _run(base, monkeypatch, flag):
    if flag:
        monkeypatch.setenv(nba_capture.FLAG, "1")
    else:
        monkeypatch.delenv(nba_capture.FLAG, raising=False)
    hcon = _world(base, monkeypatch)
    with store.opened(base / "canonical.db") as scon:
        _store_world(scon)
        _seed_injuries(scon)
        res = forward.forecast_league(scon, hcon, "nba", FAT, log=lambda *x: None)
        if isinstance(res.get("shadow_nba8"), dict):          # wall-clock run time of the nba8 shadow: not an output
            res["shadow_nba8"].pop("seconds", None)
        fcs = sorted((f.forecast_id, f.to_dict()) for _, f in store.forecasts(scon))
    icon = sqlite3.connect(base / "model" / "forecasts.db")
    inputs = icon.execute("SELECT forecast_id, model_version, market, offer_record_id, artifact_sha, forecast_at, "
                          "row_json, market_json, pmf_lo, pmf_json, policy_json FROM inputs ORDER BY forecast_id").fetchall()
    icon.close()
    return res, fcs, inputs


def test_off_by_default_writes_nothing(tmp_path, monkeypatch):
    res, fcs, _ = _run(tmp_path / "a", monkeypatch, flag=False)
    assert res["written"].get("sm-1") == 1 and "capture_nic1" not in res
    assert not (tmp_path / "a" / "model" / "nba_capture.db").exists()
    assert nba_capture.enabled() is False


def test_forecasts_identical_with_capture_on(tmp_path, monkeypatch):
    off = _run(tmp_path / "off", monkeypatch, flag=False)
    on = _run(tmp_path / "on", monkeypatch, flag=True)
    cap = on[0].pop("capture_nic1")
    assert cap["links_written"] == 1 and cap["errors"] == 0
    assert on[0] == off[0]                       # run record identical apart from the capture summary
    assert on[1] == off[1]                       # every stored forecast: same ids, same content
    assert on[2] == off[2]                       # saved inputs rows identical


def test_captured_content(tmp_path, monkeypatch):
    res, fcs, _ = _run(tmp_path, monkeypatch, flag=True)
    sm1 = [d for fid, d in fcs if d["model_version"] == "sm-1"]
    assert len(sm1) == 1
    page = nba_capture.page()
    assert page["state"] == "capturing" and len(page["rows"]) == 1
    r = page["rows"][0]
    assert r["forecast_id"] == sm1[0]["forecast_id"] and r["offer_record_id"] == sm1[0]["offer_snapshot_ids"][0]
    assert (r["platform"], r["stat"], r["variant"], r["line"], r["start_utc"]) ==         ("prizepicks", "points", "standard", 17.5, "2026-02-01T00:00:00Z")
    assert r["run_forecast_at"] == FAT and r["report_state"] == "fresh" and r["report_read_at"] <= FAT
    assert r["own_json"]["listed"] is True and r["own_json"]["status"] == "questionable"
    assert "nba:player:espn:1" in r["team_out"] and r["opp_out"] == ["nba:player:espn:100"]
    assert r["sm1_json"]["mean"] == sm1[0]["projection_mean"] and r["sm1_json"]["p_over"] == sm1[0]["p_over"]
    row = r["row_json"]
    assert set(row) == set(nba_capture.ROW_FIELDS) and row["ew_min"] > 0 and row["l5_min"] > 0
    assert row["player_id"] == "nba:player:espn:0" and row["absent_share"] > 0
    assert r["data_version"] == sm1[0]["data_version"] and r["version"] == "nic-1"


def test_change_only_and_own_status_change_without_new_forecast(tmp_path, monkeypatch):
    monkeypatch.setenv(nba_capture.FLAG, "1")
    hcon = _world(tmp_path, monkeypatch)
    with store.opened(tmp_path / "canonical.db") as scon:
        _store_world(scon)
        _seed_injuries(scon)
        r1 = forward.forecast_league(scon, hcon, "nba", FAT, log=lambda *x: None)
        # a later ESPN read with nothing changed (every ingest re-reads the report): the read time moves, the
        # content does not -> no new link, and the run marker records the newer read
        for pid, st in (("nba:player:espn:0", "questionable"), ("nba:player:espn:1", "out"),
                        ("nba:player:espn:100", "out")):
            store.put(scon, _injury(pid, st, "2026-01-31T21:20:00Z", espn_date="2026-01-31T20:30:00Z"))
        r2 = forward.forecast_league(scon, hcon, "nba", "2026-01-31T21:30:00Z", log=lambda *x: None)
        assert r1["capture_nic1"]["links_written"] == 1
        assert r2["capture_nic1"]["report_read_at"] > r1["capture_nic1"]["report_read_at"]
        assert r2["unchanged"].get("sm-1") == 1 and r2["capture_nic1"]["links_written"] == 0
        assert r2["capture_nic1"]["links_unchanged"] == 1
        # own status questionable -> day-to-day (not Out): sm-1 does not read it, so no new forecast; capture logs it
        store.put(scon, _injury("nba:player:espn:0", "day_to_day", "2026-01-31T21:40:00Z"))
        for pid in ("nba:player:espn:1", "nba:player:espn:100"):        # the same report read lists them again
            store.put(scon, _injury(pid, "out", "2026-01-31T21:40:00Z", espn_date="2026-01-31T20:30:00Z"))
        r3 = forward.forecast_league(scon, hcon, "nba", "2026-01-31T22:00:00Z", log=lambda *x: None)
        assert r3["unchanged"].get("sm-1") == 1 and r3["written"].get("sm-1") == 0
        assert r3["capture_nic1"]["links_written"] == 1
    rows = nba_capture.page()["rows"]
    runs = nba_capture.page(kind="runs")["rows"]
    assert [(r["offers_seen"], r["links_written"], r["links_unchanged"]) for r in runs] == [(1, 1, 0), (1, 0, 1), (1, 1, 0)]
    assert runs[1]["report_read_at"] == "2026-01-31T21:20:00Z" and runs[1]["run_forecast_at"] == "2026-01-31T21:30:00Z"
    assert [r["own_json"]["status"] for r in rows] == ["questionable", "day_to_day"]
    assert rows[0]["forecast_id"] == rows[1]["forecast_id"]            # the same stored forecast, re-confirmed
    assert rows[1]["put_status"] == "unchanged" and rows[1]["report_read_at"] == "2026-01-31T21:40:00Z"


def test_append_only(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch, flag=True)
    con = sqlite3.connect(nba_capture.db_path())
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE links SET line = 1")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM links")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM runs")
    con.close()


def test_byte_budget_skips_and_counts(tmp_path, monkeypatch):
    monkeypatch.setenv(nba_capture.FLAG + "_MAX_MB", "0.000001")
    res, _, _ = _run(tmp_path, monkeypatch, flag=True)
    assert res["capture_nic1"]["budget_skipped"] == 1 and res["capture_nic1"]["links_written"] == 0
    assert nba_capture.page()["rows"] == [] and nba_capture.page()["meta"]["budget_skipped"] == "1"


def test_capture_error_never_reaches_sm1(tmp_path, monkeypatch):
    off = _run(tmp_path / "off", monkeypatch, flag=False)

    def boom(*a, **k):
        raise RuntimeError("capture broke")
    monkeypatch.setattr(nba_capture, "_canon", boom)
    on = _run(tmp_path / "on", monkeypatch, flag=True)
    cap = on[0].pop("capture_nic1")
    assert cap["errors"] == 1 and cap["links_written"] == 0
    assert on[0] == off[0] and on[1] == off[1] and on[2] == off[2]

    def bad_setup(*a, **k):
        raise RuntimeError("no store read")
    monkeypatch.setattr(nba_capture, "injury_read", bad_setup)
    again = _run(tmp_path / "on2", monkeypatch, flag=True)
    assert "capture_nic1" not in again[0] and again[1] == off[1]


def test_admin_page_route(tmp_path, monkeypatch):
    def get(**q):
        return api_model.admin_model(web.Request(path="x", query=q, rest="nba-capture"))
    assert web.ROUTES["/api/sports/admin/model/*"][1] == web.ADMIN      # admin-only (existing wildcard route)
    code, body = get()
    assert code == 200 and body["state"] == "not_capturing" and body["rows"] == []
    _run(tmp_path, monkeypatch, flag=True)
    code, body = get(limit="5000")
    assert code == 200 and len(body["rows"]) == 1 and body["next_after"] is None
    code, body = get(after=str(body["rows"][0]["id"]))
    assert code == 200 and body["rows"] == []
    assert get(after="x")[0] == 400 and get(limit="y")[0] == 400 and get(kind="z")[0] == 400
    code, body = get(kind="runs")
    assert code == 200 and body["kind"] == "runs" and len(body["rows"]) == 1 and body["rows"][0]["links_written"] == 1


def test_bytes_per_link_bounded(tmp_path):
    """Storage estimate for PROTOCOL.md: bytes per captured link + row subset at a realistic size."""
    class O:                                              # minimal offer / forecast stand-ins
        platform, stat, scope, event_id, player_id = "prizepicks", "points", "full_game", "nba:espn:401", "nba:player:espn:1"
        variant = "standard"
        def offered_sides(self):
            return ("over", "under")
    rec = nba_capture.Recorder.__new__(nba_capture.Recorder)
    rec.league, rec.at, rec.dead, rec.buf = "nba", FAT, False, []
    rec.stats = {"offers_seen": 0, "links_written": 0, "links_unchanged": 0, "rows_written": 0, "budget_skipped": 0, "errors": 0}
    rec.newest, rec.listed, rec.report_state = FAT, {}, "fresh"
    rec.absences = {("g", "NY"): [f"nba:player:espn:{i}" for i in range(3)], ("g", "BOS"): ["nba:player:espn:9"]}
    rec.con = nba_capture.connect(tmp_path / "b.db")
    row = {k: 12.345678901 for k in nba_capture.ROW_FIELDS}
    row.update(game_id="g", team="NY", opp="BOS", player_id="nba:player:espn:1", position="G", pos_g="G",
               start_utc="2026-02-01T00:00:00Z")
    base = nba_capture._size(rec.con)
    n = 2000
    for i in range(n):
        o = O()
        o.line = 20.5 + i % 7

        class F:
            offer_snapshot_ids = (f"offer:prizepicks:pp:{i}:r1:abcdef0123",)
            data_version = f"ds-1:{i:016x}"
            projection_mean, p_over, p_under, p_push, artifact_version = 21.123456, 0.4512345, 0.5487655, 0.0, "sm-1:5ec8adf73a6dad18"
            model_version, calibration_version = "sm-1", "cal-1:1.01234,1.05678"
            reason_codes = ("statistical_only", "deterministic_quadrature", "thin_history", "gp:unvalidated", "gp_band:C")
        rec.add({"record_id": f"fc-{i:024x}", "status": "inserted"}, F, o, row, "2026-02-01T00:00:00Z", 21.987654)
    rec.flush()
    per = (nba_capture._size(rec.con) - base) / n
    rec.con.close()
    assert rec.stats["links_written"] == n and per < 2500, per


# ---------------------------------------------------------------------------------------- review fixes (2026-12-03)
def test_b0_pin_fields_captured(tmp_path, monkeypatch):
    """Review major 4: the holdout pins the comparator per row - model version, exact artifact, calibration version,
    reason codes and the PRE-calibration model mean (unchanged by SPORTS_FIX_PROJ_MEAN, which only moves the stored
    projection_mean)."""
    monkeypatch.delenv("SPORTS_FIX_PROJ_MEAN", raising=False)
    _, fcs_off, _ = _run(tmp_path / "plain", monkeypatch, flag=True)
    r = nba_capture.page()["rows"][0]["sm1_json"]
    sm1 = [d for _, d in fcs_off if d["model_version"] == "sm-1"][0]
    assert r["model_version"] == "sm-1" and r["artifact"] == sm1["artifact_version"]
    assert r["calibration_version"] == sm1["calibration_version"]
    assert r["codes"] == list(sm1["reason_codes"]) and "proj_mean:pmf" not in r["codes"]
    assert r["model_mean"] == pytest.approx(sm1["projection_mean"], abs=1e-6)
    plain_model_mean = r["model_mean"]
    monkeypatch.setenv("SPORTS_FIX_PROJ_MEAN", "1")
    _run(tmp_path / "fix", monkeypatch, flag=True)
    r2 = nba_capture.page()["rows"][0]["sm1_json"]
    assert "proj_mean:pmf" in r2["codes"]
    assert r2["model_mean"] == pytest.approx(plain_model_mean, abs=1e-6)      # the B0 mean the holdout scores


def test_injury_report_read_once_with_capture_on(tmp_path, monkeypatch):
    """Review minor (run time): the capture reuses forward's injury-report read instead of decoding it again."""
    calls = {"n": 0}
    orig = store._latest_rows

    def counting(con, kind, *a, **k):
        if kind == "context":
            calls["n"] += 1
        return orig(con, kind, *a, **k)
    monkeypatch.setattr(store, "_latest_rows", counting)
    off = _run(tmp_path / "off", monkeypatch, flag=False)
    n_off, calls["n"] = calls["n"], 0
    on = _run(tmp_path / "on", monkeypatch, flag=True)
    assert calls["n"] == n_off
    cap = on[0].pop("capture_nic1")
    assert cap["links_written"] == 1 and cap["report_state"] == "fresh"
    assert on[0] == off[0] and on[1] == off[1] and on[2] == off[2]


def test_link_budget_leaves_room_for_run_markers(tmp_path, monkeypatch):
    """Review major 6: at the link budget the run marker is still written and carries budget_skipped, so a scorer can
    see the gap; nothing is deleted."""
    p = tmp_path / "cap" / "model" / "nba_capture.db"
    con = nba_capture.connect(p)
    size = nba_capture._size(con)
    con.close()
    # hard cap just above the empty file: links (which stop at LINK_BUDGET_FRAC of it) are over, run markers are not
    monkeypatch.setenv(nba_capture.FLAG + "_MAX_MB", str(size / 0.99 / 1_000_000))
    res, _, _ = _run(tmp_path / "cap", monkeypatch, flag=True)
    assert res["capture_nic1"]["budget_skipped"] == 1 and res["capture_nic1"]["links_written"] == 0
    runs = nba_capture.page(kind="runs")["rows"]
    assert len(runs) == 1 and runs[0]["budget_skipped"] == 1 and nba_capture.page()["rows"] == []


def test_default_budget_covers_capture_window():
    """Review major 6: the link budget lasts >= 80 days at the high estimate (5.8 MB/day): the minimum 7 d before
    registration + the 45 d holdout + 2 d to settle (54 d), with margin. The old 256 MB default lasted 44 days."""
    import os
    assert os.environ.get(nba_capture.FLAG + "_MAX_MB") is None
    assert nba_capture.LINK_BUDGET_FRAC * nba_capture.max_bytes() >= 80 * 5.8e6


def test_readers_never_block_the_capture_writer(tmp_path):
    """The admin page is read-only (mode=ro, WAL): many concurrent reads while the recorder writes never stall or
    fail the writer, and every read returns a consistent page."""
    import threading
    import time
    p = tmp_path / "c.db"

    class O:
        platform, stat, scope, event_id, player_id, variant = "underdog", "points", "full_game", "e", "nba:player:espn:1", "balanced"

        def offered_sides(self):
            return ("over", "under")
    rec = nba_capture.Recorder.__new__(nba_capture.Recorder)
    rec.league, rec.at, rec.dead, rec.buf, rec.path = "nba", FAT, False, [], p
    rec.stats = {"offers_seen": 0, "links_written": 0, "links_unchanged": 0, "rows_written": 0, "budget_skipped": 0,
                 "errors": 0}
    rec.newest, rec.listed, rec.report_state, rec.absences = FAT, {}, "fresh", {}
    rec.con = nba_capture.connect(p)
    stop, errs, reads = threading.Event(), [], [0]

    def reader():
        while not stop.is_set():
            try:
                pg = nba_capture.page(limit=500, path=p)
                assert all(r["variant"] == "balanced" for r in pg["rows"])
                reads[0] += 1
            except Exception as e:                       # noqa: BLE001
                errs.append(repr(e))
                return
    ts_ = [threading.Thread(target=reader, daemon=True) for _ in range(16)]
    for t in ts_:
        t.start()
    t0 = time.time()
    try:
        _write_batches(rec, O)
    finally:
        stop.set()
        for t in ts_:
            t.join(10)
    took = time.time() - t0
    out = rec.close()
    assert errs == [] and reads[0] > 0
    assert out["errors"] == 0 and out["links_written"] == 2000 and took < 30, took


def _write_batches(rec, O):
    for b in range(10):
        for i in range(200):
            o = O()
            o.line = 20.5 + i % 7

            class F:
                offer_snapshot_ids = (f"offer:ud:{b}:{i}",)
                data_version = f"ds-1:{b}:{i}"
                model_version, calibration_version, reason_codes = "sm-1", "cal-1:1,1", ("statistical_only",)
                projection_mean, p_over, p_under, p_push, artifact_version = 21.1, 0.45, 0.55, 0.0, "sm-1:5ec8adf73a6dad18"
            rec.add({"record_id": f"fc-{b}-{i}", "status": "inserted"}, F, o, {"player_id": "nba:player:espn:1"},
                    "2026-02-01T00:00:00Z", 21.0)
        rec.flush()


def test_700_members_byte_identical_with_capture_on_and_admin_reads(tmp_path, monkeypatch):
    """load700 (owner rule: every server change). The capture adds an admin route to the shared sports API process. 700
    members at once on the member model route, while admins page the capture and the recorder writes: no non-200, no
    member answer touches the capture, and every member body is byte-identical with the flag on and off."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from sports.model import pipeline

    paths = [("/api/sports/model/forecasts", {"league": "nba"}),
             ("/api/sports/model/forecasts", {"league": "nba", "stat": "points"}),
             ("/api/sports/model/forecasts", {"league": "nba", "model_version": "sm-1"}),
             ("/api/sports/model/forecasts", {"league": "nba", "limit": "1"})]

    def member(i):
        path, q = paths[i % len(paths)]
        return web.dispatch(web.Request(path=path, query=q, role="member", member=f"m_{i}"))

    bodies = {}
    for flag in (False, True):
        web._CACHE.clear()
        _run(tmp_path / ("on" if flag else "off"), monkeypatch, flag=flag)
        pipeline.write_snapshot(now=FAT, include_reports=False)
        member_page = []
        orig = nba_capture.page
        monkeypatch.setattr(nba_capture, "page", lambda *a, **k: member_page.append(1) or orig(*a, **k))
        stop, admin_codes = threading.Event(), []

        def admin():
            while not stop.is_set():
                code, _, _ = web.dispatch(web.Request(path="/api/sports/admin/model/nba-capture",
                                                      query={"limit": "500"}, role="admin"))
                admin_codes.append(code)
        rec = None
        if flag:                                           # a recorder writing at the same time (the forward job)
            rec = nba_capture.Recorder.__new__(nba_capture.Recorder)
            rec.league, rec.at, rec.dead, rec.buf = "nba", FAT, False, []
            rec.path = tmp_path / "on" / "model" / "nba_capture.db"
            rec.stats = {"offers_seen": 0, "links_written": 0, "links_unchanged": 0, "rows_written": 0,
                         "budget_skipped": 0, "errors": 0}
            rec.newest, rec.listed, rec.report_state, rec.absences = FAT, {}, "fresh", {}
            rec.con = nba_capture.connect(rec.path)
        ad = [threading.Thread(target=admin, daemon=True) for _ in range(4)]
        for t in ad:
            t.start()
        t0 = time.time()
        members_done, w_started, w_err, w_win = threading.Event(), threading.Event(), [], []

        def writer():                                      # the forward job's recorder, writing through the member window
            class O:
                platform, stat, scope, event_id, player_id, variant = ("underdog", "points", "full_game", "e",
                                                                       "nba:player:espn:1", "balanced")

                def offered_sides(self):
                    return ("over", "under")
            w0 = time.time()
            w_started.set()
            try:
                while True:                                # first pass writes 2,000 links; later passes are unchanged
                    _write_batches(rec, O)
                    if members_done.is_set():
                        break
            except Exception as e:                         # noqa: BLE001
                w_err.append(repr(e))
            w_win.extend([w0, time.time()])
        wt = threading.Thread(target=writer, daemon=True) if rec is not None else None
        if wt is not None:
            wt.start()
            assert w_started.wait(10)
        try:
            m0 = time.time()
            with ThreadPoolExecutor(max_workers=700) as ex:
                fut = list(ex.map(member, range(700)))
            m1 = time.time()
            members_done.set()
            if wt is not None:
                wt.join(60)
        finally:
            members_done.set()
            stop.set()
            for t in ad:
                t.join(10)
        took = time.time() - t0
        monkeypatch.setattr(nba_capture, "page", orig)
        if rec is not None:
            out = rec.close()
            assert w_err == [] and out["errors"] == 0 and out["links_written"] == 2000, (w_err, out)
            assert w_win[0] <= m0 and w_win[1] >= m1          # the writer ran through the whole member window
        assert [c for c, _, _ in fut if c != 200] == [] and took < 60, took
        assert admin_codes and set(admin_codes) == {200}
        assert len(member_page) == len(admin_codes)        # only the admin route reads the capture
        assert all(json.loads(b)["count"] >= 1 for _, b, _ in fut[:len(paths)])
        bodies[flag] = [b for _, b, _ in fut]
    assert bodies[True] == bodies[False]

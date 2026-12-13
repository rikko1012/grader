"""fwd-speed-1212: model-forward ran 829.9 / 900.0 / 900.1 s against its 900 s kill (live 2026-12-12). On a live-shaped
fixture the steady-state run spent 105 of 300 s in store.put (one write transaction + commit per forecast, ~7 per target
offer) and 70 s refitting mi-1 for targets whose inputs equal an earlier target's. The cuts change no stored byte:
  * forecasts are written in batches (same puts, same order, fewer commits) - SPORTS_FORECAST_PUT_BATCH=1 restores one
    commit per forecast;
  * mi-1 is fitted once per exactly-equal input (PrizePicks + Underdog at one line share it);
  * each input record's known_at is read once per league run for the leakage guard (same checks, same errors);
  * the stamps file carries each phase's seconds, written as each phase ends (a killed run still shows its profile).
No network; test fixtures only."""
import json

import pytest

from sports import store
from sports.contracts import SideQuote
from sports.model import datasets, forward, fwd, market
from sports.tests import helpers as h
from sports.tests.test_model import _hist, _store_world

AT = "2026-01-31T21:00:00Z"
SEEN = "2026-01-31T20:55:00Z"                        # 5 min before the forecast: inside mc-1's 15 min quote age


def _poly(pid, line, oid, bid=0.47, ask=0.51):
    return h.offer(platform="polymarket", oid=oid, line=line, player_id=pid, observed_at=SEEN,
                   listed_start_utc="2026-02-01T00:00:00Z",
                   sides=(SideQuote("over", True, "exchange_yes_no", bid=bid, ask=ask),
                          SideQuote("under", True, "exchange_yes_no", bid=round(1 - ask, 4), ask=round(1 - bid, 4))),
                   liquidity=(("liquidity", 500.0),))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The test_model artifact + store world, plus PrizePicks AND Underdog at one line and a Polymarket quote for three
    players, so every target has sm-1, mi-1, mc-1 and mkt-polymarket forecasts."""
    hcon = _hist(tmp_path)
    monkeypatch.setattr(datasets, "db_path", lambda: tmp_path / "history.db")
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setattr(forward, "ART_DIR", art)
    cfg = {"markets": {mk: {"market": mk, "half_lives": [5, 20], "features": ["nba.home"], "family": fam,
                            "cal": [1.0, 1.05]} for mk, fam in (("points", "negbin"), ("rebounds", "mixture"),
                                                                ("assists", "poisson"), ("threes", "ratio"))}}
    (art / "model_config_nba.json").write_text(json.dumps(cfg))
    forward.fit("nba", hcon, as_of="2026-01-31T20:00:00Z")

    def make(path):
        scon = store.connect(path)
        _store_world(scon)
        for j, pid in enumerate(("nba:player:espn:0", "nba:player:espn:1", "nba:player:espn:100")):
            for plat in ("prizepicks", "underdog"):
                store.put(scon, h.offer(platform=plat, oid=f"{plat}:{j}", line=15.5, player_id=pid, observed_at=SEEN,
                                        listed_start_utc="2026-02-01T00:00:00Z"))
            store.put(scon, _poly(pid, 15.5, f"poly:{j}"))
        return scon
    return hcon, make


def _rows(scon):
    recs = scon.execute("SELECT kind, record_id, source, source_key, revision, content_hash, payload, known_at, stored_at "
                        "FROM records WHERE kind = 'forecast' ORDER BY rowid").fetchall()
    keys = scon.execute("SELECT * FROM forecast_keys ORDER BY rowid").fetchall()
    return [tuple(r) for r in recs], [tuple(r) for r in keys]


def _run(scon, hcon, monkeypatch, at=AT):
    monkeypatch.setattr(store, "now_utc", lambda: at)     # stored_at of each row: frozen, so rows compare byte for byte
    return forward.forecast_league(scon, hcon, "nba", at, log=lambda *x: None)


def test_forecasts_are_committed_in_batches_not_one_per_forecast(world, tmp_path, monkeypatch):
    hcon, make = world
    scon = make(tmp_path / "canonical.db")
    calls = {"own_commit": 0, "puts": 0}
    real = store.put

    def put(con, rec, known_at=None, commit=True):
        if rec.KIND == "forecast":
            calls["puts"] += 1
            calls["own_commit"] += bool(commit)
        return real(con, rec, known_at=known_at, commit=commit)
    monkeypatch.setattr(store, "put", put)
    res = _run(scon, hcon, monkeypatch)
    assert sum(res["written"].values()) == calls["puts"] >= 20, res["written"]
    assert calls["own_commit"] == 0                      # main: one write transaction + commit per forecast
    assert res["put_commits"] <= 4                       # one per market that wrote (the batch is 200)
    assert not scon.in_transaction                       # every batch committed before the league returns


def test_batched_writes_store_exactly_what_one_commit_per_forecast_stores(world, tmp_path, monkeypatch):
    hcon, make = world
    out = {}
    for label, size in (("one", "1"), ("batched", "200"), ("tiny", "3")):
        monkeypatch.setenv("SPORTS_FORECAST_PUT_BATCH", size)
        scon = make(tmp_path / f"{label}.db")
        first = _run(scon, hcon, monkeypatch)
        again = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")    # second run: every forecast re-confirmed
        out[label] = (_rows(scon), first["written"], again["unchanged"])
        scon.close()
    assert out["one"][0][0] and out["one"] == out["batched"] == out["tiny"]
    assert sum(out["one"][2].values()) == sum(out["one"][1].values())    # the re-run wrote nothing new


def test_mi1_is_fitted_once_for_equal_inputs_with_the_same_result(world, tmp_path, monkeypatch):
    hcon, make = world
    scon = make(tmp_path / "canonical.db")
    fits = []
    real = market.market_informed
    monkeypatch.setattr(market, "market_informed", lambda *a: fits.append(1) or real(*a))
    res = _run(scon, hcon, monkeypatch)
    # 3 players x (PrizePicks + Underdog at 15.5) + the world's own PrizePicks 17.5 line for player 0: 7 targets, and
    # per player one sm-1 PMF and one Polymarket quote (mi-1 does not depend on the target's line) -> 3 distinct fits
    assert res["written"]["mi-1"] == 7
    assert len(fits) == 3                                # main: 7 - one golden-section fit per target
    mi = [f for _, f in store.forecasts(scon, model_version="mi-1")]
    by_line = {}
    for f in mi:
        by_line.setdefault((f.player_id, f.line), set()).add((f.p_over, f.p_under, f.projection_mean,
                                                              f.calibration_version))
    assert all(len(v) == 1 for v in by_line.values())    # PP and UD share the fit: equal inputs, equal outputs
    for f in mi:                                         # and each equals a fresh, unmemoized fit of its saved inputs
        orig, again = forward.replay(f.forecast_id, scon)
        assert again == orig


def test_the_leakage_guard_reads_each_input_once_and_still_refuses(world, tmp_path, monkeypatch):
    hcon, make = world
    scon = make(tmp_path / "canonical.db")
    reads = []
    real = store.row_meta
    monkeypatch.setattr(store, "row_meta", lambda con, rid: reads.append(rid) or real(con, rid))
    monkeypatch.setattr(store, "assert_known_before", lambda *a: pytest.fail("per-forecast guard read"))
    _run(scon, hcon, monkeypatch)
    # main read each target offer once per forecast made on it (sm-1, mi-1, mc-1, mkt-polymarket): 4 times
    targets = [r[0] for r in scon.execute("SELECT record_id FROM records WHERE kind='offer' AND platform IN "
                                          "('prizepicks', 'underdog')")]
    assert len(targets) == 7 and all(reads.count(t) == 1 for t in targets)
    known = {}
    rid = scon.execute("SELECT record_id FROM records WHERE kind='offer' AND platform='underdog' LIMIT 1").fetchone()[0]
    assert forward._assert_known(scon, (rid,), AT, known) and rid in known
    with pytest.raises(store.LeakageError, match="known_at .* > forecast_at"):
        forward._assert_known(scon, (rid,), "2026-01-31T20:00:00Z", {})
    with pytest.raises(store.LeakageError, match="unknown record"):
        forward._assert_known(scon, ("offer:nope",), AT, known)


def test_the_stamps_file_shows_each_phase_even_when_the_run_is_killed(monkeypatch):
    from sports.tests.test_fwd_league_order import Killed
    import contextlib
    import sqlite3
    from sports.model import pipeline
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.setattr(fwd, "verify_artifacts", lambda: {"state": "ok"})
    monkeypatch.setattr(fwd, "install_history", lambda: {"state": "present"})
    monkeypatch.setattr(fwd, "refresh_nba", lambda now: {"state": "ok"})
    monkeypatch.setattr(fwd, "refresh_nfl", lambda now: {"state": "ok"})
    monkeypatch.setattr(fwd, "open_history", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(fwd, "_trim", lambda: None)

    @contextlib.contextmanager
    def opened():
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE forecast_keys (x)")
        yield con
        con.close()
    monkeypatch.setattr(store, "opened", opened)
    monkeypatch.setattr(pipeline, "publish_run", lambda s: None)
    monkeypatch.setattr(forward, "forecast_league",
                        lambda scon, hcon, lg, forecast_at=None, log=None: {"league": lg, "written": {}})

    def snapshot(**k):
        raise Killed()                                   # the 900 s kill lands in the post-league tail
    monkeypatch.setattr(pipeline, "write_snapshot", snapshot)
    with pytest.raises(Killed):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    st = fwd.league_stamps()
    assert st["_run"]["complete"] is False
    assert set(st["_run"]["steps_s"]) == {"setup", "nba", "nfl"}     # how far it got, and the seconds (fwd-tail-1212:
    # the snapshot now runs before the shadow counts, so a kill in it comes right after the leagues)
    assert "ran_s" in st["nba"] and "ran_s" in st["nfl"]
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: {})
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    st = fwd.league_stamps()
    assert st["_run"]["complete"] is True and "snapshot" in st["_run"]["steps_s"]


def test_the_snapshot_builds_only_the_kept_forecasts_and_keeps_the_same_ones(world, tmp_path, monkeypatch):
    """write_snapshot reads every stored forecast of a not-started event; only the latest per (current offer revision,
    version) is shown. Superseded ones (a quote moved, the market forecasts were made again) are no longer built into
    Forecast objects - the kept set and its order are the original rule's."""
    from sports.model import pipeline
    hcon, make = world
    scon = make(tmp_path / "canonical.db")
    _run(scon, hcon, monkeypatch)
    for j, pid in enumerate(("nba:player:espn:0", "nba:player:espn:1", "nba:player:espn:100")):
        store.put(scon, _poly(pid, 15.5, f"poly:{j}", bid=0.40, ask=0.44))        # the quote moved: new revision
    again = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    assert again["written"]["mc-1"] == 7                 # market forecasts made again on the same target offers
    scon.close()
    rows = []
    with store.opened(tmp_path / "canonical.db") as con:
        current = pipeline.current_offer_ids(con, "nba", ["nba:espn:1"])
        for r in con.execute("SELECT record_id, payload FROM records WHERE kind = 'forecast' AND event_id IN (?)",
                             ("nba:espn:1",)):
            rows.append(store._rec(r))
    want = {}                                            # the original keep rule, on full records
    for fc in rows:
        if fc.league != "nba" or not fc.offer_snapshot_ids or fc.offer_snapshot_ids[0] not in current:
            continue
        key = (fc.offer_snapshot_ids[0], fc.model_version)
        if key in want and want[key].forecast_at >= fc.forecast_at:
            continue
        want[key] = fc
    built = []
    real = store.from_dict
    monkeypatch.setattr(store, "from_dict", lambda d: built.append(d.get("kind")) or real(d))
    monkeypatch.setattr(store, "db_path", lambda: tmp_path / "canonical.db")
    out = pipeline.write_snapshot(now=AT, include_reports=False)
    shown = json.loads((pipeline.api_dir() / "forecasts_nba.json").read_text(encoding="utf-8"))["forecasts"]
    assert len(rows) > len(want) == out["leagues"]["nba"]["forecasts"] == len(shown)
    assert built.count("forecast") == len(want)          # main: one Forecast per stored row read
    assert [v.get("forecast_id") for v in shown] == [fc.forecast_id for fc in want.values()]


def test_same_forecasts_and_rechecks(world, tmp_path, monkeypatch):
    from contextlib import closing
    hcon, make = world
    compared = []
    for switch in ("0", "1"):
        monkeypatch.setenv("SPORTS_FORWARD_READ_1213", switch)
        with closing(make(tmp_path / (switch + ".db"))) as con:
            first = _run(con, hcon, monkeypatch)
            again = _run(con, hcon, monkeypatch, "2026-01-31T21:05:00Z")
            compared.append((_rows(con), first["written"], again["unchanged"]))
            assert sum(first["written"].values()) >= 20
            assert sum(again["unchanged"].values()) == sum(first["written"].values())
    assert compared[0] == compared[1]

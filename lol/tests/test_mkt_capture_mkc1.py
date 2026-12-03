"""mkc-1 (LOL_MKT_CAPTURE, default OFF): shadow capture of the match markets per saved forecast. It must never change a
saved forecast, a grade or a chance, must write nothing when off, must survive a failing lookup, must throttle per
(series, team) and must prune to its retention. Every team, player and price is a TEST FIXTURE (no network)."""
import json
from datetime import datetime, timedelta, timezone

from lol.center import forecast, markets, mkt_capture, store
from lol.tests.test_consolidation import con, _future_world  # noqa: F401

COLS = ("platform", "market_key", "line", "stat", "scope", "sid", "pid", "tid", "opp_tid", "model_version", "lambda", "nb_size",
        "p_over", "p_under", "p_push", "model_side", "side_offered", "grade", "grade_label", "units_policy", "units", "inputs",
        "flags", "slip_eligible", "slip_reasons", "cal_version", "state_sha")


def fake_market(calls):
    def m(team, opp, start):
        calls.append((team, opp, start))
        p = 0.62 if team == "Alpha Esports" else 0.38
        return {"found": True, "team": team, "opponent": opp, "team_prob": p, "source": "midpoint", "liquidity": 12345,
                "flags": [], "market_id": "pm1", "best_of": 3, "start": start,
                "games": {"game1": {"team_prob": p, "liquidity": 900}},
                "games_total": [{"line": 2.5, "over_prob": 0.41}], "total_kills": {"game1": [{"line": 27.5, "over_prob": 0.52}]},
                "retrieved_at": "2026-12-03T00:00:00+00:00"}
    return m


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_off_by_default_writes_nothing_and_never_calls_the_market(con, tmp_path, monkeypatch):
    monkeypatch.delenv("LOL_MKT_CAPTURE", raising=False)
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    calls = []
    c = forecast.run(con, db, market=fake_market(calls))
    assert c["saved"] == 1 and "mkc1" not in c
    assert "lol_mkt_capture" not in _tables(con) and "lol_mkt_capture_link" not in _tables(con)
    assert not mkt_capture.enabled()


def test_on_saves_the_identical_forecast_and_logs_the_market_with_its_time(con, tmp_path, monkeypatch):
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    calls = []
    monkeypatch.delenv("LOL_MKT_CAPTURE", raising=False)
    assert forecast.run(con, db, market=fake_market(calls))["saved"] == 1
    off = dict(con.execute("SELECT * FROM lol_forecasts").fetchone())
    con.execute("DELETE FROM lol_forecasts")
    con.commit()
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    c = forecast.run(con, db, market=fake_market(calls))
    assert c["saved"] == 1 and c["mkc1"].get("captured") == 1 and c["mkc1"].get("linked") == 1
    on = dict(con.execute("SELECT * FROM lol_forecasts").fetchone())
    assert {k: off[k] for k in COLS} == {k: on[k] for k in COLS}          # grade, chance, inputs, stake: unchanged
    cap = dict(con.execute("SELECT * FROM lol_mkt_capture").fetchone())
    link = dict(con.execute("SELECT * FROM lol_mkt_capture_link").fetchone())
    assert cap["found"] == 1 and cap["sid"] == on["sid"] and cap["tid"] == on["tid"] and cap["retrieved_at"]
    assert cap["p_team"] in (0.62, 0.38) and cap["team_name"] in ("Alpha Esports", "Beta Gaming")
    pl = json.loads(cap["payload"])
    assert pl["total_kills"]["game1"][0]["line"] == 27.5 and pl["games_total"][0]["over_prob"] == 0.41
    assert link["forecast_id"] == on["id"] and link["capture_id"] == cap["id"] and link["line"] == on["line"]
    assert link["forecast_at"] == on["forecast_at"] and cap["captured_at"] < on["series_start"]


def test_throttle_reuses_the_last_payload_and_a_new_line_still_links(con, tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    calls = []
    forecast.run(con, db, market=fake_market(calls))
    raw["over_under_lines"][0]["stat_value"] = "7.5"                      # the line moves -> a new forecast record
    markets.poll(con, "underdog", fetcher=lambda p: (200, json.dumps(raw).encode()))
    c = forecast.run(con, db, market=fake_market(calls))
    assert c["saved"] == 1 and c["mkc1"].get("throttled") == 1
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture").fetchone()[0] == 1
    links = con.execute("SELECT capture_id, line FROM lol_mkt_capture_link ORDER BY id").fetchall()
    assert len(links) == 2 and links[0][0] == links[1][0] and links[1][1] == 7.5


def test_a_failing_lookup_never_touches_the_forecast(con, tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    db, start, raw = _future_world(con, tmp_path, monkeypatch)

    def boom(team, opp, start):
        raise TimeoutError("feed down")
    c = forecast.run(con, db, market=boom)
    assert c["saved"] == 1 and not any(k.startswith("error") for k in c)
    cap = dict(con.execute("SELECT * FROM lol_mkt_capture").fetchone())
    assert cap["found"] == 0 and cap["p_team"] is None and "TimeoutError" in cap["payload"]


def test_capture_cycle_swallows_a_broken_database(monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")

    class Broken:
        def executescript(self, *a):
            raise RuntimeError("disk full")

        def rollback(self):
            pass
    out = mkt_capture.capture_cycle(Broken(), [(1, "2026-12-03T00:00:00Z", {"sid": "s", "tid": "t"})], lambda *a: {})
    assert out.get("error: RuntimeError") == 1


def test_no_market_function_means_no_capture(con, tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    c = forecast.run(con, db)                                             # tests / CLI: no market lookup at all
    assert c["saved"] == 1 and c["mkc1"] == {"v": mkt_capture.VERSION}


def test_retention_prunes_old_rows_once_per_day(con, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    monkeypatch.setenv("LOL_MKT_CAPTURE_KEEP_DAYS", "30")
    mkt_capture.ensure(con)
    now = datetime(2026, 12, 3, tzinfo=timezone.utc)
    old = (now - timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    con.execute("INSERT INTO lol_mkt_capture (captured_at, sid, tid, sha) VALUES (?, 'old', 't', 'x')", (old,))
    con.execute("INSERT INTO lol_mkt_capture_link (forecast_id, forecast_at) VALUES (1, ?)", (old,))
    con.commit()
    calls = []
    out = mkt_capture.capture_cycle(con, [(2, "2026-12-03T00:00:00Z", {"sid": "s9", "tid": "t9"})], fake_market(calls), now)
    assert out["pruned"] == 2 and out.get("no_team_name") == 1
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture WHERE sid = 'old'").fetchone()[0] == 0
    assert store.get_meta(con, mkt_capture.PRUNE_META) == "2026-12-03"
    out2 = mkt_capture.capture_cycle(con, [(3, "2026-12-03T01:00:00Z", {"sid": "s9", "tid": "t9"})], fake_market(calls), now)
    assert "pruned" not in out2


def test_real_match_odds_on_the_saved_polymarket_page_with_c_series_names(con, monkeypatch):
    """The production lookup (lol/odds.match_odds) on the saved 2026-10-17 Polymarket page, team names from c_series (the
    Underdog path: no team on the offer), the forecast's 'Z' start string, payload size measured."""
    from lol import odds
    from lol.tests.test_lol_sources import _clock, fixture
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    _clock(monkeypatch, datetime(2026, 10, 17, 2, 0, tzinfo=timezone.utc))
    ev = fixture("polymarket_lol_2026-10-17.json")
    con.execute("INSERT INTO c_series (sid, best_of, team1, team2, team1_name, team2_name, scheduled_utc) VALUES "
                "('lol:series:000091', 5, 'lol:team:000036', 'lol:team:000019', 'MVK Esports', 'FURIA', '2026-10-17T18:00:00Z')")
    con.commit()
    rec = {"sid": "lol:series:000091", "tid": "lol:team:000019", "opp_tid": "lol:team:000036", "series_start": "2026-10-17T18:00:00Z",
           "best_of": 5, "platform": "underdog", "market_key": "ud:x|balanced", "line": 9.5, "stat": "kills", "scope": "123",
           "model_version": "lpf-1"}
    out = mkt_capture.capture_cycle(con, [(7, "2026-10-17T02:00:00Z", rec)],
                                    lambda t, o, s: odds.match_odds(t, o, s, events=ev), datetime(2026, 10, 17, 2, 0, tzinfo=timezone.utc))
    assert out.get("captured") == 1, out
    cap = dict(con.execute("SELECT * FROM lol_mkt_capture").fetchone())
    assert cap["found"] == 1 and 0 < cap["p_team"] < 1 and cap["team_name"] == "FURIA"
    pl = json.loads(cap["payload"])
    assert pl["best_of"] == 5 and set(pl["total_kills"]) >= {"game1", "game2"} and pl["games_total"]
    assert len(cap["payload"]) < 1500                                     # bounded payload (measured on a real page)
    mirror = odds.match_odds("MVK Esports", "FURIA", events=ev)          # oriented to the team asked for
    assert abs(cap["p_team"] - (1 - mirror["team_prob"])) < 1e-9


def test_leaguepedia_disambiguation_suffix_is_dropped_for_the_lookup():
    assert mkt_capture.clean("LYON (2024 American Team)") == "LYON"
    assert mkt_capture.clean("FURIA") == "FURIA" and mkt_capture.clean(None) is None


def test_a_failed_lookup_is_not_cached_the_next_cycle_retries(con, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    con.execute("INSERT INTO c_series (sid, best_of, team1, team2, team1_name, team2_name, scheduled_utc) VALUES "
                "('s1', 3, 'tA', 'tB', 'Alpha Esports', 'Beta Gaming', '2026-12-05T10:00:00Z')")
    con.commit()
    rec = {"sid": "s1", "tid": "tA", "opp_tid": "tB", "series_start": "2026-12-05T10:00:00Z"}
    now = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)

    def boom(*a):
        raise TimeoutError("feed down")
    mkt_capture.capture_cycle(con, [(1, "2026-12-03T10:00:00Z", rec)], boom, now)
    calls = []
    out = mkt_capture.capture_cycle(con, [(2, "2026-12-03T10:02:00Z", rec)], fake_market(calls), now + timedelta(minutes=2))
    assert calls and out.get("captured") == 1 and "throttled" not in out
    rows = con.execute("SELECT found FROM lol_mkt_capture ORDER BY id").fetchall()
    assert [r[0] for r in rows] == [0, 1]

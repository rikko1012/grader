"""mkc-1 (LOL_MKT_CAPTURE, default OFF): shadow capture of the match markets per saved forecast. It must never change a
saved forecast, a grade or a chance, must write nothing when off, must survive a failing lookup, must throttle per
(series, team), must never delete a row (hard cap: skip and count), must never hold a write transaction across a market
lookup, and must stop calling a failing feed (breaker + time budget). Every team, player and price is a TEST FIXTURE (no network)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from lol.center import forecast, markets, mkt_capture, store
from lol.tests.test_consolidation import con, _future_world  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_breaker():
    mkt_capture.reset_breaker()
    yield
    mkt_capture.reset_breaker()

COLS = ("platform", "market_key", "line", "stat", "scope", "sid", "pid", "tid", "opp_tid", "model_version", "lambda", "nb_size",
        "p_over", "p_under", "p_push", "model_side", "side_offered", "grade", "grade_label", "units_policy", "units", "inputs",
        "flags", "slip_eligible", "slip_reasons", "cal_version", "state_sha")


def fake_market(calls, at=None):
    """at: the feed fetch time (default: the real clock, as the worker's 60 s event cache gives)."""
    def m(team, opp, start):
        calls.append((team, opp, start))
        p = 0.62 if team == "Alpha Esports" else 0.38
        return {"found": True, "team": team, "opponent": opp, "team_prob": p, "source": "midpoint", "liquidity": 12345,
                "flags": [], "market_id": "pm1", "best_of": 3, "start": start,
                "games": {"game1": {"team_prob": p, "liquidity": 900}},
                "games_total": [{"line": 2.5, "over_prob": 0.41}], "total_kills": {"game1": [{"line": 27.5, "over_prob": 0.52}]},
                "retrieved_at": (at or datetime.now(timezone.utc)).isoformat(timespec="seconds")}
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
    assert len(calls) == 1                  # the forecast's own team_win lookup (forecast.py:743) only - none from the capture
    assert mkt_capture.capture_cycle(con, [(1, "2026-12-03T00:00:00Z", {"sid": "s", "tid": "t"})], fake_market(calls)) == {
        "v": mkt_capture.VERSION}
    assert len(calls) == 1 and "lol_mkt_capture" not in _tables(con)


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


def test_old_rows_are_never_deleted(con, monkeypatch):
    """Never delete (holdout rows must survive): no age retention, no prune."""
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    mkt_capture.ensure(con)
    now = datetime(2026, 12, 3, tzinfo=timezone.utc)
    old = (now - timedelta(days=900)).strftime("%Y-%m-%dT%H:%M:%SZ")
    con.execute("INSERT INTO lol_mkt_capture (captured_at, sid, tid, sha) VALUES (?, 'old', 't', 'x')", (old,))
    con.execute("INSERT INTO lol_mkt_capture_link (forecast_id, forecast_at) VALUES (1, ?)", (old,))
    con.commit()
    calls = []
    out = mkt_capture.capture_cycle(con, [(2, "2026-12-03T00:00:00Z", {"sid": "s9", "tid": "t9"})], fake_market(calls), now)
    assert "pruned" not in out and out.get("no_team_name") == 1
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture WHERE sid = 'old'").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture_link WHERE forecast_id = 1").fetchone()[0] == 1


def _series(con, sid="s1"):
    con.execute("INSERT INTO c_series (sid, best_of, team1, team2, team1_name, team2_name, scheduled_utc) VALUES "
                "(?, 3, 'tA', 'tB', 'Alpha Esports', 'Beta Gaming', '2026-12-05T10:00:00Z')", (sid,))
    con.commit()


def _recs(sid="s1"):
    return [{"sid": sid, "tid": "tA", "opp_tid": "tB", "series_start": "2026-12-05T10:00:00Z"},
            {"sid": sid, "tid": "tB", "opp_tid": "tA", "series_start": "2026-12-05T10:00:00Z"}]


def test_hard_cap_skips_and_counts_never_deletes(con, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    monkeypatch.setattr(mkt_capture, "CAP_PAYLOAD", 1)
    monkeypatch.setattr(mkt_capture, "CAP_LINK", 3)
    _series(con)
    now = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    a, b = _recs()
    calls = []
    out = mkt_capture.capture_cycle(con, [(1, "2026-12-03T10:00:00Z", a), (2, "2026-12-03T10:00:00Z", b)], fake_market(calls, now), now)
    assert out.get("captured") == 1 and out.get("skipped_cap_payload") == 1 and out.get("linked") == 2
    out = mkt_capture.capture_cycle(con, [(3, "2026-12-03T10:01:00Z", a), (4, "2026-12-03T10:01:00Z", b)], fake_market(calls, now),
                                    now + timedelta(minutes=1))
    assert out.get("linked") == 1 and out.get("skipped_cap_link") == 1
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture").fetchone()[0] == 1
    assert [r[0] for r in con.execute("SELECT forecast_id FROM lol_mkt_capture_link ORDER BY id")] == [1, 2, 3]


def test_no_write_transaction_is_open_during_a_market_lookup(con, monkeypatch):
    """A lookup can take 25 s x 3 tries; the worker's other threads write the same SQLite file, so the capture must do every
    lookup before its first INSERT."""
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    _series(con)
    seen = []

    def m(team, opp, start):
        seen.append(con.in_transaction)
        return fake_market([], datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc))(team, opp, start)
    out = mkt_capture.capture_cycle(con, [(i, "2026-12-03T10:00:00Z", r) for i, r in enumerate(_recs(), 1)], m,
                                    datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc))
    assert out.get("captured") == 2 and seen == [False, False]


def test_a_feed_failure_trips_the_breaker_for_the_cycle_and_backs_off(con, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    _series(con)
    _series(con, "s2")
    now = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    calls = []

    def boom(*a):
        calls.append(a)
        raise TimeoutError("feed down")
    saved = [(i, "2026-12-03T10:00:00Z", r) for i, r in enumerate(_recs() + _recs("s2"), 1)]
    out = mkt_capture.capture_cycle(con, saved, boom, now)
    assert len(calls) == 1 and out.get("lookup_failed") == 1 and out.get("skipped_breaker") == 3
    out = mkt_capture.capture_cycle(con, saved, boom, now + timedelta(seconds=30))       # inside the back-off: no call
    assert len(calls) == 1 and out.get("skipped_breaker") == 4
    good = []
    out = mkt_capture.capture_cycle(con, saved, fake_market(good, now), now + timedelta(seconds=61))   # back-off over: retried
    assert len(good) == 4 and out.get("captured") == 4
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture WHERE found = 1 AND p_team IS NULL").fetchone()[0] == 0


def test_a_slow_feed_hits_the_cycle_time_budget(con, monkeypatch):
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    monkeypatch.setenv("LOL_MKT_CAPTURE_BUDGET_S", "10")
    _series(con)
    _series(con, "s2")
    t = [0.0]
    monkeypatch.setattr(mkt_capture, "_mono", lambda: t[0])
    calls = []

    def slow(team, opp, start):
        calls.append(team)
        t[0] += 11                                   # each lookup "takes" 11 s
        return fake_market([], datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc))(team, opp, start)
    saved = [(i, "2026-12-03T10:00:00Z", r) for i, r in enumerate(_recs() + _recs("s2"), 1)]
    out = mkt_capture.capture_cycle(con, saved, slow, datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc))
    assert len(calls) == 1 and out.get("skipped_budget") == 3 and out.get("linked") == 4


def test_a_miss_records_whether_a_listing_was_open_near_the_start(con, monkeypatch):
    """Registration gate needs no-listing vs name-miss: read from the cached events only (no extra fetch)."""
    from lol import odds
    from lol.tests.test_lol_sources import fixture
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    ev = fixture("polymarket_lol_2026-10-17.json")
    monkeypatch.setattr(odds, "_EV", {"at": 1.0, "data": ev})
    monkeypatch.setattr(odds, "upcoming_events", lambda **k: (_ for _ in ()).throw(AssertionError("no fetch")))
    con.execute("INSERT INTO c_series (sid, best_of, team1, team2, team1_name, team2_name, scheduled_utc) VALUES "
                "('sx', 5, 'tA', 'tB', 'FURIA', 'Nobody Gaming', '2026-10-17T18:00:00Z')")
    con.commit()
    rec = {"sid": "sx", "tid": "tA", "opp_tid": "tB", "series_start": "2026-10-17T18:00:00Z"}
    out = mkt_capture.capture_cycle(con, [(1, "2026-10-17T02:00:00Z", rec)],
                                    lambda t, o, s: {"found": False, "note": "No open Polymarket market"},
                                    datetime(2026, 10, 17, 2, 0, tzinfo=timezone.utc))
    assert out.get("captured") == 1
    pl = json.loads(con.execute("SELECT payload FROM lol_mkt_capture").fetchone()[0])
    assert pl["found"] is False and pl["miss"]["open_near_start"] >= 1 and pl["miss"]["team_seen"] is True
    assert pl["miss"]["opp_seen"] is False
    near = pl["miss"]["near"]                                            # the near-start listings' names, for a manual check
    assert 1 <= len(near) <= mkt_capture.MISS_NEAR_MAX and any("FURIA" in t for x in near for t in x["teams"]) and near[0]["start"]


def test_member_board_is_byte_identical_with_the_flag_on_or_off(con, tmp_path, monkeypatch):
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    monkeypatch.setattr(store, "now_iso", lambda *a, **k: "2026-12-03T00:00:00Z")
    at = datetime.now(timezone.utc).replace(microsecond=0)
    boards = {}
    for flag in ("0", "1"):
        monkeypatch.setenv("LOL_MKT_CAPTURE", flag)
        con.execute("DELETE FROM lol_forecasts")
        con.execute("DELETE FROM sqlite_sequence WHERE name = 'lol_forecasts'")
        con.commit()
        c = forecast.run(con, db, market=fake_market([]))
        assert c["saved"] == 1 and (("mkc1" in c) == (flag == "1"))
        b = forecast.board(con, now=at)
        assert len(b["rows"]) == 1 and b["rows"][0]["forecast"]["line"]         # a real member row, not an empty board
        boards[flag] = json.dumps(b, sort_keys=True, default=str)
    assert boards["0"] == boards["1"]
    assert con.execute("SELECT COUNT(*) FROM lol_mkt_capture_link").fetchone()[0] == 1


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
    out = mkt_capture.capture_cycle(con, [(2, "2026-12-03T10:02:00Z", rec)], fake_market(calls, now), now + timedelta(minutes=2))
    assert calls and out.get("captured") == 1 and "throttled" not in out
    rows = con.execute("SELECT found FROM lol_mkt_capture ORDER BY id").fetchall()
    assert [r[0] for r in rows] == [0, 1]


def test_a_stale_feed_answer_trips_the_breaker_but_is_kept_with_its_true_fetch_time(con, monkeypatch):
    """odds.upcoming_events keeps the last list when a download fails, so an outage shows up as an old retrieved_at."""
    monkeypatch.setenv("LOL_MKT_CAPTURE", "1")
    _series(con)
    now = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    calls = []
    out = mkt_capture.capture_cycle(con, [(i, "2026-12-03T10:00:00Z", r) for i, r in enumerate(_recs(), 1)],
                                    fake_market(calls, now - timedelta(hours=1)), now)
    assert len(calls) == 1 and out.get("stale_feed") == 1 and out.get("skipped_breaker") == 1
    cap = dict(con.execute("SELECT * FROM lol_mkt_capture").fetchone())
    assert cap["retrieved_at"] == (now - timedelta(hours=1)).isoformat(timespec="seconds")

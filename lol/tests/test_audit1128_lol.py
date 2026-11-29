"""Audit 2026-11-28 (LoL area) regression tests: the per-player-market record (pm-1), Underdog's verified 36 h reschedule
rule in settlement, and market polls that survive a locked database. TEST FIXTURES only (no network)."""
import json
import sqlite3
import threading
import time

from lol.center import forecast, learning, markets, settle, store
from lol.tests.test_center import UD
from lol.tests.test_consolidation import con  # noqa: F401 - fixture
from lol.tests.test_consolidation import test_saved_forecast_settles_when_the_series_completes as settle_fixture

TWO_SIDED_PP = json.dumps({"higher": {"offered": True}, "lower": {"offered": True}})


def _copy_unit(con, **over):
    """A second book line of the SAME player-market (same series / player / stat / maps), settled like the first."""
    f = dict(con.execute("SELECT * FROM lol_forecasts ORDER BY id LIMIT 1").fetchone())
    cols = [k for k in f if k != "id"]
    g = dict(f, **over)
    con.execute(f"INSERT INTO lol_forecasts ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", [g[k] for k in cols])
    s = dict(con.execute("SELECT * FROM lol_settlements ORDER BY id LIMIT 1").fetchone())
    s["unit_key"] = f"{g['platform']}|{g['market_key']}|{g['line']}"
    scols = [k for k in s if k != "id"]
    con.execute(f"INSERT INTO lol_settlements ({','.join(scols)}) VALUES ({','.join('?' for _ in scols)})", [s[k] for k in scols])
    con.commit()
    return g


def test_record_counts_one_result_per_player_market(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    _copy_unit(con, platform="prizepicks", market_key="pp:1|standard", odds_type="standard", sides=TWO_SIDED_PP)
    _copy_unit(con, platform="prizepicks", market_key="pp:2|goblin", odds_type="goblin", sides=TWO_SIDED_PP, line=4.5)
    d = learning.dashboard(con)
    assert d["offered_side"]["metrics"]["all"]["n"] == 3            # one per book line (unchanged admin cohort)
    pm = d["player_market_record"]
    assert pm["version"] == "pm-1"
    assert pm["metrics"]["all"]["n"] == 1 and pm["settled_by_status"] == {"graded": 1}
    # the main line stands for the player-market, never the goblin added last
    assert not any(k.startswith("line type goblin") for k in pm["metrics"])
    assert any(k.startswith("line type goblin") for k in d["offered_side"]["metrics"])
    assert pm["metrics"]["platform prizepicks"]["n"] == 1                 # the PrizePicks standard line, saved last


def test_record_prefers_a_graded_line_to_a_void_one(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    g = _copy_unit(con, platform="prizepicks", market_key="pp:1|standard", odds_type="standard", sides=TWO_SIDED_PP)
    con.execute("UPDATE lol_settlements SET status = 'void', over_hit = NULL WHERE unit_key = ?", (f"{g['platform']}|{g['market_key']}|{g['line']}",))
    con.commit()
    pm = learning.dashboard(con)["player_market_record"]
    assert pm["settled_by_status"] == {"graded": 1} and pm["metrics"]["all"]["n"] == 1


# ---- Underdog reschedule rule (rules.UNDERDOG['reschedule'], verified): new start more than 36 h after the posted one = void
def test_reschedule_rule_voids_underdog_only_after_36_hours():
    assert settle.reschedule_void("underdog", "2026-11-01T18:00:00Z", "2026-11-03T07:00:00Z")          # 37 h
    assert settle.reschedule_void("underdog", "2026-11-01T18:00:00Z", "2026-11-03T05:00:00Z") is None  # 35 h
    assert settle.reschedule_void("prizepicks", "2026-11-01T18:00:00Z", "2026-11-05T18:00:00Z") is None  # rule in-app only
    assert settle.reschedule_void("underdog", None, "2026-11-05T18:00:00Z") is None                    # unknown: unchanged


def test_settle_all_voids_an_underdog_line_played_days_after_its_posted_start(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    first = con.execute("SELECT first_game_utc FROM c_series WHERE sid = (SELECT sid FROM lol_forecasts LIMIT 1)").fetchone()[0]
    assert first
    # the line was first posted three days before the series was actually played
    early = store.now_iso(settle._ts(first).timestamp() - 3 * 86400)
    eid = con.execute("SELECT MIN(id) FROM market_events WHERE platform = 'underdog'").fetchone()[0]
    con.execute("UPDATE market_events SET data = json_set(data, '$.start_time', ?) WHERE id = ?", (early, eid))
    con.execute("DELETE FROM meta WHERE k = 'settle_pass'")
    con.commit()
    out = forecast.settle_all(con)
    last = con.execute("SELECT status, version, detail FROM lol_settlements ORDER BY version DESC LIMIT 1").fetchone()
    assert out == {"void": 1} and last["status"] == "void" and last["version"] == 2       # appended, v1 kept
    assert "rescheduled" in json.loads(last["detail"])["reasons"][0]
    assert con.execute("SELECT status FROM lol_settlements WHERE version = 1").fetchone()[0] == "graded"


def test_settle_all_on_time_series_is_unchanged(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    con.execute("DELETE FROM meta WHERE k = 'settle_pass'")
    con.commit()
    assert forecast.settle_all(con) == {"graded": 1}
    assert con.execute("SELECT COUNT(*) FROM lol_settlements").fetchone()[0] == 1


# ---- review 2026-11-28: the posted start is the one on the latest Underdog event at or before the forecast, not the first
def _ud_events(con, starts):
    """Rewrite the fixture's Underdog event history: [(hours from the forecast, start hours from the first game), ...]."""
    f = con.execute("SELECT forecast_at, sid FROM lol_forecasts LIMIT 1").fetchone()
    first = settle._ts(con.execute("SELECT first_game_utc FROM c_series WHERE sid = ?", (f["sid"],)).fetchone()[0]).timestamp()
    at = settle._ts(f["forecast_at"]).timestamp()
    e = dict(con.execute("SELECT * FROM market_events WHERE platform = 'underdog' ORDER BY id LIMIT 1").fetchone())
    con.execute("DELETE FROM market_events WHERE platform = 'underdog'")
    cols = [k for k in e if k != "id"]
    for obs_h, start_h in starts:
        st = store.now_iso(first + start_h * 3600)
        g = dict(e, observed_at=store.now_iso(at + obs_h * 3600), start_time=st, data=json.dumps(dict(json.loads(e["data"]), start_time=st)))
        con.execute(f"INSERT INTO market_events ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", [g[k] for k in cols])
    con.execute("DELETE FROM meta WHERE k = 'settle_pass'")
    con.commit()


def test_a_provisional_start_corrected_before_the_forecast_is_not_a_reschedule(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    con.execute("DELETE FROM lol_settlements")
    # first posted 3 days early (a placeholder), corrected to the real start an hour before the forecast was made
    _ud_events(con, [(-2, -72), (-1, 0)])
    assert forecast.settle_all(con) == {"graded": 1}


def test_a_reschedule_after_the_forecast_is_void(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    con.execute("DELETE FROM lol_settlements")
    # the pick was made against a start 3 days before the real one; Underdog moved it after the forecast
    _ud_events(con, [(-2, 0), (-1, -72), (1, 0)])
    assert forecast.settle_all(con) == {"void": 1}
    assert "rescheduled" in json.loads(con.execute("SELECT detail FROM lol_settlements").fetchone()[0])["reasons"][0]


def test_no_underdog_event_before_the_forecast_uses_its_series_start(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    f = con.execute("SELECT * FROM lol_forecasts LIMIT 1").fetchone()
    _ud_events(con, [(1, -72)])                       # only an event after the forecast: ignored
    assert forecast.posted_start(con, f) == f["series_start"]


def test_a_change_of_posted_start_input_runs_a_full_settlement_pass(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    from lol.center import rules
    old_key = store.sha([store.get_meta(con, "built_at"), rules.RULES, forecast._settle_code()])
    store.set_meta(con, "settle_pass", old_key)       # the key a pass on the first-event input recorded
    con.commit()
    assert "unchanged" not in forecast.settle_all(con)


# ---- a market poll is not lost while another connection holds the write lock (the build's long transaction)
def test_market_poll_waits_out_a_locked_database(con, monkeypatch):
    monkeypatch.setattr(markets, "WRITE_RETRY_S", 0.3)
    monkeypatch.setattr(markets, "WRITE_TRIES", 6)
    con.execute("PRAGMA busy_timeout = 100")
    other = sqlite3.connect(str(store.db_path()), timeout=1, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    other.execute("INSERT INTO meta (k, v) VALUES ('build_holds_lock', '1')")
    threading.Timer(1.0, other.commit).start()
    calls = []

    def fetcher(p):
        calls.append(p)
        return 200, json.dumps(UD).encode()

    t0 = time.time()
    out = markets.poll(con, "underdog", fetcher=fetcher)
    other.close()
    assert out["ok"] and len(calls) == 1 and time.time() - t0 < 10
    assert con.execute("SELECT COUNT(*) FROM market_polls WHERE ok = 1").fetchone()[0] == 1


def test_market_poll_other_errors_still_raise(con, monkeypatch):
    def broken(*a, **k):
        raise sqlite3.OperationalError("no such table: market_polls")
    monkeypatch.setattr(markets, "_write", broken)
    try:
        markets.poll(con, "underdog", fetcher=lambda p: (200, json.dumps(UD).encode()))
    except sqlite3.OperationalError as e:
        assert "no such table" in str(e)
    else:
        raise AssertionError("a non-lock error must not be retried away")

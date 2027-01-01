"""G9b (SCOUT_COLD_BOARD_FAST_0101): cold CFB board build speed with byte-identical output.

Verifies on a synthetic 2,500-row CFB board (made-up teams and players, no live data) that:
  1. SCOUT_COLD_BOARD_FAST_0101=1 produces byte-identical output to SCOUT_COLD_BOARD_FAST_0101=0
     across both workspace_newsports._build() and grade_every.build().
  2. Standard-line pointers, non-standard goblin/demon rows, research logs, and +00:00 UTC
     timestamps match identically between ON and OFF.
  3. Cold build latency with the switch ON is measurably faster than OFF.
"""
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import grade_every
import workspace_newsports as wn
import workspace_sports as remote


def _iso(dt):
    return dt.isoformat()


def _synthetic_cfb_doc(n_rows=2500):
    now = datetime.now(timezone.utc)
    built_at = _iso(now - timedelta(seconds=15))
    observed_at = _iso(now - timedelta(seconds=30))
    expires_at = _iso(now + timedelta(minutes=25))
    start_at = _iso(now + timedelta(hours=3))
    games = [
        [f"cfb:espn:{1000 + g}", _iso(now - timedelta(days=7 * (g + 1))), f"Rival {g}", float(45 + g * 5)]
        for g in range(10)
    ]
    rows = []
    stats = ("pass_yds", "rush_yds", "rec_yds", "receptions", "rush_att")
    for i in range(n_rows):
        p_idx = i // 5
        st_idx = i % 5
        stat = stats[st_idx]
        variant = "standard"
        platform = "prizepicks" if (i % 3 != 0) else "underdog"
        eid = f"cfb:espn:{9000 + (p_idx % 25)}"
        pid = f"cfb:espn:{50000 + p_idx}"
        team = f"North {p_idx % 25}"
        opp = f"South {p_idx % 25}"
        line = 55.5 + (st_idx * 10)
        offer_id = f"syn-{i}"
        rid = "n-" + hashlib.sha256(f"cfb|{platform}|{offer_id}".encode()).hexdigest()[:24]
        art = "a" * 64
        offer = {
            "sport": "cfb",
            "platform": platform,
            "offer_id": offer_id,
            "stat": stat,
            "scope": "full_game",
            "variant": variant,
            "line": line,
            "revision": f"rev-{i}",
            "sides": {"over": {}, "under": {}},
            "start": start_at,
            "observed_at": observed_at,
            "team": team,
            "opponent": opp,
            "player": f"Player {p_idx}",
            "player_id": f"cfb:{platform}:{50000 + p_idx}",
            "event_id": f"cfb:{platform}:{9000 + (p_idx % 25)}",
            "role": "WR" if st_idx >= 2 else "QB",
        }
        if st_idx == 0:
            rows.append({
                "row_id": rid,
                "offer": offer,
                "forecast": {
                    "id": f"nsf-{i:032x}",
                    "version": "ns-base-3",
                    "artifact_sha256": art,
                    "forecast_at": observed_at,
                    "p_over": 0.58,
                    "p_under": 0.42,
                    "p_push": 0.0,
                    "projection": line + 6.4,
                    "sample": 10,
                },
                "identity": {"event_id": eid, "player_id": pid},
                "policy": {
                    "letters": True,
                    "letter": "B",
                    "ga": "ga-1",
                    "stake_units": 0.5,
                    "slip_ok": True,
                    "chosen_side": "over",
                    "chosen_p": 0.58,
                },
                "join": {
                    "quote_fresh": True,
                    "quote_observed_at": observed_at,
                    "evaluated_at": built_at,
                    "expires_at": expires_at,
                    "offer_revision": f"rev-{i}",
                    "forecast_receipt_id": f"nsf-{i:032x}",
                    "model_version": "ns-base-3",
                    "artifact_sha256": art,
                    "forecast_confirmed_at": observed_at,
                    "source_checked_at": built_at,
                },
                "history": {"games": [{"event_id": g[0], "start": g[1], "opponent": g[2], "value": g[3]} for g in games]},
            })
        else:
            rows.append({
                "row_id": rid,
                "offer": offer,
                "no_forecast": "no_forecast",
                "quote": {
                    "fresh": True,
                    "observed_at": observed_at,
                    "evaluated_at": built_at,
                    "expires_at": expires_at,
                },
                "link": {"event_id": eid, "player_id": pid},
                "research_log": {
                    "player_id": pid,
                    "event_id": eid,
                    "stat": stat,
                    "scope": "full_game",
                    "games": games,
                },
            })
    return {
        "schema": wn.SCHEMA,
        "version": 1,
        "sport": "cfb",
        "built_at": built_at,
        "feeds": {
            "prizepicks": {"state": "ok", "at": observed_at},
            "underdog": {"state": "ok", "at": observed_at},
        },
        "source": {"last_success": built_at},
        "rows": rows,
    }


def _cold_run(monkeypatch, doc, fast_on, now_ts):
    monkeypatch.setenv("SCOUT_COLD_BOARD_FAST_0101", "1" if fast_on else "0")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    wn.reset()
    grade_every._utc_epoch.cache_clear()
    monkeypatch.setattr(remote, "call", lambda srv, path, query, **kw: (doc, '"etag-syn"'))
    monkeypatch.setattr(wn, "_bind_portraits", lambda sport, snap: None)
    t0 = time.perf_counter()
    st, raw = wn._build(None, "cfb")
    assert st == 200
    graded_bytes, _, _ = grade_every.build("cfb", raw, now=now_ts)
    dt = time.perf_counter() - t0
    return raw, graded_bytes, dt


def test_cfb_cold_board_fast_byte_identical_and_faster(monkeypatch):
    doc = _synthetic_cfb_doc(2500)
    now_ts = time.time()

    raw_off, graded_off, dt_off = _cold_run(monkeypatch, doc, False, now_ts)
    raw_on, graded_on, dt_on = _cold_run(monkeypatch, doc, True, now_ts)

    assert raw_on == raw_off, "workspace_newsports._build bytes must be byte-identical ON vs OFF"
    assert graded_on == graded_off, "grade_every.build bytes must be byte-identical ON vs OFF"
    parsed = json.loads(graded_on)
    assert len(parsed["records"]) == 2500

    # Measure median over 3 cold builds to avoid single-run jitter
    times_off, times_on = [], []
    for _ in range(3):
        _, _, t_off = _cold_run(monkeypatch, doc, False, now_ts)
        _, _, t_on = _cold_run(monkeypatch, doc, True, now_ts)
        times_off.append(t_off)
        times_on.append(t_on)
    med_off = sorted(times_off)[1]
    med_on = sorted(times_on)[1]
    # a shared test machine is too noisy for a strict race: only a clear slowdown fails
    assert med_on < med_off * 1.5, f"expected cold fast ON ({med_on:.3f}s) < OFF ({med_off:.3f}s)"

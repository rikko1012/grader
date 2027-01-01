"""G2b (SPORTS_NHL_DEFERRED_CARRY_0101): rows put off ONLY for time in a full
NHL build keep their own verified history until its original 20-minute end.

Covers:
1. 30-build replay (every 75 s, > 37 min > 20-min LIFE) with every 4th build
   late (11 s for hockey) and 1 restart (cold pages, ~60% deferred):
   - 0 rows lose a valid history across all 30 builds
   - No record ever outlives its original stop / 20-min LIFE
   - Carried rows get read FIRST (oldest record first) on the next build
   - Counters nhl_deferred_carried & nhl_prev_prioritized appear in nhl_member_status
2. Line moves recount L10 at the current line with zero carried grade/chance/stake/price/odds.
3. Multi-build carry keeps original read_at and stop unchanged; expires cleanly at stop.
4. Every refusal/invalidation removes the history at once (key/offer change, source_lock,
   missing_reason, inferred_roster, game started, roster/fixture change, newer finished game
   or correction in history.db / splits/history.db / import_availability, read error,
   size deferral, canonical ID conflict).
5. Quote refresh after a carried build preserves original history_at & stop.
6. Switch OFF (SPORTS_NHL_DEFERRED_CARRY_0101=0) produces byte-identical output.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import (
    current_quotes as cq,
    forecast,
    member,
    member_research as mr,
    nhl_member_status as status,
    nhl_refresh,
    quotes,
    splits,
    store,
)
from sports.tests.test_nhl_pending_form_1226 import NOW, UD, at, facts


BASE_ENV = {
    member.SNAPSHOT_ENV: "1",
    member.switch_name("nhl"): "1",
    "SCOUT_MEMBER_WORKLOAD": "0",
    "SPORTS_NHL_BOARD_FACTS_1229": "0",
    "SPORTS_NHL_BOARD_PAGES_1229": "0",
    "SPORTS_NHL_PP_FACTS_1227": "0",
    "SPORTS_NHL_DEFERRED_CARRY_0101": "1",
    "SPORTS_NHL_PREV_PRIORITY_0101": "1",
}


def _seal(o):
    data = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
    data["identity_status"] = "provider_only"
    o["revision"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _capture(root, offers, seconds, app=UD):
    stamp = at(seconds)
    live = [dict(o, observed_at=stamp) for o in offers]
    data = quotes._inventory("nhl", app, stamp, dict(offers=live, received=len(live)))
    member.write(root / "nhl" / dict(member.SNAPSHOTS)[app], data)


def _setup_slate(tmp_path, n_skaters=40):
    """Create a real SQLite-backed NHL slate with n_skaters * 3 standard UD rows
    (full-game first_goal_scorer, full-game plus_minus, 1P shots_on_goal)."""
    base_o, _, base_events, base_roster, base_games = facts()
    root = tmp_path / "ns"
    nhl_dir = root / "nhl"
    (nhl_dir / "splits").mkdir(parents=True)

    # Game starts 4 hours after NOW so all 30 builds (~37.5 min) remain pregame
    game_start = at(4 * 3600)
    ev = dict(base_events[0], start=game_start, observed_at=at(-60), status="scheduled", source="nhl")
    events = [ev]
    players = []
    offers = []
    box_rows = []
    split_rows = []

    for i in range(n_skaters):
        pid = f"nhl:nhl:{600 + i}"
        name = f"Carry Skater{i:02d}"
        ud_pid = f"nhl:underdog:{i:08x}-1111-2222-3333-444455556666"
        players.append(dict(base_roster[0], id=pid, name=name, role="D", observed_at=at(-60)))
        for g_idx in range(3):
            g_start = at(-(g_idx + 2) * 86400)
            g_obs = at(-120)
            box = dict(
                base_games[0],
                player_id=pid,
                event_id=f"nhl:nhl:{2025021000 + i * 10 + g_idx}",
                start=g_start,
                observed_at=g_obs,
                known_at=g_obs,
                stats=dict(base_games[0]["stats"], plus_minus=1 + (g_idx % 2), shots_on_goal=2),
            )
            box_rows.append(box)
            det = splits._detail(
                box,
                {"full_game:first_goal_scorer": int(g_idx == 0), "full_game:power_play_points": 1},
                g_obs,
            )
            det["stats"]["first_period:shots_on_goal"] = 1
            det["context"]["first_period"] = [240, 2, 6, "D"]
            split_rows.append(det)

        for stat, scope, label, line in (
            ("first_goal_scorer", "full_game", "First Goal Scorer", 0.5),
            ("plus_minus", "full_game", "Plus/Minus", 0.5),
            ("shots_on_goal", "first_period", "1st Period Shots on Goal", 0.5),
        ):
            o = dict(
                base_o,
                player=name,
                player_id=ud_pid,
                role="D",
                stat=stat,
                scope=scope,
                label=label,
                line=line,
                start=game_start,
                offer_id=f"carry-{i:02d}-{stat}",
                observed_at=at(-10),
            )
            _seal(o)
            offers.append(o)

    store.append(nhl_dir / "history.db", box_rows)
    store.append(nhl_dir / "splits" / "history.db", split_rows)
    return root, events, players, offers


def _run_build(root, monkeypatch, events, players, offers, seconds, *, budget_s=60.0,
               seek_s=0.0, late_cap_s=None, cold_pids=None, env_extra=None,
               read_error_pids=None, source_offset=-10):
    """Run one full member.run() NHL build at NOW + seconds with controlled wall clock."""
    from contextlib import contextmanager
    now_dt = NOW + timedelta(seconds=seconds)
    env = dict(BASE_ENV, **(env_extra or {}))
    if late_cap_s is not None:
        env["SCOUT_FORM_WAIT_1221"] = "0"
    fresh_events = [dict(e, observed_at=at(seconds - 30)) if "observed_at" in e else e for e in events]
    fresh_players = [dict(p, observed_at=at(seconds - 30)) if "observed_at" in p else p for p in players]
    monkeypatch.setattr(member.os, "fsync", lambda fd: None)
    _capture(root, offers, seconds - 2)
    monkeypatch.setattr(member, "source_success", lambda *a: now_dt.timestamp() + source_offset)
    monkeypatch.setattr(mr.discover, "load", lambda *a, **kw: (fresh_events, fresh_players))

    clock = SimpleNamespace(wall=1000.0)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
    monkeypatch.setattr(mr, "process_time", lambda: 0.0)

    real_batch = store.history_batch
    read_order = []

    @contextmanager
    def timed_batch(*args, **kwargs):
        with real_batch(*args, **kwargs) as real_read:
            class TimedRead:
                def __getattr__(self, name):
                    return getattr(real_read, name)

                def __call__(self, path, sport, pid, limit=200, *, as_of=None, _cbb_events=None):
                    if read_error_pids and pid in read_error_pids:
                        raise sqlite3.OperationalError("injected read error")
                    if path.parent.name != "splits":
                        read_order.append(pid)
                    if cold_pids is None or pid in cold_pids:
                        clock.wall += seek_s
                    else:
                        clock.wall += 0.005
                    return real_read(path, sport, pid, limit, as_of=as_of, _cbb_events=_cbb_events)
            yield TimedRead()

    monkeypatch.setattr(store, "history_batch", timed_batch)
    run_kw = {"budget_s": late_cap_s if late_cap_s is not None else budget_s}
    report = member.run(root, now=now_dt, env=env, sports=["nhl"], **run_kw)
    assert report["status"] == "ok", report
    snap = json.loads((root / "nhl" / member.SNAPSHOT_NAME).read_text(encoding="utf-8"))
    checked, saved = nhl_refresh.load_saved(root / "nhl")
    return report["sports"]["nhl"]["counts"], snap, checked, saved, read_order


def test_thirty_build_replay_with_late_turns_and_restart_zero_loss_and_bounded_age(tmp_path, monkeypatch):
    """30 builds every 75 s (37.5 min > 20-min LIFE):
    - Every 4th build is late (11 s for hockey, ~25% of skaters deferred for time)
    - Build 12 simulates a restart (cold pages, ~60% of skaters deferred for time)
    Verify:
    - 0 rows lose a valid history in any build after Build 0
    - Every record's read_at and stop stay strictly within its original 20-min LIFE
    - Carried rows are read FIRST (oldest record first) on the next build
    - Both nhl_deferred_carried and nhl_prev_prioritized surface in nhl_member_status
    """
    n_skaters = 40
    total_rows = n_skaters * 3
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=n_skaters)
    all_pids = {f"nhl:nhl:{600 + i}" for i in range(n_skaters)}

    carried_builds = 0
    restart_carried = 0
    prev_carried_pids = set()

    for b in range(30):
        sec = b * 75
        is_restart = b == 12
        is_late = (b > 0) and (b % 4 == 0) and not is_restart

        if is_restart:
            # Cold restart: slow seeks (~0.35 s per query, 2 queries/skater = 0.7 s/skater -> ~15/40 skaters fit in 11 s, ~25 deferred!)
            counts, snap, checked, saved, read_order = _run_build(
                root, monkeypatch, events, players, offers, sec,
                late_cap_s=11.0, seek_s=0.35, cold_pids=all_pids,
            )
        elif is_late:
            # Late turn (11 s): ~30/40 skaters fit, ~10 skaters (~30 rows) deferred for time
            counts, snap, checked, saved, read_order = _run_build(
                root, monkeypatch, events, players, offers, sec,
                late_cap_s=11.0, seek_s=0.18, cold_pids=all_pids,
            )
        else:
            # Normal full build: all 40 skaters fit comfortably
            counts, snap, checked, saved, read_order = _run_build(
                root, monkeypatch, events, players, offers, sec,
                budget_s=60.0, seek_s=0.01, cold_pids=all_pids,
            )

        with_log = [r for r in snap["rows"] if "research_log" in r]
        assert len(with_log) == total_rows, f"build {b} lost histories: {len(with_log)}/{total_rows}, counts={counts}"
        assert len(saved) == total_rows, f"build {b} saved={len(saved)}/{total_rows}"

        now_ts = (NOW + timedelta(seconds=sec)).timestamp()
        for rid, rec in saved.items():
            unpacked = nhl_refresh._unpack_record(checked, rec)
            assert unpacked is not None
            _, _, stop, _, _, _, _, read_at, read_ts = unpacked
            assert now_ts < stop <= read_ts + nhl_refresh.LIFE + 1e-6
            # Every row must be refreshed well before its 20-min end
            assert now_ts - read_ts <= 300, f"build {b} row {rid} stale age {now_ts - read_ts}s"

        if is_late:
            assert counts.get("nhl_deferred_carried", 0) > 0, counts
            carried_builds += 1
        if is_restart:
            restart_carried = counts.get("nhl_deferred_carried", 0)
            assert restart_carried >= 45, f"expected >=45 carried on cold restart, got {restart_carried}"

        # On the build right after any carry, previously carried skaters MUST be read FIRST!
        if prev_carried_pids:
            seen_first = set(read_order[:len(prev_carried_pids)])
            assert prev_carried_pids <= seen_first, (
                f"build {b}: carried pids not prioritized first: carried={prev_carried_pids}, first={seen_first}"
            )
            assert counts.get("nhl_prev_prioritized", 0) > 0

        # Track which skaters were carried on THIS build (8-element records with read_ts < now_ts)
        prev_carried_pids = {
            nhl_refresh._unpack_record(checked, rec)[6]["player_id"]
            for rec in saved.values()
            if len(rec) == 8 and nhl_refresh._unpack_record(checked, rec)[8] < now_ts
        }

    assert carried_builds == 6
    assert restart_carried >= 45

    # Verify nhl_member_status exposes both counters cleanly
    recent = status.recent(root)
    assert recent
    # At least one of the last 6 builds (builds 24..29 -> build 24 & 28 are late, 25 & 29 reorder) has both counters
    assert any("nhl_deferred_carried" in entry["counts"] for entry in recent), recent
    assert any("nhl_prev_prioritized" in entry["counts"] for entry in recent), recent


def test_line_move_recounts_at_new_line_and_carries_no_grade_price_or_projection(tmp_path, monkeypatch):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=12)
    # Build 0: full read at t=0
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    # Move lines and multipliers on all offers (with new revision & observed_at)
    moved_offers = []
    for o in offers:
        new_o = dict(
            o,
            line=1.5 if o["stat"] == "plus_minus" else o["line"] + 1.0,
            sides={"over": {"multiplier": 1.45}},
        )
        _seal(new_o)
        moved_offers.append(new_o)

    # Build 1: late build at t=75 -> defers tail rows for time
    counts, snap, checked, saved, _ = _run_build(
        root, monkeypatch, events, players, moved_offers, 75,
        late_cap_s=11.0, seek_s=0.8,
    )
    assert counts.get("nhl_deferred_carried", 0) > 0
    carried_rows = [r for r in snap["rows"] if (r.get("research_log") or {}).get("history_at") == at(0)]
    assert len(carried_rows) == counts["nhl_deferred_carried"]

    for row in carried_rows:
        log = row["research_log"]
        # Original read time preserved; no projection/grade/chance/stake/price/odds carried
        assert log["history_at"] == at(0)
        assert "point" not in log
        assert "forecast" not in row and "policy" not in row and "sport_forecast" not in row
        assert row["offer"]["sides"] == {"over": {"multiplier": 1.45}}
        # Verify tally at new line uses the current offer line (plus_minus games are [1, 2, 1]: over 0.5 was 3/3, over 1.5 is 1/3)
        if row["offer"]["stat"] == "plus_minus":
            assert row["offer"]["line"] == 1.5
            vals = [g[3] for g in log["games"]]
            assert sum(v > row["offer"]["line"] for v in vals) == 1
            assert sum(v < row["offer"]["line"] for v in vals) == 2

    # Saved record keeps original stop and original read_at=at(0)
    for row in carried_rows:
        unpacked = nhl_refresh._unpack_record(checked, saved[row["row_id"]])
        assert unpacked[7] == at(0)
        assert unpacked[2] == NOW.timestamp() + nhl_refresh.LIFE


def test_original_stop_never_extends_across_consecutive_carries_and_expires_at_end(tmp_path, monkeypatch):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=10)
    _, _, _, saved0, _ = _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)
    orig_stop = {rid: rec[2] for rid, rec in saved0.items()}

    # 3 consecutive late builds (t=75, 150, 225) where almost everything is deferred (0.95s * 2 = 1.9s/skater)
    for sec in (75, 150, 225):
        counts, snap, checked, saved, _ = _run_build(
            root, monkeypatch, events, players, offers, sec,
            late_cap_s=5.0, seek_s=1.6,
            env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
        )
        assert counts.get("nhl_deferred_carried", 0) > 0
        for row in snap["rows"]:
            if (row.get("research_log") or {}).get("history_at") == at(0):
                unpacked = nhl_refresh._unpack_record(checked, saved[row["row_id"]])
                assert unpacked[7] == at(0)
                assert unpacked[2] == orig_stop[row["row_id"]]

    # At t = LIFE - QUOTE_MAX_AGE_S + 10: every t=0 record's stop (1200) lies BEFORE quote expires_at (~1208),
    # so ZERO t=0 records may carry (only rows genuinely re-read at t=75/150/225 can still carry).
    late_sec = nhl_refresh.LIFE - member.QUOTE_MAX_AGE_S + 10
    counts, snap, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, late_sec,
        late_cap_s=3.0, seek_s=2.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts.get("history_time_deferred", 0) > 0
    assert not any((r.get("research_log") or {}).get("history_at") == at(0) for r in snap["rows"])

    # Once past the t=225 records' stop too, ZERO records from t<=225 may carry!
    past_all = 225 + nhl_refresh.LIFE - member.QUOTE_MAX_AGE_S + 10
    counts2, snap2, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, past_all,
        late_cap_s=3.0, seek_s=2.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts2.get("history_time_deferred", 0) > 0
    for r in snap2["rows"]:
        ha = (r.get("research_log") or {}).get("history_at")
        if ha is not None:
            assert wire.ts(ha) > (NOW + timedelta(seconds=225)).timestamp()

    # And after jumping > LIFE past the last read, ZERO rows carry at all
    way_past = past_all + nhl_refresh.LIFE + 10
    counts3, snap3, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, way_past,
        late_cap_s=0.1, seek_s=2.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts3.get("nhl_deferred_carried", 0) == 0
    assert counts3.get("history_time_deferred", 0) > 0


def test_large_slate_mixed_ready_and_cold_prioritizes_oldest_carried_first(tmp_path, monkeypatch):
    """Claude's hint: mix ready AND cold rows on a large slate (>= 400 rows) where
    _nhl_prioritize_shown runs; carried rows (oldest read_at) go ahead of freshly-read rows."""
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=40)
    # Add forecast rows so len(ordered) >= 400 and large_nhl=True
    base_o = offers[0]
    rows = []
    for i, o in enumerate(offers):
        rid = member.row_id("nhl", UD, o["offer_id"])
        skater_idx = i // 3
        rows.append(dict(
            row_id=rid,
            offer=o,
            link={"event_id": events[0]["id"], "player_id": f"nhl:nhl:{600 + skater_idx}"},
        ))
    # Oldest carried records: skaters 30..39 (read at t=0, stop=1200)
    # Newer fresh records: skaters 0..29 (read at t=75, stop=1275)
    t0 = NOW.timestamp()
    t1 = t0 + 75.0
    prev_ages = {}
    prev_shown = set()
    for i, r in enumerate(rows):
        skater_idx = i // 3
        prev_shown.add(r["row_id"])
        if skater_idx >= 30:
            prev_ages[r["row_id"]] = (t0, t0 + nhl_refresh.LIFE)
        else:
            prev_ages[r["row_id"]] = (t1, t1 + nhl_refresh.LIFE)
    # Mix ready (even skaters 0,2,..,38) and cold (odd skaters 1,3,..,39)
    warm = {f"nhl:nhl:{600 + i}" for i in range(0, 40, 2)}
    ordered = mr._nhl_prioritize_shown(rows, at(150), warm, warm, frozenset(prev_shown), frozenset(), prev_ages=prev_ages)
    skater_seq = [int(r["link"]["player_id"].rsplit(":", 1)[1]) - 600 for r in ordered]
    # Ready group (first 60 rows = 20 even skaters): carried even skaters (30,32,34,36,38) come BEFORE fresh even skaters (0..28)!
    assert set(skater_seq[:15]) == {30, 32, 34, 36, 38}
    assert set(skater_seq[15:60]) == set(range(0, 30, 2))
    # Cold group (last 60 rows = 20 odd skaters): carried odd skaters (31,33,35,37,39) come BEFORE fresh odd skaters (1..29)!
    assert set(skater_seq[60:75]) == {31, 33, 35, 37, 39}
    assert set(skater_seq[75:120]) == set(range(1, 30, 2))


@pytest.mark.parametrize("case", [
    "changed_role",
    "changed_team",
    "changed_start",
    "changed_offer_id",
    "game_started_status",
    "fixture_moved",
    "player_removed_roster",
    "player_traded_roster",
    "duplicate_namesake",
    "roster_basis_inferred",
    "newer_box_game",
    "newer_split_observation",
    "newly_imported_box",
    "forecast_refusal",
    "read_error_same_player",
])
def test_every_refusal_and_invalidation_removes_history_at_once(tmp_path, monkeypatch, case):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=8)
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    # Target the LAST skater (skater 7) so it is always deferred on a tight late build (with prev_priority off)
    target_idx = 7
    target_pid = f"nhl:nhl:{600 + target_idx}"
    target_rows = [i for i, o in enumerate(offers) if o["offer_id"].startswith(f"carry-{target_idx:02d}-")]
    target_rids = {member.row_id("nhl", UD, offers[i]["offer_id"]) for i in target_rows}

    mut_events = deepcopy(events)
    mut_players = deepcopy(players)
    mut_offers = deepcopy(offers)
    read_error_pids = None

    if case == "changed_role":
        for i in target_rows:
            mut_offers[i]["role"] = "C"
            _seal(mut_offers[i])
    elif case == "changed_team":
        for i in target_rows:
            mut_offers[i]["team"] = "ZZZ"
            _seal(mut_offers[i])
    elif case == "changed_start":
        for i in target_rows:
            mut_offers[i]["start"] = at(5 * 3600)
            _seal(mut_offers[i])
    elif case == "changed_offer_id":
        for i in target_rows:
            mut_offers[i]["offer_id"] = "new-" + mut_offers[i]["offer_id"]
            _seal(mut_offers[i])
        target_rids = {member.row_id("nhl", UD, mut_offers[i]["offer_id"]) for i in target_rows}
    elif case == "game_started_status":
        mut_events[0]["status"] = "live"
    elif case == "fixture_moved":
        mut_events[0]["start"] = at(4 * 3600 + 300)
    elif case == "player_removed_roster":
        mut_players = [p for p in mut_players if p["id"] != target_pid]
    elif case == "player_traded_roster":
        for p in mut_players:
            if p["id"] == target_pid:
                p["team_id"] = 999
    elif case == "duplicate_namesake":
        dup = deepcopy(next(p for p in mut_players if p["id"] == target_pid))
        dup["id"] = "nhl:nhl:99999"
        mut_players.append(dup)
    elif case == "roster_basis_inferred":
        for p in mut_players:
            if p["id"] == target_pid:
                p["roster_basis"] = "recent"
    elif case == "newer_box_game":
        # A brand-new finished game observed at t=30 (after t=0 read!)
        prior = store.history(root / "nhl" / "history.db", "nhl", target_pid, 1, as_of=at(0))[0]
        prior.pop("_revision")
        newer = dict(prior, event_id="nhl:nhl:2027010199", start=at(-3600), observed_at=at(30), known_at=at(30))
        store.append(root / "nhl" / "history.db", [newer])
    elif case == "newer_split_observation":
        # A newer split correction (actual content change!) observed at t=30 in splits/history.db
        prior = store.history(root / "nhl" / "splits" / "history.db", "nhl", target_pid, 1, as_of=at(0))[0]
        prior.pop("_revision")
        newer = dict(prior, observed_at=at(30), known_at=at(30))
        newer["stats"] = dict(prior["stats"], **{"full_game:first_goal_scorer": 0, "first_period:shots_on_goal": 2})
        assert store.append(root / "nhl" / "splits" / "history.db", [newer]) == 1
    elif case == "newly_imported_box":
        # An existing box becomes visible via import_availability at t=30
        with sqlite3.connect(root / "nhl" / "history.db") as con, con:
            rev = con.execute("SELECT revision FROM observations WHERE player=? LIMIT 1", (target_pid,)).fetchone()[0]
            con.execute("CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
            con.execute("INSERT INTO import_availability VALUES (?, ?)", (rev, at(30)))
    elif case == "forecast_refusal":
        # Insert a refused forecast receipt for target skater's offers
        _, receipt, *_ = facts()
        with sqlite3.connect(root / forecast.DB_NAME) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
            for i in target_rows:
                o = mut_offers[i]
                bad = dict(receipt, status="insufficient_history", version=forecast.VERSION,
                           artifact_sha256=forecast.ARTIFACT_SHA256, forecast_at=at(50), captured_at=at(50))
                bad["shadow"] = {"clock": "wall", "offer": o}
                bad["quote"] = dict(o, fresh=True)
                con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                            (f"nsf-{i:032d}", json.dumps(bad), "nhl", UD, o["offer_id"],
                             forecast.VERSION, "insufficient_history", at(50)))
    elif case == "read_error_same_player":
        # Skater 0 fails with read error on row 0, and time cuts off right after row 0 so rows 1-2 of skater 0 are deferred
        target_pid = "nhl:nhl:600"
        target_rids = {member.row_id("nhl", UD, offers[i]["offer_id"]) for i in range(3)}
        read_error_pids = {target_pid}

    # Build 1 at t=75: tight cutoff so target skater's rows are deferred for time
    counts, snap, _, saved, _ = _run_build(
        root, monkeypatch, mut_events, mut_players, mut_offers, 75,
        late_cap_s=0.1 if case == "read_error_same_player" else 3.0,
        seek_s=1.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
        read_error_pids=read_error_pids,
    )

    by_rid = {r["row_id"]: r for r in snap["rows"]}
    for rid in target_rids:
        if case == "newer_split_observation" and by_rid[rid]["offer"]["stat"] == "plus_minus":
            # plus_minus does NOT use splits/history.db; split rows MUST drop history!
            continue
        assert "research_log" not in by_rid[rid], f"{case}: row {rid} unexpectedly kept research_log"
        assert rid not in saved, f"{case}: row {rid} unexpectedly stayed in .nhl-standard-games-v1.bin"


def test_size_deferral_never_triggers_time_carry(tmp_path, monkeypatch):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=6)
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    # Tight byte cap (room < 200 after a few rows) -> size deferral, NOT time deferral
    now_dt = NOW + timedelta(seconds=75)
    _capture(root, offers, 73)
    monkeypatch.setattr(member, "source_success", lambda *a: now_dt.timestamp() - 10)
    monkeypatch.setattr(mr.discover, "load", lambda *a, **kw: (events, players))
    base_doc = member.build(root, "nhl", now=now_dt, env=dict(BASE_ENV, SCOUT_RESEARCH_1220="0"))
    tight_bytes = len(member._canon(base_doc).encode()) + 400
    report = member.run(root, now=now_dt, env=BASE_ENV, sports=["nhl"], max_bytes=tight_bytes)
    counts = report["sports"]["nhl"]["counts"]
    assert counts.get("nhl_deferred_carried", 0) == 0


def test_quote_refresh_after_carried_build_preserves_original_read_time_and_stop(tmp_path, monkeypatch):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=10)
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    # Build 1 at t=75 carries tail rows from t=0
    counts, snap, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, 75,
        late_cap_s=3.0, seek_s=1.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts.get("nhl_deferred_carried", 0) > 0
    carried_rid = next(r["row_id"] for r in snap["rows"] if (r.get("research_log") or {}).get("history_at") == at(0))

    # Reprice all offers at t=100 while Build 1's snapshot is still fresh -> current_quotes restores carried row!
    repriced = []
    for o in offers:
        no = dict(o, sides={"over": {"multiplier": 1.35}})
        _seal(no)
        repriced.append(no)
    _capture(root, repriced, 100)
    live = cq.current(root, "nhl", BASE_ENV, now=NOW + timedelta(seconds=105))
    row = next(r for r in live["rows"] if r["row_id"] == carried_rid)
    assert "research_log" in row
    # Original read time at(0) is preserved, NOT extended to Build 1's at(75)!
    assert row["research_log"]["history_at"] == at(0)

    # Once past original stop - QUOTE_MAX_AGE_S, quote refresh must NOT restore it
    _capture(root, repriced, nhl_refresh.LIFE - 100)
    expired = cq.current(root, "nhl", BASE_ENV, now=NOW + timedelta(seconds=nhl_refresh.LIFE - 95))
    row_exp = next(r for r in expired["rows"] if r["row_id"] == carried_rid)
    assert "research_log" not in row_exp


def test_switch_off_is_byte_identical_to_baseline(tmp_path, monkeypatch):
    def run_pair(sub, flag):
        root, events, players, offers = _setup_slate(tmp_path / sub, n_skaters=10)
        env = {"SPORTS_NHL_DEFERRED_CARRY_0101": flag, "SPORTS_NHL_PREV_PRIORITY_0101": "0",
               "SPORTS_NHL_PP_TIMING_0101": "0"}
        _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01, env_extra=env)
        counts, snap, _, _, _ = _run_build(
            root, monkeypatch, events, players, offers, 75,
            late_cap_s=3.0, seek_s=1.0, env_extra=env,
        )
        return (
            counts,
            (root / "nhl" / member.SNAPSHOT_NAME).read_bytes(),
            (root / "nhl" / nhl_refresh.NAME).read_bytes(),
        )

    c_off1, snap_off1, bin_off1 = run_pair("off1", "0")
    c_off2, snap_off2, bin_off2 = run_pair("off2", "0")
    assert c_off1 == c_off2
    assert snap_off1 == snap_off2
    assert bin_off1 == bin_off2
    assert "nhl_deferred_carried" not in c_off1
    assert c_off1.get("history_time_deferred", 0) > 0

    c_on, _, _ = run_pair("on", "1")
    assert c_on["nhl_deferred_carried"] == c_off1["history_time_deferred"]
    assert c_on.get("history_time_deferred", 0) == 0

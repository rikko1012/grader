"""G5 (Jan 1 release blocker):
1. SPORTS_MEMBER_BOOT_FIRST_0101: after a restart new-sports-member gets its
   memory and turn first, ahead of heavy jobs, and never waits >20 s on budget.
2. SPORTS_MEMBER_CPU_PRIORITY_0101: heavy background jobs yield OS CPU priority
   (BG_NICE) to member builders / live quote collectors (nice 5) vs ordinary
   operational jobs (nice 10).
3. SPORTS_NHL_BUILD_FIRST_0101: default new-sports-member pass builds NHL before
   CBB/CFB inputs so hockey gets its build share first.
4. SPORTS_NHL_GAP_HISTORY_0101: multi-hop continuity witness keeps verified
   PP full-game price-ladder history across 3-5 collector captures (>3 min
   publication gaps + restarts) while still failing closed on A->B'->C->A,
   tampering, unwitnessed hops, or expiry.
5. SPORTS_NHL_PENDING_CARRY_0101: withheld pending & transient forecasted NHL
   rows (un shots_on_goal, un points/goals/assists full_game, pr shots_on_goal
   full_game) are carried on wall-time cutoffs via O(log N) append-only delta
   marks (facts only, original read_at & stop, zero carried grade/forecast/price,
   refusals still fail closed).
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_full as full
from sports import scheduler as sched
from sports.new_sports import (
    current_quotes as cq,
    forecast,
    member,
    member_research as mr,
    nhl_full,
    nhl_full_witness as witness,
    nhl_member_status as status,
    nhl_refresh,
    quotes,
    store,
)
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import CADENCE, DURATIONS, ENV as BOOT_ENV
from sports.tests.test_nhl_pending_form_1226 import NOW, UD, at, facts
from sports.tests.test_nhl_pp_standard_history_0101 import PP, pp_facts, pp_offer
from sports.tests.test_pp_nhl_period_research_1226 import item as pp_item, offer as pp_ladder_offer, setup as pp_setup


# -----------------------------------------------------------------------------
# 1. SPORTS_MEMBER_BOOT_FIRST_0101: restart budget reserve & first turn <= 20 s
# -----------------------------------------------------------------------------

def _write_member_status(root, *, checked_at, built_at=None, rows=1840):
    p = root / "new_sports" / "nhl" / "member-status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "ns-member-status-1",
        "sport": "nhl",
        "stage": "member_snapshot",
        "status": "written",
        "rows": rows,
        "checked_at": checked_at,
    }
    if built_at is not None:
        doc["built_at"] = built_at
    p.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("boot_first", [False, True])
def test_restart_1344_pattern_reserves_budget_and_member_never_waits_over_20s(tmp_path, monkeypatch, boot_first):
    """Exact 13:44 restart pattern: last build built_at 75 s ago, checked_at 44 s ago.
    Without SPORTS_MEMBER_BOOT_FIRST_0101, heavy jobs fill 1,184/1,200 MB before +23 s
    and crowd out new-sports-member for >60 s on budget.
    With SPORTS_MEMBER_BOOT_FIRST_0101=1, 180 MB stays reserved and new-sports-member
    starts on time with 0 budget deferrals (wait <= 20 s)."""
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    boot_t = sim.T0
    built_iso = datetime.fromtimestamp(boot_t - 75.0, timezone.utc).isoformat()
    _write_member_status(tmp_path, checked_at=boot_t - 44.0, built_at=built_iso)

    clock = [boot_t]
    env = sim.prod_env(dict(
        BOOT_ENV,
        SPORTS_MEMBER_BOOT_FIRST_0101="1" if boot_first else "0",
        SPORTS_MEMBER_FIRST_1213="1",
        SPORTS_MEMBER_BOOT_TIE_1227="1",
    ))
    with sim._Patched(sched, env, 1344, CADENCE):
        s = sched.Scheduler(now=lambda: clock[0], runs_path=tmp_path / "scheduler_runs.json")
        keep = {"new-sports-member", "ui-snapshots-nba", "ingest-nba", "soccer-history",
                "results-public", "new-sports-quotes", "new-sports-underdog"}
        for n, st in sched.JOBS.items():
            st["enabled"] = n in keep
        # Make heavy + large jobs try to fill 1,184 MB (640 + 320 + 216 = 1,176 MB) at boot + 11s
        sched.JOBS["ingest-nba"]["next_start"] = boot_t + 8.0
        sched.JOBS["ui-snapshots-nba"]["next_start"] = boot_t + 11.0
        sched.JOBS["soccer-history"]["next_start"] = boot_t + 12.0
        sched.JOBS["results-public"]["next_start"] = boot_t + 14.0
        sched.JOBS["new-sports-member"]["next_start"] = boot_t + 23.0

        def fake_spawn(spec):
            # Heavy jobs run 140 s (like post-restart builds); member runs 25 s
            if "sports.new_sports.member" in spec["argv"]:
                return sim.FakeChild(clock, 25.0)
            return sim.FakeChild(clock, 140.0)

        monkeypatch.setattr(sched, "spawn", fake_spawn)
        started_at = {}
        first_budget_defers = None
        for _ in range(180):
            s.tick()
            for n in list(s.running):
                started_at.setdefault(n, clock[0] - boot_t)
            if first_budget_defers is None and "new-sports-member" in started_at:
                first_budget_defers = sched.JOBS["new-sports-member"]["deferred_by"]["budget"]
                first_boot_until = s._member_boot_until
            assert s.reserved() <= s.budget
            clock[0] += 1.0

        wait_s = started_at["new-sports-member"] - 23.0
        if boot_first:
            assert wait_s <= 20.0 and wait_s == 0.0, (wait_s, first_budget_defers)
            assert first_budget_defers == 0
            assert first_boot_until == 0.0  # cleared on first start
        else:
            assert wait_s >= 100.0 and first_budget_defers > 50, (wait_s, first_budget_defers)


def test_restart_with_next_carry_and_overdue_member_starts_first_ahead_of_heavies(tmp_path, monkeypatch):
    """Even with SPORTS_SCHED_NEXT_CARRY=1 and heavy jobs due at boot+0, an overdue
    new-sports-member (checked_at >= 60 s ago) starts FIRST at boot+0 ahead of heavies."""
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    boot_t = sim.T0
    _write_member_status(tmp_path, checked_at=boot_t - 95.0,
                         built_at=datetime.fromtimestamp(boot_t - 110.0, timezone.utc).isoformat())
    # Pretend next_carry saved future next_start for member and overdue next_start for heavies
    (tmp_path / sched.NEXT_FILE).write_text(json.dumps({
        "new-sports-member": boot_t + 30.0,
        "ui-snapshots-nba": boot_t - 5.0,
        "ui-snapshots-nfl": boot_t - 5.0,
        "results-public": boot_t - 5.0,
    }), encoding="utf-8")

    clock = [boot_t]
    env = sim.prod_env(dict(
        BOOT_ENV,
        SPORTS_SCHED_NEXT_CARRY="1",
        SPORTS_MEMBER_BOOT_FIRST_0101="1",
        SPORTS_MEMBER_FIRST_1213="1",
    ))
    with sim._Patched(sched, env, 1345, CADENCE):
        s = sched.Scheduler(now=lambda: clock[0], runs_path=tmp_path / "scheduler_runs.json")
        keep = {"new-sports-member", "ui-snapshots-nba", "ui-snapshots-nfl", "results-public",
                "new-sports-quotes", "new-sports-underdog"}
        for n, st in sched.JOBS.items():
            st["enabled"] = n in keep
        order = []

        def fake_spawn(spec):
            mod = spec["argv"][spec["argv"].index("-m") + 1] if "-m" in spec["argv"] else ""
            order.append(mod)
            return sim.FakeChild(clock, 30.0)

        monkeypatch.setattr(sched, "spawn", fake_spawn)
        s.tick()
        assert "new-sports-member" in s.running
        assert order[0] == "sports.new_sports.member", order
        assert sched.JOBS["new-sports-member"]["deferred_by"]["budget"] == 0
        assert s.reserved() <= s.budget


# -----------------------------------------------------------------------------
# 2. SPORTS_MEMBER_CPU_PRIORITY_0101: OS nice priority tiers
# -----------------------------------------------------------------------------

def test_cpu_priority_gives_builders_nice_5_and_heavy_background_bg_nice(monkeypatch):
    env_on = sim.prod_env(dict(BOOT_ENV, SPORTS_MEMBER_CPU_PRIORITY_0101="1"))
    with sim._Patched(sched, env_on, 101, CADENCE):
        jobs = sched.default_jobs()
        for name in ("new-sports-member", "ui-snapshots-nba", "ui-snapshots-nfl",
                     "new-sports-quotes", "new-sports-underdog", "soccer-quotes",
                     "tennis-quotes", "books", "picks-ingest", "slips-ingest",
                     "ingest-nba", "ingest-nfl", "ingest-kalshi", "archive"):
            assert sched.child_nice(jobs[name]) == 5, name
        for name in ("archive-verify", "results-public", "results-ledger",
                     "grades-daily", "model-report", "model-forward", "history",
                     "prebuilt", "sheets", "player-context", "mapping-audit",
                     "new-sports-shadow"):
            assert sched.child_nice(jobs[name]) == sched.BG_NICE == 10, name
        for name in ("settle", "settle-post", "picks-settle", "slips-settle", "new-sports-import", "new-sports-history"):
            assert sched.child_nice(jobs[name]) == 10, name

        monkeypatch.setenv("SPORTS_NICE_HOLD_0101", "0")
        for name in ("ingest-nba", "ingest-nfl", "ingest-kalshi", "archive"):
            assert sched.child_nice(jobs[name]) == 10, name

        # Rollback flag=0 restores nice 10 for every single job
        monkeypatch.setenv("SPORTS_MEMBER_CPU_PRIORITY_0101", "0")
        for name, spec in jobs.items():
            assert sched.child_nice(spec) == 10, name

    # Verify _posix_child_setup stays backwards-compatible with 0 args (kalshi_feed) and 1 arg
    seen = []
    monkeypatch.setattr(sched.os, "nice", lambda n: seen.append(n), raising=False)
    sched._posix_child_setup()
    sched._posix_child_setup(5)
    sched._posix_child_setup(18)
    assert seen == [10, 5, 18]


# -----------------------------------------------------------------------------
# 3. SPORTS_NHL_BUILD_FIRST_0101: hockey builds before CBB/CFB inputs
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("flag,cfb_has_offers,want_first,want_nhl_deadline", [
    ("1", True, "nhl", 26.0),
    ("1", False, "nhl", 42.0),
    ("0", True, "wnba", 42.0),
])
def test_default_member_pass_runs_nhl_before_cbb_and_cfb(tmp_path, monkeypatch, flag, cfb_has_offers,
                                                         want_first, want_nhl_deadline):
    for sp in ("wnba", "cbb", "cfb", "nhl", "cod"):
        (tmp_path / sp).mkdir()
    if cfb_has_offers:
        (tmp_path / "cfb" / "offers.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(member, "time", SimpleNamespace(monotonic=lambda: 0.0, time=lambda: 1.0))
    built_order = []
    deadlines = {}

    def fake_build(root, sport, **kw):
        built_order.append(sport)
        deadlines[sport] = kw["form_deadline"]
        return dict(schema=member.SCHEMA, sport=sport, rows=[], counts={}, built_at=NOW.isoformat(),
                    source={"last_success": None}, feeds={})

    monkeypatch.setattr(member, "build", fake_build)
    monkeypatch.setattr(member, "read_snapshot", lambda *a, **kw: {"built_at": NOW.isoformat(), "rows": []})
    monkeypatch.setattr(member, "_status", lambda *a, **kw: None)

    env = {member.SNAPSHOT_ENV: "1", "SPORTS_NHL_BUILD_FIRST_0101": flag,
           "SCOUT_QUOTE_HISTORY": "0", "SPORTS_CBB_GAME_LOGS_1228": "0", "SPORTS_NHL_PP_TIMING_0101": "0"}
    report = member.run(tmp_path, now=NOW, env=env)
    assert report["status"] == "ok"
    assert built_order[0] == want_first, built_order
    if flag == "1":
        assert built_order.index("nhl") < built_order.index("cbb") < built_order.index("cfb")
    else:
        assert built_order.index("cbb") < built_order.index("cfb") < built_order.index("nhl")
    assert deadlines["nhl"] == want_nhl_deadline


# -----------------------------------------------------------------------------
# 4. SPORTS_NHL_GAP_HISTORY_0101: >3 min gap multi-hop PP full-game continuity
# -----------------------------------------------------------------------------

def _make_pp_feed(nhl_dir, offers, seen_s, *, change=None, drop_oid=None, witnessed=True):
    stamp = at(seen_s)
    std = pp_ladder_offer(scope="full_game", variant="standard", offer_id="8117",
                          label="Shots on Goal", observed_at=stamp)
    cur = [dict(o, observed_at=stamp) for o in offers if o["offer_id"] != drop_oid]
    if change:
        cur[-1].update(change)
    items = [pp_item(o) for o in cur]
    block = dict(sport="nhl", platform=wire.PP, seen=stamp, main={}, other=items)
    parsed = dict(offers=[std], received=1 + 2 * len(items), research_prices=block)
    doc = quotes._inventory("nhl", wire.PP, stamp, parsed, directory=nhl_dir if witnessed else None)
    member.write(nhl_dir / "offers.json", doc)
    return doc


def test_gap_over_3min_with_4_captures_and_restart_keeps_pp_full_game_facts_only(tmp_path, monkeypatch):
    """After a >3 min gap (base expired) with 4 collector captures and a process restart,
    unchanged PP full-game price ladders keep their verified official history (facts only),
    while A->B'->C->A, tampering, expiry (>=300s), and switch=0 all fail closed."""
    nhl_dir = tmp_path / "nhl"
    nhl_dir.mkdir()
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "1")
    monkeypatch.setenv(full.SWITCH, "1")
    monkeypatch.setenv(witness.SWITCH, "1")
    monkeypatch.setenv(witness.GAP_SWITCH, "1")
    monkeypatch.setattr(witness, "MIN_FULL", 1)
    monkeypatch.setattr(witness, "_peak_bytes", lambda: 80 * 1024 * 1024)
    monkeypatch.setattr(cq, "_CACHE", {})
    monkeypatch.setattr(member, "_READ", {})

    pp_setup(nhl_dir, monkeypatch)
    cal, people = mr.discover.load()
    cal[0]["observed_at"] = at(-40)
    people[0]["observed_at"] = at(-30)
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 10)

    o_keep = pp_ladder_offer("goals", scope="full_game", label="Goals", offer_id="8000")
    o_flip = pp_ladder_offer("assists", scope="full_game", label="Assists", offer_id="8001")
    offers = [o_keep, o_flip]

    # Worker builds snapshot at t=0 from capture A (seen=-60)
    _make_pp_feed(nhl_dir, offers, -60)
    doc0 = member.build(tmp_path, "nhl", now=NOW)
    assert nhl_full.PASS in doc0 and set(doc0[nhl_full.PASS][1]) == {"8000", "8001"}
    member.write(nhl_dir / member.SNAPSHOT_NAME, doc0)

    # 4 subsequent captures across >3 min gap: B (+20), C (+80, flips 8001 line!), D (+140, restores 8001!), E (+195)
    _make_pp_feed(nhl_dir, offers, 20)
    _make_pp_feed(nhl_dir, offers, 80, change={"line": 2.5, "revision": "b" * 64})
    _make_pp_feed(nhl_dir, offers, 140)
    latest = _make_pp_feed(nhl_dir, offers, 195)

    # Simulate process restart
    cq._CACHE.clear()
    member._READ.clear()
    env = {member.SNAPSHOT_ENV: "1", "SCOUT_RESEARCH_1220": "1",
           full.SWITCH: "1", witness.SWITCH: "1", witness.GAP_SWITCH: "1"}
    # At t=220 (>180s = base expired, <300s): 8000 survived all 4 captures unchanged -> KEPT;
    # 8001 flipped in capture C and returned in D (A->B'->C->A) -> REJECTED!
    res = cq.current(tmp_path, "nhl", env, now=NOW + timedelta(seconds=220))
    assert res is not None and res["analysis_at"] is None
    blk = res["research_prices"][wire.PP]
    assert full.FIELD in blk
    entries = blk[full.FIELD][2]
    assert "8000" in entries and "8001" not in entries
    # Facts only: no point, forecast, policy, or grade inside entries
    assert "point" not in entries["8000"][2]

    # Expiry at t=300 still hard-stops
    cq._CACHE.clear()
    res_exp = cq.current(tmp_path, "nhl", env, now=NOW + timedelta(seconds=300))
    assert full.FIELD not in res_exp["research_prices"][wire.PP]

    # Switch OFF restores exact 2-update cap (4th capture rejected)
    monkeypatch.setenv(witness.GAP_SWITCH, "0")
    cq._CACHE.clear()
    res_off = cq.current(tmp_path, "nhl", env, now=NOW + timedelta(seconds=220))
    assert full.FIELD not in res_off["research_prices"][wire.PP]

    # Tampered chain bitmap fails fingerprint check
    monkeypatch.setenv(witness.GAP_SWITCH, "1")
    tampered = deepcopy(latest)
    tampered[witness.FIELD][1][3][0][2] = "ff"
    member.write(nhl_dir / "offers.json", tampered)
    cq._CACHE.clear()
    res_bad = cq.current(tmp_path, "nhl", env, now=NOW + timedelta(seconds=220))
    assert full.FIELD not in res_bad["research_prices"][wire.PP]


# -----------------------------------------------------------------------------
# 5. SPORTS_NHL_PENDING_CARRY_0101: carry withheld pending & transient forecasted
#    NHL rows (un SOG/points/goals/assists, pr SOG full_game) on wall-time cutoff
# -----------------------------------------------------------------------------

def _seal_ud(o):
    data = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
    data["identity_status"] = "provider_only"
    o["revision"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def test_wall_cutoff_carries_pending_ud_sog_points_goals_assists_and_pr_sog_facts_only(tmp_path, monkeypatch):
    """Reproduces 14:06Z evidence: during a wall-time cutoff, withheld repriced forecasted
    markets (un shots_on_goal, un points/goals/assists full_game, pr shots_on_goal full_game)
    left unseen in pending_hockey.wait are carried via .nhl-standard-games-v1.bin + O(log N)
    delta marks when SPORTS_NHL_PENDING_CARRY_0101=1 (facts only, original read_at/stop),
    lost when =0, and still fail closed on a newer box observation or a forecast refusal."""
    base_o, base_receipt, base_events, base_roster, base_games = facts()
    root = tmp_path / "ns"
    nhl_dir = root / "nhl"
    nhl_dir.mkdir(parents=True)
    game_start = at(4 * 3600)

    ev = dict(base_events[0], start=game_start, observed_at=at(-60), status="scheduled", source="nhl")
    events = [ev]
    players = []
    ud_offers_t0, pp_offers_t0 = [], []
    ud_offers_t1, pp_offers_t1 = [], []
    receipts = []
    box_rows = []

    # 4 UD forecasted markets + 1 PP forecasted market across 5 distinct skaters
    ud_specs = [
        ("shots_on_goal", "Shots on Goal", 2.5, 3.5),
        ("points", "Points", 0.5, 1.5),
        ("goals", "Anytime Goalscorer", 0.5, 1.5),
        ("assists", "Assists", 0.5, 1.5),
    ]
    for i, (stat, label, line0, line1) in enumerate(ud_specs):
        pid = f"nhl:nhl:{700 + i}"
        name = f"Pending Skater{i}"
        ud_pid = f"nhl:underdog:{i:08x}-aaaa-bbbb-cccc-ddddeeee0000"
        players.append(dict(base_roster[0], id=pid, name=name, role="D", observed_at=at(-60)))
        inputs = []
        for g_idx in range(5):
            g_start = at(-(g_idx + 2) * 86400)
            g_obs = at(-120)
            g_eid = f"nhl:nhl:{2026010000 + i * 10 + g_idx}"
            val = 3 if stat == "shots_on_goal" else 1
            box = dict(base_games[0], player_id=pid, event_id=g_eid, start=g_start,
                       observed_at=g_obs, known_at=g_obs,
                       stats={"shots_on_goal": 3, "points": 1, "goals": 1, "assists": 1, "plus_minus": 1})
            box_rows.append(box)
            inputs.append({"event_id": g_eid, "start": g_start, "scope": "full_game",
                           "known_at": g_obs, "used_for": ["rate"], "value": val})
        o0 = dict(base_o, player=name, player_id=ud_pid, role="D", stat=stat, scope="full_game",
                  label=label, line=line0, start=game_start, offer_id=f"ud-{stat}", observed_at=at(-10))
        _seal_ud(o0)
        o1 = dict(o0, line=line1, observed_at=at(65))
        _seal_ud(o1)
        ud_offers_t0.append(o0)
        ud_offers_t1.append(o1)

        rec = deepcopy(base_receipt)
        rec["shadow"] = {"clock": "wall", "offer": o0}
        rec["quote"] = dict(o0, fresh=True)
        rec["offer_id"] = o0["offer_id"]
        rec["market"] = stat
        rec["period"] = "full_game"
        rec["line"] = line0
        rec["start_at"] = game_start
        rec["player_id"] = pid
        rec["event_id"] = ev["id"]
        rec["forecast_at"] = at(-5)
        rec["captured_at"] = at(-4)
        rec["inputs"] = inputs
        rec["identity"] = dict(
            base_receipt["identity"],
            player_id=pid, event_id=ev["id"], role="D", source_start=game_start, checked_at=at(-5),
            proof=dict(base_receipt["identity"]["proof"],
                       provider_player_id=ud_pid, provider_event_id=o0["event_id"],
                       event_observed_at=at(-60), player_observed_at=at(-60)),
        )
        receipts.append((f"nsf-{i:032d}", UD, o0["offer_id"], rec))

    # Add 1 PrizePicks standard full_game shots_on_goal skater
    pp_pid = "nhl:nhl:799"
    pp_name = "Pending SkaterPP"
    pp_prov_pid = "nhl:prizepicks:999001"
    pp_prov_eid = "nhl:prizepicks:999002"
    players.append(dict(base_roster[0], id=pp_pid, name=pp_name, role="D", observed_at=at(-60)))
    pp_inputs = []
    for g_idx in range(5):
        g_start = at(-(g_idx + 2) * 86400)
        g_obs = at(-120)
        g_eid = f"nhl:nhl:{2026019900 + g_idx}"
        box_rows.append(dict(base_games[0], player_id=pp_pid, event_id=g_eid, start=g_start,
                             observed_at=g_obs, known_at=g_obs,
                             stats={"shots_on_goal": 4, "points": 1, "goals": 0, "assists": 1}))
        pp_inputs.append({"event_id": g_eid, "start": g_start, "scope": "full_game",
                          "known_at": g_obs, "used_for": ["rate"], "value": 4})
    p0 = pp_offer("900799", stat="shots_on_goal", line=2.5, role="D", player=pp_name,
                  player_id=pp_prov_pid, event_id=pp_prov_eid, start=game_start, observed_at=at(-10))
    p1 = pp_offer("900799", stat="shots_on_goal", line=3.5, role="D", player=pp_name,
                  player_id=pp_prov_pid, event_id=pp_prov_eid, start=game_start, observed_at=at(65))
    pp_offers_t0.append(p0)
    pp_offers_t1.append(p1)
    pp_rec = deepcopy(base_receipt)
    pp_rec["platform"] = PP
    pp_rec["shadow"] = {"clock": "wall", "offer": p0}
    pp_rec["quote"] = dict(p0, fresh=True)
    pp_rec["offer_id"] = p0["offer_id"]
    pp_rec["market"] = "shots_on_goal"
    pp_rec["period"] = "full_game"
    pp_rec["line"] = 2.5
    pp_rec["start_at"] = game_start
    pp_rec["player_id"] = pp_pid
    pp_rec["event_id"] = ev["id"]
    pp_rec["forecast_at"] = at(-5)
    pp_rec["captured_at"] = at(-4)
    pp_rec["inputs"] = pp_inputs
    pp_rec["identity"] = dict(
        base_receipt["identity"],
        player_id=pp_pid, event_id=ev["id"], role="D", source_start=game_start, checked_at=at(-5),
        proof=dict(base_receipt["identity"]["proof"],
                   provider_player_id=pp_prov_pid, provider_event_id=pp_prov_eid,
                   event_observed_at=at(-60), player_observed_at=at(-60)),
    )
    receipts.append(("nsf-" + "9" * 32, PP, p0["offer_id"], pp_rec))

    # Add one unrelated unjoined row so member_research.attach runs and hits wall cutoff immediately
    filler = dict(base_o, player=players[0]["name"], player_id="nhl:underdog:00000000-aaaa-bbbb-cccc-ddddeeee0000",
                  role="D", stat="plus_minus", scope="full_game", label="Plus/Minus", line=0.5,
                  start=game_start, offer_id="ud-filler", observed_at=at(-10))
    _seal_ud(filler)
    ud_offers_t0.append(filler)
    ud_offers_t1.append(dict(filler, observed_at=at(65)))

    store.append(nhl_dir / "history.db", box_rows)
    with closing(sqlite3.connect(root / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        for fid, plat, oid, rec in receipts:
            con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                        (fid, json.dumps(rec), "nhl", plat, oid, forecast.VERSION, "ok", rec["forecast_at"]))

    def write_feeds(sec, ud_list, pp_list):
        st = at(sec)
        member.write(nhl_dir / "underdog-offers.json",
                     quotes._inventory("nhl", UD, st, {"offers": [dict(o, observed_at=st) for o in ud_list], "received": len(ud_list)}))
        member.write(nhl_dir / "offers.json",
                     quotes._inventory("nhl", PP, st, {"offers": [dict(o, observed_at=st) for o in pp_list], "received": len(pp_list)}))

    monkeypatch.setattr(member.os, "fsync", lambda fd: None)

    def run_pass(sec, ud_list, pp_list, *, wall_cutoff=False, pending_carry="1"):
        now_dt = NOW + timedelta(seconds=sec)
        write_feeds(sec - 2, ud_list, pp_list)
        fresh_ev = [dict(e, observed_at=at(sec - 30)) for e in events]
        fresh_pl = [dict(p, observed_at=at(sec - 30)) for p in players]
        monkeypatch.setattr(member, "source_success", lambda *a: now_dt.timestamp() - 10)
        monkeypatch.setattr(mr.discover, "load", lambda *a, **kw: (fresh_ev, fresh_pl))
        env = {
            member.SNAPSHOT_ENV: "1", member.switch_name("nhl"): "1",
            "SCOUT_MEMBER_WORKLOAD": "0", "SCOUT_FORM_WAIT_1221": "0",
            "SPORTS_NHL_BOARD_FACTS_1229": "0", "SPORTS_NHL_BOARD_PAGES_1229": "0",
            "SPORTS_NHL_PP_FACTS_1227": "0", "SPORTS_NHL_PENDING_CARRY_0101": pending_carry,
            "SPORTS_NHL_PP_STANDARD_HISTORY_0101": "1",
        }
        from sports.new_sports import nhl_pending as npend
        if wall_cutoff:
            # Immediate wall-time cutoff inside member_research._attach (end = started + 7.0/11.0),
            # while member.build retains its normal outer budget_s so publish_hockey() still runs!
            # Patch BOTH mr.time AND nhl_pending.time so the deadline does not depend on host uptime!
            ticks = iter([1000.0, 1000.0, 1000.0, 1050.0, 1050.0])
            fake_time = SimpleNamespace(monotonic=lambda: next(ticks, 1050.0))
            monkeypatch.setattr(mr, "time", fake_time)
            monkeypatch.setattr(npend, "time", fake_time)
            monkeypatch.setattr(mr, "process_time", lambda: 0.0)
        else:
            fake_time = SimpleNamespace(monotonic=lambda: 1000.0)
            monkeypatch.setattr(mr, "time", fake_time)
            monkeypatch.setattr(npend, "time", fake_time)
            monkeypatch.setattr(mr, "process_time", lambda: 0.0)
        monkeypatch.setenv("SPORTS_NHL_PENDING_CARRY_0101", pending_carry)
        rep = member.run(root, now=now_dt, env=env, sports=["nhl"], budget_s=60.0)
        assert rep["status"] == "ok", rep
        snap = json.loads((nhl_dir / member.SNAPSHOT_NAME).read_text(encoding="utf-8"))
        return rep["sports"]["nhl"]["counts"], snap

    # Build 0 (normal): all 5 forecasted rows joined and saved into .nhl-standard-games-v1.bin + marks
    c0, snap0 = run_pass(0, ud_offers_t0, pp_offers_t0, wall_cutoff=False)
    assert c0["nhl_verified_game_logs"] == 6

    # Build 1 (wall cutoff, pending_carry=0): all 5 repriced markets LOST (0 carried)
    saved_bin = (nhl_dir / nhl_refresh.NAME).read_bytes()
    saved_marks = (nhl_dir / nhl_refresh.MARKS_NAME).read_bytes()
    c_off, snap_off = run_pass(70, ud_offers_t1, pp_offers_t1, wall_cutoff=True, pending_carry="0")
    off_oids = {r["offer"]["offer_id"] for r in snap_off["rows"] if "research_log" in r}
    assert not (off_oids & {"ud-shots_on_goal", "ud-points", "ud-goals", "ud-assists", "900799"})
    assert c_off.get("nhl_pending_carried", 0) == 0

    # Restore Build 0 saved files and re-run Build 1 with pending_carry=1 -> ALL 5 CARRIED!
    (nhl_dir / nhl_refresh.NAME).write_bytes(saved_bin)
    (nhl_dir / nhl_refresh.MARKS_NAME).write_bytes(saved_marks)
    c_on, snap_on = run_pass(70, ud_offers_t1, pp_offers_t1, wall_cutoff=True, pending_carry="1")
    assert c_on.get("nhl_pending_carried") == 5, c_on
    by_oid = {r["offer"]["offer_id"]: r for r in snap_on["rows"]}
    for oid in ("ud-shots_on_goal", "ud-points", "ud-goals", "ud-assists", "900799"):
        row = by_oid[oid]
        assert "research_log" in row and "forecast" not in row and "policy" not in row
        assert row["quote"]["missing_reason"] == "refresh_pending"
        assert row["research_log"]["history_at"] == at(0)
        assert "point" not in row["research_log"]

    # Verify saved file kept all 5 pending carried rows with ORIGINAL read_at=at(0) and stop!
    checked, saved = nhl_refresh.load_saved(nhl_dir)
    for oid, plat in (("ud-shots_on_goal", UD), ("ud-points", UD), ("ud-goals", UD),
                      ("ud-assists", UD), ("900799", PP)):
        rid = member.row_id("nhl", plat, oid)
        unpacked = nhl_refresh._unpack_record(checked, saved[rid])
        assert unpacked is not None
        assert unpacked[7] == at(0)
        assert unpacked[2] == NOW.timestamp() + nhl_refresh.LIFE

    # Negative check: inserting a newer finished game for ud-shots_on_goal invalidates ONLY that skater!
    newer = dict(box_rows[0], event_id="nhl:nhl:2027010188", start=at(-3600), observed_at=at(30), known_at=at(30))
    store.append(nhl_dir / "history.db", [newer])
    c_new, snap_new = run_pass(140, ud_offers_t1, pp_offers_t1, wall_cutoff=True, pending_carry="1")
    assert c_new.get("nhl_pending_carried") == 4, c_new
    new_oids = {r["offer"]["offer_id"] for r in snap_new["rows"] if "research_log" in r}
    assert "ud-shots_on_goal" not in new_oids
    assert {"ud-points", "ud-goals", "ud-assists", "900799"} <= new_oids


def test_ontime_build_unchanged_line_payout_forward_role_and_stale_forecast_keep_last10(tmp_path, monkeypatch):
    """Reproduces 14:33Z Hockey evidence 3: builds are ON TIME, lines are UNCHANGED, yet
    un points/assists/goals/shots full_game previously lost last 10 for a minute across:
    (a) payout-only move (sides changed) for a lone skater with no sibling read (nhl_pending_box_unseen),
    (b) payout-only move on a forward whose UD role (LW/RW) differs from NHL API role (C) on points/assists/SOG,
    (c) forecast_stale (line AND payout 100% unchanged, forecast > FORECAST_MAX_AGE_S) with no sibling read.
    SPORTS_NHL_PENDING_CARRY_0101=1 keeps verified last 10 (facts only, original history_at) on all three."""
    base_o, base_receipt, base_events, base_roster, base_games = facts()
    root = tmp_path / "ns"
    nhl_dir = root / "nhl"
    nhl_dir.mkdir(parents=True)
    game_start = at(8 * 3600)

    ev = dict(base_events[0], start=game_start, observed_at=at(-60), status="scheduled", source="nhl")
    events = [ev]
    players, ud_t0, ud_t1, receipts, box_rows = [], [], [], [], []

    # 3 unchanged-line UD cases (all lone skaters with no unjoined sibling box read):
    # 0: payout-only move on shots_on_goal (exact role D==D) -> nhl_pending_box_unseen on on-time build
    # 1: payout-only move on points (forward role LW vs NHL C) -> previously rejected by nhl_pending._stage!
    # 2: forecast_stale on assists (BOTH line AND payout unchanged, forecast aged >3h, forward role RW vs NHL C)
    specs = [
        ("shots_on_goal", "Shots on Goal", 2.5, "D", "D", "payout"),
        ("points", "Points", 0.5, "LW", "C", "payout"),
        ("assists", "Assists", 0.5, "RW", "C", "stale"),
    ]
    for i, (stat, label, line_val, ud_role, nhl_role, mode) in enumerate(specs):
        pid = f"nhl:nhl:{810 + i}"
        name = f"OnTime Skater{i}"
        ud_pid = f"nhl:underdog:{i + 10:08x}-aaaa-bbbb-cccc-ddddeeee0000"
        players.append(dict(base_roster[0], id=pid, name=name, role=nhl_role, observed_at=at(-60)))
        inputs = []
        for g_idx in range(4):
            g_start = at(-(g_idx + 2) * 86400)
            g_obs = at(-member.FORECAST_MAX_AGE_S - 120)
            g_eid = f"nhl:nhl:{2026020000 + i * 10 + g_idx}"
            box_rows.append(dict(base_games[0], player_id=pid, event_id=g_eid, start=g_start,
                                 observed_at=g_obs, known_at=g_obs,
                                 stats={"shots_on_goal": 3, "points": 1, "goals": 1, "assists": 1}))
            inputs.append({"event_id": g_eid, "start": g_start, "scope": "full_game",
                           "known_at": g_obs, "used_for": ["rate"], "value": 3 if stat == "shots_on_goal" else 1})
        f_age_s = member.FORECAST_MAX_AGE_S - 30 if mode == "stale" else 10
        f_at = at(-f_age_s)
        c_at = at(-f_age_s + 1)
        o0 = dict(base_o, player=name, player_id=ud_pid, role=ud_role, stat=stat, scope="full_game",
                  label=label, line=line_val, start=game_start, offer_id=f"ud-ontime-{stat}",
                  observed_at=at(-10), identity_status="provider_only")
        o0["sides"] = deepcopy(base_o["sides"])
        _seal_ud(o0)
        if mode == "payout":
            o1 = deepcopy(o0)
            o1["sides"]["over"]["multiplier"] = round(o1["sides"]["over"]["multiplier"] + 0.04, 2)
            o1["observed_at"] = at(65)
            _seal_ud(o1)
            assert o1["line"] == o0["line"] and o1["revision"] != o0["revision"]
        else:
            o1 = dict(o0, observed_at=at(65))
            assert o1["line"] == o0["line"] and o1["sides"] == o0["sides"] and o1["revision"] == o0["revision"]
        ud_t0.append(o0)
        ud_t1.append(o1)

        o0_seen = at(-f_age_s - 5)
        o0_at_forecast = dict(o0, observed_at=o0_seen)
        quote_obj, q_hash, q_known = forecast.quote_of(o0_at_forecast, f_at)
        assert quote_obj["fresh"] is True
        rec = deepcopy(base_receipt)
        rec["shadow"] = {"clock": "wall", "offer": {k: o0_at_forecast[k] for k in o0_at_forecast if k != "role"}}
        rec["quote"] = quote_obj
        rec["quote_hash"] = q_hash
        rec["quote_known_at"] = q_known
        rec["offer_id"] = o0["offer_id"]
        rec["market"] = stat
        rec["period"] = "full_game"
        rec["line"] = line_val
        rec["start_at"] = game_start
        rec["player_id"] = pid
        rec["event_id"] = ev["id"]
        rec["forecast_at"] = f_at
        rec["captured_at"] = c_at
        rec["inputs"] = inputs
        rec["identity"] = dict(
            base_receipt["identity"],
            player_id=pid, event_id=ev["id"], role=nhl_role, source_start=game_start, checked_at=f_at,
            proof=dict(base_receipt["identity"]["proof"],
                       provider_player_id=ud_pid, provider_event_id=o0["event_id"],
                       event_observed_at=at(-f_age_s - 60), player_observed_at=at(-f_age_s - 60)),
        )
        receipts.append((f"nsf-ot-{i:028d}", UD, o0["offer_id"], rec))

    store.append(nhl_dir / "history.db", box_rows)
    with closing(sqlite3.connect(root / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        for fid, plat, oid, rec in receipts:
            con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                        (fid, json.dumps(rec), "nhl", plat, oid, forecast.VERSION, "ok", rec["forecast_at"]))

    monkeypatch.setattr(member.os, "fsync", lambda fd: None)

    def run_ontime(sec, ud_list, *, pending_carry="1"):
        now_dt = NOW + timedelta(seconds=sec)
        st = at(sec - 2)
        member.write(nhl_dir / "underdog-offers.json",
                     quotes._inventory("nhl", UD, st, {"offers": [dict(o, observed_at=st) for o in ud_list], "received": len(ud_list)}))
        fresh_ev = [dict(e, observed_at=at(sec - 30)) for e in events]
        fresh_pl = [dict(p, observed_at=at(sec - 30)) for p in players]
        monkeypatch.setattr(member, "source_success", lambda *a: now_dt.timestamp() - 10)
        monkeypatch.setattr(mr.discover, "load", lambda *a, **kw: (fresh_ev, fresh_pl))
        monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: 1000.0))
        monkeypatch.setattr(mr, "process_time", lambda: 0.0)
        monkeypatch.setenv("SPORTS_NHL_PENDING_CARRY_0101", pending_carry)
        env = {
            member.SNAPSHOT_ENV: "1", member.switch_name("nhl"): "1",
            "SCOUT_MEMBER_WORKLOAD": "0", "SCOUT_FORM_WAIT_1221": "0",
            "SPORTS_NHL_BOARD_FACTS_1229": "0", "SPORTS_NHL_BOARD_PAGES_1229": "0",
            "SPORTS_NHL_PP_FACTS_1227": "0", "SPORTS_NHL_PENDING_CARRY_0101": pending_carry,
            "SPORTS_NHL_RESTART_0101": "1",
        }
        rep = member.run(root, now=now_dt, env=env, sports=["nhl"], budget_s=60.0)
        assert rep["status"] == "ok", rep
        snap = json.loads((nhl_dir / member.SNAPSHOT_NAME).read_text(encoding="utf-8"))
        return rep["sports"]["nhl"]["counts"], snap

    # Build 0: all 3 joined (forecast_age <= FORECAST_MAX_AGE_S) and saved into .nhl-standard-games-v1.bin
    c0, _ = run_ontime(0, ud_t0, pending_carry="1")
    assert c0["nhl_verified_game_logs"] == 3, c0
    saved_bin = (nhl_dir / nhl_refresh.NAME).read_bytes()
    saved_marks = (nhl_dir / nhl_refresh.MARKS_NAME).read_bytes()

    # Build 1 at +70s (ON TIME, no wall cutoff!):
    # - shots_on_goal: payout moved -> withheld (nhl_pending_box_unseen)
    # - points: payout moved + LW vs C -> previously rejected in _stage
    # - assists: line & payout unchanged, forecast aged past FORECAST_MAX_AGE_S -> withheld (stage_stale, no box)
    c_off, snap_off = run_ontime(70, ud_t1, pending_carry="0")
    off_with_log = {r["offer"]["offer_id"] for r in snap_off["rows"] if "research_log" in r}
    assert not off_with_log, f"expected 0 with pending_carry=0, got {off_with_log}"

    (nhl_dir / nhl_refresh.NAME).write_bytes(saved_bin)
    (nhl_dir / nhl_refresh.MARKS_NAME).write_bytes(saved_marks)
    c_on, snap_on = run_ontime(70, ud_t1, pending_carry="1")
    assert c_on.get("nhl_pending_carried") == 3, c_on
    by_oid = {r["offer"]["offer_id"]: r for r in snap_on["rows"]}
    for oid in ("ud-ontime-shots_on_goal", "ud-ontime-points", "ud-ontime-assists"):
        row = by_oid[oid]
        assert "research_log" in row and "forecast" not in row and "policy" not in row
        assert row["quote"]["missing_reason"] == "refresh_pending"
        assert row["research_log"]["history_at"] == at(0)
        assert "point" not in row["research_log"]

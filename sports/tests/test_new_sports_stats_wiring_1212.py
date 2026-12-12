"""ns-stats-1 wiring (SCOUT_NEWSPORTS_STATS_ESTIMATES, default OFF): shadow forecasts the new stats and the member board shows
them as "Model estimate" only when the switch is on; off, shadow receipts, report and the board are exactly as before."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import new_sports_policy as nsp
from sports.new_sports import automatic, forecast as fc, forecast_stats as fs, member, shadow, stats_switches as sw, store

SPORT = "nhl"
ON = {shadow.ENV_FLAG: "1"}
STATS_ON = {**ON, sw.SHADOW: "1"}                   # capture only (forward evidence)
DISPLAY = {sw.SHADOW: "1", sw.DISPLAY: "1"}          # member display needs both


def iso(d):
    return d.isoformat()


@pytest.fixture
def now():
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    yield datetime.now(timezone.utc).replace(microsecond=0)
    nsp._cache.update(key=None, doc=None, t=0.0)


def skater(pid, i, now, pm=None, pim=None):
    start = now - timedelta(days=2 * i + 1)
    pm = (i % 5) - 2 if pm is None else pm
    pim = (2.0 if i % 4 == 0 else 0.0) if pim is None else pim
    return {"sport": SPORT, "source": "espn", "event_id": f"{SPORT}:espn:h{i}:{pid}", "player_id": f"{SPORT}:espn:{pid}",
            "name": pid, "team": "AAA", "opponent": "BBB", "start": iso(start), "observed_at": iso(start + timedelta(hours=4)),
            "known_at": iso(start + timedelta(hours=4)), "scope": "full_game",
            "stats": {"plus_minus": pm, "penalty_minutes": pim, "minutes": 17.5, "shots_on_goal": 2.0 + i % 3, "goals": 0.0},
            "context": {"position": "C", "role": "skater", "completed": True}}


def offer(now, oid, stat, line):
    return {"sport": SPORT, "platform": "prizepicks", "offer_id": oid, "event_id": f"{SPORT}:prizepicks:g1",
            "player_id": f"{SPORT}:prizepicks:p1", "player": "Pat One", "role": "C", "team": "AAA", "team_name": "Aces",
            "teams": ["AAA", "BBB"], "opponent": "BBB", "stat": stat, "label": stat, "scope": "full_game", "line": line,
            "variant": "standard", "start": iso(now + timedelta(hours=20)),
            "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}},
            "observed_at": iso(now - timedelta(seconds=30)), "revision": f"rev-{oid}-{line}", "source_updated_at": None}


def build(root, now):
    d = root / SPORT
    (d / "calendar").mkdir(parents=True, exist_ok=True)
    (d / "rosters").mkdir(parents=True, exist_ok=True)
    seen = iso(now - timedelta(minutes=5))
    start = now + timedelta(hours=20)
    offers = [offer(now, "pm", "plus_minus", 0.5), offer(now, "pim", "penalty_minutes", 0.5),
              offer(now, "sog", "shots_on_goal", 2.5)]
    (d / "offers.json").write_text(json.dumps({"sport": SPORT, "built_at": iso(now - timedelta(seconds=40)), "offers": offers}))
    event = {"id": f"{SPORT}:espn:E1", "sport": SPORT, "source": "espn", "status": "scheduled", "start": iso(start),
             "observed_at": seen, "teams": [{"id": "T1", "aliases": ["AAA", "Aces"]}, {"id": "T2", "aliases": ["BBB"]}]}
    (d / "calendar" / f"{start.date().isoformat()}.json").write_text(json.dumps({"observed_at": seen, "events": [event]}))
    (d / "rosters" / "T1.json").write_text(json.dumps({"observed_at": seen, "players": [
        {"id": f"{SPORT}:espn:p1", "sport": SPORT, "team_id": "T1", "name": "Pat One", "aliases": [], "observed_at": seen}]}))
    store.append(d / "history.db", [skater(f"q{j}", i, now, pm=(i + j) % 5 - 2) for j in range(12) for i in range(6)]
                 + [skater("p1", i, now) for i in range(10)])
    con = automatic.connect(root)                      # the history worker's last successful pass: 2 minutes ago
    with con:
        t = (now - timedelta(minutes=2)).timestamp()
        con.execute("INSERT INTO jobs(sport, kind, day, due, attempts, last_success) VALUES(?, 'recent', ?, ?, 0, ?)",
                    (SPORT, now.date().isoformat(), t + 900, t))
    con.close()


def receipts(root):
    p = root / fc.DB_NAME
    if not p.exists():
        return []
    with sqlite3.connect(p) as con:
        return [json.loads(x) for (x,) in con.execute("SELECT payload FROM forecasts ORDER BY rowid")]


def strip(report):
    return {k: v for k, v in report.items() if k not in ("elapsed_s", "rss_peak_mb", "rss_mb_max", "store_mb",
                                                        "store_live_mb", "now")}


def by_stat(rs):
    return {r["market"]: r for r in rs}


def test_switch_off_is_exactly_the_ns_base_3_path(tmp_path, now):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        build(root, now)
    ra = shadow.run(a, env=ON, now=iso(now))
    rb = shadow.run(b, env={**ON, sw.SHADOW: "0", sw.DISPLAY: "1"}, now=iso(now))   # display alone captures nothing
    assert strip(ra) == strip(rb) and "stats_forecast" not in ra
    got_a, got_b = receipts(a), receipts(b)
    assert [(r["version"], r["market"], r["status"]) for r in got_a] == [(r["version"], r["market"], r["status"])
                                                                         for r in got_b]
    assert {r["version"] for r in got_a} == {fc.VERSION}
    s = by_stat(got_a)
    assert s["plus_minus"]["status"] == s["penalty_minutes"]["status"] == "distribution_unsupported"
    assert s["shots_on_goal"]["status"] == "ok"
    for x, y in zip(got_a, got_b):
        assert {k: v for k, v in x.items() if k != "captured_at"} == {k: v for k, v in y.items() if k != "captured_at"}


def test_switch_on_forecasts_the_new_stats_and_leaves_the_rest_on_ns_base_3(tmp_path, now):
    build(tmp_path, now)
    rep = shadow.run(tmp_path, env=STATS_ON, now=iso(now))
    assert rep["stats_forecast"] == {"version": fs.VERSION, "artifact_sha256": fs.ARTIFACT_SHA256}
    s = by_stat(receipts(tmp_path))
    for stat in ("plus_minus", "penalty_minutes"):
        assert (s[stat]["version"], s[stat]["artifact_sha256"], s[stat]["status"]) == (fs.VERSION, fs.ARTIFACT_SHA256, "ok")
        assert abs(sum(s[stat]["outcome_probs"].values()) - 1) < 1e-12 and s[stat]["member_visible"] is False
    assert (s["shots_on_goal"]["version"], s["shots_on_goal"]["status"]) == (fc.VERSION, "ok")
    assert s["shots_on_goal"]["artifact_sha256"] == fc.ARTIFACT_SHA256


def test_switch_flip_reaches_lines_ns_base_3_refused_within_the_hour(tmp_path, now):
    build(tmp_path, now)
    shadow.run(tmp_path, env=ON, now=iso(now))                          # ns-base-3 refuses both new stats
    rep = shadow.run(tmp_path, env=STATS_ON, now=iso(now + timedelta(minutes=5)))
    assert rep["capture"].get("inserted:ok") == 2 and rep["capture"].get("recent_capture") == 1, rep["capture"]
    # its own refusal is recorded under its version: an hour's throttle applies to it as to any attempt
    with sqlite3.connect(tmp_path / shadow.LEDGER) as con:
        st = dict(con.execute("SELECT offer_key, status FROM capture_outcomes"))
    assert st[f"{SPORT}|prizepicks|pm|0.5"] == "ok"


def test_member_board_shows_model_estimate_only_with_the_switch(tmp_path, now):
    build(tmp_path, now)
    shadow.run(tmp_path, env=STATS_ON)                                   # wall clock: member joins wall-clock receipts
    base_env = {member.SNAPSHOT_ENV: "1", member.switch_name(SPORT): "1"}
    off = member.build(tmp_path, SPORT, now=datetime.now(timezone.utc), env=base_env)
    rows = {r["offer"]["offer_id"]: r for r in off["rows"]}
    assert "forecast" in rows["sog"] and rows["sog"]["forecast"]["version"] == fc.VERSION
    for oid in ("pm", "pim"):
        assert "forecast" not in rows[oid] and rows[oid]["no_forecast"] == "stat_not_graded"
    assert off["counts"].get("other_model") == 2 and off["model"]["version"] == fc.VERSION
    # shadow switch alone: receipts exist, the board is exactly as with everything off
    shadow_only = member.build(tmp_path, SPORT, now=datetime.now(timezone.utc), env={**base_env, sw.SHADOW: "1"})
    assert [r.get("no_forecast") for r in shadow_only["rows"]] == [r.get("no_forecast") for r in off["rows"]]
    assert {k: v for k, v in shadow_only["counts"].items()} == off["counts"]
    on = member.build(tmp_path, SPORT, now=datetime.now(timezone.utc), env={**base_env, **DISPLAY})
    rows = {r["offer"]["offer_id"]: r for r in on["rows"]}
    for oid in ("pm", "pim"):
        f, pol = rows[oid]["forecast"], rows[oid]["policy"]
        assert (f["version"], f["artifact_sha256"]) == (fs.VERSION, fs.ARTIFACT_SHA256)
        assert (pol["letters"], pol["letter"], pol["stake_units"], pol["slip_ok"], pol["label"]) == \
            (False, None, 0.0, False, "Model estimate")
        assert rows[oid]["history"]["games"] and pol["chances"]
    assert rows["sog"]["forecast"]["version"] == fc.VERSION
    assert member.coverage(SPORT, "plus_minus", "full_game", DISPLAY) == "no_forecast"
    assert member.coverage(SPORT, "plus_minus", "full_game", {}) == "stat_not_graded"
    assert member.coverage(SPORT, "plus_minus", "full_game", {sw.SHADOW: "1"}) == "stat_not_graded"
    assert member.coverage(SPORT, "plus_minus", "full_game", {sw.DISPLAY: "1"}) == "stat_not_graded"
    assert member.coverage("cfb", "rec", "full_game", DISPLAY) == "stat_not_graded"      # excluded stays not graded      # excluded stays not graded


def test_served_path_board_validate_and_workspace_show_model_estimate_only(tmp_path, now):
    """Switch on, through the routes members use: the persisted board, slip validation and the main site's row reader. Even a
    passing NS-REL-3 artifact for exactly this cohort letters ns-base-3 only."""
    import time
    import workspace_newsports as wn
    from gradecore import new_sports_protocol as proto
    build(tmp_path, now)
    shadow.run(tmp_path, env=STATS_ON)
    c = {"sport": SPORT, "platform": "prizepicks", "variant": "standard", "stat": "plus_minus", "scope": "full_game",
         "model_version": fc.VERSION, "model_artifact_sha256": fc.ARTIFACT_SHA256}
    bins = [[0.57, 0.62], [0.62, 0.67], [0.67, 0.72], [0.72, 1.0]]
    doc = {"schema": "ns-release-eval-1", "protocol": proto.PROTOCOL, "protocol_sha256": proto.PROTOCOL_SHA256,
           "now_source": "wall_clock", "kind": "look", "verdict": proto.ELIGIBLE, "cohort": c,
           "counts": {"settled_offers": 320, "events": 64},
           "metrics": {"brier_delta": {"mean": -0.01, "ci95": [-0.02, -0.001]},
                       "calibration": {"pooled": {"n": 140, "gap": -0.02, "ci95": [-0.09, 0.05]},
                                       "bins": [{"low": lo, "high": hi, "n": n, "gap": 0.0, "ci95": [-0.1, 0.1]}
                                                for (lo, hi), n in zip(bins, (60, 40, 25, 15))]},
                       "sides": {"over": {"n": 160}, "under": {"n": 160}}},
           "thresholds": [{"id": i, "pass": True} for i in proto.THRESHOLD_IDS]}
    doc["digest"] = proto.body_digest(doc)
    art = tmp_path / "art.json"
    art.write_text(json.dumps(doc), encoding="utf-8")
    env = {member.SNAPSHOT_ENV: "1", member.switch_name(SPORT): "1", **DISPLAY, nsp.ARTIFACT_ENV: str(art)}
    snap = member.build(tmp_path, SPORT, now=datetime.now(timezone.utc), env=env)
    member.write(tmp_path / SPORT / member.SNAPSHOT_NAME, snap)
    st, body = member.board(tmp_path, SPORT, env=env)
    rows = {r["offer"]["offer_id"]: r for r in json.loads(body)["rows"]}
    assert st == 200 and rows["pm"]["forecast"]["id"].startswith("nss-")
    pol = rows["pm"]["policy"]
    assert (pol["letters"], pol["letter"], pol["stake_units"], pol["slip_ok"], pol["label"]) == \
        (False, None, 0.0, False, "Model estimate")
    o = rows["pm"]["offer"]
    st, v = member.validate(tmp_path, SPORT, {"id": rows["pm"]["row_id"], "side": "over", "rev": o["revision"],
                                              "line": o["line"]}, env=env)
    assert st == 200 and v["ok"] is False and "withheld" in v["problems"] and v["current"]["letter"] is None
    # the main site's reader keeps the row and shows it as a Model estimate with the model's chances, never a grade
    assert wn._row_problem(rows["pm"], SPORT, time.time()) is None
    rec = wn._record(rows["pm"], SPORT)
    assert rec["scout"]["grade"] is None and rec["scout"]["units"] is None and rec["slip_ok"] is False
    assert rec["scout"]["validation"]["label"] == "Model estimate" and rec["scout"]["p_over"] is not None
    assert rec["scout"]["model_version"] == fs.VERSION
    # settlement lookups accept the receipt id (ns-stats-1 receipts settle through the same route)
    fid = rows["pm"]["forecast"]["id"]
    assert member.settle_route(tmp_path, SPORT, {"ids": fid}, env)[0] == 200
    for no in ({}, {sw.SHADOW: "1"}, {sw.DISPLAY: "1"}):            # no display: never answered to a member
        assert member.settle_route(tmp_path, SPORT, {"ids": fid}, no) == (400, {"error": "bad ids"})


def test_switch_names_and_receipts_carry_the_real_offered_line(tmp_path, now):
    assert sw.DISPLAY == fs.SWITCH
    assert not sw.display_on({sw.DISPLAY: "1"}) and sw.display_on(DISPLAY) and sw.shadow_on({sw.SHADOW: "1"})
    assert not sw.shadow_on({}) and not sw.shadow_on({sw.SHADOW: "true"})
    build(tmp_path, now)
    shadow.run(tmp_path, env=STATS_ON, now=iso(now))
    for r in receipts(tmp_path):
        if r["version"] != fs.VERSION:
            continue
        o = r["shadow"]["offer"]
        # the forecast is made AT the offered line: the quote (line, sides with payouts, revision, variant) is in the receipt
        assert r["line"] == r["quote"]["line"] == o["line"] and r["quote"]["sides"] == o["sides"]
        assert r["quote"]["revision"] == o["revision"] and r["quote"]["variant"] == "standard"

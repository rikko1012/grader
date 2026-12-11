"""ns-member-1 (sports/new_sports/member.py + sports/api_newsports.py): the persisted member snapshot of the hidden new sports,
built in the background from the shadow forecast receipts and the current offers, and the read-only member routes over it.
Default OFF everywhere; these tests turn switches on in the test env only."""
import hashlib
import importlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import new_sports_policy as nsp
from gradecore import new_sports_protocol as proto
from sports import scheduler, web
from sports.new_sports import forecast as fc, member, receipt_archive, settle, shadow

NOW = datetime.now(timezone.utc).replace(microsecond=0)
START = NOW + timedelta(hours=20)
SNAP = {member.SNAPSHOT_ENV: "1"}


def iso(d):
    return d.isoformat()


def on(*sports, art=None):
    env = dict(SNAP, **{member.switch_name(s): "1" for s in sports})
    if art:
        env[nsp.ARTIFACT_ENV] = str(art)
    return env


member_write = member.write


def clock():
    """NOW / START per test (not per import): the job, board and validate read the wall clock, so test data must be fresh when the
    test runs, however long the suite has run before it."""
    global NOW, START
    NOW = datetime.now(timezone.utc).replace(microsecond=0)
    START = NOW + timedelta(hours=20)


@pytest.fixture(autouse=True)
def fresh():
    clock()
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    yield
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()


def offer(sport="wnba", oid="o1", line=14.5, stat="points", scope="full_game", platform="prizepicks",
          sides=("over", "under"), start=None, seen=None, **kw):
    pv = "pp" if platform == "prizepicks" else "ud"
    o = {"sport": sport, "platform": platform, "offer_id": oid, "event_id": f"{sport}:{platform}:g-{oid}",
         "player_id": f"{sport}:{platform}:p-{oid}", "player": f"Player {oid}", "role": "G", "team": "AAA", "team_name": "Aces",
         "teams": ["AAA", "BBB"], "opponent": "BBB", "match": "AAA @ BBB", "stat": stat, "label": stat.title(), "scope": scope,
         "line": line, "variant": "standard", "start": iso(start or START),
         "sides": {s: {"multiplier": 1.0 if platform == "underdog" else None} for s in sides},
         "observed_at": iso(seen or NOW - timedelta(seconds=30)), "source_updated_at": None}
    o.update(kw)
    o["revision"] = kw.get("revision") or hashlib.sha256(f"{pv}|{o['offer_id']}|{o['line']}|{sorted(o['sides'])}|{o['variant']}".encode()).hexdigest()
    return o


def proof(o, sport=None):
    sport = sport or o["sport"]
    return {"resolved": True, "sport": sport, "source": "espn", "event_id": f"{sport}:espn:E-{o['offer_id']}",
            "player_id": f"{sport}:espn:P-{o['offer_id']}", "source_start": o["start"],
            "checked_at": iso(NOW - timedelta(minutes=10)),
            "proof": {"provider_event_id": o["event_id"], "provider_player_id": o["player_id"],
                      "event_observed_at": iso(NOW - timedelta(minutes=20)), "player_observed_at": iso(NOW - timedelta(minutes=20))}}


def receipt(o, p_over=0.7, p_push=0.0, ident=None, clock="wall", **over):
    q, qhash, _ = fc.quote_of(o, NOW - timedelta(minutes=5))
    ident = ident or proof(o)
    scoped = settle.positions(o["scope"])
    if scoped is None:
        inputs = [{"event_id": f"{o['sport']}:espn:H{i}", "scope": "full_game", "start": iso(NOW - timedelta(days=i + 1)),
                   "known_at": iso(NOW - timedelta(days=i)), "value": 10 + i, "exposure": 30, "used_for": ["rate"]}
                  for i in range(8)]
    else:
        inputs = [{"event_id": f"{o['sport']}:vlr:S{i}", "scope": f"map{m}", "start": iso(NOW - timedelta(days=i + 1)),
                   "known_at": iso(NOW - timedelta(days=i)), "value": 15 + m, "exposure": 24, "used_for": ["rate"]}
                  for i in range(6) for m in (1, 2, 3) if not (i == 0 and m == 2)]
    r = {"version": fc.VERSION, "artifact_sha256": fc.ARTIFACT_SHA256, "availability_mode": "observed",
         "evidence": "prospective", "sport": o["sport"], "platform": o["platform"], "offer_id": str(o["offer_id"]),
         "market": o["stat"], "period": o["scope"], "line": float(o["line"]), "forecast_at": iso(NOW - timedelta(minutes=5)),
         "start_at": o["start"], "quote_known_at": o["observed_at"], "quote": q, "quote_hash": qhash,
         "event_id": ident["event_id"], "player_id": ident["player_id"], "identity": ident, "status": "ok",
         "projection": 15.2, "outcome_probs": {"over": p_over, "under": round(1 - p_over - p_push, 12), "push": p_push},
         "inputs": inputs, "inputs_hash": "h-" + o["offer_id"], "captured_at": iso(NOW - timedelta(minutes=4)),
         "shadow": {"runner": shadow.RUNNER, "clock": clock, "offer": {k: o.get(k) for k in shadow.OFFER_KEYS}}}
    r.update(over)
    return r


def put(root, r, rid=None):
    con = fc._connect(root / fc.DB_NAME)
    rid = rid or "nsf-" + hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()[:32]
    with con:
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, r["version"], r["sport"], r["platform"], r["offer_id"], r["event_id"], r["player_id"], r["market"],
                     r["period"], r["line"], r["forecast_at"], r["start_at"], r.get("inputs_hash"), r["status"],
                     json.dumps(r, sort_keys=True)))
    con.close()
    return rid


def offers_file(root, sport, offers, platform="prizepicks", built=None, raw_sport=None):
    d = root / sport
    d.mkdir(parents=True, exist_ok=True)
    name = "offers.json" if platform == "prizepicks" else "underdog-offers.json"
    (d / name).write_text(json.dumps({"sport": raw_sport or sport, "built_at": iso(built or NOW - timedelta(seconds=40)),
                                      "offers": offers}), encoding="utf-8")


BINS = [[0.57, 0.62], [0.62, 0.67], [0.67, 0.72], [0.72, 1.0]]


def artifact(tmp_path, sport="wnba", stat="points", scope="full_game", platform="prizepicks", name="art.json"):
    c = {"sport": sport, "platform": platform, "variant": "standard", "stat": stat, "scope": scope,
         "model_version": fc.VERSION, "model_artifact_sha256": fc.ARTIFACT_SHA256}
    doc = {"schema": "ns-release-eval-1", "protocol": proto.PROTOCOL, "protocol_sha256": proto.PROTOCOL_SHA256,
           "now_source": "wall_clock", "kind": "look", "verdict": proto.ELIGIBLE, "cohort": c,
           "counts": {"settled_offers": 320, "events": 64},
           "metrics": {"brier_delta": {"mean": -0.01, "ci95": [-0.02, -0.001]},
                       "calibration": {"pooled": {"n": 140, "gap": -0.02, "ci95": [-0.09, 0.05]},
                                       "bins": [{"low": lo, "high": hi, "n": n, "gap": 0.0, "ci95": [-0.1, 0.1]}
                                                for (lo, hi), n in zip(BINS, (60, 40, 25, 15))]},
                       "sides": {"over": {"n": 160}, "under": {"n": 160}}},
           "thresholds": [{"id": i, "pass": True} for i in proto.THRESHOLD_IDS]}
    doc["digest"] = proto.body_digest(doc)
    p = tmp_path / name
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def snap(root, sport):
    return json.loads((root / sport / member.SNAPSHOT_NAME).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- switches / job

def test_snapshot_switch_off_writes_nothing(tmp_path):
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o))
    before = sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*"))
    for value in (None, "0", "", "true", "yes"):
        env = {} if value is None else {member.SNAPSHOT_ENV: value}
        assert member.run(tmp_path, env=env) == {"job": member.VERSION, "status": "disabled"}
    assert sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*")) == before
    assert member.run(tmp_path / "nope", env={}) == {"job": member.VERSION, "status": "disabled"}
    assert not (tmp_path / "nope").exists()


def test_job_entry_only_with_the_snapshot_switch(monkeypatch):
    monkeypatch.delenv(member.SNAPSHOT_ENV, raising=False)
    base = json.dumps(scheduler.default_jobs(), sort_keys=True, default=str)
    assert "new-sports-member" not in scheduler.default_jobs()
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    job = scheduler.default_jobs()["new-sports-member"]
    assert job["flag"] == member.SNAPSHOT_ENV and job["argv"][-2:] == ["-m", "sports.new_sports.member"]
    assert job["cls"] == scheduler.LIGHT and job["every_s"] == 60
    monkeypatch.setenv(member.SNAPSHOT_ENV, "0")
    assert json.dumps(scheduler.default_jobs(), sort_keys=True, default=str) == base


def test_switch_names_are_exact_and_default_off():
    assert [member.switch_name(s) for s in member.NEW_SPORTS] == [
        "SCOUT_NEWSPORT_MEMBER_WNBA", "SCOUT_NEWSPORT_MEMBER_CBB", "SCOUT_NEWSPORT_MEMBER_CFB", "SCOUT_NEWSPORT_MEMBER_MLB",
        "SCOUT_NEWSPORT_MEMBER_NHL", "SCOUT_NEWSPORT_MEMBER_VALORANT", "SCOUT_NEWSPORT_MEMBER_COD"]
    assert not member.routes_on({}) and not any(member.member_on(s, {}) for s in member.NEW_SPORTS)
    assert not member.member_on("nba", {"SCOUT_NEWSPORT_MEMBER_NBA": "1"})          # never an existing sport


# ---------------------------------------------------------------- the join

def test_real_shadow_receipt_joins_with_every_join_field(tmp_path):
    """End to end on the real shadow runner (wall clock): its receipt joins the current offer exactly."""
    from sports.tests import test_new_sports_shadow_1211 as S
    start = NOW + timedelta(hours=26)
    o = S.offer(start=start, observed_at=iso(NOW - timedelta(seconds=20)))
    S.build(tmp_path, [o], at=NOW, start=start)
    rep = shadow.run(tmp_path, env={shadow.ENV_FLAG: "1"})
    assert rep["capture"].get("inserted:ok") == 1, rep
    out = member.run(tmp_path, env=on("wnba"), sports=["wnba"])
    assert out["sports"]["wnba"]["status"] == "ok" and out["sports"]["wnba"]["rows"] == 1, out
    doc = snap(tmp_path, "wnba")
    row = doc["rows"][0]
    with sqlite3.connect(tmp_path / fc.DB_NAME) as con:
        fid, payload = con.execute("SELECT id, payload FROM forecasts").fetchone()
    r = json.loads(payload)
    j = row["join"]
    assert j["offer_revision"] == o["revision"] == r["quote"]["revision"]
    assert j["forecast_receipt_id"] == fid == row["forecast"]["id"]
    assert (j["model_version"], j["artifact_sha256"]) == (fc.VERSION, fc.ARTIFACT_SHA256)
    assert (j["protocol"], j["protocol_sha256"]) == (proto.PROTOCOL, proto.PROTOCOL_SHA256)
    assert j["quote_observed_at"] == o["observed_at"] and j["quote_fresh"] is True and 0 <= j["quote_age_s"] <= member.QUOTE_MAX_AGE_S
    assert row["identity"]["proof_sha256"] == hashlib.sha256(json.dumps(r["identity"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert row["identity"]["event_id"].startswith("wnba:") and row["identity"]["player_id"] == "wnba:espn:p1"
    assert row["row_id"] == member.row_id("wnba", "prizepicks", o["offer_id"])
    assert row["policy"]["letter"] is None and row["policy"]["slip_ok"] is False and row["policy"]["label"] == "Model estimate"
    assert row["history"]["windows"]["l10"]["n"] == 10            # the receipt's own inputs, no history store read


@pytest.mark.parametrize("change,reason", [
    ({"line": 15.5}, "quote_differs"),                                   # the line moved since the forecast
    ({"revision": "rev-other"}, "quote_differs"),                        # the offer changed (any field)
    ({"sides": {"over": {"multiplier": None}}}, "quote_differs"),        # a side disappeared
    ({"variant": "goblin"}, "variant_not_member"),                       # never a member variant
])
def test_changed_offer_never_joins_an_older_forecast(tmp_path, change, reason):
    o = offer()
    put(tmp_path, receipt(o))
    offers_file(tmp_path, "wnba", [dict(o, **change)])
    doc = member.build(tmp_path, "wnba", env={})
    assert doc["rows"] == [] and doc["counts"].get(reason) == 1, doc["counts"]


def test_cross_sport_offer_and_mixed_identity_are_rejected(tmp_path):
    w = offer("wnba", "x1")
    offers_file(tmp_path, "mlb", [w], raw_sport="mlb")                    # a WNBA row inside the MLB file
    put(tmp_path, receipt(w))
    doc = member.build(tmp_path, "mlb", env={})
    assert doc["rows"] == [] and doc["counts"] == {"cross_sport_offer": 1, "rows": 0}
    m = offer("mlb", "m1", stat="hits", line=1.5)
    offers_file(tmp_path, "mlb", [m])
    put(tmp_path, receipt(m, ident=proof(m, sport="wnba")))               # an MLB offer with a WNBA identity proof
    doc = member.build(tmp_path, "mlb", env={})
    assert doc["rows"] == [] and doc["counts"].get("identity_not_bound") == 1, doc["counts"]
    # a whole snapshot file of the wrong sport is never read as this sport
    offers_file(tmp_path, "nhl", [offer("nhl", "h1", stat="shots_on_goal", line=2.5)], raw_sport="wnba")
    assert member.build(tmp_path, "nhl", env={})["feeds"]["prizepicks"]["state"] == "failed"


def test_row_ids_never_collide_across_sports():
    assert member.row_id("wnba", "prizepicks", "1") != member.row_id("mlb", "prizepicks", "1")


def test_receipt_must_be_this_model_wall_clock_and_ok(tmp_path):
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, version="ns-base-1"))
    put(tmp_path, receipt(o, clock="supplied", inputs_hash="h2"))
    put(tmp_path, receipt(o, outcome_probs={"over": 0.9, "under": 0.3, "push": 0.0}, inputs_hash="h3"))
    doc = member.build(tmp_path, "wnba", env={})
    assert doc["rows"] == []
    assert put(tmp_path, receipt(o, inputs_hash="h4"))
    assert len(member.build(tmp_path, "wnba", env={})["rows"]) == 1


def test_over_only_valorant_stays_over_only(tmp_path, monkeypatch):
    o = offer("valorant", "v1", stat="kills", scope="maps1_2", line=32.5, platform="underdog", sides=("over",))
    offers_file(tmp_path, "valorant", [o], platform="underdog")
    put(tmp_path, receipt(o, p_over=0.35))                                # the model favours the side the app leaves out
    art = artifact(tmp_path, sport="valorant", stat="kills", scope="maps1_2", platform="underdog")
    doc = member.build(tmp_path, "valorant", env=on("valorant", art=art))
    row = doc["rows"][0]
    assert sorted(row["offer"]["sides"]) == ["over"] and list(row["policy"]["chances"]) == ["over"]
    assert row["policy"]["chosen_side"] in ("over", None)                 # never Under on an Over-only line
    # series history: one value per series over maps 1 + 2 only, and the series missing map 2 is left out (never zero)
    assert row["history"]["windows"]["l10"]["n"] == 5 and all(g["value"] == 16 + 17 for g in row["history"]["games"])
    assert row["forecast"]["sample"] == 6                                 # series the rate read, not its 17 map rows
    member.write(tmp_path / "valorant" / member.SNAPSHOT_NAME, doc)
    st, body = member.validate(tmp_path, "valorant", {"id": row["row_id"], "side": "under", "rev": o["revision"],
                                                      "line": "32.5", "variant": "standard"}, env=on("valorant", art=art))
    assert st == 200 and "side" in body["problems"] and not body["ok"]


def test_policy_authorises_exactly_its_cohort(tmp_path):
    a = offer(oid="a1", stat="points")
    b = offer(oid="b1", stat="rebounds", line=6.5)
    u = offer(oid="u1", platform="underdog")
    offers_file(tmp_path, "wnba", [a, b])
    offers_file(tmp_path, "wnba", [u], platform="underdog")
    for o in (a, b, u):
        put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)                                              # wnba / prizepicks / standard / points / full_game
    rows = {r["offer"]["offer_id"]: r for r in member.build(tmp_path, "wnba", env=on("wnba", art=art))["rows"]}
    assert rows["a1"]["policy"]["letters"] and rows["a1"]["policy"]["letter"] and rows["a1"]["policy"]["slip_ok"]
    for k in ("b1", "u1"):                                                # another stat / another platform: withheld
        p = rows[k]["policy"]
        assert (p["letter"], p["stake_units"], p["slip_ok"], p["label"]) == (None, 0.0, False, "Model estimate")
    none = {r["offer"]["offer_id"]: r for r in member.build(tmp_path, "wnba", env=on("wnba"))["rows"]}
    assert not any(r["policy"]["letters"] for r in none.values())       # no artifact named: nothing lettered


def test_board_reapplies_the_current_policy_remove_only(tmp_path):
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)
    member.run(tmp_path, env=on("wnba", art=art), sports=["wnba"])
    st, body = member.board(tmp_path, "wnba", env=on("wnba", art=art))
    assert st == 200 and json.loads(body)["rows"][0]["policy"]["slip_ok"] is True
    art.unlink()                                                          # the evaluation is withdrawn
    st, body = member.board(tmp_path, "wnba", env=on("wnba", art=art))
    p = json.loads(body)["rows"][0]["policy"]
    assert st == 200 and (p["letter"], p["slip_ok"], p["stake_units"]) == (None, False, 0.0)
    assert snap(tmp_path, "wnba")["rows"][0]["policy"]["slip_ok"] is True     # the persisted file is never rewritten by a read


# ---------------------------------------------------------------- staleness / expiry

def test_stale_offers_and_stale_snapshot_withhold(tmp_path):
    o = offer(seen=NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 5))
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o))
    assert member.build(tmp_path, "wnba", env={})["counts"].get("quote_stale") == 1
    offers_file(tmp_path, "wnba", [offer()], built=NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 5))
    doc = member.build(tmp_path, "wnba", env={})
    assert doc["rows"] == [] and doc["feeds"]["prizepicks"]["state"] == "stale"
    # a snapshot older than SNAPSHOT_MAX_AGE_S is never served: board unavailable, legs refused as stale
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, inputs_hash="fresh"))
    member.run(tmp_path, env=on("wnba"), sports=["wnba"], now=iso(NOW))
    rid = snap(tmp_path, "wnba")["rows"][0]["row_id"]
    late = NOW + timedelta(seconds=member.SNAPSHOT_MAX_AGE_S + 1)
    assert member.board(tmp_path, "wnba", env=on("wnba"), now=late) == (503, {"error": "board_unavailable"})
    q = {"id": rid, "side": "over", "rev": o["revision"], "line": "14.5"}
    assert member.validate(tmp_path, "wnba", q, env=on("wnba"), now=late)[1]["problems"] == ["stale"]


def test_expired_evaluation_is_refused_at_slip_time(tmp_path):
    o = offer(seen=NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S - 10))       # its quote expires 10 s after this build
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)
    member.run(tmp_path, env=on("wnba", art=art), sports=["wnba"], now=iso(NOW))
    row = snap(tmp_path, "wnba")["rows"][0]
    q = {"id": row["row_id"], "side": "over", "rev": o["revision"], "line": "14.5", "variant": "standard"}
    st, ok = member.validate(tmp_path, "wnba", q, env=on("wnba", art=art), now=NOW)
    assert st == 200 and ok["ok"], ok
    after = datetime.fromisoformat(row["join"]["expires_at"]) + timedelta(seconds=1)   # still inside the snapshot window
    assert (after - NOW).total_seconds() <= member.SNAPSHOT_MAX_AGE_S
    assert member.validate(tmp_path, "wnba", q, env=on("wnba", art=art), now=after)[1]["problems"] == ["expired"]
    assert "withheld" in member.validate(tmp_path, "wnba", q, env=on("wnba"), now=NOW)[1]["problems"]   # evaluation withdrawn
    for bad, code in (({"line": "15.5"}, "moved"), ({"rev": "other"}, "moved"), ({"variant": "goblin"}, "variant")):
        assert code in member.validate(tmp_path, "wnba", dict(q, **bad), env=on("wnba", art=art), now=NOW)[1]["problems"]


# ---------------------------------------------------------------- routes, direct URLs

def _route_env(monkeypatch, **switches):
    for k in [member.SNAPSHOT_ENV] + [member.switch_name(s) for s in member.NEW_SPORTS]:
        monkeypatch.delenv(k, raising=False)
    for k, v in switches.items():
        monkeypatch.setenv(k, v)
    importlib.reload(web)


def test_routes_absent_when_all_switches_off_byte_identical_to_unknown(monkeypatch):
    _route_env(monkeypatch)
    try:
        unknown = web.dispatch(web.Request(path="/api/sports/never-a-route", role="member", query={"sport": "wnba"}))
        for path in ("/api/sports/newsports/board", "/api/sports/newsports/validate", "/api/sports/newsports/settle"):
            assert path not in web.ROUTES
            assert web.dispatch(web.Request(path=path, role="member", query={"sport": "wnba"})) == unknown
    finally:
        _route_env(monkeypatch)


def test_disabled_sport_answers_exactly_like_an_unknown_sport(monkeypatch, tmp_path):
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _route_env(monkeypatch, SCOUT_NEWSPORT_MEMBER_WNBA="1")
    try:
        o = offer()
        offers_file(tmp_path / "new_sports", "mlb", [dict(o, sport="mlb")])
        def get(path, sport, **q):
            return web.dispatch(web.Request(path=path, role="member", query=dict(q, sport=sport)))
        for path in ("/api/sports/newsports/board", "/api/sports/newsports/validate"):
            unknown = get(path, "zzz", id="n-" + "0" * 24, side="over")
            assert unknown[0] == 404
            assert get(path, "mlb", id="n-" + "0" * 24, side="over") == unknown       # switch off for MLB
            assert get(path, "nba", id="n-" + "0" * 24, side="over") == unknown       # an existing sport is never served here
        assert get("/api/sports/newsports/board", "wnba")[0] == 503                    # on, but no snapshot: unavailable
    finally:
        _route_env(monkeypatch)


def test_settle_route_answers_every_new_sport_while_the_family_is_registered(monkeypatch, tmp_path):
    """The one deliberate exception to "off = unknown": a tracked pick keeps settling after its sport's switch goes off, so the
    settle route answers any NEW sport (its own receipts only) while the route family is registered; an unknown or existing sport
    is still the unknown-sport answer."""
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _route_env(monkeypatch, SCOUT_NEWSPORT_MEMBER_WNBA="1")
    try:
        def get(sport):
            return web.dispatch(web.Request(path="/api/sports/newsports/settle", role="member",
                                            query={"sport": sport, "ids": "nsf-" + "0" * 32}))
        assert get("mlb")[0] == 200 and json.loads(get("mlb")[1]) == {"sport": "mlb", "results": {}}
        assert get("zzz") == get("nba") and get("zzz")[0] == 404
    finally:
        _route_env(monkeypatch)


def test_job_success_only_for_a_written_valid_snapshot(monkeypatch, tmp_path):
    """Codex maintenance contract: exit 0 never hides a failed or skipped build. Each sport with data gets a stage status file
    (checked_at = epoch s, like quote-status.json); the scheduler entry has every_s (generic stale alert) + fail_wait_max_s."""
    env = {member.SNAPSHOT_ENV: "1"}
    rep = member.run(tmp_path, env=env, now=iso(NOW))                       # no sport has data: nothing written
    assert rep["status"] == "skipped" and member.exit_code(rep) != 0
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o))
    rep = member.run(tmp_path, env=env, now=iso(NOW), sports=["wnba"])
    st = json.loads((tmp_path / "wnba" / member.STATUS_NAME).read_text())
    assert rep["status"] == "ok" and member.exit_code(rep) == 0
    assert st["status"] == "written" and st["sport"] == "wnba" and isinstance(st["checked_at"], float) and st["rows"] == 1
    def failing(path, doc):
        if path.name == member.SNAPSHOT_NAME:
            raise OSError("disk full")
        return member_write(path, doc)
    monkeypatch.setattr(member, "write", failing)
    rep = member.run(tmp_path, env=env, now=iso(NOW), sports=["wnba"])
    st = json.loads((tmp_path / "wnba" / member.STATUS_NAME).read_text())
    assert rep["status"] == "error" and member.exit_code(rep) != 0
    assert st["status"] == "failed" and "disk full" in st["error"]
    assert member.exit_code({"status": "disabled"}) == 0
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    spec = scheduler.default_jobs()["new-sports-member"]
    assert spec["every_s"] and 0 < spec["fail_wait_max_s"] <= member.SNAPSHOT_MAX_AGE_S


# ---------------------------------------------------------------- settlement (read-through, append-only)

def test_settle_reads_latest_receipt_and_corrections_append(tmp_path):
    o = offer(start=NOW - timedelta(hours=5))
    r = receipt(o, forecast_at=iso(NOW - timedelta(hours=6)), captured_at=iso(NOW - timedelta(hours=6)))
    fid = put(tmp_path, r)
    spath = tmp_path / settle.DB_NAME
    base = {"settle_version": settle.VERSION, "sport": "wnba", "platform": "prizepicks", "offer_id": o["offer_id"],
            "line": 14.5, "stat": "points", "scope": "full_game", "event_id": r["identity"]["event_id"],
            "player_id": r["identity"]["player_id"], "outcome": "over", "reason": None, "rule": None, "revisions": [],
            "rules_applied": [], "member_visible": False}
    settle.record(spath, dict(base, side="over", status="win", value=18.0, settled_at=iso(NOW - timedelta(hours=1))))
    settle.record(spath, dict(base, side="under", status="loss", value=18.0, settled_at=iso(NOW - timedelta(hours=1))))
    st, body = member.settle_route(tmp_path, "wnba", {"ids": fid})
    assert st == 200 and body["results"][fid]["sides"]["over"]["status"] == "win"
    first = body["results"][fid]["sides"]["over"]["receipt_id"]
    # a late source correction is a NEW receipt naming the old one; the old one stays
    settle.record(spath, dict(base, side="over", status="loss", value=13.0, outcome="under",
                              revisions=[{"scope": "full_game", "revision": "r2", "observed_at": iso(NOW)}],
                              settled_at=iso(NOW - timedelta(minutes=5))))
    st, body = member.settle_route(tmp_path, "wnba", {"ids": fid})
    got = body["results"][fid]["sides"]["over"]
    assert got["status"] == "loss" and got["seq"] == 2 and got["receipt_id"] != first
    chain = settle.history_of(spath, settle.offer_key(dict(base, side="over")))
    assert [c["status"] for c in chain] == ["win", "loss"] and chain[1]["supersedes"] == first
    with sqlite3.connect(spath) as con, pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE receipts SET status='win'")
    # a settlement of another event / player never answers this forecast
    other = offer(oid="z9", start=NOW - timedelta(hours=5))
    fz = put(tmp_path, receipt(other, forecast_at=iso(NOW - timedelta(hours=6)), captured_at=iso(NOW - timedelta(hours=6))))
    settle.record(spath, dict(base, offer_id="z9", side="over", status="win", value=1.0, event_id="wnba:espn:WRONG",
                              settled_at=iso(NOW - timedelta(hours=1))))
    assert member.settle_route(tmp_path, "wnba", {"ids": fz})[1]["results"] == {}
    assert member.settle_route(tmp_path, "mlb", {"ids": fid})[1]["results"] == {}   # a WNBA forecast on the MLB route
    assert member.settle_route(tmp_path, "wnba", {"ids": "../x"})[0] == 400


def test_settle_reads_a_forecast_receipt_through_the_archive(tmp_path):
    """A real shadow history (the archive suite's own fixture), drained into sealed segments: the member settle read still
    answers every settled forecast, byte-identical to before archiving."""
    from sports.tests import test_new_sports_receipt_archive_1211 as A
    root = A.prepare(tmp_path / "root")
    with sqlite3.connect(root / fc.DB_NAME) as con:
        ids = [i for (i,) in con.execute("SELECT id FROM forecasts WHERE sport='wnba' AND status='ok' ORDER BY rowid")]
    before = member.settle_answers(root, "wnba", ids)
    assert before and all(v["sides"] for v in before.values())
    A.drain(root)
    with sqlite3.connect(root / fc.DB_NAME) as con:
        live = {i for (i,) in con.execute("SELECT id FROM forecasts")}
    assert set(before) - live                                             # some answered forecasts now live only in segments
    after = member.settle_answers(root, "wnba", ids)
    assert json.dumps(after, sort_keys=True) == json.dumps(before, sort_keys=True)


# ---------------------------------------------------------------- bounded, atomic, no request-time forecasting

def test_snapshot_is_bounded_and_written_atomically(tmp_path, monkeypatch):
    offers = [offer(oid=f"b{i}", start=START + timedelta(minutes=i)) for i in range(12)]
    offers_file(tmp_path, "wnba", offers)
    for o in offers:
        put(tmp_path, receipt(o))
    doc = member.build(tmp_path, "wnba", env={}, max_rows=5)
    assert len(doc["rows"]) == 5 and doc["counts"]["over_row_cap"] == 7
    assert [r["offer"]["offer_id"] for r in doc["rows"]] == [f"b{i}" for i in range(5)]       # soonest first
    small = member.build(tmp_path, "wnba", env={}, max_bytes=20000)
    assert len(json.dumps(small, sort_keys=True, separators=(",", ":")).encode()) <= 20000 and small["counts"]["over_byte_cap"]
    path = tmp_path / "wnba" / member.SNAPSHOT_NAME
    member.write(path, doc)
    old = path.read_bytes()
    import os as _os
    real = _os.replace

    def boom(a, b):
        raise OSError("disk full")
    monkeypatch.setattr(member.os, "replace", boom)
    with pytest.raises(OSError):
        member.write(path, small)
    monkeypatch.setattr(member.os, "replace", real)
    assert path.read_bytes() == old and not list(path.parent.glob("*.tmp"))       # the old file whole, no temp left


def test_no_request_time_forecasting(tmp_path, monkeypatch):
    o = offer(start=NOW + timedelta(hours=3))
    offers_file(tmp_path, "wnba", [o])
    fid = put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)
    member.run(tmp_path, env=on("wnba", art=art), sports=["wnba"])
    rid = snap(tmp_path, "wnba")["rows"][0]["row_id"]

    def never(*a, **k):
        raise AssertionError("a request reached the forecaster")
    for name in ("forecast", "forecast_from_history", "population_rows", "capture"):
        monkeypatch.setattr(fc, name, never)
    monkeypatch.setattr(shadow, "run", never)
    monkeypatch.setattr(member, "build", never)
    env = on("wnba", art=art)
    assert member.board(tmp_path, "wnba", env=env)[0] == 200
    assert member.validate(tmp_path, "wnba", {"id": rid, "side": "over", "rev": o["revision"], "line": "14.5"}, env=env)[1]["ok"]
    assert member.settle_route(tmp_path, "wnba", {"ids": fid})[0] == 200

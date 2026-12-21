"""ns-member-1 (sports/new_sports/member.py + sports/api_newsports.py): the persisted member snapshot of the hidden new sports,
built in the background from the shadow forecast receipts and the current offers, and the read-only member routes over it.
Default OFF everywhere; these tests turn switches on in the test env only."""
import hashlib
import importlib
import json
import sqlite3
from pathlib import Path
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


def source_ok(root, sport, at=None):
    """The sport's history worker (sports.new_sports.automatic) recorded a successful 'recent' pass at `at` (default: 2 min ago);
    at=False removes it (never ran)."""
    from sports.new_sports import automatic
    con = automatic.connect(root)
    with con:
        con.execute("DELETE FROM jobs WHERE sport=? AND kind='recent'", (sport,))
        if at is not False:
            t = (at or datetime.now(timezone.utc) - timedelta(minutes=2)).timestamp()
            con.execute("INSERT INTO jobs(sport, kind, day, due, attempts, last_success) VALUES(?, 'recent', ?, ?, 0, ?)",
                        (sport, "2026-12-11", t + 900, t))
    con.close()


def offers_file(root, sport, offers, platform="prizepicks", built=None, raw_sport=None, source=True):
    d = root / sport
    d.mkdir(parents=True, exist_ok=True)
    if source:
        source_ok(root, sport)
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


def joined(doc):
    """The rows that joined a forecast (ns-all-lines-1212: every other fresh offer is an unjoined row)."""
    return [r for r in doc["rows"] if "forecast" in r]


def unjoined(doc, n, code="no_forecast"):
    """Exactly n rows, every one an unjoined offer: no forecast, identity, join or policy block - no chance, letter or leg."""
    rows = doc["rows"]
    assert len(rows) == n and all(set(r) - {"link"} == {"row_id", "offer", "no_forecast", "quote"} and r["no_forecast"] == code
                                  for r in rows), rows
    return True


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
    source_ok(tmp_path, "wnba")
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
    assert joined(doc) == [] and doc["counts"].get(reason) == 1, doc["counts"]
    # ns-sweep-1212 (owner rule: a transient failure keeps the last state or hides the line, never downgrades it): the offer
    # HAS a current-model ok forecast (of its previous quote), so until the shadow forecasts the new quote the line is off the
    # board - never the old forecast, and never a "No forecast" row
    assert unjoined(doc, 0)


def test_cross_sport_offer_and_mixed_identity_are_rejected(tmp_path):
    w = offer("wnba", "x1")
    offers_file(tmp_path, "mlb", [w], raw_sport="mlb")                    # a WNBA row inside the MLB file
    put(tmp_path, receipt(w))
    doc = member.build(tmp_path, "mlb", env={})
    assert doc["rows"] == [] and doc["counts"] == {"cross_sport_offer": 1, "rows": 0, "rows_joined": 0}
    m = offer("mlb", "m1", stat="hits", line=1.5)
    offers_file(tmp_path, "mlb", [m])
    put(tmp_path, receipt(m, ident=proof(m, sport="wnba")))               # an MLB offer with a WNBA identity proof
    doc = member.build(tmp_path, "mlb", env={})
    assert joined(doc) == [] and unjoined(doc, 1) and doc["counts"].get("identity_not_bound") == 1, doc["counts"]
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
    assert joined(doc) == [] and unjoined(doc, 1)
    assert put(tmp_path, receipt(o, inputs_hash="h4"))
    assert len(joined(member.build(tmp_path, "wnba", env={}))) == 1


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
    assert member.validate(tmp_path, "wnba", q, env=on("wnba", art=art), now=after)[1]["problems"] == ["expired", "stale"]   # the quote's own age too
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

def test_worker_verifies_each_written_board_without_retaining_boards(tmp_path, monkeypatch):
    monkeypatch.setattr(member, "_READ", {})
    for sport in ("cbb", "wnba"):
        offers_file(tmp_path, sport, [offer(sport)])
    report = member.run(tmp_path, sports=["cbb", "wnba"], env={member.SNAPSHOT_ENV: "1"})
    assert report["status"] == "ok" and member._READ == {}
    assert member.read_snapshot(tmp_path, "cbb")["rows"]
    assert set(member._READ) == {"cbb"}


def test_cbb_two_books_survive_previously_clipped_slate(tmp_path):
    for book, size in [("prizepicks", 944), ("underdog", 1224)]:
        offers_file(tmp_path, "cbb", [offer("cbb", oid=str(i), platform=book)
                                     for i in range(size)], platform=book)
    doc = member.build(tmp_path, "cbb", env={})
    assert len(doc["rows"]) == 2168
    assert len({r["row_id"] for r in doc["rows"]}) == 2168
    assert len(member._canon(doc).encode()) <= member.MAX_BYTES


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


# ---------------------------------------------------------------- review 2026-12-11: freshness per source, current state, identity

def ledger_attempt(root, o, r, at):
    """The shadow runner's capture-attempt row for this offer + quote (written after each successful capture)."""
    con = shadow._ledger(root / shadow.LEDGER)
    with con:
        con.execute("INSERT OR REPLACE INTO capture_attempts VALUES(?,?,?)",
                    (f"{o['sport']}|{o['platform']}|{o['offer_id']}|{o['line']}", r["quote_hash"], iso(at)))
    con.close()


def test_storage_names_and_letters_match_the_writers(tmp_path):
    from gradecore import policy
    from sports.new_sports import automatic
    assert member.FORECAST_DB == fc.DB_NAME and member.LEDGER_DB == shadow.LEDGER
    assert member.FORECAST_MAX_AGE_S > shadow.RECAPTURE_MIN_S                  # a confirmed forecast never ages out between runs
    con = automatic.connect(tmp_path)
    assert "last_success" in [c[1] for c in con.execute("PRAGMA table_info(jobs)")]
    con.close()
    assert not hasattr(member, "MEMBER_LETTERS") and policy.LEAN == "Lean"     # every shared letter incl. Lean (owner rule)


def test_stale_forecast_is_off_the_board_unless_the_shadow_reconfirmed_it(tmp_path):
    """An unchanged forecast keeps its FIRST receipt (forecast.capture), so its age is the last confirmation: the receipt time
    or the shadow's last capture attempt of this exact quote, whichever is later. Older than FORECAST_MAX_AGE_S -> no row."""
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    old = NOW - timedelta(seconds=member.FORECAST_MAX_AGE_S + 60)
    r = receipt(o, forecast_at=iso(old), captured_at=iso(old))
    put(tmp_path, r)
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    # ns-sweep-1212: a stale confirmation (the shadow starved) hides the line - it is never downgraded to "No forecast"
    assert joined(doc) == [] and unjoined(doc, 0) and doc["counts"].get("forecast_stale") == 1, doc["counts"]
    assert doc["counts"].get("withheld_transient") == 1, doc["counts"]
    ledger_attempt(tmp_path, dict(o, line=15.5), r, NOW - timedelta(minutes=10))     # another line's attempt never confirms it
    assert joined(member.build(tmp_path, "wnba", env={}, now=iso(NOW))) == []
    ledger_attempt(tmp_path, o, r, NOW - timedelta(minutes=10))                    # re-forecast 10 min ago: same quote, same result
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    j = doc["rows"][0]["join"]
    assert j["forecast_confirmed_at"] == iso(NOW - timedelta(minutes=10)) and j["forecast_age_s"] == 600.0
    assert j["expires_at"] <= iso(NOW - timedelta(minutes=10) + timedelta(seconds=member.FORECAST_MAX_AGE_S))


@pytest.mark.parametrize("state", ["never", "stale", "no_db"])
def test_stale_or_unknown_history_source_hides_forecast_lines_never_no_forecast(tmp_path, state):
    """ns-sweep-1212 (owner rule: a transient failure keeps the last state or hides the line, never downgrades it): with the
    history source stale / unknown no forecast joins; an offer that HAS a current-model ok forecast is left off the board
    (counted), never shown as "No forecast"; an offer that never had one is still an unjoined row."""
    o, other = offer(), offer(oid="o-none", line=9.5)
    offers_file(tmp_path, "wnba", [o, other], source=(state != "no_db"))
    put(tmp_path, receipt(o, p_over=0.72))
    if state == "never":
        source_ok(tmp_path, "wnba", at=False)
    elif state == "stale":
        source_ok(tmp_path, "wnba", at=NOW - timedelta(seconds=member.SOURCE_MAX_AGE_S + 60))
    art = artifact(tmp_path)
    doc = member.build(tmp_path, "wnba", env=on("wnba", art=art), now=iso(NOW))
    assert joined(doc) == [] and unjoined(doc, 1), doc["rows"]          # no forecast rests on a stale source
    assert doc["rows"][0]["offer"]["offer_id"] == "o-none", doc["rows"]  # the forecast line is hidden, not "No forecast"
    assert doc["counts"].get("source_stale" if state == "stale" else "source_unknown") == 2, doc["counts"]
    assert doc["counts"].get("withheld_transient") == 1, doc["counts"]
    offers_file(tmp_path, "wnba", [o])
    source_ok(tmp_path, "wnba")
    doc = member.build(tmp_path, "wnba", env=on("wnba", art=art), now=iso(NOW))
    assert len(doc["rows"]) == 1 and doc["rows"][0]["policy"]["letter"] and doc["source"]["age_s"] <= 180


def test_validate_rechecks_each_source_age_from_its_own_timestamp(tmp_path):
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)
    env = on("wnba", art=art)
    member.run(tmp_path, env=env, sports=["wnba"], now=iso(NOW))
    doc = snap(tmp_path, "wnba")
    q = {"id": doc["rows"][0]["row_id"], "side": "over", "rev": o["revision"], "line": "14.5", "variant": "standard"}
    assert member.validate(tmp_path, "wnba", q, env=env, now=NOW)[1]["ok"]
    for field in ("forecast_confirmed_at", "source_checked_at", "quote_observed_at"):
        for bad in (None, iso(NOW - timedelta(days=2))):
            d = json.loads(json.dumps(doc))
            if bad is None:
                d["rows"][0]["join"].pop(field)                               # missing is never fresh
            else:
                d["rows"][0]["join"][field] = bad
            member.write(tmp_path / "wnba" / member.SNAPSHOT_NAME, d)
            member._READ.clear()
            got = member.validate(tmp_path, "wnba", q, env=env, now=NOW)[1]
            assert not got["ok"] and "stale" in got["problems"], (field, bad, got)


def test_a_later_refusal_of_the_same_quote_withholds_the_older_ok_forecast(tmp_path):
    """The newest receipt of the current model for the current quote is its state: an identity proof that went stale (or a short
    history) after an ok forecast removes the row; a receipt of ANOTHER quote never decides it."""
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.72, forecast_at=iso(NOW - timedelta(minutes=30)), inputs_hash="h-ok"))
    assert len(joined(member.build(tmp_path, "wnba", env={}, now=iso(NOW)))) == 1
    moved = dict(o, line=15.5)
    put(tmp_path, receipt(moved, p_over=0.6, forecast_at=iso(NOW - timedelta(minutes=2)), inputs_hash="h-other"))  # other quote
    assert len(joined(member.build(tmp_path, "wnba", env={}, now=iso(NOW)))) == 1
    put(tmp_path, receipt(o, status="identity_stale", outcome_probs=None, projection=None, inputs_hash=None,
                          forecast_at=iso(NOW - timedelta(minutes=1))))
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    assert joined(doc) == [] and unjoined(doc, 1) and doc["counts"].get("forecast_not_ok") == 1, doc["counts"]


def test_duplicate_offer_ids_conflicting_copies_give_no_row(tmp_path):
    a = offer(oid="d1")
    put(tmp_path, receipt(a, p_over=0.72))
    offers_file(tmp_path, "wnba", [a, dict(a)])                               # the same copy twice: one row
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    assert len(doc["rows"]) == 1 and doc["counts"].get("duplicate_offer") == 1
    offers_file(tmp_path, "wnba", [a, dict(a, line=15.5)])                    # two different quotes under one id: neither
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    assert doc["rows"] == [] and doc["counts"].get("duplicate_conflict") == 2, doc["counts"]


def test_empty_and_partial_inputs(tmp_path):
    offers_file(tmp_path, "nhl", [])                                          # empty slate: an empty board, never an error
    rep = member.run(tmp_path, env=SNAP, sports=["nhl"], now=iso(NOW))
    assert rep["sports"]["nhl"]["status"] == "ok" and rep["sports"]["nhl"]["rows"] == 0 and snap(tmp_path, "nhl")["rows"] == []
    o = offer("nhl", "h1", stat="shots_on_goal", line=2.5)
    put(tmp_path, receipt(o))
    for missing in ("player_id", "event_id", "line", "start", "observed_at", "revision", "sides"):
        part = {k: v for k, v in o.items() if k != missing}
        offers_file(tmp_path, "nhl", [part])
        doc = member.build(tmp_path, "nhl", env={}, now=iso(NOW))
        assert joined(doc) == [] and unjoined(doc, 0), missing           # an offer missing any of these is never a row
    # one feed's file unreadable, the other fine: the fine one's rows stand, the bad one is a failed feed (not an empty one)
    offers_file(tmp_path, "nhl", [o])
    (tmp_path / "nhl" / "underdog-offers.json").write_text("{not json", encoding="utf-8")
    doc = member.build(tmp_path, "nhl", env={}, now=iso(NOW))
    assert len(doc["rows"]) == 1 and doc["feeds"]["underdog"]["state"] == "failed" and doc["feeds"]["prizepicks"]["state"] == "ok"


def test_payout_only_change_needs_a_new_forecast(tmp_path):
    """Underdog changes a multiplier, nothing else: the quote shown is not the quote forecast, so no row until the shadow
    forecasts the new quote."""
    u = offer("wnba", "u1", platform="underdog")
    put(tmp_path, receipt(u))
    changed = dict(u, sides={"over": {"multiplier": 1.08}, "under": {"multiplier": 0.92}})
    offers_file(tmp_path, "wnba", [changed], platform="underdog")
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    # ns-sweep-1212: the offer has an ok forecast of its previous quote - off the board until re-forecast, never "No forecast"
    assert joined(doc) == [] and unjoined(doc, 0) and doc["counts"].get("quote_differs") == 1
    put(tmp_path, receipt(changed, inputs_hash="h-new"))
    assert doc is not None and len(joined(member.build(tmp_path, "wnba", env={}, now=iso(NOW)))) == 1


def test_over_only_line_where_the_model_favours_under_has_no_letter(tmp_path):
    o = offer("valorant", "v9", stat="kills", scope="maps1_2", line=32.5, platform="underdog", sides=("over",))
    offers_file(tmp_path, "valorant", [o], platform="underdog")
    put(tmp_path, receipt(o, p_over=0.30))
    art = artifact(tmp_path, sport="valorant", stat="kills", scope="maps1_2", platform="underdog")
    pol = member.build(tmp_path, "valorant", env=on("valorant", art=art), now=iso(NOW))["rows"][0]["policy"]
    # the shared policy grades the only offered side "Lean Over" at 30% while the model's side is Under, which is not offered
    # (os-3 model_side_not_offered): no letter, no Lean, no stake, no slip - "Model estimate"
    assert pol["label"] == "Model estimate"
    assert (pol["letter"], pol["stake_units"], pol["slip_ok"], pol["chosen_side"], pol["letters"]) == (None, 0.0, False, None, False)
    o2 = offer("valorant", "v8", stat="kills", scope="maps1_2", line=30.5, platform="underdog", sides=("over",))
    offers_file(tmp_path, "valorant", [o, o2], platform="underdog")
    put(tmp_path, receipt(o2, p_over=0.74))
    rows = {r["offer"]["offer_id"]: r for r in member.build(tmp_path, "valorant", env=on("valorant", art=art), now=iso(NOW))["rows"]}
    assert rows["v8"]["policy"]["letter"] and rows["v8"]["policy"]["chosen_side"] == "over" and rows["v8"]["policy"]["slip_ok"]


def test_a_lean_on_the_model_side_stays_a_lean(tmp_path):
    """Sub-threshold picks stay "Lean" with the shared policy's 0U (owner rule, like every sport): a two-sided line at 53% and an
    Over-only line whose model side IS Over at 53% are both "Lean Over", slip-eligible at 0U."""
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.53))
    pol = member.build(tmp_path, "wnba", env=on("wnba", art=artifact(tmp_path)), now=iso(NOW))["rows"][0]["policy"]
    assert (pol["letter"], pol["chosen_side"], pol["stake_units"], pol["slip_ok"], pol["letters"]) == ("Lean", "over", 0.0, True, True)
    v = offer("valorant", "v7", stat="kills", scope="maps1_2", line=31.5, platform="underdog", sides=("over",))
    offers_file(tmp_path, "valorant", [v], platform="underdog")
    put(tmp_path, receipt(v, p_over=0.53))
    art = artifact(tmp_path, sport="valorant", stat="kills", scope="maps1_2", platform="underdog")
    pol = member.build(tmp_path, "valorant", env=on("valorant", art=art), now=iso(NOW))["rows"][0]["policy"]
    assert (pol["letter"], pol["chosen_side"], pol["stake_units"], pol["slip_ok"]) == ("Lean", "over", 0.0, True)


def test_settlement_of_another_stat_period_or_line_never_answers(tmp_path):
    o = offer(start=NOW - timedelta(hours=5))
    r = receipt(o, forecast_at=iso(NOW - timedelta(hours=6)), captured_at=iso(NOW - timedelta(hours=6)))
    fid = put(tmp_path, r)
    spath = tmp_path / settle.DB_NAME
    base = {"settle_version": settle.VERSION, "sport": "wnba", "platform": "prizepicks", "offer_id": o["offer_id"], "line": 14.5,
            "stat": "points", "scope": "full_game", "event_id": r["identity"]["event_id"], "player_id": r["identity"]["player_id"],
            "outcome": "over", "reason": None, "rule": None, "revisions": [], "rules_applied": [], "member_visible": False,
            "side": "over", "status": "win", "value": 18.0, "settled_at": iso(NOW - timedelta(hours=1))}
    settle.record(spath, dict(base, stat="rebounds"))                         # same provider offer id + line, other stat
    assert member.settle_answers(tmp_path, "wnba", [fid]) == {}
    settle.record(spath, dict(base, stat="points", scope="half1", value=19.0))   # right stat, other period (a correction row)
    assert member.settle_answers(tmp_path, "wnba", [fid]) == {}
    settle.record(spath, dict(base, value=20.0))                              # the exact market: answered
    assert member.settle_answers(tmp_path, "wnba", [fid])[fid]["sides"]["over"]["status"] == "win"


def test_member_routes_never_import_the_forecaster(tmp_path):
    """In a fresh interpreter: serving board, validate and settle through the real sports routes loads no forecasting module."""
    import subprocess
    import sys
    from pathlib import Path
    o = offer(start=NOW + timedelta(hours=3))
    offers_file(tmp_path, "wnba", [o])
    fid = put(tmp_path, receipt(o, p_over=0.72))
    art = artifact(tmp_path)
    member.run(tmp_path, env=on("wnba", art=art), sports=["wnba"])
    rid = snap(tmp_path, "wnba")["rows"][0]["row_id"]
    code = f"""
import json, os, sys
os.environ.update({json.dumps(on("wnba", art=art))})
from sports.new_sports import member
root = {str(tmp_path)!r}
assert member.board(root, "wnba")[0] == 200
assert member.validate(root, "wnba", {{"id": {rid!r}, "side": "over", "rev": {o["revision"]!r}, "line": "14.5"}})[1]["ok"]
assert member.settle_route(root, "wnba", {{"ids": {fid!r}}})[0] == 200
bad = sorted(m for m in sys.modules if m.split(".")[-1] in ("forecast", "shadow", "collect", "automatic", "import_history", "history_import")
             and m.startswith("sports"))
print(json.dumps(bad))
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=str(Path(__file__).resolve().parents[2]))
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []

def test_workload_stays_with_exact_map_and_mode():
    base = {"event_id": "match", "used_for": ["rate"], "start": "2026-01-01"}
    r = {"period": "maps1_2", "inputs": [
        dict(base, scope="map2", value=7, mode="Search & Destroy", exposure=11),
        dict(base, scope="map1", value=20, mode="Hardpoint", exposure=9)],
        "prior": [{"mode": "Hardpoint", "exposure_field": "minutes"},
                  {"mode": "Search & Destroy", "exposure_field": "rounds"}]}
    games, _ = member.history_of(r, 24.5)
    assert games[0]["value"] == 27
    assert [(s["position"], s["volume"], s["unit"]) for s in games[0]["splits"]] == [
        (1, 9, "minutes"), (2, 11, "rounds")]


# ---------------------------------------------------------------- ns-all-lines-1212: every fresh offer is a row

def test_every_fresh_offer_is_a_row_and_unjoined_rows_carry_no_forecast(tmp_path):
    """Owner 2026-12-12 "we should have all lines for all sports": a fresh offer with no forecast receipt is a row (fails on the
    old build, which dropped it). It carries the offer and its quote ages only - no forecast, identity, join or policy - and
    its coverage code. A stale or started offer, a non-member variant and an offer without this sport's provider ids are not."""
    lettered = offer(oid="j1", start=START + timedelta(hours=2))
    bare = offer(oid="n1", start=START, seen=NOW - timedelta(seconds=250))
    other = offer(oid="n2", stat="fantasy_score", label="Fantasy Score", start=START + timedelta(minutes=5))
    stale = offer(oid="s1", seen=NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 5))
    started = offer(oid="s2", start=NOW - timedelta(minutes=1))
    goblin = offer(oid="s3", variant="goblin")
    no_ids = offer(oid="s4", event_id="12345", player_id="678")
    offers_file(tmp_path, "wnba", [lettered, bare, other, stale, started, goblin, no_ids])
    put(tmp_path, receipt(lettered, p_over=0.72))
    art = artifact(tmp_path)
    env = on("wnba", art=art)
    doc = member.build(tmp_path, "wnba", env=env, now=iso(NOW))
    rows = {r["offer"]["offer_id"]: r for r in doc["rows"]}
    assert set(rows) == {"j1", "n1", "n2"}, doc["counts"]
    assert [r["offer"]["offer_id"] for r in doc["rows"]] == ["n1", "n2", "j1"]                   # soonest start first
    assert rows["j1"]["policy"]["letter"] and rows["j1"]["forecast"]["id"]
    for k, code in (("n1", "no_forecast"), ("n2", "stat_not_graded")):
        r = rows[k]
        assert set(r) == {"row_id", "offer", "no_forecast", "quote"} and r["no_forecast"] == code
        assert r["row_id"] == member.row_id("wnba", "prizepicks", k) and r["offer"]["revision"]
        assert r["quote"]["fresh"] is True and r["quote"]["expires_at"] <= iso(NOW + timedelta(seconds=member.QUOTE_MAX_AGE_S))
    c = doc["counts"]
    assert (c["quote_stale"], c["started"], c["variant_not_member"], c["unjoined_ids_missing"]) == (1, 1, 1, 1), c
    assert (c["rows"], c["rows_joined"]) == (3, 1)
    # the board serves them; the policy pass never adds anything to an unjoined row; validate never makes one a leg
    member.write(tmp_path / "wnba" / member.SNAPSHOT_NAME, doc)
    st, body = member.board(tmp_path, "wnba", env=env, now=NOW)
    served = {r["offer"]["offer_id"]: r for r in json.loads(body)["rows"]}
    assert st == 200 and served["n1"] == rows["n1"] and served["n2"] == rows["n2"]
    for side in ("over", "under"):
        q = {"id": rows["n1"]["row_id"], "side": side, "rev": bare["revision"], "line": "14.5", "variant": "standard"}
        got = member.validate(tmp_path, "wnba", q, env=env, now=NOW)[1]
        assert not got["ok"] and got["problems"] == ["withheld"] and got["current"]["forecast_id"] is None, got
    late = datetime.fromisoformat(rows["n1"]["quote"]["expires_at"]) + timedelta(seconds=1)
    assert member.validate(tmp_path, "wnba", q, env=env, now=late)[1]["problems"] == ["expired", "stale", "withheld"]


def test_bounds_keep_joined_rows_first_then_the_soonest_start(tmp_path):
    joined_late = [offer(oid=f"j{i}", start=START + timedelta(hours=5, minutes=i)) for i in range(3)]
    bare_soon = [offer(oid=f"b{i}", start=START + timedelta(minutes=i)) for i in range(6)]
    offers_file(tmp_path, "wnba", joined_late + bare_soon)
    for o in joined_late:
        put(tmp_path, receipt(o))
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW), max_rows=5)
    assert [r["offer"]["offer_id"] for r in doc["rows"]] == ["b0", "b1", "j0", "j1", "j2"]
    assert doc["counts"]["over_row_cap"] == 4 and doc["counts"]["rows_joined"] == 3
    full = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    size = len(json.dumps(full, sort_keys=True, separators=(",", ":")).encode())
    small = member.build(tmp_path, "wnba", env={}, now=iso(NOW), max_bytes=size - 100)       # (counts.rows* are added after the byte check)
    assert small["counts"]["over_byte_cap"] and len(joined(small)) == 3 and len(small["rows"]) < len(full["rows"])


@pytest.mark.parametrize("sport,stat,scope,code", [
    ("cfb", "pass_yds", "full_game", "stat_not_graded"),       # forecast.UNSUPPORTED
    ("cfb", "rec", "full_game", "stat_not_graded"),            # forecast.MISSING_EXPOSURE
    ("wnba", "fantasy_score", "full_game", "stat_not_graded"), # not in research.MARKETS
    ("cod", "damage", "maps1_3", "stat_not_graded"),
    ("cod", "kills", "maps1_3", "no_forecast"),                # modelled (Search & Destroy and the timed modes)
    ("cod", "first_blood_count", "map1", "no_forecast"),       # modelled under Search & Destroy
    ("valorant", "kills", "full_game", "line_not_graded"),     # an esports line is per map / maps
    ("nhl", "shots_on_goal", "map1", "line_not_graded"),
    ("nhl", "shots_on_goal", "full_game", "no_forecast"),
])
def test_coverage_code_comes_from_the_model_tables(sport, stat, scope, code):
    assert member.coverage(sport, stat, scope) == code


def test_unjoined_offer_of_a_joined_game_and_player_shares_their_canonical_ids(tmp_path):
    """One game, one player: an unjoined offer whose provider event / player id a joined row bound to its proof carries the same
    canonical ids (so the board groups it with that game and player); an unknown provider id links nothing."""
    j = offer(oid="k1", event_id="wnba:prizepicks:g-77", player_id="wnba:prizepicks:p-9")
    same = offer(oid="k2", stat="rebounds", line=6.5, event_id="wnba:prizepicks:g-77", player_id="wnba:prizepicks:p-9")
    mate = offer(oid="k3", stat="assists", line=4.5, event_id="wnba:prizepicks:g-77", player_id="wnba:prizepicks:p-10")
    lone = offer(oid="k4", event_id="wnba:prizepicks:g-88", player_id="wnba:prizepicks:p-11")
    offers_file(tmp_path, "wnba", [j, same, mate, lone])
    put(tmp_path, receipt(j))
    rows = {r["offer"]["offer_id"]: r for r in member.build(tmp_path, "wnba", env={}, now=iso(NOW))["rows"]}
    ident = rows["k1"]["identity"]
    assert rows["k2"]["link"] == {"event_id": ident["event_id"], "player_id": ident["player_id"]}
    assert rows["k3"]["link"] == {"event_id": ident["event_id"]}                 # same game, another player
    assert "link" not in rows["k4"] and "link" not in rows["k1"]


# ---------------------------------------------------------------- ns-sweep-1212: transient failures never become "No forecast"

def test_automation_db_read_error_fails_the_pass_and_keeps_the_last_snapshot(tmp_path, monkeypatch):
    """A sqlite error reading automation.db is not 'source unknown': the build raises, nothing is written, and the previous
    snapshot (with its forecast rows) stays until its own SNAPSHOT_MAX_AGE_S life ends."""
    o = offer()
    offers_file(tmp_path, "wnba", [o])
    put(tmp_path, receipt(o, p_over=0.72))
    rep = member.run(tmp_path, env=SNAP, sports=["wnba"], now=iso(NOW))
    assert rep["sports"]["wnba"]["status"] == "ok" and len(joined(snap(tmp_path, "wnba"))) == 1
    before = (tmp_path / "wnba" / member.SNAPSHOT_NAME).read_bytes()
    real = member._ro

    def broken(path):
        if Path(path).name == member.AUTOMATION_DB:
            raise sqlite3.OperationalError("database is locked")
        return real(path)
    monkeypatch.setattr(member, "_ro", broken)
    with pytest.raises(sqlite3.Error):
        member.source_success(tmp_path, "wnba")
    with pytest.raises(sqlite3.Error):
        member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    rep = member.run(tmp_path, env=SNAP, sports=["wnba"], now=iso(NOW))
    assert rep["sports"]["wnba"]["status"] == "error" and member.exit_code(rep) != 0
    assert (tmp_path / "wnba" / member.SNAPSHOT_NAME).read_bytes() == before          # the last good board stays
    # never-ran / no automation store stay "unknown" (not an error)
    monkeypatch.setattr(member, "_ro", real)
    source_ok(tmp_path, "wnba", at=False)
    assert member.source_success(tmp_path, "wnba") is None


def test_quote_change_hides_only_lines_that_had_a_forecast(tmp_path):
    """quote_differs / forecast_stale with a current-model ok receipt on file: hidden and counted. The same failure on an offer
    whose only receipts are another model's (or refusals) is an unjoined row as before."""
    a, b = offer(oid="a1"), offer(oid="b1", line=8.5)
    put(tmp_path, receipt(a))
    put(tmp_path, receipt(b, version="ns-base-1"))                                    # another model's forecast only
    offers_file(tmp_path, "wnba", [dict(a, line=15.5), dict(b, line=9.5)])
    doc = member.build(tmp_path, "wnba", env={}, now=iso(NOW))
    assert joined(doc) == [] and unjoined(doc, 1) and doc["rows"][0]["offer"]["offer_id"] == "b1", doc["rows"]
    assert doc["counts"].get("withheld_transient") == 1, doc["counts"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")

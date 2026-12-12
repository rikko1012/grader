"""ns-stats-1 (sports/new_sports/forecast_stats.py): exact forms for the stats ns-base-3 refuses (CFB yards / kicking, NHL
plus/minus / penalty minutes). Forms, line probabilities, refusals, receipts, and that ns-base-3 itself is untouched."""
import math
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import new_sports_policy as nsp
from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast as fc, forecast_stats as fs

T0 = datetime(2026, 9, 1, 23, 0, tzinfo=timezone.utc)
AT = "2026-11-20T12:00:00+00:00"
START = "2026-11-21T01:00:00+00:00"


def iso(d):
    return d.isoformat()


def row(sport, pid, i, stats, **context):
    start = T0 + timedelta(days=3 * i)
    src = "espn" if sport == "cfb" else "nhl"
    return {"sport": sport, "source": src, "event_id": f"{sport}:{src}:e{i}-{pid}", "player_id": f"{sport}:{src}:{pid}",
            "name": pid, "team": "A", "opponent": "B", "start": iso(start), "observed_at": iso(start + timedelta(hours=5)),
            "known_at": iso(start + timedelta(hours=5)), "scope": "full_game", "stats": stats,
            "context": {"completed": True, **context}}


def qb(pid, i, py=220, pa=30, ry=12, ra=6, **extra):
    st = {"pass_yds": py + 7 * (i % 4), "pass_att": None if pa is None else pa + (i % 3), "rush_yds": None if ry is None else ry - 9 * (i % 3), "rush_att": ra,
          "field_goals": 1 + i % 2, "extra_points": 3 + i % 3}
    st.update(extra)
    return row("cfb", pid, i, {k: v for k, v in st.items() if v is not None})


def skater(pid, i, pm=None, pim=None, mins=18.0, position="C"):
    pm = (i % 5) - 2 if pm is None else pm
    pim = (2.0 if i % 4 == 0 else 0.0) if pim is None else pim
    if i % 13 == 0:
        pim = 5.0
    return row("nhl", pid, i, {"plus_minus": pm, "penalty_minutes": pim, "minutes": mins, "goals": 0.0},
               position=position, role="skater")


def pop(sport):
    if sport == "cfb":
        return [qb(f"q{j}", i, py=180 + 10 * j) for j in range(12) for i in range(8)]
    return [skater(f"s{j}", i + j) for j in range(12) for i in range(8)]


def ident(sport, pid="p1", at=AT, start=START):
    src = "espn" if sport == "cfb" else "nhl"
    return {"resolved": True, "sport": sport, "event_id": f"{sport}:{src}:next", "player_id": f"{sport}:{src}:{pid}",
            "source_start": start, "checked_at": at, "source": src,
            "proof": {"provider_event_id": f"{sport}:prizepicks:g", "provider_player_id": f"{sport}:prizepicks:p",
                      "event_observed_at": at, "player_observed_at": at}}


def offer(sport, stat, line):
    return {"sport": sport, "platform": "prizepicks", "offer_id": f"x-{stat}", "event_id": f"{sport}:prizepicks:g",
            "player_id": f"{sport}:prizepicks:p", "stat": stat, "scope": "full_game", "line": line, "start": START,
            "sides": {"over": {}, "under": {}}, "observed_at": AT, "variant": "standard", "revision": "r1"}


def mine(sport, n=12, **kw):
    return [qb("p1", i, **kw) if sport == "cfb" else skater("p1", i, **kw) for i in range(n)]


def run(sport, stat, line, rows=None, population=None):
    return fs.forecast_one(offer(sport, stat, line), ident(sport), mine(sport) if rows is None else rows,
                           pop(sport) if population is None else population, forecast_at=AT)


CASES = [("cfb", "pass_yds", 224.5), ("cfb", "rush_yds", 3.5), ("cfb", "pass_rush_yds", 230.5),
         ("cfb", "field_goals", 1.5), ("cfb", "extra_points", 3.5), ("nhl", "plus_minus", 0.5),
         ("nhl", "plus_minus", -0.5), ("nhl", "penalty_minutes", 0.5), ("nhl", "penalty_minutes", 2.5)]


@pytest.mark.parametrize("sport,stat,line", CASES)
def test_every_form_is_a_distribution_and_line_chances_sum_to_one(sport, stat, line):
    out = run(sport, stat, line)
    assert out["status"] == "ok", out.get("detail")
    assert out["version"] == fs.VERSION and out["artifact_sha256"] == fs.ARTIFACT_SHA256 != fc.ARTIFACT_SHA256
    assert out["member_visible"] is False and out["form"] == fs.FORMS[sport][stat][0]
    assert math.isclose(sum(out["pmf"]), 1.0, abs_tol=1e-9)
    p = out["outcome_probs"]
    assert math.isclose(sum(p.values()), 1.0, abs_tol=1e-12) and p["push"] == 0.0 and 0 < p["over"] < 1
    lo = out["pmf_offset"]
    assert math.isclose(out["projection"], sum((lo + i) * v for i, v in enumerate(out["pmf"])), rel_tol=1e-9, abs_tol=1e-9)
    assert out["prior"][0]["exposure_field"] == fs.FORMS[sport][stat][2] and out["inputs_hash"]
    assert all(i["known_at"] <= AT for i in out["inputs"]) and out["quote"]["fresh"] is True


def test_signed_stats_keep_negative_values_and_the_pmf_offset():
    out = run("cfb", "rush_yds", 0.5)                          # sacks: QB rushing yards below zero are kept exactly
    assert out["status"] == "ok" and any(i["value"] < 0 for i in out["inputs"])
    vals = [i["value"] for i in out["inputs"]]
    assert math.isclose(out["prior"][0]["raw_rate"], sum(vals) / sum(i["exposure"] for i in out["inputs"]))
    pm = run("nhl", "plus_minus", 0.5)
    assert pm["pmf_offset"] < 0 and any(i["value"] < 0 for i in pm["inputs"])
    # whole lines push exactly on the value; x.5 never pushes
    for line in (-1, 0, 1):
        w = fs.at_line(pm["pmf_offset"], pm["pmf"], line)
        assert math.isclose(w["push"], pm["pmf"][line - pm["pmf_offset"]], rel_tol=1e-12)
        assert math.isclose(sum(w.values()), 1.0, abs_tol=1e-12)
    assert fs.at_line(pm["pmf_offset"], pm["pmf"], -0.5)["under"] < fs.at_line(pm["pmf_offset"], pm["pmf"], 0.5)["under"]


def test_skellam_and_hurdle_are_exact():
    lo, p = fs.skellam_pmf(1.3, 0.8)
    mean = sum((lo + i) * v for i, v in enumerate(p))
    var = sum((lo + i) ** 2 * v for i, v in enumerate(p)) - mean ** 2
    assert math.isclose(sum(p), 1, abs_tol=1e-12) and math.isclose(mean, 0.5, abs_tol=1e-9) and math.isclose(var, 2.1, abs_tol=1e-8)
    out = run("nhl", "penalty_minutes", 0.5)
    pr = out["prior"][0]
    exposures = [i["exposure"] for i in out["inputs"] if "exposure" in i["used_for"]]
    p0 = sum(1 - e * pr["shrunk_rate"] for e in exposures) / len(exposures)
    assert math.isclose(out["pmf"][0], p0, rel_tol=1e-9) and out["pmf_offset"] == 0
    assert math.isclose(out["outcome_probs"]["under"], p0, rel_tol=1e-9)
    assert {v for v, _ in pr["severity"]} == {2.0, 5.0}                # exact recorded values only, never minutes / 2
    assert out["pmf"][1] == 0 and out["pmf"][3] == 0


def test_combo_is_its_own_summed_series_not_a_convolution():
    out = run("cfb", "pass_rush_yds", 230.5)
    rows = {r["event_id"]: r for r in mine("cfb")}
    for i in out["inputs"]:
        st = rows[i["event_id"]]["stats"]
        assert i["value"] == st["pass_yds"] + st["rush_yds"] and i["exposure"] == st["pass_att"] + st["rush_att"]


def test_missing_is_never_zero_and_thin_data_is_refused():
    no_rush = [qb("p1", i, ry=None) for i in range(12)]
    assert run("cfb", "pass_rush_yds", 230.5, rows=no_rush)["status"] == "insufficient_history"
    assert run("cfb", "pass_yds", 224.5, rows=no_rush)["status"] == "ok"           # one component missing elsewhere only
    no_att = [qb("p1", i, pa=None) for i in range(12)]
    r = run("cfb", "pass_yds", 224.5, rows=no_att)
    assert r["status"] == "missing_exposure" and r["outcome_probs"] is None and r["version"] == fs.VERSION
    assert run("cfb", "pass_yds", 224.5, rows=mine("cfb", n=4))["status"] == "insufficient_history"
    assert run("nhl", "plus_minus", 0.5, population=pop("nhl")[:30])["status"] == "insufficient_population"
    neg = run("cfb", "rush_yds", 0.5, rows=[qb("p1", i, ry=-20, ra=3) for i in range(12)],
              population=[qb(f"q{j}", i, ry=-20, ra=3) for j in range(12) for i in range(8)])
    assert neg["status"] == "distribution_unsupported" and neg["detail"] == "non-positive mean"
    assert run("cfb", "pass_yds", -0.5)["detail"] == "negative line on a non-negative form"


def test_every_ns_base_3_gate_still_applies():
    late = fs.forecast_one(offer("cfb", "pass_yds", 224.5), ident("cfb"), mine("cfb"), pop("cfb"), forecast_at=START)
    assert late["status"] == "not_prospective" and late["version"] == fs.VERSION
    stale = dict(offer("cfb", "pass_yds", 224.5), observed_at="2026-11-19T00:00:00+00:00")
    assert fs.forecast_one(stale, ident("cfb"), mine("cfb"), pop("cfb"), forecast_at=AT)["status"] == "quote_stale"
    assert fs.forecast_one(offer("cfb", "pass_yds", 224.5), None, mine("cfb"), pop("cfb"), forecast_at=AT)["status"] \
        == "identity_unresolved"
    # a stat outside FORMS gets ns-base-3's own answer, re-stamped, never a new form
    assert run("cfb", "rec", 3.5)["status"] == "missing_exposure"
    assert run("cfb", "longest_rush", 20.5)["status"] == "distribution_unsupported"


def test_ns_base_3_is_untouched():
    assert fc.VERSION == proto.MODEL_VERSION and fc.ARTIFACT_SHA256 == proto.MODEL_ARTIFACT_SHA256
    for sport, stat, line in CASES:
        base = fc.forecast(offer(sport, stat, line), ident(sport), mine(sport), pop(sport), forecast_at=AT)
        assert base["status"] in fs.BASE_REFUSALS and base["version"] == fc.VERSION
    assert set(fs.FORMS["cfb"]) <= fc.UNSUPPORTED["cfb"] and set(fs.FORMS["nhl"]) == fc.UNSUPPORTED["nhl"]


def test_receipts_are_this_versions_own(tmp_path):
    path = tmp_path / fc.DB_NAME
    out = run("cfb", "pass_yds", 224.5)
    assert fs.capture(path, out, captured_at=AT) == "inserted"
    assert fs.capture(path, out, captured_at=AT) == "duplicate"
    with pytest.raises(ValueError):
        fc.capture(path, out, captured_at=AT)                  # ns-base-3 never stores another model's forecast
    base = fc.forecast(offer("nhl", "shots_on_goal", 2.5), ident("nhl"), [], [], forecast_at=AT)
    with pytest.raises(ValueError):
        fs.capture(path, base, captured_at=AT)
    import sqlite3
    con = sqlite3.connect(path)
    assert con.execute("SELECT version, status FROM forecasts").fetchall() == [(fs.VERSION, "ok")]
    con.close()


def test_policy_never_letters_an_ns_stats_forecast(tmp_path):
    """Even a passing NS-REL-3 artifact for exactly this cohort authorises ns-base-3 only."""
    import json
    c = {"sport": "cfb", "platform": "prizepicks", "variant": "standard", "stat": "pass_yds", "scope": "full_game",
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
    env = {nsp.ARTIFACT_ENV: str(art)}
    nsp._cache.update(key=None, doc=None, t=0.0)
    try:
        kw = dict(env=env, stat="pass_yds", scope="full_game")
        ok = nsp.grade("cfb", 0.7, 0.3, 0.0, ("over", "under"), "prizepicks", fc.VERSION,
                       model_artifact_sha256=fc.ARTIFACT_SHA256, **kw)
        assert ok["letters"] is True                                   # the artifact itself is a passing one
        for mv, sha in ((fs.VERSION, fs.ARTIFACT_SHA256), (fs.VERSION, fc.ARTIFACT_SHA256), (fc.VERSION, fs.ARTIFACT_SHA256)):
            g = nsp.grade("cfb", 0.7, 0.3, 0.0, ("over", "under"), "prizepicks", mv, model_artifact_sha256=sha, **kw)
            assert (g["letters"], g["letter"], g["stake_units"], g["slip_ok"], g["label"]) == \
                (False, None, 0.0, False, nsp.MEMBER_LABEL)
    finally:
        nsp._cache.update(key=None, doc=None, t=0.0)


def test_switch_is_off_unless_exactly_one():
    assert not fs.enabled({}) and not fs.enabled({fs.SWITCH: "0"}) and not fs.enabled({fs.SWITCH: "true"})
    assert fs.enabled({fs.SWITCH: "1"})

"""DOTA-REL-1 runner: selection, settlement, looks and the gate, on synthetic rows (no database, no sport code)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import dota_policy as dp, dota_release as dr

T0 = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
COHORT = "dota-lane-2+e1+f1"


def iso(d):
    return d.isoformat()


def leg_rows(i, start, *, platform="prizepicks", side="over", win=True, line=4.5, sides=("over", "under"), made_before=120,
             p=0.70, final_hour=True, state="observed", series=None, player=None, dltv_player=None):
    """One prop: a forecast made `made_before` min before start, its listing, a final-hour capture and a stored result."""
    made = start - timedelta(minutes=made_before)
    po, pu = (p, 1 - p) if side == "over" else (1 - p, p)
    series = series or f"s{i}"
    key = dict(platform=platform, event_id=f"e{i}", player_id=player or f"pl{i}", stat="kills", scope="maps_1_2")
    f = {"kind": "forecast", "forecast_id": f"f{i}-{platform}-{made_before}", "cohort": COHORT, "model_version": COHORT,
         "cohort_registered": True,
         **key, "offer_id": f"o{i}", "revision": "r", "line": line, "offered_sides": list(sides), "made_at": iso(made),
         "start_at": iso(start), "series_start_at": iso(start), "series_id": series, "dltv_player_id": dltv_player or f"d{i}",
         "inputs_ok": True, "p_over": po, "p_under": pu, "p_push": 0.0, "p_void": 0.05, "c1_mean": 4.67, "maps": 2,
         "team": None}
    rows = [f, {"kind": "observation", **key, "offer_id": f"o{i}", "observed_at": iso(made - timedelta(minutes=1)),
                "start_at": iso(start), "line": line, "offered_sides": list(sides)}]
    if final_hour:
        rows.append({"kind": "observation", **key, "offer_id": f"o{i}", "observed_at": iso(start - timedelta(minutes=10)),
                     "start_at": iso(start), "line": line, "offered_sides": list(sides)})
    hit_over = (side == "over") == win
    rows.append({"kind": "result", "series_id": series, "dltv_player_id": dltv_player or f"d{i}", "stat": "kills",
                 "scope": "maps_1_2", "state": state, "actual": (6 if hit_over else 3) if state == "observed" else None})
    return rows


@pytest.fixture(autouse=True)
def wall(monkeypatch):
    """The synthetic rows sit in the future of the real clock: the runner's wall clock is moved past them (a supplied --now may
    not be later than the wall clock). Tests that need a wall-clock look set it to their own time."""
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=400))


def strong(n, days=8):
    """n legs, calibrated at 70% on the picked side, half Over / half Under in blocks of ten (7 wins each)."""
    rows = []
    for i in range(n):
        start = T0 + timedelta(hours=days * 24 * i / n)
        rows += leg_rows(i, start, side="over" if (i // 10) % 2 == 0 else "under", win=i % 10 < 7)
    return rows


def test_a_cohort_is_judged_from_its_first_results_and_few_matches_do_not_pass(tmp_path, monkeypatch):
    """Owner 2026-12-22: no 7 days, no 500 legs. 200 legs in two days get their look; three matches get one too, and their
    interval, widened for three matches, does not pass."""
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=3))
    c = dr.run(strong(200, days=2), tmp_path / "a")["cohorts"][COHORT]
    assert c["look"] == 1 and [t["pass"] for t in c["thresholds"]][:3] == [True, True, True], c["thresholds"]
    few = [r for i in range(3) for r in leg_rows(i, T0 + timedelta(hours=i), win=True)]
    c = dr.run(few, tmp_path / "b")["cohorts"][COHORT]
    assert c["look"] == 1 and c["verdict"] == dr.NOT_PASSED
    assert next(t for t in c["thresholds"] if t["id"] == 3)["pass"] is False


def test_nothing_settled_is_not_evaluable(tmp_path):
    rows = [r for r in strong(20, days=1) if r["kind"] != "result"]
    s = dr.run(rows, tmp_path, now=iso(T0 + timedelta(days=3)))
    c = s["cohorts"][COHORT]
    assert c["verdict"] == dr.NOT_EVALUABLE and c["look"] is None
    doc = json.loads((tmp_path / c["file"]).read_text())
    assert doc["kind"] == "progress" and not {"pooled", "by", "all_lines_diagnostic", "void"} & set(doc)
    assert dp.status(doc, COHORT, {dp.PROMOTE_ENV: COHORT})["letters"] is False


def test_no_forecast_at_all_is_not_evaluable(tmp_path):
    obs = [r for r in leg_rows(1, T0) if r["kind"] == "observation"]
    s = dr.run(obs, tmp_path, now=iso(T0))
    assert s["verdict"] == dr.NOT_EVALUABLE and s["coverage"]["props_seen_30min_before_start"] == 1
    assert s["coverage"]["excluded"] == {"no_forecast_saved": 1}
    assert s["why"] == "no frozen pre-match forecast in the release rows"


def test_selects_last_eligible_forecast_30_min_before_start():
    start = T0
    rows = leg_rows(1, start, made_before=180, p=0.6) + leg_rows(1, start, made_before=45, p=0.8) \
        + leg_rows(1, start, made_before=20, p=0.9)                     # 20 min before: too late to be the scored one
    legs, _ = dr.select(rows)
    assert len(legs) == 1 and legs[0]["made_at"] == iso(start - timedelta(minutes=45)) and legs[0]["snapshots"] == 3


def test_forecast_after_start_or_series_start_is_ineligible():
    rows = leg_rows(1, T0, made_before=-5)
    legs, excl = dr.select(rows)
    assert not legs and excl == {"made_at_not_before_start": 1}
    rows = leg_rows(2, T0)
    rows[0]["series_start_at"] = iso(T0 - timedelta(hours=3))           # DLTV says it started before the forecast
    legs, excl = dr.select(rows)
    assert not legs and excl == {"made_at_not_before_series_start": 1}


def test_forecast_must_match_the_line_listed_at_made_at():
    rows = leg_rows(1, T0)                                               # forecast at T0-120 min for line 4.5
    moved = {**rows[1], "observed_at": iso(T0 - timedelta(minutes=120, seconds=30)), "line": 5.5}
    rows.append(moved)                                                   # the listing at made_at was 5.5, not 4.5
    legs, excl = dr.select(rows)
    assert not legs and excl == {"forecast_line_not_listed_at_made_at": 1}


def test_withdrawn_when_not_listed_in_final_hour():
    rows = leg_rows(1, T0, final_hour=False) + [{"kind": "capture", "platform": "prizepicks",
                                                  "observed_at": iso(T0 - timedelta(minutes=5))}]
    legs, _ = dr.select(rows)
    assert legs[0]["listing"] == "withdrawn"
    assert dr.settle(legs, rows)[0]["status_detail"] == "withdrawn"
    legs, _ = dr.select(leg_rows(2, T0, final_hour=False))               # no capture ran at all: unknown, not withdrawn
    assert legs[0]["listing"] == "no_capture_in_final_hour"


def test_push_and_void_kinds_stay_apart():
    rows = leg_rows(1, T0, line=4.0) + leg_rows(2, T0, state="void_map_not_played") + leg_rows(3, T0, state="dnp_or_standin") \
        + leg_rows(4, T0, state="pending") + leg_rows(5, T0)
    rows = [dict(r, actual=4) if r["kind"] == "result" and r["series_id"] == "s1" else r for r in rows]
    legs, _ = dr.select(rows)
    st = {x["series_id"]: x["status_detail"] for x in dr.settle(legs, rows)}
    assert st == {"s1": "push", "s2": "void_map_not_played", "s3": "dnp_or_standin", "s4": "pending", "s5": "win"}
    c = dr._counts(dr.settle(legs, rows))
    assert c["decided"] == 1 and c["push"] == 1 and c["void_map_not_played"] == 1 and c["dnp_or_standin"] == 1


def test_one_sided_line_is_scored_on_its_offered_side_only():
    rows = leg_rows(1, T0, side="under", sides=("over",), p=0.7, win=True)  # model leans Under, only Over is offered
    legs, _ = dr.select(rows)
    leg = dr.settle(legs, rows)[0]
    assert leg["side"] == "over" and leg["p"] == pytest.approx(0.3)
    assert leg["status_detail"] == "loss"                                    # actual 3 < 4.5: the Over lost


def test_cross_platform_same_line_counts_once_pooled():
    a = leg_rows(1, T0, platform="prizepicks", series="S", dltv_player="D", made_before=100)
    b = leg_rows(1, T0, platform="underdog", series="S", dltv_player="D", made_before=90)
    c = leg_rows(1, T0, platform="underdog", series="S", dltv_player="D", line=5.5, player="other")
    legs, _ = dr.select(a + b + c)
    pooled = dr.pooled(dr.settle(legs, a + b + c))
    assert len(legs) == 3 and len(pooled) == 2
    assert {(x["platform"], x["line"]) for x in pooled} == {("prizepicks", 4.5), ("underdog", 5.5)}


def test_unmatched_identity_is_never_scored():
    rows = leg_rows(1, T0)
    rows[0]["series_id"] = None
    legs, excl = dr.select(rows)
    assert not legs and excl == {"identity_unmatched": 1}


def test_look_passes_then_is_idempotent_and_authorises_only_with_owner_flag(tmp_path, monkeypatch):
    rows = strong(700)
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=9))   # a real (wall-clock) run: only such a look authorises
    now = None
    s = dr.run(rows, tmp_path, now=now)
    c = s["cohorts"][COHORT]
    assert c["look"] == 1, c["thresholds"]
    assert c["verdict"] == dp.ELIGIBLE, c["thresholds"]
    look = json.loads((tmp_path / c["file"]).read_text())
    assert look["kind"] == "look" and look["digest"] == dp.body_digest(look)
    assert look["pooled"]["c1"]["ci9875"][1] < 0 and "pooled" in look and "by" in look
    assert dp.status(look, COHORT, {})["letters"] is False                       # artifact alone
    assert dp.status(look, COHORT, {dp.PROMOTE_ENV: COHORT})["letters"] is True
    assert dp.grade(0.7, 0.3, 0.0, ("over", "under"), "prizepicks", COHORT, artifact=look,
                    env={dp.PROMOTE_ENV: COHORT})["letter"] is not None
    # re-running at the same count spends no look and never rewrites the look file
    before = (tmp_path / c["file"]).read_bytes()
    s2 = dr.run(rows, tmp_path, now=now)
    assert s2["cohorts"][COHORT]["look"] == 1 and len(json.loads((tmp_path / "looks.json").read_text())[COHORT]) == 1
    assert (tmp_path / c["file"]).read_bytes() == before


def test_over_only_lines_are_judged_on_the_side_they_have(tmp_path, monkeypatch):
    rows = []
    for i in range(700):                                                   # Underdog-style Over-only lines
        rows += leg_rows(i, T0 + timedelta(hours=8 * 24 * i / 700), sides=("over",), win=i % 10 < 7)
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=9))
    c = dr.run(rows, tmp_path)["cohorts"][COHORT]
    t5 = next(t for t in c["thresholds"] if t["id"] == 5)
    assert t5["pass"] is True and t5["value"]["sides"]["under"]["n"] == 0 and c["look"] == 1


def test_a_look_every_50_new_results_for_good(tmp_path, monkeypatch):
    rows = []
    for i in range(520):
        rows += leg_rows(i, T0 + timedelta(hours=8 * 24 * i / 520), sides=("over",), win=i % 10 < 7)
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=9))
    now = None
    assert dr.run(rows, tmp_path, now=now)["cohorts"][COHORT]["look"] == 1
    more = []
    for i in range(520, 550):
        more += leg_rows(i, T0 + timedelta(hours=8 * 24 * 519 / 520), sides=("over",), win=i % 10 < 7)
    c = dr.run(rows + more, tmp_path, now=now)["cohorts"][COHORT]
    assert c["look"] == 1 and "next look at 570" in json.loads((tmp_path / c["file"]).read_text())["note_look"]
    extra = []
    for i in range(550, 580):
        extra += leg_rows(i, T0 + timedelta(hours=8 * 24 * 519 / 520), sides=("over",), win=i % 10 < 7)
    assert dr.run(rows + more + extra, tmp_path, now=now)["cohorts"][COHORT]["look"] == 2


def test_cohorts_are_never_pooled(tmp_path):
    a = strong(20, days=1)
    b = [dict(r, cohort="other", model_version="other") if r["kind"] == "forecast" else r for r in strong(20, days=1)]
    b = [dict(r, forecast_id=r["forecast_id"] + "b") if r["kind"] == "forecast" else r for r in b]
    s = dr.run(a + b, tmp_path, now=iso(T0 + timedelta(days=2)))
    assert set(s["cohorts"]) == {COHORT, "other"}
    assert all(c["progress"]["forecast_snapshots"] == 20 for c in s["cohorts"].values())


def test_coverage_names_why_a_prop_has_no_leg(tmp_path):
    late = leg_rows(1, T0, made_before=10)                                 # listed 2 h out, forecast only 10 min before
    late.append({**late[1], "observed_at": iso(T0 - timedelta(hours=2))})
    fantasy = [dict(r, stat="fantasy_points") for r in leg_rows(2, T0) if r["kind"] == "observation"]
    plain = [r for r in leg_rows(3, T0) if r["kind"] == "observation"]
    refused = [r for r in leg_rows(4, T0) if r["kind"] == "observation"] + [
        {"kind": "refusal", "platform": "prizepicks", "event_id": "e4", "player_id": "pl4", "stat": "kills",
         "scope": "maps_1_2", "reason": "identity_unmatched"}]
    s = dr.run(late + fantasy + plain + refused, tmp_path, now=iso(T0))
    assert s["coverage"]["excluded"] == {"no_eligible_forecast_30min_before_start": 1, "unsupported_stat": 1,
                                         "no_forecast_saved": 1, "identity_unmatched": 1}


def test_unregistered_cohort_never_reaches_a_look(tmp_path):
    rows = [dict(r, cohort_registered=False) if r["kind"] == "forecast" else r for r in strong(700)]
    c = dr.run(rows, tmp_path, now=iso(T0 + timedelta(days=9)))["cohorts"][COHORT]
    assert c["verdict"] == dr.NOT_EVALUABLE and c["look"] is None and "registered model version" in c["why"]
    assert not (tmp_path / "looks.json").exists()


def test_threshold_3_fails_when_any_decided_leg_lacks_c1(tmp_path, monkeypatch):
    rows = strong(700)
    first = next(r for r in rows if r["kind"] == "forecast")
    first["c1_mean"] = None
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=9))
    c = dr.run(rows, tmp_path)["cohorts"][COHORT]
    t3 = next(t for t in c["thresholds"] if t["id"] == 3)
    assert t3["pass"] is False and t3["value"]["legs_with_c1"] == 699 and t3["value"]["decided_legs"] == 700
    assert c["verdict"] == dr.NOT_PASSED


def test_observation_with_unknown_sides_compares_the_line_only():
    rows = leg_rows(1, T0)
    rows[1]["offered_sides"] = None
    rows[2]["offered_sides"] = None
    legs, excl = dr.select(rows)
    assert len(legs) == 1 and legs[0]["listing"] == "listed"


# ------------------------------------------------------------------------------------------- review fixes (dota-grading-1203)

def test_a_supplied_clock_never_takes_a_look(tmp_path):
    """Days run to the newest timestamp in the rows, a --now later than the wall clock is refused, and a supplied clock is
    stamped into the look (dota_policy refuses it)."""
    rows = strong(600, days=2)
    c = dr.run(rows, tmp_path, now=iso(T0 + timedelta(days=30)))["cohorts"][COHORT]
    assert c["look"] is None and c["thresholds"][0]["value"] < 3
    assert not (tmp_path / "looks.json").exists()
    with pytest.raises(ValueError):
        dr.run(rows, tmp_path, now=iso(T0 + timedelta(days=500)))
    s = dr.run(strong(700), tmp_path / "b", now=iso(T0 + timedelta(days=9)))
    c = s["cohorts"][COHORT]
    prev = json.loads((tmp_path / "b" / c["file"]).read_text())
    assert c["look"] is None and c["file"].endswith("_preview.json") and not (tmp_path / "b" / "looks.json").exists()
    assert prev["kind"] == "preview" and prev["now_source"] == "supplied" and prev["digest"] == dp.body_digest(prev)
    assert dp.status(prev, COHORT, {dp.PROMOTE_ENV: COHORT})["letters"] is False
    # the same rows on the wall clock then take look 1 (the preview spent nothing)
    import gradecore.dota_release as mod
    mod_wall = mod._wall
    try:
        mod._wall = lambda: T0 + timedelta(days=9)
        assert dr.run(strong(700), tmp_path / "b")["cohorts"][COHORT]["look"] == 1
    finally:
        mod._wall = mod_wall


def test_a_row_without_a_timestamp_is_left_out_and_counted(tmp_path):
    rows = strong(20, days=1)
    bad = dict(next(r for r in rows if r["kind"] == "forecast"), forecast_id="bad", start_at=None)
    s = dr.run(rows + [bad], tmp_path, now=iso(T0 + timedelta(days=2)))
    assert s["rows_left_out_without_timestamp"] == {"forecast": 1}
    assert s["cohorts"][COHORT]["progress"]["forecast_snapshots"] == 20


def test_a_lost_ledger_never_respends_or_crashes(tmp_path, monkeypatch):
    rows = strong(700)
    monkeypatch.setattr(dr, "_wall", lambda: T0 + timedelta(days=9))
    c = dr.run(rows, tmp_path)["cohorts"][COHORT]
    assert c["look"] == 1
    (tmp_path / "looks.json").unlink()                                    # the ledger is lost, look file 1 stays
    c2 = dr.run(rows, tmp_path)["cohorts"][COHORT]
    assert c2["look"] == 1 and [x["look"] for x in c2["looks"]] == [1]   # rebuilt from the file, no FileExistsError
    assert json.loads((tmp_path / "looks.json").read_text())[COHORT][0]["file"] == c["file"]
    # an edited look file is unreadable evidence: the cohort stops for owner review, no new look is taken
    p = tmp_path / c["file"]
    p.write_text(p.read_text().replace('"look": 1', '"look": 1, "x": 1', 1))
    (tmp_path / "looks.json").unlink()
    c3 = dr.run(rows, tmp_path)["cohorts"][COHORT]
    assert c3["verdict"] == dr.NOT_EVALUABLE and "owner review" in c3["why"]


def test_revision_and_rescheduled_start_follow_the_capture():
    rows = leg_rows(1, T0)
    rows[0]["revision"] = "r1"
    rows[1]["revision"] = "r2"                                             # the listing at made_at was another revision
    legs, excl = dr.select(rows)
    assert legs == [] and excl == {"forecast_line_not_listed_at_made_at": 1}
    rows = leg_rows(2, T0, made_before=100, final_hour=False)
    later = T0 + timedelta(hours=3)                                        # rescheduled: the latest capture says 3 h later
    rows.append({**rows[1], "observed_at": iso(T0 - timedelta(minutes=90)), "start_at": iso(later)})
    rows.append({**rows[1], "observed_at": iso(later - timedelta(minutes=20)), "start_at": iso(later)})
    for r in rows:
        if r["kind"] == "forecast":
            r["series_start_at"] = iso(later)
    legs, _ = dr.select(rows)
    assert len(legs) == 1 and legs[0]["listing"] == "listed"              # the final hour is the NEW start's final hour


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")

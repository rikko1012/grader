"""The neutral-opponent experiment is independent and never fills a normal replay."""

import copy
import json
from pathlib import Path

import pytest
import perf_shadow as fh
from forecast_feedback import cs2_new_opponent as m, cs2_opening as previous, opportunity as op
from tests.test_cs2_opening_1214 import example, run, READ, NOW


def fixture(stat="kills", line=14.5):
    x = example(stat=stat, line=line)
    x["next_match"]["opponent"] = "New Club Academy"
    saved = x["_fh1"]
    r = saved["rec"]
    h = fh.unpack(saved["bodies"][r["inputs_sha"]][1])
    h["opponent"] = "New Club Academy"
    h["opp"] = dict(id=None, live_id=None, live=[], extra=[], live_source="live cache")
    r["n0_check"].update(player_read_consistent=True, opp_read_consistent=True, published_reproduced=True)
    r["adds"]["opp_maps"] = 0
    r["read_at"].update(opp=None, live_opp=READ, live_player=READ)
    live, all_history = fh.project_arm("live", h), fh.project_arm("fh1", h)
    x["grader_inputs"]["perf"] = live
    x["grade"]["lambda_final"] = r["published"]["lambda"] = round(live["lambda"], 2)
    r["fh1"]["lambda_perf"] = all_history["lambda"]
    replace(x, h)
    return x


def replace(x, h):
    saved = x["_fh1"]
    key = fh.sha(h)
    saved["rec"]["inputs_sha"] = key
    saved["bodies"] = {key: ("snapshot", fh.pack(h))}


def apply(x):
    before = copy.deepcopy(x)
    q = run(x)
    seeds = copy.deepcopy(q)
    m.extend(q, 0, x, "control")
    assert x == before and q[:2] == seeds
    return q[2:]


@pytest.mark.parametrize("stat", ["kills", "hs"])
def test_distinct_future_arms_preserve_original_no_coverage(stat):
    doc = json.loads((Path(__file__).resolve().parents[1] / "gradecore/cs2_new_opponent_1215.json").read_text())
    assert op.digest(doc) == m.PROTOCOL and doc["registered"] == m.REGISTERED
    x = fixture(stat, 14)
    original = run(x)
    assert len(original) == 2 and all(y["candidate"] is None for y in original)
    independent, market = apply(x)
    assert len({op.identity(i) for i in original + [independent, market]}) == 4
    assert independent["ref"] == market["ref"] == original[0]["ref"]
    for i in (independent, market):
        assert (
            i["candidate"] > 0 and i["evidence"]["opponent_maps"] == 0 and i["evidence"]["opponent_factor"] == 1
        )
        assert 0 < i["raw_candidate_push"] < 1 and 0 < i["raw_candidate_over"] < 1
    assert independent["evidence"].get("market") is None
    assert market["evidence"]["market"] == "thunderpick" and market["candidate"] != independent["candidate"]
    other = apply(fixture(stat, 8.5))
    assert all(a["candidate"] == b["candidate"] for a, b in zip(other, [independent, market]))
    assert not apply(example(stat))


@pytest.mark.parametrize(
    "issue", ["future", "stale", "missing", "multi", "source", "canonical_start", "odds_mismatch"]
)
def test_wrong_quote_does_not_remove_player_estimate(issue):
    x = fixture()
    gi = x["grader_inputs"]
    pv = gi["odds_provenance"]
    if issue == "future":
        pv["selected_at"] = "2026-12-17T05:10:01Z"
    elif issue == "stale":
        pv["quote_age_s"] = 1801
    elif issue == "missing":
        gi.pop("p_team_market")
    elif issue == "multi":
        pv["series_format"] = "bo3"
    elif issue == "source":
        pv["source"] = "unknown"
    elif issue == "odds_mismatch":
        pv["p_opp"] = 0.9
    else:
        pv[issue] = NOW
    x["_fh1"]["rec"]["gi_sha"] = fh.sha({k: v for k, v in gi.items() if k != "perf"})
    a, b = apply(x)
    assert a["candidate"] > 0 and b["candidate"] is None and b["missing"] == "no_fresh_bo1_price"


@pytest.mark.parametrize(
    "issue",
    [
        "freshness",
        "player",
        "club",
        "team_id",
        "history",
        "missing_clock",
        "stale_clock",
        "future_read",
        "body",
        "gi",
        "odds_time",
        "pub",
        "opponent_known",
        "mismatch",
        "lookup",
        "role",
        "scope",
        "side",
        "standin",
        "evidence",
    ],
)
def test_no_fallback_for_uncertain_identity_or_corrupt_snapshot(issue):
    x = fixture()
    r = x["_fh1"]["rec"]
    h = fh.unpack(x["_fh1"]["bodies"][r["inputs_sha"]][1])
    if issue == "freshness":
        r["computed_at"] = "2026-12-17T05:05:00Z"
    if issue == "player":
        x["player_block"]["player"]["id"] = 1
    if issue == "club":
        x["next_match"]["opponent"] = "New Club"
    if issue == "team_id":
        h["opp"]["id"] = 4
    if issue == "history":
        h["opp"]["extra"] = [[732133, 30, 25]]
    if issue == "missing_clock":
        r["read_at"]["live_opp"] = None
    if issue == "stale_clock":
        r["read_at"]["live_opp"] = "2026-12-16T05:09:30Z"
    if issue == "future_read":
        r["read_at"]["player"] = NOW
    if issue == "gi":
        r["gi_sha"] = "x"
    if issue == "odds_time":
        x["book"]["quote"]["board_at"] = "2026-12-17T05:15:01Z"
    if issue == "pub":
        r["published"]["lambda"] = 7
    if issue == "opponent_known":
        r["read_at"]["opp"] = READ
    if issue == "mismatch":
        x["next_match"]["hltv_match"] = 1893
    if issue == "lookup":
        h["opp"]["live_source"] = "unknown"
    if issue == "role":
        x["grader_inputs"]["is_standin"] = True
    if issue == "scope":
        x["grade"]["scope"] = "12"
    if issue == "side":
        x["book"]["quote"]["under_available"] = False
    if issue == "standin":
        h["player"]["live_id"] = [7654, 2]
    if issue == "evidence":
        r["n0_check"]["opp_read_consistent"] = False
    replace(x, h)
    if issue == "body":
        x["_fh1"]["bodies"][r["inputs_sha"]] = ("snapshot", b"invalid")
    assert not apply(x)


def test_prior_and_switches_cannot_reuse_or_change_queue(monkeypatch):
    x = fixture()
    q = run(x)
    before = copy.deepcopy(q)
    m.extend(q, 2, x, "control")
    assert q == before
    m.extend(q, 0, x, "wrong-version")
    assert q == before
    monkeypatch.setenv("SCOUT_CS2_NEW_OPP_TRIAL", "0")
    assert not apply(x)
    monkeypatch.setenv("SCOUT_CS2_NEW_OPP_TRIAL", "1")
    monkeypatch.setattr(m, "REGISTERED", NOW)
    assert not apply(x)
    assert len(previous.predict(x, dict(state="GRADE"), "control", NOW, "hltv:123")) == 2

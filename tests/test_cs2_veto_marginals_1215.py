"""Checks for the observed seven-map producer defect and independent arm identities."""

import copy
import json
from pathlib import Path
import random

import pytest
import veto_serve as vs
from forecast_feedback import cs2_veto_marginals as m, opportunity as op, esports_single as single
from tests import test_cs2_rounds_1214 as c

MAPS = ["ancient", "anubis", "cache", "dust2", "inferno", "mirage", "nuke"]
SLOTS = [
    dict(zip(MAPS, v))
    for v in ((0.10, 0.08, 0.08, 0.18, 0.10, 0.34, 0.12), (0.15, 0.19, 0.1, 0.15, 0.18, 0.14, 0.09))
]
HEARD = "2026-12-17T04:59:00Z"


def native(stat="kills", one=False):
    r = c.sample(stat)
    g, gi = r["grade"], r["grader_inputs"]
    if stat == "hs":
        g.update(
            line=12,
            lambda_final=12.4,
            probs_raw=dict(over=0.45, under=0.45, push=0.1),
            dist=dict(kind="hs_bb", scope="12", lam_kills=31, c=1.1),
        )
        gi["line"] = 12
    else:
        g.update(probs_raw=dict(over=0.94, under=0.06, push=0), dist=dict(kind="normal", sd=1))
    gi["map_probs"] = [
        {"de_" + k: round(round(0.5 * p + 0.5 / (7 - i), 4), 3) for k, p in x.items()}
        for i, x in enumerate(SLOTS)
    ]
    r["player_block"]["map_prediction"] = dict(
        source="HLTV vetoes", map1=gi["map_probs"][0], map2=gi["map_probs"][1]
    )
    if one:
        r["book"].update(book="underdog", market_id="ud:1")
        r["book"]["quote"].update(under_available=False, payout_over="1")
    return r


def record():
    return dict(
        pre_start=True,
        state="pending",
        version=m.VETO,
        logged_at=HEARD,
        id="ca35d4fe99011234",
        inputs=dict(match_id="hltv:123", match_start=c.LOCK, format="bo3", pool=MAPS),
        output=dict(maps=dict(map1=dict(SLOTS[0]), map2=dict(SLOTS[1]), decider={"no_weight": 1.0})),
    )


def seed(r):
    return c.p(r) or single.cs_prediction(r, dict(state="GRADE"), "model", c.T, "hltv:123")


def run(r, s=None):
    s = seed(r) if s is None else s
    old = copy.deepcopy((r, s))
    rows = []
    m.collect(rows, r, s, "model")
    assert (r, s) == old
    return rows


@pytest.fixture
def cached(monkeypatch):
    d = vs._slot_receipt(record(), HEARD)
    monkeypatch.setitem(vs._STORE, "hltv:123", dict(research_positions=d))
    return d


def test_registration():
    d = json.loads(
        (Path(__file__).parents[1] / "gradecore/cs2_veto_marginals_1215.json").read_text(encoding="utf8")
    )
    assert d["registered"] == m.REGISTERED and op.digest(d) == m.PROTOCOL
    assert vs.vm.version() == m.VETO


def test_producer_is_repaired_without_changing_pinned_hltv(monkeypatch):
    import hltv

    class Conn:
        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def close(self):
            pass

    monkeypatch.setattr(hltv, "_connect", Conn)
    hist = dict(n=20, ban1={"mirage": 5}, ban2={"nuke": 2}, pick={"dust2": 14})
    monkeypatch.setattr(hltv, "_team_history", lambda *_: hist)
    r = native()
    case = hltv._predict_maps("red", "blue", "2026-12-12", MAPS, 4000, 7, random, set(MAPS))

    def slot(k):
        return {"de_" + m: round(v, 3) for m, v in case[k].items()}

    p = slot("map1"), slot("map2")
    r["grader_inputs"]["map_probs"] = p
    f = r["player_block"]["map_prediction"]
    f.update(map1=p[0], map2=p[1])
    assert 1.078 < sum(p[1].values()) < 1.09
    assert c.p(r)["evidence"]["map_basis"] == "unavailable"
    pair, facts = m.repaired(r["grader_inputs"], f)
    for i, values in enumerate(pair):
        assert sum(values.values()) == pytest.approx(1, abs=0.0039)
        for k in MAPS:
            assert values["de_" + k] == pytest.approx(
                0.5 / 7 + 0.5 * case["raw"]["map" + str(i + 1)].get(k, 0), abs=m.TOL
            )
    assert facts["second_total"] > 1.07


@pytest.mark.parametrize("stat", ["kills", "hs"])
@pytest.mark.parametrize("one", [False, True])
def test_both_arms_unchanged_control_and_independent_identity(stat, one, cached):
    r = native(stat, one)
    s = seed(r)
    assert s["evidence"]["map_basis"] == "unavailable"
    rows = run(r, s)
    assert len(rows) == 2 and len({op.identity(k) for k in [s] + rows}) == 3
    for x in rows:
        assert all(
            x[k] == s[k]
            for k in (*op.IDENTITY, "line", "ref", "baseline", "quote_at", "locator", "sides_offered")
        )
        f = x["evidence"]
        assert f["map_basis"] == "predicted" and 0 < f["map_support"] < 0.9 and f["registration"] == m.PROTOCOL
        assert f["expected_rounds"] == s["evidence"]["expected_rounds"] and f["market"] == "thunderpick"
        assert x["candidate"] != s["candidate"]
        if one:
            assert single.valid(x) and "raw_candidate_over" not in x
        elif stat == "kills":
            assert x["raw_candidate_over"] == 0.78 and x["raw_candidate_push"] == 0
        else:
            assert 0 < x["raw_candidate_push"] < 1 and f["hs_support"] > 0
    assert rows[0]["evidence"]["source"] == "hltv-seven"
    assert rows[1]["evidence"]["record"] == cached["id"]
    assert rows[0]["candidate"] != rows[1]["candidate"]


@pytest.mark.parametrize(
    "case",
    [
        "total",
        "first",
        "floor",
        "impossible",
        "six",
        "source",
        "stale",
        "mismatch",
        "nan",
        "boolean",
        "duplicate",
        "unrelated",
    ],
)
def test_never_treat_arbitrary_invalid_mass_as_flat_prior_error(case, cached):
    r = native()
    a, b = r["grader_inputs"]["map_probs"]
    f = r["player_block"]["map_prediction"]
    if case == "total":
        b["de_nuke"] -= 0.012
    elif case == "first":
        a["de_inferno"] += 0.03
    elif case == "floor":
        b["de_nuke"] -= 0.07
        b["de_anubis"] += 0.07
    elif case == "impossible":
        a.update({k: 0.071 for k in a})
        a["de_mirage"] = 0.574
    elif case == "six":
        del b["de_nuke"]
    elif case == "source":
        f["source"] = "another provider"
    elif case == "stale":
        f["map1"] = dict(a, de_mirage=0.1)
    elif case == "mismatch":
        b["de_train"] = b.pop("de_nuke")
    elif case == "nan":
        b["de_nuke"] = float("nan")
    elif case == "boolean":
        b["de_nuke"] = True
    elif case == "duplicate":
        b["mirage"] = b.pop("de_nuke")
    else:
        b["de_nuke"] = 0.12823
    assert m.repaired(r["grader_inputs"], f) is None


@pytest.mark.parametrize(
    "bad",
    [
        "id",
        "wrong_event",
        "stale",
        "generated_late",
        "late",
        "schedule",
        "pool",
        "version",
        "truncated",
        "duplicate",
        "decider",
        "mass",
        "banned",
    ],
)
def test_positions_fail_closed_without_losing_the_other_arm(cached, bad):
    a, b = cached["slots"]
    if bad == "id":
        cached["id"] = ""
    elif bad == "wrong_event":
        cached["event"] = "hltv:1"
    elif bad == "stale":
        cached["generated"] = "2026-12-16T04:59:59Z"
    elif bad == "generated_late":
        cached["generated"] = c.T
    elif bad == "late":
        cached["seen"] = c.LOCK
    elif bad == "schedule":
        cached["start"] = c.T
    elif bad == "pool":
        cached["pool"] = tuple(MAPS[:-1] + ["train"])
    elif bad == "version":
        cached["version"] = "veto-drift"
    elif bad == "truncated":
        a.pop("nuke")
    elif bad == "duplicate":
        b["de_ancient"] = b.pop("cache")
    elif bad == "decider":
        cached["slots"] = (a, b, {"dust2": 1})
    elif bad == "mass":
        b["nuke"] += 0.01
    else:
        a["mirage"] = 0.91
        a["nuke"] = -0.45
    rows = run(native())
    assert len(rows) == 1 and rows[0]["evidence"]["source"] == "hltv-seven"


def test_positions_only_when_prediction_is_before_action_and_complete(cached):
    rec = record()
    for extra in [dict(state="partial"), dict(state="confirmed"), dict(pre_start=False)]:
        assert vs._slot_receipt(dict(rec, **extra), HEARD) is None
    for x in (dict(known_problem=True), dict(known_actions=[1]), dict(format="bo1")):
        assert vs._slot_receipt(dict(rec, inputs=dict(rec["inputs"], **x)), HEARD) is None
    r = native()
    del r["grader_inputs"]["map_probs"]
    rows = run(r)
    assert len(rows) == 1 and rows[0]["evidence"]["source"] == m.VETO


@pytest.mark.parametrize(
    "bad",
    [
        "before",
        "duplicate",
        "model",
        "market",
        "player",
        "map1",
        "no_rates",
        "line",
        "listed",
        "confirmed",
        "quote",
        "price_source",
        "off",
    ],
)
def test_eligibility(bad, cached, monkeypatch):
    r = native()
    s = seed(r)
    if bad == "before":
        s["known"] = s["baseline_at"] = "2026-12-15T00:00:00Z"
    elif bad == "duplicate":
        s["issued"] = c.T
    elif bad == "model":
        s["version"] = "drift"
    elif bad == "market":
        r["book"]["market_id"] = "pp:3"
    elif bad == "player":
        r["player_block"]["player"]["id"] = 555
    elif bad == "map1":
        s["period"] = "map1"
    elif bad == "no_rates":
        r["grader_inputs"]["map_stats"] = {"de_missing": {}}
    elif bad == "line":
        r["grade"]["line"] = 31.5
    elif bad == "listed":
        r["next_match"]["start"] = c.T
    elif bad == "confirmed":
        r["next_match"]["maps"] = ["de_mirage"]
    elif bad == "quote":
        r["book"]["quote"]["over_available"] = False
    elif bad == "price_source":
        s["candidate_version"] = "wrong"
    elif bad == "off":
        monkeypatch.setenv("SCOUT_CS2_POSITION_TRIAL", "0")
    assert run(r, s) == []


def test_no_stale_price_or_unpriced_one_side_and_no_decider_weight(cached):
    r = native()
    r["odds"]["provenance"]["retrieved_at"] = "2026-12-16T04:59:59Z"
    assert all(x["evidence"]["market"] is None for x in run(r))
    assert run(r)[1]["evidence"]["map_support"] == pytest.approx((0.34 + 0.14 + 0.12 + 0.09) / 2)

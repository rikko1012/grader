"""Integrated synthetic receipts, legal game paths, clocks, isolation and resolution keys."""

import hashlib
import json
import math
import zlib
from copy import deepcopy
from datetime import date
from pathlib import Path

import numpy as np
import pytest

import cm1
import cm2
import perf
from forecast_feedback import cs2_score_mixture as trial
from forecast_feedback import opportunity as op

START = "2026-12-16T12:00:00Z"
MADE = "2026-12-16T09:00:00.670Z"
READ = "2026-12-16T08:59:20Z"
SELECTED = "2026-12-16T08:59:40.123Z"
CHECKED = "2026-12-16T09:00:00.650Z"
EVENT = "hltv:1234"


@pytest.fixture(autouse=True)
def local(monkeypatch):
    for k in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_CS2",
        "SCOUT_OPPORTUNITY_PROBABILITIES",
    ):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    monkeypatch.setattr(op, "MIN_FREE", 1)


def fixture(stat="kills", source="thunderpick", line=None):
    if line is None:
        line = 31.5 if stat == "kills" else 16
    player = 22
    prior = {
        "k": 900.0,
        "r": 1350.0,
        "ke": 800.0,
        "re": 1210.0,
        "hk": 460.0,
        "hkk": 900.0,
        "maps": 130,
        "ka": 899.0,
        "ck": 4650.0,
        "cr": 1415.0,
        "t1r": 1705.0,
        "t1w": 78.0,
        "t2r": 1630.0,
        "t2w": 73.0,
        "dup": 1.002,
        "elo_own": 1471.0,
        "elo_opp": 1504.0,
        "lan": False,
        "day": date(2026, 12, 16).toordinal(),
        "refit": "2026-12-14",
    }
    values = cm1.features(prior)
    fit = cm2.forecast(values, line)
    k = fit["lambda"]
    sd = fit["sd"]
    share = cm1.hs_ratio(prior)
    cm = {
        "model": cm2.VERSION,
        "features": values,
        "inputs": prior,
        "tables_sha": "a" * 16,
        "artifact_sha": cm2.ARTIFACT_SHA,
        "sd": sd,
    }
    cm["lambda"] = k
    pf = {
        "version": "perf-cm2",
        "cm2_live": cm,
        "hltv_player_ids": [player],
        "maps": 2,
        "sd": sd,
        "lambda_kills": k,
        "hs_per_kill": share,
        "spread_c_kills": cm2.FIT["spread_c"],
    }
    if stat == "kills":
        pf["lambda"] = mean = k
        probs = tuple(fit[x] for x in ("p_over_raw", "p_under_raw", "p_push_raw"))
        dist = {"kind": "normal", "lam": round(k, 4), "sd": round(sd, 4)}
    else:
        pf["lambda"] = k * share
        pmf = perf.hs_pmf(k, "12", share, c=cm2.FIT["spread_c"])
        mean = sum(i * v for i, v in pmf.items())
        probs = perf.hs_probs(k, "12", share, line, c=cm2.FIT["spread_c"])
        dist = {"kind": "hs_bb", "lam_kills": k, "hs_per_kill": share, "scope": "12", "c": cm2.FIT["spread_c"]}
    g = {
        "projection_source": "perf-cm2",
        "lambda_final": round(mean, 2),
        "prop": stat,
        "line": line,
        "scope": "12",
        "dist": dist,
        "line_type": "standard",
        "probs_raw": dict(zip(("over", "under", "push"), (round(v, 4) for v in probs))),
    }
    pv = {
        "source": source,
        "selected": source,
        "sig": "sig",
        "p_team": 0.6,
        "blip": False,
        "selected_at": SELECTED,
        "retrieved_at": READ,
        "quote_age_s": 20.123,
        "mapping_rev": "r",
        "query": {"team": "Red", "opponent": "Blue", "bo": 3, "start": START},
    }
    if source == "thunderpick":
        pv.update(
            scope="series winner",
            market="Match Winner",
            series_format="bo3",
            draws_possible=False,
            availability="current",
            match_id=EVENT,
            canonical_start=START,
            start_utc_from_source=START,
            market_id="event-level main market",
            fixture_id=None,
            url_id="780",
            source_event_id="thunderpick:url:780",
            team_is_a=True,
            flipped=False,
            source_team1="Red",
            source_team2="Blue",
            odds_team=1.6,
            odds_opp=2.4,
            p_opp=0.4,
        )
    else:
        pv.update(
            market="series winner (moneyline)",
            title="Red vs Blue (BO3)",
            event_slug="red-blue",
            market_id="9000",
            condition_id="abc",
            price_source="midpoint",
            team_outcome="Red",
            opp_outcome="Blue",
            outcomes=["Blue", "Red"],
            outcome_prices=["0.4", "0.6"],
            best_bid=0.39,
            best_ask=0.41,
            start=START,
        )
    check = {
        "result": "confirmed",
        "used_sig": "sig",
        "found_sig": "sig",
        "used_selected": source,
        "found_selected": source,
        "checked_at": CHECKED,
        "retrieved_at": READ,
        "transient": False,
        "blip": False,
    }
    gi = {
        "prop": stat,
        "scope": "12",
        "bo": 3,
        "line": line,
        "line_type": "standard",
        "sniping": 0,
        "perf": pf,
        "odds_provenance": pv,
        "odds_check": check,
        "p_team_market": 0.6,
        "mapping_rev": "r",
        "environment": {"tonight": "online"},
    }
    anchor = {
        "book": "prizepicks",
        "source_id": "pp:772",
        "market_id": "772",
        "market_type": "standard",
        "line": line,
        "feed_state": "ok",
        "over_offered": True,
        "under_offered": True,
        "observed_at": READ,
    }
    q = {
        "feed_odds_type": "standard",
        "over_available": True,
        "under_available": True,
        "board_at": READ,
        "anchors": {"target": anchor},
    }
    res = {
        "grade": g,
        "grader_inputs": gi,
        "player_block": {"player": {"id": player}, "playing_for": "Red"},
        "book": {"book": "prizepicks", "odds_type": "standard", "market_id": "772", "start": START, "quote": q},
        "next_match": {"start": START, "opponent": "Blue", "hltv_match": 1234, "bo": 3},
        "odds": {"provenance": pv},
    }
    return res


def prepare(res, at=MADE):
    return trial.prepare(res, {"state": "GRADE"}, "active123", at, EVENT)


def test_protocol_match_and_no_candidate_dependency():
    path = Path(trial.__file__).parent.parent / "docs" / "cs2-score-mixture-1215.md"
    assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == trial.PROTOCOL
    assert trial.version().startswith("cs2-score-mixture-1@")
    assert "cs2_rounds" not in Path(trial.__file__).read_text()


@pytest.mark.parametrize("q", [0.001, 0.07, 0.33, 0.5, 0.70, 0.99, 0.999])
def test_exact_score_paths_and_reference(q):
    rows, mean, var, rounds, ot, p = trial._race(q)
    assert sum(x for w, l, x in rows if w > l) == pytest.approx(q, abs=1.2e-12)
    assert all(
        (max(w, l) == 13 and min(w, l) <= 11)
        or (max(w, l) >= 16 and (max(w, l) - 16) % 3 == 0 and 2 <= abs(w - l) <= 4)
        for w, l, _ in rows
    )
    assert all(v >= 0 for _, _, v in rows)
    assert trial._map_win(p) == pytest.approx(q, abs=1e-12)
    assert sum(v for w, l, v in rows if w + l > 24) == pytest.approx(ot, abs=1.2e-12)
    assert trial._race(1 - q)[3] == pytest.approx(rounds, abs=1e-9)
    assert math.fsum(v for w, l, v in trial._two_maps(q)) == pytest.approx(1)
    k, v = 31.0, 67.0
    _, residual, r = trial._kills(k, v, q, q)
    assert r * mean * 2 == pytest.approx(k)
    assert residual + r * r * 2 * var == pytest.approx(v)


def test_same_duration_different_direction():
    a, b = trial._race(0.25), trial._race(0.75)
    assert a[3] == pytest.approx(b[3]) and a[1] < b[1]
    assert trial._inverse(lambda q: q * q * (3 - 2 * q), 0.84375) == pytest.approx(0.75)
    lower = trial._forecast((31, 67, 0.5, None, 0.25), 31)
    upper = trial._forecast((31, 67, 0.5, None, 0.75), 31)
    assert upper[0] > lower[0] and upper[1][0] > lower[1][0]
    assert upper[1][2] > 0 and sum(upper[1]) == pytest.approx(1)
    assert trial._forecast((31, 67, 0.5, None, 0.75), 31.5)[1][2] == 0


def test_cdf_accuracy_and_conditional_headshots():
    x = np.linspace(-9, 9, 85214)
    direct = np.asarray([0.5 + 0.5 * math.erf(z / math.sqrt(2)) for z in x])
    assert np.max(np.abs(trial._normal(x.copy()) - direct)) < 1.31e-13
    for p in (0.02, 0.28, 0.51, 0.94):
        pmf = trial._conditional_hs([0.0, 0.0, 0.0, 1.0], p)
        assert len(pmf) == 4 and trial._mean(pmf) == pytest.approx(3 * p)
        q = trial._heads(31, 67, 0.5, 0.72, p)
        k = trial._kills(31, 67, 0.5, 0.72)[0]
        assert len(q) <= len(k) and trial._mean(q) == pytest.approx(p * trial._mean(k))
        assert min(q) >= 0 and math.fsum(q) == pytest.approx(1.0)


@pytest.mark.parametrize("stat", ["kills", "hs"])
@pytest.mark.parametrize("source", ["thunderpick", "polymarket"])
def test_matched_source_and_no_mutation(stat, source):
    res = fixture(stat, source)
    before = deepcopy(res)
    item = prepare(res)
    assert item[1] is not None, item[0].get("missing")
    row = trial.complete(item)
    cm3 = deepcopy(res)                                                 # the same projection with cm-3's chance step
    cm3["grade"]["projection_source"] = cm3["grader_inputs"]["perf"]["version"] = "perf-cm3"
    cm3["grade"]["dist"]["log_odds"] = [0.72538, 0.0]
    assert trial.complete(prepare(cm3))["candidate"] == row["candidate"]
    assert row["candidate"] > 0 and not row.get("tail_missing") and row["tail_method"] == "score_mixture_mr12"
    ev = row["evidence"]
    assert ev["series_win"] == 0.6 and 0.5 < ev["map_win"] < 0.6 and ev["source"] == source
    assert sum(ev["raw_triple"]) == pytest.approx(1.0)
    assert row["raw_candidate_push"] > 0 if stat == "hs" else row["raw_candidate_push"] == 0
    assert row["locator"] == [
        "hltv-1234",
        "prizepicks",
        "772",
        "22",
        stat,
        res["grade"]["line"],
        EVENT,
        op.ts(START),
    ]
    assert before == res and "perf" not in ev and "odds_provenance" not in ev


def test_line_is_cut_only_and_observed_role_is_diagnostic():
    a, b = fixture("hs", line=13), fixture("hs", line=17.5)
    b["grader_inputs"]["sniping"] = 100
    lower, upper = (trial.complete(prepare(res)) for res in (a, b))
    assert lower["candidate"] == upper["candidate"]
    assert lower["evidence"]["role"] == "rifle" and upper["evidence"]["role"] == "awp"
    assert lower["raw_candidate_over"] > upper["raw_candidate_over"]
    assert lower["raw_candidate_push"] > 0 and upper["raw_candidate_push"] == 0


@pytest.mark.parametrize(
    "case",
    [
        "event",
        "orientation",
        "schedule",
        "future",
        "query",
        "series",
        "clock",
        "fake_id",
        "blip",
        "old",
        "quote_age",
        "signature",
        "moved_price",
        "partial",
        "source",
        "p_team",
        "winner",
        "input_day",
        "features",
        "artifact",
        "mean",
        "spread",
        "raw",
        "pid",
        "unstable",
    ],
)
def test_conflicting_inputs_abstain(case):
    res = fixture()
    gi, g = res["grader_inputs"], res["grade"]
    cm = gi["perf"]["cm2_live"]
    pv = gi["odds_provenance"]
    if case == "event":
        pv["match_id"] = "hltv:441"
    if case == "orientation":
        pv["flipped"] = True
    if case == "schedule":
        pv["canonical_start"] = "2026-12-16T12:00:24Z"
    if case == "future":
        pv["source_updated_at"] = MADE
    if case == "query":
        pv["query"]["opponent"] = "Other"
    if case == "series":
        pv["series_format"] = "bo1"
    if case == "clock":
        gi["odds_check"]["checked_at"] = "2026-12-16T09:00:00.671Z"
    if case == "fake_id":
        pv["source_event_id"] = "thunderpick:url:717"
    if case == "blip":
        pv["blip"] = True
    if case == "old":
        pv["retrieved_at"] = "2026-12-16T08:22:00Z"
    if case == "quote_age":
        pv["quote_age_s"] = 1801
    if case == "signature":
        gi["odds_check"]["found_sig"] = "different"
    if case == "moved_price":
        res["odds"]["provenance"] = dict(pv, p_team=0.52)
    if case == "partial":
        pv.pop("odds_opp")
    if case == "source":
        pv["source"] = "oddspapi"
    if case == "p_team":
        gi["p_team_market"] = 0.49
    if case == "winner":
        pv["market"] = "Map 1 Winner"
    if case == "input_day":
        cm["inputs"]["day"] += 1
    if case == "features":
        cm["features"][1] += 0.2
    if case == "artifact":
        cm["artifact_sha"] = "other"
    if case == "mean":
        g["lambda_final"] += 0.1
    if case == "spread":
        cm["sd"] += 0.1
    if case == "raw":
        g["probs_raw"] = {"over": 0.2, "under": 0.8, "push": 0}
    if case == "pid":
        gi["perf"]["hltv_player_ids"] = [21]
    if case == "unstable":
        gi["odds_check"]["transient"] = True
    row = trial.complete(prepare(res))
    assert row["candidate"] is None and row["missing"] and "raw_candidate_over" not in row


@pytest.mark.parametrize(
    "case",
    [
        "alt",
        "period",
        "wrong_native",
        "one_sided",
        "source",
        "period_id",
        "competitor",
        "feed",
        "start",
        "board",
    ],
)
def test_no_off_scope_link(case):
    res = fixture()
    q = res["book"]["quote"]
    if case == "alt":
        q["feed_odds_type"] = "promo"
    if case == "period":
        res["grader_inputs"]["scope"] = "1"
    if case == "wrong_native":
        q["anchors"]["target"]["source_id"] = None
    if case == "one_sided":
        q["under_available"] = False
    if case == "source":
        res["next_match"]["hltv_match"] = 999
    if case == "period_id":
        res["next_match"]["bo"] = 1
    if case == "competitor":
        res["next_match"]["opponent"] = "Red"
    if case == "feed":
        q["anchors"]["target"]["feed_state"] = "stale"
    if case == "start":
        res["book"]["start"] = MADE
    if case == "board":
        q["board_at"] = "2026-12-16T08:01:00Z"
    assert prepare(res) is None


def test_private_journal_first_offer_persists_once_without_member_db(tmp_path, monkeypatch):
    path = tmp_path / "member.db"
    packet = prepare(fixture("hs"))
    assert trial.finish([packet], path, clock=lambda: op.ts(MADE) + 1)["forecast"] == 1
    assert not path.exists()
    monkeypatch.setattr(trial, "complete", lambda _: pytest.fail("persisted offer reran"))
    assert not trial.finish([packet], path, clock=lambda: op.ts(MADE) + 2)
    con = op.reader(tmp_path)
    try:
        body = con.execute("SELECT body FROM pairs").fetchone()[0]
        record = json.loads(zlib.decompress(body))["forecasts"][0]
        assert record["environment"] == "non_production" and record["candidate_version"] == trial.version()
    finally:
        con.close()


def test_late_or_disabled_or_deferred_never_written(tmp_path, monkeypatch):
    item = prepare(fixture("hs", "polymarket"))
    path = tmp_path / "member.db"
    assert trial.finish([item], path, clock=lambda: op.ts(READ) + 301) == {}
    assert trial.finish([item], path, clock=lambda: op.ts(MADE) + 1, budget=0) == {"simulation_deferred": 1}
    monkeypatch.setenv("SCOUT_OPPORTUNITY_CS2", "0")
    assert trial.finish([item], path, clock=lambda: op.ts(MADE) + 1) == {}
    assert prepare(fixture()) is None
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("k,q", [(16, 0.01), (23, 0.15), (31, 0.5), (34, 0.63), (40, 0.88), (48, 0.99)])
def test_accelerated_kill_distribution_matches_independent_scalar_cuts(k, q):
    pmf, residual, rate = trial._kills(k, 2.2 * k, 0.53, q)
    won, lost = trial._weights()
    scores = trial._two_maps(q)
    direct = np.zeros(1 + 5 * max(w + l for w, l, v in scores))
    for w, l, weight in scores:
        bound = 5 * (w + l)
        mu = rate * (w * won + l * lost)
        scale = math.sqrt(2 * residual * mu / k)
        previous = 0.0
        for j in range(bound):
            cdf = 0.5 + 0.5 * math.erf((j + 0.5 - mu) / scale)
            direct[j] += weight * (cdf - previous)
            previous = cdf
            if cdf == 1:
                break
        direct[bound] += weight * (1 - previous)
    assert np.max(np.abs(direct[: len(pmf)] - pmf)) < 1e-12
    assert np.sum(direct[len(pmf) :]) < 1e-12


@pytest.mark.parametrize("case", ["outcomes", "event", "prices", "book", "title", "stale", "direction"])
def test_polymarket_controls(case):
    res = fixture("hs", "polymarket")
    pv = res["grader_inputs"]["odds_provenance"]
    if case == "outcomes":
        pv["outcomes"] = ["Red", "Red"]
    if case == "event":
        pv.pop("condition_id")
    if case == "prices":
        pv["outcome_prices"] = [0.62, 0.42]
    if case == "book":
        pv["best_bid"] = 0.44
    if case == "title":
        pv["title"] = "Red vs Blue (BO1)"
    if case == "stale":
        pv["quote_age_s"] = 301
    if case == "direction":
        pv["outcomes"] = ["Red", "Blue"]
    row = trial.complete(prepare(res))
    assert row.get("missing") and row["candidate"] is None


def test_endpoint_identity_fallback_and_flipped_source():
    res = fixture()
    pv = res["grader_inputs"]["odds_provenance"]
    pv.update(
        fixture_id="810",
        source_event_id="thunderpick:fx:810",
        flipped=True,
        source_team1="Blue",
        source_team2="Red",
    )
    row = trial.complete(prepare(res))
    assert row["candidate"] is not None


def test_failed_variance_no_standin_and_unsupported_share():
    with pytest.raises(trial.Gap, match="unavailable_residual_variance"):
        trial._kills(31, 1.0, 0.5, 0.5)
    res = fixture("hs")
    res["grader_inputs"]["perf"]["hs_per_kill"] = 0.0
    row = trial.complete(prepare(res))
    assert row["missing"] == "individual_share"
    assert row["candidate"] is None and "raw_candidate_over" not in row


def test_other_platform_collect_and_immutable_stat_resolution(tmp_path, monkeypatch):
    import sqlite3

    import veto_serve
    from forecast_feedback import cs2_rounds

    res = fixture()
    b = res["book"]
    b.update(book="underdog", market_id="native-offer")
    b["quote"]["anchors"]["target"].update(book="underdog", market_id=None, source_id="native-offer")
    monkeypatch.setattr(veto_serve, "match_id_of", lambda _: EVENT)
    monkeypatch.setattr(op, "now", lambda: MADE)
    queue = []
    trial.collect(queue, res, {"state": "GRADE"}, "active123")
    assert len(queue) == 1
    assert trial.finish(queue, tmp_path / "picks.db", clock=lambda: op.ts(MADE) + 1)["forecast"] == 1
    locator = queue[0][0]["locator"]
    with sqlite3.connect(":memory:") as con:
        con.execute("""CREATE TABLE picks (match_slug,book,market_id,player_id,prop,line,scope,line_type,test,
                        actual,result,status,settled_at,match_start,actual_maps)""")
        details = {
            "source": "hltv",
            "identity": "canonical match",
            "hltv_match": 1234,
            "maps_used": [1, 2],
            "per_map": [[14, 6], [15, 8]],
        }
        con.execute(
            "INSERT INTO picks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                *locator[:6],
                "12",
                "standard",
                2,
                29,
                json.dumps(details),
                "settled",
                "2026-12-16T15:00:00Z",
                START,
                None,
            ),
        )
        resolved = cs2_rounds._resolve(con, locator)
    assert resolved is not None and resolved[1] == queue[0][0]["ref"] and resolved[2] == 29
    op.write(tmp_path, outcomes=[resolved], clock=lambda: op.ts(START) + 14400)
    con = op.reader(tmp_path)
    try:
        assert con.execute("SELECT COUNT(*) FROM pairs JOIN results USING(ref)").fetchone()[0] == 1
    finally:
        con.close()


def test_does_not_bridge_registration_or_shift_direction_using_future_time():
    assert prepare(fixture(), at="2026-12-15T05:54:11Z") is None
    item = prepare(fixture(), at="2026-12-16T09:00:00Z")
    assert item[0]["missing"] == "quote_clock"
    assert trial.complete(item)["candidate"] is None

"""os-3 (owner 2026-12-01 item 4): an unavailable side is never actionable; a one-sided offer whose graded side the model expects
to lose reads as the model's estimate ("Model: Under 88.2% · only Over offered"), never "Lean Over" at 11.8%; no invented units and
no 50% cut - one-sided stakes follow the actual payout, settlement and break-even, SCOUT_ONESIDED_STAKE_RULE (default ON since 2026-12-20, =0 rollback).

Every player, team, line and number below is a LABELLED TEST FIXTURE."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

import offer_sides as O
import slip_quality
import units_all
import workspace_expansion as wx
import workspace_genie

NOW = datetime(2099, 1, 1, tzinfo=timezone.utc)
GRADER_KEYS = ("side", "p_side", "p_over", "p_under", "p_push", "grade", "read_rev", "projection", "model_version", "forecast_at")


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    for k in ("SCOUT_SIDE_FACTS", "SCOUT_ONESIDED_STAKE_RULE", "SCOUT_UNITS_ALL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Exercise the legacy floor against the stronger holds.
    return monkeypatch


def rec(sport="cs2", book="underdog", side="under", over=True, under=False, p_side=0.578, p_over=None, p_under=None, grade="B",
        units=0.0, line_type="standard", over_pay=1.0, under_pay=None, **extra):
    r = {"sport": sport, "event": {"status": "scheduled", "start_utc": "2099-01-02T00:00:00Z", "lock_utc": "2099-01-02T00:00:00Z",
                                    "id": "fixture-event", "teams": ["Fixture A", "Fixture B"]},
         "player": {"key": "fixture-player", "name": "Fixture Player", "team": "Fixture A"},
         "market": {"stat": "kills", "period": "maps12", "line_type": line_type},
         "offer": {"platform": book, "offer_id": "fx1", "revision": "d-fixture", "line": 18.5,
                   "over": {"offered": over, "payout": over_pay if over else None, "price": None},
                   "under": {"offered": under, "payout": under_pay if under else None, "price": None}},
         "scout": {"side": side, "read_rev": "r-fixture", "p_side": p_side, "p_over": p_over, "p_under": p_under, "p_push": 0.0,
                   "projection": 17.0, "grade": grade, "units": units, "stake_reason": None, "hold": None, "model_version": "MODEL",
                   "forecast_at": "2099-01-01T00:00:00Z", "validation": {"kind": "live"}},
         "state": {"kind": "ok", "reason": None}}
    if "units_model" in extra:
        r["scout"]["units_model"] = extra.pop("units_model")
    r.update(extra)
    return r


def grader(r):
    return {k: r["scout"].get(k) for k in GRADER_KEYS}, r["offer"]["revision"]


# ------------------------------------------------------------------------------------------------------- (a) side not offered
def test_side_not_offered_is_a_fact_with_no_units_and_grader_values_untouched():
    r = rec()                                                      # CS2 Underdog B Under on a higher-only line, units 0.0 today
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert f == {"kind": "side_not_offered", "actionable": False, "text": "Under not offered", "model_side": "under", "model_p": 0.578}
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] is None       # never "0.0U" beside it
    assert grader(r) == before                                                       # side / chance / letter / revisions as logged


def test_side_not_offered_never_enters_the_slip_pool():
    r = O.apply(rec(units=0.5, units_model=0.5))
    assert r["scout"]["units_model"] == 0.0
    assert slip_quality.exclusion(r, NOW) == "side"


# ----------------------------------------------------------------------------- (b) one-sided, the model favours the missing side
def _tennis_lean_over(**kw):
    """An Underdog higher-only tennis line graded 'Lean' on the Over at 11.8% (sports/expansion_forecasts grades the best OFFERED
    side), the model's own Under at 88.2%. (A PrizePicks standard line offers both sides since main 5c5a9e4b.)"""
    return rec(sport="tennis", side="over", over=True, under=False, p_side=0.1183653, p_over=0.1183653, p_under=0.8816347,
               grade="Lean", units=None, slip_ok=True, **kw)


def test_one_sided_line_the_model_expects_to_lose_reads_as_the_model_estimate():
    r = _tennis_lean_over()
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert f["kind"] == "model_side_not_offered" and f["actionable"] is False
    assert f["text"] == "Only Over offered" and f["model_side"] == "under"
    assert f["label"] == "Model: Under 88.2% · only Over offered"
    assert "Lean" not in f["label"] and "Lean" not in f["text"]
    assert r["scout"]["units"] is None and "units_model" not in r["scout"]
    assert grader(r) == before                                     # the logged grade (Lean Over 0.118) is unchanged
    assert slip_quality.exclusion(r, NOW) == "side"


def test_the_rule_is_the_models_own_two_chances_not_a_fixed_cut():
    # an Over-only line on the model's own side is a pick however close it is; the other way round it is not
    on = O.classify(rec(sport="soccer", side="over", p_side=0.501, p_over=0.501, p_under=0.499, grade="Lean"))
    off = O.classify(rec(sport="soccer", side="over", p_side=0.499, p_over=0.499, p_under=0.501, grade="Lean"))
    assert on["kind"] == "one_sided" and on["actionable"] is True
    assert off["kind"] == "model_side_not_offered"
    assert O.classify(rec(sport="soccer", side="over", p_side=0.5, p_over=0.5, p_under=0.5))["kind"] == "one_sided"   # a tie: no model side


def test_two_sided_rows_carry_no_fact():
    r = rec(side="over", over=True, under=True, under_pay=1.0, p_side=0.6, units=0.5)
    O.apply(r)
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 0.5


def test_goblin_more_only_with_the_model_on_less_is_not_actionable():
    # PrizePicks goblin / demon lines take More only: Grader's Under there is a fact, never a pick
    r = O.apply(rec(book="prizepicks", line_type="goblin", side="under", p_side=0.61, grade="B", units=0.5, units_model=0.5))
    assert r["scout"]["offer_fact"]["text"] == "Under not offered" and r["scout"]["units"] is None
    assert slip_quality.exclusion(r, NOW) == "side"


@pytest.mark.parametrize("book", ["betrivers", "polymarket"])
def test_book_line_priced_on_one_side_with_no_grader_side_reads_the_model_estimate(book):
    # NBA / NFL research rows (no Grader side, e.g. "No edge over books") on a line the book prices Over only: the model's Under
    r = rec(sport="nba", book=book, side=None, p_side=None, p_over=0.24548, p_under=0.75452, grade=None, units=None)
    r["scout"]["hold"] = {"label": "Research estimate", "short": "No edge over books"}
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert (f["kind"], f["actionable"], f["text"]) == ("model_side_not_offered", False, "Only Over offered")
    assert f["label"] == "Model: Under 75.5% · only Over offered" and r["scout"]["units"] is None
    assert grader(r) == before
    # the model on the offered side, a two-sided line, or no chances: nothing to add
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None, p_over=0.75, p_under=0.25)) is None
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None, p_over=0.25, p_under=0.75, under=True)) is None
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None)) is None


def test_genie_names_no_pick_for_a_non_actionable_line():
    r = O.apply(_tennis_lean_over())
    txt = workspace_genie._read(r, None, " on Underdog 8.5")
    assert txt == "Grader has no pick on Underdog 8.5: Model: Under 88.2% · only Over offered." and "Lean" not in txt


# --------------------------------------------------------------- (c) one-sided stakes follow the payout (default ON, unpark-1220)
def test_stake_rule_is_on_by_default_and_keeps_a_covered_stake():
    r = rec(side="over", p_side=0.62, grade="A-", units=1.5, units_model=0.0)        # Underdog higher-only at 1.0x, model's own side
    assert O.stake_rule_on()
    O.apply(r)
    assert r["scout"]["offer_fact"]["kind"] == "one_sided" and r["scout"]["units"] == 1.5       # 62% beats the 53.5% break-even
    assert O.key() == () and units_all.key() == ("ua", True)                                    # the defaults keep the base key


def test_stake_rule_on_by_default_removes_an_uncovered_stake_and_the_rollback_keeps_it(defaults):
    kw = dict(book="prizepicks", line_type="goblin", side="over", p_side=0.55, grade="B", units=0.5, units_model=0.5)
    r = O.apply(rec(**kw))                                                                         # default: rule on
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] == "No stake: PrizePicks does not publish the payout of a goblin pick"
    for off in ("0", "false", "off"):
        defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", off)
        assert not O.stake_rule_on(), off
        r = O.apply(rec(**kw))
        assert r["scout"]["offer_fact"]["kind"] == "one_sided" and r["scout"]["units"] == 0.5, off
        assert units_all.key() == ("ua", True, ("sf", True), ("osr", False)), off              # the rollback joins every stake body's key


@pytest.mark.parametrize("case, want", [
    (dict(book="prizepicks", line_type="goblin"), "No stake: PrizePicks does not publish the payout of a goblin pick"),
    (dict(book="prizepicks", line_type="demon"), "No stake: PrizePicks does not publish the payout of a demon pick"),
    (dict(book="underdog", over_pay=2.48), "No stake: 2.48x payout line"),
    (dict(book="underdog", over_pay=1.0, p_side=0.52), "No stake: 52.0% is under the 53.5% break-even of the Underdog standard payout"),
    (dict(book="underdog", over_pay=1.0, slip_ok=False), "No stake: Grader does not settle this line"),
    (dict(book="betrivers", over_pay=1.8), "No stake: 55.0% is under the 55.6% break-even of the price 1.8"),
])
def test_stake_rule_on_removes_stakes_the_payout_does_not_cover(defaults, case, want):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    kw = dict(side="over", p_side=0.55, grade="B", units=0.5, units_model=0.5)
    kw.update(case)
    r = rec(**kw)
    if r["offer"]["platform"] == "betrivers":
        r["offer"]["over"]["price"] = 1.8
    O.apply(r)
    assert r["scout"]["units"] is None and r["scout"]["units_model"] == 0.0 and r["scout"]["stake_reason"] == want
    assert r["scout"]["offer_fact"]["actionable"] is True                         # still a pick: only the stake follows the payout
    assert units_all.key() == ("ua", True)                                         # =1 is the default: the base cache key


def test_a_held_chance_never_prints_a_dash_in_the_stake_text():
    """unpark-1220: a one-sided row whose chance is held (p_side None) on a priced payout read 'No stake: — is under the 53.5%
    break-even'; it now says Grader shows no chance, the same words as the soccer / tennis withheld stake."""
    r = O.apply(rec(book="underdog", side="over", p_side=None, grade="B", units=0.5, over_pay=1.0))
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] == "No stake: Grader shows no chance on this line"
    assert "—" not in r["scout"]["stake_reason"]


def test_stake_rule_on_keeps_a_covered_payout(defaults):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    r = O.apply(rec(book="underdog", side="over", p_side=0.6, grade="B+", units=1.0, over_pay=1.0))
    assert r["scout"]["units"] == 1.0
    ex = rec(book="polymarket", side="over", p_side=0.70, grade="A", units=1.0)
    ex["offer"]["over"]["ask"] = 0.62
    assert O.apply(ex)["scout"]["units"] == 1.0
    ex2 = rec(book="polymarket", side="over", p_side=0.658, grade="A", units=1.0)
    ex2["offer"]["over"]["ask"] = 0.68                                              # the live NFL case: an A under its own ask
    assert O.apply(ex2)["scout"]["units"] is None


def test_rollback_switch(defaults):
    defaults.setenv("SCOUT_SIDE_FACTS", "0")
    r = rec()
    O.apply(r)
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 0.0
    assert units_all.key() == ("ua", True, ("sf", False), ("osr", True))


# ------------------------------------------------------------------------------------ the soccer / tennis builder (_record)
def _exp_record(p_over, p_under, grade="Lean", sides=("over",)):
    now = datetime.now(timezone.utc)
    o = {"sport": "tennis", "platform": "underdog", "offer_id": "fx-native", "revision": "rev1", "player": "Fixture Player",
         "team": "", "opponent": "Fixture Opponent", "match": "Fixture vs Opponent", "stat": "aces", "label": "Aces", "scope": "full_game",
         "variant": "standard", "line": 8.5, "start": (now + timedelta(hours=3)).isoformat(), "observed_at": now.isoformat(),
         "sides": {s: {"multiplier": None} for s in sides}}
    research = {"identity": {"event_id": "tennis:fx", "player_id": "tennis:fxp", "competition": "atp"}, "scope": "full_game",
                "games": [{"value": i % 12, "date": (now - timedelta(days=i + 1)).isoformat()} for i in range(10)], "context": {}}
    side = "over" if "over" in sides and (p_over >= p_under or "under" not in sides) else "under"
    f = {"id": "fx-forecast", "side": side, "p_side": p_over if side == "over" else p_under, "p_over": p_over, "p_under": p_under,
         "p_push": 0.0, "projection": 8.77, "range80": [1, 16], "grade": grade, "model_version": "fixture-model",
         "made_at": now.isoformat(), "sample": 10, "units": 0.0}
    return wx._record(o, research, f)


def test_expansion_record_reads_the_model_estimate_and_keeps_the_logged_grade():
    r = _exp_record(0.1183653, 0.8816347)
    s = r["scout"]
    assert (s["side"], round(s["p_side"], 4), s["grade"]) == ("over", 0.1184, "Lean")          # logged values untouched
    assert s["offer_fact"]["label"] == "Model: Under 88.2% · only Over offered"
    assert s["units"] is None and s["stake_reason"] is None
    assert s["validation"]["detail"].startswith("Model: Under 88.2% · only Over offered. Model estimate from 10")
    assert slip_quality.exclusion(r, datetime.now(timezone.utc)) == "side"


def test_expansion_one_sided_on_the_models_side_keeps_the_ua1_stake_with_the_rule_off(defaults):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "0")
    r = _exp_record(0.6924, 0.3076)
    s = r["scout"]
    assert s["offer_fact"]["kind"] == "one_sided" and s["units"] == 0.5 and s["units_model"] == 0.0


def test_expansion_one_sided_with_no_confirmed_multiplier_has_no_stake_by_default():
    r = _exp_record(0.6924, 0.3076)                                    # Underdog Over-only, multiplier not confirmed by the feed
    s = r["scout"]
    assert s["offer_fact"]["kind"] == "one_sided" and s["units"] is None and s["units_model"] == 0.0
    assert s["stake_reason"] == "No stake: Underdog did not confirm the multiplier for this side"
    assert (s["side"], s["grade"]) == ("over", "Lean")                 # the grader's own values never move


def test_expansion_two_sided_line_unchanged():
    r = _exp_record(0.62, 0.38, grade="A-", sides=("over", "under"))
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 1.5


def test_frozen_files_untouched():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    frozen = ["cs2_match_context.py", "sim.py", "cs2_scout.py", "hltv.py", "perf.py", "perf_live.py", "scope.py", "hltv_store.py", "market_odds.py", "thunderpick.py",
              "pick_verdict.py", "bo3.py", "roles.py", "polymarket.py", "oddspapi.py", "cm1.py", "cm2.py", "cm2_model.json", "platform_rules.py",
              "grader.py", "learning.py", "picklog.py", "sports/expansion_forecasts.py", "closing_lines.py", "gradecore/policy.py",
              "perf_n0_2400942.py", "cs2_policy_hold.py", "hltv_source.py", "cs2_settlement_evidence.py", "sports/expansion_elig.py"]   # expansion-elig-1204: make_forecast / publish call its holds (frozen with the model)
    base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=root, capture_output=True, text=True)
    if base.returncode != 0:
        pytest.skip("no origin/main in this checkout")
    out = subprocess.run(["git", "diff", "--name-only", base.stdout.strip(), "--", *frozen], cwd=root, capture_output=True, text=True)
    assert out.returncode == 0
    # A reviewed change to a frozen file passes only while the file is byte-for-byte the reviewed blob; any further edit fails.
    # sports/expansion_forecasts.py 435caf9a: PR #122 soccer-history-1203 (xc-1 / fl-1203 / ps-1, all default OFF;
    # XCOMP_PASSED_TARGETS empty, PRIOR_SHRINK_LAMBDA None; 53/53 live soccer rows reproduced with identical forecast ids).
    # 458646c8: expansion-elig-1204 - a 6-line hook in make_forecast calling sports/expansion_elig.apply (elig-1 / hc-1
    # containment holds, EXPANSION_ELIG_1 / EXPANSION_COVERAGE_HOLD; both =0 -> byte-identical to 435caf9a's output).
    # fcb0fd5e / f071c6a0 (expansion-elig-1204 review fixes): publish carry declines letters the holds take (carry_ok);
    # expansion_elig.py frozen with the model (B2 stored-input count, B3 incomplete research facts). Both forecast flags =0
    # -> byte-identical to 435caf9a (sports/tests/test_expansion_elig_1204.py replays main and pins the ON diff).
    # caa867f3 (expansion-elig-1204 round 2, PREREG_ADDENDUM_3): expansion_elig.py adds elig-1f (EXPANSION_ELIG_FAILED_THIN) and
    # xrg-1 (EXPANSION_RATIO_GUARD) after elig-1 / hc-1; all four forecast flags =0 -> byte-identical to 435caf9a again.
    # 1d1c76b2 (combined-1204 policy pass, POLICY_EVIDENCE.md): xrg-1 default OFF and elig-1f's close / untested / missing-tier
    # arm behind EXPANSION_ELIG_UNPASSED_THIN (default OFF) - rules with no tested basis; failed tiers still held.
    # a93eb42b (combined-1204 review): elig-1 skips a doubles PASSED tier unless EXPANSION_ELIG_DOUBLES_ZERO=1 (default OFF, 0
    # games by design), and the default-OFF switches are opt-in (a blank value stays OFF).
    # 1e5c4b7f (tennis-sample-1210, ts-1): fit() passes `now` to expansion_thin_tennis.shrink_prior (the tp-shrink-1 pmf, K 40,
    # for tennis forecasts made from TENNIS_SAMPLE_FROM on, only with TENNIS_SAMPLE=1 - default OFF) and tags pop_shrink with
    # shrink_version(); flag unset / 0 or a forecast made before FROM -> byte-identical to fcb0fd5e
    # (sports/tests/test_tennis_sample_1210.py; evidence sports/research/TENNIS_SAMPLE_1210.md, frozen e58dbfa1 before scoring).
    # f610bf7a (tennis-sample-1210, tpay-1): publish() saves offered_payout (the graded side's real multiplier / line type /
    # break-even) on new tennis rows - record only: make_forecast and the id unchanged, left out of forecasts.json
    # (TENNIS_PAYOUT_CAPTURE=0 -> saved payloads byte-identical to 1e5c4b7f; sports/tests/test_tennis_sample_1210.py).
    # b902e6e3 (history-order-1211): fit.pick orders real UTC instants and the latest
    # pre-cutoff correction. Future rows are still excluded before event dedupe.
    # Independently reviewed by Claude main on 2026-12-11; regressions are in
    # sports/tests/test_expansion_time_order_1211.py. This corrects input ordering,
    # not evidence of improved accuracy; coefficients and grade policy unchanged.
    # ee0b11cc (queue-1213) changes _settle_queue reads and settle progress only.
    # sports/tests/test_expansion_queue_1213.py compares ordered event keys on both paths.
    # Scoring, forecast identity, settlement rules and published grades remain unchanged.
    # b1865f73: tennis schedule exclusions only (fit, carry and current display).
    # test_tennis_schedule_freeze_1213.py ALSO requires the entire original
    # ee0b11cc blob byte for byte, the 14 insertions and the helper. Four paired
    # replays: 3,532 identical, 566 declined on both sides, one new rejection
    # at a 24-hour start mismatch. No new prediction, stake or letter.
    # e8be0122 (tennis-sides-1, 2026-12-17): two calls into sports/tennis_sides.py in publish(), tennis only, SCOUT_TENNIS_SIDES
    # default off. test_tennis_schedule_freeze_1213.py removes exactly those 5 lines and still requires b1865f73's schedule guards
    # and the whole original ee0b11cc blob; sports/tests/test_tennis_sides_1217.py: flag off = same file, store and return value.
    # f63d468e: the comment on the first of those lines only (hidden recording is now the default; 0 = off).
    # Match context 1220. test_workspace_api reconstructs the exact pre-1220 inputs.
    reviewed = {"cs2_match_context.py": "6319df77abc29bc5fbc15511a13ae2dfcec6fa05",
                # repair-1222: an unreviewed push (5ee1e7210) edited both files on main and moved the CS2 model tag off
                # 3983c08dbc. These are the blobs of the last reviewed commit 5c7cdb9da, restored byte for byte (nothing new
                # is approved here: any other content of either file still fails). tests/test_model_speed_parity_1222.py.
                "perf.py": "465fa05471f348ee9641206103c892d275e70e6a",
                "polymarket.py": "c5af208dccf1201281fe716b24450f9070b68149",
                # PR #487. Verified FIFA Pick'em product identity, extra-time reviews and the
                # regulation Fouls Drawn market. test_tennis_schedule_freeze_1213 separately
                # verifies these eight edits and reconstructs the entire old f63d468e file.
                "sports/expansion_forecasts.py": "ee326d3f0da201282b6faa86eaf0c75e1bde787b",
                # ga-1 (owner 2026-12-21, grade-all, LETTERS ONLY): EXPANSION_OPEN post-layer - a letter only elig-1f / hc-1 B2
                # took to Lean is published with units 0.0 and 'ga'; xrg-1 always holds an opened letter; elig-1 / B3 / caps
                # unchanged. EXPANSION_OPEN=0 (or GRADE_ALL_OPEN=0) = a93eb42b's behaviour (sports/tests/test_grade_all_1221.py).
                "sports/expansion_elig.py": "ca3816edde3664471dab354d12d2bfe2fdcde37e",
                # hltv-only-1205 (owner order 2026-12-05, BO3.gg removed; tag c1cbd15d33, MODEL_VERSIONS.md)
                # CS2 checked inputs 1215, a230d06d. SHA-256 checks of all current AND prior contents
                # relative to 4297647d are in test_workspace_api. See MODEL_VERSIONS.md for the
                # unchanged 550/550 probability replay and the five isolated opt-in readers.
                "cs2_scout.py": "892164ff15dfbf77e5642bfa4df0fe59202a94e7",
                "cm2.py": "dda047cb1ff39b3d116e9c149c0b72152accf75f",
                "oddspapi.py": "40b7c9fae2be5f300c935f6946ca455a36050864",
                # Dec 17. A five-player rank requires four teammate ratings.
                # test_model_hash_files_are_untouched reconstructs the signed prior
                # from only the role hunks. No offered-side logic changed.
                "grader.py": "4f147a8d3fc0693f10c7cad662d6447325db1202",
                "hltv_source.py": "6c3089b3ea5954a520675aa645bcfc90e3a85d35",
                "cs2_settlement_evidence.py": "563dad7db5bfaa5d1f59725e4ac6589200d8f867",
                "bo3.py": "12dfd66443b74b58a08d60566b43721c9b851721",
                # 1215: named 2400942 refresh, indexed counts and exact-book forfeit isolation.
                # Prior picklog ac659b4d, prior perf_live 0f9dca5d. Reconstruct each hunk in test_workspace_api.
                # unpark-0-1220 (owner 2026-12-20): CS2_NAMESAKE_REFUSE / CS2_NO_LEGACY defaults "0" -> "1" in GRADE_ENV_SWITCHES
                # only (main blob 42b4ba0e); test_workspace_api pins the sha256 and swaps exactly that line back.
                "picklog.py": "918e3a7c9fbc0e710be7bee15d4e456acbc42be5",
                "learning.py": "19a86f4f45d842e5ad75beb52401826d569d1335",
                "cs2_policy_hold.py": "aec157bb822ced3df4de2efddb51df60e83cb97c",
                "perf_n0_2400942.py": "7eb179a80da9de6ba7eaac08d2182d83d47ccb2d",
                # rf-1205 (owner 2026-12-05: confirmed role changes first, role_overrides.json; MODEL_VERSIONS.md)
                "roles.py": "25906ea837347b5d621d117adb64b4a3a41a0e01",   # rr-1205: + this week's HLTV weapon stats (week_role)
                # CS2_N0_RESUME_1210 remains off. Only the named, audited transition can be accepted.
                "perf_live.py": "6c38d4e6d4c5c612b6500f52e302ac7edb2412af"}
    changed = [p for p in out.stdout.split() if p]
    for p in list(changed):
        blob = subprocess.run(["git", "rev-parse", "HEAD:" + p], cwd=root, capture_output=True, text=True).stdout.strip()
        if reviewed.get(p) and blob == reviewed[p]:
            changed.remove(p)
    assert changed == []


def test_ev_legs_skip_a_line_with_no_pick(defaults):
    """EV (workspace_ev._legs): a line whose fact is not actionable gives no leg on either side; a two-sided line gives both."""
    import workspace_ev
    no_pick = O.apply(rec(side="under"))                                           # CS2 Underdog higher-only, Grader's Under
    two = rec(side="over", over=True, under=True, under_pay=1.0, p_side=0.6)
    two["offer"]["offer_id"] = "fx2"
    for r in (no_pick, two):
        r["event"]["start_utc"] = r["event"]["lock_utc"] = "2099-01-02T00:00:00Z"
    defaults.setattr(workspace_ev.wb, "records", lambda srv, sport: ([no_pick, two], {"body": b"x", "index": {}}) if sport == "cs2" else (None, None))
    defaults.setattr(workspace_ev, "_LEGS", {})
    _, legs = workspace_ev._legs(None)
    assert sorted((l["offer_id"], l["side"]) for l in legs) == [("fx2", "over"), ("fx2", "under")]

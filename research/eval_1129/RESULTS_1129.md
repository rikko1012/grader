# Phase 4-7 results (scored 2026-11-29 under PREREG_1129.md + AMEND1)

The registration (sha `26a1f7e4…`) and the amendment were committed to `claude/eval-1129` (6c95e6e0, 08fc23ad) before any outcome-based scoring.

**Scorer changes after the freeze** (all hash-logged in `PREREG_1129.sha256`):
1. **Numeric-overflow fix.** The sigmoid input was clamped to ±30 and Newton steps to ±1. The method did not change.
2. **Post-look bugfix, disclosed.** The first complete run gave the candidate the *offered* side on one-sided lines, not the registered baseline side. That run is kept as `results_run1_buggy_cside.json` and is not used.
   - The fix also adds an **identity arm** (candidate = the saved chance) as a diagnostic.
   - The gates did not change.
   - The corrected run is `results.json`; `python summarize.py` gives a readable summary.

**Verdict:**
- **No candidate passed its development gate**, so the W48 holdout was never scored and nothing is promoted.
- One structural finding is recorded below. Forward diagnostics are frozen.

## Development results (corrected run)
Paired hit rate on identical units. The bootstrap is clustered by match, with 2,000 replicates.

| sport | arm | units | matches | baseline hit | candidate hit | Δ pts (95% CI) | Holm p | flips | Brier base → cand | gate |
|---|---|---|---|---|---|---|---|---|---|---|
| CS2 | L1 stat shift | 23,174 | 590 | 52.75% | 52.41% | −0.35 (−0.70, +0.02) | 1.00 | 1,204 | .2508 → .2513 | fail |
| CS2 | L2 stat Platt | 23,174 | 590 | 52.75% | 51.76% | −0.99 (−1.80, −0.22) | 1.00 | 2,830 | .2508 → .2498 | fail |
| CS2 | fh-1 arm | 21,007 | 540 | 53.02% | 52.38% | −0.64 (−1.32, +0.02) | 1.00 | 2,864 | .2504 → .2511 | fail |
| CS2 | lc-1 arm | 20,166 | 519 | 53.10% | 51.02% | −2.08 (−4.08, −0.16) | 1.00 | 8,322 | .2502 → .2499 | fail |
| CS2 | cm-1 arm (interim) | 18,449 | 481 | 53.05% | 53.14% | +0.09 (−0.36, +0.53) | 1.00 | 1,114 | .2503 → .2501 | fail |
| CS2 | cm-2 arm (interim) | 9,811 | 461 | 52.01% | 52.10% | +0.09 (−0.06, +0.24) | 0.82 | 61 | .2523 → .2521 | fail |
| NBA | L1 | 11,320 | 102 | 52.54% | 52.39% | −0.14 (−0.66, +0.36) | 1.00 | 568 | .2531 → .2526 | fail |
| NBA | L2 | 11,320 | 102 | 52.54% | 52.61% | +0.08 (−1.17, +1.33) | 1.00 | 2,147 | .2531 → .2490 | fail |
| NBA | N3 back-to-back (rerun of gu-1111 P7) | 11,320 | 102 | 52.54% | 52.33% | −0.20 (−0.73, +0.29) | 1.00 | 587 | .2531 → .2529 | fail |
| NFL | L1 | 10,486 | 56 | 53.34% | 52.82% | −0.51 (−1.47, +0.44) | 0.88 | 584 | .2666 → .2667 | fail |
| NFL | L2 | 10,486 | 56 | 53.34% | 54.47% | +1.13 (−0.27, +2.57) | 0.107 | 1,397 | .2666 → .2537 | fail (Holm) |

**Identity arm (control).** It matched baseline exactly for CS2, NBA, NFL and LoL: Δ 0.00 and 0 flips in every one.

**Development weeks:**
- CS2: W42–W47.
- NBA/NFL: W44–W47.

**NBA scope:**
- The primary result uses rows with revision history only.
- On the 7,352 export-only rows: L1 −1.01 pts and L2 −0.65 pts. Both CIs include 0.
- 2,626 primary units were back-to-back.

**What the baseline chance is:**
- **NBA/NFL:** the saved raw sm-1 chance, normalised to no push. It is **not** a recorded shown letter.
  - NBA: no shown chance or letter is saved, and `published_p` exists on 16 rows.
  - NFL: the builder marks 12,518 of 13,375 scored units as "raw sm-1 shown". The other 857 may have been calibration-adjusted on the board.
- **CS2/soccer/tennis/LoL:** `side_shown` with the saved chance.

**NFL L2 by side:**
- Over: 50.7% on 3,373 units → 54.0% on 2,062.
- Under: 54.6% on 7,113 units → 54.6% on 8,424.
- So the gain comes from moving about 1,300 picks from Over to Under (see finding 2).

## Not promotion-testable (descriptive only, as registered)
**Soccer and tennis (fit on W47, scored on W48, 1 fold):**
- The descriptive gains are **artifacts of unplayable sides**, as shown by the identity arm:
  - Soccer: identity alone gains +3.95 pts from 394 flips.
  - Tennis: identity alone gains +1.15 pts from 51 flips.
- **Soccer cause:** on 598 PrizePicks lines, production showed **Lean Over** with an Over chance below 50%.
  - These lines offered Over only. Production grades the higher-chance *offered* side (`sports/expansion_forecasts.py:515`, decision soccer-grades-1120), so this is correct, not a defect.
  - The snapshot lost that fact (`sides_offered` is null). Any layer that "flips" these lines picks a side members could not play.
- **Tennis:** 165 such units on Underdog. The same explanation holds.
- **What it means:** the soccer L1/L2 gains (+4.77 / +4.19) and tennis gains (+1.47 / +1.74) are not accuracy signals.
- **Further caveat for soccer:** 1,190 of its 2,749 line units are pending or unresolved, censored by the zero-stat and DNP review gaps.

**LoL** (lol-1f, W44–W45, 1,039 units):
- L1: 56.79% → 55.82%. L2: → 55.63%. Both are worse.
- lpf-1, the live model, has 64 units in 1 series: blocked.

## Auto-build (Phase 7), on reconstructed daily pools of CS2 + NBA + NFL scored units
- **S2, a 40% stat cap (selection only):**
  - Leg hit rate 62.26% → 61.79% over 35 days and 840 legs.
  - Δ −0.47 pts (CI −2.01, +1.19), p 0.73. **Fail.** The holdout was not run.
- **S1, model-ranked selection:** not run, because no layer passed.
- **Caveats:**
  - These are reconstructed pools, not member pools.
  - The legs include alternate lines, and are scored as simulated even-money outcomes.
  - The 62% figure is the top-24-per-day confidence slice and is **not** a member hit rate.

## Error decomposition (descriptive, where projection_mean is saved)
**CS2** (26,000 units):
- Projection MAE 4.968 vs line MAE 4.949.
  - Kills: 5.96 vs 5.91.
  - HS: 3.73 vs 3.74.
  - Every period shows the same.
- Signed bias:
  - when the model picks Over: projection +0.49, line −0.61;
  - when it picks Under: projection −0.55, line +0.25.
- The side comes from the projection's distance from the line, and that distance is mostly noise. This matches the Oct 18 and Nov 16 findings.

**LoL** (2,154 units):
- Projection MAE 2.93 vs line MAE 2.85.
- Over picks carry +1.20 projection bias.

**NBA/NFL/soccer/tennis:** projection_mean is not saved (98–100% missing), so this snapshot cannot decompose them.

## Findings
1. **No candidate improves hit rate at real lines under the frozen gates.** Nothing is promoted, and the W48 holdout stays untouched.
   - The CS2 shadow arms cm-1 and cm-2 are neutral on the same picks (+0.09 pts each, CIs include 0).
   - fh-1 and lc-1 are worse.
   - The cm-1 and cm-2 results are interim only; their own forward reviews are unchanged.
2. **Structural (calibration and resolution), NBA/NFL.** Fitted on all pre-cutoff units, the Platt slopes are near zero:
   - NBA: points 0.13, rebounds 0.37, assists 0.49, threes 0.64.
   - NFL: rec_yds 0.11, rush_yds −0.08, rush_att 0.18, rec 0.37, pass_yds 0.36.

   So within a stat, the raw sm-1 chance barely separates winners from losers at the offered line, and its spread is overconfident: NFL log loss is 0.787 before L2 and 0.709 after. The NFL L2 "gain" is a near-constant Under lean on yardage. That is the ~50% challenger the owner excluded, and it carries the correlated Under risk. It is **not** a side candidate.
3. **CS2/LoL:** the projection is no more accurate than the line.
4. **The remaining lever is projection inputs, not post-hoc layers.** Not attempted here:
   - NBA/NFL inputs and projections are not saved per forecast, so a feature test needs a local replay with sm-1 parity first.
   - CS2 input-level walk-forward needs the production inputs blob (about 700 bounded pages at about 70 s each server-side) or a parity-checked local HLTV replay.
   - The Nov 16 CS2 kills decomposition (rate term 61% of error; rr-1 failed its holdout) is the latest input-level evidence.

## Forward diagnostics (frozen, not promoted)
- **What is frozen:** `forward_layers_1129.json` (internal sha `a90ea442…`, from `freeze_forward.py`), with arms NFL L2, NBA L2, soccer L1/L2 and tennis L1/L2.
  - Each was fitted on all pre-cutoff scored units.
  - The soccer/tennis arms are kept only to measure calibration. Their side flips are unplayable-side artifacts (see above).
- **How to score:** `forward_score.py <sport> <later last_prematch.jsonl.gz>` scores only units with start ≥ 2026-11-29T00:00Z.
- **Review thresholds:** at least 3 new ISO weeks and NFL ≥ 40 games, NBA ≥ 150 games, soccer/tennis ≥ 1,000 scored units.
- **Use:** for NBA/NFL these measure calibration and resolution only. Any display change needs an owner preview (Nov 5 rollback).

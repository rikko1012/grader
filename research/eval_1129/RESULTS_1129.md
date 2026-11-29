# Phase 4-7 results (scored 2026-11-29 under PREREG_1129.md + AMEND1)

The registration (sha `26a1f7e4…`) and the amendment were committed to `claude/eval-1129` (6c95e6e0, 08fc23ad) before any outcome-based scoring. Code changes after the freeze:
- score.py was hash-logged before its first run.
- One numeric-overflow bugfix: the sigmoid input was clamped to ±30 and Newton steps to ±1. The method did not change. Both hashes are in `PREREG_1129.sha256`.

Raw output: `results.json`; readable summary: `python summarize.py`.

**Verdict:** no candidate passed its development gate, so the W48 holdout was never scored and nothing is promoted. Two calibration-only findings and a structural finding are recorded below, plus forward diagnostics with frozen parameters.

## Development results (paired hit rate on identical units; bootstrap clustered by match, 2,000 replicates)
| sport | arm | units | matches | baseline hit | candidate hit | Δ (95% CI) | Holm p | flips | Brier base → cand | gate |
|---|---|---|---|---|---|---|---|---|---|---|
| CS2 | L1 stat shift | 23,174 | 590 | 52.75% | 51.44% | −1.32 (−1.96, −0.65) | 1.00 | 2,897 | .2508 → .2513 | fail |
| CS2 | L2 stat Platt | 23,174 | 590 | 52.75% | 50.79% | −1.96 (−2.98, −0.91) | 1.00 | 4,523 | .2508 → .2498 | fail |
| CS2 | fh-1 arm | 21,007 | 540 | 53.02% | 51.29% | −1.73 (−2.65, −0.77) | 1.00 | 4,526 | .2504 → .2511 | fail |
| CS2 | lc-1 arm | 20,166 | 519 | 53.10% | 49.90% | −3.20 (−5.07, −1.34) | 1.00 | 9,920 | .2502 → .2499 | fail |
| CS2 | cm-1 arm (interim) | 18,449 | 481 | 53.05% | 52.29% | −0.76 (−1.59, +0.08) | 1.00 | 2,448 | .2503 → .2501 | fail |
| CS2 | cm-2 arm (interim) | 9,811 | 461 | 52.01% | 51.20% | −0.82 (−1.59, −0.12) | 1.00 | 714 | .2523 → .2521 | fail |
| NBA | L1 | 11,320 | 102 | 52.54% | 52.38% | −0.16 (−0.67, +0.34) | 1.00 | 570 | .2531 → .2526 | fail |
| NBA | L2 | 11,320 | 102 | 52.54% | 52.60% | +0.06 (−1.19, +1.31) | 1.00 | 2,149 | .2531 → .2490 | fail |
| NBA | N3 back-to-back (rerun of gu-1111 P7) | 11,320 | 102 | 52.54% | 52.31% | −0.22 (−0.74, +0.28) | 1.00 | 589 | .2531 → .2529 | fail |
| NFL | L1 | 10,486 | 56 | 53.34% | 52.89% | −0.45 (−1.47, +0.58) | 0.83 | 605 | .2666 → .2667 | fail |
| NFL | L2 | 10,486 | 56 | 53.34% | 54.54% | +1.20 (−0.19, +2.63) | 0.081 | 1,418 | .2666 → .2537 | fail (Holm) |

Development weeks:
- CS2: W42–W47.
- NBA/NFL: W44–W47.

**NBA scope:**
- The primary result uses rows with revision history only. On the 7,352 export-only rows, L1 scored −1.01 and L2 −0.65 (both CIs include 0).
- 2,626 primary units were back-to-back.

**Over/Under by arm:**
- NFL L2: Over 50.7% on 3,373 units → 54.2% on 2,083; Under 54.6% on 7,113 → 54.6% on 8,403.
- So the L2 gain comes from moving 1,290 picks from Over to Under (see the structural finding).

**Chosen-side chance ≥ 0.60 (units / hit rate), baseline vs candidate:**
- NBA L2: 4,026 / 55.8% vs 723 / 58.6%.
- NFL L2: 5,184 / 55.0% vs 2,385 / 53.6%.

## Not promotion-testable (descriptive only, as registered)
**Soccer** (fit on W47, scored on W48; 860 units, 1 fold):
- L1: 49.65% → 54.42% (+4.77, CI −0.34 to +9.69).
- L2: +4.19 (CI −0.67 to +8.95).
- The scored set is censored: 1,190 of 2,749 line units are pending or unresolved, and a zero-stat FotMob game or a DNP writes no review (Phase 1). So this gap cannot be read as an accuracy signal.

**Tennis** (3,734 units, 1 fold):
- L1: 56.43% → 57.90% (+1.47, CI −1.34 to +4.41).
- L2: +1.74 (CI −0.53 to +4.19); Brier .2572 → .2448.

**LoL:**
- lol-1f, W44–W45: L1 56.8% → 47.6% and L2 → 47.4%. Both are worse.
- lpf-1, the live model, has 64 units in 1 series, so it is blocked.

## Auto-build (Phase 7), reconstructed daily pools of CS2 + NBA + NFL scored units
- S2, a 40% stat cap (selection only): leg hit rate 62.26% → 61.79% over 35 days and 840 legs. Δ −0.47 (CI −2.01 to +1.19), p = 0.73. Fail. The holdout was not run.
- S1, model-ranked selection: not run, because no layer passed.
- Caveats:
  - These pools are reconstructions, not what members saw.
  - Legs are simulated even-money outcomes, not profit.
  - The 62% top-24 leg rate is on the highest-confidence legs of a day across sports, and differs from the board-wide 53%.

## Error decomposition (descriptive, where projection_mean is saved)
- **CS2** (26,000 units):
  - Projection MAE 4.968 vs line MAE 4.949, so the projection is not closer to the result than the line. This held for kills (5.96 vs 5.91), HS (3.73 vs 3.74) and every period.
  - Signed bias when the model picks Over: projection +0.49, line −0.61. When it picks Under: projection −0.55, line +0.25.
  - So the side comes from the projection's distance from the line, and that distance is mostly noise. This matches the Oct 18 and Nov 16 findings.
- **LoL** (2,154 units): projection MAE 2.93 vs line MAE 2.85. Over picks carry +1.20 projection bias.
- **NBA/NFL/soccer/tennis:** projection_mean is not saved (98–100% missing), so this snapshot cannot decompose them.

## Findings
1. **No candidate improves hit rate at real lines under the frozen gates.** Nothing is promoted. The W48 holdout remains untouched.
2. **Structural (calibration and resolution), NBA/NFL.** Fitted on all pre-cutoff units, the Platt slopes are near zero:
   - NBA points 0.13, rebounds 0.37, assists 0.49, threes 0.64;
   - NFL rec_yds 0.11, rush_yds −0.08, rush_att 0.18, rec 0.37, pass_yds 0.36.

   So within a stat, the printed sm-1 chance barely separates winners from losers at the offered line, and the printed spread is overconfident (NFL log loss 0.787 vs 0.709 after L2). The NFL L2 "gain" is a near-constant Under lean on yardage. That is an ~50% challenger, the kind the owner excluded, and it carries the correlated Under risk. It is **not** a side candidate.
3. **CS2/LoL:** the projection is no more accurate than the line. Every existing shadow arm (fh-1, lc-1, cm-1, cm-2) picks sides worse than live on the same picks. The cm-1 and cm-2 results are interim only; their own forward reviews are unchanged.
4. **The remaining lever is projection inputs, not post-hoc layers.** It is blocked here:
   - NBA/NFL inputs and projections are not saved per forecast.
   - CS2 inputs need about 700 bounded pages from production (about 70 s each server-side).
   - The Nov 16 CS2 kills decomposition (rate term 61% of error; rr-1 failed its holdout) stands as the latest input-level evidence.

## Forward diagnostics (frozen, not promoted)
- **What is frozen:** `forward_layers_1129.json`, internal sha `a90ea442…`, from `freeze_forward.py`.
  - Arms: NFL L2, NBA L2, soccer L1/L2, tennis L1/L2.
  - Each is fitted on all pre-cutoff scored units.
- **How to score:** `forward_score.py <sport> <later last_prematch.jsonl.gz>` scores only units with start ≥ 2026-11-29T00:00Z, with the same comparison code.
- **Review thresholds:** at least 3 new ISO weeks and
  - NFL ≥ 40 games;
  - NBA ≥ 150 games;
  - soccer/tennis ≥ 1,000 scored units, with the censoring fixes (SOCCER_DNP_VOID live; FM zero-settle still off) noted.
- **Use:** for NBA/NFL these measure calibration and resolution only. A side change would need an input-level candidate. Any display change needs an owner preview (Nov 5 rollback).

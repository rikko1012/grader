# Phase 4-7 candidate registration (frozen 2026-11-29, before any outcome-based scoring)

The sha256 of this file is recorded in `PREREG_1129.sha256`. Scorers must refuse to run if it does not match.
Only outcome-blind gates (`gates.py` / `gates.json`) were run before freezing: counts, missing fields, probability convention, open-outcome tabulation. No hit rate, Brier score or log loss had been computed on these units.

## Inputs (frozen)
- `C:/Users/tikic/cs2_scout_ops/data/snap_1128/<sport>/last_prematch.jsonl.gz` and `rows.jsonl.gz`, as hashed in each `MANIFEST.json` (verified 2026-11-29, AUDIT.md section 1). Cutoff is 2026-11-29T00:00Z.
- The settlement version is the snapshot's own (pulled 02:00-06:50Z Nov 29, before b29c5d69). No post-deploy re-read is used.
- Rows after the cutoff form the untouched forward window. They are not read.

## Unit, population, exclusions (all sports)
- **Unit:** one last-pre-start forecast revision per offered line, from the `last_prematch` line view: cs2 `line`, lol `offer`, nba/nfl/tennis `line`, soccer `offer_line`. Population is `seen` (the line view holds only seen rows).
- **Scored units:** outcome in {over, under}.
  - Pushes are counted and reported, never scored as hits or misses.
  - void, pending and unresolved are excluded and reported (gates.json). They are not imputed.
- **Sport-specific exclusions and flags:**
  - NBA: rows with `revision_history_missing=true` are scored **separately**. The primary result uses rows where it is false. Joins use (forecast_id, model_version).
  - Tennis: the 4 `settled_before_start` units are dropped.
  - CS2: `suspect_inplay` rows are dropped, if any.
- **Probability:** conditional on no push, `pc = p_over / (p_over + p_under)`.
- **Baseline side (B0):** `side_shown` where the row has it, else over if pc > 0.5, under if pc < 0.5. Units with pc = 0.5 exactly and no side_shown are dropped.
- **Candidate side:** the argmax of the candidate pc. It is restricted to the offered sides: if only one side is offered (`sides_offered`), the candidate side equals the baseline side.

## Folds
- Expanding window by ISO week of `start`.
- **Development folds:** every week from the second scored week to the second-to-last complete week.
- **Final holdout:** the last complete week before the cutoff, **2026-W48** (Nov 23-28) for every sport. NFL W49 rows are pending and not used.
- A fold for week w fits only on scored units with start in a week before w **and** `settled_at` before the Monday 00:00Z of week w.
- The holdout is scored only for candidates that pass the development gate.

## Candidates (fixed list; no additions after freezing)
Probability layers are fitted on saved chances, never on outcomes from the test fold.
- **L1 (all sports): per-stat logit intercept shift.**
  - `logit pc' = logit pc + a_s`.
  - a_s is fitted by maximum likelihood on the training folds, then shrunk by `n_s/(n_s+200)`.
- **L2 (all sports): per-stat Platt.**
  - `logit pc' = a_s + b_s * logit pc`, fitted by maximum likelihood.
  - Shrunk toward (0, 1) by `n_s/(n_s+400)`.
- **N3 (NBA only): L1 plus a back-to-back shift per stat.**
  - c_s applies when the player's team had a game starting 18-36 h before this start. Team schedules come from all snapshot NBA rows.
  - c_s is shrunk by `n_b2b/(n_b2b+200)`.
  - This is a labelled rerun of gu-1111 P7 (rest).
- **A-fh1, A-lc1, A-cm1, A-cm2 (CS2 only): existing shadow arms on the same pick.**
  - The arm's chance comes from its latest row with made_at before start.
  - Units without an arm row are excluded from that arm's paired comparison; the count is reported.
  - The cm-1 and cm-2 results are **interim development evidence only**. Their own forward clocks and review rules (cm-1: 300 forward matches) are not restarted or replaced by this test.

## Primary metric and gates
- **Primary:** paired hit rate of the candidate side minus the baseline side, on identical scored units, pooled over the development folds.
  - Uncertainty comes from a match-clustered bootstrap (cluster = event/match id), 2,000 replicates, seed 1129.
- **Development gate.** All of the following must hold:
  1. Δhit ≥ +1.0 percentage point.
  2. Holm-adjusted one-sided bootstrap p < 0.05 across that sport's candidates.
  3. Neither the Over-side nor the Under-side hit rate of the candidate's chosen units falls more than 2.0 pts below the baseline's on the same side.
  4. No development week is worse than baseline by more than 3.0 pts on 300 or more units.
- **Holdout gate (W48):** Δhit ≥ +0.5 pt and one-sided bootstrap p < 0.10.
- **Secondary, reported, not gating:**
  - Brier score and log loss (calibration and selection are judged separately).
  - Hit rate and count at chosen-side pc ≥ 0.60 for each arm.
  - Over and Under splits.
  - Results by stat, platform and week.
  - Number of side flips.
- **Promotion:** even a full pass means **forward shadow only**, with owner preview before any live switch (Nov 5 rollback, no ~50% challengers).

## Sports that cannot be promotion-tested (AUDIT.md section 5)
- **Soccer and tennis:** 2 ISO weeks. L1 and L2 are fitted on W47 and scored on W48 as **descriptive only**; no gate applies.
- **LoL:** lol-1f is descriptive only (W43-W45 development; no W48 units). lpf-1 has 64 units in 1 series: blocked.
- **NBA and NFL projection-level candidates (rest in the mean, absence, NFL mean, volume vs efficiency):** blocked from this snapshot.
  - projection_mean is missing on 98% of NBA units and 100% of NFL units, and inputs are not saved.
  - Absence would need as-of injury reports, which are not saved.

## Descriptive decomposition (no gate)
- CS2 and LoL only, where projection_mean is saved.
- Projection MAE vs line MAE (distance to actual), signed bias of projection and of line, by stat, period, week and model-chosen side.

## Auto-build (Phase 7): selection on reconstructed daily pools
- **Pool:** for each start date (UTC), all scored CS2, NBA and NFL units from the primary populations above.
  - This is a reconstruction of the eligible pool (no saved pool exists), not what members were shown.
- **S0:** take the top 24 legs by baseline chosen-side pc, at most one leg per player per day.
- **S2 (selection only):** S0 plus a cap of 40% of the day's legs on any single stat, filled by next-best.
- **S1 (model):** S0 ranked by the best development-passing layer. It is **run only if a layer passes the development gate**; otherwise it is reported as not run.
- **Metric:** paired leg hit rate of selected legs, with a bootstrap clustered by day (2,000 replicates, seed 1129), and Holm correction across the S candidates.
- Dev = W43-W47, holdout = W48. Same gates as above, with the minimum effect of +1.0 pt.
- **Units:** slip outcomes are reported only as simulated even-money legs. They are not profit, and no verified payout claim is made.

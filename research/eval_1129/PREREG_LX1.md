# lx-1 registration: lines above or below a player's usual line (frozen 2026-11-29, before any lx-1 scoring)

Owner, 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

This file registers the **outcome test** of whether the deviation itself should move a side. The reason lookup is a separate display feature, shown at weight 0. The reason categories cannot be tested from snap_1128, because pre-game news is not joined there. They will get their own registration once the pre-game news archive is joined.

## Inputs and units
- **Inputs** are the same as PREREG_1129, using `score.load()`: snap_1128 last_prematch line view, the same exclusions, `pc` and the baseline side.
- **Units** are the CS2, NBA and NFL primary populations. NBA excludes `revision_history_missing`.
- Soccer, tennis and LoL are descriptive only, for the reasons given in PREREG_1129.

## Usual line (computed from lines only; outcomes are never read)
- **Key:** the same player, stat, period, platform and line_type.
  - Player key: `player_id`, else `player_slug`, else `player_name`.
  - Line_type null counts as standard.
- **Prior lines:** every line-view unit of that key, in any outcome state, whose start is at least 6 h before this unit's start.
  - A player's line from earlier on the same day is not used.
  - The 10 most recent are kept, one per event (the latest per event).
- **Usual line:** the median of those prior lines. At least 3 prior events are required; otherwise the unit has no usual line and is never flipped.
- **Deviation:** `d = line - usual` and `r = d / max(usual, 1)`.
  - **Raised:** r ≥ +0.10 and d ≥ +1.0.
  - **Lowered:** r ≤ −0.10 and d ≤ −1.0.

## Candidates (3 per sport, Holm correction within each sport)
- **X1 (follow a raise):** on a raised line where the baseline side is Under, the candidate side is Over.
- **X2 (follow a cut):** on a lowered line where the baseline side is Over, the candidate side is Under.
- **X3:** X1 and X2 together.

The one-sided-line rule from PREREG_1129 still applies: if only one side is offered, the candidate side equals the baseline side.

## Folds, metric, gates
- **Folds:** development weeks as in PREREG_1129 (CS2 W42–W47, NBA/NFL W44–W47). The holdout is W48. These are fixed rules with no fitting, so a "fold" is just the week of the unit.
- **Primary metric:** the paired hit-rate difference over **all** scored units, with a match-clustered bootstrap (2,000 replicates, seed 1129).
- **Minimum practical improvement: +0.3 pts.** These rules flip only a subset, and every unit stays graded, so the graded count is unchanged by construction.
- **Development gate.** All of the following must hold:
  - Δ ≥ +0.3 pts.
  - Holm-adjusted one-sided p < 0.05.
  - The candidate's hit rate on the flipped units is at least 50%.
  - Neither side's hit rate falls more than 2 pts.
  - No week with 300 or more units is worse than baseline by more than 1.0 pt.
- **Holdout gate:** Δ ≥ +0.15 pts and one-sided p < 0.10.
- **Reported alongside:**
  - counts of raised and lowered units;
  - baseline hit rate by deviation bucket and side (r < −0.10, −0.10 to −0.03, ±0.03, +0.03 to +0.10, > +0.10);
  - hit rate on the flipped units;
  - Over share.
- **A pass** means a forward shadow and an owner preview, never a direct live switch (Nov 5 rollback; correlated Over/Under risk).

# rc-1 post-freeze notes (2026-12-03, final verification)

`RC1_PREREG.md` stays exactly as frozen in 906f4891 (its hash is cited). This file records corrections and
sensitivities found after scoring. None of them changes the verdict: the guard FAILED P1, and
`SCOUT_ROLE_CHANGE_GUARD` stays OFF.

## What the owner asked, and what rc-1 does not do

- The owner asked "Why am I seeing 99% hit rate props". The number is the model's chance (sm-1, history only). It is
  not a measured hit rate. Historically these rows won about 54-59% (hi99 history: NFL p >= 0.95 went 56-39, and
  0.90-0.95 went 41-34).
- rc-1 changes no printed chance. With the flag on, the 99.6% rows still print 99.6% and still top a board sorted by
  Grader chance. Only the letter (A -> Lean) and the stake (1U -> 0U) change.
- "Role change" is the hypothesis that motivated the rule. It was never tested per player. The rule reads only the
  chance.
- The pre-game tags (logs/hi99_history_1203/list_ge95.txt) split the >= 0.95 NFL entries as follows:
  - 59: line well above the player's own mean
  - 47: fewer than 3 games of history
  - 14: line near the player's own mean
  - 26: QB new or backup starter (4: regular starter)

## Corrections to the prereg's disclosure

- **Outcomes already seen.** Before the freeze, the hi99 diagnosis had scored the 0.90-0.95 bin as well as the
  >= 0.95 rows. `per_prop.json` was written at 16:13:01, and `PREREG.md` at 16:27:41. That file shows NFL 0.90-0.95 at
  41-34 and p >= 0.95 at 56-39. The grid floor and the shipped RC_T (0.90) were therefore chosen with the 0.90-0.95
  outcomes already known.
- **cf-1 can be reconstructed.** Every pass_yds side is a cf-1 Lean (live cal-mi identity fallback), so cf-1 can be
  rebuilt, and `preview.py` already applies it. P1 as scored counts 4 pass_yds demotions (3-1) that the live rule
  cannot make. A reviewer re-walked the data with pass_yds removed and T re-chosen in each fold:
  - Δ = -0.0003 pt, CI [-0.23, +0.21], demoted 17-14. The verdict does not change.

## Sensitivities

- **P1.** Δ = -0.007 pt (CI [-0.19, +0.16] pt): no measurable change in the lettered hit rate. Read this as "no
  effect detectable", not as a decisive failure.
- **P1b settlement bounds.** Four props the walk-forward would demote were dropped as unresolved (player not in the
  final box). All four are Unders with p between 0.973 and 0.998.
  - If they are voided, the demoted rows stand at 16-13 (55.2%).
  - If they settle as zero-stat Under wins, as PrizePicks and Underdog do for a player who played with no stats, the
    demoted rows go to 20-13 (60.6%). That is at or above the A floor of 0.60, so P1b FAILS.
  - This figure is the reviewer's re-score; it was not re-derived here.
- **RC_T 0.90 has no out-of-sample evidence.** Every walk-forward fold that demoted anything chose T = 0.97 or 0.95.
  The one fold that chose 0.90 (2026-11-30) demoted 0. Effect on the live board: 0.97 changes 9 rows and 0.90 changes 40 (builder, 22:20Z). On the 22:46Z board it is
  10 rows at 0.97, 20 at 0.95, and 47 rows across 9 players at 0.90.
  Switching on at 0.90 would apply a setting that was never tested.

## Code changes made at final verification (flag-off output unchanged; golden regenerated independently on origin/main)

- **Same basis as sg-2.** The `< CERTAIN_P` upper bound is gone. sg-2 "certain" holds on the UNCONDITIONAL chance
  and returns before rc-1. An integer-line row whose no-push chance is >= 0.999 but whose unconditional chance is
  < 0.999 used to keep its A at about 99.9%. It is now a Lean. The walk-forward never lettered p >= 0.999 rows either.
  Test: `test_push_mass_gap_row_is_demoted_not_left_as_a`.
- **Tooltip states only what the rule checks.** `RC_WHY` was "the line is far outside this player's game history,
  which points to a role change". That is an unverified cause, and the owner's Oct 16 rule bans unsure labels on
  member pages. It now reads "Shown as Lean: Grader's chance on this side is 90% or higher, not counting pushes".
  The wording is still an owner call. Test: `test_member_reason_states_only_what_the_rule_checks`.

## Switch-on blockers (unchanged, open)

1. The gradecheck and the public record re-derive letters from chances, so they would still count an rc-1 row as A.
   They need a shown-as-rc mark like shown_cf / calfb. `cf_marks` keys on `x.cfb`, which rc-1 never sets.
2. With `SPORTS_NFL_PMF_CAP` on, the cap repairs the chance to about 0.90. The trigger would then need the pre-cap
   chance.
3. The stake is an owner call: 0U (the cf-1 precedent) or the ua-1 Lean stake of 0.5U.
4. In the slip pool, an rc-1 row's exclusion reason reads "calibration not fitted" (sports/slips/pool.py, cf-1
   wording). It needs its own text.
5. Tooltip vs printed chance: the trigger reads the RAW chance. Once NFL display calibration or pc-cap is on, a row
   could print, for example, 62% beside "90% or higher" (test_trigger_reads_the_raw_chance_not_the_displayed_one). NFL
   raw = shown today, so no live row is affected. The wording or basis is an owner call before switch-on.
6. RC_T: pick a value the folds actually tested (0.97 / 0.95), or run a fresh forward test at 0.90 on games no one
   has seen yet.

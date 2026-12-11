# Dota fantasy letters evaluation (DOTA-FAN-L1)

Status: revision 1, registered 2026-12-11. No fantasy forecast had been made at registration. The flag
`SCOUT_DOTA_FANTASY_FORECAST` has never been set on the live service: the live capture status of 2026-12-11 carries no
fantasy block, and the flag is merged but unset since PR #123. **No result exists.**

DOTA-FAN-1 (FANTASY_EVAL_PROTOCOL.md, revision 2, sha256 03d96960...) is unchanged. It decides only whether fantasy
estimates may be proposed for display as "Model estimate", and it excludes letters. This protocol is the separate,
stricter test that a fantasy cohort must pass before a letter, a stake or a slip leg can even be proposed. Its thresholds
match amendment A1, extended with the line-anchored comparator, and are evaluated on the same journal. Neither
protocol's verdict implies the other's.

## 1. Population, selection, outcome

- Underdog "Fantasy Points in Games 1+2" standard lines and the cohort `dota-fantasy-1+<hash>` in `fantasy.db`.
- Population, eligibility, selection (the last eligible forecast at least 30 minutes before start) and the Underdog
  statuses are exactly DOTA-FAN-1 sections 1-2 (`dota_fantasy.observed_result`).
- Scoring formula ud-dota-fp-1 (Kill 3, Assist 2, Death -1, Last hit 0.02; maps 1 and 2 summed; integer cents; a total
  equal to the line is a void tie). Owner-confirmed 2026-12-03 and identical to Underdog's help centre.
- A new formula version or a new model hash is a new cohort. Cohorts are never pooled.

## 2. Cell

(underdog, fantasy Maps 1-2, scored side). Underdog lists the Over only, so the only cell today is the Over cell. A
side the platform does not offer never forms a cell, and no Under count is required. The scored side is the side
`gradecore.policy.grade_offer` chooses among the offered sides. A forecast whose model favours the unoffered Under
belongs to no cell: it is counted and never scored as an Over pick.

## 3. Coverage minimums (below any of them the cell is `not_evaluable_yet`)

1. At least 7 days since the cohort's first selected forecast.
2. At least **300 decided legs** in the cell.
3. At least **60 distinct DLTV series** among them.
4. DOTA-FAN-1 section 4 coverage: at least 70% of the distinct props seen 30 minutes before start have a selected
   forecast.
5. At most 20% of non-pending legs are unknown / `unknown_possible_forfeit`.

## 4. Thresholds (all must pass at a look; level 1 - 0.05 / 4 two-sided; match = DLTV series id; `cluster_ci`, B 2,000, seed 7)

- L1. Beats the line-anchored baseline. C0 is the line read as the market median, giving P(Over | decided) = 0.5. The
  upper bound of the paired per-leg log-loss difference interval (model minus C0) must be below 0.
- L2. Beats the history baseline frozen in each body (`history_baseline`, DOTA-FAN-1 section 5). The upper bound of the
  paired log-loss difference interval (model minus history) must be below 0.
- L3. Calibration: every 5-point bin with at least 30 decided legs has |hit - stated| <= 3 points, and at least one bin
  holds 30.
- L4. Containment on the last 300 decided legs: |mean stated - hit rate| <= 2.5 points, and the match-clustered 95% EV
  interval at Underdog's standard break-even (`gradecore.payouts`) lies wholly above 0.
- L5. The match-clustered 95% hit-rate interval is not wholly below 50%.
- Reported at every look, not a threshold: the joint-minus-independence log-loss difference (DOTA-FAN-1 primary).

## 5. Looks and decision

- Before look 1 owner tools show counts only.
- Look 1 is the first daily run with every coverage minimum met. Each later look comes after 150 more decided legs, with
  at most 4 looks.
- Verdicts: `not_evaluable_yet`, `not_passed_at_look`, `failed` (look 4 without a pass; the cohort is closed), and
  `eligible_for_owner_review`.
- **Promotion is never automatic.** A fantasy letter needs all three of the following, and none of them exists today:
  - a code change to `gradecore.dota_policy` that reads DOTA-FAN-L1 look artifacts;
  - the intact artifact for the exact cohort;
  - the owner's explicit promotion flag naming it.
  An explicit owner decision can override this, as with `SCOUT_DOTA_GRADES_OWNER_ON`. Such an override must be recorded
  as an override, never as a pass.
- No threshold, bin, comparator, cell or selection rule changes after any fantasy outcome has been seen.

## 6. Registered limitations

- The real-line history for Underdog fantasy is thin. Only boards saved on 2026-12-02/03 and 2026-12-10 are held
  locally. The production line journal (`lines.db`, captured since 2026-12-03) sits on the Render disk, and pulling it is
  an owner-run step.
- Underdog's "CS/LH" may not count exactly what DLTV `last_hits` counts (neutral creeps). This cannot be checked from
  the help page.

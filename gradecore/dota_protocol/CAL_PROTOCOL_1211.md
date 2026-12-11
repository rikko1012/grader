# Dota calibration layer cal-dota-1: walk-forward check (DOTA-CAL-1)

Status: registered 2026-12-11, before any calibrated chance was computed or scored on real legs. Owner request (Dec 11):
"we have enough dota data go through our history and add grades". Evidence class of every number this produces:
**walk-forward historical**, never a prospective look. It does not edit, replace or re-run DOTA-REL-1 (EVAL_PROTOCOL.md);
its thresholds and look 1 (2026-12-11 04:34Z, not_passed_at_look) stand as they are.

Honesty note, fixed now: the legs scored here (cohort `dota-lane-2+9338c51d5391`, settled up to the export) were already
scored once by DOTA-REL-1 look 1. They are not untouched. A pass here is evidence for a new cohort, not a release on its own.
Legs settled after the look-1 export are the first untouched ones and are reported apart.

## 1. Data

- Legs = the DOTA-REL-1 selected, settled legs of the cohort, exactly as `gradecore.dota_release.select` + `settle` +
  `pooled` produce them from the release rows (`dota_release_export.py`), oldest first by (made_at, forecast_id).
  Exported read-only by `dota_cal_export.py` (no look is spent; `dota_release.run` is never called).
- No DEV-1 history enters the fit: DEV-1 has no offered lines, and this check is about chances at real offered lines.

## 2. Calibration target and candidates (fixed now, no others)

All candidates map the engine's decided chance of the Over, `po = p_over / (p_over + p_under)`, to `po'`; then
`pu' = 1 - po'`. The picked side is re-chosen by the shared `policy.grade_offer(po', pu', offered sides, platform)` (so a
candidate may move a pick to the other side; a one-sided line keeps its only side). Fit target: `y = 1` when the actual is
above the line, `0` when below, on every decided training leg (pushes, voids, withdrawn and pending legs are not fitted).
Fit = maximum likelihood (log loss), parameters clamped as stated.

| id | name | form | parameters |
|----|------|------|------------|
| K0 | identity | po' = po | none |
| K1 | shrink to 50% | po' = 0.5 + s (po - 0.5) | s in [0, 1] |
| K2 | Platt | logit po' = a + b logit po | a in [-2, 2], b in [0, 1.5] |
| K3 | Over/Under intercept | logit po' = a + logit po | a in [-2, 2] |

logit uses po clamped to [0.001, 0.999].

## 3. Walk-forward rule

For each scored leg L, its calibrator is fitted only on legs T with `T.start_at + 8 h <= L.made_at` (the result of T was
known before L's forecast existed; 8 hours covers a best-of-3 and result storage). A whole DLTV series is therefore never on
both sides. Fewer than 150 decided training legs -> the leg is scored with K0 (identity) for every candidate.

## 4. Split, choice and scoring

- Held-out = the last 300 pooled decided legs under K0 ordering (the ct-3 window size, DOTA-REL-1 rule 5). Development =
  every earlier leg.
- Choice: the ONE candidate with the lowest mean walk-forward log loss on the development legs (picked-side chance, every
  development leg scored with its own walk-forward calibrator). Ties -> the lower id. Only the chosen candidate can pass.
  The other candidates are reported as description only.
- Scoring on held-out legs, chosen candidate: DOTA-REL-1 rules 3, 4, 5 and 6 exactly as
  `gradecore.dota_release.full_thresholds` computes them (rule 3 against C1 at the 98.75% level; rule 4 every 5-point bin
  of the picked population within 3 points; rule 5 ct-3 on the last 300 decided legs; rule 6 stat containment). No
  threshold is reimplemented or changed here.
- Reported separately: Over picks and Under picks (n, stated, hit, gap, EV interval), by platform, and the K0 numbers on the
  same held-out legs.

## 5. Decision

- Pass = all four rules pass on the held-out legs for the chosen candidate. Then (and only then) the calibration may be
  implemented as a new versioned cohort `dota-lane-2+9338c51d5391+cal-dota-1` behind `SCOUT_DOTA_CAL_1211` (default OFF),
  with its own artifact schema (`dota-cal-walkforward-1`, method "walk-forward historical"), never shaped as a DOTA-REL-1
  look; letters still need the owner's promotion flag for that cohort id. Stakes come from the shared gradecore rules;
  sub-threshold picks stay "Lean Over/Under".
- Otherwise: no letters. The report names each failing rule and by how much.

## 6. Known structural limits (written before scoring)

- Rule 5 needs the match-clustered EV interval of the last 300 picked legs above 0. EV depends only on outcomes, the picked
  side and the break-even (about 57.7% for a 3x two-pick). A calibrator that keeps every picked side cannot change it; only
  side changes (K2, K3) can. Look 1 (ct-3 scores the last 300 of its 689 decided legs) had EV interval [-0.157, 0.103]
  and gap -0.040 on that window. Mean EV, hit rate and stated chance were not in the saved summary; any figure for them
  written before the legs are exported is an inference, not a look-1 number.
- Amendment 1 (2026-12-11, before any leg was exported or scored): the line above was corrected to say which look-1
  numbers are read and which are inferred; the held-out report also splits two-sided lines from one-sided lines. No
  candidate, split, rule or decision changed.
- Rule 4 has no minimum bin size: a bin holding one or two legs (for example a one-sided Over-only line whose Over chance is
  under 50%) can fail it alone.

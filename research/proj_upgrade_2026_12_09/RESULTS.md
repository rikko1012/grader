# proj-upgrade-1209 (FACTOR_AUDIT round 11) - results, 2026-12-09

**Verdict: neither eligible candidate passed. No candidate demonstrated a reliable improvement at real lines on the TEST
window. Nothing that moves grades ships: no flag, no model tag, no grader change.** Research files only.

- Definitions frozen and pushed before any outcome was computed: commit `68a20b5d` (2026-12-09 11:26 -06:00),
  `PREREG.md`. Scored with `score.py fit` then `score.py test`, once each.
- Post-freeze deviation (code only, no definition change): the TEST run's first attempt crashed while WRITING the verdict
  (numpy bool not JSON-serialisable) after all numbers were computed; gates are now cast to bool. The rerun is deterministic.
- Data: picks pull sha256 `fb9273ce...ac10` (46,485 rows). First-grade rows, real PrizePicks / Underdog standard lines.

## FIT (Oct 20 - Nov 21; 457 matches) - development evidence, w chosen here

| arm | w | graded | live hit | cand hit | diff pts [95%] | flips | flipped rows: live / cand hit | MAE covered rows: live / cand / line |
|---|---|---|---|---|---|---|---|---|
| SH kills | 0.5 | 10,310 | 51.85 | 51.98 | +0.13 [-0.35, +0.59] | 489 | 48.7 / 51.3 | 6.317 / 6.264 / 6.275 |
| **SH kills (chosen)** | 1.0 | 10,310 | 51.85 | 52.34 | +0.48 [-0.50, +1.53] | 1,422 | 48.2 / 51.8 | 6.317 / **6.247** / 6.275 (cand - live -0.070 [-0.132, -0.005]) |
| SHp placebo | 1.0 | 10,310 | 51.85 | 51.33 | -0.52 [-1.57, +0.54] | 1,860 | 51.5 / 48.5 | 6.317 / 6.740 |
| **HK HS (chosen)** | 0.5 | 8,243 | 54.91 | 55.13 | +0.22 [-0.36, +0.78] | 428 | 47.9 / 52.1 | 3.898 / 3.882 / 3.922 |
| HK HS | 1.0 | 8,243 | 54.91 | 54.45 | -0.46 [-1.51, +0.64] | 1,326 | 51.4 / 48.6 | 3.898 / 3.891 |
| HKp placebo | 0.5 | 8,243 | 54.91 | 54.90 | -0.01 [-0.55, +0.54] | 433 | 50.1 / 49.9 | |
| TT kills (diagnostic) | 0.5 / 1.0 | 10,310 | 51.85 | 51.76 / 51.51 | -0.10 / -0.34 | 326 / 771 | 51.5 / 48.5; 52.3 / 47.7 | 6.322 / 6.344 |

## TEST (Nov 22 - Dec 9; 271 matches) - the gating run

| arm | w | graded (matches) | covered | live hit | cand hit | diff pts [95%] | one-sided p / Holm | Over hit live -> cand | Under hit live -> cand | Over share | halves (to Nov 30 / Dec 1+) | flips (to Over) | flipped: live / cand hit | staked rows diff | MAE covered: live / cand / line |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **SH kills** | 1.0 | 5,548 (271) | 2,292 | 54.16 | 53.50 | **-0.67 [-2.02, +0.56]** | 0.85 / 1.00 | 53.42 (2,819) -> 52.84 (2,744) | 54.93 (2,729) -> 54.14 (2,804) | 50.8 -> 49.5 | +0.14 / -1.17 | 741 (333) | 52.5 / 47.5 | -0.22 [-1.49, +1.12] (2,270) | 5.738 / 5.741 / 5.777 |
| SHp placebo | 1.0 | 5,548 | 2,292 | 54.16 | 53.05 | -1.12 [-2.58, +0.32] | | 53.42 -> 52.42 | 54.93 -> 53.65 | 48.9 | -0.09 / -1.75 | 986 | 53.1 / 46.9 | | 6.180 |
| **HK HS** | 0.5 | 4,649 (267) | 3,046 | 54.31 | 54.10 | **-0.22 [-0.90, +0.49]** | 0.74 / 1.00 | 54.71 (2,206) -> 54.26 (2,324) | 53.95 (2,443) -> 53.94 (2,325) | 47.5 -> 50.0 | +0.56 / -0.70 | 234 (176) | 52.1 / 47.9 | +0.05 [-0.41, +0.49] (1,973) | 3.735 / 3.733 / 3.775 |
| HK HS (w = 1, not gating) | 1.0 | 4,649 | 3,046 | 54.31 | 53.73 | -0.58 [-1.89, +0.73] | | 54.71 -> 53.91 | 53.95 -> 53.55 | 49.8 | +0.39 / -1.18 | 679 | 52.0 / 48.0 | -0.76 | 3.754 |
| HKp placebo | 0.5 | 4,649 | 2,865 | 54.31 | 54.01 | -0.30 [-1.03, +0.40] | | | | 49.1 | | 228 | 53.1 / 46.9 | | |
| TT kills (diagnostic) | 0.5 | 5,548 | 2,292 | 54.16 | 54.27 | +0.11 [-0.48, +0.70] | | 53.42 -> 53.51 | 54.93 -> 55.06 | 51.0 | -0.71 / +0.61 | 196 | 48.5 / 51.5 | 0.00 | 5.743 |
| TT kills (w = 1) | 1.0 | 5,548 | 2,292 | 54.16 | 54.06 | -0.11 [-1.01, +0.76] | | | | 51.7 | -1.27 / +0.61 | 426 | 50.7 / 49.3 | **-0.84 [-1.51, -0.20]** | 5.775 |

Gates (PREREG G0-G7): SH fails G1, G2, G3 (both sides lower), G6; passes G0, G4, G5, G7. HK fails G1, G2, G3 (Over lower), G6;
passes G0, G4, G5, G7. Full numbers: `results_fit.json`, `results_test.json`.

## Reading

- **SH (model's within-team share x book team total).** On FIT it was the first CS2 kills projection in these rounds to beat the
  posted line on MAE (6.247 vs line 6.275, and -0.070 [-0.132, -0.005] vs live). That did not carry to TEST: MAE identical to
  live (5.741 vs 5.738), and its 741 side flips lost (47.5% vs 52.5%). No demonstrated improvement from this candidate.
- **HK (model HS share x the same player's kills line).** Flat on MAE and on hit rate on both windows; its flips lost on TEST.
- **Decomposition (TT diagnostic):** neither half of the live projection's distance from the line - the team-total part
  (rounds / strength / team kills) or the within-team player-share part - showed a usable signal on TEST once the other half
  was replaced by the book. The live side (54.2% kills, 54.3% HS on TEST) did at least as well as either half alone.
- The live board itself ran better on TEST than on FIT (kills 54.2 vs 51.9; HS 54.3 vs 54.9).
- Limits: first-grade rows only (not the grade at lock); team identity by team name on the row; candidates defined on 41%
  (SH) / 66% (HK) of rows because every teammate's / the kills line had to be first-graded at or before the scored row; one
  pull; TEST covers 271 matches, so a real effect inside the CIs (about +-1.3 pts for SH) cannot be ruled out.

## Corrections (2026-12-09, appended after review; the text above is kept as first written; verdicts unchanged)

1. **HK gates:** HK fails G3 on BOTH sides (Over 54.71 -> 54.26, Under 53.95 -> 53.94), not "Over lower" only.
2. **Decomposition line:** "The live side did at least as well as either half alone" overstates it: TT at w 0.5 was +0.11
   [-0.48, +0.70]. Correct wording: neither half was distinguishable from the live side on TEST.
3. **SH on FIT:** "the first CS2 kills projection in these rounds to beat the posted line on MAE" was not tested against the
   line, and w was chosen on that same window. Correct wording: on FIT, SH's MAE point value (6.247) was below live (6.317) and
   the line (6.275); only the difference vs live has a CI (-0.070 [-0.132, -0.005]).
4. **TEST window:** untouched for these candidates, but other studies listed for Dec 1-5 (e.g. the Dec 3 prop-separation
   review, the Dec 4 grade checks) likely read live CS2 outcomes inside Nov 22 - Dec 9 in aggregate. It was not a blind window
   for the board as a whole. **Round 11 has now read it: the next CS2 projection test must be scored on forward matches only
   (starts after this commit).**

## Round-9 forward review: R2_m1_0u (Map 1 staked -> 0U), scored 2026-12-09

Registered 2026-11-21 (FACTOR_AUDIT round 9: forward review at >= 100 staked Map 1 lines over >= 5 matches). Scorer
`r2_m1_forward.py` (committed before scoring) runs the FROZEN rule file (sha256 `cabf07b5...` checked against
`audit_1121/round2/cs2/FREEZE.sha256`) and the frozen round-1/2 judge helpers (`scored`, `pops`, `summ`, `boot_delta`, imported
unchanged). Forward rows: unit_main rebuilt from this pull (first grade per line, deduped across books), starts Nov 22 - Dec 9
(after round 9's holdout). Floor met: 533 staked Map 1 lines / 39 matches. Caveat: unit_main is rebuilt from the pick log by
the same definition, not by the original audit_1121 builder. Since Nov 30 (units on all props) the staked population is
larger, so this is a different stake regime from the one the rule was found on.

| population | base W-L (hit) | rule W-L (hit) | delta [95% day-clustered] p | match-clustered | Over share | bad days (of 18 counted) | per day |
|---|---|---|---|---|---|---|---|
| STAKED (primary) | 2,055-1,532 (57.29%) | 1,819-1,313 (58.08%) | +0.79 [-0.14, +2.36], p 0.13 | [+0.12, +1.53], p 0.02 | 53.5 -> 54.1 | 5 -> 5 | 201.5 -> 174.8 |
| gated-out Map 1 staked | 236-219 (51.87%) | | | | | | |

**Verdict: does not pass** (gate 1: day-clustered p 0.13, and no fewer bad days; gates 2-3 pass). The match-clustered
interval is above 0 but it is the secondary cluster in that registration. No change. The Map 1 gate would also collide with
the Nov 30 owner decision (stakes on every prop), so a future pass would still be an owner call.

# proj-upgrade-1209 - pre-registration (FACTOR_AUDIT round 11), written 2026-12-09 BEFORE any outcome was computed

Owner request 2026-12-09: real grader updates, better projections. Owner decomposition rule (Nov 13): test the round-count /
team-strength part and the player-rate part of the kills projection SEPARATELY, at real offered lines, chronologically.

**No outcome of any candidate below has been computed on any window when this file is committed.** The only numbers looked
at are counts (`counts_out.txt`: rows, coverage, side flips; no actual, hit or result field is read - TEST outcome fields are
removed by the loader).

## What is new (not a re-run)

Every earlier CS2 round (1-10, kills_1116 K1-K10, r7, line_gap lg-1) changed the projection with a stat factor or used
another platform's line for the SAME player and stat. None used the book's lines for the OTHER players of the team, or the
book's kills line for the same player's headshot prop. These two candidates split the live projection's distance from the line
into two parts and keep only one:

    log(lam_i / line_i) = log(share_model_i / share_book_i) + log(sum lam_team / sum line_team)
                          [player-rate part: who on the team]   [team part: rounds, strength, total kills]

- **SH (team-share kills):** `lam' = lam_i / sum(lam_team) * sum(line_team)`. Keeps the model's player-rate part (the model's
  share of the team's kills) and takes the team total from the book's own five lines. The side flips only where the model and
  the book disagree on how the team's kills split between its players.
- **HK (headshots from the kills line):** `lam'_hs = lam_hs * line_kills / lam_kills` (the same player's kills line on the same
  book, map scope and match). Keeps the model's headshot share and takes the kills underneath from the book. Prior evidence
  (FACTOR_AUDIT round 7 diagnosis, Oct 15): most HS error comes from the kills under it, and the kills line is no worse than
  the projection (kills_1116 baseline).
- **TT (team-total kills) - DIAGNOSTIC ONLY, never promotable:** `lam' = line_i * sum(lam_team) / sum(line_team)`: the other
  half of the split (all five players move the same way: correlated by construction). Reported so the decomposition is
  complete.

These are **market-informed** candidates (book lines enter the projection, like rr-1 / pl-2), not HLTV stat inputs. Stats stay
HLTV-only. Registered as such.

**Blend weight.** `lam_w = lam * (lam' / lam) ** w`, w in {0.5, 1.0}, chosen on FIT only (highest FIT hit-rate diff; ties ->
w = 1). TEST is scored once at the chosen w (w = 1 also reported, not gating).

**Placebos** (same flip machinery, information removed):
- SHp: the model lambdas permuted at random among the 5 teammates (seed per group), then SH.
- HKp: the kills `line / lam` ratio taken from a random OTHER player's kills row in the same match / book / scope (seed per row).

## Data (frozen)

- `/admin/picks.json`, all 46,485 rows (cutoff_id 46485), paged 1,000 rows, one call at a time with `/health` between calls,
  pulled 2026-12-09. File `cs2_scout_ops/data/picks_1209_cut46485.jsonl.gz`, sha256
  `fb9273ce5051504738e0683b87a634115a0722206faf8474882559ffdd33ac10` (the loader refuses any other file).
- Each picks row is the **first published grade** of its line ("first grade" rule, as rounds 8-9 unit_main); later regrades are
  in the forecasts table and are not used.

## Population (pu_data.load + graded)

- Board rows: `on_board` 1 or 2, book PrizePicks or Underdog, `test` != 1, not a hidden BO3.gg-route row
  (`lm0.live_source` ends `-bo3` and logged from 2026-10-28T17:32:15), logged before its own listed start, lambda present.
- Scored: standard line type, status settled, numeric actual, actual != line (pushes out), live pick More / Less.
- One row per board line per book (what members saw); the same line on both apps = two rows. CIs cluster by match.
- Canonical match = HLTV match id from the row's settlement, else `hltv-<id>` slug, else the single HLTV id of the slug's
  siblings, else the slug; one start per canonical match (most common listed start).
- **FIT** = canonical start 2026-10-20 (cm-2 live) .. 2026-11-21. **TEST** = start on/after 2026-11-22T00:00Z to the pull
  (Dec 9). TEST is after every earlier read of outcomes I could find (audit_1121 read to Nov 21; eval_1129's W48 holdout was
  never scored). Counts: FIT 18,553 rows / 457 matches; TEST 10,197 rows / 271 matches (kills 5,548, HS 4,649).
- Graded population per candidate = every scored row of that prop (kills for SH / TT, HS for HK). Rows where the candidate is
  not defined keep the live side, so the graded count cannot change.

## Inputs and timing (no look-ahead)

- Context rows = board rows of the same canonical match, book, stat, map scope, standard line type, **logged (first graded) at
  or before the scored row's own logged_at** (ties on time: id <= the row's id). Each player's latest such row gives his line
  and the model lambda of that grade.
- SH / TT defined only if exactly 5 distinct players of the row's team (team name on the row) have such a row, the scored
  player among them. HK defined only if the same player (name, case-folded) has such a kills row with lambda > 0.
- **Side rule:** the live pick flips only when the candidate projection is on the other side of the line from the live
  projection. Rows whose live pick already disagrees with its own projection side (953 FIT / 542 TEST) keep the live pick.

## Pass rule (all must hold, TEST, per eligible candidate SH and HK; family size 2)

- G0: FIT hit-rate diff at the chosen w > 0.
- G1: paired hit-rate diff (candidate - live) on the prop's full graded TEST population, match-clustered bootstrap
  (2,000 draws, numpy default_rng(20261209), clusters sorted), 95% CI lower bound > 0.
- G2: Holm-adjusted one-sided bootstrap p < 0.05 over {SH, HK}.
- G3: Over hit and Under hit (rate among the candidate's Over / Under picks) each not lower than live's (point).
- G4: graded count unchanged (by construction).
- G5: Over share not more than 3 points further from 50% than live's.
- G6: both TEST halves (starts before / from 2026-12-01) diff >= 0 (point).
- G7: diff > its placebo's diff (point).

Reported, not gating: flipped rows' hit live vs candidate; staked rows (units > 0); w = 1 on TEST; MAE of lam', lam and line on
covered rows (supporting only); TT.

**If a candidate passes:** default-OFF flag, new model tag in MODEL_VERSIONS.md, board preview (sides / letters / stakes that
would change on the live CS2 board, Over / Under split) before any switch-on; owner decides. **If none passes:** nothing that
moves grades ships; this file and the results are committed.

Files: `pu_data.py` (loader, masks TEST outcomes), `cands.py` (candidates, no outcome read), `counts.py` -> `counts_out.txt`,
`score.py` (`fit` then `test`).

# rc-1 role-change guard: pre-registered walk-forward rule

Frozen 2026-12-03, before any scoring script read an outcome. Only outcome-blind counts had been run
(`C:/Users/tikic/cs2_scout_ops/logs/nfl_role_change_1203/counts_blind.txt`: rows / props / games per game-day per chance
bin). After scoring, the grid, units, data, objective and pass rules below do not change. Any other cut is labelled
exploratory.

Honest caveat: outcomes of the >=0.95 rows were already public in the task text, in the nflfix docstring
(`p >= 0.95` went 55-63) and in the hi99 history diagnosis. So the threshold is chosen by rolling origin from a fixed grid,
never fixed by hand. Real confirmation is forward: NFL week 13 onward.

## What rc-1 is

Owner question (Dec 3): "Why am I seeing 99% hit rate props". The 95-99.6% rows are sm-1 chances on lines the books set
for a role the player's history does not contain: a backup QB starting, a depth receiver or tight end promoted, a back
returning to RB2. The model only sees history, so it puts the book line deep in its tail.

The only quantity that exists both in saved history and on the live board is the model's own chance at the offered line.
The NFL rows carry no projection mean and no PMF (`missing_projection_mean: true`). So rc-1 defines "the line implies a
role far from history" in the model's own terms: the model puts at least T of its decided mass on one side of the
offered line.

**Rule G(T):** an NFL quote whose lean side's raw conditional chance (side / (P(Over) + P(Under)), the forecast's own
chance, read before any display calibration) is in [T, 0.999) keeps its side, projection and chance, but its letter
becomes Lean, with 0U and no slip leg. Rows at >= 0.999 are already held by sg-2 "certain" and are unchanged.

rc-1 never changes a side, a projection or a printed chance. It is containment of the letter and stake only, not an
accuracy change.

## Data (read-only, offline)

- **D1, snapshot block.** `C:/Users/tikic/cs2_scout_ops/data/snap_1128/nfl/last_prematch.jsonl.gz`.
  - view = line, population = seen, outcome over / under. These are sm-1 forecasts made before 2026-11-29T00:00Z: the
    latest pre-start revision per offered line x platform.
- **D2, week-12 block.** The same file's `pending` rows whose event has an ESPN summary in
  `C:/Users/tikic/cs2_scout_ops/logs/hi99_history_1203/espn_w12/`.
  - They are settled at the row's own line with `sports.espn.parse_summary` from this branch.
  - A tie is a push. A player absent or a stat missing is unresolved. Both are excluded.
  - These are revisions from before 2026-11-29T00:00Z, not the last pre-lock revision, so D2 is also reported alone.
- **Chance:** p = max(p_over, p_under) / (p_over + p_under); side = argmax.
- **Letter (rg-1 bands):** A >= 0.60, B >= 0.5559, C >= 0.5345, else Lean. "Lettered" = A, B or C with p < 0.999.
- **Game-day:** the UTC date of (start - 10 h).
- **Primary unit, one per prop:** one row per (event, player, stat), the row at the median offered line, sorted by
  (line, made_at). This is result-blind (= hi99 `per_prop`). Secondary unit: line rows.
- **Not reconstructable from saved rows**, and so the same in both arms: N4 market removal (market chance is logged on
  under 10% of these rows), the sg-2 ratio / thin / l10 holds (no projection mean), cf-1 (it started 2026-12-02), cap-3
  (pick'em only here).

## Walk-forward

- **Grid:** T in {none, 0.99, 0.97, 0.95, 0.92, 0.90}.
- **Rolling origin by game-day:** the first 3 game-days are training only.
- **For each later game-day d:**
  - Choose T on all decided D1 + D2 units with game-day < d.
  - The objective is the hit rate of the lettered set under G(T), on one-per-prop units.
  - Ties within 1e-9 go to the larger T ("none" counts as largest, i.e. fewest demotions).
  - Apply the chosen T to day d.
- **Shipped constant:** the T this same objective selects on ALL decided D1 + D2 units.

## Pass rules (scored test days pooled; one-per-prop primary)

- **P1, selection.**
  - Δ = hit rate of the lettered set under the walk-forward guard minus the hit rate of the lettered set with no guard,
    on the same test units.
  - PASS if Δ >= 0.
  - Report the game-clustered paired bootstrap 95% CI (2,000 draws over events, seed 1203).
- **P1b, demotion justified.**
  - The demoted test units (rows the walk-forward guard turned to Lean) must hit below 0.60, the A floor, as a point
    estimate.
  - Report W-L, hit rate and the game-clustered CI.
- **P2, graded count.** Every demoted row keeps its side, so the count of rows with a side is unchanged. This is
  structural and proven by tests.
- **P3, calibration of >= 0.90 rows.**
  - rc-1 changes no chance, so it cannot pass this alone. P3 scores the existing component it is previewed with: pc-cap
    (`SPORTS_NFL_PMF_CAP`, cap 0.90, frozen 2026-11-21 in `sports/model/nflfix.py`). At the offer's own line its chance
    is min(p, 0.90).
  - Rows: p >= 0.90, including >= 0.999.
  - Metric: paired log loss (capped minus raw, p clipped to [1e-6, 1 - 1e-6]).
  - Primary window: game-days >= 2026-11-20, which the cap's own selection never saw.
  - PASS if the game-clustered 95% CI upper bound is < 0 there.
  - Also report the whole window, line rows, and mean stated vs observed hit.
- **Verdict.**
  - "Guard passes" = P1 and P1b and P2.
  - "Calibration clause passes" = P3.
  - The task's pass needs both.
  - Pass or fail, `SCOUT_ROLE_CHANGE_GUARD` stays OFF in code defaults. Switching it on is an owner decision after a board
    preview.

## Always reported

- Under share of the demoted units, and of the lettered set and of A letters, before and after.
- Δ and P1b on line rows.
- The D2 week-12 block on its own.
- Letters before and after, by stat.
- **NBA negative check.** The same G(T) on NBA raw chances (`p_raw_over` / `p_raw_under`), same objective. Reported
  only: NBA is not in rc-1's league list whatever the result (NBA 0.90-0.95 hit 36-9 in the hi99 history).

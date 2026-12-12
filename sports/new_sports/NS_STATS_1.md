# NS-STATS-1 - frozen evaluation protocol for ns-stats-1 (written and committed BEFORE the evaluation is run)

Owner order 2026-12-12: "Make sure their grading logic is connected for model estimates." ns-stats-1
(`sports/new_sports/forecast_stats.py`) gives exact forecast forms to new-sport stats that ns-base-3 refuses. This file fixes
how it is judged, once, before any test-window number is seen. Nothing here can unlock a letter or a stake:
`gradecore.new_sports_policy` authorises NS-REL-3 / ns-base-3 only.

## Model under test

- version `ns-stats-1`, ARTIFACT_SHA256 `6e939ce373435d547c209cb82128b795037fd7fd3b4ac0d9be28ee6a25b23737`
  (hashes its own source, FORMS, K, EXCLUDED and ns-base-3's artifact `e0ca1d26...`).
- Stats in scope (FORMS): CFB `pass_yds`, `rush_yds`, `pass_rush_yds`, `field_goals`, `extra_points`;
  NHL `plus_minus`, `penalty_minutes`. Forms are described in the module docstring. No parameter is fitted to the test window.
- Excluded before running (EXCLUDED), with the measurement on the TRAINING window that decided it:
  - CFB `rec`, `rec_yds`: a 0-catch game has no receiving row, so the stored history is conditional on >= 1 catch, while
    the platforms settle 0 catches as 0. At least 7.1% of receiver games (players with a receiving row in >= 60% of >= 4
    games) have no receiving row: a lower bound, since a receiver with no row at all is not in the store. Rule fixed here:
    a stat whose lined-type players miss a component group in more than 5% of training games is out.
  - CFB `rush_rec_yds`: 47.6% of RB-type games (mean rush_att >= 8) have no receiving row.
  - Measured and kept, all under 5%: QB-type games without a rushing row 3.0% (`rush_yds`, `pass_rush_yds` on QBs), without
    a passing row 0.4% (`pass_yds`); RB-type games without a rushing row 0.08%; kicker team-games without a kicking row 3.6%.
  - CFB `longest_rush`, `longest_reception`, `longest_completion`: no per-play data stored.
  - CFB `kicking_points` (3 x FG + XP): lumpy in steps of 3, and FG and XP are not independent.

## Data

- The stored history the repo can see is a real copy of the production new-sports history: the history-relay delivery
  checkpoints `C:/Users/tikic/cs2_scout_ops/logs/retention_1211/delivery-checkpoints/{cfb,nhl}.db` (Dec 11 2026 ops copy,
  GitHub delivery artifacts, integrity ok). File sha256: cfb `170b1f0a0fb82e85c5efc6cd4bade31f42da4eab3567e7f529d245b7114e7263`
  (60,395 rows, 901 games, starts 2026-08-29 .. 2026-12-06), nhl
  `b1963a934020e4e867b16a0b51a4f69df38011c74134f666ce75d653516a24d7` (34,952 rows, 920 games, 2026-03-14 .. 2026-12-11).
  It is NOT the live Render store. Read only, from a scratchpad copy (`<root>/<sport>/history.db`).
- Every row of the copy was observed on Dec 11, so an as-of ("observed") walk-forward sees nothing. The evaluation uses
  ns-base-3's `replay_event_start` availability (a row counts REPLAY_LAG_H = 12 h after its start): retrospective, timing
  unverified, never forward evidence.
- No real offered lines for these stats are stored in this data, so none are used.

## Split (chronological, by game start)

| sport | training window (form development only) | test window (scored once) |
|---|---|---|
| cfb | 2026-08-01 .. 2026-10-15 | 2026-10-15 .. 2026-12-12 |
| nhl | 2026-03-01 .. 2026-11-01 | 2026-11-01 .. 2026-12-12 |

A test forecast still uses every earlier game as history and population (as ns-base-3 would live); nothing is fitted.

## Cases

`sports/new_sports/stats_eval.py` (committed with this file). Every player-game in the test window whose stat is recorded
exactly (every component present: the value settlement uses). Forecast time = the game's UTC date 00:00 (one hour earlier if
the game starts at 00:00). The player needs >= MIN_GAMES (5) usable games known then.

- Line: the player's own history median at x.5: floor(median of the last RATE_WINDOW (20) usable values known then) + 0.5.
- Naive baseline: the player's own over rate at that line over the same values, (overs + 0.5) / (n + 1).
- Scored: cases the model forecasts (status ok), with P(over | decided). Refusals are counted and reported, never scored.

## Metrics and pass rule (per stat)

- P1 sample: >= 300 scored cases across >= 60 events.
- P2 log-loss: the event-clustered bootstrap 95% CI (1,000 resamples, seed 1212) of mean(log-loss model - log-loss naive)
  has its upper bound below 0.
- P3 calibration: bins of P(over) at 0 / .3 / .4 / .45 / .5 / .55 / .6 / .7 / 1; every bin with >= 50 cases has
  |mean P(over) - over rate| <= 0.05.
- P4 Over and Under separately: the Over-favoured (P(over) > .5) and Under-favoured (P(over) < .5) groups, each with
  >= 50 cases, have |mean chosen chance - hit rate| <= 0.05.
- Also reported (not pass criteria): Brier, log-loss of a constant 0.5, over rate, refusals.

A stat passes when P1-P4 all pass. NS-STATS-1 passes when every stat in FORMS passes.

## What follows

- Run exactly once per sport on the test window:
  `python -m sports.new_sports.stats_eval --root <copy> --sport cfb --window test --out ns_stats_1_cfb.json` (and nhl).
  The outputs are kept in `C:/Users/tikic/cs2_scout_ops/logs/props_1202/` and reported as they are.
- A failing stat stays shadow-only; it should be removed from FORMS (a new model version, new protocol) before
  SCOUT_NEWSPORTS_STATS_ESTIMATES is turned on. Turning the switch on is the release owner's call, based on this result.
- The result is retrospective (replay timing) on an ops copy and lines at the player's own median, not offered lines. The
  settled forward receipts written with the switch on are the evidence that counts after it.

## Result (run once, 2026-12-12, after the commit above; appended, nothing above changed)

Outputs: `C:/Users/tikic/cs2_scout_ops/logs/props_1202/ns_stats_1_{cfb,nhl}.json` (+ `.log`). Model ns-stats-1 `6e939ce3...`.

| stat | scored / events | log-loss model vs naive (CI of diff) | P1 | P2 | P3 bins | P4 sides | verdict |
|---|---|---|---|---|---|---|---|
| cfb pass_yds | 809 / 433 | 0.676 vs 0.697 (-0.033, -0.007) | pass | pass | pass | pass | **pass** |
| cfb rush_yds | 2,899 / 450 | 0.683 vs 0.697 (-0.023, -0.005) | pass | pass | fail (.50-.55 +6.8 pts, 0-.30 -6.5) | pass | fail |
| cfb pass_rush_yds | 738 / 421 | 0.673 vs 0.703 (-0.042, -0.017) | pass | pass | fail (.40-.45 -7.1, .30-.40 +5.6) | pass | fail |
| cfb field_goals | 790 / 438 | 0.624 vs 0.654 (-0.044, -0.014) | pass | pass | pass | fail (Over side -7.2) | fail |
| cfb extra_points | 790 / 438 | 0.647 vs 0.686 (-0.058, -0.020) | pass | pass | fail (.40-.50 +7.8, .60-.70 +16) | pass | fail |
| nhl plus_minus | 10,130 / 285 | 0.597 vs 0.615 (-0.022, -0.013) | pass | pass | fail (.45-.55 -5.7) | pass | fail |
| nhl penalty_minutes | 10,715 / 285 | 0.439 vs 0.450 (-0.013, -0.008) | pass | pass | fail (.30-.45 +7.1) | pass | fail |

NS-STATS-1: **not passed** (1 of 7 stats passed). Every stat beat its player's own history at the median line on log-loss;
six miss the 5-point calibration bar in at least one checked bin or side. rush_yds refused 215 cases whose median line was
negative (6.9% of its 3,114 cases; not an offerable line). Per "What follows": the switch stays the release owner's call;
the failing stats should leave FORMS (new version + protocol) before it is turned on.

One switch drives both capture and display: there is no shadow-only state for a single stat. OFF = no ns-stats-1 receipts at
all; ON = all seven stats forecast AND shown as "Model estimate". Recommended as built: OFF. A pass_yds-only release needs
ns-stats-2 (FORMS trimmed to pass_yds, new artifact) - and pass_yds' pass is retrospective, at own-median lines, on the
Dec 11 ops copy: weak evidence until settled forward receipts exist.

Harness note: after the run, `stats_eval.load` was changed to read through `source_archive.view` (the repo's rowid-reader
audit requires it). On both copies it returns byte-identical rows (sha256 of the sorted rows: cfb `3d4b5759...`, nhl
`efadb08b...`), so the result above is unchanged.

## Switch split (2026-12-12 follow-up)

The single switch above is now two (sports/new_sports/stats_switches.py, both default OFF): `SCOUT_NEWSPORTS_STATS_SHADOW=1` captures ns-stats-1 receipts only (no board row, no validate, the settle route refuses nss- ids, never a letter); `SCOUT_NEWSPORTS_STATS_ESTIMATES=1` (display) needs the shadow switch too. Artifact unchanged (6e939ce3...). Forward test: NS_STATS_2.md.

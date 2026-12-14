# af-1 NFL vacated-opportunity factor (registered 2026-12-13, BEFORE any af-1 value was computed against an outcome)

Owner 2026-12-13: NFL grades ignore teammate injuries (London / Monangai / Taylor / Hubbard Unders all went Over).
Prior evidence, disclosed: round 2 (A5) tested nfl.mates_out_carries (EW carry share of rotation teammates not playing)
- stage A tune pass on rush_att [-0.089, -0.008] and rush_yds [-0.332, -0.0004]; the sm-2 L2 forward score FAILED for
both (rush_att CRPS [-0.116, +0.030], 218 rows). nfl.injury_redistribution (target share) never passed. The to-1
containment check of the same day (logs/nfl_absent_1213, frozen PREREG_TO1.md) was run BEFORE this registration on
2026 weeks 7-13 real lines; its rows are disjoint from this test's data (ds-1 ends 2026-10-23).

1. **Data.** ds-1 `history_ds1_2026-10-23.db` (nflverse; 2022 - 2026 week 7). History value only (box: a player with no
   nfl_pg row for the team's game did not play). Forward value = ESPN report Out / IR / suspended (av-1 ruling) +
   game-day inactives; unknown -> NaN (missing indicator), never 0.
2. **Features (row = player-game; teammates = same team, this game; rotation = played one of the team's last 3 games).**
   EW (half-life 4 played games, prior games only) per player: carries, targets, pass attempts.
   - af.vac_car = sum of EW carries of rotation non-QB teammates (EW pass att < 5) who did not play / sum of EW carries
     of all rotation non-QB players of the team (players listed for this game + the absentees), the row's player excluded
     from the absent sum only.
   - af.vac_tgt = the same with EW targets (all non-QB rotation players).
   - af.qb_out = 1 when the team's rotation QB with the largest EW pass attempts (>= 20) did not play (row's own QB excluded).
3. **Tests (5).** vac_car | rush_att (+), vac_car | rush_yds (+), vac_tgt | rec (+), vac_tgt | rec_yds (+),
   qb_out | pass_yds (two-sided: the row is the replacement QB).
4. **Model / folds / metrics / pass = A14 4-7 exactly** (live sm-1 structure from sm1_nfl.json refit per fold, candidate
   adds ONE feature; expanding walk-forward, test seasons 2023, 2024, 2025, 2026 regular season; paired per-row CRPS
   pooled, game-clustered bootstrap 2,000 / seed 1126; Holm across the 5 tests). PASS = all four: (a) Holm one-sided
   p < 0.05; (b) pooled reference-line log-loss diff <= 0; (c) CRPS better in >= 3 of 4 folds; (d) coefficient sign as
   hypothesised in every fold (two-sided: same sign every fold). Hit rate at the reference line (lean side) is reported,
   with a game-clustered CI. Real offered lines: none exist in ds-1's window (pick'em lines are logged from 2026-10-24),
   so the real-line hit rate is reported only from the to-1 rows (no model refit), labelled as such.
5. **What a pass means.** A passing market gets the factor behind SPORTS_NFL_ABSENT (default OFF), byte-identical off.
   It moves no grade until a forward shadow score and the owner release.

### Result (2026-12-13): 0 of 5 pass - nothing wired, no flag added
| test | pooled CRPS diff [game CI] | Holm p | ref log-loss diff | folds better | sign every fold | ref-line hit diff [CI] |
|---|---|---|---|---|---|---|
| vac_car / rush_att | -0.016 [-0.039, +0.007] | 0.45 | -0.0023 | 3/4 | yes | -0.8 pt [-2.3, +0.8] |
| vac_car / rush_yds | -0.009 [-0.109, +0.095] | 0.87 | +0.0008 | 3/4 | yes | -0.1 pt [-1.3, +1.1] |
| vac_tgt / rec | +0.001 [+0.0001, +0.002] | 0.99 | +0.0008 | 1/4 | no | -0.4 pt [-0.7, -0.1] |
| vac_tgt / rec_yds | -0.003 [-0.011, +0.006] | 0.77 | +0.0001 | 3/4 | yes | -0.0 pt [-0.3, +0.2] |
| qb_out / pass_yds | -0.175 [-0.447, +0.094] | 0.45 | -0.0015 | 3/4 | yes (+) | -0.1 pt [-1.5, +1.2] |
Results: sports/research/results/af1_nfl.json. Every factor stays at weight 0. The rush terms point the hypothesised way
(positive coefficient in every fold, small CRPS gain) but are far from the bar.

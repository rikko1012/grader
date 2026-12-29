# Period projections (SPORTS_PROJ_PERIOD_1227): definitions

Written and committed before any result was read. Quarter and half props of NFL and NBA players whose full game our sport model
(sm-1) already forecasts, but whose period has no forecast of its own.

## What is compared
- **Stats**: NFL receiving yards, receptions, rushing yards, passing yards (first quarter, first half); NBA points, rebounds,
  assists (first quarter, first half). Passing touchdowns and NBA combined stats have no sm-1 forecast and are not in this part.
- **Rows**: a player's finished game that sm-1 is allowed to forecast (its own rule), with at least 3 earlier results of that period.
- **Today's number**: history-p1, the weighted average of the last 20 earlier results of that exact period, before rounding.
- **New number**: `scale x full-game mean x share`. Full-game mean = sm-1 refit with games before a cutoff only, read for later games.
  First-half share = (own first halves + g x mean x position share) / (own full games + g x mean), last 20 earlier games. The first
  quarter is a share of the first half, shrunk the same way, so a first quarter is never above a first half, nor a half above the game.
- **Spread**: from real period results around the new mean. Candidates: (R5, R10) the results divided by their mean, in 5 or 10 bins of
  the mean; (H, yards) a chance of zero or less that depends on the mean plus a gamma for the rest; (NB, counts) a negative binomial.
- **Settlement**: play-by-play totals. A row whose plays do not add up to the box score is left out.

## Data and dates
- NFL: nflverse play-by-play 2022 to Nov 26 2026. sm-1 refit at Sep 1 of 2024, 2025 and 2026. Fit = 2024 season. Choose = 2025 weeks 1-9.
  Test = 2025 week 10 to the Super Bowl and 2026 weeks 1-12.
- NBA: ESPN play-by-play Oct 21 2025 to Dec 12 2026. sm-1 refit at Oct 1 of 2025 and 2026. Fit = to Dec 31 2025. Choose = January 2026.
  Test = Feb 1 2026 to Dec 12 2026.
- Chosen on "choose" only: g from 2, 5, 10, 20, 50 or no own share at all (squared error); the spread family (CRPS). Then one test.
- The shipped numbers are refitted on all rows with the same choices. The live sm-1 file (games to Oct 23 2026) is also scored on
  the later games alone, as a check.

## Rule
Mean against mean, on the same rows, intervals from resampling whole games (2,000 draws). A stat and period is attached only if, in the test:
1. absolute error is lower and the whole 95% interval is below zero, and squared error is not higher; and
2. log loss at typical lines is lower with the whole interval below zero, and Brier is not higher. New chance = as it would be printed
   (the model's chance drawn to even with the board's own weight for a held model chance, NFL .15, NBA .30); old = the printed form chance.
   The undrawn chance is reported beside it.

Typical lines: three per row, `floor(r x history-p1) + 0.5`, r = the quartiles of real line / today's projection on the Dec 27 board:

| | first quarter | first half |
|---|---|---|
| NFL receiving yards | .10 .27 .56 | .47 .70 .96 |
| NFL receptions | .94 1.32 1.67 | .87 1.11 1.44 |
| NFL rushing yards | .29 .75 1.05 | .59 .83 1.02 |
| NFL passing yards | .87 .93 .99 | .92 .98 1.18 |
| NBA points | .88 1.08 1.15 | .88 .94 1.23 |
| NBA rebounds | .96 1.10 1.32 | .96 1.10 1.32 (no first-half line on that board) |
| NBA assists | .85 1.06 1.17 | .85 1.06 1.17 (no first-half line on that board) |

Settled real lines are joined afterwards: chosen side against the old side and break-even, with n and an interval. Where they are few
the answer is "not proven against lines".

## Second question, also written before its result: which full-game number feeds the period
The board shows NFL full-game projections after pa-1b (pulled toward the line). Compared on props forecast live between Oct 25 and
Dec 11 2026: the period mean built from the raw sm-1 mean, from pa-1b's walk-forward number, and today's average. Default is the raw mean,
the one tested above. The corrected number replaces it only if its absolute error is lower on receptions, receiving and rushing yards
together (scaled by today's error) with the whole game interval below zero.

# Results
Absolute error (mean of today's number, mean of the new one, difference with its 95% game interval) and log loss of the printed chance at
the typical lines (new minus old). Attached = both rules met.

| part | games | rows | old | new | difference | log loss | attached |
|---|---|---|---|---|---|---|---|
| NFL receptions, 1st quarter | 315 | 2,532 | .736 | .726 | -.009 (-.017, -.002) | -.0141 (-.0153, -.0129) | yes |
| NFL receptions, 1st half | 315 | 2,532 | 1.138 | 1.126 | -.012 (-.020, -.003) | -.0088 (-.0095, -.0080) | yes |
| NFL receiving yards, 1st quarter | 315 | 2,528 | 9.67 | 9.56 | -.12 (-.21, -.03) | -.0056 (-.0076, -.0037) | yes |
| NFL receiving yards, 1st half | 315 | 2,528 | 16.16 | 16.03 | -.14 (-.26, -.01) | -.0025 (-.0035, -.0016) | yes |
| NFL rushing yards, 1st quarter | 315 | 983 | 9.52 | 9.36 | -.15 (-.41, .11) | -.0094 (-.0114, -.0072) | no |
| NFL rushing yards, 1st half | 315 | 983 | 14.83 | 14.46 | -.37 (-.70, -.06) | -.0047 (-.0068, -.0026) | yes |
| NFL passing yards, 1st quarter | 312 | 632 | 24.14 | 23.94 | -.20 (-.82, .47) | -.0038 (-.0064, -.0010) | no |
| NFL passing yards, 1st half | 312 | 632 | 42.18 | 41.84 | -.35 (-1.23, .56) | -.0051 (-.0075, -.0028) | no |
| NBA points, 1st quarter | 944 | 14,734 | 2.267 | 2.226 | -.042 (-.051, -.032) | -.0110 (-.0117, -.0102) | yes |
| NBA points, 1st half | 944 | 14,734 | 3.320 | 3.247 | -.073 (-.090, -.056) | -.0143 (-.0153, -.0134) | yes |
| NBA rebounds, 1st quarter | 944 | 14,632 | .934 | .912 | -.021 (-.026, -.017) | -.0229 (-.0240, -.0217) | yes |
| NBA rebounds, 1st half | 944 | 14,632 | 1.326 | 1.292 | -.034 (-.041, -.027) | -.0233 (-.0246, -.0221) | yes |
| NBA assists, 1st quarter | 944 | 14,699 | .727 | .719 | -.008 (-.011, -.004) | -.0196 (-.0207, -.0186) | yes |
| NBA assists, 1st half | 944 | 14,699 | 1.031 | 1.013 | -.018 (-.021, -.014) | -.0157 (-.0165, -.0148) | yes |

- Squared error was lower on every row of the table. The spread chosen: gamma with a chance of nothing (NFL yards), negative binomial
  (receptions, rebounds, assists), result divided by its mean (NBA points). Own share: 20 or 50 average games of the position weigh against
  it; NBA first-half rebounds use the position's share alone.
- nflverse and ESPN quarter totals agree on every player-game compared but one (a passing half).
- Second question: the raw sm-1 mean stays. On 2,755 receiving and rushing props per period forecast live Oct 25 to Dec 11 (87 games) the
  corrected number missed by more than the raw one (+.010 of today's error, .002 to .018).
- That live sample also shows the limit of the NFL part. Players outside sm-1's tested population (39% of those rows) gain nothing, so
  they keep today's reading. On the players inside it the gain was -.4% (-1.8%, 1.1%): too few games to show it there.
- Settled real lines, Dec 23 to 25, one per prop and line, both sides offered: NFL 221 lines in 3 games, new side right 51.6%
  (46.6, 58.1), old 52.0%; NBA 498 lines in 15 games, new 52.2% (46.1, 58.5), old 51.2%. Break-even is near 54%. Not proven against lines.
- On those settled NFL lines the log loss of the printed chance was worse than today's: +.003 (.001, .007). NBA -.001 (-.006, .004).
- Check after the test, no choice changed by it. The service looks at a player's last 20 games and leaves out those whose play log does not
  match the box score; the test above reached further back instead. Scored again with the service's own window for the average and the share
  (NFL 6,574 rows, NBA 44,065 used): every attached part still meets both rules, e.g. NFL receiving yards 1st quarter -.21 (-.33, -.09),
  1st half -.22 (-.39, -.05), rushing yards 1st half -.41 (-.78, -.07), receptions -.018 and -.016. Rushing yards 1st quarter still
  fails (-.09, -.36 to .18). Passing yards 1st half would pass (-1.26, -2.38 to -.11); it failed the test written down first, so it stays out.
- A player can have another id in one app. His line there has no history of its own and is read from the same number, so it carries the same
  block, 0U and sentence.

# Second round (after the test above, before its split was read)
Asked for by the check of the college part. Written down before the split below was computed.

1. **Size of the average.** The test rows of every attached part are split by today's number (history-p1): in thirds of the test rows, and
   in the band where the real lines lie (10% to 90% of the averages of players with a line on the Dec 27 board). The new number is
   compared as before, mean against mean, on the rows as tested and again on the service's own window.
   Rule: a third whose absolute error is higher (the middle of the interval above zero) in either of the two keeps today's reading. Bounds are
   on today's number, rounded to the unit of the stat (whole yards; tenths for the rest). The rule only takes away, it never adds a part.
2. **Letter ceiling.** Until a part is proven against real lines its rows carry no better letter than the reading they replace could give:
   on a line offered both ways the clamp of the recent-games reading (1.5 spreads), on a line sold on one side the share reading with every
   game won. `PROVEN` in `period_forecast.py` lifts it.
3. **Withheld states.** No number where today's average is withheld.

## Second round: results
Absolute error, new minus old, by thirds of today's average (rows as tested; the service's own window gives the same signs).

| part | low third | middle | high third | real-line band | now |
|---|---|---|---|---|---|
| NFL receptions 1st quarter | under .6: +.018 (.006, .031) | -.008 (-.018, .001) | -.039 (-.053, -.025) | +.006 (-.003, .015) | from .6 |
| NFL receptions 1st half | under 1.4: +.008 (-.008, .023) | -.009 (-.022, .004) | -.032 (-.045, -.019) | -.001 (-.011, .010) | from 1.4 |
| NFL receiving yards 1st quarter | under 6: +.41 (.30, .53) | -.03 (-.15, .08) | -.75 (-.94, -.55) | +.13 (.05, .20) | taken out |
| NFL receiving yards 1st half | under 15: +.14 (-.08, .37) | +.06 (-.14, .25) | from 24: -.62 (-.88, -.38) | +.08 (-.07, .23) | from 24 |
| NFL rushing yards 1st half | -.04 (-.48, .38) | -.65 (-1.10, -.18) | -.44 (-1.10, .21) | -.27 (-.58, .05) | all |
| NBA points 1st quarter | -.030 | -.044 | -.052 | -.041 (-.056, -.027) | all |
| NBA points 1st half | -.089 | -.059 | -.070 | -.066 (-.087, -.043) | all |
| NBA rebounds 1st quarter / half | -.010 / -.026 | -.019 / -.030 | -.036 / -.047 | -.023 / no lines | all |
| NBA assists 1st quarter | under .5: +.021 (.017, .025) | -.016 | -.027 | -.015 (-.019, -.012) | from .5 |
| NBA assists 1st half | -.004 (-.009, .001) | -.014 | -.036 | no lines | all |

- The first table's total for NFL receiving yards hid this: the gain came from players with high averages, the real lines are mostly on low ones.
- NFL receiving yards 1st quarter is taken out as a whole, one step more than the rule asks: in its high third the printed chance was worse than
  today's (log loss +.0042, .0003 to .0081), and the middle third alone is not certain. Decided after the split was read; it only takes away.
- Elsewhere the log loss of the printed chance was lower in every third, also in the low ones that are left out. In NFL rushing yards the
  high third is even (-.0002).
- The lower bounds come from the test itself, so the gain of the rows that remain is likely a little flattered. New games must confirm
  them: they are not proven until the same split holds on games after Dec 12 2026.
- Added after a look at the board: no number under the smallest full-game forecast of the test, and none that would put a player's first
  quarter above his first half where one of the two keeps today's average. Before this 21 of 423 players on the Dec 23 board had that.
- The letter follows the new chance: a row can go from B or C to Lean (on the Dec 23 board 9 NFL and 14 NBA rows). None is left without a grade.

# Release (Dec 27, after an independent check)
- **Attached**: NBA points, rebounds and assists, first quarter and first half; NFL receptions first quarter and first half; NFL receiving yards
  first half. **NFL rushing yards first half is out**: with the live model file its smaller miss is not certain (-.42 yards, -1.28 to +.50).
- **Switch**: `SPORTS_PROJ_PERIOD_1227` = 1 (both leagues), `nba` or `nfl` (that league alone), 0 (off). Set the same value on both services.
- **Order**: first quarter <= first half <= full game, on the numbers printed on the finished board, whichever app and reading a number is from.
  Where a new number breaks it, that prop goes back to today's reading on every app (`grade_every._above`). Two old numbers are left as they are.
- **NBA full-game number**: 2,810 of 2,913 full-game lines carry the number of the minutes model (nmr-1), written over sm-1's own mean. The test
  above used sm-1 means, so the first link of the NBA chain is not the one that was tested. The shares and the spread are the same.
- **Lower bounds**: chosen on one half of the games and scored on the other they hold up, with almost no flattery. New games still have to confirm them.
- The original NFL fit excluded player-games without recorded opportunities. See the Dec 29 correction below.
- Stake 0U on every row; not proven against real lines.

### NFL receiving correction, Dec 29

The original split table kept games in which a player attempted a pass, carried, was targeted or caught a pass.
That conditioned the fit on what happened during the game. Of the 191 missing player-games in the pregame population,
183 had confirmed offensive snaps and zero catches. Eight had no offensive snap and stay excluded.

For the correction, require an exact game, player, club and snap count in the final box and snap table, positive offensive
snaps, zero targets, catches and receiving yards, play coverage of the club in all four quarters and no receiver or lateral
receiver entry in the counted plays. Preserve all original box and play conflicts. Do not create marks for a missing box,
missing snaps, missing quarter or missing player. This describes the full-game training label. It does not settle tickets
or infer that the player took a snap in every period.

The original three fits reproduced to every stored decimal before the change. Restoring 6,157 qualifying game histories
also restored two later observations with three prior games. Each fit gained 185 rows. Receptions now have 6,174 rows
and receiving yards have 6,166. The same eight play-by-play yardage conflicts stay excluded. The final fit uses the same
data cutoff, position shrinkage, last 20 games, minimums, distribution families and search grids as before.

For the comparison below, both variants fit only up to 2025 week 9. Both received the same corrected pregame history
in the later games. Each of the three rows uses the existing minimums for that market. Error is mean absolute error.
Probabilities use the three representative lines per player-game defined above and the existing 0.15 log-odds weight.

| Market | Player-games | Games | Mean error before / after | Displayed median error before / after | Brier before / after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q1 catches | 1,719 | 315 | 0.78255 / 0.78059 | 0.77582 / 0.77653 | 0.230601 / 0.230179 |
| First-half catches | 1,708 | 315 | 1.25355 / 1.24529 | 1.22477 / 1.21951 | 0.237797 / 0.237298 |
| First-half receiving yards | 830 | 308 | 21.65332 / 21.49059 | 20.60303 / 20.56346 | 0.246302 / 0.246275 |

The Q1 median miss rose slightly. The receiving-yard difference in Brier is within sampling noise.
An independent replay of 31 two-sided December lines passing the input floors in three games, with matching pregame
unadjusted full-game estimates, gave 20 correct sides in both versions. This replay uses recorded lines and estimates,
not a complete reproduction of the service. It is insufficient to claim a market advantage. The period model keeps its
existing letter ceiling and 0U restriction. NFL blocks carry `sm-1p-r2`. Reject a block whose mean belongs to another
fit. NBA stays on `sm-1p`. To roll back only this change, revert the revision and its fit data together.

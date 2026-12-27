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

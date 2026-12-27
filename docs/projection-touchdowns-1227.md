# NFL touchdown projections (SPORTS_PROJ_TD_1227): definitions

Written and committed before any result was computed. Known when this was written: the board count below, today's reading of these rows, and the
results of the first two parts (periods, longest plays). The registered opportunity trial (`sports/model/td_split.py`,
`gradecore/NFL_TD_OPPORTUNITY_1214.json`) is another study with its own forecasts. It is not read, changed or replaced here.

## Which rows can get a number (board of Dec 27, 12:54Z)
| stat | rows | with the inputs below |
|---|---|---|
| Anytime TD, full game | 459 | 204 |
| Anytime TD, first half / first quarter | 357 / 238 | 187 / 163 |
| Passing TD, first half / first quarter | 26 / 40 | 23 / 34 |
| First TD of the game | 155 | 97 |

About half of the anytime rows are other PrizePicks lines, which print no number and no letter. Passing TD, full game, has book prices and stays.

## Inputs
- Full-game sm-1 means, walk-forward as in the first parts, only where sm-1 itself may forecast the player. **Missing is missing, never 0**:
  WR and TE need receptions; RB needs carries; QB (anytime) and FB get no number. A back whose receptions have no forecast has his own set of rates.
  Passing TD needs the passing yards forecast.
- The player's touchdowns in the last 20 earlier games: full game, first half, first quarter, and the number of games.

## Model
- **Expected touchdowns**, full game: `E = r x carries + c x receptions` (backs without a receptions forecast: `r' x carries + c'`); passing: `t x yards`.
  Rates by position, Poisson likelihood on "fit".
- **Own rate**: `M = E x (T + k) / (n x E + k)`, T his touchdowns in n games; k from 1, 2, 4, 8 or no own rate at all.
- **Period**: M x the position's share of that period (first half, and first quarter as a share of the half), so a quarter is never above a half.
- **Chance**: negative binomial around that mean, its spread fitted on "fit".
- k is chosen on "choose" by log loss of the full game. Then one test. Shipped numbers are refitted on all rows with the same choice.

## Dates
Fit = 2024 season. Choose = 2025 weeks 1 to 9. Test = 2025 week 10 to the Super Bowl and 2026 weeks 1 to 12. The live sm-1 file is also scored on
the later games alone.

## What it must beat
1. **R1**, the player's own recent rate: the weighted average a of his last 20 results, chance `1 - exp(-a)`, kept between 2% and 98%.
2. **R2**, today's one-sided reading: `(games with one + 80 x q) / (games + 80)`. The real q comes from the payout, which is not kept for past
   games; here q = the position's rate on "fit". So a one-sided row is **not proven against the exact reading it replaces**.
3. **R3**, for lines sold on both sides: today's printed chance from his average, against the new chance as it would be printed.

Measures at line 0.5: log loss, Brier, and said against real in five equal bins. Intervals from resampling whole games.

**Rule.** A stat and period is attached only if log loss is lower than R1 and than R2 with both whole 95% intervals below zero, Brier is not higher
than either, no bin of 100 rows or more is off by more than 5 points, and on the live file's later games log loss is not higher than R1 or R2.
For two-sided rows R3 must hold too (whole interval below zero); if only R3 fails, two-sided rows keep today's reading.
Then the split: thirds of the recent average a. A third whose log loss is higher than R2 (middle of the interval) keeps today's reading.

## How the chance is printed
As for every number of ours that is not proven against real lines: drawn with the weight .15 (log odds) toward the price of the line. That is even
where both sides are sold, and what the payout asks where one side is sold. The letter ceiling and all withheld states are those of the first part.
Stake 0U. First quarter <= first half <= full game on the printed numbers.

## First touchdown of the game
Chance of a player = `M / L x (1 - exp(-L))`, L = all touchdowns of a game, defence and special teams included, so that all players together stay
under 100%. The printed chances of a game must also add up to at most 100% over **every** row of that game. If players without a forecast make that
impossible, first touchdown is not attached and the reason is written here.

# Results
k = 8 games was chosen. Test: 3,047 player games in 315 games (anytime), 617 in 312 (passing). Log loss at line 0.5, new minus old, 95% game interval.

| part | real / said | against his recent rate (R1) | against today's one-sided reading (R2) | later games, live file: R1, R2 | attached |
|---|---|---|---|---|---|
| Anytime, full game | 29.3% / 29.6% | -.0261 (-.0349, -.0174) | -.0099 (-.0166, -.0035) | -.0258, -.0218 | yes |
| Anytime, first half | 16.1% / 16.4% | -.0265 (-.0354, -.0182) | -.0058 (-.0104, -.0014) | -.0207, -.0092 | yes, not in the middle third |
| Anytime, first quarter | 7.4% / 7.0% | -.0124 (-.0198, -.0054) | -.0037 (-.0068, -.0006) | **+.0001**, -.0008 | no |
| Passing, first half | 49.3% / 50.4% | -.0145 (-.0353, **+.0037**) | -.0158 (-.0277, -.0030) | -.0120, -.0312 | no |
| Passing, first quarter | 24.1% / 23.5% | -.0226 (-.0437, -.0026) | -.0072 (-.0151, **+.0014**) | **+.0028**, -.0124 | no |

- Brier was lower on both attached parts. Said against real in five bins, full game: 16/16, 22/25, 28/28, 34/32, 48/46 (%). Half: 8/9, 12/12, 15/15,
  19/18, 28/27. Passing, first half, was 8 points too high in its lowest bin, passing, first quarter, 7 points.
- Two-sided rows against today's printed chance (R3): full game -.0183 (-.0198, -.0168), first half -.0520 (-.0541, -.0500).
- Thirds of his recent average, against R2: full game -.0072, -.0070, -.0153, the low third not certain (-.0193, +.0050). First half -.0066,
  **+.0019**, -.0127: an average above .10 and up to .21 keeps today's reading.
- A back's receptions added nothing (rate 0 in the fit), so backs are read from carries alone, with or without a receptions forecast.
- The limits .10 and .21 come from the test itself. New games have to confirm them.
- Not proven against real lines: past payouts are not kept, so R2 stands in for the reading that one-sided rows have today.

## Limit for every projection not proven against real lines
Where the printed chance of the picked side is 60% or more (`workspace_points.UNPROVEN_LIMIT`) on a line that is not an alternate one, the whole prop
keeps today's reading on every app: number, side, chance, letter and sentence. On the board of Dec 27 no touchdown row reaches it (highest 56.6%).

## First touchdown of the game: not attached
- Of 155 rows on the board 58 have no forecast (all quarterbacks, backs and receivers sm-1 does not cover), in every game.
- The printed chances of today's reading already add up to .86 to 1.10 in the ten games of the board, over 100% in three. With new numbers for some of
  the players only, a game's sum cannot be kept to 100%. It needs a forecast for every listed player. The model was not scored on it.

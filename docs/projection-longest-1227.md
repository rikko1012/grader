# Longest play projections (SPORTS_PROJ_LONGEST_1227): definitions

Written and committed before any result was read. NFL longest reception, longest rush and longest completion, full game, of players whose
full game sm-1 already forecasts. Data, dates, sm-1 refits, fit / choose / test split and intervals as in `projection-periods-1227.md`.

## What is compared
- **Rows**: a finished game sm-1 is allowed to forecast (its own rule), with at least 3 earlier games. Result = the longest single play of
  the play-by-play, 0 without one. A play with a lateral counts the player's own yards.
- **Today's number**: the weighted average of the last 20 earlier longest plays times the board's factor for a typical game
  (.85 reception, .83 rush, .95 completion), as members see it.
- **New number**: the middle of the distribution below, so both numbers stand for a typical game.
- **Distribution**: the number of plays is negative binomial with mean `c x R` and spread `a`; each play is an independent draw from the
  position's yards per play, stretched by `s`. P(longest <= L) = (1 + a c R (1 - G(L / s))) ^ (-1 / a).
  - G: yards per play of the position (WR, TE, RB; rushing RB, QB; passing QB) in the fit season, as a table by whole yard.
  - M = sm-1 full-game mean yards. R, two candidates: (F) sm-1's own mean of receptions / carries; (O) M / own yards per play, the own
    figure from the last 20 earlier games pulled to the position's with the weight of 30 plays. Completions have no sm-1 mean: only (O).
  - s = ((M / R) / position yards per play) ^ w, w from 0, .25, .5, .75, 1.
  - c and a: likelihood of the longest plays of the fit season.
- **Second family** (D): longest play = b x M ^ e times a gamma, plus a chance of zero that depends on M; fitted the same way.
- Family, R and w are chosen on "choose" only, by CRPS. Then one test. Shipped numbers are refitted on all rows with the same choices.

## Rule
A stat is attached only if, in the test:
1. the absolute error of the shown number is lower with the whole 95% interval below zero; and
2. log loss of the chance as printed is lower at typical lines with the whole interval below zero, and Brier is not higher.

Typical lines: `floor(r x today's number) + 0.5`, r = quartiles of real two-sided standard line / today's projection, Dec 27 board: 
reception .77 .97 1.14, rush .89 1.01 1.16, completion .90 .98 1.09.
Settled real lines are joined afterwards, as in part 1.

# Results
Test games: 312 to 315. Absolute error of the shown number and log loss of the printed chance, new minus old, 95% game interval.

| stat | rows | old | new | difference | log loss | attached |
|---|---|---|---|---|---|---|
| Longest rush | 977 | 7.54 | 7.35 | -.18 (-.36, -.02) | -.0085 (-.0108, -.0060) | yes |
| Longest reception | 2,503 | 9.37 | 9.29 | -.08 (-.16, .01) | -.0070 (-.0081, -.0058) | no |
| Longest completion | 617 | 11.24 | 11.00 | -.24 (-.54, .06) | -.0063 (-.0088, -.0039) | no |

- Brier was lower on all three. Reception and completion fail rule 1 only: the lower miss is not certain. They keep today's number.
- Chosen for the rush: plays from sm-1's own carries (F), w = .25. For quarterbacks alone (66 rows) no gain shows: -.01 (-.34, .31).
- The live sm-1 file on later games: rush -.31 (-.68, .03) on 212 rows.
- Settled real lines Dec 23 to 25: 31 longest rush lines in 3 games. Not proven against lines.

# Second round (written before its split is computed)
Known when this was written: the results above, also that backs alone had a better log loss and quarterbacks alone showed no gain.
- **Who**: running backs only, and only from a forecast of 6 carries. Quarterbacks and backs under 6 carries keep today's number. The reader itself
  refuses them, on top of the live file's own mark (an average of 6 carries over the last 6 games).
- **The rule again on that group**: the two conditions of "Rule" must hold on the test rows of that group alone. If not, the longest rush is taken out.
- **Size of average**: thirds of today's number over those test rows, and the 10th to 90th percentile of today's number on real lines. A third whose
  absolute error is higher (the middle of the interval above zero), on the test rows or on the later games of the live file, keeps today's number.
  The bound is a whole yard. The rule only takes away.
- **Letter ceiling and withheld states**: as in projection-periods-1227.md, second round (the same functions).

## Second round: results
Backs with a forecast of 6 carries or more: 858 of the 977 test rows. New minus old, 95% game interval.

| today's number | rows | absolute error | log loss | later games, live file: absolute error |
|---|---|---|---|---|
| all | 858 | -.20 (-.38, -.02) | -.0088 (-.0113, -.0062) | -.36 (-.75, -.01), 191 rows |
| under 11 | 284 | -.13 (-.38, .11) | -.0073 (-.0124, -.0028) | -.26 (-.78, .27) |
| 11 to 13.9 | 312 | -.01 (-.17, .14) | -.0040 (-.0066, -.0013) | -.02 (-.33, .28) |
| from 14 | 262 | -.49 (-1.00, .02) | -.0161 (-.0221, -.0101) | -1.05 (-2.24, .05) |
| real lines, 4.8 to 14.8 | 641 | -.08 (-.22, .05) | -.0055 (-.0081, -.0029) | -.17 (-.46, .12) |

Both conditions hold on the group and no third is worse, so there is no lower bound. In the middle third, and on the range of the real lines, the
smaller miss is not certain; the better chance is. Not proven against real lines.

# Decision (Dec 27, after an independent check): not released, switch off by default
- With the live model file the smaller miss is not certain: -.36 yards (-.75, +.01), 71 games. One stat of three passing is also what chance
  alone gives about one time in seven (p about .14).
- The better chance is real: log loss -.0079 (-.0131, -.0025). So the code stays, with `SPORTS_PROJ_LONGEST_1227` off unless somebody sets it.
- To decide it, about 170 to 620 more games are needed.

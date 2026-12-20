# nhl-g-1220 addendum (review 2026-12-20, written AFTER scoring; remove-only)

The frozen protocol `gradecore/nhl_grades_protocol_1220.md` (sha `fa610991...`) is unchanged, and so are the runner's
`checks` / `pass` for every market. This addendum only adds conditions a market must ALSO meet before it may enter the
pass table `gradecore/nhl_grades_1220.json`. It can remove a market from the table, never add one. Zero markets passed the
frozen protocol, so zero are admitted, and this addendum changes no row today.

## Admission (all must hold, on top of the frozen pass, model L, same band)
1. **side_balance**: the TEST half is not >= 90% one side (the frozen protocol's own `one_side_flag`).
2. **calibrated**: on the TEST half, |stated mean chance - won rate| <= 5 points.
3. **all_revisions**: every distinct pre-start ns-base-3 revision of the market's props (not only the last one before the
   start; duplicates across the production / published bases counted once), on the TEST half at the band, has >= 40 rows and
   a game-grouped 95% lower bound (4,000 whole-game resamples) above 54.2%. The frozen test scored only the last revision; members
   can see earlier ones (on the 3,946 settled props: last revision median 11.5 h before the start, first 15.3 h, median 2
   revisions, 137 props switch side between revisions).

The runner writes `test_all_revisions`, `admission` and `admitted` per L test and builds `passing_L` (and, with a 4th
argument, the pass table itself) from `admitted` only. CI checks every table entry against these fields.

## Known limits of the evidence (not changed: nhl-g1 is frozen and not wired)
- **Test days were not fully unseen.** Dec 17 is in the TEST half, and the proj-1217 study on Dec 15-17 lines had been read
  before the freeze (the protocol says so).
- **nhl-g1 look-ahead.** The population constants (`add_g1`) are built as of game-day 10:00 UTC, which can include games that
  started after an earlier receipt's time; `load_box` keeps the latest stat correction. nhl-g1 is reported only, never graded.
- **Settlement** is the box score's latest correction. Cross-check against the receipts' own `result.actual`, per (event,
  player, stat): 1,436 of 1,440 match; the 4 differences are later corrections, all box +1 (3 shots on goal, 1 blocked shots).
- **Underdog** cannot pass: per-side payouts were not saved with the receipts.

## Next protocol (before any NHL letter)
Score every revision members saw as the primary test (not a guard), use per-side payouts for Underdog, and build nhl-g1's
population from games that started at least 6 h before each receipt.

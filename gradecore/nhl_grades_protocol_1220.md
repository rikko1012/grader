# nhl-g-1220: which NHL markets may carry letters (track grades-nhl-1220, frozen before any market result was computed)

Owner order 2026-12-20: NHL gets real grades where they test well; letters only for markets that pass a walk-forward test at
real offered lines; flag `SPORTS_NHL_GRADES` (ON by default, `=0` rollback). This file is frozen and hashed before scoring.

## Already seen before freezing (stated, not hidden)
- proj-1217 (cs2_scout_ops/logs/proj_1217/other/REPORT_OTHER.md) on Dec 15-17 lines: live NHL 56.8% on 845 props vs always-Under
  56.6%; shots on goal 50% on 215 (printed 59%); goals 71%, assists 66% (always-Under 72%, 67%); its count model N1 +1.9 [-0.8, +4.9].
- The 30-day service count NHL 2,026-1,466. Underdog NHL lines often pay the two sides differently (saved boards Dec 12/16/17:
  0.5 goals Under 0.60-0.72x, assists Under 0.67-0.78x, some 1.0/1.0). Line counts per day and platform (not results) were
  read to fix the split below.

## Rows
- Source: every ns-base-3 forecast receipt of an offered NHL line, production + published basis
  (cs2_scout_ops/logs/edge_1220/raw/ns_nhl_{production,published}, pulled 2026-12-20 up to 07:20 UTC). No new pull (the
  sports admin route answered 401 to opsget; not worked around).
- Settlement: NHL official box rows in GitHub artifact `history-nhl` 17389708213 (2026-12-20 22:02 UTC), `context.completed`
  true and minutes > 0; anything else is void and out. The stat is the box value of the market's stat.
- One row per prop = (platform, event, player, stat, period): the LAST revision issued before the start (published_at, else
  issued). Variant standard, both sides offered, a saved raw_baseline_over. Starts before 2026-12-20 07:20 UTC only (later games
  could still get revisions after the pull). Pushes out.
- Game-day = (start - 10 h) UTC date. SELECTION half: game-days 2026-12-14 .. 12-16. TEST half: 12-17 .. 12-19.

## Models scored (chance for each side conditional on a decided result)
- **L** live ns-base-3: the receipt's raw_baseline_over / push.
- **G1** NHL count projection (sports/new_sports/nhl_proj.py, frozen in this commit): per skater stat, expected TOI (recent games,
  decayed) x per-minute rate shrunk to the F/D population rate x opponent allowance (shrunk, clipped 0.8-1.25); goalie saves =
  expected shots against (opponent shots-for and own team shots-against, shrunk) x shrunk save rate. Negative binomial with the
  stat's population dispersion. Inputs: box rows that started at least 6 h before the receipt time. Population constants use
  only games before the row's game-day. No real line is used to fit anything.
- **A** agreement: L's side and chance, kept only where G1 picks the same side (a selection, no chance change).

## Markets and the letter test
- Market = platform x stat (full game). Only **PrizePicks standard** can pass: its two sides pay the same, so break-even is the
  published table. Underdog side payouts were not saved with the receipts, so Underdog rows are reported (win rate only) and
  cannot pass; no Underdog letter is authorised by this test.
- Candidate row: the model's stated chance for its side >= T, T = 0.57 and T = 0.60 (two variants, as sel-1).
- Break-even per leg: 54.2% (5/6-pick flex, sel-1), STRONG at 57.7% (2-pick power).
- A market PASSES for model M at band T when ALL hold:
  1. SELECTION half: >= 25 candidate rows and win rate >= 56.0%.
  2. TEST half: >= 40 candidate rows; win rate 95% interval (4,000 resamples of whole games) lower bound > 54.2%.
  3. TEST half win rate >= the "always the selection half's majority side" rule on the same test candidate rows (point estimate).
  Over and Under rows, Over share and the worst test game-day are reported; a test half that is >= 90% one side is flagged.
- Letters ship only for (platform, stat) markets where **L** passes at a band; the band's T becomes the minimum shown chance for
  a letter (below it the row reads Lean, 0U). G1 / A results are reported; a G1 / A pass with no L pass changes nothing live
  (the board prints ns-base-3 chances) and is reported as the next build, not parked.
- Nothing is tuned after scoring. A market with no pass stays "Model estimate". Zero passes is a valid result.

## Also reported (not part of pass)
Per market and platform: rows, win rate, Over share, printed (stated) mean vs actual win rate, Brier L vs G1 on all rows,
G1 minus L win-rate gain with game-grouped 95% interval.

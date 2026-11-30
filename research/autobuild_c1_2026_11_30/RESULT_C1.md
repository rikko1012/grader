# c1 holdout result and the NBA assists concentration (2026-11-30)

Registration came first: `PREREG_C1.md` (commit dd92a25e) froze the definition, the scorer and the data hash before this run.
Numbers are counts and rates on stored, already-settled rows. They make no accuracy or profit claim.

## c1 vs the live rank on a chronological holdout

Scorer `score_c1.py` (blob 7d6a9f14), data `snap_1128/autobuild/rows.jsonl.gz` (sha256 71135a5f, cutoff 2026-11-29T00:00Z).
The full output is in `RESULT_C1.json`.

- Graded legs (generated population, deduplicated per prop, hit/miss only): 2,198. Out: 6,876 unlinked, 1,212 unresolved,
  1,086 pending, 599 push, 139 void.
- Split at 2026-11-23T01:30Z (the 60th-percentile start). Train 731 legs (NBA 673, NFL 58), 12 h embargo 569, holdout 898.
  Tennis and soccer had no holdout group of 100 or more, so they are not scored.
- Bands for both ranks were fitted on the train legs only.

| Holdout group | Legs | Matches | AUC c1 / live | AUC diff, 95% CI | Brier diff, 95% CI | Top-half hit diff, 95% CI |
|---|---|---|---|---|---|---|
| NBA + NFL (primary) | 839 | 41 | 0.524 / 0.507 | +0.017 [-0.008, +0.047] | -0.0015 [-0.0036, +0.0002] | -0.002 [-0.017, +0.014] |
| NBA | 584 | 35 | 0.526 / 0.525 | +0.001 [-0.005, +0.007] | -0.0002 [-0.0011, +0.0006] | 0.000 [0.000, 0.000] |
| NFL | 255 | 6 | 0.514 / 0.485 | +0.028 [-0.057, +0.097] | -0.0044 [-0.0103, +0.0006] | -0.008 [-0.063, +0.048] |

The CIs come from a match-grouped bootstrap (2,000 draws).

**Decision on the pre-registered rule:** c1 is not shown better. The AUC CI includes 0 and the Brier CI includes 0. Nothing is
promoted, and the live rank is unchanged.

**Limits:**
- Every leg was chosen by the live rank, so the holdout covers only the range that rank already favoured.
- The NFL holdout has 6 matches.
- A forward check needs `AUTOBUILD_RANK_C1_LOG=1` (default off, owner call). It logs `rank_p_c1` beside `rank_p` and changes
  no slip.

## NBA assists concentration on the current pool

This used one bounded production read: the esports NBA board, board_at 2026-11-30T08:31:37Z, 4,285 records. The production NBA
bands came from the scout's read of the same day, and the branch's `slip_quality` did the work. Script:
`nba_assists_pool.py`. Counts: `nba_assists_pool_2026-11-30.json`. The board body has no fid / g, so `_drop_untrackable` is not
replayed.

**Eligibility does most of it.**
- Of the PrizePicks / Underdog rows that reach the pool, assists has 25. Points has 10 of 139, rebounds 9 of 94 and threes 6 of
  67.
- Every combo stat is held by the sports grader: pra 128, pr 104, pa 82, ra 77, steals 61, stocks 14, turnovers 11, blocks 9.
- Most points rows are held (94) or graded below the slip letters (35).

**Stated chances do the rest.**
- PrizePicks pool (No goblins): 20 legs, 12 of them assists. Assists are stated at 53.7-69.0%; points at 53.5-54.2%.
- Underdog pool: 30 legs, 13 of them assists. Assists are stated at 54.0-74.6%; points at 53.8-56.2%.

**Default batch (8 slips x 2 picks):**
- PrizePicks: 11 of 16 legs are assists.
- Underdog: 10 of 16 legs are assists.

**The ranking shape is not the cause on this pool.** Ranked by c1 instead (information only), the same batches have the same
stat mix (PrizePicks 11 assists, Underdog 10). The 65% inversion of the live rank does not change which legs are chosen today.

**What would change the mix:**
- More eligible points / combo legs. That comes from the sports grader's holds and letters, which are frozen inputs and not an
  Auto-build change.
- A member's own choice. The new Markets filter under More filters lets a member leave assists out.

There is no per-stat cap or mix rule (owner default: no artificial diversity at the expense of better selections).

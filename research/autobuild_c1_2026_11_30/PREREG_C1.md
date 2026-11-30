# Candidate c1: monotone Auto-build research rank (registered 2026-11-30, BEFORE scoring)

Status: SHADOW ONLY. The live rank (`slip_quality.ranked_chance`) is unchanged. Nothing is promoted without the owner.

## Why

`slip_quality.ranked_chance` ranks an NBA / NFL / soccer / tennis leg by its sport's settled stated-chance band (`stat: all`,
`side: all`), shrunk by k = 150 picks toward `0.5 + (p - 0.5) * 0.5`. That is a step function of the stated chance. With the
production NBA bands of 2026-11-30 (50-55% won 1748-1676, 55-60% 1450-1247, 60-65% 793-545, 65%+ 669-471) a 0.650 leg ranks
below a 0.649 leg, and a leg just over 60% ranks about 5 points above one just under (scout read; pinned in
`tests/test_slip_rank_c1.py::test_live_rank_is_a_step_function_that_inverts_at_65`).

## Frozen definition (any change is a new candidate)

Code: `slip_rank_c1.py`, git blob `4bb3f0ec68fa8dbd29ce11a0ccbd1e45ddf47e53`
(sha256 of the working copy written at registration `134327011ef49c3df2644bc6289bc5144f2311b20bdf1a67f5b362f343353c0f`).

1. Per band b of `table["sport_bands"][sport]` with n > 0: centre `c_b = (lo + min(hi, 0.80)) / 2`, value
   `v_b = (n_b * observed_b + k * base(c_b)) / (n_b + k)`, `base(p) = 0.5 + (p - 0.5) * RESEARCH_WEIGHT`, k = `table["k"]` or
   `PRIOR_K`.
2. Pool-adjacent-violators over the bands in chance order (weights `n_b + k`): the values become non-decreasing.
3. `c1(p)` = linear interpolation of `(c_b, v'_b)` at the leg's stated chance p (research sports carry no `p_raw`), held flat
   below the first and above the last centre. No band: `base(p)`, the live rule's own value.
4. Clamped to [0.01, 0.99]; soccer / tennis legs times `(1 - p_push)` as in `make_leg`.

Logging: with `AUTOBUILD_RANK_C1_LOG=1` (default off) every generated leg's `rank_p_c1` is written beside the live `rank_p` in
`autobuild_log.jsonl`. It never ranks a leg, builds a slip or changes a chance, side, letter, stake or record.

## Evaluation (frozen before running)

Scorer: `research/autobuild_c1_2026_11_30/score_c1.py`, git blob `7d6a9f145d43fbae6d1622836cb883b064604640`
(sha256 `0c022ef2bbbb7320a1f17798e54b91513893eb7bee6c8a3ec194ea045659e0f1`).

Data: `C:/Users/tikic/cs2_scout_ops/data/snap_1128/autobuild/rows.jsonl.gz` (sha256
`71135a5ff110c03c78fc8ace95ac98345994cdb5ce74836e3f669c2c008de6d7`, cutoff 2026-11-29T00:00Z, its MANIFEST.json and
leakage.md alongside). Already-settled real-line legs only; no new production read.

- Population: `generated` (autobuild_log, every distinct server-generated slip), NBA + NFL primary; tennis / soccer reported
  separately only with 100+ decided holdout legs. Duplicates (`dup_of`) out.
- Outcome: hit 1 / miss 0. Push, void, unresolved, pending and unlinked are out and counted.
- One row per prop (sport, event, player, stat, period, line, side), earliest generation kept.
- Chronological split: legs sorted by start; T = start of the leg at the 60th percentile (outcome-blind). Train = start before
  T - 12 h; holdout = start at or after T; the 12 h embargo is dropped.
- Bands for BOTH ranks are fitted from the train legs only (per sport, the four stated-chance bands, k = 150): neither rank sees a
  holdout result. (Today's production bands include the holdout period, so they are not used.)
- Metrics on the holdout, NBA + NFL pooled (primary) and per sport: (1) PRIMARY AUC(c1) - AUC(live); (2) Brier(c1) - Brier(live);
  (3) top-half hit rate by c1 minus by live (within sport). 95% CIs from a match-grouped bootstrap (event ids resampled, 2000
  draws, seed 20261130). Graded counts reported.
- Decision rule: c1 is called better only if the AUC-difference CI is above 0 AND the Brier-difference CI is at or below 0.
  Either way nothing is promoted; the owner decides.
- Stated limit: every leg in the data was chosen by the live rank, so the holdout covers the range the live rank already
  favoured; a ranking change can also change which legs are chosen, which this data cannot show. A forward check on legs logged
  with `rank_p_c1` (flag on) is the next step if the owner wants one.

# cs2-balance-1220 results (FACTOR_AUDIT round 12)

Run once on 2026-12-20 under `PREREG.md` (frozen in e61f3840, sha256 `99c0b5bf...226d`, checked before the run). TRAIN fit
committed first (`fit_choice.json`, sha256 `14293705d7d8a07c4dfad9172dc243bb94fbe488756be2d8eacc888def5e03a2`, commit e9f4e976). Research only: no grade, chance, side, letter,
stake, flag or member page changed. Hit rates below are research numbers (no member copy).

## Verdict

| Candidate | A1 | A2 | A3 | A4 | A5 | B0 | B1 | B2 | B3 | B4 | C1 | Result |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| MB-1 | **fail** | pass | **fail** | pass | - | **fail** | **fail** | **fail** | **fail** | **fail** | **fail** | **FAIL** |
| F-L10 | **fail** | pass | pass | pass | - | pass | **fail** | **fail** | pass | pass | - | **FAIL** |
| H-core | **fail** | pass | **fail** | pass | **fail** | pass | **fail** | **fail** | pass | pass | - | **FAIL** |

**No candidate passes. Nothing moves; no flag, no preview, no forward check.** Holm-adjusted one-sided p: MB-1 A1 1.000 / B1(a) 1.000, F-L10 A1 1.000 / B1(a) 1.000, H-core A1 1.000 / B1(a) 1.000.

## Data and reconstruction checks (run before any outcome was read)

- History: local extract to 2026-11-05 + `/admin/hltv_export` 2026-11-06..2026-12-18 (3 windows; hashes in `DATA.md`); 660,733 player-map rows. TEST runs to 2026-12-18 as planned (no fallback).
- **R2 pass.** Overlap 2026-10-06..11-05: 100.0% of 24,661 local rows found in the export (reverse 99.3% of 24,841: the export has 18 maps the local extract lacks). Rebuilt cm-2 (tables through 2026-12-18) = `baseline.pkl` on 111,747 shared rows, 100.0% within 0.05 (max diff 5.7e-14).
- **R1 pass.** 19,512 holdout rows, 0 fail the saved-feature replay / lambda checks.
- **R3 pass.** Offline cm-2 within 0.5 kills of the saved lambda on 92.8% of 10,800 holdout kills rows (99.4% of the 10,077 with saved team + opponent ids; 723 lack an id). Median |diff| 0.0038, p90 0.096. Every holdout row is `cm-2` (no `cm-2-rounds-1`); 266 table builds.
- **R4 (reported):** offline L10 within 0.5 of the card's saved last-10 on 89.8% of 10,460 kills rows (before Dec 5 86.4%, from Dec 5 95.4%; before Dec 5 the card could include BO3.gg numbers, PREREG section 2 - not separately verified).
- Saved pick vs side recomputed from the saved projection: 3 kills and 1 HS rows disagree; they keep the live pick.
- Holdout population (starts 2026-11-09..2026-12-18): 21,979 board standard Maps 1-2 kills/HS rows; perf-2 684, perf-2-bo3 723, no route 57 (out of scope); logged after start 78; void 661, open 95, push 169 (counted, not scored). **Scored: 19,512 rows (10,800 kills, 8,712 HS) over 516 matches.**

Implementation notes (none changes a formula, grid, split, metric or gate):
- A population: series-player rows with a rebuilt cm-2 lambda and both Map 1 and Map 2 played. MB-1 on A is defined when a match has exactly 5 + 5 such rows and the two teams are each other's opponent; R12 from those rows' cm-2 `t1r`/`t1w`; strata from cm-2 `dup`.
- B MB-1 pool: first-grade `perf-cm2` kills/HS Maps 1-2 forecasts of non-test picks (any book, line type, status) of the same canonical match logged at or before the row, latest per HLTV player-id tuple. Team = the pick row's team string (case/space normalised); side B = the scored row's listed opponent.
- L10 / H-core use all HLTV maps with the player's kills present (not only complete scoreboards). H-core uses `h2h_core.current_lineup / moved_players / live_lineup / core_matches` (60-day lineup, 3-of-5).
- Bootstrap: one fresh `default_rng(20261220)` per population draws 2,000 cluster resamples once; all metrics of that population share them. A p of 0 means no draw reached the null side; Holm applied as 0.

## TRAIN fit (2025-11-01..2026-06-30, 64,097 rows / 6,620 matches)

- MB-1: kappa 6.6518 kills per projected round, **alpha 0.7** (TRAIN MAE 6.1232 at 0 -> 6.1100); defined on 5,789 TRAIN matches.
- L0 control: g 0.9963.
- F-L10: **tau 144** (TRAIN MAE 6.1219 vs 6.1232 live).
- H-core: **tau 55** (TRAIN MAE 6.1222); defined on 27,600 TRAIN rows.
TRAIN and VALID are inside cm-2's own fit window (through 2026-09-30), so live is in-sample there; TEST is the first out-of-sample window.

## Evaluation A: history walk-forward (candidate minus live, match-grouped 95% CI)

### VALID 2026-07-01..09-30: 26,425 rows, 2,717 matches. Live MAE 6.1236, mean signed error (y - lam) +0.130 [-0.056, +0.321], log-score -3.4785, HS MAE 3.8992

| Candidate | defined | dMAE (all rows) | p one-sided | dMAE (defined rows) | dLogScore | mean signed error | dHS MAE |
|---|---|---|---|---|---|---|---|
| MB-1 | 91.9% | -0.0042 [-0.0139, +0.0050] | 0.183 | -0.0046 [-0.0150, +0.0054] | +0.0002 [-0.0016, +0.0023] | +0.106 [-0.078, +0.296] | +0.0010 [-0.0033, +0.0052] |
| L0 | 91.9% | -0.0041 [-0.0061, -0.0023] | 0.000 | -0.0045 [-0.0066, -0.0024] | -0.0002 [-0.0005, +0.0002] | +0.227 [+0.042, +0.418] | -0.0011 [-0.0020, -0.0002] |
| F-L10 | 99.8% | -0.0001 [-0.0024, +0.0021] | 0.465 | -0.0001 [-0.0024, +0.0021] | +0.0001 [-0.0002, +0.0004] | +0.120 [-0.065, +0.312] | -0.0003 [-0.0014, +0.0008] |
| H-core | 38.8% | -0.0017 [-0.0035, +0.0001] | 0.033 | -0.0044 [-0.0089, +0.0003] | +0.0004 [+0.0002, +0.0007] | +0.125 [-0.060, +0.317] | -0.0011 [-0.0019, -0.0002] |

### TEST 2026-10-01..12-18: 20,811 rows, 2,123 matches. Live MAE 6.0932, mean signed error (y - lam) +0.287 [+0.067, +0.484], log-score -3.4762, HS MAE 3.8561

| Candidate | defined | dMAE (all rows) | p one-sided | dMAE (defined rows) | dLogScore | mean signed error | dHS MAE |
|---|---|---|---|---|---|---|---|
| MB-1 | 93.2% | +0.0041 [-0.0070, +0.0161] | 0.756 | +0.0044 [-0.0074, +0.0174] | -0.0001 [-0.0023, +0.0019] | +0.206 [-0.011, +0.404] | +0.0030 [-0.0022, +0.0084] |
| L0 | 93.2% | -0.0022 [-0.0046, -0.0001] | 0.021 | -0.0023 [-0.0049, -0.0001] | -0.0004 [-0.0008, +0.0000] | +0.386 [+0.166, +0.583] | -0.0021 [-0.0031, -0.0012] |
| F-L10 | 99.8% | +0.0001 [-0.0025, +0.0028] | 0.543 | +0.0001 [-0.0025, +0.0028] | +0.0006 [+0.0001, +0.0010] | +0.264 [+0.043, +0.461] | +0.0003 [-0.0011, +0.0016] |
| H-core | 43.3% | +0.0025 [+0.0006, +0.0043] | 0.994 | +0.0057 [+0.0013, +0.0100] | -0.0003 [-0.0005, +0.0001] | +0.282 [+0.061, +0.479] | +0.0007 [-0.0003, +0.0016] |

### TEST sub-block 2026-11-06..12-18: 9,953 rows, 1,016 matches. Live MAE 6.1376, mean signed error (y - lam) +0.300 [-0.005, +0.603], log-score -3.4873, HS MAE 3.9022

| Candidate | defined | dMAE (all rows) | p one-sided | dMAE (defined rows) | dLogScore | mean signed error | dHS MAE |
|---|---|---|---|---|---|---|---|
| MB-1 | 92.7% | -0.0001 [-0.0179, +0.0176] | 0.494 | -0.0001 [-0.0193, +0.0190] | +0.0015 [-0.0017, +0.0046] | +0.202 [-0.104, +0.498] | -0.0009 [-0.0083, +0.0064] |
| L0 | 92.7% | -0.0028 [-0.0062, +0.0005] | 0.044 | -0.0031 [-0.0066, +0.0005] | -0.0004 [-0.0010, +0.0002] | +0.398 [+0.092, +0.702] | -0.0013 [-0.0027, +0.0000] |
| F-L10 | 99.7% | -0.0016 [-0.0056, +0.0024] | 0.215 | -0.0016 [-0.0056, +0.0024] | +0.0009 [+0.0001, +0.0017] | +0.270 [-0.035, +0.575] | -0.0001 [-0.0021, +0.0019] |
| H-core | 42.8% | +0.0022 [-0.0006, +0.0049] | 0.944 | +0.0050 [-0.0014, +0.0114] | -0.0002 [-0.0007, +0.0002] | +0.295 [-0.012, +0.598] | +0.0001 [-0.0013, +0.0014] |

### MB-1 diagnostic strata, TEST, MB-1-defined matches: mean signed error y - lam per player row (x10 = per match total)

| Stratum | matches | live | MB-1 | L0 |
|---|---|---|---|---|
| docked: both | 699 | +0.238 [-0.109, +0.593] | -0.097 [-0.441, +0.254] | +0.342 [-0.004, +0.698] |
| docked: neither | 654 | +0.275 [-0.094, +0.649] | +0.413 [+0.040, +0.799] | +0.382 [+0.012, +0.756] |
| docked: one | 587 | +0.169 [-0.241, +0.604] | +0.127 [-0.278, +0.559] | +0.275 [-0.135, +0.710] |
| (S_A+S_B)/(kappa R12) Q1 0.899-0.975 | 388 | +0.511 [+0.021, +1.015] | -0.288 [-0.781, +0.213] | +0.613 [+0.124, +1.118] |
| (S_A+S_B)/(kappa R12) Q2 0.975-0.989 | 388 | +0.633 [+0.154, +1.128] | +0.266 [-0.212, +0.762] | +0.738 [+0.259, +1.233] |
| (S_A+S_B)/(kappa R12) Q3 0.989-1.001 | 388 | -0.041 [-0.522, +0.505] | -0.151 [-0.632, +0.397] | +0.064 [-0.417, +0.611] |
| (S_A+S_B)/(kappa R12) Q4 1.001-1.017 | 388 | +0.152 [-0.263, +0.590] | +0.319 [-0.098, +0.757] | +0.259 [-0.156, +0.697] |
| (S_A+S_B)/(kappa R12) Q5 1.017-1.106 | 388 | -0.107 [-0.602, +0.421] | +0.569 [+0.072, +1.097] | +0.002 [-0.493, +0.529] |

Reading: the motivating pattern exists in the lowest quintile (live totals 3-10% below the rounds-implied total: live under-projects by about +0.5 kills a player), and MB-1 removes it there, but it over-corrects the top quintile and the both-docked stratum is not under-projected beyond the others on TEST. Net TEST dMAE is +0.004 (worse).

## Evaluation B: real-line holdout (PP + UD, first grade, standard, settled, pushes out)

| | W-L | hit | Over picks W-L, hit | Under picks W-L, hit | Over share | diff vs live |
|---|---|---|---|---|---|---|
| live | 10,463-9,049 | 53.62% [52.3, 54.9] | 5,358-4,611 53.75% [51.3, 56.1] | 5,105-4,438 53.49% [50.7, 56.3] | 51.1% | - |
| MB-1 | 10,415-9,097 | 53.38% [52.1, 54.6] | 5,682-4,983 53.28% [50.8, 55.6] | 4,733-4,114 53.50% [50.8, 56.2] | 54.7% | -0.25 [-0.87, +0.30] pts |
| L0 | 10,451-9,061 | 53.56% [52.2, 54.9] | 5,220-4,485 53.79% [51.3, 56.1] | 5,231-4,576 53.34% [50.6, 56.1] | 49.7% | -0.06 [-0.26, +0.13] pts |
| F-L10 | 10,416-9,096 | 53.38% [52.1, 54.6] | 5,443-4,743 53.44% [51.0, 55.7] | 4,973-4,353 53.32% [50.5, 56.1] | 52.2% | -0.24 [-0.65, +0.13] pts |
| H-core | 10,437-9,075 | 53.49% [52.3, 54.8] | 5,367-4,646 53.60% [51.1, 55.9] | 5,070-4,429 53.37% [50.6, 56.1] | 51.3% | -0.13 [-0.37, +0.08] pts |

By stat (W-L; Over picks / Under picks):

| | kills W-L | kills Over / Under | kills Over share | kills diff | HS W-L | HS Over / Under | HS Over share | HS diff |
|---|---|---|---|---|---|---|---|---|
| live | 5746-5054 (53.20%) | 3002-2712 / 2744-2342 | 52.9% | - | 4717-3995 (54.14%) | 2356-1899 / 2361-2096 | 48.8% | - |
| MB-1 | 5665-5135 (52.45%) | 3187-2978 / 2478-2157 | 57.1% | -0.75 [-1.55, -0.03] | 4750-3962 (54.52%) | 2495-2005 / 2255-1957 | 51.7% | +0.38 [-0.26, +0.95] |
| L0 | 5745-5055 (53.19%) | 2922-2633 / 2823-2422 | 51.4% | -0.01 [-0.29, +0.29] | 4706-4006 (54.02%) | 2298-1852 / 2408-2154 | 47.6% | -0.13 [-0.38, +0.14] |
| F-L10 | 5708-5092 (52.85%) | 3062-2810 / 2646-2282 | 54.4% | -0.35 [-0.92, +0.17] | 4708-4004 (54.04%) | 2381-1933 / 2327-2071 | 49.5% | -0.10 [-0.54, +0.32] |
| H-core | 5716-5084 (52.93%) | 3002-2742 / 2714-2342 | 53.2% | -0.28 [-0.62, +0.07] | 4721-3991 (54.19%) | 2365-1904 / 2356-2087 | 49.0% | +0.05 [-0.29, +0.36] |

Flips and coverage:

| | defined kills / HS | flipped rows (matches) | to Over / to Under | flipped rows: live W-L -> candidate W-L |
|---|---|---|---|---|
| MB-1 | 45.3% / 43.8% | 1160 (232) | 928 / 232 | 604-556 -> 556-604 |
| L0 | 45.3% / 43.8% | 264 (140) | 0 / 264 | 138-126 -> 126-138 |
| F-L10 | 100.0% / 100.0% | 737 (302) | 477 / 260 | 392-345 -> 345-392 |
| H-core | 50.5% / 52.2% | 416 (150) | 230 / 186 | 221-195 -> 195-221 |

MB-1 is **not testable on B (B0)**: with the frozen rule (only board lambdas logged by the row's time) the 5 + 5 pool exists for 45.3% of kills and 43.8% of HS rows, under the 50% floor. The freeze-time 72% count used every board player of the match regardless of time. Every candidate's flipped sides lost more than live's on those rows.

Calibration (never gating): stated chance of the picked side minus hit, by band

| | 50-55 | 55-60 | 60+ |
|---|---|---|---|
| live | 10,412: 52.4 - 51.9 = +0.5 | 6,090: 57.2 - 54.2 = +3.0 | 3,010: 63.6 - 58.3 = +5.3 |
| MB-1 | 10,698: 52.4 - 51.9 = +0.5 | 5,979: 57.2 - 53.8 = +3.4 | 2,835: 63.6 - 58.3 = +5.3 |
| L0 | 10,384: 52.4 - 51.6 = +0.8 | 6,092: 57.2 - 54.5 = +2.7 | 3,036: 63.6 - 58.4 = +5.2 |
| F-L10 | 10,519: 52.4 - 51.4 = +1.0 | 6,080: 57.2 - 54.7 = +2.5 | 2,913: 63.6 - 57.7 = +5.9 |
| H-core | 10,411: 52.4 - 51.6 = +0.8 | 6,103: 57.2 - 54.2 = +3.0 | 2,998: 63.6 - 58.6 = +5.0 |

## Exploratory (not PREREG, never gating): MB-1 with every board player of the match

Defined on 73.4% kills / 74.0% HS rows. MB-1 10,387-9,125, diff -0.39 [-1.24, +0.38] pts; Over picks 5,840-5,169 (53.05%) vs live 5,358-4,611 (53.75%); Over share 56.4%; 1804 flips (1422 to Over), flipped rows 940-864 live -> 864-940. L0: diff -0.09 [-0.34, +0.18] pts. It would not pass B1/B2 either.

## MB-1 on the current CS2 board (if it were on; no grade changed)

Board read 2026-12-20T05:23:22+00:00: 105 Maps 1-2 kills/HS records, **28 Over / 77 Under** now. MB-1 (kappa 6.6518, alpha 0.7) is defined in 2 of 5 matches (67 records: BC.Game vs FlyQuest m = 1.037, B8 vs Inner Circle m = 1.016; NAVI Junior vs QUAZAR has 4 + 5 board players, Glitch vs Phantom and Falcons Force vs TTG have one identified side). The board read groups players by saved HLTV team id (board records carry no pick-row team string), a small difference from the holdout rule. With MB-1 on: **11 sides flip, all Under -> Over; the board would be 39 Over / 66 Under.** Per-record detail in `board_effect.json`.

## Caveats

- The holdout weeks had been read before (PREREG section 8); nothing here was fitted on them.
- TRAIN/VALID baselines are in-sample for cm-2; only TEST and the holdout are out-of-sample.
- The holdout Over share was already 51.1% live (Nov 9 - Dec 18); the current board's Under lean (77 / 28) did not show over the period tested.
- Board-effect forecasts are the newest saved forecast for the same player / stat / line (forecast ids up to 312,609).

Files: `PREREG.md`, `DATA.md`, `pull.py`, `data.py`, `cands.py`, `feats.py`, `sides.py`, `checks.py` (`checks.json`, `checks_r2.json`), `fit.py` (`fit_choice.json`), `score.py` (`results.json`), `board.py` (`board_effect.json`).

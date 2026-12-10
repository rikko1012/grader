# tennis-sample-1210 - small-sample tennis chances: two frozen candidates

Status: **FROZEN** (this file and `sports/research/tennis_sample_1210.py` are committed before any outcome of the
evaluation population was tallied). Results are appended below the freeze line in a later commit; nothing above the
line changes after the freeze commit. Any later change of criteria is reported as a labelled revised analysis next to
the frozen one, never in place of it.

## 1. Where tennis chances, letters and stakes come from (main 5f2ef7e8)

- `sports/expansion_forecasts.fit()` - tennis finite-score lines (games won / played, sets won / played, tie-breaks;
  set-1 games won / played) with 5+ exact past matches (same tour, best-of, surface) use the **finite-score Dirichlet**:
  `mass_k = (count_k + 1/|support|) / (n + 1)`: one uniform pseudo-match. With n = 5..20 this is a raw frequency of the
  player's own last n matches: e.g. sets won Over 0.5 after 10 of 10 matches with a set won prints (10 + 2/3) / 11 =
  97.0% (A+); exact small fractions (3/4, 13/14) follow from the same form. Open counts (aces, double faults, break points
  won) use the over-dispersed count predictive. Under 5 matches: thin-t1 / thin-t2 population priors (failed tests;
  held by elig-1f: Lean, 0U, no chance shown).
- `make_forecast()` - letter = `gradecore.policy.grade(p_side, platform, variant, multiplier)`: `letter_for(p)` when p beats
  the break-even of the offered side (PrizePicks standard 2-pick 57.7%; Underdog 53.5% at multiplier 1.0, per-side
  multiplier otherwise), else Lean. Forecast `units` stays None for the count model.
- Member stake: `units_all.shown()` (ua-1) - the letter's table stake (A+ 3U, A 2U, A- 1.5U, B+ 1U, B 0.5U) and Lean 0.5U.
  So on the member page every count-model tennis prop is staked, A+ at 3U.
- The settled record (`expansion_settle.record`) counts one per prop (event, player, stat, period), newest forecast.

Earlier related tests (not repeated here): thin-t1 (n < 5, failed), tp-shrink-1 (the (b) form below with K = 40, grid edge,
real-line test 49 matches / 4 days, not passed, flag `TENNIS_POP_SHRINK` default OFF), ud-chance-1 (failed).

## 2. Data (read only)

- Source: `GET /api/sports/admin/expansion/results?sport=tennis&after=<rowid>&limit=500` (ADMIN, paged, sequential,
  0.4 s apart), pulled 2026-12-10 15:15:59Z - 15:16:40Z: 71 pages, 35,216 rows. Saved:
  `cs2_scout_ops/data/tennis_sample_1210/raw/results_after_*.json.gz` (concatenated pages sha256
  `baed1c197752c892ffc6a8286e1c5151b0219bf5518cb601e2d5064b9d422690`), fetch script `fetch.py` (sha256
  `06a01be441af0c0117b390d89fa232c95de4e728171ee6d1366f4a212c26523d`). No production write.
- Population (counts seen before the freeze; no outcome tallied):
  - `model_version = expansion-count-predictive-v1.1`, not thin, not lean-capped, sample >= 5;
  - member-visible: not a PrizePicks demon / goblin (`letter_basis = chance_payout_unknown` excluded, as the record does);
  - made before the start; settled over / under / push (DNP / retired / unreviewed excluded);
  - **one per prop**: key (event_id, stat, scope, actual), the newest forecast represents it. The export carries no
    player id, so the actual value stands in for the player. Consequences: a match-level stat (games / sets / tie-breaks
    played) merges both players' props into one (they share one outcome), the newest forecast supplying n; two players
    of one match with the same games-won total would merge (rare). Quote counts are reported alongside.
  - 23,244 quotes -> 3,620 props (3,459 Underdog, 161 PrizePicks); 3,582 rebuild exactly as the finite Dirichlet with
    integer side counts (every one best-of-3), 38 are open counts (aces / break points).
- Chronological split by match start:
  - **train** start < 2026-12-01T00:00Z (Nov 18 - Nov 30): 1,979 props, 359 matches. Nov 18 - 28 was already inspected by
    earlier analyses (hitrates_1127, snap_1128, the tp-shrink-1 / ud-chance-1 real-line re-scores).
  - **holdout** 2026-12-01T00:00Z <= start < 2026-12-10T00:00Z: 1,571 props, 293 matches. No earlier tennis hit-rate
    analysis of this window is known to this work (it cannot be ruled out that a board audit looked at some of it).
    Dec 10 (70 props) is excluded: only partly settled.

## 3. Candidates (at most two)

**(a) sample stake cap (letter kept).** A prop whose forecast used fewer than N past matches keeps its letter, side and
chance; its member stake is 0U. Props with n >= N keep the ua-1 table stake. N is chosen on train only from
{5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20} by the largest simulated even-money units of the staked set (stake x +1 win /
-1 loss / 0 push; ua-1 table stakes; ties -> smaller N). N = 5 means "no rule" (nothing changes).

**(b) population shrink (letters recomputed).** The finite-score pmf becomes `(count_k + k * pop_k) / (n + k)` with
`pop` = `expansion_thin_tennis.SHRINK_POP` (tour-gender ESPN best-of-3 population, fitted before 2026-08-22, so it
touches neither window) and k pseudo-matches. The side is the higher-chance offered side (it can flip; a row where live
graded the lower side is treated as one-sided and keeps its side); the letter is recomputed by the policy rule from the
new chance; the stake is ua-1's table stake of the new letter. Open counts (aces / break points) are unchanged. k is
chosen on train only from {0, 1, 2, 5, 10, 20, 40, 80, 160, 320, 640, 1280} by the lowest log loss of the graded side
(pushes excluded; ties -> smaller k). k = 0 means "no rule"; k = 1280 (the grid edge) means "not bracketed".

Underdog break-even per row is not in the export (per-side multipliers; 1,077 Underdog props printed Lean above the 53.5%
standard break-even). (b)'s recomputed Underdog letters use two frozen rules and every (b) check must hold under both:
- **opt**: break-even 53.5% (multiplier 1.0) unless the printed row proves it higher (printed Lean while `letter_for(p)`
  has a letter -> be >= p); a printed letter at p caps be below p; a flipped side uses 53.5%.
- **pes**: break-even at multiplier 0.87 (61.4%; a typical reduced-side multiplier in the Nov 28 archive) with the same
  proofs applied (printed letter -> min(61.4%, p); printed Lean-with-letter -> max(61.4%, p)); a flipped side 61.4%.
PrizePicks rows use the standard break-even in both.

## 4. Metrics, CIs, pass bars (frozen)

- Hit rate = wins / (wins + losses) on the props of a set; pushes reported, not counted.
- CIs: match-grouped percentile bootstrap, cluster = event_id, 2,000 resamples, seed 1210, 95%.
- Simulated units: even-money stake x +/-1 (never member P&L).
- Graded count: every prop keeps a letter or Lean under both candidates by construction (a) keeps letters; (b) recomputes
  them, Lean included) - verified in the output (letter counts per arm).
- Margin for "not worse": 2.0 points (`MARGIN = -0.02`).

**(a) PASSES only if all hold on holdout:**
- A1 N > 5;
- A2 hit rate of the staked set (n >= N) minus live staked set (every prop): point >= 0 and CI lower >= -2.0 pts;
- A3 hit rate kept (n >= N) minus capped (n < N): CI lower > 0 (the cap's justification must be demonstrated);
- A4 simulated units of the (a) staked set >= live (point).

**(b) PASSES only if all hold on holdout (B3 / B5 under both opt and pes):**
- B1 0 < k < 1280 (a rule exists and is bracketed);
- B2 calibration: paired Brier difference (b - live) CI upper < 0, and paired log-loss difference point < 0, on every prop;
- B3 selection, letters: hit rate of (b)'s non-Lean props minus live's non-Lean props: point >= 0 and CI lower >= -2.0 pts;
- B4 selection, every graded prop (side may flip): hit rate (b) minus live: point >= 0 and CI lower >= -2.0 pts;
- B5 letters kept: (b) non-Lean props >= 100 and >= one third of live's non-Lean count.
- Reported, not a bar: Over / Under share per stat (tp-shrink-1 picked a constant side per stat at book-like lines),
  simulated units, model-letter (payout-agnostic) hit rates, mean printed chance.

Calibration and selection are judged separately; both must pass for (b). Train numbers are reported for both candidates
but decide nothing except N and k. If neither passes, no grading code changes. If one passes it ships behind a flag
(default ON) with `TENNIS_SAMPLE_FROM_DEFAULT = "2026-12-11T00:00:00Z"` (env `TENNIS_SAMPLE_FROM` overrides; flag 0 =
byte-identical rollback), forecasts made before FROM never change, and a before / after preview of the current tennis
board is added here.

Run: `python -m sports.research.tennis_sample_1210 <raw dir> <out.json>` (once, after the freeze commit).

---- FREEZE LINE ----

**Dated note (2026-12-10, after the run):** the frozen script moved from `sports/research/tennis_sample_1210.py` to
`research/tennis_sample_1210/evaluate.py`, byte-identical (git blob `b065f8b0253d0d63ac95932ac218a71b34cf91b9` at both
paths), because `gradecore/tests/test_core.py` forbids `gradecore` imports under `sports/` outside the listed boundaries.
Run it as `python -m research.tennis_sample_1210.evaluate <raw dir> <out.json>`; from the new path it reproduces
`results.json` byte for byte.

## 5. Results (run once after the freeze commit e58dbfa1; appended - nothing above the freeze line changed)

Run 2026-12-10 against the saved pages above: `results.json` (sha256
`12ac8d41bdba1961f157a8db866f5fef9b94165123409bb927562040ae98c904`), copy in `sports/research/results/tennis_sample_1210.json`.
3,620 props (3,582 finite rebuilt exactly, 38 open counts); train 1,979 props / 359 matches, holdout 1,571 props / 293
matches, 70 Dec-10 props excluded. Hit rates are W / (W + L) per prop; no pushes occurred in either window. CIs are
match-grouped (event_id) 95% bootstrap, 2,000 resamples, seed 1210. Units are simulated even-money units (ua-1 table
stake x +/-1), never member profit.

### Fitting on train (decides N and k only)

- (a) simulated units of the staked set by N: 5 (live) 379.5, **6 385.5**, 7 358.5, 8 370.5, 9 350.0, 10 322.5, 12 308.0,
  14 283.0, 16 235.0, 18 134.5, 20 121.5 -> **N = 6** (only n = 5 props lose their stake).
- (b) train log loss by k: 0 (live) 0.70564, 1 0.70666, 2 0.69618, 5 0.68145, 10 0.67236, 20 0.66698, **40 0.66510**,
  80 0.66521, 160 0.66589, 320 0.66649, 640 0.66688, 1280 0.66710 -> **k = 40** (bracketed: 20 and 80 both worse; the same
  K tp-shrink-1 chose on synthetic lines). The curve is flat from 20 to 160 (within 0.001).

### (a) sample stake cap, N = 6 -> **FAILED**

| | train | holdout |
|---|---|---|
| live staked (every prop) | 1143-836, 57.8% | 903-668, 57.5% |
| (a) staked (n >= 6) | 1091-773, 58.5% | 826-615, 57.3% |
| capped (n = 5) | 52-63, 45.2% | 77-53, 59.2% |
| staked minus live (CI) | +0.8 pts (+0.2..+1.4) | -0.2 pts (-0.9..+0.6) |
| kept minus capped (CI) | +13.3 pts (+3.8..+23.1) | -1.9 pts (-10.8..+8.0) |
| simulated units live -> (a) | 379.5 -> 385.5 | 358.0 -> 305.0 (diff CI -115.0..+3.5) |

Checks: A1 pass (N = 6), A2 fail (point -0.2 pts), A3 fail (CI crosses 0; the train gap reversed on holdout), A4 fail
(-53.0 units). No demonstrated benefit from capping the n = 5 props; not implemented.

### (b) population shrink, k = 40 -> **PASSED every frozen check** (letter checks under assumed Underdog payouts - see the post-hoc real-multiplier check below, which does not confirm them)

| | train | holdout |
|---|---|---|
| Brier live -> (b) (paired diff CI) | 0.2521 -> 0.2372 (-0.021..-0.009) | 0.2492 -> 0.2363 (**-0.019..-0.006**) |
| log loss live -> (b) (paired diff CI) | 0.7092 -> 0.6692 (-0.056..-0.026) | 0.7030 -> 0.6669 (**-0.052..-0.020**) |
| every graded prop: hit live -> (b) | 1143-836 57.8% -> 1189-790 60.1% | 903-668 57.5% -> 945-626 **60.2%** |
| diff (CI) | +2.3 pts (+0.5..+4.2) | **+2.7 pts (+0.6..+4.7)** |
| non-Lean letters live | 549-506 52.0% (1,055) | 456-371 55.1% (827) |
| non-Lean letters (b) opt | 828-551 60.0% (1,379) | 674-432 **60.9% (1,106)** |
| diff opt (CI) | +8.0 pts (+5.0..+11.0) | **+5.8 pts (+2.4..+9.3)** |
| non-Lean letters (b) pes | 633-412 60.6% (1,045) | 518-326 **61.4% (844)** |
| diff pes (CI) | +8.5 pts (+5.7..+11.5) | **+6.2 pts (+2.8..+9.7)** |
| simulated units live -> (b) opt / pes | 379.5 -> 590.5 / 578.0 | 358.0 -> 503.0 / 491.5 |
| mean printed chance live -> (b) | 66.7% -> 63.6% | 66.4% -> 63.9% |
| sides flipped | 294 of 1,979 | 276 of 1,571 |
| Over share live -> (b) | 57.6% -> 58.1% | 52.8% -> 57.4% |

Holdout letters (props): live A+ 403, A 130, A- 99, B+ 112, B 83, Lean 744; (b) opt A+ 188, A 376, A- 231, B+ 149, B 162,
Lean 465; (b) pes A+ 188, A 376, A- 231, B+ 44, B 5, Lean 727. Every prop keeps a letter or Lean in every arm (1,571 of
1,571). Payout-agnostic model letters (letter_for(p) alone): live 790-522 60.2% (1,312) -> (b) 834-497 62.7% (1,331).

Checks (holdout): B1 pass (k = 40, bracketed); B2 pass (Brier CI upper -0.006 < 0; log loss -0.036); B3 pass under opt
(+5.8, CI lower +2.4) and pes (+6.2, CI lower +2.8); B4 pass (+2.7, CI lower +0.6); B5 pass (opt 1,106 / pes 844 non-Lean
props vs 100 and one third of live's 827).

Per stat, holdout (hit live -> (b); Over share live -> (b)) - reported, not a bar:

| stat | props | live | (b) | Over share |
|---|---|---|---|---|
| set 1 games won | 393 | 51.4% | 59.0% | 67.7% -> 96.7% |
| set 1 games played | 235 | 60.9% | 64.3% | 55.3% -> 52.8% |
| games played | 261 | 51.7% | 47.1% | 48.7% -> 47.9% |
| sets won | 240 | 55.0% | 54.6% | 93.8% -> 100% |
| sets played | 227 | 65.6% | 70.9% | 18.5% -> 1.8% |
| tie-breaks played | 175 | 68.6% | 70.3% | 6.3% -> 0% |
| games won (full) | 27 | 44.4% | 51.9% | 66.7% -> 66.7% |
| break points won (open count, unchanged) | 13 | 76.9% | 76.9% | 84.6% |

Caveats, stated plainly:
- The gain is largest where (b) moves the side to the tour's usual result at the line (set-1 games won to Over, sets
  played / tie-breaks to Under). Four stats become (nearly) one-sided: their props on one day share an outcome driver
  (an upset- or tie-break-heavy day hits all of them together; under-lean-correlated-risk). Full-match games played is
  the one stat that went down on holdout (-4.6 pts, 261 props) after going up on train (+3.9).
- Underdog letters in the evaluation are bounded (opt / pes), not exact: the export has no per-side multipliers. The
  implementation grades with each offer's real multiplier (policy.grade, unchanged).
- Prop identity is (event, stat, scope, actual) - see section 2.
- 293 holdout matches over 9 days; Nov 18-28 (train) had been looked at before; no earlier hit-rate study of Dec 1-9 is
  known to this work.

### Post-hoc check at REAL Underdog multipliers (after the frozen run; train window; labelled post-hoc)

The frozen B3 / B5 letter checks used two ASSUMED Underdog break-even rules (opt / pes) because the export has no per-side
multipliers. The board preview below (real multipliers) contradicted them: non-Lean letters 38 -> 28 (0.74x), below the
holdout's pes count (844 vs live 827, 1.02x) - so pes was not a lower bound. The only SETTLED tennis rows that carry both
Underdog multipliers are snap_1128's (`cs2_scout_ops/data/snap_1128/tennis/rows.jsonl.gz`, board snapshots joined to
forecasts, Nov 17-28 = train window). `cs2_scout_ops/data/tennis_sample_1210/realmult_check.py` -> `realmult_check.json`:
the frozen population's Underdog props whose representative forecast has both multipliers - 315 props / 68 matches; live
letters reproduce from `policy.grade` at the real multiplier 315 / 315.

| (real multipliers) | live | ts-1 (k = 40) | diff (match CI) |
|---|---|---|---|
| non-Lean letters | 93-83, 52.8% (176) | 45-57, **44.1% (102)** | **-8.7 pts (-18.0..+1.1)** |
| every graded prop | 183-132, 58.1% (315) | 184-131, 58.4% (315) | +0.3 pts (-4.0..+5.1) |

At the payouts members get, ts-1's letters did WORSE on this subset (CI just crosses 0; small, train-window, post-hoc).
A plausible mechanism: Underdog cuts the multiplier on the side the population favours, so ts-1's chance (which moves
toward that side) clears the break-even less often there and its surviving letters lean toward the side the price
disfavours. So **B3 (letter selection) is not verified at real payouts**, and the frozen pass does not stand for the
letters members see. Calibration (B2) and every-prop side selection (B4) are payout-free and stand.

Other review notes (dated 2026-12-10, after the run):
- One-sided lines: `shrunk()` keeps the live side only when the live chance is under 50%; a one-sided line whose live side
  is above 50% could flip to an unoffered side in the evaluation. On the 15:27Z board 1 of the 83 touched member lines is
  one-sided (1.2%); B4's +42 holdout wins all come from the 276 flipped props, so a small share may be unofferable.
- Member lines: members see PrizePicks standard + Underdog balanced (`workspace_expansion._eligible`). The export cannot tell
  an Underdog alternate from a balanced line, so the evaluation population may include some Underdog alternates; the board
  preview is member lines only (all 144 Underdog board offers were `balanced`).
- Holdout inspection: the elig-1204 round-2 band evidence (`cs2_scout_ops/logs/expansion_elig_1204/r2/band_evidence.json`,
  pulled 2026-12-04) scored tennis printed-chance bands on real lines through Dec 3, so Dec 1-3 of this holdout had been
  looked at in aggregate (by chance band, not by either candidate). Section 2's "no earlier hit-rate study of Dec 1-9" is
  corrected by this note.

### Decision

(a) is not implemented. (b) is implemented as **ts-1** but **DEFAULT OFF** (`TENNIS_SAMPLE=1` turns it on - owner call;
unset / 0 = byte-identical to the previous release), from `TENNIS_SAMPLE_FROM_DEFAULT = "2026-12-11T00:00:00Z"` (env
`TENNIS_SAMPLE_FROM` overrides; an unparseable or zone-less value falls back to the default):
`sports/expansion_thin_tennis.sample_on()` + `sports/expansion_forecasts.fit()` take the existing tp-shrink-1 path
(SHRINK_POP, K = 40) for forecasts made at or after FROM; the forecast records `pop_shrink: {"version": "ts-1", "k": 40}`.
Stored rows made before FROM never change (publish inserts new ids only; settled props keep their pre-FROM forecast in
the record), but publish re-forecasts every open offer on each run, so an offer still open at FROM gets a NEW ts-1 forecast
(new id) and the board shows ts-1 for it from FROM on (corrected 2026-12-10 - the first wording said pre-FROM forecasts
are "never re-made"; `sports/tests/test_tennis_sample_1210.py::test_saved_rows_made_before_from_never_change` pins exactly
this). Best-of-5 lines (no pmf), open counts, thin (n < 5) and component
lines, and soccer are unchanged. Why OFF although the frozen bar passed: the letter part of the bar rested on an
assumption the real-multiplier check above contradicts, and letters / stakes change only through a tested rule.
What would decide it: a forward or re-scored test of ts-1 letters at real Underdog multipliers (save the offered side's
multiplier with each forecast or snapshot, then score ts-1 vs live letters per prop, match-grouped CI). Note for whoever
turns it on (corrected 2026-12-10 - the first wording named two tests in one file; measured on the pre-fix test files with
`TENNIS_SAMPLE=1` in the test process): (i) FROM reached by the real clock but after the fixtures' fixed clocks
(`TENNIS_SAMPLE_FROM=2026-12-10T00:00:00Z`): 17 cases in 2 files fail - `sports/tests/test_offered_side_e2e_sports.py`
(`test_model_under_on_a_standard_over_only_line_is_the_graded_side[tennis]`, `test_goblin_over_only_keeps_the_feeds_side[tennis]`)
and `sports/tests/test_wager_list_1203.py` (15 tennis cases of `test_soccer_tennis_full_path`); (ii) FROM also before the
fixtures' clocks (`TENNIS_SAMPLE_FROM=2020-01-01T00:00:00Z`): 22 cases in 4 files - the above plus
`test_exp_proj_1121.py` (2 tp-shrink-1 pins) and `test_expansion_elig_1204.py` (3 replay / pinned-id / defaults vs main).
Those files and `test_audit1128_expmodel.py` now clear `TENNIS_SAMPLE` / `TENNIS_SAMPLE_FROM` with the other tennis flags,
so they test the shipped default whatever the process env holds (all pass with both settings above).

### Saved before / after preview of the current tennis board

Board read once 2026-12-10 15:27:30Z (built 15:25:42Z; `board_tennis.json.gz` sha256
`f9344bb6f5e5c32d3505498463d6b67ce3e88fb8bf5957553141a818614bb265`), forecasts = the newest export row of each offer key;
`cs2_scout_ops/data/tennis_sample_1210/preview.py` (sha256 `9582360ab4056d4dea02e1f1f8b60213556ed8592dee2d831ec1e46f50d21e53`)
-> `preview.json` (sha256 `00b2cae9ff3a4c585dd0af89d7bcb7afe9cb23e22c712ba7cd99491630f4c29d`; member lines only:
PrizePicks standard + Underdog balanced). Letters graded with each offer's real side multiplier; the 83 live letters on the
touched rows reproduce exactly (83 / 83). 164 offers on the board (Underdog balanced 144, PrizePicks standard 8 / goblin 7 /
demon 5), 87 with a saved member-line forecast, 83 changed by ts-1 (count-model finite lines with 5+ matches; 1 of them
one-sided); 4 held rows unchanged. This is what the board WOULD show with `TENNIS_SAMPLE=1`; as shipped (default OFF) the
board is unchanged. Real-multiplier check: `realmult_check.py` sha256
`5a2e1f1e6f02614261d34de5dc9f86459efae74fd7f7eda789b75a2c162b53a8` -> `realmult_check.json` sha256
`8b309b600d11d41096a641223c5043c079495ff5513ad7ce882a2222c0fd6b55`.

| letter / stake | before (live) | after (ts-1) |
|---|---|---|
| A+ 3U | 17 | 4 |
| A 2U | 9 | 7 |
| A- 1.5U | 3 | 6 |
| B+ 1U | 4 | 8 |
| B 0.5U | 5 | 3 |
| Lean 0.5U | 45 | 55 |
| Lean 0U (held) | 4 | 4 |
| graded (letter or Lean) | 87 | 87 |
| non-Lean letters | 38 | 28 |
| total stake shown | 102.5U | 72.0U |

Moves: A+ -> A 4, A- 2, B+ 1, B 1, Lean 5; A -> A- 1, B+ 1, Lean 4; A- -> B+ 1, B 1, Lean 1; B+ -> B 1, Lean 2;
B -> B+ 1, Lean 4; Lean -> A- 3, B+ 3. 14 sides flip; Over 48 -> 50 of 87. On this afternoon snapshot non-Lean letters
fall 38 -> 28 (Underdog's reduced multipliers on the favoured side turn more shrunk chances into Lean than the opt bound
assumed); on the holdout the same rule kept 844-1,106 non-Lean props vs live 827.

## 6. Real-payout letter check of ts-1 (FROZEN 2026-12-10 before any outcome of it was tallied)

Why: section 5's letter checks (B3 / B5) used ASSUMED Underdog break-evens; ts-1 turns on only if its letters pass at the
REAL payout of the offered side. This section is written and committed before scoring; results go below it, labelled.

**What exists (inventory, read-only, 2026-12-10):**
- Production: the quote revision history (`quotes.db` + `archive/quotes/*.jsonl.xz` on the sports worker's disk) holds every
  offer revision with both Underdog multipliers, but **no route exports it**. Of the routes in `sports/web.py`, the admin
  forecast export `/api/sports/admin/expansion/results` carries no multiplier, line type or offer revision; `line_usual`,
  `offers/moves`, `admin/picks` and `admin/slips/log` carry no tennis payouts; the esports `/admin/slips.json` /
  `/admin/slip_batches.json` hold no tennis legs (checked 2026-12-10). The member board serves the current board only.
  Reading the worker's disk would need a shell - not done (read-only rule).
- Local: every file under `cs2_scout_ops` (data, logs, exports), the live checkout `C:/Users/tikic/cs2_scout`, the session
  scratch areas and `Downloads/grader-upgrade`, modified since Nov 17 (scratch: since Nov 29), that holds an offer of the
  export (raw id or board row id `e-`+sha256(id)[:24]) next to a payout field was found
  (`cs2_scout_ops/data/tennis_sample_1210/realpay/scan2.py`, `scan3.py`; 414,768 files read). Prices were taken only from
  board records (`offer.over/under.payout`, `market.line_type`) and quote rows (`sides.*.multiplier`, `variant`) whose
  `offer_key = digest([sport, platform, offer_id, revision])` equals the representative forecast's - an exact revision join
  (`extract.py` -> `found.json` sha256 `530616b8d5f8f5932794f84dd9a14db00285b849c9a48e297f16feafc295a267`) - plus
  snap_1128's forecast-joined rows (train only). Raw Underdog API pulls carry no revision and were not used.
- Coverage of the frozen population: Underdog props whose representative forecast has both real multipliers
  (`coverage.py` -> `coverage.json` sha256 `6fd000fd7518d5f97495dd1610cc0b91da5f6b61e2fd34cbce90f5f54300acc4`; no outcome read):

| window | Underdog props | with real multipliers | matches covered / all | live non-Lean covered | covered days (props) |
|---|---|---|---|---|---|
| train Nov 18-30 | 1,905 | 383 | 77 / 342 | 212 | Nov 18 43, 19 126, 20 127, 21 39, 22 9, 23 37, 24 2 |
| holdout Dec 1-9 | 1,484 | 128 | 29 / 261 | 69 | Dec 2 1, 3 39, 4 72, 5 16 |

  Validity (outcome-free): the live letter reproduces from `policy.grade(p, 'underdog', multiplier=real side multiplier)` on
  383 / 383 train and 128 / 128 holdout covered props. PrizePicks standard (87 holdout props) has a fixed published
  break-even, so its letters were already at the real payout in section 5. Selection caveat: covered props are only those
  whose exact forecast revision was on a board snapshot / store copy someone saved (clustered on Dec 3-4), not a random
  sample.

**Sufficiency rule (set after the outcome-free counts above, before any outcome of this check):** the holdout check is
scored only if ALL hold on the covered holdout Underdog props: S1 >= 150 covered matches (about half of the holdout's 293;
the 68-match snap_1128 check had a CI half-width of ~9.5 pts, so ~150 matches are needed to expect ~6 pts); S2 >= 100 live
non-Lean letters; S3 >= 3 covered days with >= 20 props each (the worst-days clause needs them); S4 live letters reproduce on
>= 99% of covered props. Train-window rows decide nothing (K = 40 was fit there; snap_1128's post-hoc look is section 5).

**Bar (frozen; all on holdout, Underdog at the REAL multiplier of the offered side; PrizePicks standard at its break-even):**
- ts-1 letter = `policy.grade(p_ts1, platform, line_type, multiplier=real multiplier of ts-1's side)`; a side the line does not
  offer keeps the live side (evaluate.shrunk's one-sided rule). Non-Lean = a letter other than Lean.
- R1 hit rate of ts-1 non-Lean props minus live non-Lean props: point >= 0 and match-grouped bootstrap 95% CI lower bound
  > -2.0 pts (cluster = event_id, 2,000 resamples, seed 1210).
- R2 graded count kept: every covered prop has a letter or Lean in both arms.
- R3 worst days: the 3 covered start dates (UTC) with >= 20 props and the lowest live non-Lean hit rate (ties -> more props);
  pooled over them, ts-1 minus live non-Lean hit rate (point) >= -(half-width of R1's CI).
- Reported, not a bar: Over share per stat (live -> ts-1), non-Lean counts, simulated even-money units.
- Pass = S1-S4 and R1-R3 -> `TENNIS_SAMPLE` default ON with `TENNIS_SAMPLE_FROM_DEFAULT = "2026-12-11T06:00:00Z"`,
  `TENNIS_SAMPLE=0` byte-identical rollback. Fail, or S1-S4 not met -> ts-1 stays OFF; the forward path is tpay-1 (the real
  payout saved on every new tennis forecast and returned by the admin export), scored with this same bar once >= 150
  matches with tpay-1 rows have settled.

### Result of section 6 (appended after the freeze commit 6b32e669; nothing above changed)

Sufficiency on the covered holdout Underdog props: S1 **29** covered matches (< 150) FAIL; S2 **69** live non-Lean letters
(< 100) FAIL; S3 **2** covered days with >= 20 props (Dec 3, Dec 4; < 3) FAIL; S4 128 / 128 live letters reproduced PASS.
-> **Data too thin: the holdout real-payout check was not scored** (no holdout outcome of ts-1 at real payouts was tallied).
**ts-1 stays DEFAULT OFF** (`TENNIS_SAMPLE` unset / 0; `TENNIS_SAMPLE_FROM_DEFAULT` stays "2026-12-11T00:00:00Z"). The only
real-payout evidence remains section 5's post-hoc train-window look (315 props / 68 matches: ts-1 letters 44.1% vs live
52.8%, -8.7 pts, CI -18.0..+1.1), which points the wrong way.

Forward path (built in this PR, record only): **tpay-1** - `sports/expansion_forecasts.publish()` saves `offered_payout`
(`version`, `platform`, `line_type`, `side`, `multiplier`, `multipliers` {over, under}, `break_even`) on every new tennis
forecast row, and `/api/sports/admin/expansion/results` returns it with `offer_revision`. Not in `make_forecast`'s output or
the forecast id, not in `forecasts.json` (the board): ids, letters, stakes, sides and the board are byte-identical
(`sports/tests/test_tennis_sample_1210.py`). Rollback `TENNIS_PAYOUT_CAPTURE=0`. Once deployed and >= 150 holdout-style
matches with tpay-1 rows have settled, ts-1's letters can be scored with the frozen bar above: re-run ts-1's pmf on each
saved forecast (the export's `p_side`/`side` plus the finite-score rebuild in `research/tennis_sample_1210/evaluate.py`)
and grade it at the saved multiplier of its side.

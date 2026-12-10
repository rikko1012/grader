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

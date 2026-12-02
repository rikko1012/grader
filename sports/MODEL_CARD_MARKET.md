# Model card - Scout Sports market candidates (mc-1, mkt-&lt;source&gt;, mi-1, sharp-2) and the grade policy

Registered in `sports/research/REGISTER.md` section 10 before any evaluation (2026-10-23). Forward only: no historical
player-prop quotes exist, so none of these has any evaluation yet. Validation state of every market version:
**unvalidated**. Data rights: Kalshi and ESPN display are owner-attested (owner attestation 2026-10-23).

## Sources (sports/books, sports/kalshi.py) - what actually covers NBA / NFL props (read 2026-10-23)

| Source | Access here | NBA props | NFL props | In mc-1 |
|---|---|---|---|---|
| Kalshi | public | points, rebounds, assists, threes, PRA, steals, blocks ("N+" ladders; 2,648 markets) | pass / rush / rec yards, receptions, rush and pass attempts, completions, TDs, INTs (3,378) | yes (sharp2.eligible_rung) |
| Polymarket | public gamma API | points, rebounds, assists, threes, steals, blocks: 2,622 "Player: Stat O/U line" markets, 100% resolved to ESPN players | passing / rushing / receiving yards, receptions, passing attempts / completions: 2,012 markets, 1,663 resolved | yes |
| The Odds API | ODDS_API_KEY on Render only | key not set here - parser = foundation adapter, event resolution by exact ESPN team names, credit ledger (500 / month, 50 reserve, <= 6 events x markets per cycle) | same | yes, once live |
| Thunderpick | THUNDERPICK_API_KEY on Render only | key not set here; NBA / NFL sport paths and prop format UNVERIFIED -> capture-only inventory | same | no, until verified |
| OddsPapi | ODDSPAPI_API_KEY on Render only | key not set here; prop market ids UNVERIFIED -> capture-only | same | no, until verified |

Polymarket contract texts (NBA and NFL): YES / Over = more than the line, NO / Under = the line or fewer, overtime
included, a player who is inactive or does not play resolves **NO / Under** - so its price is unconditional on
playing; mc-1 divides its midpoint by (1 - d), d = 0.0749 (NBA, ds-1 train DNP share of rotation players; NFL d = 0,
reason-coded). Kalshi settles an inactive player at a fair price; pick'em platforms void a DNP.

## mc-1 (market-only consensus) and mkt-&lt;source&gt;

Per source: eligible quote nearest the target line (two-sided, spread <= 0.05, liquidity / trades, observed before the
start and <= 15 min old, same event / player / stat / full-game scope / ordinary variant) -> P(Over | no push) at its
line -> moved to the target line with the foundation's dispersion.json shape (never sm-1) -> equal-weight log-odds mean
over sources (weights fixed in advance). Unconditional output with the shape's push mass at a whole line. The target's
own platform never anchors it (PrizePicks / Underdog are never sources). mkt-&lt;source&gt; = the same rule with one source.

## mi-1 (market-informed)

sm-1's calibrated PMF for that player, shifted by one mean factor fitted to the same eligible sources (least squares on
log-odds). Shape from the statistical model, location from the market. Uses the same quote ids (input_snapshot_ids).

## First forward run (scratch store, 2026-10-23 23:04 UTC, `sports/research/results/model_forward_run_2026-10-23.json`)

| League | sm-1 | mi-1 | mc-1 | of which consensus (>= 2 sources) | mkt-kalshi | mkt-polymarket | sharp-2 |
|---|---|---|---|---|---|---|---|
| NBA | 515 | 394 | 394 | 95 (both leagues) | 390 | 96 | 390 |
| NFL | 884 | 568 | 568 | | 568 | 3 | 568 |

Targets without an eligible market quote (NBA / NFL): spread > 0.05: 62 / 146; no quote for that player and stat:
55 / 158; untraded Kalshi rung: 3 / 9. Most Polymarket NFL books were empty (0.01 / 0.99) and failed the spread filter.
Evaluation: on the same settled target offers, separately per version (learning.scorecard), gate F (REGISTER.md 7).

## Grade policy sports-gp-1 (sports/model/grade_policy.py)

Unrounded calibrated unconditional probability of each OFFERED side; chosen side = the offered side with the higher
probability. Bands (anchored on published Underdog break-evens 53.45% / 55.59%): A >= 0.60, B >= 0.5559, C >= 0.5345,
else "Lean Over / Lean Under". Separate output fields: validation_state, band, grade (= band only when
forward-validated), stake_units (0 until gate F; then sports-sp-1: A 1.0U, B 0.5U, C / Lean 0U; any data-quality code
-> 0U with the letter kept), stake_reason, data_quality, per-side availability (an unoffered side is "unavailable",
never a tradable probability). Member text: unvalidated -> "Projection only - model not yet validated";
history-validated (sm-1 NBA points / rebounds / assists / threes) -> "Projection - validated on past games, not yet on
live lines".

## API (read-only, precomputed snapshots; sports/api_model.py, two ROUTES lines)

- `GET /api/sports/model/forecasts?league=nba|nfl[&event_id=&player_id=&stat=&model_version=&limit<=500]` (member)
- `GET /api/sports/model/ladder?league=&forecast_id=[&lines=a,b,c]` (member) - every alternate line from the
  forecast's one distribution: P(X > L), P(X < L), P(X = L)
- `GET /api/sports/model/registry` and `GET /api/sports/model/features` (member)
- `GET /api/sports/admin/model/learning` (admin) - scorecard, gate F status, diagnostic queue

Handlers only read `<SPORTS_DATA_DIR>/model/api/*.json` written by the worker (`train forecast | learn | snapshot`),
through web.cached (single flight, keyed by file mtime): 1,000 cached calls took 0.03 s here; first load 0.02 s.

## cal-mi-1 - market-informed calibration of the displayed Scout chance (REGISTER.md A8, 2026-10-25)

Why: production bl-1 (owner relay 2026-10-25, ~8 game-days, below the 20-game minimum): Scout favoured Under while
Overs won; A bands stated ~0.70 hit 0.47-0.58. Hypothesis: sm-1 ignores the book line / market price.

Rule: P(Over | no push) = sigmoid(a + w_s logit P_scout + w_m logit P_market) at a quote with an mv-1 market chance,
sigmoid(b + v_s logit P_scout) without; push atom unchanged (sums to one). Penalised ML (prior = identity = live chance,
LAMBDA 20), league pooled then per stat; walk-forward by game-day on settled props only; promotion per league x stat
(A8 6) sets the market's `on` flag. Code `sports/model/cal.py`; one serving function `cal.adjust` called from
`board_view.calibrated` in `snapshots.guard_row` and `sheets`; quotes carry `ca` (calibrated po / pu / pp, raw, version,
mode M / S); the page's `scoutAt`, match / player cards, compare, sheets, slip legs (`pool.cal_by_record`) and tracked
picks (`snapshots` cal.json -> `picks.cal_quote`) read it. Forecast records keep the raw sm-1 chance.

Switches: `SPORTS_CAL_MI=0` (global off); per market `params["<lg>:<stat>"].on`. Weights:
`<SPORTS_DATA_DIR>/model/cal_mi.json` (owner's Shell `python -m sports.model.cal fit`), else the committed default
`sports/model/artifacts/cal_mi_default.json`; invalid -> next; none valid -> off.

**ac-2 (NBA assists, 2026-11-21, `sports/model/ac2.py`, flag `NBA_ASSISTS_CAL2`, default OFF, `=1` enables).** cal-mi-1
fails A8a for nba:assists every day (its intercept pushes the share favouring Over to ~0.32 vs over rate ~0.48), so
assists was the only NBA stat shown at the raw sm-1 chance. ac-2 shows assists at q = sigmoid(b logit P_raw), zero
intercept (sides never change; share Over = raw share), b = 0.4733 (penalised ML, ridge 20 toward 1, 3,807 P1 rows,
26 game days 10-24..11-20). Walk-forward (23 test days, 3,368 rows, 179 games): log loss -0.0055, game CI
[-0.0106, -0.0002], day CI [-0.0108, -0.0009], share Over 0.40 vs over rate 0.48 -> cal.report PASS (i); d-2 lag
-0.0058 [-0.0109, -0.0005]. Board order: pc-1 -> cal-mi-1 (wins if ON for assists) -> ac-2. Gradecheck scores assists at
the ac-2 walk-forward chance (counts.chance_ac2). Evidence: cs2_scout_ops/logs/audit_1121/round2/nba-cal/.
Passed the registered test (PREREG a-d, lag included) but default OFF under the graded-count / preview-first rules:
graded assists rows -34% on the test days (A 1,179 -> 240, which is also the intended effect). On the higher-chance-side
population no side changes, so all-row hit is identical and best-prop hit shows no difference (1491-1034 vs 1483-1042).
ADVERSE N4 interaction (post-hoc, prover-confirmed): N4 compares the shown chance with the market, so on the 689 rows
with a saved market chance the props ac-2 newly holds went 78-48 (61.9%, game CI [52.5%, 71.1%]) and kept-lean hit falls
51.4% -> 47.9%; live board replay 2026-11-22: assists leans 71 -> 53 (Over 28 -> 12), 18 graded quotes lose side and
letter. Top assists legs stay ~78% Under. Do not enable as built.
Owner option `NBA_POINTS_NOLETTER` (default OFF): NBA points keep their side but show Lean instead of a letter, on every
letter path (board quote, tracked pick, slip pool, public results, gradecheck - all via `board_view.research_grade`);
turning it on also relabels past settled points letters in the public record and gradecheck.

Committed default (local, A8 8; `sports/research/results/cal_mi_local_nba_1023.json`): 443 reconstructed NBA props of
one night (7 games), 188 with a market chance (Kalshi / Polymarket only). Leave-one-game-out, live -> cal-mi:
points log loss 0.789 -> 0.722 (game CI -0.113..-0.012), threes 0.745 -> 0.701 (-0.106..-0.011), rebounds 0.732 -> 0.704
(-0.059..+0.026), assists 0.729 -> 0.687 (-0.096..+0.004); but the share favouring Over fell to 0.16-0.30 against a
realised over rate of 0.42-0.50 (that night's Unders) -> rule 6 (ii) FAILS for all four: every market is OFF in the
committed default. The fitted S slope v_s was 0.16-0.26 (the raw sm-1 chance carried little information that night).
One night is not evidence either way; the production walk-forward fit decides.

## mb-1 market-side grade (SPORTS_MARKET_GRADE, default OFF; EXPERIMENTAL; branch claude/mb1-market-grade-1202)
Not a replacement of live grading; the switch stays OFF until the code review passes AND forward evidence supports it
(Codex decision 2026-12-02). On a PrizePicks standard / Underdog balanced quote with both sides listed and a usable
consensus market chance at that exact line, the board's side is the market's favoured side, the shown chance is the
market's UNCONDITIONAL chance of that side and the letter is the sports-gp-1 band of it (`board_view.market_grade`).
Probability semantics (`board_view.market_unconditional`): a consensus view (po + pu + pp) is unconditional; a two-way
view without pp is conditional on a decisive result and becomes unconditional with the model's push chance at a whole
line (half lines push 0; a whole line with an unknown push is not graded); only rounding (|sum - 1| <= 0.02) is
normalised, anything else - out-of-range, non-finite, no source, display-only stale views - is rejected. Consumers
rebuild the other side as 1 - pl - pp, never 1 - pl. The model's side disagreeing caps the letter at C; a model held by
sg-2 is not read. N4, cap-3 and sg-2 do not hold these rows; containment (every source, with or without a model view),
av-1 and os-2 still do. Stakes: EVERY mb-1 letter is 0U (MB_STAKED empty); the hub record, ua-1 / units_all, Auto-build
member legs and the featured best prop never take a stake or a feature from an mb-1 letter. Secondary ("more") markets
get the same rule with no model estimate. Switch values: `1` = NBA + NFL, `nba` = NBA only.
Evidence (LIMITED, RETROSPECTIVE, timing-unverified): cs2_scout_ops/logs/mb1_1202/controlled/REPORT.md + REFUTE.md -
on the same 4,404 NBA PP/UD lines (Nov 10-28) the market side was not shown to beat the live rule (lettered hit +2.1
pts, 95% CI -1.7..+5.3; no gain at equal pick counts); the market's chances had the best log loss (0.689 vs the model's
0.701). The book's own line is not saved (mc-1 shifts a book's nearest line with at_target) and market_age_s is 0 by
construction. NFL: weaker and untested at equal counts. Not yet changed: the public record (results_public lean_side)
and gradecheck still score the model side; read both before switching it on.

### sb-1 served basis (tracking and slips for mb-1 rows; switch OFF = no change)
Every surface records and checks the chance it SHOWED, on the basis it showed:
- **Board and player card** (web/sports/picks.js): makeLeg / trackItem take the book price from q.x (side pl, push pp, other side 1 - pl - pp), with or without a forecast. They tag the leg `chance_src: "mb-1"`, and the Track item carries `basis: "mb-1"` plus the shown letter.
- **Sports slip copies** (web/sports/slips.js copiedItem): the same.
- **The slip row** labels the chance "Book price".
- **Hub** (workspace_sports): on an mb-1 row the index entry carries the shown book price, `basis` and the model's own chances (fpo / fpu). Its read_rev names the basis. check_leg compares the shown chance with it, and live_item sends it with the basis. A forecast-less mb-1 row is trackable. The receipt freezes displayed_p (book price), forecast_p (the model's chance) and basis.
- **Hub Auto-build** (slip_quality.exclusion): a 0U mb-1 row is excluded ("stake"), as in the sports member pool.
- **Sheets:** they drop a snapshot mb-1 letter when the kill switch is on or the switch is off, then re-grade under today's rule.
- **picks.check:**
  - It verifies `shown` against the basis the board serves NOW (grade marks + containment), and records `displayed_source: "mb-1"` and the mark itself (`basis`: rule, ln, pl, pp, gr).
  - It refuses with an explicit refresh when the basis changed since the page was served: basis mb-1 with no current mark (switch off / kill switch / no mark), a basis-less model chance on a row now market-graded, or a different price.
  - A page newer than this process's marks cache: the check reads the marks' stat generation when it starts; on a refusal it re-stats grade_marks.json only if no stat began since (a parse only when the mtime changed, single flight), then judges again. Any build the page reflects was written before the check started, so a current page is never refused. Switch OFF: no re-check at all (main's behaviour).
  - Re-stat cost (Codex decision 2026-12-02, accepted tradeoff): coalescing covers OVERLAPPING callers only. A fully overlapping wave of 700 stale refusals costs exactly 1 stat (deterministic test; 1cc11205 gave 284). Stale refusals that arrive one after another each re-stat once (50 sequential -> 50 stats, 0 reads), so staggered traffic can cost up to one timestamp check per stale request; the overlapping-wave result does NOT bound all traffic. No minimum gap is added, because a gap would refuse a valid page from a build published inside it. The file is read and parsed only when its mtime changed. Measured alone (16 CPUs, 800-row marks file): os.stat 8.7 us; revalidate on an unchanged build (lock + stat, no read) 23.6 us, about 16.5 ms for 700 staggered stale refusals; a full reload after a new build 837 us. Existing authentication and rate limits on Track still apply. This does not lift any activation gate.
- **Known refusal windows (switch ON, measured; the accepted "board updating - refresh" rejection):**
  - Write order: snapshots.build writes each player file BEFORE grade_marks.json. A card read from a new player file whose book price moved is refused until grade_marks.json lands (synthetic 0.5-0.96 s; production upper bound 10-63 s from saved build manifests, players stage on 111-595-player builds), then for at most about 1 s more.
  - Hub index lag: the hub index (BOARD_TTL 20 s) can trail a build. check_leg answers an mb-1 display_mismatch with an explicit "Grader is updating this line - try again in a few seconds" retry, with no swap, because the swap would return the same old price. live_check holds that refusal for 1 s, not CHECK_TTL (mb-1 rows only; a model row keeps main's CHECK_TTL). The reverse direction is not given the retry: a hub-index MODEL row (no basis) whose line became market-graded since the index was built is refused "now grades this line by the book price" and gets main's display_mismatch swap + CHECK_TTL; the swap returns the same model row until the index refreshes (bounded by BOARD_TTL).
  - Kill switch flipped after a build: the served file still carries the mb-1 letter until the next build (600-900 s), so Track refuses with a refresh for that span. This is intentional: tracking never records a basis the server no longer serves. On the hub this span shows the retry wording ("try again in a few seconds") for the whole 10-15 minutes, since check_leg keys the retry only on display_mismatch + basis; the wording understates the wait (follow-up, switch-on only).
  - One marks read per check: the letter is judged on the same mark the price was judged on (a book-price row takes the letter from that mark; a model row never re-reads the market mark), so a build landing mid-check cannot drop or swap the shown letter. The slip pool still reads the marks once per field per leg (display only; Track re-verifies).
  - An mb-1 record never carries the forecast's cal-mi-1 `calibration` block (that block describes a chance the page showed; on an mb-1 row the page showed the book price). The forecast id/model version stay as the model reference.
  - Untested by design note: the hub read_rev 'mb-1' suffix only matters when a model read and a book-price read have equal chances; no test pins it (review nit).
  - My Picks labels a forecast-less mb-1 pick "Graded by the book price (0U)", and the admin aggregate files mb-1 picks under state `book_price`.
- **Switch-on requirement (B2), not built:** consistent snapshot publication. One generation/manifest published atomically, or generation ids that the tracking check verifies, with bounded retention for in-flight readers and no per-request disk scan. Writing the marks first is NOT atomic; it only reverses the window for old player files.

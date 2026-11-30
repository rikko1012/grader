# Player data coverage (six sports)

Written 2026-11-30 for the ad-readiness upgrade (owner brief, section 3). Branch `claude/ar-cards`, base `origin/main` 6a01845d.
Each row follows the chain **source -> normalization -> stored history -> forecast -> board -> card -> tracking -> settlement** and
gives a `file:line` anchor on this branch for what it states.

**Evidence tags.** `code`: read in the code on this branch. `live`: seen in a bounded production read on 2026-11-30 (listed at the
end; saved copies in `cs2_scout_ops/logs/ar_1130/cards/`). A row says only what its anchor shows.

**States.** SP supported and populated · ST supported but stale · CNE collected but not exposed on the card · UA unavailable from the
source · US unsupported (no forecast, tracking or settlement path).

None of this branch changes a grade, chance, side, letter, stake, settlement, record, forecast id or model tag. Card changes are
display only, plus one member-JSON trim (soccer / tennis `forecast`, below).

## What this branch changed on the card

| Change | Where | Test |
|---|---|---|
| "Games on file" (the length of the card's list) renamed "Recent games / series / matches shown" in the list's own unit | `web/v3/player.js` `genericGrid`, `unitOf` | `tests/test_card_sample_counts_browser.py`, `tests/test_card_summary_six_sports_browser.py`, `tests/test_ui_v3_player_browser.py:569` |
| Window labels carry their real count when short ("Average L20 · 16 games"; was a bare L20 over 16, `row(..., 1)`) | `web/v3/player.js` `genericGrid`, `winLabel` | `tests/test_card_sample_counts_browser.py` |
| Hit counts read out of decided results, pushes noted, short windows named, on the v3 strip (`hitsHtml`, `sparkHtml`) and the hub tiles (L5/L10/L20, H2H, season, Why facts, the key-stat tiles, the evidence guide) | `web/v3/player.js`, `web/upgrade-hub.js` `decidedOf` / `hitFrac` / `pushNote` | `tests/test_card_sample_counts_browser.py` |
| Sample summary under the pick: recent results shown, matching results of this stat and period since a date (`history.matching`), model sample (only when the forecast block belongs to this record), latest result date, forecast age; "How these counts work" one tap away (scope, exclusions per sport, pushes, today's line vs closing lines, a hit rate is not a chance, forecast inputs used vs context) | `web/v3/player.js` `summaryHtml`; server `card_sample.py`, called at `workspace_api.py:1148`, `workspace_lol.py:620`, `workspace_sports.py:1168`, `workspace_expansion.py:336` | `tests/test_card_sample.py`, `tests/test_card_summary_six_sports_browser.py` |
| Soccer full-match legend names the history scope ("Regulation time"), not the line's period | `web/v3/player.js` `genericGrid` | `tests/test_card_summary_six_sports_browser.py` (How text) |
| Tennis results table names each past match's surface and best-of (the research rows already carry them) | `web/upgrade-hub.js` `matchNote` | `tests/test_card_summary_six_sports_browser.py::test_tennis_results_name_surface_and_format_and_soccer_names_an_unlisted_stat` |
| A soccer result zero-filled from an omitted FotMob stat (`zero_filled`, only with `SOCCER_FM_ZERO_FILL=1`) reads "0 not listed by the source" in the results table, never a bare 0 | `web/upgrade-hub.js` overview table | same test |
| Soccer / tennis member line doc carries only `MEMBER_FORECAST` (id, made_at, model_version, sample, side, line, p_side, projection, range80, grade); admin text (grade_reason, stake_reason, grade_policy, letter_basis), identity and distribution stay in the store | `workspace_expansion.py:290-294` | `tests/test_card_member_forecast.py` |

## Shared history rules (as they hold today)

| Rule | Where it holds | Evidence |
|---|---|---|
| Completed comparable results only, newest first, at most 20 on the card | every producer | `workspace_api.py:1154` (CS2 HLTV list `[:20]`), `workspace_lol.py:618` (`values[:20]`), `workspace_sports.py:1163` (`series[:20]`), `sports/expansion_research.py:392` (tennis deep cut; soccer `_history` limit 20, `sports/expansion_history.py:1453`) |
| A DNP is left out, never a 0 | NBA/NFL, soccer | `workspace_sports.py:1074-1081` (`played` only), `sports/board_view.py:215-219`, `sports/expansion_history.py:1468-1471` (final + played + sources agree) |
| An incomplete series, remake or forfeit is left out | LoL | `workspace_lol.py:110-136` |
| A void settles as void, never as a 0 | LoL, NBA/NFL, soccer/tennis | `workspace_lol.py:472`, `workspace_expansion.py:491-498` |
| Retired, walkover, abandoned and defaulted matches never enter the store | tennis | `sports/expansion_tennis.py:60` |
| A push is its own state | every card view on this branch | see the table above; classic board `web/upgrade.js:1225-1230` (unchanged) |
| A missing value is never a 0 | card lists | `web/v3/player.js` `series()` keeps numeric values only; `card_sample.matching` the same |
| Today's line vs historical closing lines | hub Overview note; closing lines are a separate block behind `SCOUT_CLOSING_LINES` | `web/upgrade-hub.js` history panel note; summary "How these counts work" |
| A hit rate is never shown as a probability | card | counts only (`7/9`); the "How" text says so |

Known gaps kept by the brief's defaults (owner calls):
- **CS2.** A partial map, and a "0 headshots with 12+ kills" row, count as real values in the card list and the matching count
  (`workspace_api.py:1003-1010`; Maps 1-3 via `records._hltv_rows`). The two-map block applies both rules
  (`two_map_history.py:74-76`). Default: no change to CS2 history numbers.
- **NBA/NFL.** The card list cuts the newest 30 entries (`RESEARCH_MAX_GAMES`, `workspace_sports.py:81`) before it drops DNPs,
  while the board window takes the newest 20 played games (`sports/board_view.py:215-226`). A player with many DNPs can show a
  shorter card list than the board's L20 n. Default: windows unchanged. The summary now prints the matching count
  (every played game with this stat in the cached player file, up to 82 entries, `workspace_sports.py:1057`) separately.
- **NBA/NFL preseason / playoffs.** `season_type` is kept in the player file (`workspace_sports.py:1056`) and not filtered by the
  card or the board window. The one live NBA read held regular-season games only.
- **Soccer substitutes.** A substitute who came on counts as a played game; only an explicit unused-substitute record is a DNP
  (`sports/expansion_soccer.py:109-127`). Default: substitutes keep counting.

## CS2

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Kills | Maps 1-2, Map 1 | HLTV `hltv.recent_series` -> 12-month cached year (`workspace_api.py:980-1031`, `HISTORY_TTL`) | perf-cm2 (frozen) | L10 from the grader; L5/L20 hits pass | v3: HLTV list, 20 or fewer (`workspace_api.py:1154`, `web/v3/player.js` `hltvOnly`) | picklog -> `hltv.settle_totals` (frozen; waits on partial maps, `hltv.py:1539`) | SP (code) |
| Kills | Maps 1-3 | `records._hltv_rows` (`workspace_api.py:995-998`) | perf-cm2 | same | same | same | SP (code) |
| Headshots | Maps 1-2 / Map 1 / Maps 1-3 | same as kills | hs-cm2 / awp-hs-1 | same | same | same | SP (code; missing-HS-row rule absent, see gaps) |
| Model sample (maps, last, window_days) | all | cm2 inputs | `grade_inputs.sample` (`card_grade_inputs.py:570-586`) | none | was not on the v3 card; now in the summary when the block belongs to the record | none | SP (live: n 246 maps vs 20 series shown, `prod_cs2_line.json`) |
| Role | none | record `player.role` | none | row | under the name ("Role, Team", `web/v3/player.js` `paint`) | none | SP (live: `Support`) |
| Two-selected-map BO3 history | Maps 1-2 | HLTV `two_map_history` | none | none | `.v3p-tmh` (round 5 owns it) | none | SP (code) |

## LoL

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Kills, assists, deaths | Map 1 / Maps 1-2 / Maps 1-3 | `lol.db` `read_series` (90 game rows, complete series only; `workspace_lol.py:31`, `:110-136`) -> `series_values` one value per series (`:138-162`) | lpf-1 (kills, assists), lol-1 (deaths) | L5/L10/L20 over series | list of series values, 20 or fewer (`:618`); unit now "series" | `lol_settlements`: hit / miss / push / void (`:466-477`) | SP (code) |
| Model sample (games, first, last) | all | worker inputs `history_games` | `grade_inputs.sample` (`card_grade_inputs.py:702-707`) | none | now in the summary when the block belongs to the record | none | SP (code) |
| Role, series format | none | record `player.role`, `event.best_of` | context | row | under the name; match strip "Best of N" (`web/v3/player.js` `matchHtml`) | none | SP (code) |

The 90-row read is cut before incomplete series are removed (`workspace_lol.py:117-118`); a boundary series can drop out, which
leaves the matching count one short at its oldest date. Rare while 24 series stay under 90 rows.

## NBA

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Points, rebounds, assists, threes, combos | full game | sports service player file (`sports/snapshots.py:61` MAX_GAMES 60) -> `trim` (82 entries, `workspace_sports.py:1049-1057`) | sm-1 (`prior_n` = model sample) | lines / lines20 over the newest played games | `series_of` (`workspace_sports.py:1074-1081`), 20 or fewer | sports slips settle win / loss / push / void (`workspace_sports.py:915-944`) | SP (live: L20 n<20 on 285 of 2628 records; sample 16 = list 16 on one assists line) |
| Any stat | 1H / 2H / 1Q | `period_values` | none (full game only) | tallies from `period_values` (`sports/board_view.py:283-292`) | CNE: no game rows (`trim` drops `period_values`); the full-game log shows as labelled context | matched by scope | CNE (card) / US (forecast); no period lines on the live board at read time |
| Minutes | all | `parts.min` (`OPP_PARTS`, `workspace_sports.py:1022`) | context | none | Stats tab "Minutes and role" panel (`workspace_sports.py:1244-1262`, `web/upgrade-cards.js:217-273`) | none | SP (live: minutes 36.0 / 41.0 in `sports_card.games`) |
| Starts, usage, rest, pace | all | sm-1 inputs | live / context factors | none | "Behind the grade" (one tap); summary "How" counts inputs used vs context | none | SP (code) |
| Board-view `played`, `from10`, `to10`, `sd10` | all | `sports/board_view.py:253` | none | not on the record | CNE: `record_of` reads lines only (`workspace_sports.py:578-580`); the summary's latest-result date comes from the card list | none | CNE (code) |

## NFL

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Passing / rushing / receiving yards, attempts, receptions, combos | full game | same chain as NBA | sm-1 | same | same | same | SP (code) |
| Targets, carries, pass attempts | all | `parts.targets / rush_att / pass_att` | context | none | Stats tab usage panel (`workspace_sports.py:1239-1241`, `web/upgrade-cards.js:217-273`) | none | SP (code) |
| Snaps, routes | all | not in the card's player file (`OPP_PARTS`) | sn-1 shadow only | none | none | none | UA for the card (code) |
| Any stat | periods | as NBA | none | tallies | CNE | as NBA | CNE / US (code) |

## Soccer

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Shots, shots on target, passes, tackles, saves, crosses, clearances, dribbles, shots assisted, others on the board | full match (history: regulation) | ESPN / FotMob / football-data -> `expansion_history._history` (final, played, sources agree; `sports/expansion_history.py:1453-1475`) -> research list of 20 (`sports/expansion_research.py:343`) | expansion forecast (`sample`) | L5/L10/L20 | research list, legend "Regulation time" | grader-review settle: void only when every source says the player did not play, else pending (`workspace_expansion.py:477-498`) | SP (live: forecast sample = L20 n on 105/105 records; one line read: sample 7, 7 rows) |
| Goalie fantasy, first-half goals, set-2 style components | full match / 1H | component models | stats | listed | list | not tracked (`UNSETTLED_COMPONENTS`, `workspace_expansion.py:56`) | US (tracking) |
| Starts, minutes per game | all | `minutes` stat in the store; unused-sub DNP record | used only by `SOCCER_FM_ZERO_FILL` | none | CNE: not in the research rows; adding them changes the research build that feeds forecasts (owner call) | none | CNE (code) |
| FotMob-omitted crosses / dribbles | all | zero-filled only with `SOCCER_FM_ZERO_FILL=1` (default off; `sports/expansion_history.py:1413-1449`) | reads the 0 when on | counts the 0 when on | results table: "0 not listed by the source" | settles only with `SOCCER_FM_ZERO_SETTLE` | SP, flag off (live: 0 `zero_filled` rows in the line read) |
| Competition, role, opponent | none | record `event.competition`, `player.role`; opponent by exact event-label name | context | row | meta row, name line, match strip (`web/v3/player.js` `compText`, `oppOf`) | none | SP (code) |

## Tennis

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State |
|---|---|---|---|---|---|---|---|
| Aces, double faults, games won, total games, others on the board | full match | stored finals only -> research list of 20; with `TENNIS_HISTORY_DEPTH=1` up to 20 more same-format matches feed the forecast (`sports/expansion_research.py:392-422`) | expansion forecast (`sample` can exceed 20) | `[:20]` | list of 20 (unit "matches"); the summary prints the larger model sample when the forecast belongs to the record | settle (no review = pending) | SP (code) |
| Set 1 lines | set 1 | same, `set1` scope | stats | listed | list | settled | SP (code) |
| Set 2 total games | set 2 | same | stats | listed | list | only with `TENNIS_SET2_SETTLE=1` (`workspace_expansion.py:54-63`) | US by default (code) |
| Surface, format | per match | research rows `surface`, `best_of` (`sports/expansion_research.py:381-387`) | `context_used` | none | results table names both per match (this branch); the match's own surface / format in Stats context | none | SP (code) |
| Serve / return stats beyond aces and double faults | none | not collected | none | none | none | none | UA (code) |

## Production reads (bounded cached routes, no retry, token never printed)

All three allowed reads were made by the first run of this builder (2026-11-30, `cs2_scout_ops/logs/ar_1130/cards/prod_reads.txt`):
1. `/api/upgrade/line?sport=soccer` (PrizePicks passes 11.5): `forecast.sample` 7 = 7 rows; the member `forecast` carried
   grade_reason / grade_policy / stake_reason / identity / distribution (now trimmed); no `zero_filled` rows.
2. `/api/upgrade/board` (CS2), to pick a current id.
3. `/api/upgrade/line` (CS2 underdog kills Maps 1-2): `grade_inputs.sample` = 246 maps with last 2026-11-29 and window 420 days,
   the same-record rule passes; `history.series` 20 -> finding D seen live; role `Support`.
The scout's earlier reads (NBA board, NBA line, soccer board) were reused, not repeated. LoL, NFL and tennis rows are code only.

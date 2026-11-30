# Player data coverage (six sports)

Written 2026-11-30 for the ad-readiness upgrade (owner brief, section 3). Branch `claude/ar-cards`, base `origin/main` 6a01845d.
Every row is traced through the chain **source -> normalization -> stored history -> forecast -> board -> card -> tracking ->
settlement**, with a `file:line` anchor for each claim. Anchors point at this branch.

**Evidence tags.** `code` means the claim was read in the code only. `live` means a production read on 2026-11-30 confirmed the
field. The three bounded reads are listed at the end. Nothing here claims more than the anchor shows.

**States.**
- **SP**: supported and populated.
- **ST**: supported but stale.
- **CNE**: collected but not exposed on the card.
- **UA**: unavailable from the source.
- **US**: unsupported (no forecast, tracking or settlement path).

None of this changes a grade, chance, side, letter, stake, settlement, record, forecast id or model tag. The card changes on this
branch are display only.

## Shared history rules (what every card list follows today)

| Rule | Where it holds | Evidence |
|---|---|---|
| Completed comparable appearances only, newest first, 20 at most on the card | every producer | `workspace_api.py:1159` (CS2 `full["ser"][:20]`), `workspace_lol.py:625` (`values[:20]`), `workspace_sports.py:1161` (`series[:20]`), `sports/expansion_research.py:394` (`enriched[:20]`) |
| A DNP is left out, never a 0 | NBA/NFL, soccer | `workspace_sports.py:1079` (`played` only), `sports/board_view.py:218`, `sports/expansion_history.py:1468-1471` (final + played + sources agree) |
| A void is left out | LoL, NBA/NFL, soccer/tennis | `workspace_lol.py:121` (incomplete, forfeit, remake out), `workspace_lol.py:472` (void / dnp / link_mismatch settle void), `workspace_expansion.py:487` |
| A retirement, walkover, abandonment or default is left out | tennis | `sports/expansion_tennis.py:60` (these matches never enter the store) |
| A push is its own state: hit counts read out of decided results, pushes noted | v3 strip, hub tiles, board (classic) | `web/v3/player.js` `hitsHtml` / `sparkHtml`, `web/upgrade-hub.js` `hitFrac` (this branch), `web/upgrade.js:1225` `hitCell` (unchanged) |
| A missing value is never a 0 | every card list | `web/v3/player.js:322` `series()` keeps numeric values only; `card_sample.py` `matching()` the same |
| Today's line vs historical closing lines | hub Overview | `web/upgrade-hub.js` Overview note ("History uses today's selected line, not the closing lines"); `history.closing` is a separate block behind `SCOUT_CLOSING_LINES` |
| A hit rate is never shown as a probability on the card | v3 strip, hub tiles | counts only (`7/9`); the v3 summary's "How these counts work" says so |

Known gaps in these rules. The builder kept them as they are, by the brief's defaults; owner calls are listed in each sport.
- **CS2.** A partial map and a "0 headshots with 12+ kills" row count as real values in the card list (`workspace_api.py:1003-1010`
  Maps 1-2 / Map 1, `records.py:56-66` Maps 1-3). The tm-1 two-map block applies both rules (`two_map_history.py:74-76`).
  Default: no change to CS2 history numbers, so this stays an owner call.
- **Soccer.** A used substitute counts as a played game (`sports/expansion_soccer.py:115-116`). Default: substitutes keep counting.
- **NBA/NFL.** The card list cuts the newest 30 entries before it drops DNPs (`workspace_sports.py:1077`), while the board window takes
  the newest 20 played games (`sports/board_view.py:214-224`). A player with many DNPs can show a shorter card list than the board's
  L20 count. Default: windows unchanged. The summary row now prints both counts: recent games shown, and matching games since a date.

## Card sample fields (this branch)

| Field | Meaning | Source | Evidence |
|---|---|---|---|
| Recent games / series / matches shown | length of the card's list (newest first) | `history.series` | `web/v3/player.js` `genericGrid`, `summaryHtml` |
| Matching games | completed results of this exact stat and period in the card's own read, counted from that read's oldest date | `history.matching = {n, since}` | `card_sample.py`; `workspace_api.py:1149` (CS2 cached HLTV year), `workspace_lol.py:626` (player's series read), `workspace_sports.py:1162` (cached player file, played games), `workspace_expansion.py:325` (research list) |
| Model sample | the forecast's own count, only when that block belongs to this record (same side, chance, projection, line) | `grade_inputs.sample` (CS2 maps, LoL games, NBA/NFL `prior_n`); soccer/tennis `forecast.sample` | `card_grade_inputs.py:570-586`, `:702-707`, `:748-764`; `workspace_expansion.py:318` |
| Latest result | date of the newest result in the list | `history.series[0].date` | `web/v3/player.js` `sampleInfo` |
| Forecast inputs | factors with weight in the live model vs factors shown for context | `grade_inputs.factors[].live` | `card_grade_inputs.py:16-17` |
| Forecast saved | age of the saved forecast | `forecast.logged_at` / `forecast.made_at` | `workspace_api.py:1140`, `workspace_sports.py:1157`, `workspace_lol.py:619` |

A model sample is never borrowed from another record. A matching count is never stated without its start date.

## CS2

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Kills | Maps 1-2 | HLTV Postgres `hltv.recent_series` -> 12-month cached year (`_history`, `HISTORY_TTL`) | perf-cm2 (frozen) | L10 from the grader (`l10_n`); L5/L20 from the hits pass | v3: HLTV series, 20 or fewer, HLTV only (`player.js` `hltvOnly`) | `picklog` -> `hltv.settle_totals` (frozen, `hltv.py:1518`) | SP | `workspace_api.py:980-1031`, `hltv.py:1490` (code) |
| Kills | Map 1 | same, map 1 of series with maps 1-2 rows | perf-cm2 | same | same | same | SP | `workspace_api.py:1004-1008` (code) |
| Kills | Maps 1-3 | `records._hltv_rows` (maps 1-3 all played) | perf-cm2 | same | same | same | SP (partial-map rule absent, see gaps) | `records.py:19-66` (code) |
| Headshots | Maps 1-2 / Map 1 / Maps 1-3 | same as kills; `STAT_COL["hs"]` | hs-cm2 / awp-hs-1 | same | same | same | SP (missing-HS-row rule absent) | `workspace_api.py:49` (code) |
| Model sample (maps) | all | cm2 inputs / perf player_maps | in `grade_inputs.sample` | none | **was CNE on v3, now shown** in the summary row | none | SP | `card_grade_inputs.py:570-586` (code) |
| Two-selected-map BO3 history | Maps 1-2 | HLTV `two_map_history` | none (display only) | none | v3 `.v3p-tmh` (round 5 owns it) | none | SP | `two_map_history.py` (code) |
| Roles | none | `roles.py` (frozen) -> record `player.role` | context | row | name line `Role, Team` | none | SP | `web/v3/player.js` `paint` (code) |

## LoL

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Kills, assists | Map 1 / Maps 1-2 / Maps 1-3 | `lol.db` `c_player_games` -> `read_series` (complete series only, 90 rows, 24 series) | lpf-1 | L5/L10/L20 over series | series values, 20 or fewer, unit **series** | `lol_settlements`: push / void / dnp / hit / miss | SP | `workspace_lol.py:110-136`, `:138-162`, `:466-477` (code) |
| Deaths | same | same | lol-1 | same | same | same | SP | `lol/center/forecast.py:43` (code) |
| Fantasy points | same | `_value` (3K + 2A - D + 0.02CS) | none on the record board | listed | values when every part exists | none | US for grading | `workspace_lol.py:100-106`, `lol/center/markets.py:39` (code) |
| Model sample (games) | all | `history_games` from the worker's inputs | in `grade_inputs.sample` | none | **was CNE on v3, now shown** | none | SP | `card_grade_inputs.py:702-707` (code) |
| Role, series format | none | member row `role`, `best_of` | context | row | name line (role), match strip (`Best of N`) | none | SP | `workspace_lol.py:582-585` (code) |

The 90-row LoL read is cut before incomplete series are removed (`workspace_lol.py:117`). A boundary series can therefore be
dropped, which leaves the matching count one short at its oldest date. While 24 series stay under 90 rows, this is rare.

## NBA

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Points, rebounds, assists, threes | full game | ESPN / stat store -> `snapshots.player_games` -> player file (60 entries, `snapshots.py:61`) | sm-1 (`prior_n` sample) | `lines` / `lines20` over the newest played games | `series_of`: newest 30 entries, played, 20 or fewer | sports slips settle win / loss / push / void | SP | `sports/capabilities.py:23-26`, `workspace_sports.py:1074-1081`, `:915-944`; live: assists line, sample 16 = series 16 (live) |
| Combos (PRA, P+R, P+A, R+A, stocks) | full game | same | research only unless `NBA_STATS8=1` | listed | list when the file has the stat | none while research only | SP for research, US for grading | `sports/capabilities.py:27`, `:38-48` (code) |
| Any stat | 1H / 2H / 1Q | `period_values` | none (only full game is primary) | tallies from `period_values` | **CNE**: no game rows (`trim` drops `period_values`); the full-game log shows as context | matched by scope | CNE (card) / US (forecast) | `workspace_sports.py:1049-1056`, `:1150`, `sports/board_view.py:283-292`, `sports/snapshots.py:903` (code) |
| Minutes per game | all | `parts.min` in the player file | `ew_min`, `min_l5/l10` in `grade_inputs` | none | **was CNE on the first screen, now shown** in "Last 5" (`sports_card.games[].p`) | none | SP | `workspace_sports.py:1236-1239`, `:1244-1254`; live: `p` = 36.0 / 41.0 min (live) |
| Starts, usage | all | sm-1 inputs `starter_lag`, `nba.starter_prev`, `usg_l10` | live / context factors | none | "Behind the grade" (one tap); counted in "Forecast inputs" | none | SP | live `grade_inputs.factors` ids (live) |
| Injuries, rest, pace, opponent | all | `player.injury`, `context` rows, matchup engine | `rest_days`, `nba.team_pace` live; engine weight 0 | none | Stats tab, Why facts | none | SP | `workspace_sports.py:1101-1138` (code) |
| Board-view `played`, `from10`, `to10`, `sd10` | all | `sports/board_view.py:253` | none | not on the record | **CNE** (not read by `record_of`) | none | CNE | `workspace_sports.py:578-580` (code) |
| Preseason / playoff games | all | `season_type` kept in the file | none | not filtered | not filtered | none | unknown on data; the one live read held regular season only | `workspace_sports.py:1058` (code) |

## NFL

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Pass yds, rush yds, rec yds, rush att, receptions | full game | same chain as NBA | sm-1 | same | same | same | SP | `sports/capabilities.py:25` (code) |
| Combos (rush + rec yds, pass + rush yds) | full game | same | research only | listed | list | none | SP research / US grading | `sports/capabilities.py:27` (code) |
| Targets / carries / pass attempts per game | all | `parts.targets / rush_att / pass_att` | context | none | **was CNE on the first screen, now shown** in "Last 5" | none | SP | `workspace_sports.py:1240-1241` (code) |
| Snaps, routes | all | not in the player file (`OPP_PARTS` = min, targets, rush_att, pass_att) | sn-1 shadow only | none | none | none | UA in the card's file | `workspace_sports.py:1022` (code) |
| Weather | all | wx-3 tested, 0/13 passed | none | none | none | none | US | memory `nfl-weather-wx3` (code) |
| Any stat | periods | as NBA | none | tallies | CNE | as NBA | CNE / US | as NBA (code) |

## Soccer

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Shots, shots on target, passes, tackles, saves, crosses, clearances, fouls, dribbles, shots assisted, goals, assists | full match (history: regulation) | ESPN / FotMob / football-data -> `expansion_history._history` (final, played, sources agree), 20 or fewer | expansion stats fit (`sample`) | L5/L10/L20 `[:20]` | research list, regulation time (legend now says **Regulation time**) | grader-review settle: void only on a DNP fact, else pending | SP | `sports/expansion_offers.py:15-28`, `sports/expansion_history.py:1453-1475`, `workspace_expansion.py:464-490`; live: sample = L20 n on 105/105 records (live, scout read) |
| Goal + assist, cards, outfield fantasy | full match | component models | stats | listed | list | settled | SP | `sports/expansion_stats.py:670` (code) |
| Goalie fantasy, first-half goals | full match / 1H | component models | stats | listed | first-half goals list empty | none (`UNSETTLED_COMPONENTS`) | US (tracking) | `workspace_expansion.py:55` (code) |
| Any stat | 1H / 2H | no stored half box scores | none | listed | none | none (`UNSETTLED_SOCCER_SCOPES`) | UA | `workspace_expansion.py:64` (code) |
| Starts, minutes per game | all | `minutes` stat in the store; start flag only as the DNP appearance row | used only with `SOCCER_FM_ZERO_FILL` | none | **CNE**: not in the research game rows; adding it changes the research build that feeds forecasts (owner call) | none | CNE | `sports/expansion_history.py:1440-1446`, `sports/expansion_soccer.py:109-125` (code) |
| FotMob-omitted crosses / dribbles | all | zero-filled only with `SOCCER_FM_ZERO_FILL=1` (default off) | uses the 0 | counts the 0 | **this branch: shown as "not listed", never a real 0** | settle only with `SOCCER_FM_ZERO_SETTLE` | SP (flag off) | `sports/expansion_history.py:1413-1449`, `workspace_expansion.py` `line_doc` (code) |
| Competition, role, opponent | none | record `event.competition_label`, `player.role`; opponent by exact event-label name | context | row | meta row, name line, match strip | none | SP | `web/v3/player.js` `compText`, `oppOf` (code) |

## Tennis

| Market | Period | Source -> history | Forecast | Board | Card | Tracking / settlement | State | Evidence (tag) |
|---|---|---|---|---|---|---|---|---|
| Aces, double faults, games won, total games, sets, tie breaks, break points | full match | stored finals only -> research list of 20; with `TENNIS_HISTORY_DEPTH=1` up to 20 more same-format matches feed the forecast | expansion stats (`sample` can exceed 20) | `[:20]` | list of 20 (unit **matches**); the model sample prints the larger count | settle (no review = pending) | SP | `sports/expansion_offers.py:23-29`, `sports/expansion_research.py:392-422`, `sports/expansion_history.py:827-828` (code) |
| Total games / games won | set 1 | same, `set1` scope | stats | listed | list | settled | SP | `sports/expansion_offers.py:38` (code) |
| 2nd set total games | set 2 | same | stats | listed | list | only with `TENNIS_SET2_SETTLE=1` | US by default | `workspace_expansion.py:53-62` (code) |
| Fantasy score | full match | component model | stats | listed | list | none | US (tracking) | `workspace_expansion.py:55` (code) |
| Surface, format per match | all | research games `surface`, `best_of` | `context_used` | none | **was CNE, now shown** in "Last 5" | none | SP | `sports/expansion_research.py:381-384`, `workspace_expansion.py:299-302` (code) |
| Retired / walkover / abandoned / defaulted | none | never stored | none | none | never counted | none | SP (rule) | `sports/expansion_tennis.py:60` (code) |
| Serve / return stats beyond aces and double faults | none | not in the store's stat list | none | none | none | none | UA | `sports/expansion_offers.py:59` (code) |

## Production reads (bounded, cached routes; no retry)

The scout's reads earlier on 2026-11-30 (NBA board, NBA line, soccer board) were reused, not repeated. This builder made these
reads:
1. **Soccer line.** `/api/upgrade/line?sport=soccer` with a current saved-board id. It confirmed `forecast.sample`, the
   `forecast` keys before the allow-list, the history row keys and `zero_filled` presence. Results are in
   `cs2_scout_ops/logs/ar_1130/cards/prod_reads.txt`.
2. **CS2 board.** `/api/upgrade/board`, used to pick a current id.
3. **CS2 line.** `/api/upgrade/line`. It confirmed `grade_inputs.sample` (maps) and `history.series` / `hltv_series`.

LoL and tennis rows are code only (`code`).

# to-1 teammate-out containment check (NFL) - frozen 2026-12-13 BEFORE any row was split or scored

Owner 2026-12-13: a member reversed 4 NFL Unders (Drake London rec_yds 56.5, Kyle Monangai rush_att 18, Jonathan Taylor
rush_att 18.5, Chuba Hubbard rush_att 20) because teammates were out; all 4 went Over. sm-1 NFL has no same-game
teammate-absence input (forward.injury_absences returns {} for nfl; nfl_frame has no absence column).

## 1. Population (one row per prop)
- Source A: `data/snap_1128/nfl/last_prematch.jsonl.gz` (seen sm-1 forecasts, last pre-start revision per line,
  PrizePicks / Underdog, outcomes = service settlement or ESPN re-parse at the forecast's own line). Games 2026-10-25 ..
  2026-12-04.
- Source B: `marks/cmp_w1314.jsonl` (gradecore-comparison feed, NFL weeks 13-14 pre-kickoff windows): last row before
  the game start per (book, event, player, stat, line); raw sm-1 P(Over) / P(Under); outcome re-scored from the ESPN box
  (player absent from every box group -> unresolved, dropped). Rows of events already in A are dropped (A wins).
- One row per (event, player, stat): a PrizePicks line before an Underdog line; within a platform the line whose
  lean-side chance is closest to 0.5 (result-blind); ties -> lower line.
- Lean side = side with the larger raw chance. Pushes / unresolved / pending dropped (pushes counted apart).
- Graded = lean-side chance >= 0.5345 (A12's graded cut). Reported for all leans and for graded.

## 2. Teammate-out flag (frozen; the same rule as the hold, with the box score standing in for the report)
Group of the prop's stat: rush_att / rush_yds -> RUSH; rec / rec_yds -> REC; pass_yds -> QB.
A teammate M (same team in this game, M != the player) counts as a meaningful member of the group when, over M's last
<= 4 PLAYED games of the same team that started within the 35 days before this game (at least 1 such game):
- RUSH: mean carries >= 8.0 and mean pass attempts < 5 (QBs excluded from the rush group)
- REC:  mean targets >= 5.0
- QB:   mean pass attempts >= 20.0
History: M is OUT when he is not in any box-score group of this game (did not play). Box scores: ESPN summaries,
2026 regular season weeks 1-14.
Flag = at least one meaningful group teammate is out.

## 3. Report (no pass / fail - this is a containment measurement)
Per group (flag on / off), all leans and graded: n props, games, W-L, hit rate on the lean side with a game-clustered
95% bootstrap CI (2,000 resamples of games, seed 1213), Over / Under mix of the lean side, share of the lean side that is
Under, difference flag-on minus flag-off with its game-clustered CI. Pooled and per stat.
Hypothesis (one-sided): flag-on Unders hit less often than flag-off Unders; flag-on leans are more Under-heavy.

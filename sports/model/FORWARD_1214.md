# nmr-1 (NBA) and rvs-2 (NFL): prospective shadow candidates, protocol opportunity-1214-v1

Shadow only. Nothing here changes a forecast, chance, grade, stake, board or member page. sm-1 is byte-identical with
either recorder off, on, or failing (`sports/tests/test_fwd1214.py`).

| | nmr-1 | rvs-2 | rvs-1 (unchanged) |
|---|---|---|---|
| module | `sports/model/nmr1.py` | `sports/model/rvs2.py` | `sports/model/rvs1.py` |
| league / markets | NBA points, rebounds, assists, threes | NFL rush_att, rec, rec_yds, pass_yds | NFL rush_att |
| artifact | `artifacts/nmr1_nba.json` | `artifacts/rvs2_nfl.json` | `artifacts/rvs1_nfl.json` |
| fit cutoff | 2026-10-23T00:00:00Z (box scores only) | 2026-10-23T00:00:00Z (box scores only) | 2026-10-23T00:00:00Z |
| tables (shadow.db) | `nmr1_*` | `rvs2_*` | `rvs1_*` |
| off switch | `SPORTS_SHADOW_NMR1=0` | `SPORTS_SHADOW_RVS2=0` | `SPORTS_SHADOW_RVS1=0` |
| protocol | opportunity-1214-v1 (`cec2c266...b65b`, registered 2026-12-14T15:09:52Z) | same | rvs-1-rush-att-dec14-v1 |
| REGISTER | A17 | A18 | A16 |

`nmr-1` is not `nrm-1` (the NFL rush / rec role-trend shadow, A12): different module, tables and switch.
The shared recorder kit and the settlement step are `sports/model/fwdrec.py` (fr-1). Settlement off switch:
`SPORTS_FWD_SETTLE=0`.

## Coverage (exact)

| league | market | state | abstains when |
|---|---|---|---|
| NBA | points | covered | player_history_short (< 5 played games in 120 days), team_history_short (< 2 team games in 21 days), target_ruled_out |
| NBA | rebounds | covered | same |
| NBA | assists | covered | same |
| NBA | threes | covered | same |
| NBA | every other stat (pra, steals, ...) | not covered | sm-1 makes no forecast for them, so there is no baseline row to pair |
| NFL | rush_att | covered: backs (RB / FB) and confirmed-starter quarterbacks | not_a_rusher (WR / TE), qb_starter_unconfirmed, player_history_short, team_history_short, opponent_history_short, team_window_short, team_total_unreconciled, target_ruled_out |
| NFL | rec | covered: WR / TE / RB / FB | not_a_receiver (QB), player_history_short (< 2 appearances in the team's last 6 games), the team / opponent reasons above, target_ruled_out |
| NFL | rec_yds | covered: same players as rec | same as rec |
| NFL | pass_yds | covered: the confirmed starting quarterback only | not_a_quarterback, qb_starter_unconfirmed (he was not the team's primary passer last game and that passer is not definitely Out on a known report), the team / opponent reasons, target_ruled_out |
| NFL | rush_yds | nry-1, a separately versioned point extension of rvs-2 carries | carry holds, unverified role, fewer than 8 matched attempts from 2 games, insufficient position history |
| NFL | pass_att, pass_cmp, targets, combos | not covered | sm-1 makes no forecast for them (no baseline row) |

An emitted forecast can carry flags instead of abstaining: `availability_unknown` (no fresh report: the
no-absence-information path, never "healthy"), `lineup_missing` (NBA: no archived starter flag for this game),
`line_missing` (NFL: no game line stored before the forecast), `qb_change`, `teammate_id_unmapped`,
`target_not_in_recent_rotation`, `team_changed`, `minutes_capped`, `share_capped`, `nonstandard_offer`,
`one_sided_offer`.

## What the data does not support (stated limits)

* NFL: ds-1 has no per-player play type. Scrambles, kneel-downs and designed QB runs are all quarterback carries;
  rvs-2 keeps them out of the backs' volume by modelling NON-QB carries, and records the team's kneel-downs per game
  (box carries minus run plays), but cannot split a scramble from a designed QB run. `nfl_pgx.scrambles` exists only in
  the ds-2 extras and is not read.
* NFL: an Out receiver changes target shares only, not team pass attempts or a quarterback's yards per attempt.
* NBA: a player RETURNING from an absence is not modelled (his teammates' recent minutes still contain his absence).
* NBA: the pregame archive rarely has starter flags before the forecast; then the role is the recent starter rate
  (`lineup_missing`). The fit used the game's own starter flag as the stand-in for an archived lineup.
* Both fits use "a rotation player who did not play" as the Out teammate (box-score stand-in for a pregame ruling).
  Diagnostics in the artifacts are in-sample descriptions, not held-out scores. The NBA teammate effects are small
  in-sample (see the artifact diagnostics); nothing is claimed before settled forward rows.
* Kickoff: the stored ESPN records carry no actual kickoff / tip time. Settlement records a verified bracket (the newest
  sighting of the game still scheduled, the first sighting in progress or final) and never a kickoff inferred from the
  schedule; `actual_start.value` is null on every result.

The NFL rushing-yards experiment uses rvs-2's expected attempts, same-role recent yards per carry, league context and opponent yards allowed to that role. It uses neither the offered yardage line nor an invented yardage distribution. Disable with `SPORTS_SHADOW_NRY1=0`. The four-market rvs-2 artifact and its fit are unchanged.

## Rows

Contract fields as rvs-1 (`issued`, `start`, `known`, `baseline*`, `version`, `candidate_version`, `protocol`,
`registration`, `raw_*`, `missing`, `flags`), plus what the registration's "eligible" text lists: `quote` (line and
every side with availability / price / multiplier), `sides_offered`, `variant`, `promotional`, `revision` and
`offer_record_id` (source revision), `input_cutoff` (= `known`), `lock` (= the scheduled start), and the flags
`nonstandard_offer` / `one_sided_offer` / `non_production`, `environment` (`production` only on the deployed service,
where Render sets RENDER_SERVICE_ID) and `first_observation` (true for the first stored row of an offer in this cohort;
later rows are stored only when the content changed). No row is written with `issued` before the registration time
(counted `pre_registration`). One seal per market call (`<prefix>_seals`).

The baseline is the stored sm-1 MODEL mean and chance. `raw_pc1_over` (the model-only printed-chance calibration of that
same chance) and `cal_mi_on` are kept beside it for reading only; the as-shown chance is joined at settlement from
`shown.db` by the baseline forecast id. None of them is an input of a candidate.

## Kickoff / settlement (fr-1)

Last step of the forward job, after the forecasts are published; bounded (60 events, 1,500 rows, 20 s a run; one
indexed queue `fwd_pending`, no table scan). For queued rows whose scheduled start has passed it reads the stored ESPN
event revisions and final stat records and appends one `fwd_results` row: status played / void, actual, available time,
the source record ids, and the start bracket. `timing_unresolved` is false only when the game was sighted still
scheduled at or after the row's seal and issue time; otherwise the row is kept but left out of the default result
export. rvs-1 rows are queued read-only (its tables are never written). Rows never resolved leave the queue after
10 days. A row sealed in the last run before the start stays unresolved unless a later sighting shows the game still
scheduled.

## Commands

    python -m sports.model.fwdrec status
    python -m sports.model.fwdrec export --cohort nmr1|rvs2 --since ISO [--stat S] [--for-review]
    python -m sports.model.fwdrec results --cohort rvs1|rvs2|nmr1 --since ISO [--include-unresolved]
    python -m sports.model.nmr1 fit <history.db>       workstation only: refit (changes the artifact sha = a new version)
    python -m sports.model.rvs2 fit <history.db>

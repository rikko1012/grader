# NS-STATS-2 - forward evaluation protocol for ns-stats-1 at real offered lines (frozen 2026-12-12, BEFORE any forward data)

NS-STATS-1 (retrospective, lines at each player's own median) did not pass: 1 of 7 stats. NS-STATS-2 is the forward test of
the SAME model at the lines members actually see. It is fixed here before the shadow switch has ever been on, so no forward
receipt exists when it is written. Nothing here unlocks a letter or a stake (gradecore.new_sports_policy authorises ns-base-3
only); a pass makes a stat eligible for the display switch, which stays the release owner's call.

## Model and switch

- Model: version `ns-stats-1`, ARTIFACT_SHA256 `6e939ce373435d547c209cb82128b795037fd7fd3b4ac0d9be28ee6a25b23737`
  (`sports/new_sports/forecast_stats.py`). A receipt with any other version or artifact is not scored.
- Data source: `SCOUT_NEWSPORTS_STATS_SHADOW=1` (stats_switches.py, default OFF). shadow.py writes ns-stats-1 receipts to
  `forecast-receipts.db` and its existing settle phase writes their settlements to `settlement-receipts.db`. The window opens
  at the first ns-stats-1 receipt's `captured_at` (recorded in the evaluation output) and never closes; nothing earlier exists.
- Stats (per stat, pooled over platforms; per-platform figures reported, not judged): CFB `pass_yds`, `rush_yds`,
  `pass_rush_yds`, `field_goals`, `extra_points`; NHL `plus_minus`, `penalty_minutes`.

## Cases

1. A forecast receipt is eligible when: version + artifact above; status `ok`; `availability_mode` observed, `evidence`
   prospective, `shadow.clock` `wall`; `forecast_at <= captured_at < start_at`; the quote fresh (`quote.fresh` true); scope
   full_game; variant standard.
2. One case per offered line: key = (sport, platform, offer_id, resolved event, resolved player, stat, line, offered side
   set) - shadow.queue_key. The case uses the LAST eligible receipt of that key captured before the start (the forecast a
   member would have seen last). The line is the real offered line in the receipt (`line` = `quote.line`).
3. Outcome: the latest settlement receipt of that offer for side `over` when offered, else `under`, as settle.record keeps it.
   `win` / `loss` decide the case (over hit = over win, or under loss). `push` and `void` are excluded and counted; `pending`
   is not yet a case. A later correction replaces the outcome (latest receipt wins).
4. Model chance: P(over | decided) = p_over / (p_over + p_under) from the receipt's `outcome_probs`.

## Baselines (the model must beat the better-defined one that applies)

- Line-implied: when both sides carry a payout multiplier in the receipt's quote, P(over) = (1/m_over) / (1/m_over + 1/m_under);
  otherwise (standard pick'em, even payout) 0.5.
- Also reported (not judged): the player's own over rate at the offered line over the receipt's own rate inputs,
  (overs + 0.5) / (n + 1).

## Pass bars (per stat; identical to NS-STATS-1)

- P1 sample: >= 300 decided cases across >= 60 events (resolved event ids).
- P2 log-loss: event-clustered bootstrap 95% CI (1,000 resamples, seed 1212) of mean(log-loss model - log-loss line-implied)
  with upper bound < 0.
- P3 calibration: bins of P(over) at 0 / .3 / .4 / .45 / .5 / .55 / .6 / .7 / 1; every bin with >= 50 cases within 5 points
  (|mean P(over) - over rate| <= 0.05).
- P4 Over and Under separately: Over-favoured (P(over) > .5) and Under-favoured (< .5) groups with >= 50 cases each within 5
  points (|mean chosen chance - hit rate| <= 0.05).
A stat passes when P1-P4 pass.

## When it is evaluated

- A stat is evaluated ONCE, the first time it has >= 300 decided cases across >= 60 events (checked by the ops monitor, read
  only). That look is final for ns-stats-1 on that stat: no second look, no re-cut of the window, no change of bars.
- A stat that has not reached P1 by 2027-06-30 is reported "not evaluable" for ns-stats-1.
- Any change to forecast_stats.py (new artifact) starts a new protocol; its receipts never join this one.
- The scorer is implemented exactly to this text and committed before the first look; its output (per stat, with the case
  count, the window opened at, and every check) goes to `C:/Users/tikic/cs2_scout_ops/logs/props_1202/` and is reported as is.

## What follows

- Pass: the stat may be shown as "Model estimate" (`SCOUT_NEWSPORTS_STATS_ESTIMATES=1` with the shadow switch), which needs a
  version whose FORMS holds only passed stats - the display switch covers every stat in FORMS. Owner's call.
- Fail: the stat stays shadow-only or leaves FORMS in a later version (new protocol).

# December 17 projection release

## Member behavior

A current, ungraded NHL or college basketball offer can show a new workload estimate. The worker reads the same player's recorded minutes or ice time and production as known when the original forecast was made. It applies the frozen rate model in `sports/new_sports/history_fit_1217.py`. Only completed games that started at least a day before issue qualify. The worker requires five eligible games and retains at most forty in the previous 400 days. It rejects a changed numeric NHL team and excludes inferred rosters. Read the displayed estimate and original chance independently. When their directions differ, the card explains the difference.

The supported markets are NHL shots on goal, goals and assists, and CBB assists, rebounds, made threes and rebounds plus assists. CBB scoring, points combinations, NHL points and saves retain their previous totals. College football passing has a separate model described in [CFB usage](cfb_usage_1217.md).

The board and player card must agree on the estimate, model, issue date and game count. Source evidence remains bound to the original player, event, stat, platform, line, period, version and times. A late correction cannot rewrite that receipt. Only standard full-game offers with both sides qualify. The public board continues to check quote freshness and event start. The estimate cannot unlock a side, letter, stake, slip or daily pick.

## Evidence and limits

This retrospective check replays a frozen fit on records predating the release. The job reconstructed history using each native forecast timestamp. It kept the earliest observation of the same offer, discarded conflicting settlements and checked the result independently. Pushes remain in absolute errors and stay out of direction counts. Model selection used historical results, so these findings are exploratory.

| Market | Earlier correct | Revised correct | Decided lines | Games |
|---|---:|---:|---:|---:|
| NHL shots on goal | 148 | 157 | 302 | 16 |
| NHL goals | 80 | 83 | 117 | 15 |
| NHL assists | 112 | 120 | 190 | 15 |
| CBB rebounds | 26 | 27 | 48 | 13 |
| CBB assists | 6 | 7 | 18 | 8 |
| CBB made threes | 9 | 12 | 21 | 9 |
| CBB rebounds plus assists | 13 | 14 | 29 | 12 |

One observation per player, event and stat gave 286 to 301 correct of 491 for hockey and 41 to 46 of 94 for college basketball. Mixed-market mean absolute errors were 0.854 to 0.834 in hockey and 2.269 to 2.197 in CBB. The corresponding offered lines had errors of 0.865 and 2.129. The small CBB sample remains compatible with a decline. Actual entry prices, returns and a sustained advantage are unverified.

## Operations

The calculation runs last in the existing snapshot job using spare time with a two-second ceiling. Check `counts.workload` for eligible, displayed, limited and error counts. Failed, stale, mismatched and over-budget rows retain the existing estimate. The web service requires the same frozen model and verifies a content digest before use. To revert this display independently of background data collection, set `SCOUT_MEMBER_WORKLOAD=0` on web. Use the same switch on sports to stop attaching estimates. Each market also accepts its own switch, for example `SCOUT_MEMBER_WORKLOAD_NHL_SHOTS_ON_GOAL=0`. Existing shadow records, prior member decisions and settlement are preserved.

## Offer integrity

Carry withheld CS2 headshot assessments through price changes. Limit a comparison to offered sides. Discard copied break-even data when changing books and decline default entry pricing for one-sided PrizePicks rows. The soccer and tennis slip controls follow the existing server check for withheld chances. Other research and permitted tracking stay available.

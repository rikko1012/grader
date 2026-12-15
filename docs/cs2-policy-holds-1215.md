# CS2 pending offers on December 15, 2026

The archived owner reports show 60 open PrizePicks board offers for Maps 1-2. All 60 carry an unverified partial-forfeit rule. The eight-hour lag alert and the fourteen-day unresolved report must stay visible. A missing later result and an elapsed deadline provide no evidence about the platform's decision.

| Scheduled start (UTC) | Match | Forfeited map | Kills | Headshots | Offers |
| --- | --- | --- | ---: | ---: | ---: |
| October 25, 09:00 | Acend vs UNiTY | 3, outside the line | 5 | 7 | 12 |
| November 21, 15:00 | INFINITE Gaming vs BAKS | 2, inside the line | 13 | 12 | 25 |
| December 7, 11:00 | Nuclear TigeRES vs XMETA (HLTV 2400698) | 1, inside the line | 13 | 10 | 23 |

## Evidence needed

The platform rules in this revision have no verified PrizePicks decision for these two cases. The whole-match DNP rule requires evidence of no participation. Every case here involves a partial forfeit. Underdog's rules govern only its own offers.

Use the owner-only `/admin/rule_pending.json` report for the exact picks and missing evidence. The older picks also appear in `/admin/unresolved.json`. The existing review cycle rechecks aged rows once a day. For a general rule, record an official PrizePicks CS2 scoring chart or explicit guidance valid on the match dates. Verify separately what happens when a map inside or outside the selected maps is forfeited. Check the specific player, offer identity, match, required participation and complete statistics before grading. A verified platform receipt for one offer applies only to that exact offer. This patch has no receipt importer and supplies no new platform rule.

## Guard behavior

- An open policy marker stops missing data from becoming a timeout void. A recorded partial forfeit requires compatible platform and map evidence on recheck. Conflicting reports need review. Ordinary adjudication can resume on compatible evidence and a verified rule.
- Within a player, match, stat and map group containing an active hold, shared slip results and actuals require a unique matching platform, native offer reference and line. A supplied offer type or pick ID must agree. Anonymous or ambiguous references wait. The frozen daily card reads only its referenced pick. Existing logged outcomes remain intact.
- The accuracy ledger retains every source pick ID and forecast copy. In a group with an active hold, only picks with their own adjudicated total can supply evaluation lines or board forecasts. A reopened hold can supersede a previously scored version even if the canonical match key changed. New versions preserve history. Current board comparisons skip held picks.
- These changes leave the alert, owner review lists, platform rules, model forecasts and selection criteria in place. They do not rewrite any historical slips or pick outcomes.

## Offline verification

The lag and rule reports agreed on the three groups. Five bounded pick pages supplied full records for 51 of the 60 open offers. The remaining nine were available from the policy report alone. All 60 stayed pending in recap and slip lookups. The replay added zero scored units to an empty in-memory ledger.

Five additional records in those windows were already void. Four had exact Underdog identities. Using those identities, the updated slip lookup returned their own recorded voids where the earlier lookup returned pending. A fifth lacked a platform identity and stayed ambiguous. There were no completed totals in the five nearby records. This sample establishes no historical misgrade or affected member. It does not cover every slip, the full ledger or all pick pages.

The tests in `tests/test_cs2_policy_hold_1215.py` use synthetic totals and changing source availability to exercise cross-platform grading, lost data, conflicting maps, reopened ledger versions and a hypothetical future rule. The future rule exists only inside the test.

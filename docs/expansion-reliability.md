# Tennis and soccer high probability review · December 16, 2026

## Scope and cutoff

Use the read-only expansion-pairs-1 exports ending at tennis 43833-38501 and soccer 44086-33515. Earlier aggregates for both sports have already been seen. These are retrospective model reviews. Neither execution prices nor portfolio returns are established. Earlier records do not reliably identify variants or input availability. Do not change PG-04F, backdate its inputs, select a winner early, or use this review to release a replacement model.

Use the first pregame forecast at the exact player, event, platform, stat and scope. Deduplicate match totals in tennis across both players. Do not select on review status or the most extreme line. Require identity, sample >=5, no thin fit, v1.1, a known distribution, both probability masses available and a coherent push adjustment. Select the earliest eligible observation before joining the result. Count only decisive reviews known after the event started and before the cutoff. Count pushes and missing outcomes separately. Do not infer missed picks as losses or absent statistics as zero.

## Safety and measurement

Measure the published 65%+ reliability band and the 85%+ extreme check, including where the model favours the unavailable side of a one-sided offer. Distinguish those cases from offered sides. Report the actual number of events. Preserve the offered side, price, underlying forecast, history, tracked receipts and prior record. A failed or untested extreme must not be sold as reliable. Do not substitute a lower arbitrary percentage, alter the probability bands, grant a stake or start recommending the reverse pick.

Independently check a direction-preserving correction by sport, platform, stat, period, best-of, recorded settlement scope, distribution and model version. Use the conditional probability of the issued side, grouping unavailable-side favourites separately. Fit a slope on log odds restricted to [0,1] with a quadratic penalty 2*(slope-1)^2. Fit once per UTC issue day on reviews known strictly before midnight from earlier matches. Require >=100 prior decisions in >=40 events. Never increase confidence or flip sides. Score only identical decisions, preserving push mass. Compare Brier score, log loss, mean probability, accuracy, sample and event counts. Compare the two chronological event halves, and compute event-clustered uncertainty for material groups. Report gaps and exclude groups with fewer than 300 scored decisions or 60 events from any positive conclusions. There is no automatic production promotion. Any release of a new probability model still needs independent, forward, exact-line evidence.

## Secondary review of what members could see

The first pass included ungraded offers. For example, 538 of 565 PrizePicks soccer results in the 90% band went the listed way, but that group included many rows without a grade. It does not answer the member's question. For the follow-up, restrict the 65%+ band to rows with a recorded grade, excluding a prior cap or special letter basis. No claim is made that every historical row appeared on a member's screen. The table uses the pinned exports above. The interval is for actual minus mean predicted, in percentage points, resampling whole matches 2,000 times with seed 121216.

| App and market | Correct | Events | Mean estimate | 95% gap interval |
|---|---:|---:|---:|---:|
| Underdog tennis match games | 118/240 | 240 | 74.4% | −31.9 to −19.0 |
| Underdog tennis first set games | 244/352 | 352 | 77.1% | −12.9 to −3.0 |
| Underdog tennis first set games won | 270/466 | 381 | 74.8% | −20.9 to −12.5 |
| Underdog tennis sets played | 232/337 | 337 | 74.9% | −11.1 to −1.3 |
| Underdog tennis sets won | 266/438 | 375 | 77.9% | −21.6 to −13.0 |
| Underdog tennis tiebreaks | 219/306 | 306 | 76.3% | −9.9 to +0.2 |
| PrizePicks soccer passes attempted | 167/293 | 152 | 73.2% | −22.5 to −10.1 |
| PrizePicks soccer saves | 49/99 | 90 | 73.8% | −33.9 to −14.6 |
| PrizePicks soccer shots | 97/136 | 81 | 75.0% | −12.3 to +4.7 |

Seven groups with at least 60 events had a negative upper endpoint. Withhold that band for the matching historical model, app, stat and period only. This exploratory safety check does not validate a new model. It has no authority to promote a forecast or a stake. Tiebreaks and shots do not meet that rule. The separate extreme check withholds uncalibrated 85%+ forecasts on these sports' current count, component and doubles versions, including claims for unavailable inverse sides. Retain the low estimate for an offered side when only its unavailable inverse is affected.

## Calibration trial

Run `python scripts/review_expansion_reliability.py EXPORT_DIR` with the two original paginated exports. The daily fit improved paired Brier score on 824 Underdog first-set games won decisions by 0.0165, 513 match games by 0.0258 and 556 PrizePicks soccer passes by 0.0133. It slightly worsened tennis tiebreaks and could not validate the named breakpoint or Underdog shot markets. The direction is fixed by construction. These checks measure probability errors, not improved directional hit rates. No early PG-04F results were used.

## Release and rollback

Update the web reader before the sports publisher. The web reader recognizes both intact forecasts and redacted packets. The next snapshot also protects old offers. The raw worker, immutable forecast IDs, PG-04F cohort, review records and existing receipts remain independent. To revert, set EXPANSION_RELIABILITY=0 on sports first and then web. Wait for a refreshed publication before reverting the web parser. No forecast deletion or regrading is necessary.

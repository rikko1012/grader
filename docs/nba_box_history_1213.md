# NBA inventory history and recent team changes

## Scope and verification

On December 13, 2026 the archived 14:10 UTC member capture contained 532 additional NBA research offers (346 PrizePicks, 186 Underdog). Reconstructed inventory rows from these offers retained their sport, teams, name, period, labeling, line and available sides. Temporary local offer keys kept it separate from both live tracking and real receipts. This checks today's ability to read the history, not a historical model evaluation. ESPN rosters from about 14:56 UTC are used only after their fetch time.

| Step on the same fixture | Offers with a precomputed research estimate |
| --- | ---: |
| Old worker and strict UTC date rejection | 235 |
| Existing worker, with different opponents allowed on one NBA UTC date | 276 |
| Same reader plus final boxes and new-club proof | 532 |

Each of the 532 generated board rows agreed with its individual card, with no model probability, grade, stake or slip eligibility added. 527 distinct estimate bindings cover the offers. All 271 earlier bindings and estimates remained identical. The new contracts cover 223 free throw, field goal, two-point, three-point attempt and foul props plus 23 Underdog Fantasy Points props. Another 10 estimates cover markets already supported for recent transfers. Verified the nine additional contracts against 4,877 archived player/game/stat values (353 zeroes). The comparison joined by player, date and opponent, with no unmatched or unequal values. An independent full-game formula produced all 460 fantasy values. The research build took 1.50 s before and 1.66 s after in one local run. Its 337,311-byte JSON result was below the 6.5 MB cap. Production may have different fixture counts, final boxes, roster freshness and latency.

## Data boundary

- Keep the existing book-specific hashed keys. Require the exact single-player full-game label and scope and a final box available by the build time. Nonparticipants, incomplete lines and contradictory shooting totals cannot stand in for zeroes.
- Underdog's [NBA Pick'em scoring chart](https://help.underdogsports.com/en/articles/10361785-pick-em-scoring-nba) checked December 13 gives points + 1.2 times rebounds + 1.5 times assists + 3 times steals and blocks minus turnovers. Check both rebound components, compute in tenths and preserve negative results. No formula is copied to other books or sports.
- Only when no historical match exists on the named team, allow the existing local ESPN roster cache to establish a current team using an exact name and the same unique historical athlete ID. Reject ambiguous names, dual teams, invalid content, bare LA and stale proof. Cache age plus publication lifetime cannot exceed 12 hours. No new outbound calls are required. Real examples include the [December 10 Nets and Pelicans trade](https://www.nba.com/pelicans/news/michael-porter-jr-terance-mann-trey-murphy-iii-jordan-poole-trade-pelicans-nets-12-10-2026) and the [Brooklyn](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/17/roster) and [New Orleans](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/3/roster) rosters.
- The worker weights complete dated final results by exact game start and rejects duplicate event IDs. On the web reader accept at most two distinct opponents per NBA UTC day, retaining the worker order. Duplicate opponents, an increasing date, three results on one day or a duplicate NFL date still fail closed.
- SCOUT_NBA_BOX_HISTORY_1213=0 on the sports service restores the old box and roster behavior when research rebuilds. The cache identity changes with the switch and roster. To revert the UTC reader, revert this change in workspace_listings.py. No history, grade, calibration, settlement or receipt is rewritten.

## Verification

Run sports/tests/test_nba_box_observations_1213.py, sports/tests/test_period_inventory_1213.py, sports/tests/test_combined_slate_1213.py, tests/test_member_inventory_1213.py, tests/test_history_projection_1213.py and tests/test_research_hub_browser.py. After release compare the fresh NBA board, individual cards and any remaining missing inputs. A zero or unchanged active count is never proof of a fix.

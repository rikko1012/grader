# Player head-to-head

In a CS2 member card, open **Head-to-head** between Maps and Sides & setting. The comparison is read-only. The selected line, model, stake, slip and Maps choices remain independent.

## Evidence

- Only a member's current CS2 board offer can open the endpoint. Both platforms and every prop for one canonical event share a five-minute response. No arbitrary player, match or team lookup is exposed.
- The listed players come from this match on the board. A missing spot can be filled by a distinctly marked active player in the team's latest HLTV series within 35 days. Exclude stale rosters, stand-ins, ID conflicts, a player on both sides, and ambiguous extra candidates. A missing side or unlinked event gets a pending message. No forecast is extrapolated.
- Roles come from the existing CS2 role labels. A captain matches a captain first. The next preferences are star, lurker, AWPer, entry, support and rifler. Secondary roles can match. Recent style breaks ties and can suggest a player when roles are missing. The style distance averages the available absolute differences in kills and deaths per round, opening-attempt share, assists per round and headshot share, divided by 0.18, 0.16, 12 percentage points, 0.15 and 22 percentage points respectively. At least eight maps per player and three shared metrics are needed. These are presentation choices, never probabilities or inputs to a grade.
- Use each player's latest 400 completed maps in the last 365 UTC dates. Exclude the upcoming match, invalid scores, ambiguous duplicate maps and mismatched player IDs. A head-to-head requires a shared match, map, date, opposite historical teams and mirrored score. Map order and stats IDs must agree when present. The historical roster can differ from today's. Map wins are team results. There is no direct player-on-player kill feed.
- Opposing map results include a replay against the current player's line when the stat and period are supported. Require both players on every numbered map, verified totals and a non-forfeited completed BO3 for multi-map lines. Never substitute the third map for a missing map. A push has its own count. The current line is a reference, not a wager placed in the past.
- Individual form includes all opponents in its own date and map filter. Top 30 requires the opponent's actual prior-day rank. Missing observations remain missing. Ratings are means per rated map. ADR, KAST and round swing use round weights. Side ratings are averages of maps with that side recorded. The charts are descriptive and have no effect on recommendations.

## Operations

Run the CS2 matchup, matchup browser and layout-3 card suites. Check snapshot rotations across two books, dark and light themes, keyboard access and the Maps picker before and after switching. The member check must include a real opponent selection, a verified prior meeting and a sparse lineup. Check the active commit and the normal 700-member release tests. No schema migration, writes to player history or collection changes are needed.

Set `SCOUT_CS2_COMPARE=0` on the web service to omit the comparison modules and close the route. Existing CS2 research remains available. Reload the page after changing the setting.

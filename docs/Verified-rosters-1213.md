# Exact fixture and roster checks, December 13

## Premier League

PrizePicks game 204079 alternates between Crystal Palace and Palace.
The history replay showed only two changing game labels among 23 seen this
morning. Forest is already covered. The same Dean Henderson offer went from
linked to unlinked without a kickoff or player change. Five sibling rows had
earlier links while the other 15 were unresolved.

[ESPN event 401879207](https://www.espn.com/soccer/match/_/gameId/401879207)
listed Crystal Palace (384) and Manchester United (360) at exactly 19:00 UTC.
The official pregame game sheet had 40 players at the check. With the
fixture-level spelling applied, 18/20 rows on that slate match an exact player
and team against that sheet, up from five stored links. The one keeper
combination and the name absent from the sheet stayed out of direct matching.
The demonstration uses a later lineup and measures identity only. A later
lineup may never be backdated into an earlier prediction.

The label is recognized only on a PrizePicks Premier League game with an
exact kickoff and official club identity. A nickname present only on the
player never creates a team match. A test with another fixture caught and
prevented this overreach. SOCCER_VERIFIED_LINKS_1213=0 restores the normal
feed names.

## NHL

[Tampa Bay's player profile](https://www.nhl.com/news/meet-jeff-viel-forward-will-bring-grit-depth-to-lightning-lineup)
uses Jeff Viel. The [team roster](https://api-web.nhle.com/v1/roster/TBL/current)
uses Jeffrey Viel (8479705). Accept only that exact pair of Underdog/NHL
player IDs on team 14. The same opposing team, unique match, player, fresh
roster, scheduled start and duplicate checks continue to apply.

On replay of 487 rows with the newly fetched rosters and preserved boxes,
the timing-unrestricted research builder attached 156 histories alongside
331 existing model results. Three recovered rows depend on the exact
name correction. The rest varied with the time available to collect
research. A full replay is not proof of consistent coverage on the server.

No release switch, probability formula, settlement or receipt changed.
Reverting this patch restores the previous names on future runs.

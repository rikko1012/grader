# NBA and NFL period listings

An offer, a recent-form estimate and a graded recommendation answer different questions.
Only the normal forecast and validation path can produce a side, grade, stake or tracked slip.

## Data path

The existing combined PrizePicks and Underdog readers pass each parsed item to an observer.
This adds no provider requests. Only a complete, validated response can publish a new file.
Pregame identity includes the league, game, player or combination, book, stat and exact period.
The display follows the existing standard-line policy, rejecting live games, promos, unconfirmed
sides and discounted or alternate markets. An explicit earlier lock closes the quote without
turning it into another game.

The sports service keeps only the latest small per-league files in the new_sports directory.
The member worker reads the local games database in read-only mode, with a time budget, after
saving its normal snapshots. A missing database or a failed optional pass never prevents the
primary board from being saved. It does not write to the games database, settle a bet or persist
a page. A 10-minute refresh window amortizes unchanged research. The full series expires after
40 minutes. Fresh inventory can still be displayed without a score.

The sports board's inventory part carries up to 225 seconds of original quote age.
A shared read in the main service resolves that information against its canonical index. Matching
healthy primary rows keep their original record and grade. A more recent line at a changed number
does not inherit that grade. Supplementary rows have a separate ID, are read-only and do not enter
the actionable index. Original forecasts and receipts are unaffected. Both services honor
`SCOUT_PERIOD_LISTINGS=0` for rollback. Each source also respects its own combined-feed switch.

## Reading results

History requires one unambiguous ESPN athlete on the named team. The worker considers final
regular-season and playoff games available before the read, up to 24 played appearances within
550 days, returning up to 20 matching observations. No DNP, future result or incomplete game
qualifies. For observed period totals the underlying plays must be complete and ordered and
the player's totals must reconcile to the final box. Missing values stay missing. A real zero is
kept. Sparse event fields may only be completed when the team totals reconcile.
The recent-form value is a separate, descriptive estimate based on at least three results.
It is never a probability, a payout forecast or a grade. Past meetings use the same period.

## Provider scoring

The listing worker and receipt reader share the same provider, sport, stat and period checks.
The receipt identifies the ESPN game and player in advance. The result service echoes that
identity and the scoring rule with the value, so a reordered reply leaves the receipt open.
The last published research history cannot settle a future game.

[PrizePicks NBA](https://www.prizepicks.com/playbook-article/how-to-play-prizepicks-nba-fantasy-scoring-system)
and [Underdog NBA](https://help.underdogsports.com/en/articles/10361785-pick-em-scoring-nba)
use 1 per point, 1.2 per rebound, 1.5 per assist, 3 per block or steal and −1 per turnover.
Both require the complete final box. The PrizePicks first half also requires all six game
totals to reconcile to the play log, including overtime.

For NFL offense, both providers count 0.04 per passing yard, 0.1 per scrimmage yard,
4 per passing touchdown, 6 per rushing or receiving touchdown, −1 per interception
and 2 per successful two-point conversion. Receptions, fumbles and returns differ.

| NFL scoring | Reception | Fumble lost | Kick, punt or field goal return touchdown |
| --- | ---: | ---: | ---: |
| [PrizePicks](https://www.prizepicks.com/playbook-article/how-to-play-prizepicks-nfl-fantasy-scoring-system) | 1 | −1 | 6 |
| [Underdog Pick'em](https://help.underdogsports.com/en/articles/11159786-daily-vs-best-ball-scoring) | 0.5 | −2 | 0 |

[Underdog's NFL rules](https://help.underdogsports.com/en/articles/8974214-pick-em-scoring-nfl)
exclude special teams from ordinary projections. PrizePicks kicker fantasy uses distance,
made kicks and misses separately from kicking points. Quarter and first-half fantasy
scores require participation evidence in the specified period. An unverified scoring
event, incomplete box or unknown period stays unscored.

First-rush yards require a reconciled carry sequence. Quarters with at least 20 or 30
passing yards require the exact passing log. If adding overtime to the fourth quarter
would change that count, the ambiguous game is omitted.

## Underdog esports fantasy

[Underdog's esports rules](https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports)
award 3 per kill, 2 per assist, −1 per death and 0.02 per creep score in League of
Legends or last hit in Dota 2. Add the four inputs in integer hundredths on each
played map, then divide once. [Exact ties void the pick](https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks).
Incomplete records, duplicate maps and unknown scoring terms cannot supply a final.

* Dota 2 covers Maps 1–2. Both maps must be observed. A matching Underdog kills
  offer can identify the DLTV series and player when the native player, fixture,
  teams, start and period all agree with the fantasy offer and its own history.
  The fantasy receipt requires the offer's own high-score grading rule. The
  companion offer supplies no projection, grade, price or result value.
* League of Legends covers Maps 1–3. The worker must link the native scheduled
  offer to a known series, team and player. Use only complete player scoreboards.
  A best-of-three ending 2–0 counts two games under the existing series rule.
  A best-of-five requires the first three. The result uses the same verified
  games as the history. A confirmed absence, forfeit or start more than 36 hours
  after the posted time voids the pick.

The receipt keeps the board revision and source IDs captured before the start.
The member board exposes no worker IDs through this path. The history estimate
requires at least three completed series. No saved model forecast is created.

## Soccer and tennis results

The saved forecast and receipt must agree on the platform, sport, native
offer and revision, event, player, start, line, stat and period. Only the
original player and event IDs can supply a result. A missing or disputed
fact leaves the leg pending. Reviews are model outcomes, with no inference
about an operator's payout or refund.

* [PrizePicks goalkeeper fantasy](https://www.prizepicks.com/playbook-article/how-to-play-prizepicks-soccer-fantasy-scoring-system-for-world-cup)
  starts at 5, adds 2 per save, subtracts 2 per goal conceded and adds
  5 for a clean sheet. Apply the opponent's final score only to a confirmed
  starting goalkeeper who played the whole regulation match. Both official
  scores, the substitution record, cards and individual saves must agree.
  [PrizePicks requires a soccer starter](https://www.prizepicks.com/help-center/dnps-reboots-and-ties).
* [Underdog first-half goals](https://help.underdogsports.com/en/articles/10361660-partial-game-stats)
  use ESPN period one, including first-half stoppage time. Reconcile both
  teams' scores by half, every scoring event and individual totals. Exclude
  own goals and assists from the player's tally. An explicit
  [nonstarter](https://help.underdogsports.com/en/articles/8923389-what-happens-if-my-player-doesn-t-play)
  voids the leg. An unlisted player stays unresolved.
* [PrizePicks singles fantasy](https://www.prizepicks.com/playbook-article/jaime-faria-vs-carlos-alcaraz-prediction-pick-us-open-wednesday-september-2)
  starts at 10, adds games won minus games lost, adds 3 times sets won
  minus 3 times sets lost and adds half the difference between aces and
  double faults. Require a completed best-of-three or best-of-five singles
  match with reconciled ESPN sets and totals plus theScore serve counts
  from the verified player pair, ordered set scores and fixture. Unknown
  formats, doubles, exhibitions without a linked tour fixture, retirements
  and missing serve counts cannot supply this result.

Only the verified worker review can settle these legs. The collectors
save extra soccer facts separately from projection inputs. Eligibility
checks for unavailable sides, unreliable chances and second-set markets
remain in effect.

## Fantasy score history on player cards

The optional `history.fantasy` section identifies the league, app, period,
stat, role, source, target event and athlete, game count and ordered scoring
components. In each corresponding game `event_id` identifies the source
fixture and `parts` gives the raw counts in the same order. Multiply each
count by its component weight to reconcile the recorded total. Where an
existing `history-p1` estimate uses three to twenty games, the displayed
component means and contributions use those same games and recency weights.
One or two games support individual totals only. The member board carries
neither these counts nor a new grade.

NBA and NFL use player boxes and period or scoring plays reconciled to
the final ESPN record under the selected provider's rules. Missing or
conflicting components omit the breakdown. Existing stored scores remain
readable. A score from another app cannot substitute for the selected app.

## NHL skater markets

The [PrizePicks NHL chart](https://app.prizepicks.com/) was checked on
December 26, 2026 under Board → Scoring Chart → NHL → Fantasy Score Breakdown.
The [PrizePicks help page](https://www.prizepicks.com/help-center/player-picks)
describes how to open that chart. For **Skater Fantasy Score**, a goal is
worth 6, an assist 4, a power-play point 0.5, a shot on goal 1, a hit 0.5
and a blocked shot 1. Regular-season overtime counts. Shootouts do not.
A skater needs at least one second of official ice time. Goalie scoring
does not apply to skaters.

Every historical result requires a final NHL player box and the matching
NHL goal log. The goal log reconciles team totals, the individual skater's
goals, primary and secondary assists, power-play goals and total points.
**Power Play Points** includes goals and assists on the power play. A
power-play goals field alone cannot supply this result. Pending, incomplete
or inconsistent source data keeps the result open. These readings never
assume a provider refund on a postponement or absence.

[Underdog NHL rules](https://help.underdogsports.com/en/articles/10361760-pick-em-scoring-nhl)
require completion of the listed period and an appearance in it.
**1st Period Shots on Goal** counts goals and saved shots from period one.
Official NHL play events must reconcile against team totals by period and
the skater's final shots. The corresponding official home or away shift
report must match the game, date, roster number, total ice time and shift
count. Positive first-period ice time permits a zero. A verified absence
voids the selection. Missing evidence stays open.

The scheduled NHL collector obtains these period reports inside its existing
request budget. The sports receiver must accept the verified period facts
before the two isolated history workflows move to a reviewed collector
revision. Earlier imports remain valid for their original full-game fields.
No player card makes a provider request.

When Underdog replaces an NHL full-game line under a new offer ID, only
a single, still-fresh retired offer with the same provider athlete, event,
clubs, role, start, stat, scope and label can supply completed games.
The current line gets its own counts. A replacement offer waits for its
own analysis before receiving a projection, probability, grade or stake.

## PrizePicks college, WNBA and baseball evidence

Checked at 03:11 UTC on December 26, 2026 in the [PrizePicks board](https://app.prizepicks.com/),
under Scoring Chart for CFB, CBB, WNBA and MLB. Only the named full-game
PrizePicks contracts qualify. Other apps, partial games and unmatched role
labels need separate verification.

* CBB and WNBA **Fantasy Score** requires at least one official second.
  Add points, 1.2 per rebound, 1.5 per assist and 3 per block or steal.
  Subtract 1 per turnover. Require all six counts in a completed ESPN box.
* MLB **Batter Fantasy Score** requires a starting hitter with a plate
  appearance. Singles, doubles, triples and home runs earn 3, 5, 8 and
  10. Runs, RBI, walks and hits by pitch earn 2 each. Stolen bases earn
  5. Hits, extra-base hits and total bases must reconcile.
* MLB **Pitcher Fantasy Score** requires a pitch thrown. Add 6 for a win,
  4 for a [quality start](https://www.mlb.com/glossary/standard-stats/quality-start),
  3 per strikeout and 1 per out. Deduct 3 per earned run. Only a starter
  with at least 18 outs and at most 3 earned runs earns the bonus. Missing
  fields in earlier boxes stay unavailable until reacquired from MLB.
* CFB **Anytime TDs** follows the [official scorer rule](https://www.prizepicks.com/playbook-article/what-does-anytime-touchdown-scorer-mean-how-to-pick-nfl-td-scorers).
  Count the scorer on a rush, reception, recovery or return. A TD pass
  alone earns the passer zero. A complete official scoring ledger and
  verified participation are required even for a zero. A return or
  recovery TD itself establishes the relevant special-teams action.
* CFB **Pass Yards (Combo)**, **Rush Yards (Combo)** and
  **Receiving Yards (Combo)** require both ordered PrizePicks identities
  on one event, both ESPN identities and opponents, and the scheduled
  kickoff. Only an exact same-game pair of official boxes with positive
  action in that category may settle the sum. Individual recent form
  is displayed separately from games where both played.

For [Underdog CFB First TD Scorer](https://help.underdogsports.com/en/articles/10739320-pick-em-scoring-cfb),
the first touchdown can be a defensive or special-teams score. Credit a
verified returner on a return and the receiver on a pass. Keep this
separate from combined rushing and receiving touchdowns.

Alternate prices require the same source market, athlete, game, role,
period and fresh observation. An alternate-only group can appear once
as research. Its displayed price provides no automatic grade or slip.
Historical components belong on the exact card. The collector and
server retain the clocks for when each result actually became available.

## Release check

Run the period inventory, combined slate, member inventory, research hub browser and board load
tests. Compare original offer IDs after mapping against primary and supplementary rows, not
raw counts from different capture times. Verify in particular a changed number, a single-sided
offer, a cold primary, a stale book next to a fresh book, the deadline boundary and a shared
card on a narrow phone. A 200 response or empty board by itself is insufficient evidence.

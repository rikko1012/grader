# Grader versions (test week from the 2026-10-07 freeze)

## 2026-12-24 - `one-1`: one chance per player, stat, period and line (`grade_every.py`)

- **Why:** the sports service leaves a book's own price out of the chance beside it, so one NBA line had up to four chances on one card (Towns Over 3.5 assists: 52.1, 53.2, 53.7 and 55.7%).
- **Now:** in the copy members read (board, tabs, price lists, card, receipt) and in the rows slips are built from, every app at a line shows the published pick of PrizePicks, else Underdog, else the first other app by name. A letter differs between apps only where a side pays less than a standard pick. A line graded from prices never has a better letter than the published one at that line.
- **Goblins, demons and alternates** of a prop without any standard line have no letter and no stake. A book's "alternate" at the prop's standard number reads as standard.
- **Unchanged:** the model, its constants, its projections and the saved model rows.
- **Measured on saved boards** (member copies, so the model rows were rebuilt from them; approximate): NBA 392 of 2,376 lines at two or more apps had different chances, now 0; 43 letters down, 21 up, no stake moved. NBA live Dec 24: 161 of 1,032, now 0; 13 down, 2 up. NFL: nothing moved. CS2: 6 demons lost a D and its 0.1U. Hockey (price lists beside the board): 47 rows changed side, 12 stakes went up because the new side pays a normal price, 4 letters down. So a stake can rise, on such a row only.
- **Also moved:** the rows slips, alerts, the bell and the Edge page read. A sportsbook's row there no longer leaves that book's own price out of the chance.
- **Off:** `SCOUT_ONE_CHANCE=0`. Not measured on finished lines: it settles which existing number is shown, it does not claim a better one.

## 2026-12-24 - `gen-2`: the slip generator uses the board's letters in every sport

- No grade, chance or stake changes. In NBA, NFL, CS2, LoL, Dota 2, soccer and tennis the generator used only each sport's own live letters, so a line the board shows as an A with 1U could be left out while the batch came back with Leans.
- A standard line with both sides offered, B or better and a stake on the board, and a result Grader can read now goes on generated slips with that same letter, chance and stake. Order: the sport's own live letters, these, then C, then Leans.
- NBA and NFL lines that only the apps' newest lists have (first quarters and halves, lines added since the last full board) count too, when their game and game log can be read from a box score afterwards. They leave the pool the moment the app moves them or takes them down.
- A short NBA / NFL batch is filled up step by step (C, Leans over break-even, Leans under it), and a step stays only when it makes more slips. The switch never makes a batch shorter than it was without it.
- Everything else still keeps a line off: a stale list, a start within two minutes, one side offered, a goblin, demon or alternate line, books that disagree with the side, a chance near certain, no result source, a role change, a market left out on purpose, a player ruled out.
- The final check, Track, the receipt and a shared slip read the same rule (`gen_sports.board_row`). Prop of the Day and price-based slips keep to the sports' own live letters.
- Way back: `SCOUT_GEN_BOARD_LETTERS=0`.

## 2026-12-24 - `lp-1`: football's longest plays are read as yards, and the card names the prices behind a chance

- **Why:** longest reception, rush and completion were read with the count table (points, tackles), far too narrow for one long play: 181 letters on one NFL board, 168 of them Overs.
- **Now:** the yards table, and a typical game of .85 of the average for receptions, .83 for rushes, .95 for completions (a few long plays lift the average). Shares from 1,969 player games of NFL weeks 4 to 14.
  College football uses the same for lines with both sides; only 7 college results were final when this was made, too few to check it.
- **The yards table is kept, though an own spread table is a little better:** on 722 other player games of Nov 6 to Dec 20 (lines set by us) log loss was .0014 lower at 75 to 95% of the average and .0116 lower
  at 50 to 130%; on the real lines of Dec 15-21 it was not better (.6960 against .6932). The yards table is too wide for these plays, so far from the usual line the chances are too timid: it says 59% where 69%
  happened, and 41% where 31% did. The .95 for completions is the least sure of the three shares (4 fresh games).
- **One side offered (every college line):** the chance comes from what the line pays and no spread is in it, so the projection stays as it was before lp-1.
- **Checked on 298 props of Dec 15-21 (17 games), one row a prop, a player without a catch or rush counted as 0:** Over sides 71% -> 48%, printed 53.4% -> 51.1%, came in 48.3% -> 50.3% (no real difference), log loss .7215 -> .6932, average miss of the projection
  9.33 -> 9.16 yards. Letters 104 -> 8, and 1 of those 8 came in (2 in a recount on 292 props that leaves such players out): this takes unearned letters away, it finds no better ones.
- **Dec 24 board:** 181 -> 5 letters, 126 Overs become Unders, one stake 1U -> 0.5U, 516 projections move. College: nothing moves. Off: `SCOUT_LONGEST=0`.
- **Words only:** an NBA chance that already holds book prices (`scout.validation.books`) says "Our model and 3 book prices on this prop, weighed together."; an NFL chance holds none and still says "Our model's chance
  at this line." The number is the count of prices in the very chance beside it: each app's row leaves its own price out, so one line has chances with 2 and with 3. Off: `SCOUT_PRICES_SAID=0`.

## 2026-12-23 - `std-1`: the grade and the stake belong to the standard line, in every sport

Owner: "make sure we are grading off standard line for all sports not demons, goblins or alt lines". A rule, not a gain: nothing here was tested to win more often.

- **Which line is the standard one (`standard_line.py`):** PrizePicks' own standard line(s); Underdog's line with both sides, the one paying nearest to even where it lists
  several. A sportsbook or exchange counts with the number those two use, else with its own two-sided line nearest to even, and beside a PrizePicks / Underdog line only
  if it is priced within 40-60%. A book's "alternate" at the very standard number is that line. Goblins, demons, alternates, other rungs of a ladder and lines with one side
  only at another number are side lines. The feeds' own type is not enough: an exchange sends its whole ladder as "standard".
- **A side line** keeps its own chance and side, has no letter and no stake, and names the grade: "Graded at 6.5 · C". A prop that exists only with one side keeps its grade;
  one that exists only as a goblin or demon has a Lean with 0.5U at most, as before.
- **A PrizePicks promo (std-2, Dec 24, CS2 and LoL):** a standard line that pays more. Beside another standard number of the prop it is a side line; where it is PrizePicks'
  only one it keeps its letter.
- **The payout counts in every letter:** until now only the new grades, hockey and college letters counted it. A side that pays under 0.97 of a standard pick (Underdog 1.0x, a
  sportsbook at -115) has its letter read again with min(p, p x payout / standard payout). It only goes down. PrizePicks' standard picks are not touched.
- **On the board:** the standard line stands for its prop in every sort; sorted by chance, sides that pay less stand behind the others, as they are likelier for that very reason.
- **Auto-build** reads the same letters as the board: side lines are out, a pick that fell to a Lean only through its payout waits in the reserve for an otherwise empty batch.

| saved live board, Dec 23 22:02Z | rows | side lines | letters on them before -> now | A to C before -> now |
|---|---|---|---|---|
| NBA | 9,412 | 285 | 86 -> 0 | 935 -> 499 |
| NFL | 7,572 | 533 | 5 -> 0 | 586 -> 560 |
| hockey (with ap-3) | 1,494 | 0 | 0 | 358 -> 137 |
| college basketball (with ap-3) | 266 | 22 | 1 -> 0 | 82 -> 8 |
| college football (with ap-3) | 2,320 | 24 | 0 | 38 -> 30 |
| soccer | 899 | 16 | 1 -> 0 | 53 -> 51 |
| CS2, Dota, Valorant | 182 | 0 | 0 | unchanged |

  NBA letters that fell for the payout: 241 on Underdog (median payout 0.84x), 99 on an exchange, 25 at two sportsbooks. No side and no chance changed anywhere.
- **What the model itself does is untouched:** the pick log, the CS2 tag and the saved forecasts keep the model's own letters; a tracked pick keeps both.
- **Way back:** `SCOUT_STD_LINE=0`, `SCOUT_LETTER_PAYS=0`. Scripts: cs2_scout_ops/logs/night_1223/std_line.
- **Every other reader (`std-2`):** alert rules, the bell and its phone notices, the slip explanation and pick events, post drafts and the research room, the classic CS2, LoL,
  NBA and NFL pages, the card's other books, the arbitrage sheet, the public page's rows, the Genie, tracked picks and their shared picture ask the same two functions
  (`grade_every.for_slips`, `standard_line`). The sports service writes it beside each quote (`sports/std_lines.py`, `q.std`) and leaves the letter in `q.x` for the main board; the
  same two switches there turn it off. Saved forecasts, the pick log and the CS2 version tag are unchanged.

## 2026-12-23 - `ap-3` and `px-2`: honest college chances, payouts in the hockey and college letters, two soccer stats, NFL receptions

None of these makes picks win more often. They make printed chances honest, or stop stakes that nothing supports. Errors are one standard error, grouped by
game. Log loss gains are x1000, plus is better. December had been read many times before, and the studies behind this tried well over 300 variants, so no
number here is a fresh look.

- **College basketball, chance (`grade_every.py`):** the member's copy keeps 0.13 of the model's log-odds. The side never changes. 1,753 finished lines, 55 games: said
  60.8%, won 51.5%, now says 51.5%; gain +31.5 +-10.4 (second file, 1,416 lines: +36.8 +-12.7). A plain coin flip does as well (+31.1), so the chance is honest, not
  informative. 0.13 was fitted on these same days. Held college chances use 0.13 instead of 0.35.
  - One side offered: drawn to what that side pays, as held rows already were. **Not tested:** no one-sided college line has settled.
  - Where another app offers both sides of the same line, that line's chance is used. This is a change to the reviewed rule: as written it gave one prop an Over at one
    app and "Under is the likelier side" at the other on 20 and 14 lines of the two saved boards. Now none.
- **Hockey, college basketball, college football, letter (`grade_every.py`):** the published letter counts what the side pays, min(p, p x payout / standard payout), as the
  new grades already did. It only goes down. A 79.4% Under paid 0.65x read "A+ 3U"; now Lean 0.5U. 461 Underdog hockey lines with their real payout: 738U -> 260U staked,
  -14.0U -> -8.4U. The 478U taken off had returned -1.2% +-3.2, so this is a rule kept straight, not a gain. PrizePicks' standard picks are not touched.
- **College football, stake (`grade_every.py`):** 0.5U at most. Lettered lines won 26 of 81; the 108U taken off on PrizePicks had returned -39.1% +-10.6. Only 9 games.
- **NFL receptions (`grade_every.py`):** a price moved to another line uses spread 0.04 instead of 0.09, at every line (a normal curve from 7 before). A hidden real price was
  read closer on 276 December lines: miss 0.1061 -> 0.0988 in log-odds, +0.0072 +-0.0032. On results no difference (+0.3 +-2.8). The projection uses the same spread, or 13
  of 287 landed across the pick. Underdog's NFL fantasy points move a little with it, because they are read from the receptions.
- **Soccer on PrizePicks, `px-2` (`offer_contracts/expansion_px.py`):** fantasy score and shots assisted keep 0.44 of the log-odds. Side and projection stay; the letter is read
  again, downward only. Before Dec 1 (370 lines) +31.8 +-12.7; Dec 1-20 (638 lines, 132 games) said 61.0%, won 54.4%, now says 55.1%, +17.1 +-8.4. The two stats were picked
  after December was seen by stat. With the live letter rule (PrizePicks' break-even 57.7%) 181 December letters become Leans (they won 57.5% +-3.9) and 78 stay (57.7%
  +-6.6), so the letters do not get better. Units 595.5 -> 363.0, result -11.8U -> -12.3U.

| saved board | rows | letters changed | stakes changed | units | stakes over 0.5U |
|---|---|---|---|---|---|
| college basketball, Dec 23 | 408 | 189 | 170 | 343.9 -> 143.2 | 153 -> 0 |
| college basketball, Dec 22 | 318 | 101 | 90 | 248.4 -> 123.0 | 84 -> 0 |
| hockey, Dec 23 | 544 | 181 | 146 | 419.2 -> 197.2 | 153 -> 13 |
| hockey, Dec 22 | 337 | 90 | 80 | 289.9 -> 161.4 | 100 -> 27 |
| college football, Dec 23 | 2,165 | 12 | 31 | 540.7 -> 485.7 | 31 -> 0 |
| college football, Dec 22 | 2,162 | 13 | 26 | 524.8 -> 479.8 | 26 -> 0 |
| NFL, Dec 23 | 7,082 | 0 | 0 | 3,011.0 -> 3,011.0 | 32 -> 32 |

  No side changed on any board. On the NFL board 172 chances moved, by 0.84 points at most, and 448 projections, by 0.12 at most. CS2, Dota, Valorant, soccer and tennis boards: only the version name.
- **After the check:** two small fixes, college basketball only. A lower line is never shown less likely to go Over than a higher one of the same prop (one-sided lines are drawn to their payout, two-sided ones to even, and one pair on the saved board of Dec 23 read 47.2% at 16.5 beside 48.1% at 17.5; 2 rows of 408 move there, none of 318 the day before, no side, letter or stake). With `std-1` on such a line has no letter, so only its printed chance moves; with `SCOUT_STD_LINE=0` it can turn a D 0.1U into a Lean 0.5U. It is a rule of order, not measured on finished lines. A graded row that is read again is not drawn in a second time (mark `scout.drawn`). The order goes with `SCOUT_CBB_ORDER=0`, both with `SCOUT_CBB_WIDTH=0`. Not proven: the receptions spread was measured on full games only and is also used for first halves and first quarters.
- **What picks see:** `ap-3` is in the member's copy only. Prop of the Day, the bell and alerts do not carry hockey or college rows; the slip generator (`gen-1`) reads them as members see them, so with `ap-3`. A tracked hockey pick now keeps
  the letter and stake the member saw; the model's own stay in `forecast_grade` and `units_model`. `px-2` sits where the soccer rows are made, so Auto-build, Prop of the Day, the bell
  and slip checks read the corrected chance and letter of those two stats.
- **Refused, not built:** the soccer slope for shots, clearances, crosses and shots on target; 0.5U caps for hockey, Dota and college basketball. NBA ideas were never scored.
- **Checked:** the shipped code against the study's formulas on 9,428 finished lines (college 3,169, hockey 1,715, football 83, soccer 1,076, NFL receptions 3,385).
- **Undo:** `SCOUT_CBB_WIDTH=0`, `SCOUT_NEWSPORT_PAID=0` (`SCOUT_NEWSPORT_HONEST=0` for both), `SCOUT_CFB_HALF=0`, `SCOUT_NFL_REC_SPREAD=0`, `EXPANSION_PX2=0`, all on cs2-scout. With the
  first ones at 0 every saved board is ap-2 byte for byte but for the version name, and so are the cards and tracked picks of the hockey and college boards. Since
  `std-1` (above) every sport counts the payout, so hockey and college letters go back only with `SCOUT_LETTER_PAYS=0` and `SCOUT_STD_LINE=0` as well. Scripts: cs2_scout_ops/logs/night_1223/models/build and /skeptic.

## 2026-12-23 - `ap-2`: the new grades read right (`grade_every.py`)

Seen on the live site an hour after ap-1, fixed here:

- **DraftKings tab:** 8,093 NBA lines had no stake. ESPN sends those lines without an offered side; "3+" is now read as an Over and a two-way line as
  both. The line's own offer block goes out unchanged, so it still cannot be added to a slip. The shorter price sets the letter where the side is unnamed.
- **Projection against the pick:** about 2,500 rows on one board. One projection per prop now: our number drawn 80% to the centre the book prices imply, as a typical
  game (half the results above, half below) on low lines. On lines settled Dec 1-22 it missed by less in every sport:

| miss in spreads | lines | our number alone | ap-2 |
|---|---|---|---|
| NBA with prices | 7,920 | 0.876 | 0.849 |
| NFL with prices | 7,722 | 0.876 | 0.785 |
| tennis with prices | 2,860 | 0.648 | 0.613 |
| soccer | 3,542 | 0.834 | 0.802 |
| CS2 | 5,864 | 0.832 | 0.831 |

- **Side of the pick, same lines:** tennis 55.6% -> 56.5% (prices) and 52.3% -> 53.9% (own results), on 3,868 lines; Dota own results 52.6% (981 lines: no better than
  taking every Under, 54.1%); NFL, NBA, CS2, college and hockey unchanged within luck (-0.5 to +0.4 points).
  CORRECTED later on Dec 23: this line first said tennis 58.6% / 56.7% and Dota 64.7%. The test file had counted a game's own result among the player's earlier ones for
  265 Dota and 413 tennis lines (two start times for one game). The live grader reads results before the game only, so no live grade was touched. CS2, LoL and tennis own results alone never earn a letter (they won 49-50%).
- **Held model chances:** where a model's chance and its own projection disagree ("Models differ") both count, so those college rows are Leans again, not B or B+.
- **Card text:** about 3,700 cards said "Stakes remain 0" or "No stake" beside a stake. They now say what the chance is.
- **More props with a real number:** the same player under two spellings ("Dierre Hill" / "Dierre Hill Jr.") shares his results; a half or a quarter, Underdog's NFL
  fantasy points and PrizePicks' two-player lines are read from the full game or both players. NFL lines with no number of their own: 244 -> 54.
- **NBA letters from prices stop at B** in every case.
- **Undo:** as ap-1.

## 2026-12-23 - `ap-1`: a grade and a stake on every line (`grade_every.py`, owner's order)

Owner: "we need to have every single player prop available with a model grade and stake no expectations". Until now a line the sport's own model left
open showed "No grade" and no stake: 14,795 of 18,845 board lines at 08:17Z on Dec 23; 833 more had a side the app does not offer.

- **What members see:** every board line, every app's tab, every price-only line and every card has a side, a chance, a grade and a stake. A line a
  model already grades keeps its number, letter and side; where the model gave it 0U it now shows the owner's table stake.
- **What stays apart:** saved forecasts, Auto-build, Slip Studio, prop of the day, alerts, posts, the pick log and results read the models' own board as
  before. The new rows carry `scout.ga` (nothing picks them) and `scout.ap` (how the chance was made). They sort after the models' own rows.
- **How a chance is made** (one read per prop, so two apps never show opposite sides of one line): the model's own chance where any app has it at this
  line; else book prices with a held model chance beside them; else the held chance pulled toward even; else the projection or average against the line;
  else, with one side offered, the player's own results weighed against the payout; else the sport's usual share.
- **Letters:** the sport's own bands on min(chance, chance x payout / standard payout). A long payout never raises a letter, a short one lowers it.
  **D is new:** the app offers one side only and that side is less likely than not. New NBA letters stop at B.
- **Stakes:** the owner's table, Lean 0.5U, D 0.1U; a payout of 1.5x the standard one or more 0.25U, 3x or more 0.1U.
- **Not graded, on purpose:** started games, players ruled out, unconfirmed start times. A line with neither side offered leaves the board (78).
- **Checked on lines settled Dec 1-22** (weights fitted on games before Dec 1):

| | lines | side won | A | B | C | Lean |
|---|---|---|---|---|---|---|
| NBA, book prices | 6,000 | 54.5% | - | 57.0% of 1,024 | 56.5% of 757 | 53.7% of 3,032 |
| NBA, model + books | 6,000 | 54.1% | - | 57.9% of 1,137 | 54.2% of 792 | 53.3% of 2,884 |
| NBA, own results only | 6,000 | 53.2% | - | 52.2% of 134 | 57.9% of 451 | 52.8% of 5,347 |
| NFL, book prices | 8,160 | 53.1% | 65.2% of 468 | 52.9% of 874 | 51.5% of 1,135 | 53.2% of 4,885 |
| NFL, model + books | 8,160 | 53.9% | 64.3% of 473 | 52.0% of 890 | 52.0% of 1,158 | 52.8% of 4,799 |
| NFL, own results only | 8,160 | 50.7% | - | 60.3% of 554 | 54.0% of 1,105 | 48.3% of 6,219 |
| tennis, Underdog prices | 4,075 | 56.5% | - | - | - | all Leans |
| tennis, own results only | 4,075 | 53.7% | - | - | - | all Leans |
| CS2, own results only | 6,000 | 49.4% | - | - | - | all Leans |

- **Honest limits:** a standard two-pick needs 57.7% (PrizePicks) or 53.5% (Underdog). Most new grades are Leans near a coin flip. NBA B rows and NFL A rows from
  book prices won clearly more; NFL B and C rows (33 games) won no more than Leans. One-sided Overs at the standard payout won 40-44%, which is why they read D.
- **Undo:** `SCOUT_GRADE_EVERY=0` on cs2-scout: the answers are the same objects as before. Scripts: cs2_scout_ops/logs/grade_all_1223.


## 2026-12-23 - LoL `lpf-3` for assists (Gemini's settings, owner's order)

A tie on past lines: "before" is lpf-2 replayed (these lines are from before lpf went live). Scripts: cs2_scout_ops/logs/gem_esports_1222.

- **LoL assists: on** (`lpf-3`: 800 shallower trees). 430 offered lines, 37 series, Oct 17 - Nov 4:
  - with the shipped file's spread: 251 -> 251 of 430, 12 sides change; letters 173/293 -> 177/298; log loss better by 0.0021 [-0.0027, +0.0068];
  - trees and spread refit each month: 250 -> 254 of 430, +0.9 points [-0.7, +2.6].
- **LoL kills: unchanged.** Kills trees, spread and win model equal lpf-2 exactly: 822/1365 before and after. Artifact `3db69614474c`.
- **Fixed with it:** since lpf-2 the LoL card left out the correction, series-win and patch lines, two evidence recorders compared lpf with the wrong
  model, and a failed run right after a release could swap a saved lpf grade for a lol-1f one. All now accept any `lpf-` version.
- **Undo:** `LOL_LPF3=0` (lpf-2 with its own file, `lol/lpf2_model.json.gz`).
- **Not taken from the same work:** CS2 `cm-3`. Kills lost (3498 -> 3457 of 6,446 sides; letters 1707/3001 -> 180/313) and headshots only dropped
  letters that were winning (the 766 lines that would lose theirs had won 445). CS2 keeps its model and tag `db6d46d286`.

## 2026-12-22 · soccer-home-1: home and away in the soccer shots projection (branch `claude/soccer-cal-1222`, NOT deployed)

- **What changes:** full-match soccer Shots at PrizePicks and Underdog, 5+ past games, lines that settle on 90 minutes, in the ten competitions the factor was fitted on (top leagues of Australia, Brazil, England, France, Germany, Italy, Mexico, Spain and the USA, and the Champions League). The projection is multiplied by 1.107 for a home player and by 0.903 for an away player. Chance, 80% range, side and letter are read from that one moved distribution. Until now the model printed the same number home and away.
- **Why:** on 36,703 player matches after Mar 28 (factor fitted only on matches to Mar 28) the shots projection was 0.109 too low at home and 0.122 too high away. With the factor: 0.004 too low and 0.027 too high. Average miss 0.859 -> 0.855.
- **Size of the gain on settled lines: small enough to be chance.** The factor was fitted on matches before Nov 21, the lines are from Nov 21 - Dec 21. Everything against what members saw, after every live correction. Intervals are 95%, whole matches resampled.

| PrizePicks standard two-sided, all soccer props, 330 matches | sides won | letters won | change in the letters' share |
|---|---|---|---|
| today | 2923/5418 (53.9%) | 805/1403 (57.4%) | |
| last-5 term only, no home | 2925/5418 (54.0%) | 817/1416 (57.7%) | +0.3 [-0.1, +0.7] |
| **home and away, as built** | **2929/5418 (54.1%)** | **835/1444 (57.8%)** | **+0.4 [-0.3, +1.2]** |
| home and away without the across-the-line rule | 2937/5418 (54.2%) | 811/1403 (57.8%) | +0.4 [-0.5, +1.3] |

- **The 609 shots lines among them (189 matches):** sides 359 -> 365, letters 229/380 (60.3%) -> 259/421 (61.5%). 50 sides flip and the new side won 28. 81 letters are new (won 50) and 40 go away (won 20).
  - Nov 21-30: sides 118 -> 125 of 212, letters 79/133 -> 92/151. Dec 1-9: 132 -> 134 of 203, 87/133 -> 92/134.
  - **Dec 11-21 did not gain:** 109 -> 106 of 194, 63/114 (55.3%) -> 75/136 (55.1%).
  - **The extra letters are Unders:** Over 31/72 -> 34/71, Under 198/308 -> 225/350. Picks go the other way, Under on 467 -> 425 of 609.
- **The correction as first asked (chance only, weights refitted each day on earlier lines; shots, shots on target and clearances):** without home 2933 sides, letters 798/1370 (58.2%), +0.9 [+0.2, +1.6]; with home 2946 sides, 777/1350 (57.6%), +0.2 [-0.8, +1.2]. Neither is kept, although the first has the best letters' share and the second the most sides. On the built version's own lines (shots, 90 minutes) they are 2924 and 798/1381, 2933 and 789/1366.
  - It leaves the projection where it was, so 5 and 13 lines print an Over with the projection under the line. With every newly contradicting line kept as today, the no-home one is 2928 and 799/1373 (58.2%): not separable from the built one (+0.4 [-0.5, +1.3]), with 36 fewer letters won.
  - It pulls shots and clearances chances toward 50% (log-odds x 0.92 and x 0.75; shots on target x 1.13 away from it) and drops letters, 1403 -> 1370 and 1350: 7 and 28 fewer letters won than today.
  - On all 35,123 rebuilt shots lines after Mar 28 (weights to Mar 28) no-home loses sides, 22,338 -> 22,282, and home gains, 22,475 [+0.1, +0.7 points]. Home is the part that holds up.
- **Over-only shots lines:** Underdog, 78 matches Dec 12-21, letters 36/72 (50.0%) -> 54/97 (55.7%), +5.7 [-2.5, +15.2], with the payout read back from the stored letter (it is not saved); if no line that is a Lean today at 55%+ gains a letter, 46/84 (54.8%). PrizePicks alternates (the site does not show them), 35 matches, 55/91 (60.4%) -> 60/97 (61.9%), +1.4 [-4.1, +7.1].
- **26,136 rebuilt shots lines, Mar 29 - Nov 20 (factor fitted to Mar 28; the lines whose model spread could be worked back): flat.** Sides 16,676 -> 16,685; at 57.7%+ 13,170/19,522 (67.5%) -> 13,833/20,507 (67.5%). Without the across-the-line rule 16,776 and 13,468/19,870 (67.8%), both clear of zero.
  - A second rebuild for the check (own code, raw match boxes, 25,400 player matches in 1,916 matches, line at the .5 nearest the projection, factor fitted to Mar 28) says the same: sides 15,078 -> 15,131, +0.2 [-0.1, +0.5]; at 57.7%+ 8,807/13,496 (65.3%) -> 9,882/15,186 (65.1%), -0.2 [-0.6, +0.3]. Without the rule 15,257, +0.7 [+0.3, +1.1], and 9,319/14,207 (65.6%), +0.3 [-0.2, +0.8].
- **The across-the-line rule:** a line whose better side would newly sit on the other side of the line from its new projection, exactly or at the printed one decimal, keeps today's numbers. Lines printing a side across from their projection: 101 -> 23 of 609 (at one decimal 83 -> 16), none of them new; never an Over with the projection under its line. Its price is the last row of the table and the line above: it keeps 86 lines, 58 Unders at home and 28 Overs away, and 41 letters stand only because of it (won 24). To lift it: `rule=False` in the `move()` call of `sports/soccer_home.py` `apply()`.
  - It reads the line, not the sides an app offers. The first version skipped Over-only lines, so Underdog and PrizePicks printed two projections for the same player and line (7 of 51 last lines). Now 51 of 51 print the same projection and chance.
- **Left as today:** lines at 85%+ before or after the change (every hold stays), under 5 games, first half, lines that settle with extra time, and an offer that does not name the player's club as one of its two teams.
  - Extra-time lines were outside the scope written before any score, but the code only caught that after the first scores. Leaving them out helps the result: on those 43 shots lines the change would have gone from 24 to 20 sides (letters 14/28 -> 15/28), so with them the total is 2925/5418 and 836/1444.
  - Every other competition keeps today's numbers too. National teams often play on neutral ground, where "home" is only a name. The top leagues of Argentina, Belgium, the Netherlands, Portugal, Scotland and Turkey are left out as well, only because neither the fit nor a settled line covers them. To add one: `COMPETITIONS` in `sports/soccer_home.py`.
- **One player can now print two shots projections at two different lines,** because a line left as today keeps the old one: 14 of the 104 player matches whose last lines at both apps are settled (0 today). In 4 of them the PrizePicks side sits across from the projection printed at Underdog. Passes, saves, tackles and dribbles already do that today (all 73 pairs at different lines), because px-1 reads the line.
- **Other stats, by one rule (on all settled lines together, sides and the letters' share must both rise):** shots on target 99/169 (58.6%) -> 120/205 (58.5%) and clearances 77/140 (55.0%) -> 78/143 (54.5%) failed. Passes, saves, tackles and dribbles are px-1's. Crosses, goals and assists got new inputs on Dec 20, so their saved chances are not today's model.
- **Home side:** the order of the two clubs in the offer itself (Underdog home first; PrizePicks from its feed's own home field). It matches ESPN's home flag on every offer of Dec 22 that could be checked: 578 PrizePicks (13 fixtures), 629 Underdog (10 fixtures). No new request.
- **Second check, 2026-12-23** (own replay of every line through the forecast step, the website's row and the Auto-build leg rule): the counts above. Auto-build legs 717/1244 (57.6%) -> 747/1285 (58.1%), +0.5 [-0.4, +1.3]. The check changed three things after seeing these scores: the across-the-line rule on Over-only lines, the same rule at the printed decimal, and the limit to ten competitions. Together they add one PrizePicks letter (834/1443 -> 835/1444) and no side; only the factor itself was fitted blind. Switch off or unset: all 908 forecasts of a real saved board byte for byte as main. On that board the step adds under 0.1 ms per shots line, no memory, and 10 KB to a 1.26 MB file (limit 3.8 MB).
- **On the forecast:** the version name stays `expansion-count-predictive-v1.1`, so px-1, the 85% hold and Pick of the Day keep reading it. `home_side` keeps the side, the factor and the projection and chances from before. Each changed line is issued once more under a new forecast id.
- **Replaces the soccer part of `gemini/all-models-1222`** (`sports/soccer_home_cal.py`, v1.2). As written that one took letters from 805/1403 (57.4%) to 1530/2700 (56.7%), because its new version name switched px-1 and the 85% hold off. Do not merge it beside this one.
- **Off:** `SOCCER_HOME_SIDE=0` on the sports service brings back the old numbers and forecast ids. Working files: cs2_scout_ops/logs/soccer_cal_1222.

## 2026-12-22 · sm3-2: Gemini's residual layer on NBA assists and points, off elsewhere (branch `claude/gem-sports-1222`, NOT deployed)

Gemini's sm3-1 (gemini/sports-sm3-1222, edbf9cd5) was measured against the raw sm-1 chance. Members see that chance after cal-mi-1 (NBA) or pa-1b (NFL), so every
number here compares with the chance, side and letter shown today. Settled PrizePicks + Underdog lines, one per player, game, stat and app; parameters from earlier
days only. Scripts: cs2_scout_ops/logs/gemini_check_1222/sports_fix (m1 - m5, slips, ret, live3).

**On (`SPORTS_SM3_RESIDUAL=1`, sports service), Nov 22 - Dec 21, 194 games, before -> after:**

| | staked letters won | sides won | log loss x1000 |
|---|---|---|---|
| Assists, PrizePicks | 143/300 (47.7%) -> 186/352 (52.8%), +5.2 [+0.7, +9.8] | 451/906 -> 451/900 | -1.5 [-4.0, +1.1] |
| Assists, Underdog | 394/683 (57.7%) -> 391/665 (58.8%), +1.1 [-0.6, +2.8] | 597/1062 -> 590/1056 | -0.4 [-2.6, +1.8] |
| Assists, both | 537/983 (54.6%) -> 577/1017 (56.7%), +2.1 [-0.1, +4.4] | 1048/1968 -> 1041/1956 | -0.9 [-3.1, +1.3] |
| Points, both (Leans, sel-1) | none | 1386/2762 (50.2%) -> 1391/2717 (51.2%), +1.0 [-0.2, +2.2] | -1.3 [-2.2, -0.3] |

- Assists gain in which lines get a letter, not in the side: new letters won 112/195, dropped ones 72/161. Nov 22 - Dec 6: 264/449 -> 278/467. Dec 7 - 21: 273/534 ->
  299/550. 35 -> 36 letters a night.
- Auto-build, same dates: Underdog slips 184/696 -> 184/696, back 1.72 -> 1.78 (+0.06 [-0.19, +0.35]). PrizePicks legs 239/424 (56.4%) -> 263/455 (57.8%), slips
  109/645 -> 107/647, back 0.96 -> 0.80 (-0.16 [-0.46, +0.12]; 6-pick slips 4 -> 1 of 112, the other sizes the same). No gain shown for slips.
- Board saved 2026-12-23 02:15Z: assists letters 25 -> 22 (Underdog 21 -> 19, PrizePicks 4 -> 3); every other stat the same letters.
  - Points Leans on that board: Over 32 -> 24, Under 75 -> 74, no side 82 -> 91 of 189. Favoured side changes on 38 of 189 points lines and 11 of 81 assists lines;
    the chance moves by a median 0.8 (points) and 1.1 (assists) points.

**Off, formulas kept in the code (`sm3_residual.LIVE`), with the layer as first written:**

- Rebounds: letters 720/1218 (59.1%) -> 435/762 (57.1%). Threes: 954/1573 (60.6%) -> 744/1209 (61.5%), log loss worse. Both formulas only shrink the raw chance, a
  weight cal-mi already fits itself.
- NFL, all five stats, Nov 22 - Dec 19: favoured side 2507 -> 2471 of 4793, letters 179/315 (56.8%) -> 42/68; Unders 61% -> 75% of sides. Receptions with sm3 in place of
  pa-1b: 179/315 -> 244/426 (57.3%), the same rate, and Dec 1 - 19 86/154 (55.8%) -> 118/220 (53.6%); refitted day by day its lines at 53.5%+ win 388/743 (52.2%).

**How it is served now:**

- The saved sm-1 forecast no longer changes. The layer feeds cal-mi, and cal-mi's parameters for these two stats are refitted on the sm3 chance by the daily job
  (`cal_mi.json`, `sm3` beside today's numbers). Until the first daily fit: today's live parameters plus a committed difference (`cal_sm3_default.json`); the same
  start fitted on data before Nov 22 and never refitted gives assists 565/997 (56.7%).
- That removes the bugs found in the review: the `+sm3-1` version mark that dropped the minutes projection (446 of 520 lines) and Auto-build results, the double
  correction, raw and sm3 chances mixed in the daily fit, holds that read a shrunk chance, replays that did not reproduce, a changed data version with the switch off.
- Points read this season's average and the last five games played, as the formula was fitted, not the last 82 games across seasons. Alternates use their main line's terms.
- The daily job also compares the layer with the chance it replaces; worse with 95% certainty two days in a row = that stat shows today's chance again
  (`cal_mi_log.jsonl`, "nba:assists sm3-2").
- **Rollback:** `SPORTS_SM3_RESIDUAL=0`: 0 of 16,463 replayed lines differ from today, no refit needed.
- **Grade check page:** letters, sides and results are the ones shown; its average expected chance for these two stats is still worked out without the layer.
- **Known limit:** the replay's book prices are thinner than production's (cal-mi weighs books 0.77 there, 0.92 live), so the live gain may be smaller.


## 2026-12-22 · ungate-1222: no waiting periods; the averaged tennis chance; college football from starts (owner directive; branch `claude/ungate-models-1222`, NOT deployed)

- **Owner, 2026-12-22 (verbatim):** "whatever release gates you have up i need you to GET RID OF THEM ALL". Upgrades that did better on past results go on; the ones that did worse stay off.
- **Tennis, side and chance (`SCOUT_TENNIS_SIDES=c6`, sports service):** singles lines at a standard two-sided price use the average of the live model and the joint model (`tennis-sides-1`). Each forecast carries `px` = `tennis-sides-1:c6` and keeps the live values beside it.
  - Matches that started after the rule was frozen (Dec 17-20), against the numbers members saw: the same 252 props, 143 -> 152 won, +3.6 points, 95% interval +1.7 to +5.7. All props: 153 -> 160 of 266.
  - Before that, week by week on 3,530 props: 57.5% -> 60.2%.
  - No line is taken off the board. Off: `SCOUT_TENNIS_SIDES=shadow` (keeps recording) or `0`.
- **College football, passing and rushing (`SPORTS_CFB_ROLE=1`, sports service, `cfb-role-1`):** the forecast comes from the games a player started, not from every game he appeared in, and its chance is pulled toward 50% (log-odds x 0.46).
  - Why: Luke Moga, 34.5 pass attempts. Five bench games and three starts were averaged to 18.7 and printed Under 96.1%. Now 32.3 and Under 55.8%.
  - 100 settled lines (9 games) used for no setting: log loss 0.950 -> 0.726, better by 0.224, interval 0.106 to 0.372. Lines printed at 80%+ had won 2 of 13. Sides won 27 -> 30 of 74 props.
  - Letters stay at 0 units. The receipt keeps `ns-base-3`; the row carries `shown_model` and the old numbers in `base`; `cfb-role-shown.db` keeps the first chance shown. Off: `SPORTS_CFB_ROLE=0`.
  - **Whole lines, 2026-12-29.** With the college football role model enabled, `cfb-role-cdf-1` uses the same win probabilities as
    the adjacent half lines. The remaining probability is a push. Half lines stay on `cfb-role-1`. The base forecast ID and
    projection are preserved. Revised estimates get a distinct display revision and separate `cfb-role-cdf-shown.db` record
    and remain at 0U. This is a consistency correction. Improved accuracy is unproven. Set `SPORTS_CFB_ROLE_CDF=0` and
    rebuild the sports snapshot to restore the previous integer distribution.
  - Rollback with SPORTS_CFB_ROLE_CDF=0 and rebuild the member snapshot. A cold read without a revised value keeps the original v1 result and identity. Previously published snapshots retain the version actually used.
- **Hockey, first goal scorer and first-period shots (`SPORTS_PROJ_NHLFIRST_1227=1`, `nhl-first-1`; `SPORTS_PROJ_NHL1P_1227=1`, `nhl-shots1p-1`; both services):** two lines that showed only an average now carry a projection. Standard lines, 0 units, set on the row.
  - First goal: ice time times goals a minute, as a share of the 6.2 goals of a game. The listed skaters of a game never add up to more than 100%. The number shown is his chance.
  - First-period shots: ice time times first-period shots a minute. Neither knows the opponent. No request, no file; the games already read for the log.
  - Nov 15 - Dec 26, this very code, rules written down first (`scripts/check_nhl_plays_1227.py`, branch `claude/proj-nhl-study-1227`), 99% intervals. First goal, 6,336 skaters: squared error 0.0392 -> 0.0370 [-0.0028, -0.0015], said 3.79%, came true 3.87%. First-period shots, 5,429 regular skaters: expected number 0.680 -> 0.653 [-0.038, -0.018], lines 0.5 and 1.5 said 27.6%, came true 27.9%. Both chances beat the skater's own record at that line. A richer form had already been looked at on the same weeks.
  - The shots number on the card is the middle game where the expected number lies across the line from the pick. That number is no closer than the average in squared error (-0.003 [-0.016, +0.011]) and closer in absolute error (-0.032 [-0.040, -0.024]). The gain is in the chance.
  - Real lines: the first goal, in the richer form, on 1,146 settled lines of Dec 13-21 said 3.65% and came true 3.66%, and is still no bet: all of them returned -34% [-45, -22]. First-period shots are not proven against settled lines. No better letter than recent games can earn (`workspace_points.PROVEN`, one entry a part), and a prop whose pick would read 60% or more keeps the average (`UNPROVEN_LIMIT`). So does a first period that would say more shots than the whole game.
  - Ice time (57.1% of 182 real lines right, the average 63.2%), plus/minus (66.4%, always Under 67.2%), power-play points and faceoffs failed the same rules and keep the average.
- **College football, rushing and receiving yards (`SPORTS_PROJ_CFBYARDS_1227=1`, both services, `cfb-yards-1`):** full-game rushing yards and receiving yards of players who average 20 or more come from volume times yards a play, with one distribution per player and stat for every app's standard line.
  - The projection is the middle of that distribution; its chance is pulled toward 50% (log-odds x 0.46). Stakes are 0 units, set on the row.
  - Nov 1 - Dec 26, regular players, error against the average shown before: rushing 28.2 instead of 30.2, receiving 23.8 instead of 24.9. Not proven against settled lines, so the letter goes no higher than recent games alone can earn, a Lean (`workspace_points.PROVEN`). Catches, passing yards, passing + rushing yards and rushing + receiving yards keep the average; so does an average under 20. While not proven, a prop whose pick would read 60% or more on any app's standard line keeps the average on every app (`UNPROVEN_LIMIT`). Off: `SPORTS_PROJ_CFBYARDS_1227=0`.
- **College football, touchdowns and periods (`SPORTS_PROJ_CFBTD_1227=1`, `cfb-td-1`; `SPORTS_PROJ_CFBPERIODS_1227=1`, `cfb-span-1`; both services):** anytime touchdown, first touchdown scorer, first-half receiving and rushing touchdowns; first-half rushing yards. Standard lines only, 0 units.
  - Touchdowns: touches times touchdowns a touch, shrunk, against what the opponent allows. The first touchdown is one chance per game, shared out by those expectations: the listed players never add up to more than 100%.
  - Periods: the full-game volume times the usual share of the period. A period never has a higher chance or projection than the whole game. A first-half average under 8 yards stays: there this was no better.
  - Nov 1 - Dec 26, one look, 99% intervals: each had a smaller error than the average shown before, and a better chance than the player's own record at that line. Known gap: an independent check on regular players found first-half rushing yards said 49.1% and came true 44.7%. First-quarter catches (41% and 34%) and first-quarter rushing yards (46.0% and 39.7%) passed too, but that gap is too wide for a number members read: they keep the average. First-half catches and passing, quarter passing and receiving yards, longest plays and kicking failed the same rules and keep the average. Not proven against settled lines, so no better letter than recent games can earn (`workspace_points.PROVEN`, one entry a part). The same 60% limit holds for each prop, and a first-half touchdown line keeps the average where its whole-game line does.
  - Next look, fixed on Dec 27 2026: for first-half catches, quarter and half receiving yards, first-half passing yards, kicking points and extra points the chance without the pull toward 50% looked better, but that was seen afterwards. It is judged once on games from Dec 28 on, when 150 have results (rule in `scripts/study_cfb_plays_1227.py`). Until then they keep the average.
- **NFL touchdowns (`SPORTS_PROJ_TD_1227=1`, both services, `sm-1t`):** anytime touchdown, full game and first half, from the sm-1 workload forecast and the player's touchdowns in his last 20 games, 0 units. Rules and results: `docs/projection-touchdowns-1227.md`. Longest rush (`SPORTS_PROJ_LONGEST_1227`) is in the code and off. A card proves the inputs of these numbers as it does for the quarters and halves.
- **All unproven projections together, Dec 30:** one limit (`workspace_points.UNPROVEN_LIMIT`, 60%) and one letter ceiling (`grade_every._no_better`: what every recent game past the line would earn). Where an app sells only the side our number is against, the row keeps a side and a letter as before, read from the number, and names it: "Model: Under 97.9% · only Over offered". That is for these projections only; every other model's row on such a line stays without a letter. A goblin or demon without a number of its own loses the letter of a withdrawn number.
- **NBA letters:** no change. `NBA_MVLEAN1` stays off: stat by stat it gains 0.2 points or less and takes about 4 in 100 letters away.
- **Unchanged forecasts, different rules around them:** new-sports groups and Dota versions pass or fail on the results they have, with a wider interval for a small sample; the CS2 / LoL slip EV reads earlier versions' results too; CS2 challengers are reviewed every 25 matches.
- **Tests:** files are no longer pinned byte for byte. A CS2 change needs its new version tag written in this file (tests/test_map_weighted.py).

## 2026-12-22 - CS2 `perf-3` (Gemini, owner's order; tag `b446625869`) and its headshot fix (tag `72bb28cfbd`), LoL `lpf-2`

- **perf-3 (145bda31f):** the kills spread goes from 1.457 to 3.500 (Maps 1-2, Maps 1-3), so chances sit closer to 50%. Maps 1-2 are served by cm-2 and Map 1 kept its value, so on the board it moves **Maps 1-3 only**.
- **Kills Maps 1-3, 165 settled props in 17 matches:** no side changes. Log loss 0.7105 -> 0.6957, gain +0.0148 [-0.0047, +0.0349]. Picks at 55%+ go from 97 (49 won) to 32 (16 won): fewer letters, about the same share won.
- **Headshots, fixed here:** a headshot forecast averages over the kills total, and 3.5 there cut that total at 0. Projections rose by about 1 (bias +0.25 -> +1.08) and 18 of 158 settled sides changed, 91 -> 83 right. `perf.HS_KILLS_SPREAD` keeps the real spread (results land 1.45 x sqrt(projection) away). The `hs` numbers of perf-3's spread table were never read by a live headshot chance.
- **lpf-2 (LoL):** the win / loss start values for deaths were the wrong way round. Kills and assists are the only LoL props it serves; their sides hardly move.
- **Replay:** `cs2_scout_ops/logs/ungate_1222/perf3_check.py`. **Rollback:** `SPREAD = SPREAD_PERF2` and `VERSION = "perf-2"` in perf.py.
## 2026-12-22 · Auto-build leg rules, all parts together (branch `claude/slips-models-1222`, NOT deployed). No letter, chance or side change here

One replay of whole slips on past boards with this branch's own code (2 / 3 / 4 / 6 picks, 8 slips a day each, pushes out; rules chosen on Nov 22 - Dec 4, scored on
Dec 5-21). `back` = returned per 1.00 at the FULL payout table, all sizes weighted the same, change paired by day. Scripts: cs2_scout_ops/logs/slips_models_1222/build.

| | before V2 | V2 as released | this branch | change from before V2 |
|---|---|---|---|---|
| NBA Underdog, Nov 22 - Dec 4 | 52/320 | 49/320 | 67/320 | back 1.02 -> 1.59, +0.57 [0.10, 1.13] |
| NBA Underdog, Dec 5-21 | 94/376 | 98/374 | 114/376 | back 1.49 -> 2.08, +0.59 [0.12, 1.05] |
| Default page (CS2 + NBA + NFL) PrizePicks, Dec 5-21 | 84/486 | 77/470 | 80/469 | +0.06 [-0.45, 0.50]: not shown |
| NBA PrizePicks, Dec 5-21 | 59/376 | 52/359 | 57/359 | -0.03 [-0.26, 0.18]: not shown |
| Soccer PrizePicks, Dec 5-21 | 61/317 | 71/302 | 71/302 | +0.54 [-0.39, 1.97]: not shown |
| Tennis Underdog, Dec 5-21 | 79/480 | 91/480 | 96/480 | +0.33 [-0.20, 0.85]: not shown |
| CS2, both apps | - | - | - | same slips |

- The one proven gain is ba-1 (next entry). Underdog pays about 0.82x on those picks, so more slips win but it is not shown to make money.
- The Dec 5-21 dates had been looked at by earlier studies, so they are held out from the choice of rule, not unseen.
- Off switches: SLIP_DROP_C, SLIP_SKIP_MARKETS, SLIP_BOOK_CHECK, SLIP_RANK_C1, SLIP_FILL_EMPTY (each `0`), or SLIP_QUALITY_V2=0 for all four. The ranking has no steady gain
  by itself (Dec 5-21, without -> with: default page 75/474 -> 80/469, NBA Underdog 105/376 -> 114/376, NFL PrizePicks 12/50 -> 12/51); it stays, not proven.
- The fill of an empty build is not in the table and not proven: the replay had 3 NBA PrizePicks builds it could fill, 1 of 24 slips won. It exists so a build with
  enough games is not empty (saved Dec 22 board: NBA PrizePicks 4-picks 0 -> 8 slips), and the slip says so.
- Not added: soccer saves on the skip list (letters 41/81, then 57/114; whole slips 71/302 -> 72/290), ue-1 (Auto-build using the same NBA sides as 0U Leans: ba-1
  already gives assists, rebounds and threes their letter; the only other marked stat, points, stays out through sel-1).

## 2026-12-22 · ba-1 + tennis-live-1222: model switches set where forecasts are made (branch `claude/models-1222`, NOT deployed)

- **Why:** 358006b1 set NBA_ASSISTS_CAL2, SOCCER_GA_PRIOR, TENNIS_POP_SHRINK and TENNIS_THIN_LEAN_CAP in the web process. Forecasts and NBA
  snapshots are made by the sports service, so no line changed. b089d2150 turned the first two and the cap on there (live 2026-12-22 evening). Evidence and scripts: cs2_scout_ops/logs/slips_models_1222/models.
- **ba-1** (`SPORTS_BOOK_AGREES_1222`, on in scout_flags for sports, `0` = rollback; sports/board_view.py): NBA assists / rebounds / threes on Underdog
  keep their letter, stake and slip leg when the books price our side at least as high (n4s-1 made them a 0U Lean).
  - Letters Dec 3-21: 243/461 (52.7%) -> 927/1588 (58.4%), +5.7 pts [2.0, 9.3]. The added ones alone: 684/1127 (60.7%).
  - Return at real payouts, Dec 14-19: 0.80 [0.69, 0.91] -> 0.94 [0.88, 1.01] per letter. More wins, not a profit.
  - Today's board (2026-12-23 01:34Z), through the web's own record: 35 lines Lean 0U -> 10 A (1U), 16 B, 9 C (0.5U); 26 become Auto-build legs. Their
    average payout is 0.81x. The units rule does not read the payout, so an A at 0.69x still shows 1U.
  - 2-pick slips by highest chance, Dec 3-21: 66/219 (30.1%) -> 264/770 (34.3%). PrizePicks and points: no gain, unchanged.
- **Released with c6, not c3** (2026-12-22): both branches measured tennis; on the later letters c6 won 43/75 and c3 21/41, and c6 is the smaller change. The c3 numbers below are kept as measured.
- **tennis-live-1222** (scout_flags; rollback `SCOUT_TENNIS_SIDES=shadow`, `TENNIS_THIN_LEAN_CAP=0`): the c3 win model is served, and a letter
  from under 5 past matches is a Lean. A side with the projection across the line keeps its letter and is no longer unpublished.
  - Sides, matches after Dec 17 13:50Z: 150/268 -> 164/268, +5.2 pts [-1.5, 11.1]; log loss -0.070 [-0.121, -0.017].
  - Letters on those later matches: 34/67 (50.7%) -> 21/41 (51.2%), no visible gain. Pooled with Dec 10-16, which was used to choose c3:
    125/244 -> 136/240, return 0.82 -> 0.98.
  - c3 or c6: c3 was best on the dates used to choose (to Dec 16) and has the best log loss and sides after them. On the later letters alone c6 did
    better (43/75; letter 2-picks 13/37 against 4/19), too few to separate them. `SCOUT_TENNIS_SIDES=c6` is the smaller change.
  - Dropping the "No lean" rule changes the ts-1 protocol and was decided after seeing that those sides win as often as the others.
- **The other three:** TENNIS_POP_SHRINK stays off (worse than c3 on the same rows; letters 50/116). NBA_ASSISTS_CAL2 is on at sports but never reached: cal-mi answers for all 341
  assists quotes on the 2026-12-22 board and cal-tier is next; cal-mi also scores better. The lost ac-2 letters were not losers (289/536, 53.9%, against
  416/779, 53.4%, kept). SOCCER_GA_PRIOR stays on (since Dec 20) with no measured gain: log loss -0.002 [-0.012, 0.007] before, +0.018 [-0.007, 0.042] after.

## 2026-12-21 · ga-1 grade-all: LETTERS ONLY on evidence-only gates, every sport (owner directive; Codex release scope; branch `claude/grade-all-1221`, NOT deployed)

- **Owner, 2026-12-21 (verbatim):** "You may grade any sport, any prop, any market, with any data, at any time. There are no minimum games, sample-size requirements, data thresholds, or other limits. Prior restrictions do not apply. You can change, upgrade, expand, or invent any aspect of grading freely. Nothing is locked."
- **Scope (Codex review, 2026-12-21):** LETTERS ONLY. The directive names grading, not units, stakes, POTD or Auto-build. A gate that held or demoted a letter ONLY because of sample size, minimum games, a walk-forward / calibration / selection outcome, a pass table or a release artifact now shows the model's letter and its own chance (never raised).
- **Stake / eligibility rule:** a row lettered ONLY because a ga-1 gate is open carries the marker `ga` = "ga-1", units 0 (shown and model), stake reason "No stake on this grade.", slip_ok False, and is excluded from Auto-build / Slip Studio pools (slip_quality), POTD, grade alerts, units_all.approved / ranked-first ordering, auto_build_evidence and tracked letters (sports grade_rules.letter_for / marks_of export the base decision; picks.research_grade and slips/pool.guard_reason run on the base rules). A row lettered before is byte-identical (same letter, stake, marks, sanity code). No stake or eligibility switch exists: `SPORTS_STAKE_OPEN`, `LOL_STAKE_OPEN`, `EXPANSION_STAKE_OPEN`, `SPORTS_VALIDATION_OPEN`, `SPORTS_NBA8_OPEN` were removed (no quarter-Kelly, no BANDS stake, no LoL leg change, no NBA 8-stat expansion, no edge/rank un-strip).
- **Mechanism:** each decision is computed twice (gradecore/open_grades.base() closes every gate in a context); a row is "opened" only when the base decision has no letter (or a Lean) and the open one has a letter. Every stake / eligibility path reads the base decision.
- **Master rollback:** `GRADE_ALL_OPEN=0` (both services) gives the 2026-12-20 output exactly (tested per gate). Each gate also has its own `=0` switch; flags join the cache keys they change only when away from their default.
- **Opened (switch, `=0` restores):**
  - NBA/NFL: `SPORTS_SEL1_OPEN` sel-1 (NBA points, NFL rec_yds / rush_att / rush_yds); `SPORTS_THIN_OPEN` sg-2 thin (1–2 games). Zero observations and stale history (>365 d) stay held; `SPORTS_L10_OPEN` l10_contra; `SPORTS_CAP3_NOPRICE_OPEN` cap-3's no-price arm; `SPORTS_CALFB_OPEN` cf-1 identity-prior Leans; `SPORTS_CONTAIN_OPEN` containment pc-1 / daily verdict (owner kill switches SPORTS_CONTAIN_<LG> kept). Quote `x` carries `ga` + `ga0` (the base marks); sanity.json keeps the base code.
  - New sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD): `SCOUT_NEWSPORTS_OPEN` ns-gp-1 letters for a cohort without NS-REL-3 / release artifact / NHL pass table, only after the base status says no letters; stake 0, slip_ok False. The sport's own switch and a paused platform / collector / settlement rule still close it. Works with Codex #485 SCOUT_MODEL_BANDS (an opened row shows its policy letter, no band beside it).
  - Soccer / tennis: `EXPANSION_OPEN` elig-1f (failed 1-4-game tier) and hc-1 B2 (coverage) in the worker post-layer, the expansion-reliability-1 FAILED-cohort arm (the >= 85% tail stays) and the web's failed-tier hold: letter + chance at 0U. NOT opened: elig-1 (0 player games = role/population prior), hc-1 B3 (incomplete read), thin-3 / doubles-1 / tt-cap-1 caps, xrg-1 (always on for opened rows).
  - CS2: `CS2_SEL1_OPEN` sel-1 kills: letter + chance at 0U (letter_containment), never a leg; containment of the sport and the ec-1 calibration hold are not opened.
  - Dota: `SCOUT_DOTA_GRADES_OPEN` dota-gp-1 letters (override "ga-1") only after the owner override / A1 / base status give none; stake 0, slip_ok False.
  - LoL: nothing opened (letters were already shown; the old stake/leg change was dropped).
- **Kept:** sg-1 ratio, sg-2 floor / certain, small_low, rg-1203 role guard, extreme_check rules, ue-1204, cap-3 priced-long arm, n4s-1, pb-1, os-2 / cap-2 one-sided, price age, stale / expired quotes, withdrawn rules, the held NBA/NFL no-chance rule, identity / roster rules, owner kill switches, CS2 Gate C / stand-in / rust caps, 'Lean Over/Under' wording. New keep-guards apply to opened rows only: new sports `member.implausible`, Dota `dota_estimates.ga_implausible`. Research-only form (history-p1, including 0) is never a projection or a letter.
- **Model tags:** no hashed file edited (grader.py, picklog.py, expansion_forecasts.py, learning.py, sports/new_sports/forecast.py / settle.py, dota_forecast_worker.py, sports/ledger_incr.py untouched); sports/expansion_elig.py (reviewed blob) edited and its pin in tests/test_offer_sides_1201.py updated.

## 2026-12-20 · cal-tier-1220: shown chance per grade tier, every sport (owner PDF: "Calibration comes first"; branch `claude/cal-tier-1220`, NOT deployed)

- **What:** gradecore/cal_tier.py maps the chance of the model's side to the chance it actually won. The map is monotone and per sport, with its own table per stat | period where there are 800+ settled lines. Bins sit on the sport's letter cuts; the fit is a weighted pool-adjacent-violators fit with a 30-row prior.
  - It never prints under 50%, so the side never flips and sides won are identical.
  - Letters come from the shown chance by each sport's existing rule. Stakes are never raised.
  - Artifact: `gradecore/cal_tier_1220.json`, sha `708ab9885f8e` (replaces `1162c9567c63`), fitted on all settled lines up to 2026-12-20. Only stat | period keys with 100+ decided rows are served (protocol v3 item 2).
- **Test:** walk-forward, 3 chronological folds. Protocol: cs2_scout_ops/logs/upgrade_1220/cal/PROTOCOL_cal-tier-1220.md (frozen before any result), the v2 amendment (before any fold was scored), and the v3 amendment (written AFTER the v2 results and the release review; it can only remove a pass). v3 drops tennis / soccer rows the expansion-reliability-1 hold withholds on the member board, on the raw chance. A sport passes when all three hold:
  - calibration error is lower pooled and in every fold;
  - log loss is lower, with the game-clustered 95% interval below 0;
  - neither side is worse.
- **Pass, served:**
  - **NBA:** held-out 12,894 lines, 104 games.
    - Shown 58.3% -> 53.7%, won 53.3%. Calibration error 5.0 -> 0.4 pts. Log loss -0.0090 [-0.0142, -0.0042].
    - Lettered 9,592 -> 5,450; letters won 54.6% -> 56.9%.
    - Over/Under: the calibration gap shrank on both sides, but the Over share of letters falls 28.1% -> 25.4% (more Under-heavy).
    - Fitted and tested on the RAW sm-1 chance, standard lines; the hook maps every line type. It was never tested against cal-mi's market blend, because the shown-chance history is not readable.
    - So a cal-mi chance always wins (sports/board_view.calibrated). The map shows only where the raw chance would show (a cal-mi market off).
    - Today's live NBA board is unchanged, because cal-mi is on for all four markets. Counted on the saved 2026-12-20 NBA board read: all 1,874 sm-1 quotes (assists 349, points 556, rebounds 547, threes 422) carry a cal-mi chance, so 0 quotes reach the map. cal-mi returns a chance for every valid quote on an ON market (no market chance -> its S mode), so the map is reached only on an OFF market or with no cal-mi weights file.
    - Not checked: the export has no hold field, so the NBA fit may include rows that printed no chance (price-age, role and other holds).
    - Replacing cal-mi would change the shown side on 46 of 323 pick'em rows today, so it was not built.
- **Fail, not served** (each reachable only through the owner switch below, where noted):
  - **Tennis (v3):** on member-visible rows, held-out 2,555 lines (592 matches): calibration error 1.5 -> 1.2 pts, but log loss -0.0009 [-0.0029, +0.0010] crosses 0 and the last fold is 2.24 vs 2.23 pts. Under v2 it passed only because about 40% of the scored rows are held on the member board (no chance shown). It also fails with only the 85%+ hold applied. Owner switch `tennis`.
  - **CS2:** calibration error 2.6 -> 0.55 pts pooled and log loss better, but the last fold was 2.01 vs 1.90. Owner switch `cs2` (esports_cal hook: board, card, posts, and the record's forward rows).
  - **Soccer (v3):** fold 1 was 4.9 vs 4.1 pts. Owner switch `soccer`.
  - **NFL:** the pa-1b chance is already under-confident; the map raised chances and log loss got worse. No hook; cannot be named by the owner switch.
  - **Dota:** log loss interval crosses 0. No hook; cannot be named.
- **Insufficient, stays raw:** LoL has 39 settled lpf-1 lines.
- **Measured only:** NHL, CBB, CFB and Valorant (no member letters).
- **Net effect with defaults:** no member board changes in any sport today. NBA is under cal-mi; every other sport failed or is insufficient.
- **Tennis / soccer hook guard:** the hook skips rows the reliability hold withholds on the raw chance, and keeps the unmapped chance when the mapped chance would itself trip a hold or withhold a missing side (release review: two Underdog sets_played Unders 64.3% -> 65.9% were newly withheld on the saved Dec 16 board). So the layer never creates a hold.
- **Switches:**
  - `CAL_TIER_1220` is in DEFAULT_ON on both services; Render `0` turns it off everywhere. Unset in tests and scripts, the layer is inert.
  - `CAL_TIER_1220_<SPORT>=0` turns off one sport.
  - With the layer off, every member output is byte-identical to before (tests/test_cal_tier_1220.py, sports/tests/test_cal_tier_1220_sports.py). Status blocks (esports_cal.status, the grading_runtime fingerprint) show the artifact either way.
  - **NBA rollback meaning:** `SPORTS_CAL_MI=0`, or a daily cal-mi refit switching an NBA market off, now shows the tier map on that market instead of the raw chance. A full revert to the raw chance also needs `CAL_TIER_1220_NBA=0`.
  - **Owner override (owner decision):** `CAL_TIER_1220_OWNER_ON=cs2[,soccer][,tennis]` serves a FAILED map. It is off unless set, and it is an exception to the frozen rule "a failed sport stays raw". Only cs2, soccer and tennis can be named (OWNER_OK).
- **Model tag:** no CS2 model-tag change. No hashed file was touched, and this is a display layer after the pick log. Stored forecasts, pick logs, settlement and the PG-04F control stay raw.
- **Board preview (2026-12-20):** cs2_scout_ops/logs/upgrade_1220/cal_preview.md.

## 2026-12-20 · A3 coverage (claude/coverage-1220): tp-props-1, pmod-1, mcol-1, kes-1 - display only, no grading change

No model tag change. Nothing below moves a forecast, chance, side, letter or stake. Each flag is ON by default; `=0` rolls it back.
(Tags pmod-1 / mcol-1, not pm-1 / mc-1: pm-1 is LOL_RECORD_PER_PROP below, mc-1 the sports consensus model.)

- **tp-props-1** (`SCOUT_BOOK_THUNDERPICK`): Thunderpick player kill markets become priced Map 1 rows on the CS2 board's Thunderpick tab.
  - Only the label "Player <nick> - Total Kills Over/Under (Incl. Overtime) - Map N" is read (2,616 of the 64,833 catalogue labels). Headshot, opening, AWP and deaths player markets are skipped under their own reasons and never read as kills.
  - Each row shows Grader's chance at the line and is held under cap-3. Rows have no stake and are not in slips.
  - Map 2/3 are skipped (there is no board scope for them), and maps are never combined.
  - Smoke route: /admin/tp_props.json (counts, skip reasons with label samples).
- **pmod-1** (`SCOUT_PAYOUT_MODIFIERS`): each CS2, LoL, NBA/NFL and extra-book board record carries `payout`, with the line's modifier and each side's own break-even.
  - It is not attached on soccer, tennis, Dota or new-sport boards.
  - PrizePicks goblin, demon and promo get no break-even, because no payout is published.
  - Underdog modified multipliers use the assumed MODIFIER_RULE, labelled "assumed".
  - A line whose chance is withheld shows no edge; a book-tab row's block is rebuilt after its own record or price-age hold is applied.
- **Frozen check of a grading rule on modified payouts (R1):** not shipped. The sample is zero by construction: `server.board_gradable` never grades an Underdog alternate, and `underdog.py` marks every modified line alternate, so no CS2 Underdog modified line is ever logged.
  - Underdog first quotes: 24,397 saved at 1.0x on the picked side, 80 with no multiplier saved (reported separately).
  - A test needs those lines graded in shadow first. Report: cs2_scout_ops/logs/upgrade_1220/a3_modifiers/RESULT.md.
- **mcol-1** (`SCOUT_MARKET_COLUMN`): /api/workspace/market-column for NBA/NFL. It shows:
  - Kalshi/Polymarket implied % at the exact line (bid and ask present, spread 5 pts or less, eligible or seen in the last 15 min), with cap-3.
  - A fair % computed from the books at that exact line only: each book's own no-vig chance, one reading per book family, mean log-odds, 2 or more families, the books named. Pushes are excluded on both sides of the comparison. It is never called Pinnacle.
  - A flag at a gap of 5 pts or more.
- **kes-1** (`SCOUT_KALSHI_ESPORTS_STATS`): admin-only discovery of Kalshi esports player-stat series. It feeds nothing.

## 2026-12-20 · grades-nhl-1220: NHL letter gate nhl-g-1220 (no NHL letters today) + nhl-g1 projection (not live)

- **Gate** `gradecore/nhl_grades.py`, switch `SPORTS_NHL_GRADES` (ON by default, `=0` off). An NHL row gets a letter only when
  its exact cohort (platform, stat, full game, standard, ns-base-3 + artifact `e0ca1d26...`) is in `gradecore/nhl_grades_1220.json`;
  the entry's tested band is the lowest chance that may carry a letter (below it: Lean, 0U). Hook: two delimited
  `grades-nhl-1220` hunks in `gradecore/new_sports_policy.py` (`status`, `grade`); every other cohort keeps the NS-REL-3 path.
- **Test** (protocol frozen in commit 36aab7e5d before scoring, sha `fa610991...`; runner `scripts/nhl_grades_wf_1220.py`;
  evidence `gradecore/reports/nhl_grades_wf_1220.json`): 3,946 props, 44 games, game-days Dec 14-19, last ns-base-3 receipt
  before the start, settled from NHL box scores. Selection Dec 14-16, test Dec 17-19, bands 57% / 60%, pass = test lower bound
  (game-grouped 95%) above 54.2% + selection >= 56% + beats the majority-side rule. **Result: zero markets pass, the table is
  empty, no NHL row changes.** Nearest: PrizePicks shots on goal at 57%+ won 58.3% of 144 [50.8, 65.5]. Underdog cannot pass:
  per-side payouts (often 0.6-0.8x on 0.5 Unders) were not saved with the receipts.
- **nhl-g1** (`sports/new_sports/nhl_proj.py`): TOI x shrunk rate x opponent allowance, goalie saves = shots against x save
  rate, negative binomial. Scored on the same rows; no market shows a win-rate gain over ns-base-3 whose interval excludes 0
  (e.g. PrizePicks hits +3.3 pts [-0.6, +7.4], shots on goal -1.7 [-6.4, +3.0]); Brier lower on 11 of 12 markets (PrizePicks
  points higher; blocked shots equal to 4 decimals). Not wired: the board keeps printing ns-base-3 chances.
- **Review fixes (same day, remove-only, no row changes).** Addendum `gradecore/nhl_grades_protocol_1220_addendum.md` (written
  after scoring; frozen protocol and its pass untouched): a market enters the table only if it passes AND its test half is not
  >= 90% one side, its stated chance is within 5 points of its won rate, and EVERY pre-start revision (8,401 settled rows, not
  only the last) also clears 54.2% game-grouped. The runner now writes the table itself from `passing_L` (CI checks equality),
  stores the receipts folder relative to the ops folder, and adds a settlement cross-check: receipts' own results vs box
  scores, per (game, player, stat): **1,436 of 1,440 match; 4 later corrections, all box +1 (3 shots on goal, 1 blocked
  shots)** (the earlier 1,437 / 3 was off by one). Rerun: every pre-existing evidence field identical apart from `run_at` and
  the folder name; still zero markets admitted. The live model's stated chances run high: PrizePicks shots on goal at 57%+
  stated 64.6%, won 58.3%. Switch visible as `new.nhl_grades` in the sports runtime flags; `=0` rollback tested through
  `member._policy` and `member.regate`.
- **Caveats.** The test half was not fully unseen: Dec 17 is in it, and the proj-1217 study of Dec 15-17 lines was read before
  the freeze. nhl-g1 (evidence only) builds its population as of game-day 10:00 UTC, which can include games after an earlier
  receipt's time, and uses the latest stat correction; the next protocol fixes both and scores every revision as primary.

## 2026-12-20 · valcod-1220: Valorant / CoD settlement rules + NS-REL-3 evaluator + VAL_GRADES / COD_GRADES

Branch `claude/grades-valcod-1220`. **No letter, chance, side or stake moves today**: no Valorant or CoD cohort is near
NS-REL-3's 300 settled offers / 60 events. No CS2, LoL, Dota or other new-sport code path changes; ns-base-3 (forecast.py,
research.MARKETS) and settle.py are not edited, so the model artifact sha and the settle source hashes are unchanged.

- **valcod-settle-1220** (sports/new_sports/valcod_settle.py; the shadow runner's one settle call goes through it). Valorant
  and CoD lines that ns-settle-1 held as `rule_unverified` now settle:
  - `SCOUT_VALCOD_UD_RULES` (default on, `=0` rollback): Underdog Valorant overtime counts. Basis: Underdog's official
    esports scoring page (U1 in research/cs2_accuracy_2y/PLATFORM_RULES.md), "For CS and Valorant, overtime stats ... DO count".
  - `SCOUT_VALCOD_PP_RULES` (default on, `=0` rollback): PrizePicks Maps 1-2 / 1-3 count their named maps only, and Valorant
    overtime counts. PrizePicks publishes no esports page, so this is a **registered assumption**: the same A1 assumption that
    settles PrizePicks Dota, and the CS2 board's practice. Every receipt names the rule and the basis `registered_assumption`.
    Member-visible: member Track results (member.settle_answers) read these receipts, so tracked Valorant / CoD lines that
    were held as unverified now settle.
  - A receipt an overlay rule decided is stamped `settle_overlay = valcod-settle-1220:<sha12>`; others are unchanged.
    Private trials (counts-1, deployment-2, opponent / workload trials, residual challenger, workload recovery) skip stamped
    receipts, so their versions (which hash settle.py) keep meaning what they did.
  - Rollback reaches earlier results: with a platform's switch at `0`, its stamped receipts read as `rule_unverified` in the
    evaluator and leave member Track (set it on worker AND web). Receipts are append-only and stay; the ops side record
    still counts them.
  - Why: the Valorant 46-26 standard record was a biased subset. On 32,918 VLR Maps 1-2 player-series, a line settled only when
    no map 3 was played and neither map went to overtime (46.7% of series, mean 27.6 kills against 29.2 for all series), so
    the scored lines leaned Under by construction. 242 of 318 Valorant and 227 of 241 CoD selected lines were unverified.
- **valcod-release-1220** (sports/new_sports/valcod_release.py): the first producer of NS-REL-3 artifacts. Every 30 min in
  the shadow worker (`SCOUT_VALCOD_RELEASE`, default on; held passes retry after 5 min), each Valorant / CoD
  cohort is scored on its own forward captures (live store + sealed segments), exactly as the frozen protocol says. The
  summary is in ops `valcod_release`, with what is still missing per cohort.
  - Evaluator release rule (constants STREAK_K=3, STREAK_GAP_S=24 h, STREAK_NEW=50, STALE_S=6 h): a cohort's artifact reaches
    the gate folder only after 3 consecutive complete eligible looks, each >= 24 h and >= 50 settled offers after the
    previous counted one; a failing look resets it and removes the file; a gate file older than 6 h authorises nothing.
    This limits letters from one lucky look; it is not a formal repeated-looks correction.
  - Reported, not gated: Brier difference on offers an assumed rule helped settle vs the rest.
- **VAL_GRADES / COD_GRADES** (default on, `=0` rollback): a Valorant / CoD row's policy reads its own cohort's artifact.
  gradecore.new_sports_policy re-derives every threshold, so a letter appears only for a cohort that passes NS-REL-3 on its
  forward record. A failing or missing artifact leaves the row exactly as today ("Model estimate", no letter). The
  protocol verdict says "eligible_for_owner_review"; with the switch on there is no separate owner review of the
  artifact. Members still see the sport only with `SCOUT_NEWSPORT_MEMBER_VALORANT` / `SCOUT_NEWSPORT_MEMBER_COD`.
  `SCOUT_VALCOD_RELEASE=0` also stops letters.

## 2026-12-20 · mw-1 (mlb-wnba-1220): MLB / WNBA shown chance before the seasons (branch claude/mlb-wnba-1220, NOT merged)

- **What:** `sports/new_sports/mlbwnba.py`. On the markets that passed a frozen walk-forward test on the 2026 seasons, the member
  row of a hidden new sport shows mw-1's chance instead of the ns-base-3 receipt's: MLB hits, hits+runs+RBIs, runs, RBIs, home
  runs, pitcher strikeouts, hits allowed; WNBA PRA, P+A, P+R, assists. Every other market keeps ns-base-3. mw-1 = starts-only
  history (spring training / WBC / preseason / All-Star dropped), rate shrunk to the role prior, opposing probable starter
  (hitters) / opposing lineup (pitchers) / opponent allowed per minute (WNBA), MLB park, the frozen ns-base-3 count helpers.
- **Letters:** none. No MLB / WNBA line has been captured, so no market can pass a real-line test; letters stay the runbook's
  ns-gp-1 gate, and a row whose chance mw-1 replaced never keeps a letter, stake or slip (its authority was evaluated on
  ns-base-3's chances). Frozen real-line letter rule: cs2_scout_ops/logs/upgrade_1220/mlb_wnba/PROTOCOL.md (sha 46c4932c).
- **Evidence:** REPORT.md beside the protocol. Test windows MLB 2026-07-01..10-29, WNBA 07-15..11-01; ranked probability score
  vs ns-base-3 with game-grouped CIs, e.g. MLB hits -0.0074 [-0.0089, -0.0059], pitcher strikeouts -0.0254 [-0.0395, -0.0104],
  WNBA PRA -0.0412 [-0.0613, -0.0215]; proxy-line log loss / ECE / side checks held. Projection evidence, not results at lines.
- **Switches:** `SPORTS_MLB` / `SPORTS_WNBA` (default on, `0` = the ns-base-3 rows as before). They never publish a sport:
  tabs stay `SCOUT_NEWSPORT_MEMBER_<SPORT>` (default off) and show only while the snapshot has rows (hidden until lines post).
  The receipt id / model version on each row are unchanged (forecast.base keeps ns-base-3's numbers, forecast.shown_model =
  "mw-1"). No CS2 / LoL / Dota / NBA / NFL code or model tag changes.
- **Serving (review fixes 2026-12-20):** population tables are rebuilt by the member job right after the boards are written,
  only for a sport whose member switch is on and whose board has rows, only when the file is > 6 h old, and only when 1.25x
  the last measured refit fits before `job_deadline` (scheduler kill 90 s - 20 s); one archive open per sport, the row loop and
  the SQLite query stop at the deadline (31 ms past it on the real 2026 MLB store; full refit 4.3 s plain / 11.3 s with the
  archive union forced, this PC), attempt marker written before the refit (cool-down 15 min x 2^(attempts-1), <= 6 h).
  By hand: `python -m sports.new_sports.mlbwnba`. The member build only reads that file (up to 24 h old), reads schedule facts
  once per (event, team), projects SHOWN rows (8 s cap, projections cached 30 min in `<sport>/mw1-proj.json`) and records each
  shown mw-1 chance once in `<sport>/mw1-shown.db` for the later real-line score. Rows whose chance mw-1 replaced are not
  sampled by the published-workload-1 shadow journal (its receipt-equality check).
- **Scope gates (only remove mw-1 rows, never add):** a line outside the tested games (spring training / WBC / preseason by the
  receipt's own event id and start; an opponent that is not a club in the tables, e.g. All-Star) keeps ns-base-3; WNBA All-Star
  games never enter a player's history. **Hitter markets are conditional on starting:** the test scored starts only; on
  regular starters (>= 10 starts in the 14 days before the forecast, defined before computing) the SHOWN hitter markets still
  beat ns-base-3 with every settled appearance counted (hits -0.0048 [-0.0065, -0.0029], H+R+RBI -0.0111 [-0.0149, -0.0072]);
  on all hitters with >= 5 starts, hits and H+R+RBI did not (CI crosses 0; non-start rows +0.05 / +0.09, both models biased
  high there). So an MLB hitter row shows mw-1 only for a regular starter; others keep ns-base-3 (`mw1_not_regular`).
  The gate is a subgroup chosen after the all-hitter result failed and is used only to remove rows; the sensitivity window
  (July-October) never covered the season's first weeks. Consequence: for about the first two weeks of the season (and after
  an injury return) no hitter qualifies, so MLB hitter rows stay ns-base-3 exactly when the tab first opens. WNBA project()
  change (All-Star games out of histories) reproduces the study's WNBA test rows byte for byte (sha256 0e539df4...).
- **Card data:** `forecast.sample` = mw-1's own starts; `forecast.matchup` = opponent / park adjustment, opposing probable
  starter (name, throwing hand), and an MLB hitter's per-game average vs RHP / LHP starters (research only, weight 0: no
  walk-forward test has scored the hand split; it never moves the chance; hands come from the existing roster read, now
  `hydrate=person`). workspace_newsports names the model (`scout.projection_model`) and lists these rows. Hands come only
  from the current active rosters of teams with offers, so early on most past opposing starters have no known hand and the
  split covers few games; no split yet for total bases (not SHOWN) or pitcher strikeouts.

## 2026-12-20 · unpark-0-1220: CS2 correctness holds ON by default + settle-2399658 (owner: "No more shadow tests")

- **CS2_NO_LEGACY** (cs2_holds.no_legacy) is ON by default: an old-pipeline grade made because the performance model failed for a non-transient reason is held like an HLTV blip (board keeps the last grade or hides the line, nothing logged). `CS2_NO_LEGACY=0` rolls back; a blank value keeps it on. Replay of the latest 1,000 saved forecasts (2026-12-19 06:27 to 12-20 00:58 UTC): perf-cm2 935, perf-2 58, perf-2-bo3 7, legacy 0, so no logged line changes today.
- **CS2_NAMESAKE_REFUSE** is ON by default: the server start installs the projection-side namesake refusal (cs2_holds.apply_namesake_switch). `CS2_NAMESAKE_REFUSE=0` rolls back. /admin/namesakes on 2026-12-20: 1 board namesake, team-matched, so 0 refused today.
- **Model tag:** picklog.GRADE_ENV_SWITCHES now lists both defaults as "1". Neither picklog.py nor cs2_holds.py is a hashed file, and an unset switch adds nothing, so **the code-default tag does not move**. Merged on top of the CS2 match context release below: the Linux default tag stays `36b31540b4` (`3983c08dbc` with only scoped N0 active). `=0` on either switch hashes into its own tag. Both holds only withhold rows; they never change a logged grade.
- **settle-2399658** (settle_2399658.py): one-time committed correction of HLTV match 2399658 (map 241953 stored at 24 of 29 rounds, before fix 7f1fe19). It reads HLTV by the match id directly (hltv._player_ids + _series_rows, as settle_totals does), because picklog.scope_result no longer re-finds these BO3.gg-slug picks (read-only /admin/settlement_audit dry run 2026-12-20: "no HLTV match of these teams within 3 h" on all 4 sampled ids). Identity check: HLTV map 1 must equal the stored settlement's map 1. Maps 1-2 lines only; waits/blips retried, never a void; compare-and-set writes; each write appended to settlement_corrections.jsonl (old + new) and to the row's result (`recheck_2399658`); the stored result keeps the settlement's shape (actual_maps = map names, identity `hltv id`, which forecast_feedback/cs2_rounds accepts). Runs once from the live server start (180 s after boot, retries every 30 min up to a day), then a marker next to picks.db; never sealed on a run that wrote nothing while rows were skipped or still waiting. Review replay 2026-12-20 on the 91 production rows with HLTV's per-map numbers (/admin/hltv_maps): 86 fixed, 5 same, 0 retry, 0 skip, 9 flips exactly as below; learning's settlement audit and pending-corrections check both empty afterwards. `SCOUT_SETTLE_2399658=0` prevents the run (not an undo: the old values are in the corrections file). Report: /admin/settle_2399658.json. Expected from read-only prod pages: 91 settled picks on the match, about 86 corrected, 9 outcome flips (7 loss to win: Djon8 kills x5, flouzer kills x2; 2 win to loss: tronic kills Less 30.5 x2); staked flips: 5105, 5338, 5360, 5988 loss to win, 5145 win to loss. The job does not re-apply the reschedule window (_timed): the original settlement already passed it.

## 2026-12-20 · unpark-1220: six parked switches on by default (owner: "No more shadow tests")

No model tag change: no forecast, chance, letter or side moves. Each switch is read with default ON; `=0` (or false / off / no) is the rollback.

- `LOL_RECORD_PER_PROP=0` - pm-1: the member LoL record counts one result per player / stat / maps in each series (about 1,068 picks at 54.9% -> about 400 at about 51.2%, same results, each prop once). A learning.json without the pm-1 block still reads the line cohort.
- `AUTOBUILD_POOL_AGE_LOL=0` - Auto-build leaves out LoL legs whose quote was not re-read within 15 minutes (the same rule LoL check_leg / Track applies).
- `SCOUT_AUDIT1215_LOLDAY=0` - audit-1215 #73: an upcoming LoL Esports match listed across 00:00 UTC links to the adjacent day's Leaguepedia series (same two teams, within 3 h).
- `SLIP_RESEARCH_PUSH=0` - sp-1: an untyped NBA / NFL slip leg takes its push chance off rank_p and the all-hit chance (replay on the 2026-12-20 boards, scripts/replay_research_push.py: NBA 79 / NFL 48 pool legs, none with a push chance, 0 of 32 slips changed).
- `PP_OPEN_LINK=0` (both services) - "Open in PrizePicks" (pre-filled lineup) and "Open Underdog" (line market screen) on checked slips; owner-tested 2026-10-28 / 10-29.
- `SCOUT_ONESIDED_STAKE_RULE=0` - os-3 (section below): a one-sided stake follows payout_cover(). Goblin / demon picks and Underdog picks at a modified or unconfirmed multiplier have no published payout, so they carry no stake (the row keeps its side, chance and letter and names the reason). 2026-12-20 boards: 0 positive stakes removed.

## 2026-12-20 · unpark-2: sports switches LIVE by default (owner: "No more shadow tests. I want actual results.")

Branch `claude/unpark-2-1220`. Each switch below (except mvlean-1, dropped) is ON with no Render env value; an explicit `0` / `false` / `no` / `off`
rolls it back on the next worker run / board build. No CS2, LoL or Dota code changes. The sm-1 artifacts are unchanged.

- **NBA_MVLEAN1** (mvlean-1): DROPPED, stays default OFF (review 2026-12-20). The audit_1121 F03 holdout gain (+0.60 pt,
  2113-1824 vs 2218-1961) came from NBA points: 216 of the 257 demoted rows. sel-1 already shows NBA points as Lean, so on
  the stats that still carry letters it moved 41 of 2,658 holdout rows (rebounds 35, assists 6, threes 0) for +0.12 pt
  (54.23% -> 54.35%) - no evidence of gain. Main's activation rule is unchanged (NBA_MVLEAN1_FROM unset = never relabel).
- **SPORTS_FIX_PRIOR_GAMES** (#9) and **SPORTS_FIX_PROJ_MEAN** (#10) above, **SPORTS_FIX_POS_ORDER** and
  **SPORTS_FIX_CRAWL_RETRY** (audit 2026-11-28) above: correctness fixes, now ON.
- **SPORTS_NFL_SNAPS_KEEP** (sk-1): a failed optional nflverse download reads the last saved copy instead of reloading
  the season without snaps.
- **SPORTS_ATTACH_IDENTITY** (ai-1): a forecast made for an older offer revision is attached only when game and player
  are the same, so a re-linked projection never keeps another player's letter.
- **SPORTS_POOL_BOARD_MODEL** (bm-1): the member slip pool takes the forecast the board shows. `scripts/replay_pool_bm1.py`
  (production store, scout-sports-api Shell) was not run for this change.
- **SPORTS_SETTLE_CURRENT_REVISION**: each offer settles only under its current revision's game (moved 0 of 0 when measured).
- **SPORTS_AUDIT1215_INPUTS_HEAL**: a lost saved-inputs row is healed so its forecast gets a PMF again.
- **SPORTS_MARKS_RETAIN** (mr-1, cherry-picked from `claude/marks-read-retain-1202`): a transient `grade_marks.json`
  read failure keeps the last verified marks (and, new here, the cw-1204 withholding marks) for at most 25 min instead of
  dropping to `{}`; Track answers a retry while a shown letter cannot be verified.


## 2026-12-20 · CS2 match context and exposure

Linux default tag changes from `3fb51dd470` to `36b31540b4`, or from `d8e6aa621b` to `3983c08dbc` with only scoped N0 active. The tag includes cs2_match_context.py and both settings below. Keep old receipts under their original tag.

- `CS2_MATCH_CONTEXT=0` rolls back the two-map opponent penalty correction. Competitive series prices ease a large penalty by up to two kills. Headshots follow the revised distribution. The player prop line is not an input to the change.
- `CS2_CAP_ELIGIBLE_ONLY=0` rolls back exposure allocation. Held legs cannot consume a team slot. All ten players leaning the same way on two-map kills places related same-direction exposure at zero for the affected app.
- The 1220 test reverses the exact source changes before replaying the 1217 and earlier checks. A 287-offer affected sample reproduced 147 kills and 140 headshot forecasts. Correct directions changed from 81 to 87 and 85 to 85 respectively. Selection by affected pages and uncertainty across series preclude profit claims.

## 2026-12-17 · CS2 roster rank integrity

The Linux default tag moves from `8764d0528c` to `3fb51dd470`. With only scoped N0 active it moves from `aaca854940` to `d8e6aa621b`. Other production switch combinations retain separate identities. The rating order requires a finite positive player rating and exactly four finite positive teammate ratings. An oversized or incomplete group keeps every raw rating and receives the existing unconfirmed role with no adjustment. An invalid rating cannot trigger the star calculation. IGL overrides, letter bands, caps, switch values and saved forecasts are unchanged. A new tag requeues open lines and requires new version-specific evidence. The integrity test verifies the updated bytes, reconstructs the previous grader and repeats the 1215 checks.

## 2026-12-15 · CS2 source checks and replay parity

At the code defaults the Linux model tag changes from `b0560d95c5` to `8764d0528c`. With only the scoped N0 setting active it changes from `3f4e5394c8` to `aaca854940`. The code fingerprint moves even when the experiments below are disabled. Actual deployed switches are recorded separately. The prior source is commit `4297647d5c39b557900357212341e8787c171b9d`. The digest manifest in `tests/cs2_checked_inputs_1215.json` binds every changed input reader and the preimages used by the integration checks.

For 550 distinct archived input records, both implementations reproduced all 550 saved Over probabilities to within 0.00001. Exactly one output object changed, `value`. The diagnostic fair line is now the projected total, removing a duplicated half-unit adjustment. Half-line thresholds use the relevant margins or headshot distribution. This is a replay consistency check. It does not measure accuracy on future matches.

The five input experiments default to off and have independent version identities.

- `CS2_HLTV_PERF_PARTIAL_1215` excludes known incomplete round histories from the performance inputs.
- `CS2_HLTV_MAP_PARTIAL_1215` isolates incomplete map histories in map calculations.
- `CS2_HLTV_DATE_CUTOFF_1215` rejects unavailable history dates when establishing a cutoff.
- `CS2_HLTV_SEARCH_TEAM_1215` tightens team evidence for matching a player.
- `CS2_HLTV_CM2_PARTIAL_1215` uses a separate checked table for CM-2. Build that table first and verify its policy, source date and immutable ID. The experiment cannot borrow the baseline table or overwrite a historical replay.

Keep each trial paired with the same offered line, side, event, period, observation time and settlement rules. Report lost coverage and test role, map, side and source subgroups. Roll a trial back by setting its flag to 0, restarting and checking the selected table ID and tag. Retain historical rows and version-specific tables. To roll back the reader and diagnostic changes together, redeploy the prior commit. Do not rewrite saved decisions or manually resolve unsettled matches with incomplete identity or result evidence.

## 2026-12-15 · CS2 verified history and settlement identity

- The prior default tag was `ecfd065ea4`. With the new input reader, the Linux tag at code defaults is `b0560d95c5`. With only `CS2_N0_KEEP_2400942_1215=1` active it is `3f4e5394c8`. Both include the complete `perf_n0_2400942.py` dependency. Other grade switches and map weighting retain their own versioning.
- The Render entry point chooses the scoped setting before the model loads, only against the known baseline or its verified successor. See [CS2 history evidence and rollback](docs/cs2-n0-2400942-1215.md). The wider resume switch remains off. Setting the scoped switch to 0 and restarting returns to the original history source. The old version remains available at 86cdec2024.
- The only permitted reason for carrying a previous verdict is the documented rank transition on match 2400942. Other losses still refuse the refresh. The ledger stores the input revision separately. No letter cut, stake scale, or fitted coefficient changed.
- Indexed export counts preserve IDs and holes. [Cross-book rule checks](docs/cs2-policy-holds-1215.md) protect open partial forfeits, including during later roster or date checks. Verified outcomes at another book cannot supply a missing result. Corrections to training history are appended as revisions.
- [Reviewed changes](tests/cs2_identity_1215_frozen_edits.json) reconstruct 16 input-reader, 17 pick log and 9 learning edits on top of the existing frozen history. The executable tag tests use the same ordered files as the forecast writer. Prior settlement, earlier model and dependency checks all continue to run.

## rvs-1 — NFL rush attempts = team rush volume x player share, prospective SHADOW (branch claude/nfl-rush-vol-share-1214; draft PR, NOT deployed; NO model tag change, NO member output)

- **What**: `sports/model/rvs1.py`, registered in `sports/research/REGISTER.md` A16 before the artifact was fitted. E[carries] = team carries expected in this game (frozen Poisson log-linear: recent EW team carries and plays, carries the opponent allowed, home, spread / implied total when a game line is stored; no line -> separately fitted no-line coefficients + flag `line_missing`) x the back's share (rotation shares on the games he appeared in; a definite-Out rotation back's share is redistributed: rho 0.55 to the remaining rotation backs in proportion to their shares, blended with the team's own games without him, capped at 0.857, the rest unassigned). PMF = negative binomial (alpha 0.30) on the sm-1 0..50 grid.
- **Artifact**: `sports/model/artifacts/rvs1_nfl.json` sha `8d9dbe8c8d8ae108`, fitted on packaged ds-1 box scores only, cutoff 2026-10-23T00:00:00Z. The prop line is never an input. Training game lines are nflverse closing lines.
- **Availability**: archive rows with observed_at <= the forecast time only, judged by `availability.ruling`; raw ESPN game number join (PR #335). No league-report read within 24 h and no lineup flags = UNKNOWN (own share, flagged, no redistribution), never "everyone healthy".
- **Recorder** (`SPORTS_SHADOW_RVS1`, default OFF since storage-diet-1221, `1` = on): inside the forward job after sm-1 wrote rush_att. One row per PrizePicks / Underdog rush_att offer with a stored sm-1 forecast, in `shadow.db` `rvs1_rows` (append-only triggers), pregame by wall clock only, abstentions stored with `candidate` NULL and a `missing` reason. Each run's rows are sealed as one batch in `rvs1_seals` (contract digest), one log line without player info. Forward protocol `rvs-1-rush-att-dec14-v1`. Probabilities are raw research values (`raw_baseline_over` / `raw_candidate_over`); no as-shown baseline is claimed.
- **Serving switch**: NOT built (see the PR). sm-1 forecasts, saved inputs and every board file are byte-identical with the recorder off, on, or raising (`sports/tests/test_rvs1.py`).
- **Limits**: QB scrambles and kneel-downs are inside team carries and not separated; ESPN-box replays have no snap counts; the Dec 13 replay is a seen case, not evidence, and it did not catch the misses: Monangai 7.8 before Swift's Out was observed (below sm-1's 11.4) and 12.1 after it (82% Under 18.5; actual 21); Taylor 13.2 at his saved forecast time, 16.6 once McGowan's ruling counted (first observed Dec 12 17:41Z; actual 31); Hubbard 21.4 (actual 31). Team volume was 27.7 / 28.7 / 27.0 against 31 / 44 / 42 actual: the Taylor and Hubbard misses are team-volume misses the model does not see. Every replay row is `line_missing` (no timestamped pregame game line at hand).
- **Cost / storage**: 0.04 s added per run on the test fixture (4 offers); 0.08 s for 84 backs against a 41,800-row archive (workstation). About 2.8 KB per stored row, rows only when the content changes, at most 2,000 per run and 100,000 in total (`SPORTS_RVS1_MAX_ROWS`), own 2 s lock wait. Stamped in `_run.shadow_s.nfl_rvs1`.
- **CLI**: `python -m sports.model.rvs1 status | compare | export --since <iso> | fit <history.db>`.

## ts-1 — tennis small-sample chances shrunk to the tour population (branch claude/tennis-sample-1210; PR only, NOT deployed; DEFAULT OFF)

- **What:** tennis finite-score count lines (games / sets won / played, tie-breaks, set-1 games) with 5+ past matches printed
  the player's own raw frequency (one uniform pseudo-match: 10 of 10 matches with a set won -> 97.0% A+ 3U). ts-1 uses the
  existing tp-shrink-1 pmf `(count_k + 40 * pop_k) / (n + 40)` (`expansion_thin_tennis.SHRINK_POP`) for forecasts made at or
  after `TENNIS_SAMPLE_FROM_DEFAULT = "2026-12-11T00:00:00Z"` (env `TENNIS_SAMPLE_FROM` overrides) when `TENNIS_SAMPLE=1`.
  Letters come from the unchanged policy on the new chance; ua-1 stakes follow the letter. Record tag: forecast
  `pop_shrink.version = "ts-1"`.
- **Evidence (pre-registered, frozen e58dbfa1 before scoring; `sports/research/TENNIS_SAMPLE_1210.md`):** real offered
  lines, one per prop, train Nov 18-30 (1,979 props / 359 matches) fixed K = 40; holdout Dec 1-9 (1,571 / 293):
  Brier 0.2492 -> 0.2363 (match CI -0.019..-0.006), every graded prop 57.5% -> 60.2% (+2.7, CI +0.6..+4.7), non-Lean
  letters 55.1% (827) -> 60.9% (1,106) / 61.4% (844) under two ASSUMED Underdog break-even bounds - the frozen bar passed.
  Post-hoc, at REAL Underdog multipliers (snap_1128, Nov 17-28, 315 props / 68 matches): ts-1 letters 44.1% (102) vs live
  52.8% (176), -8.7 pts (CI -18.0..+1.1). Letter selection is not shown at real payouts -> **default OFF** (owner call to
  turn on). Real-payout holdout check (frozen 6b32e669, TENNIS_SAMPLE_1210.md section 6): only 128 holdout Underdog props /
  29 matches / 2 full days have real multipliers anywhere readable (no route exports prod quotes.db) - below the frozen
  sufficiency rule (150 matches, 100 live letters, 3 days) -> not scored, **stays OFF**. Candidate (a) (stake cap under N matches) FAILED and is not implemented.
- **Watch (if turned on):** four stats go (nearly) one-sided on holdout (set-1 games won 97% Over, sets won 100% Over, sets
  played 2% Over, tie-breaks 0% Over); full-match games played fell 51.7% -> 47.1% on holdout. Board preview (15:27Z Dec 10,
  87 graded member lines, real multipliers): A+ 17 -> 4, non-Lean letters 38 -> 28, every prop still a letter or Lean.
- **Switch:** `TENNIS_SAMPLE=1` on the sports worker turns it on; unset / `0` = byte-identical forecasts to the previous
  release. Stored rows made before FROM never change (settled props keep them), but publish re-forecasts every open
  offer each run, so offers still open at FROM get a new ts-1 forecast (new id) and the board shows ts-1 for them.
  With `TENNIS_SAMPLE=1` set in a test process after FROM, tests failed on their old env lists (2 files / 17 cases at a
  real-clock FROM; 4 files / 22 cases with FROM before the fixtures' clocks - TENNIS_SAMPLE_1210.md); the five expansion
  test files that clear tennis flags now clear `TENNIS_SAMPLE` / `TENNIS_SAMPLE_FROM` too.
- **tpay-1 (record only, same branch):** each new tennis forecast saves `offered_payout` (the graded side's real multiplier,
  both sides' multipliers, the platform's line type, the break-even graded against) on the row publish() saves - never in
  make_forecast's output or the id, left out of the board publication: ids, letters, stakes, sides and the board are
  byte-identical. The admin export
  (`/api/sports/admin/expansion/results`) returns it with `offer_revision`. Purpose: a forward test of ts-1 letters at
  real payouts. Rollback `TENNIS_PAYOUT_CAPTURE=0`.

## combined-1204 status — containment vs projection (branch claude/combined-1204; NOT deployed)

- **Containment (display / eligibility only, no model tag change):** ue-1204, cw-1204, cw-1204b (NFL / NBA, below) and
  elig-1 / hc-1 / ir-1 / elig-1s / elig-1d / elig-1f / xrg-1 / elig-1p / elig-1c / ecw-1 (soccer / tennis, below). They hold
  or hide printed numbers; none changes a projection, a stored forecast, a calibration or a chance any model computes.
- **Policy pass (owner correction 3, 2026-12-04; evidence per rule: `cs2_scout_ops/logs/combined_1204/POLICY_EVIDENCE.md`):**
  every hold / stake / letter rule is classed as (i) a confirmed data defect (0 matched games, coverage gap, incomplete read,
  ingestion ramp, gated identity link), (ii) a model-validity rule backed by a registered result (ue-1204's P0-P2; a thin
  tier that FAILED its registered walk-forward; the registered 0U stake rules), or (iii) no tested basis. Class (iii) ships
  DEFAULT OFF with the code kept: **xrg-1** (`EXPANSION_RATIO_GUARD`, now default 0 on both services) and elig-1f's
  close / untested / missing-tier arm (**`EXPANSION_ELIG_UNPASSED_THIN`**, new, default 0 on both services). Display
  withholding on rows held by live rules (cw-1204 / cw-1204b / ecw-1) stays on.
- **Projection progress:** none in this release. ro-1 (below) is a shadow capture of role / lineup / injury inputs for a later
  pre-registered challenger (A15 draft); it changes no member output. The NFL / NBA / soccer / tennis projections and the
  >= 85% band misses are still open projection work.
- **Receipts (owner correction 2, 2026-12-04):** withholding applies to CURRENT recommendations only (board, cards, Compare,
  alerts, Auto-build, draft slip legs). A tracked receipt keeps the chance stored when it was tracked, shown as "Model
  estimate when tracked" (`workspace_store.RECEIPT_CHANCE_LABEL`, My Picks on the hub / v3 / preview workspace and the
  classic sports My picks). No withhold code reads or rewrites a stored receipt.
- **Hold reason text, 'certain' (sg-2 code, final review finding 4):** a withheld row prints its hold reason (the card's
  "Grader shows no chance on this line." + reason, the hold chip tooltip). sg-2's `certain` reason read "Held: the forecast
  puts 100% on one side (degenerate distribution)" - the model's own chance in the text. It now reads "Held: the forecast
  puts all its weight on one side (degenerate distribution)" (`sports/board_view.SANITY_TEXT`). Text only: the hold code,
  the rule (`CERTAIN_P`), the stored forecast and stored receipts are unchanged. The only percents left in Sports hold
  reasons are rule thresholds (ratio_low / small_low "under 25% of the line") and ue-1204's book price ("books price Over
  near N%"); `sports/tests/test_sanity_sg2.py` pins that. extreme_check's withheld-text scan no longer exempts a hold
  reason that is not one of those (ops edit, backup `extreme_check.py.bak_1204_final`).

## fm-team-1204 — FotMob team-name join repaired for Bayern München / Mainz 05 / Hamburger SV / 1. FC Köln (data repair, combined-1204 accuracy pass; NO model tag change, NOT deployed)

- **Defect (confirmed, data):** `sports/expansion_soccer_detail.resolve_match` joins a FotMob match to the ESPN match only
  when each FotMob team name equals ESPN's name / short_name / abbreviation (or a `TEAM_ALIASES` entry). FotMob 9823
  'Bayern München', 9905 'Mainz 05', 9790 'Hamburger SV' and 8722 '1. FC Köln' equal none of ESPN 132 'Bayern Munich',
  2950 'Mainz', 127 'Hamburg SV', 122 'FC Cologne', so EVERY match of these clubs was skipped and stamped checked: neither
  side got FotMob rows (passes, crosses, dribbles, tackles, clearances, minutes, touches, xG/xA, chances created and the
  fantasy components). Live cards 2026-12-04: Olise and Kim 0 FotMob games (Olise 10 ESPN games); the Paderborn FotMob
  series (Obermair / Marino / Scheller, 9 games) lacks exactly ESPN 401884755 (v HSV, 10-24) and 401884812 (at Mainz,
  08-29), which Noll's ESPN series has. Not a high-probability judgement: a missing-games identity defect.
- **Fix:** four exact, FotMob-id-keyed `TEAM_ALIASES` entries (id AND listed name must both match). Each checked against one
  fixture in both feeds (FotMob listing + matchDetails header from `soccer_grades_1120/stats/raw/fotmob`, ESPN from the
  audit_1121 cache): Mainz 1-2 Bayern 2026-11-07 14:30Z (ESPN 401884740 / FotMob 5881220); Mainz 0-0 Paderborn 08-29
  13:30Z (401884812 / 5881149); Paderborn 1-0 HSV 10-24 13:30Z (401884755 / 5881203); Köln 3-2 Hoffenheim 08-29 13:30Z
  (401884810 / 5881147). Every other gate is unchanged (same competition, kick-off within 2 h, both sides distinct ESPN
  participants, unique match, final score equal, exact roster name). No fuzzy matching, no threshold, no cap. The 9823
  alias also joins Bayern's `uefa.champions` details (a sg-scope forecast input; UCL ESPN name is also 'Bayern Munich',
  2026-10-21 Arsenal v Bayern: ESPN 401915312 / FotMob 6106238). Other clubs whose names differ (predicted in esp.1 / ita.1
  / fra.1 / usa.1 / mex.1 / aus.1 / UCL: Bodø/Glimt, Viking, Inter, ...) are NOT aliased here: each needs its own fixture
  check.
- **Backfill / grade effect (expected, not measured: FotMob is not fetched locally):** no store rewrite. The skipped matches
  were stamped checked, so they come due again on the collector's existing 24 h recheck (one FotMob date per run; the
  state file keeps stamps 100 days). The backfill is NOT prioritised: unlike the Athletico alias (c26429f5), these clubs
  are not added to `repair_match`, so they wait their turn in the ordinary rotation. Rows are appended as new
  observations; raw forecasts and as-shown receipts are untouched. ir-1 declares no ramp (ger.1 already has FotMob rows).
  Rows that move: FotMob-stat and fantasy rows of players of these four clubs and of their opponents in those matches. Live
  main 2026-12-04: Olise passes 59.5 / crosses 5.5 / dribbles 6 / fantasy 29.5 and Kim fantasy 9.5 / clearances 4.5 print
  Lean 0.5U "under 5 past games" (0 games, no hold on live); on this branch those 0-game rows are elig-1 holds. Obermair /
  Marino / Scheller go from 9 to up to 11 games. Bayern `uefa.champions` details join only where the opponent's FotMob name
  also resolves (e.g. not Bodø/Glimt or Viking until those are verified). During the backfill a player with 1-4 FotMob
  games against 5+ stored games is held by hc-1 (Lean 0U); a player refilled to 5-9 games gets the model letter from that
  partial history (no hold applies there). Acceptance check after deploy: Obermair's FotMob series gains ESPN 401884755
  and 401884812. No frozen-file pin changed (`sports/expansion_soccer_detail.py` is not pinned). Replay check: the real
  FotMob listing rows and matchDetails headers of the four fixtures (raw files) all resolve, and the real 5881220 detail
  yields Olise's 13 FotMob stats (passes 64, crosses 13, dribbles 13).
- **Rollback:** code revert of the four entries (no env flag). FotMob rows already stored for those matches stay in the store
  after a revert (they are correct rows of the right match); they are not deleted by a revert.
- **Also affects sg-squads (final review nit 5):** `sports/expansion_squads._fotmob_team` joins the fixture through
  `resolve_match`, so for these four clubs it now returns their FotMob team id (e.g. Mainz v Bayern, where neither FotMob
  name matched and the one-exact-side fallback could not apply). Effect: an offered player of these clubs that ESPN's
  roster leaves out can now get a FotMob squad link (`fotmob_squad_shirt_dob` -> ESPN id, or `fotmob_squad` -> population
  prior at 0U). Same identity standard (competition, kick-off, both sides, exact squad name); expected, not measured.
- **Tests:** `sports/tests/test_soccer_detail_team_alias_1204.py` (fails on the previous code: 6 of 16; plus the
  `_fotmob_team` case, 17 tests).
- **esp.1 extension (2026-12-04, trace wf_7968dfbe-5c2, confirmed data defect):** FotMob 9866 'Deportivo Alavés' (ESPN 96
  'Alavés' / ALA) and 9783 'Deportivo A Coruña' (ESPN 90 'Deportivo' / DEP) equal no ESPN name either, so every match of
  these 2 of the 20 LaLiga clubs was skipped (live: Ángel Pérez attempted_dribbles U3.0 97.6% / shots_assisted U1.5 91.2%
  came from the 0-game role prior while his unjoined FotMob history sits at the line; this branch already holds both rows).
  Two entries in the same style, each checked in both feeds (same kick-off, same score): Barcelona 6-1 Alavés 2026-10-31
  20:00Z (ESPN 401882822 / FotMob 5868115) and Deportivo 2-1 Osasuna 2026-11-02 20:00Z (ESPN 401882824 / FotMob 5868113),
  from the raw FotMob listing + matchDetails and the ESPN summary cache. Last season's API listing spelled the club
  'Deportivo Alaves' (no accent); that spelling is NOT listed (not on the current page; the exact-name gate keeps it out).
- **R7 page names (acceptance blocker 5, closed):** main's R7 reads `/leagues/<id>/fixtures` pages (`expansion_fotmob`; the
  bare URL 308-redirects to `/fixtures/<slug>`, which requests follows). Fetched live 2026-12-04 and run through
  `extract_league` / `extract_match`: the page `name` of all six aliased clubs (9823 'Bayern München', 9905 'Mainz 05',
  9790 'Hamburger SV', 8722 '1. FC Köln', 9866 'Deportivo Alavés', 9783 'Deportivo A Coruña') equals the alias spelling,
  in the league page rows and in the `/match/<id>` page header (5881220, 5868115, 5868113); all six verified fixtures
  appear on the pages with the same kick-off and score. No extra spelling needed. Tests +8 (25 in the file); 4 of the
  esp.1/page tests fail on the previous table.

## ue-1204 / cw-1204 / cw-1204b — NFL / NBA held rows show no unsupported percentage (lane A2 nfl-contain-1204; branch claude/nfl-contain-1204; containment, NO model tag change, NOT deployed)

- **Why:** live 2026-12-03: backup QBs on a starter's line printed 86-93% Unders that books price near 50% (Shedeur Sanders
  pass_yds 202.5 Under 86.1%, Tommy DeVito rush_att 3.5). Owner 2026-12-04: "Remove unsupported percentages from held rows
  everywhere" (board, cards, comparisons, alerts, Auto-build); keep line, stats and the hold reason; valid chances on
  unaffected rows and L5 / L10 hit-rate labels stay. Definitions: `cs2_scout_ops/logs/nfl_contain_1204/PREREG.md`
  (sha256 d53d9ec2…) + `AMENDMENT.md` (Amendments 1, 2, 2a).
- **`ue-1204` (Sports service, `sports/board_view.unsupported_check`; `SPORTS_UNSUPPORTED_HOLD`, default ON, rollback `=0`):**
  an NFL sm-1 forecast tagged `outside_validated_population` with a chance >= ROLE_P (rg-1203's constant) is HELD (no side,
  letter, stake or leg), evaluated last so an existing hold keeps its code. Evidence (snap_1128 + week 12, one per prop): 91-85,
  hit 0.517 (game-clustered 95% CI 0.439-0.592) against a mean stated 0.921: the pre-registered rule P0-P2 passed. Class
  (ii) by registration, not a probability cap. Caveat (POLICY_EVIDENCE.md): the non-OVP control at >= .85 also misses (31-20,
  0.608, CI 0.484-0.729), so the OVP tag does not isolate the defect - the >= .85 NFL band misses with or without it.
  Member text (combined-1204 review): "Held: books price <Over|Under> near N%" names the side (a held row has no scout.side;
  it read "this side"). Preview r2b: 25 new NFL holds (3 staked removed), 0 NBA.
- **`cw-1204` (Sports `SPORTS_CHANCE_WITHHOLD` + hub `SCOUT_CHANCE_WITHHOLD`, both default ON, rollback `=0`):** a held NFL quote
  whose estimate is unsupported (ue-1204 or rg-1203's role condition) carries `x.wh`; the hub record, index entry, card ladder
  rung and distribution chart print no chance; tracking and slip-pool legs are refused (`chance_withheld`).
- **`cw-1204b` (Sports `SPORTS_CW_ALL_HELD` + hub `SCOUT_CW_ALL_HELD`, both default ON):** every HELD NFL / NBA quote (any
  hold: sg-2 / rg-1203 / cap-3 / vg-1 gate / os-2 side / av-1 / ue-1204) carries the mark (per quote: its line prints no
  chance on any board row or card ladder). Row-wide sub-rule, **NFL only** (combined-1204 review, owner correction 3): an NFL
  prop with a ue-1204 / role-held quote keeps only the ladder rungs an unheld quote prints and shows no distribution chart on
  any of its cards - this DOES change unheld NFL cards (chart + unquoted rungs), not only board rows. NBA role holds are
  high probability alone (`logs/combined_1204/NBA_EXTREMES.md`: 0 defects, market at the rung within -6.9/+4.1 points), so
  an NBA prop's unheld cards keep their chart and every rung except the withheld lines (round 2 had dropped them on 67 NBA
  props / 210 unheld rows on the 04:47Z board - the reviewer's count, not re-derived here). `SPORTS_CW_ALL_HELD=0` = cw-1204's round-1 scope exactly (exact card parity
  needs `SCOUT_CW_ALL_HELD=0` too). Preview r2b: held rows printing a chance 518 -> 0 (NFL), 405 -> 0 (NBA); unheld BOARD rows
  changed 0; history blocks changed 0.
- **combined-1204 review:** an Auto-build batch leg whose line became held after generation is refused in the batch status
  (the slip needs a recheck; the leg shows the hold reason), and the hub / EV generated cards print no chance for it and no
  all-hit chance / expected return for its slip; sided withheld rows (soccer / tennis Leans keep their side) print no chance
  element (no "--"); the preview workspace's draft leg reads the live hold.
- **combined-1204 fix 1a:** the hub withholds AFTER os-3 (`offer_sides.apply`), as ecw-1 does: a held one-sided line keeps the
  os-3 kind / actionable / "Only X offered" fact it has with the flag off; `offer_fact.model_p`, the percent in its label and
  in `validation.detail`, and a payout_cover stake text are scrubbed. Before the fix (r2b boards) 139 NFL + 19 NBA no-side
  held rows lost the "Only X offered" fact; 0 became actionable. Fix 1b: the card guides print the hold reason in place of
  the "research estimate / validation gate" and "no published grade" sentences; the Genie no longer prints "..".
- **Rollback:** Sports `SPORTS_UNSUPPORTED_HOLD=0 SPORTS_CHANCE_WITHHOLD=0 SPORTS_CW_ALL_HELD=0`; hub
  `SCOUT_CHANCE_WITHHOLD=0 SCOUT_CW_ALL_HELD=0`. Deploy the Sports service and the esports web together.
- **Not solved here:** the NFL / NBA projections themselves; QB rush_att rows stay held (owner, no exemption); the
  role-weighted QB rush_att challenger is unbuilt.

## ro-1 — role / lineup / injury input capture, SHADOW only (lane D1 ro1-capture-1204; branch claude/ro1-capture-1204; NO model tag change, NO member output, NOT deployed)

- **What:** `sports/model/ro1.py`, called from the model-forward job, records for each NBA / NFL sm-1 forecast revision the
  role, depth, teammate-absence, game-injury and lineup inputs as they were known at the forecast's `made_at`, each with its
  source row, the as-of time and TWO times: `source_at` (the source's own time - ESPN's injury entry date, the box game's
  start; null with `source_at_why` when the source publishes none) and `observed_at` (when OUR collector first had that
  content: the pgn-1 row's observed_at, or for box rows the ro-1 box ledger's first sight). Availability is `observed_at`
  only - never the source date, never the game date. News that arrives after `made_at` is written as a later `update` row
  at that run's as-of, never backdated (write-time check: every observed_at and read time <= as_of < event start, else the
  row is not written). A missing input is UNKNOWN, never 0 / healthy. Inputs for a later pre-registered challenger
  (`cs2_scout_ops/logs/role_model_1204/A15_DRAFT.md`), not a challenger itself.
- **Box timing (combined-1204 fix 3, owner correction 4):** history.db keeps no first-fetch time (re-reads rewrite
  `games.observed_at` / `raw.fetched_at`), so ro-1 keeps its own append-only ledger `ro1_box_seen`: one row per (game, box
  content sha), `first_seen_at` = the wall clock after the read that first saw it (a corrected box gets a new row; games
  within 3 days are re-hashed each run, older in-place corrections are not detected). A box game counts for an as-of only
  when its current content was first seen at or before it; otherwise it is left out and summarised under `unverified`
  (`box_unstamped`, timing-unverified); an unstamped final team game in range makes `team_games_missed` unknown
  (`team_games_unstamped`), never a low count. On the first run every box game is stamped then, so box inputs start from the next
  run; catch-up rows for older `made_at` stay box-unverified. NFL snap share stays timing-unverified and is never a test
  input. `INPUTS_VERSION` ro1-inputs-2.
- **Incremental / restart-safe:** a (revision, offer) is captured once (UNIQUE (forecast, offer, as_of), INSERT OR IGNORE;
  update rows change-only). The league injury list and depth charts are read from a per-league cursor (`ro1_cursor` +
  state rows: pgn-1 news id mark, its as-of, newest league-level row per subject) plus only the rows above the mark - no
  archive rescans for any as-of at or after the cursor; older as-of values use the full point-in-time read
  (`SPORTS_RO1_CURSOR=0` forces it; a differential test pins identical rows). The mark is checked against pgn-1 at load
  (a replaced archive resets it) and moves only forward, at close, in one transaction with its state. Rows commit every
  250 with their `bytes_written` and counter deltas in the same transaction: a hard kill loses at most the open batch, the
  rerun writes exactly the missing rows, a replay writes nothing (subprocess kill test).
- **Bounds:** per league run `SPORTS_RO1_MAX_S` (default 30 s shared across markets; the ledger / cursor load at start is
  charged to it afterwards, bounded itself by games, not time; the cursor save at close is not charged),
  `SPORTS_RO1_RUN_ROWS` (default 20,000) and `SPORTS_RO1_RUN_MB` (default 25) -> `run_capped`; at most 3,000 box games
  hashed per run (measured: first-run bootstrap 1,300 games / 33,800 box rows 0.43 s, 0.6 MB; steady 3 ms; cursor build
  on a 120k-row archive 0.15 s, advance 25 ms), box reads limited to 400 days; total hard cap `SPORTS_RO1_MAX_MB` (default 1000 MB of shadow.db growth
  over ro-1 rows + ledger, append-only, no retention, reached -> skipped and counted). 16 KB per-snapshot cap, its own
  shadow.db connection with a 2 s lock wait and a dead latch (`lock_skipped`). combined-1204 review: the mark reads
  pgn-1's MAX(id) before looking for the first late row at or below it (a row committed between the two reads can no
  longer become the mark) and the state-row query also requires observed_at <= as_of; the cursor save runs under
  BEGIN IMMEDIATE and re-reads the stored cursor - an older overlapping run (manual `fwd run` beside the scheduled one)
  is skipped and counted `cursor_stale`, never moving the cursor back (a stored mark that no longer exists in a replaced pgn-1 archive is no cursor: rebuilt, not
  counted stale); a start-up failure is reported in
  `ro1_capture` (`error`), no longer indistinguishable from switched off. Any error is skipped and counted; the
  forecast run is unaffected (byte-identity test: capture off / on / on with the snapshot, the ledger, the cursor load or
  the cursor save raising).
- **Switch:** `SPORTS_SHADOW_RO1` (capture only; default OFF since storage-diet-1221, `=1` captures again). No grade, chance, stake, board, card or
  member page reads the ro-1 tables. Step-0 per-prop coverage is not yet measured (needs deploy, then
  `python -m sports.model.ro1 audit`).

## elig-1 / hc-1 / ir-1 / elig-1s / elig-1d / elig-1f / xrg-1 / elig-1p / ecw-1 — no letter or stake without matched, complete player history on soccer / tennis (lane B expansion-elig-1204; branch claude/expansion-elig-1204; containment holds, NO model tag change, NOT deployed)

- **Why:** Codex mandate 2026-12-03: Clara Burel showed A+ 3U on 0 matched games (TENNIS_THIN_LEAN_CAP off). No
  thin-history eligibility band has been chronologically tested at real lines, so the mandate minimum applies: 0 matched
  history -> Lean 0U; partial ingestion never yields a letter or stake. Frozen definitions (written before any live row was
  matched): `cs2_scout_ops/logs/expansion_elig_1204/PREREG.md` + `PREREG_ADDENDUM_1.md` + `PREREG_ADDENDUM_2.md`.
  None is a tested result; the chronological test plan (bands 0 / 1-4 / 5-9 / 10-20, real offered lines, match-clustered
  CIs, >= 300 props and 60 matches per band) is INVESTIGATION.md section 5. No side or chance changes; no 50% replacement.
- **Forecast side (sports worker; `sports/expansion_elig.py`, frozen with `sports/expansion_forecasts.py`):**
  - `elig-1` `EXPANSION_ELIG_1` (default ON, rollback `=0`): a letter on a line whose model used no player game -> Lean 0U
    (`lean_cap.model_letter` keeps the model letter). Doubles rows (always 0 player games) included, EXCEPT (combined-1204
    review) a doubles row whose population tier PASSED its walk-forward (`sets_played`, `wta|1 games_played`): 0 games is by
    design there (no pair input), not a data defect, so it keeps its letter, chance and ua-1 stake as on main.
    `EXPANSION_ELIG_DOUBLES_ZERO=1` on BOTH services holds it again (default OFF, opt-in).
  - `hc-1` `EXPANSION_COVERAGE_HOLD` (default ON, rollback `=0`): a thin row (< 5 games) whose offered stat has < 5 stored
    input rows before the format filters while the player has 5+ stored appearances (B2), or whose research stat-facts read
    was cut / errored (B3, fail-closed; entries written before this release are judged by B2 alone) -> Lean 0U. B1: a
    gated identity link (`SOCCER_FM_LINK_1203`, OFF) feeds the forecast and card only after a complete re-read judged
    against the detail collector's read cursor (`gated-link-since.json`).
  - `ir-1` `EXPANSION_INGEST_RAMP` (default ON, rollback `=0`): collector-declared ingestion ramps (`ingest-ramps.json`,
    written before the first row of a ramp persists): a FotMob league or a newer ESPN competition's summaries the collector
    never read before AND whose store holds no stat row of that source (a lost collector state never declares one); research leaves that source's rows out (games and card stat facts) until the backlog is read. A ramp has no time bound (it ends when the collector has read every known final).
  - Publish carry (budget cut / off-board) declines a previous letter the holds would now take (`carry_declined`,
    `carry_off_board_declined`); stored forecasts are never rewritten.
- **Member layer (esports web service):**
  - `elig-1s` `EXPANSION_ELIG_ZERO_STAKE` (default ON, rollback `=0` = ua-1's Lean 0.5U): held / 0-game rows show 0U with
    "Stake 0U · no player games/matches in the model" or "under 5 player games/matches in the model".
  - `elig-1d` `EXPANSION_ELIG_DISPLAY` (default ON, rollback `=0`): a carried pre-elig letter on a 0-game line shows Lean on
    board and card; held rows state the model's own sample. Records the layer acted on carry `scout.elig`
    (version + stored letter), copied into new receipt payloads.
- **Preview (offline, saved boards; `PREVIEW.md`):** see the lane's FINAL.md for per-rule counts. Fresh boards 12-04
  00:15Z: tennis 0 letters move; soccer 26 Leans 0.5U -> 0U (elig-1s only).
- **Round 2 (definitions: `PREREG_ADDENDUM_3.md`, sha256 d839fd93…, written before any round-2 code change):**
  - `elig-1f` `EXPANSION_ELIG_FAILED_THIN` (sports worker AND esports web, default ON, rollback `=0` on BOTH services: the web reads the same variable, so a carried letter is not held there either): a thin row with 1-4 player games whose
    walk-forward tier FAILED its registered test (thin-1 saves; thin-2 tackles / clearances; every tennis thin-t1 / thin-t2
    stat; thin components shots_assisted / cards / fantasy_outfield / fantasy_tennis / fantasy_goalie) -> Lean 0U
    (`lean_cap` keeps letter, games, tier). After elig-1 / hc-1. Live examples: Shuai Zhang A+ 3U on 2 matches, Cizek, Naw,
    Talan Lopatic. **combined-1204 policy pass:** the 'close' (thin-2 passes / crosses), 'untested' (thin first_half_goals)
    and missing-tier arm has no failed test behind it and is default OFF (`EXPANSION_ELIG_UNPASSED_THIN=1` on both services
    turns it on; a proposal needing its own registered test).
  - `xrg-1` `EXPANSION_RATIO_GUARD` (sports worker AND esports web, **default OFF since the combined-1204 policy pass: no
    tested basis**, `=1` on BOTH services turns it on): a letter at p_side >= 0.85 with the projection
    over 2x the line (Over) or under half of it (Under), line >= 1 (extreme_check / rg-1203 constants) -> Lean 0U. Ratio-specific
    settled evidence is 4 rows (inconclusive); the hold rests on the owner's extreme-chance gate and the >= 85% band missing at
    real lines (tennis 63% hit vs 90% printed, soccer 70% vs 93%; `r2/band_evidence.json`). Live: Mina Hodzic BP UD 1.5 Over
    86.9% A+ (6 matches, proj 3.75), Karim Adeyemi shots PP 3.5 Under 86.3% A+ (15 games, proj 1.5). Neither row has a
    confirmed data or model defect (both on the count model with 5+ matched games), so by default they print as on main and
    extreme_check flags them (owner call).
  - `elig-1p` `EXPANSION_ELIG_PASSED_STAKE` (web, default ON, rollback `=0` = ua-1 table stake): a 1-4-game thin letter whose
    tier passed (synthetic lines only) keeps letter and chance at its registered stake rule's 0U. Live: Miguel Rodriguez A 2U -> A 0U.
    **combined-1204 review:** also the 1-4-game thin tiers that did not fail ('close', 'untested'), whose registered stake
    rule is 0U too (`THIN_REASONS`, stored on the forecast): with elig-1f's unpassed arm OFF they had shown ua-1's table stake
    (a less-validated row staked above a passed one). Letter, chance and member text ("Stake 0U · under 5 player games in the
    model") as for passed; a missing tier is untouched.
  - `ecw-1` `EXPANSION_CHANCE_WITHHOLD` (web, default ON, rollback `=0`): a held soccer / tennis line (no player games, hc-1,
    elig-1f / failed-tier thin, xrg-1 / ratio) shows no chance on board, card, comparisons; it cannot be tracked (receipts
    tracked before the hold keep their stored chance, "Model estimate when tracked");
    the row names its hold (`hold.short`). Same record contract as lane A2's cw-1204 (`chance_withheld`); A2's JS renders it.
- **Round 2 review fixes (definitions: `PREREG_ADDENDUM_4.md`, sha256 792393bf…, written before these code changes):**
  - `elig-1c` `EXPANSION_ELIG_COMPONENT_STAKE` (web, default ON, rollback `=0` = ua-1 table stake): a soccer / tennis
    component-model line (not thin, not doubles) whose walk-forward tier is present and failed / close / untested shows its
    stored 0U with main's own text ("Stake 0U · new model"); letter and chance stay. Without it a passed thin tier showed 0U
    (elig-1p) while a failed component tier showed 3U. Live 02:08Z: Angel Fortuno fantasy_goalie A+ 3U (7 games, failed),
    Joan Garcia A 2U, Alvaro Valles B+ 1U, Leandro Cabrera fantasy_outfield B+ 1U (close), Teodora Kostovic fantasy_tennis
    A- 1.5U. Count-model lines (no tier) are untouched.
  - `elig-1p` now covers a passed-tier thin Lean too (0.5U -> 0U); `tt-cap-1` held rows follow `EXPANSION_ELIG_FAILED_THIN` on
    the web; ecw-1 withholds AFTER os-3 (a held one-sided line keeps its os-3 kind / actionable; `offer_fact.model_p`, the
    percent in its label / `validation.detail` and a payout_cover stake text are scrubbed); a withheld Lean reads
    "Lean <Side> · <hold>" (Genie, upgrade.js verdictText), never "Research estimate" / "No grade:".
- **Open owner / orchestrator calls:** (1) elig-1s / elig-1p / elig-1c 0U vs ua-1 "Every prop, Leans 0.5U"; (2) doubles
  walk-forward-passed tier (synthetic lines only) is held by elig-1; (3) the >= 85% band (all paths) misses at real lines
  by ~25 points in both sports: a projection / calibration fix, not built here.
  (4) combined-1204 policy pass: with elig-1f's unpassed arm OFF, a 1-4-game `close` / `untested` thin row is neither held
  nor elig-1p, so it shows ua-1's table stake (as on main) while passed thin tiers (elig-1p) and close component tiers (elig-1c)
  show 0U - RESOLVED in the combined-1204 review (elig-1p covers close / untested at their registered 0U; rows staked on main
  move to 0U, an owner-visible change); (5) xrg-1 OFF: Hodzic / Adeyemi-type ratio picks print as on main and extreme_check
  flags them (exit 1) - still an owner call (turn xrg-1 on, or accept the gate failing on such rows); the ship gate was not
  loosened. Item (2) RESOLVED: doubles passed tiers keep their letter by default (`EXPANSION_ELIG_DOUBLES_ZERO`, OFF).
  The default-OFF switches (`EXPANSION_RATIO_GUARD`, `EXPANSION_ELIG_UNPASSED_THIN`, `EXPANSION_ELIG_DOUBLES_ZERO`) are
  opt-in on both services: only 1 / true / on / yes turns one on (a blank value used to turn it ON).
- **Per-rule rollback (each pinned by a test, the others stay as they are):** elig-1f = `EXPANSION_ELIG_FAILED_THIN=0` on the
  sports worker AND the esports web; xrg-1 = default OFF (`EXPANSION_RATIO_GUARD=1` on both turns it on); elig-1f's
  unpassed arm = default OFF (`EXPANSION_ELIG_UNPASSED_THIN=1` on both); elig-1p = `EXPANSION_ELIG_PASSED_STAKE=0` (web);
  ecw-1 = `EXPANSION_CHANCE_WITHHOLD=0` (web: every held kind shows its chance again); elig-1c =
  `EXPANSION_ELIG_COMPONENT_STAKE=0` (web).
- **Full rollback to main's display:** `EXPANSION_ELIG_1=0`, `EXPANSION_COVERAGE_HOLD=0`, `EXPANSION_INGEST_RAMP=0` (sports
  worker), `EXPANSION_ELIG_FAILED_THIN=0`, `EXPANSION_RATIO_GUARD=0` (BOTH services), `EXPANSION_ELIG_ZERO_STAKE=0`,
  `EXPANSION_ELIG_DISPLAY=0`, `EXPANSION_ELIG_PASSED_STAKE=0`, `EXPANSION_CHANCE_WITHHOLD=0`, `EXPANSION_ELIG_COMPONENT_STAKE=0`
  (esports web).

## os-3 — unavailable sides and one-sided offers (owner 2026-12-01 item 4; branch claude/sides-1201; display / serving layer, NO model tag change)

- **Why:** live 93950673 showed a one-sided tennis line as "Lean Over" at 11.8% with an Add button (sports/expansion_forecasts
  grades the best OFFERED side, so scout.side was the side the model expects to lose; the model's own Under 88.2% is not
  offered), and CS2 rows whose Grader side is not offered carried `units: 0.0`. Owner: an unavailable side is never actionable,
  no invented units, no arbitrary 50% threshold. Since main 5c5a9e4b a PrizePicks STANDARD line offers both sides (owner
  confirmed in the app), so what is truly one-sided now is: Underdog higher-only / lower-only lines, sportsbook and exchange
  lines priced on one side (BetRivers / Polymarket NBA / NFL), and PrizePicks goblin / demon (More only).
- **Layer** (offer_sides.py, applied inside every cached board build: workspace_api / workspace_sports / workspace_expansion /
  workspace_lol record builders): adds `scout.offer_fact` and withdraws a stake that has no pick behind it. The grader's side,
  chances, letter, read_rev and the offer revision are never changed (pick log, saved slips, receipts and audits key on them).
  - `side_not_offered`: Grader's side not offered -> not actionable, `units: None`, fact "Under not offered".
  - `model_side_not_offered`: a one-sided line whose graded side is offered (or that has no Grader side: NBA / NFL research
    rows) while the model's own chances favour the missing side (p_under > p_over on an Over-only line; a comparison of the
    model's two chances, not a cut) -> not actionable, no units, members read "Model: Under 88.2% · only Over offered" (never
    "Lean Over", never the offered side's chance as the read), no Add, card opens on the model's side.
  - `one_sided`: a one-sided line on the model's own side -> actionable as before; ua-1 stakes unchanged while
    `SCOUT_ONESIDED_STAKE_RULE` is unset.
- **workspace_expansion._ua_pick:** the `p_side >= 0.5` cut is replaced by the model's own two chances (live 2026-12-01: same
  11 one-sided tennis rows either way, 6 staked / 5 not).
- **Selection:** slip_quality.exclusion (Auto-build / Slip Studio pools) and workspace_ev._legs (EV slips) refuse a
  non-actionable `offer_fact` on either side; the hub's alternative-book add takes the model's side.
- **Live boards 2026-12-01 (5c5a9e4b served bodies, os-3 applied offline), defaults:** no staked row loses units.
  CS2 163 rows: units>0 161 -> 161; not actionable 2 -> 2 (Underdog higher-only, Grader Under: `0.0 -> None`, "Under not
  offered"). NBA 5178: units>0 741 -> 741; not actionable 0 -> 38 (Polymarket Over-only research rows, model on the Under).
  NFL 1227: units>0 422 -> 422; not actionable 18 -> 61 (18 Grader side not offered + 43 research rows, model on the missing
  side); 11 one-sided rows on the model's side keep their stakes. Soccer 76 and tennis 462: units>0 76 / 456 unchanged; tennis
  not actionable 0 -> 5 (Underdog one-sided Leans at 5-24%, already unstaked). LoL board empty at the read.
- **Owner decision, flag OFF (default ON since 2026-12-20, unpark-1220; rollback `SCOUT_ONESIDED_STAKE_RULE=0`):** `SCOUT_ONESIDED_STAKE_RULE=1` stakes a one-sided line only when its ACTUAL payout is one the
  staking policy prices (gradecore.policy: a letter / stake only when the chance beats the payout's break-even): Underdog at a
  1.0x pick payout (verified table, 2-pick 53.45%), a sportsbook price (1/price), an exchange ask; the line settles the way Grader
  reviews it (slip_ok); and the chance beats that break-even. Not covered: goblin / demon, Underdog picks at a modified payout
  (the modifier rule is an assumption, payouts.MODIFIER_RULE). Live 2026-12-01 with the flag on: 10 staked rows would lose
  their stake - NFL 4 (2.5U: one Polymarket A 65.8% under its 0.70 ask, two Polymarket B under 0.58 / 0.64 asks, one BetRivers B
  56.5% under its 1.67 price) and tennis 6 (5.5U: Underdog one-sided lines at 2.36x-3.95x payouts).
- **Rollback:** `SCOUT_SIDE_FACTS=0` (read per build, joins units_all.key()). The full pre-ua-1 output needs both
  `SCOUT_UNITS_ALL=0` and `SCOUT_SIDE_FACTS=0` (tests/test_units_all_1130.py golden).

## ua-1 — a stake on every prop with a Grader side (owner 2026-11-30 "Just add units to all props" / "Every prop, Leans 0.5U"; branch claude/units-all-1130; display / stake layer, NO model tag change)

- **Layer, not a model change** (units_all.py, outside every frozen file): the grader, pick_verdict, the pick log, learning,
  closing lines and settlement are untouched, so every model tag and every logged stake (and so the public /record, recaps,
  P1 and cohort reports) stay the model's own. Members see `units` = the model's stake when above 0, else the letter's
  stake: CS2 / LoL / soccer / tennis A+ 3U, A 2U, A- 1.5U, B+ 1U, B 0.5U, B- 0.5U, Lean 0.5U; NBA / NFL A 1U, B 0.5U, C 0.5U,
  Lean 0.5U - cut by the grade's own caps (TAPE 0.5U, stand-in 1U, long break 1U, thin sample 1.5U, market 1.5U), never under
  0.5U. `units_model` carries the model's own stake beside it.
- **Selection unchanged:** Auto-build, Slip Studio, slip batches, recommended slips, posts, the exposure panel, parity sizing,
  'Bets only', swaps and the My Picks forecast check read `units_model` (or the letter, for the sports whose rule is the
  letter), so a floor stake never adds a Lean or a gated letter to any of them.
- **Same-match cap** works on model stakes; picks it pushes to 0U show 0.5U. Floor stakes sit outside the 3U pool, so one
  team / side / match can now show more than 3U in total.
- **No stake** where there is no Grader side: side not offered, one-sided lines, extra-book copies, holds, BO3.gg shadow,
  benched, outage with no saved grade, research-only rows. Review fixes (Nov 30): also no stake on a Grader side the platform
  does not offer (NBA / NFL / soccer / tennis, as CS2 and LoL), nor on a one-sided soccer / tennis line whose offered side the
  model puts under 50% (its side is the one not offered; saved live read: 56 of 75 soccer, 5 tennis rows). [os-3, 2026-12-01: the
  owner rejected the 50% cut; the rule is now the model's own two chances, see os-3 above.] Staking those Leans
  instead is an owner call (workspace_expansion._ua_pick). A CS2 board row saved before ua-1 (no ua_cap) shows 0.5U until its
  regrade (within BOARD_EVERY), never more than its card.
- **Rollback:** `SCOUT_UNITS_ALL=0` (read per call, joins every cache key it changes): the exact pre-ua-1 output
  (tests/test_units_all_1130.py compares it with origin/main 0ea6178a's own output).

## `ecfd065ea4` — n0-resume-1210: N0 stuck STALE since 2026-12-04 (launch blocker; branch claude/n0fix-1210, NOT shipped)

- **Why:** from 2026-12-04 19:20Z every N0 re-evaluation was refused (`_shrunk`: 0 seed, 1 IN match lost, sha 711a9caa40c5 ->
  b30df7a5f7de), so the performance model read no HLTV match after that evaluation. The hltv-scraper raw_pages upsert sets
  `fetched_at = now()` on a re-fetch (correction requeue, failsafe row replaced), so a verified IN later arrival was re-judged
  on a later ranking snapshot (`outside_top`). Most likely match 2401065 (EMPIRE, rank 200 -> 209); not verified - the
  refusal now names the ids (`/admin/hltv_status` perf_input.last_refused).
- **Rule:** still `n0-r4`. With `CS2_N0_RESUME_1210=1` a verified IN later arrival now judged `outside_top` keeps its first
  verdict and a verified seed match still in the evaluation stays in `pre` (revision `;carried=N`); absent / no_raw_page /
  no_teams / history / no_snapshot are still refused.
- **Also (default on, no grade change):** the guard's stored baseline is read with a 60-day age and re-saved on each refusal
  (with the 7-day store age, a restart after 2026-12-11 19:20Z had no baseline and silently accepted the shrunk set);
  `/health` ops `perf_input` warns while STALE and fails once the last verified set is 1 h old.
- **Grades:** OFF none move (revision string and sha unchanged). ON moves CS2 kills / HS grades board-wide - preview in
  cs2_scout_ops/logs/n0_preview_1210.md. Tag `78646dfa25` -> `ecfd065ea4` (perf_live.py edits in
  tests/n0_resume_1210_frozen_edits.json); ON is hashed into the tag (picklog.GRADE_ENV_SWITCHES).
- **Rollback:** `CS2_N0_RESUME_1210=0` re-freezes at the last accepted set (it does not restore 711a9caa40c5), or revert.

## `78646dfa25` — rr-1205: this week's HLTV weapon stats decide roles first (owner 2026-12-05; branch claude/role-recent-1205)

- **Why:** owner: "You need to be reading this week of data". After a fresh read on Dec 5 the 90-day weapon page still had
  next1me at 28.7% AWP kills and leen at 12.9%, three weeks after they swapped (Nov 15): a 90-day window needs months.
- **Data (scraper rikko1012/hltv-scraper, weapons-recent-1205):** after each player's 90-day weapon page the scraper reads the
  same page for the last 7 days into `player_weapon_kills_recent` (view `player_awp_recent`). The grader reads the view when
  it exists (`to_regclass`); an older database loads as before.
- **Rule (roles.week_role):** this week's share decides first, with the same bands as the 90-day share (>= 25% AWPer,
  <= 10% rifler), at least 60 kills (about two series) and read within 3 days; otherwise the 90-day share, then Liquipedia.
  The confirmed list (role_overrides.json) still comes first.
- **Role change (roles.changed_role):** when this week's role is the other role than the 90-day stats / Liquipedia give, the
  source reads "Role change: HLTV weapon stats this week: ...". The role tag follows it, and the player's headshot lines show
  no side, chance, letter or projection and are no Auto-build leg (rf-1205's hold, now automatic). The change ends when the
  90-day stats catch up.
- **Grades:** none move (awp-hs-1 live: the role only changes the hidden Gate A note). Tag `7cea16b4e9` -> `78646dfa25`;
  exact roles.py edits in tests/role_fix_1205_frozen_edits.json.
- **Switch:** `SCOUT_ROLE_WEEK` defaults OFF: the rule stays dormant until the scraper's real 7-day rows are read and
  every flip it would make is reviewed; then `SCOUT_ROLE_WEEK=1`.
- **Rollback:** Render env `SCOUT_ROLE_WEEK=0` (read per call: this week's stats off, roles from 90 days + Liquipedia;
  `SCOUT_ROLE_FIX=0` separately turns off the confirmed list), or revert the release commit.

## `7cea16b4e9` — rf-1205: confirmed role changes first (owner 2026-12-05; branch claude/role-fix-1205)

- **Why:** owner: "Why is our data not picking up that next1me is now rifler and leen is now awper". Both sources had the
  old roles on 2026-12-05. HLTV's weapon stats (player_awp) cover 90 days: next1me 32% of 1,761 kills with the AWP, leen 9%
  of 1,754 (window Aug 31 - Nov 29). These two rows were last scraped Nov 29, and 621 of 862 players active in the last 7
  days had weapon rows over 5 days old (scraper refresh, outside this repo). Liquipedia (player_roles, read Dec 5) still
  listed next1me 'awp' and leen 'rifle'. HLTV per-map headshots date the swap to 2026-11-15: leen's share fell from
  ~64% (Nov 4-13) to ~27% (last 8 maps), next1me's rose from ~40% to ~55%.
- **Change:** `roles.role_fix` reads `role_overrides.json` (confirmed changes) before HLTV's AWP share and Liquipedia. It
  applies only on the listed teams (exact names / hltv.same_team variants), never with an empty or "ex-" team, and only
  for 90 days from `since`, when HLTV's 90-day window holds the new role only. The role tag (role_display.cs2_label), the
  board chip (server.awp_role) and the card gate (cs2_scout) all read it, so they agree. Source text
  "Role change on Leo: Rifler since 2026-11-15"; the card's "AWP use" row prints nothing for it (it names a role word).
  A missing or broken file = no change, read once.
- **Auto-build:** a CS2 headshot line of a player with an active role change is never a leg (`slip_quality.exclusion`
  "role_change"). His headshot projection still rests on games in his old role: on 2026-12-05 next1me's Maps 1-2 headshot
  line 13.5 was graded Under (projection 11.5, 69%) while he went over 13.5 in 6 of his last 7 Maps 1-2. His kills lines
  and everyone else are unchanged.
- **Grades:** none move. The role reaches grading only through Gate A (`d["sniping"]`). With awp-hs-1 live
  (`CS2_AWP_HS_LIFT` on) an AWPer and a rifler on the same line get identical side, chance, letter, projection and units;
  only the hidden Gate A note differs (tests/test_role_fix_1205.py). The headshot projection mixing roles is model work.
- **Not an automatic detector:** a recent-headshot rule was checked and rejected. Over the last 8 maps, 22 HLTV-labelled
  AWPers had headshot shares of 46% or more (ZywOo 53%, mdl 56%), so headshots alone cannot tell next1me's swap from an
  AWPer's normal spread.
- **Tag:** `c1cbd15d33` -> `7cea16b4e9` (roles.py is hashed). Exact edits: tests/role_fix_1205_frozen_edits.json.
  role_overrides.json is role data like the Liquipedia cache, not hashed.
- **Rollback:** Render env `SCOUT_ROLE_FIX=0` (read per call; roles back to HLTV + Liquipedia, the role-change
  Auto-build rule goes with it), or revert the release commit.

## `c1cbd15d33` — hltv-only-1205: BO3.gg removed, CS2 reads the HLTV database only (owner order 2026-12-05; branch claude/hltv-only-1205)

- **Why:** from ~04:15Z Dec 5 BO3.gg's Cloudflare refuses this tool (403 on every endpoint, honest user agent kept).
  The stored-copy bridge br-1205 (main f8aba457) kept grades up from copies at most 48 h old. The owner ordered
  BO3.gg removed: "I told you get rid of all bo3.gg".
- **Change:** a new data client `hltv_source.py` gives the BO3.gg client's methods and dict shapes from the HLTV
  Postgres database. `cs2_source.py` picks the client (`CS2_SOURCE`, default `hltv`). With it on, the grader,
  settlement, search and preload build no BO3.gg client or HTTP session. Picks are keyed by HLTV ids
  (`hltvp-<id>` / `hltv-<id>`). An open BO3.gg-keyed row of the same line is adopted by its HLTV-keyed grade
  (`picklog._adopt_legacy`), so the switch adds no second row. A BO3.gg-slug pick settles from HLTV alone. A core of
  3+ players that moved together counts as the new team's roster, so a rebrand is not a stand-in.
- **Tag:** `042a5339de` -> `c1cbd15d33`. cs2_scout.py, bo3.py, picklog.py and the new cs2_source.py / hltv_source.py
  are hashed. The exact edits are recorded in tests/hltv_only_1205_frozen_edits.json. `CS2_SOURCE` is a
  grade-affecting switch, so `CS2_SOURCE=bo3` hashes into its own tag.
- **Evidence (read-only replay, 40 board picks saved before 04:00Z):**
  - **Normal rows (26):** the perf-2 projection matched the saved figure 26/26. Replaying the saved inputs with only
    the data-client fields swapped gave 0 changes in chance, side, letter or stake.
  - **Field shifts, HLTV minus BO3.gg (mean):** kpr +0.0013, hs_pct +0.03, kast -0.97, adr -0.69, rating -0.0115.
    These moved no grade here, but kast, adr and rating shift systematically, so they need a hit-rate check at real
    lines before anything leans on them.
  - **cm-2 was not in the harness:** its tables are not built locally. Verify cm-2 lambdas on live after deploy.
  - **Settlement:** 124 settled Dec 4 rows were re-settled through HLTV: 116 identical; 8 stay open to the 3-day void.
  - **Players with no history in the pinned HLTV snapshot:** they stay on the shadow-only 0U fallback route, which
    now projects from full HLTV history instead of BO3.gg rows (e.g. Kinatie 28.0 -> 33.8 kills). Split any forward
    review of that group at Dec 5.
- **Not available from HLTV (left unknown, never invented):** trade kills, BO3.gg's rating, AWP hit groups, player
  country, team join date, pre-match vetoes. Fewer than 5 roster players for 8 of 58 board teams turns off a
  context gate (no stake change seen).
- **Rollback:** `CS2_SOURCE=bo3` on Render, the old BO3.gg client with the br-1205 bridge. It only works while
  stored copies are under `BO3_STALE_MAX_H` or BO3.gg answers again.

## `042a5339de` — awp-hs-1: stakes on AWPer headshot props (owner "yes", 2026-11-11; branch claude/grade-up-1111-cs2; stake rule only, no chance / letter / side / projection change)

- **Change:** Gate A ("AWPer on a headshot prop" -> 0 units) is lifted in `grader.grade_leg`. An AWPer's headshot prop
  now carries the stake its chance earns, like any other pick. Every other 0-unit rule (stand-in, not on the listed
  team, under 5 maps, FORM FIGHT, the BO3.gg-route gate) and every cap (SOFT / NO MARKET 1.5U, thin data 1.5U, rust 1U,
  stand-in 1U, TAPE FIGHT 0.5U, same-match 3U) still applies. Side, chance, letter and projection are byte-identical
  with the switch on or off (tests/test_awp_hs_lift.py).
- **Tag:** `3007c59b74` -> `042a5339de` (grader.py is in the model hash; cs2_scout.py, roles.py, bo3.py, hltv.py are
  untouched). Forward records are separable by this tag; each lifted row also carries the flag
  "Gate A: AWPer on a headshot prop - staked on its chance (awp-hs-1)" (not shown to members), each gated row the old
  "0 units: AWPer on a headshot prop".
- **Rollback:** `CS2_AWP_HS_LIFT=0` on Render (read at grade time, no deploy): the exact old gate, reason text and
  stakes. The env switch does not change the tag - rolled-back rows are told apart by the "0 units: AWPer ..." flag.
- **Evidence (FACTOR_AUDIT.md round 8, G6; cs2_scout_ops/logs/grade_upgrade_cs2_2026-11-11.md):** frozen before
  scoring (d8aa3e3) as sr-gates-1's named forward re-test, no fitted parameter. Gated picks at 55%+ after 2026-10-28
  13:40 UTC: 121 rows / 95 units / 79 matches, 65.3% [55.9, 74.8] vs 58.7% printed; staked picks 1,193 -> 1,314, hit
  53.0 -> 54.1, +1.13 [+0.20, +2.04], staked Overs 51.2 -> 51.6, Unders 54.8 -> 56.7. Whole record Oct 11 - Nov 8: 381
  rows / 239 matches, 62.5% [56.8, 68.2] vs 59.2% printed. Fresh holdout Nov 9-11: 35 picks / 18 matches, 60.0%.
- **Read the forward results with these in mind:**
  - **Multiple comparisons.** About 43 rules were tested in that study and this is the only pass; one pass at the 2.5%
    level is roughly what chance alone produces. It was pre-named and its cohort beat 55% in all five earlier periods,
    but it is one cohort.
  - **Under-heavy mix.** The lift adds more Unders than Overs (237 vs 144 over the record; forward Overs 55.8% on 52,
    Unders 72.5% on 69). On an Under-heavy day it adds to the Under lean (owner's correlated-Under risk).
  - **The all-lines hit rate does not move** (no side changes). The gain is on staked picks only.
  - **Forward review:** compare AWPer-HS staked picks under tag `042a5339de` (or any later tag carrying the flag) with
    the other staked HS picks of the same tag, match-grouped, Overs and Unders apart; first look at 300 forward matches.
- **Record:** nothing added. The public record already counts every P1 unit whose favoured-side chance is 57%+ whatever
  its stake, so these picks were and stay inside the existing totals (checked on the stored export, see the ops log).
- **Display:** the card's "What this grade uses" stake list and the help text no longer say an AWPer on a headshot line
  gets 0 units (the line returns only while `CS2_AWP_HS_LIFT=0`, from `caps.awp_hs_gate`); "AWP use" loses its
  "(HS stake)" suffix.

## LoL lpf-1 LIVE for kills + assists (owner "yes turn lpf on", 2026-11-09; branch claude/lpf1-on-1109; CS2 model tag unchanged; deaths stay lol-1)

- **What:** LoL kills and assists forecasts take lpf-1's chance, projection, median and 80% range (full-history booster started
  from the live lol-1f per-game projection; artifact `lol/lpf1_model.json.gz`, cutoff 2026-11-09). The book line is never an
  input. Saved with `model_version = lpf-1` and `inputs.lpf1` (artifact sha, cutoff, lol-1f lambda) so forward records are
  separable. Evidence: lol/EVALUATION.md "lpf-1 live path" and cs2_scout_ops/logs/esports_hit_2026-11-09.md (walk-forward hit
  56.0 -> 59.5 [+3.45, -0.1..+7.1]; Overs 48.0 -> 52.8; Unders 60.3 -> 63.4; every line keeps a side; letters -7.8%).
- **Rollback:** `LOL_LPF1=0` on the cs2-scout service (read each worker cycle; lol-1f records byte-identical to before).
  If so-1 is ever turned on (`LOL_SCOPE_OFFSET=1`; default off / shadow since 2026-11-21), this rollback gives lol-1f+so-1,
  so a full rollback to lol-1f needs `LOL_LPF1=0` AND `LOL_SCOPE_OFFSET=0`.
- **Fallback:** no lpf-1 answer this cycle -> the saved lpf-1 forecast at the same line stands; otherwise the live lol-1f
  forecast (labelled lol-1f). Never an error, never a hidden line, failures never cached.
- **Memory:** lpf-1 runs only in ONE short-lived child (`python -m lol.lpf1_live predict`, oom_score_adj 1000, ~366 MB for
  seconds) started by the LoL worker's forecast cycle when lines / history changed; one child at a time (lock); never in the
  web process.

## Sports sm-1 fixes behind flags (bug sweep 2026-11-06 #9 / #10; branch claude/bugs-sports-jobs; default ON since unpark-2 2026-12-20, =0 rolls back; artifacts unchanged NBA `5ec8adf73a6dad18` / NFL `cc56aeb8b88c31d8`)

- **SPORTS_FIX_PRIOR_GAMES=1 (#9):** an upcoming (unplayed) game is never a prior game of the same player's / team's later
  upcoming game (featurize.split_upcoming: each layer of upcoming games is featurized on its own). Off = today.
  Measured on exports_2026-11-06: 0 of 10,210 NBA / 4,072 NFL saved last-before-start forecasts change (by then the earlier
  game has started). Exposure is the EARLIER forecasts of NBA back-to-backs (128 player-games / 1,044 lines with a game of
  the same player <= 30 h before; NFL 0). Estimate on the packaged history for 116 such pairs / 958 lines: chance moves
  median 0.75 pt (p90 4.5, max 10.5), lean changes on 56, the 55% / 60% step crossed on 69.
- **SPORTS_FIX_PROJ_MEAN=1 (#10):** sm-1 projection_mean = the calibrated PMF's mean (what gradecheck, tw-1 and mi-1 use)
  instead of the pre-calibration model mean; reason code `proj_mean:pmf`, replayed the same way. Chances unchanged; only the
  board lean (lean_of's mean condition) moves. Measured on exports_2026-11-06 (model mean recovered from each saved chance;
  NFL rush_yds mixture not measurable): NBA 9,663 measured -> lean appears 258 / disappears 81; NFL 2,854 measured -> appears
  120 / disappears 54.
- **Decided 2026-12-20 (unpark-2):** both ON by default.

## Sports model-input fixes behind flags (audit 2026-11-28, branch claude/audit1128-sportsmodel; default ON since unpark-2 2026-12-20, =0 rolls back; artifacts unchanged)

- **SPORTS_FIX_POS_ORDER=1:** the upcoming row's position = the player's most recent listing (games.start_utc, game_id)
  in both leagues (forward.upcoming_positions). Off = the query without ORDER BY (rowid order; nfl_build re-inserts the
  season's zero-participation snap rows after its stat rows). Packaged history: NBA 0 / 863 players change, NFL 3 / 3,555
  raw changes, 0 after the FB -> RB mapping, so no forecast moves on it; the live history needs
  `python scripts/replay_audit1128_sportsmodel.py --history <SPORTS_DATA_DIR>/model/fwd/history.db` (read-only).
- **SPORTS_FIX_CRAWL_RETRY=1:** an NBA crawl item that used up its 4 attempts is retried once every 24 h instead of never
  (datasets.nba_crawl), so an ESPN outage across a few forward runs cannot drop a game / day from the model history for
  good. Off = unchanged. Today: 4 exhausted items, all ESPN 404s from the 2026-10-23 package build (prod run record
  pending = 4, none newer), so nothing moves until a transient failure happens.
- **Decided 2026-12-20 (unpark-2):** both ON by default.

## sn-1 — NFL snap-trend challenger, shadow only (branch claude/nfl-two-way-position, 2026-11-05; NOT deployed; sm-1 NFL artifact unchanged: `cc56aeb8b88c31d8`; no grade change)

- **What:** sm-1's frozen rec / rec_yds configuration plus `nfl.snap_trend` (L3 snap share - EW snap share). It is refit
  on the same packaged history at sm-1's own data_as_of (2026-10-23T23:00Z); a plain sm-1 refit there reproduces
  `cc56aeb8b88c31d8` exactly, and the fit rows are identical (9,928). Artifact `sn1_nfl.json` sha `c61887c3a4ba4bfb`,
  `MANIFEST_SN1.json`. It loads only while the live sm-1 sha is the one it pairs with.
- **Protocol:** REGISTER.md amendment A11 (registered as "A10" in 89e3e59 before the fit; renumbered A11 at the merge with main's A10 pc-1; the frozen sn1_nfl.json still says "A10" in its role text, hashed bytes left unchanged). Recorded in the forward job into
  shadow.db (model_version `sn-1`) + `sn1_inputs`; never a store record, never displayed or graded. The held-out window
  is games after the first recorded row: box CRPS once at >= 48 games; book logloss once per market at >= 150 props /
  30 games. Any switch is an owner decision.
- **Why:** two-way walk-forward, population result, as a second look (sports/research/two_way_position.md).
- **Rollback / off:** `SPORTS_SHADOW_SN1=0` (read per forward run). Status: `python -m sports.model.sn1 status`; the
  forward run summary carries `sn1_shadow` / `sn1_heldout`.
- **Not in this entry:** SCOUT_NFL_TWO_WAY (same branch) stays off; it failed its walk-forward.

## ec-1 — printed chance = calibrated chance on every CS2 and LoL prop (owner decision 2026-11-05; branch claude/esports-calibrated-chance; NOT deployed; CS2 model tag unchanged `3007c59b74`)

Owner: "we're grading every prop on the board these props will never hit 60% printed chance" -> CALIBRATE. This supersedes the
earlier "never lower percentages / never turn B into Lean" rule for CS2 and LoL. Still forbidden: an untested cut, raising
stakes to compensate, forcing an Over/Under balance.
- **Layer, not a model change** (gradecore/chance_cal.py; artifact gradecore/chance_cal_ec1.json, `ec-1:15f80d5e1daf`):
  p = the model's own no-push chance of the side it picks; c(p) fitted per game x side, per stat where it has >= 300 settled
  (else the side's pooled table). SERVED WITH INTERCEPT 0 (coordinator rule 2026-11-05, after an NFL intercept flipped 641
  sides to Under): logit(c) = a * logit(p), 0 <= a <= 1, a slope-only shrink toward 50% - the printed side is always the
  model's, 0 side flips. An intercept variant (shrunk = Platt with half its intercept; free = gradecore.calibrate.fit) is served
  only if it beats intercept 0 on held-out log loss with a match-clustered 95% interval entirely below zero - neither did.
  Letters from the existing thresholds on c (under 55% = "Lean Over/Under"); stake = min(the model's own stake,
  grader.units_for_p(c)) - never raised. CS2: applied after the pick log in server.board_payload and the card (esports_cal.py);
  BOARD, picklog and learning keep the model's own values (p_raw / grade_raw / units_raw ride along). LoL: computed once when
  the worker saves a forecast (lol/cal.py ec1, the lc-1 cal_* columns; raw p_over / p_under kept).
  Served slopes: CS2 kills Over 0.00 (the model's kills-Over chance carried no information: every kills Over prints 50.0%),
  kills Under 0.21, HS Over 0.37, HS Under 0.55; LoL kills Over 0.41, kills Under 0.68, assists (pooled) Over 0.19 / Under 0.62.
- **Switch:** `SCOUT_CAL_CHANCE` in server.DEFAULT_ON (Render "0" = the model's own chance everywhere, as before).
- **Data (read-only, 2026-11-05 13:54 UTC):** CS2 = the learning cycle's P1 export (6,317 settled board forecasts on standard
  lines, Oct 11 - Nov 4); LoL = latest pre-match forecast per offered line with its latest settlement (1,795 graded, Oct 17 - Nov 4).
- **Held-out test (walk-forward by UTC day, Oct 29 - Nov 4; each day fitted only on matches started >= 6 h before it):**
  ct-3's calibration rule (>= 300 decided; |stated - hit| <= 2.5 pts overall and on each side with >= 60; log loss not worse).
  Served (intercept 0):
  | game | side | n | stated raw | stated calibrated | hit [95% match CI] | log loss raw -> cal |
  |---|---|---|---|---|---|---|
  | CS2 | all | 1,827 (101 matches) | 55.2% | 51.5% | 53.6% [50.4, 56.8] | 0.6975 -> 0.6920 |
  | CS2 | Over | 866 | 55.5% | 51.0% | 52.0% [47.5, 56.8] | 0.7026 -> 0.6930 |
  | CS2 | Under | 961 | 55.0% | 51.8% | 55.2% [48.9, 61.3] | 0.6929 -> 0.6910 |
  | LoL | all | 492 (9 series) | 64.4% | 58.4% | 57.9% [49.6, 66.3] | 0.6798 -> 0.6709 |
  | LoL | Over | 187 | 62.4% | 53.1% | 55.6% [44.9, 67.3] | 0.6899 -> 0.6767 |
  | LoL | Under | 305 | 65.7% | 61.7% | 59.3% [48.3, 71.9] | 0.6736 -> 0.6673 |
  Variants side by side (held-out; Over share of printed sides / side flips the fit would make without the 50% floor /
  "No lean" = printed exactly 50% / Lean under 55% / lettered / 60%+), log loss:
  | game | variant | log loss | vs zero (95% match CI) | Over share | flips | No lean | Lean | lettered | 60%+ |
  |---|---|---|---|---|---|---|---|---|---|
  | CS2 | raw | 0.6975 | | 47.4% | 0 | 22 | 1,028 | 799 | 254 |
  | CS2 | zero (served) | 0.6920 | | 47.4% | 0 | 93 | 1,745 | 82 | 3 |
  | CS2 | shrunk | 0.6915 | -0.0005 [-0.0018, +0.0007] | 47.4% | 0 | 0 | 1,804 | 23 | 1 |
  | CS2 | free | 0.6915 | -0.0005 [-0.0024, +0.0014] | 44.8% if unfloored | 193 | 212 | 1,604 | 223 | 2 |
  | LoL | raw | 0.6798 | | 38.0% | 0 | 0 | 111 | 381 | 288 |
  | LoL | zero (served) | 0.6709 | | 38.0% | 0 | 14 | 217 | 275 | 173 |
  | LoL | shrunk | 0.6710 | +0.0001 [-0.0142, +0.0141] | 23.4% if unfloored | 72 | 72 | 129 | 363 | 198 |
  | LoL | free | 0.6753 | +0.0044 [-0.0047, +0.0145] | 15.0% if unfloored | 117 | 117 | 138 | 354 | 300 |
  Verdicts (served): CS2 FAILS by a hair on the Under side (stated 51.8% vs hit 55.1%, +3.3 pts: understated); LoL FAILS by
  0.01 pt on the Over side (+2.51 pts). Both games print calibrated chances with LETTERS HELD (letter_containment source
  "calibration"; banner "<Game> letters are held until stated chances match results."). Full tables (5-point bins with CIs,
  by stat x side, letters, variants): gradecore/reports/chance_cal_ec1_heldout_2026-11-05.json.
- **Live board 2026-11-05 ~14:20 UTC (read-only GET):** CS2 152 rows: printed >= 60% 29 -> 0; letters 74 (35 staked, 17.5U)
  -> 0 shown (the calibrated chance would earn 9: 6 B-, 3 B, all HS); "No lean" (50.0%) 3 -> 46 (every kills Over); Lean 78 ->
  143; 0 side flips. LoL 121 rows: printed >= 60% 69 -> 39; letters held (calibrated chance would earn 69); "No lean" 0 -> 1;
  Lean 21 -> 50; 0 side flips.
- **Going forward only:** the record maps P1 rows LOGGED after the layer went live (DATA_DIR/chance_cal_live.json, written once
  per artifact at server start) through the tables live then; earlier rows keep their logged chance. LoL records saved before
  carry no ec-1 column and keep their chance.
- Refit: `python -m gradecore.chance_cal fit --cs2 <P1 pages joined> --lol <LOL_ROWS_SQL rows>` (or `--cs2-db` / `--lol-db` on
  read-only copies) writes a new artifact + verdicts; a new tag goes live at the next start.

## mw-1 — CS2_MAP_WEIGHTED: vm-2's map weighting as the live projection, behind a flag that defaults to 0 (branch claude/map-weighted, 2026-11-04; NOT deployed, NOT promoted; flag off = CS2 model tag unchanged `3007c59b74`, byte-identical grades)

Built so the registered vm-2 candidate (research/map_chances/REGISTER.md, `vm-2-37ec7435b0`) can be switched on as one
versioned release IF it passes and the owner approves. Until then the flag stays 0 on Render and vm-2 stays a shadow.
- **Flag off (unset / anything but `1`, the default):** `map_weighted.activate()` (called once when server.py is imported)
  does nothing: no function is wrapped, `picklog.MODEL_VERSION` stays the frozen tag (`3007c59b74` from the committed blobs),
  the grade path makes no extra read, and every grade, chance, stake, projection and forecast row is byte-identical
  (tests/test_map_weighted.py: identity of the wrapped functions, the tag and the grade JSON). No hashed file is edited.
- **Flag on (`CS2_MAP_WEIGHTED=1`, read at start):** cs2_scout.finish_line / grader_inputs are wrapped from map_weighted.py
  (module globals; cs2_scout.py, grader.py, perf*.py, cm2.py and the rest of the hash list stay frozen since 4877218) and the
  model tag becomes NEW through the existing versioning: `sha1(frozen tag + "|CS2_MAP_WEIGHTED=1|" + LF bytes of
  map_weighted.py, vm2.py, vm2_params.json, hltv_mapchances.py)[:10]` (`map_weighted.tag_on`). Every pick / forecast row, the
  board's graded_model and model_versions.json carry it, so flag-on rows are reported per tag and never pooled with
  `3007c59b74`; the frozen tag itself never moves (turning the flag off restores it exactly).
  `CS2_MAP_WEIGHTED_CELLS` (e.g. `kills:12,hs:12`; unset / `all` = all six cells) limits the weighting to the cells the
  registered rule passed (it promotes per cell); a limited set is hashed into the tag, other cells fall back with
  "cell <prop> <scope> not weighted".
- **Exact formula (flag on, vm-2-37ec7435b0 arithmetic, nothing refitted):** for player P, match M, offered line L,
  forecast time t, match start S (the earlier of the forecast's and HLTV's listed start):
  - snapshot = M's `map_chances` rows only when captured (latest row `updated_at`) at or before t AND before S, and not older
    than 6 h at t (`STALE_MIN` 360; the scraper re-reads every 3 h, every scan within 6 h of the start); simulated vetoes
    updated after t are dropped; chance_m = HLTV's integer % for map m; the chances must add up to 100 x maps in the format
    (+-4);
  - a_m = P's kills per map on map m over HLTV maps of matches dated in [day(S) - 180 d, day(S)); a map with < 5 such maps
    uses a0 = all his kills / all his maps in that window; < 10 maps in all = no weighting;
  - Maps 1-2 / Maps 1-3: per_map = sum_m(chance_m x a_m) / sum_m(chance_m) over every map HLTV lists; kills = per_map x 2 | 3;
  - Map 1: per_map = a_m of the likeliest simulated veto's (rank 1) Map 1 (first pick; BO1 the left-over map); kills = per_map;
  - kills line: lambda = kills; sd = c x sqrt(max(lambda, 1)) with c = live sd / sqrt(max(live lambda, 1)) (the live spread);
  - HS line: lambda_kills = kills, lambda = kills x the live HS per kill, sd rescaled the same way, the live kills spread
    (spread_c_kills) unchanged;
  - kills is vm-2's logged `lam_kills` (4 decimals); the grader then runs unchanged on that projection (its own cut rule,
    the 22-78% kills cap, letters, gates and stakes). The perf version label (perf-2 / perf-cm2 / perf-2-bo3) is kept.
- **Fallback = the current projection, untouched, reason logged** (any of): not a vm-2 cell (prop kills | HS, scope 1 / 12 /
  123, whole / half line) or the live projection is not perf-2 / perf-2-bo3 / perf-cm2; team unknown (no team or opponent,
  or the match has no HLTV id); no HLTV player id; no HLTV map chances / no simulation; chances captured after the forecast
  time; captured at or after the start; stale; chances that do not add up to the format; scope longer than the format;
  fewer than 10 window maps; Map 1 without a likeliest veto captured before the start; a crash in the weighting
  ("map weighting failed (<type>)"). **An HLTV database failure is not a fallback** (owner rule, transient-failure): the
  projection becomes the existing transient error, so the board keeps its last grade and the card says the database is
  unreachable.
- **Forecast record (append-only):** `grader_inputs.map_weighted` is saved in forecasts.inputs with every flag-on forecast:
  rule, forecast_at, vm2 version + code sha, match / player ids, used, and either the snapshot used (captured_at,
  start_used, read_at, age_min, lead_min, format, sum, chances per map), per-map kills, a0, map factor, Map 1 pick,
  `unweighted` {lambda, sd, lambda_kills} and `weighted` {...}, or the reason none were used. shadow.vm2 keeps being logged
  on every row (with the flag on its live_replay equals the vm-2 arm; the unweighted numbers are in `unweighted`).
- **Display:** the classic card (player drawer) and the research hub card's "HLTV map chances" block carry `grade_use`:
  "HLTV map chances used" + their capture time (and the projection without them) when the flag is on and they fed the
  grade; otherwise "Weight in the grade: 0. Shadow only – not in this grade" with the map-weighted (vm-2) projection beside
  the live one (card: computed now from the cached snapshot + the player's cached per-map kills, waiting at most 0.5 s; hub:
  the shadow.vm2 logged on the saved forecast the card shows). A kept board grade (outage) shows no label.
- **Promotion (the registered rule, unchanged):** one look per cell when the cell has 300 distinct settled forward matches
  with eligible units (P1 board units, match-clustered bootstrap, 10,000 resamples, seed 20261104); CALIBRATION PASS = the
  log-loss gain vs C0-pooled and vs live each with a lower 99.167% bound > 0 (the match-clustered interval of the log-loss
  change does not cross zero), Brier upper 95% bound < +0.0025 and favoured-side gaps within the registered limits;
  SELECTION PASS = favoured-side hit difference vs live and vs C0 each with a lower 99.167% bound > 0; >= 90% eligible
  coverage; judged separately. Only a cell with both PASS may be put to the owner, and **promotion needs the owner's
  approval**; turning the flag on is that approved release. Nothing in this branch turns it on.
- **Rollback:** `CS2_MAP_WEIGHTED=0` (or unset) on Render + restart. Tests: tests/test_map_weighted.py.

## vm-2 — HLTV map chances: display at weight 0 + registered shadow (branch claude/vm2-map-chances, 2026-11-04; NOT deployed; CS2 model tag unchanged: `3007c59b74`; no grade change)

Registered in research/map_chances/REGISTER.md BEFORE any vm-2 entry or result existed (the scraper's tables started
2026-11-04 ~18:13 UTC; 18 upcoming matches, none finished, at registration). No grade, chance, stake, projection, threshold
or frozen constant changes on any member path; `use_predicted_maps` stays False; vm-1 / veto-1 are untouched.
- **Model tag unchanged (`3007c59b74`, from the committed blobs as Render builds them):** no file picklog.MODEL_VERSION
  hashes was edited. The reader lives in hltv_mapchances.py, on hltv.py's own read path (hltv.dsn, the pooled read-only
  connection with its breaker and 5 s statement timeout, hltv.single_flight), because hltv.py is hashed and frozen since
  4877218 (tests/test_workspace_api.py::test_model_hash_files_are_untouched). That guard now also lists the vm-2 additions
  to picklog.py node for node (as it lists the gradecore observer); every other part of the writer is still compared
  with the frozen baseline.
- **Reader (hltv_mapchances.py):** `map_chances_snapshot(match)` / `map_chances(match, start)` - ONE bounded statement per
  match (map_chances + simulated_vetoes + simulated_veto_steps + map_chances_status + upcoming_matches, each on its matchid
  key), cached 3 min, single flight (700 concurrent callers = 1 query, tested), a failed read kept 30 s and never a number;
  `map_chances` returns only a snapshot updated BEFORE the earlier of the forecast's and HLTV's start, with its capture time.
  `map_chances_display` (member paths) waits at most 0.5 s and otherwise shows the last good answer (<= 30 min) or nothing.
  `player_map_kills(player, day, 180)` - one aggregate query (map_player_stats sideid 0 x match_maps x maps x
  match_overview), cached 30 min per player + day. map_chances_history is never read.
- **Shadow vm-2 (`vm-2-37ec7435b0`, vm2.py + vm2_params.json; code sha logged):** brief weighting - kills per map =
  sum(chance_m x a_m) / sum(chance_m) x maps in the prop (a_m = 180-day per-map kills, thin maps < 5 -> overall average);
  Map 1 = the likeliest simulated veto's first pick (its step chance logged); control C0-pooled = overall average x maps;
  chance by the vm-1 / rm-1 arithmetic with the live spread. Logged as forecasts.shadow["vm2"] on every appended CS2
  forecast row; the two reads run in the writer thread BEFORE the pick-log lock; a missing / late snapshot or a failed read
  logs an ineligible entry with its reason (tested: the live row is identical with the shadow on, failing or off).
- **Registered test:** P1 board units, vm-2 vs live and vs C0-pooled per cell, match-clustered bootstrap (10,000), one look
  at 300 settled forward matches; calibration (log-loss vs C0 and vs live, Brier, favoured-side gaps) and selection
  (favoured-side hit difference vs live and vs C0) judged separately; promotion only with the owner's approval.
- **Display (weight 0):** classic CS2 card (map / veto section) and research hub card: "HLTV map chances" per map %, the
  likeliest veto, "Weight in the grade: 0. The grade does not use HLTV map chances yet."; no block without a projection.
- **Prospective check (admin diagnostics, independent of vm-2):** mapchances.py records each match's last pre-start
  snapshot and, after the match, scores it against match_maps (played maps in HLTV's top k per match, n likeliest vs n
  played, likeliest veto's Map 1); /admin/diagnostics(.json) `map_chance_check`.
- **Rollback:** revert the branch's commit (no flag needed: nothing reads vm-2 or the display block for a grade).
  Tests: tests/test_vm2_map_chances.py.

## Forward review option (2026-12-14)

[Prospective review](gradecore/FORWARD_REVIEW.md) adds a second path to review alongside the original gp-2 rule below. A historical win is optional on this path. The live model, grades, units and sport-specific release controls stay unchanged.

## Shared grading core gp-2 (gradecore) — the out-of-sample rule for any new grading model (2026-11-04; shadow only, no model change)

A shared-core candidate (`gradecore/evaluation.py evaluate`, `gradecore/release.py readiness`) may replace live grades in any
sport only after ALL of: log loss on at least 500 settled held-out legs (chronological fit / calibration / test split, whole
events purged at the boundaries, the saved published chances as the baseline), with a game-clustered 95% bootstrap interval
of the log-loss change that does not cross zero; every held-out reliability bin within 3 points; seven prospective days of
side-by-side logging (`SCOUT_GRADECORE_SHADOW=1`, append-only `gradecore_shadow`) with at least 500 settled prospective
forecasts and Over/Under balance passing; and the owner's approval. A failed or incomplete experiment produces a report, never
new grades; `release_allowed` is False on every artifact the core writes (`python -m gradecore evaluate | reliability`, folder
`SCOUT_GRADECORE_ARTIFACTS`). 2026-11-04 status: adapters read the market quote saved with each forecast and the saved
settlement (shadow + admin comparison only); no fitted artifact exists; the only offline CS2 copy (picks.db of 2026-10-11)
predates raw-distribution logging, so the CS2 held-out reliability report has 0 eligible rows (gradecore/reports/).

## sr-gates-1 — stake-rule tests, nothing passed (branch grade/cs2-stakes, 2026-10-28; CS2 model tag unchanged; no model change)

Registered in research/cs2_grade_1028/REGISTER.md (section sr-gates-1, commit c22fea1) before scoring. The cohorts were seen in
the Oct 28 check, so the test was a chronological split of the 4,376 P1 units (first 124 vs last 125 matches); both halves had to agree.
- FORM FIGHT 0U lift: FAIL (half 1 69.6%, half 2 47.5%; pooled 59.3% [48.8, 69.6]; balance 0.25).
- AWPer-HS 0U lift: FAIL on balance only (hit 57.1% / 65.5%, pooled 61.2% [54.0, 68.5]; balance 0.262 pooled, 0.391 half 2 - Under-heavy, Overs hit 66.7%).
- TAPE FIGHT 0.5U -> 1U: not decidable (26 / 22 units at >= 63%; pooled 47.9%).
- rust 15-28 d cap: not decidable (12 matches per half; 31.7% / 54.0%).
grader.py is unchanged and so is the tag (`dbca2af0fe` in the repo); no `SR_GATES_1` switch was created. Results: research/cs2_grade_1028/RESULTS.md section 7.

## sr-bo3-2 — BO3.gg-route projections shadow only (branch grade/cs2-bo3-shadow, 2026-10-28; CS2 model tag unchanged: `dbca2af0fe`; display / logging policy, owner-directed)

Owner 2026-10-28: "get rid of BO3.gg then" / "or keep it in shadow unless 100% needed". Registered as sr-bo3-2 in
research/cs2_grade_1028/REGISTER.md (no claim of a tested gain). grader.py, pick_verdict.py and every other hashed file are
untouched, so the model tag stays `dbca2af0fe`; the change lives in grade_display.py (not hashed) and server.py.
- **Shadow:** a grade whose projection source ends in `-bo3` (perf-2-bo3, the PROVISIONAL BO3.gg route) is computed and
  logged exactly as before (pick log, forecasts, fh-1 / cm shadow records, comparison snapshots - the sr-bo3-1 forward
  review keeps its data) but is never shown: the board row has no side / grade / chance / units (state SHADOW; the hidden
  grade under shadow_grade for the admin board / diagnostics only), so the member board, slips, Slip studio, the
  match-compare table and the content book skip the line, and the member card shows "no projection" (no chance, letter,
  side, stake, ladder, simulation or comparison). The owner's no-projection rule: hide the line, never "No bet".
- **BO3.gg stays where it is 100% needed** (no HLTV substitute, feeds no projection): player / team identity and name
  variants, benched status (status 2), the search fallback while the HLTV index is down, zero-history lookups (profile
  team, roles / body-shot rate, scoreboards for settlement and quick rechecks).
- **Unchanged:** every HLTV-route line (perf-2 / perf-cm2), legacy lines, chances, letters, bands, caps, stakes, LoL.
- **Rollback:** `BO3_PROJ_SHADOW=0` on Render (read at grade time, no deploy) restores the previous display; the sr-bo3-1
  0U gate still applies. Tests: tests/test_sr_bo3_2_shadow.py.

## `dbca2af0fe` — sr-bo3-1 stake gate on PROVISIONAL BO3.gg-route projections (branch grade/cs2-1028, 2026-10-28; stake rule only, no chance / grade change)

Base: `2085aa791c`. Only `grader.py` changed (it is in the model hash, so the tag moves; the stake rule cannot live outside
the hashed files because grade_leg sets the units and pick_verdict reads them). Registered in
research/cs2_grade_1028/REGISTER.md (section sr-bo3-1) - AFTER the motivating data was seen, so its only real test is forward.
- **What changed:** every line whose performance-model version ends in `-bo3` (perf-2-bo3: HLTV has no history for the
  player, the projection comes from BO3.gg maps, already flagged PROVISIONAL) gets **0 units on both sides**, with the
  reason "Provisional projection (BO3.gg route)" shown exactly like the other gd-1 0U gates (AWPer on HS, stand-in,
  transfer, tiny sample): the model letter stays on the board and card, the pick logs LEAN like every 0U pick, Lean
  Over / Lean Under wording, 0.1% chances, one stake per line and board = card = slips = picks are unchanged.
- **Unchanged:** chance, projection, spread, side, letter, bands, caps, thresholds, every HLTV-route line (perf-2 /
  perf-cm2), legacy lines, LoL. Shadow arms are untouched (they compare chances, not stakes).
- **Evidence (development - the rule was written on it):** P1 units on this route 148 / 32 matches hit 33.8% [24.2, 44.8]
  vs 58.8% stated; first-grade board rows 259 / 34 matches 37.4% [28.0, 46.4] (staked rows 31.0%). Both upper bounds < 50%.
- **Forward review:** at 100 further provisional-route P1 units after activation; the gate is removed if the forward hit
  rate's match-grouped 95% lower bound is above 50%.
- **Rollback:** `SR_BO3_1=0` on Render (read at grade time, no deploy) or revert the commit. Tests: tests/test_sr_bo3_1.py.
- **Live board at the time (2026-10-28 ~17:40 UTC, 40 rows):** see the audit note in research/cs2_grade_1028/RESULTS.md.

## Multilevel grading check 2026-10-28 (branch grade/cs2-1028; CS2 model tag unchanged: `2085aa791c`; research only, no model change)

Owner directive 2026-10-28 ("multilevel full check for grading logic ... level up these projections and grades").
research/cs2_grade_1028: REGISTER.md (rules committed in 38fb79d before scoring), RESULTS.md, LEVELS_*.md, scripts, outputs.
- Data: 4,376 P1 units / 249 matches (Oct 11-28) and 11,232 first-grade board rows / 321 matches. Overall P1 55.6% stated,
  52.3% hit [50.3, 54.4]; staked picks 59.2% stated, 52.0% hit (+7.2 pts [+4.0, +10.7]); Leans calibrated (+1.0). Worst
  cohorts: BO3.gg-route projections (perf-2-bo3) 33.8% hit on 148 units / 32 matches, Map 1 44.4% (19 matches), B+ 48.9%.
- Candidates: every registered challenger is still short of its first REVIEW_RULE window (interim gains +0.001..+0.005, all
  intervals include 0); rm-1 / th-1 have 0 eligible forward units; LW-1 forward (Oct 26-28, frozen weights) -0.0066
  [-0.0158, +0.0041]. Two new registered candidates, oc-1 (offered-line calibration per cell) and sd-bo3-1 (spread
  multiplier on the BO3.gg route), FAILED their pre-registered rules (RESULTS section 4) and stay documented shadows.
- Nothing shipped: no chance, grade, stake, cap, threshold or constant changed; no file the model tag hashes was edited.
  audit.py on the live board (40 rows / 40 cards): 0 grade / units mismatches.
- Stake-rule evidence gaps for the owner (not changed, nothing registered for them before the data was seen): FORM FIGHT 0U
  cohort hits 62.1% (178 rows), AWPer-on-HS 0U cohort 56.0% (753, calibrated), TAPE FIGHT 0.5U cohort 57.3% (737), while the
  uncapped PROVISIONAL BO3.gg route hits 37.4% (259) and rust 15-28 d (flag only) 44.9% (575).

## Map veto display + logging, live 2026-10-23 20:30 UTC (main 0ee4d3e, PRs #12 + #14; rollback 2fbfc0e; CS2 model tag unchanged: `aa6696d5d6`; display / logging / shadow only)

No grade, chance, stake, threshold, model weight or frozen constant changed; no file the model tag hashes was edited
(grader / cs2_scout / hltv / perf ... untouched; 500/500 recent production forecasts replay identical). Map-informed
grading stays OFF (use_predicted_maps=False, unchanged; the old hltv.predict_maps output still travels in the grader
inputs / pred_maps exactly as before).
- Display: veto-1 (`veto-1-a140ca69ec`, research/map_veto, passed its registered FINAL test) replaces the old
  "Likely Map 1 / Map 2 (context only)" lines on the player card and adds a panel to the Matchroom: veto state
  (pending / in progress / confirmed), confirmed picks and bans (BO3.gg's match page; HLTV stores vetoes only for
  finished matches), predicted Map 1 / Map 2 per slot (top 5 + other maps), the 5 most likely full series with
  "Other combinations: x%", forecast time, and plain facts from each team's last 10 vetoes. No pool / hedge label.
- Serving (veto_serve.py `vserve-1`): table built in a CHILD process (streamed two-pass builder, identical to
  veto_model.build_table_from_db; trimmed to each team's newest 20 vetoes - predictions identical; peak ~64 MB RSS in the
  child, then it exits); the web process loads it line by line (~12 MB resident, load peak ~13 MB). Rebuilt on the UTC day
  change and when the last 21 days' stored vetoes change (checked every 2 h); a failure keeps the last good table (retry
  30 min). One background thread predicts each HLTV-schedule match (next 36 h, live up to 8 h) once per input change;
  members only read the stored answer (/api/veto, card payload); the background steps aside while members are served.
- Logging: every changed prediction in CS2_DATA_DIR/veto_log.db (version, table cutoff + sha, team + lineup ids, pool +
  internal source, known actions, all slot marginals, 35 sets, 42 Map 1/2 pairs, top 20 sequences + remaining mass,
  facts; pre_start flag), bounded (60,000 rows, 60 per match, 400 days); tables archived 14 cutoffs for exact replay.
  Each grade forecast carries shadow.veto (the record id). The frozen simulator's Map 1 / Map 2 is saved per upcoming BO3
  (veto_baselines) for the prospective score: /admin/veto.json?action=score (also status | records | store | rebuild).
- Shadow vm-1 (`vm-1-ceabd6f325`, research/map_veto/props, AM-1): every appended CS2 forecast row carries shadow.vm1 with
  arm A1 (map context) and arm C0 (no-map control) from vm1.shadow_entry on veto-1's PRE-veto prediction (no confirmed
  actions, before = match date, all sequences); computed in the pick-log writer thread; a failure logs an ineligible
  entry; never the RETROSPECTIVE arm. vm1.py / vm1_params.json at the repo root are byte-identical copies (tested).

## Closeout 2 release 2026-10-23 (CS2 model tag unchanged: `aa6696d5d6`; slips / settlement timing / experiment rules, no model change)

No grade, chance, stake, threshold, model weight, shadow value or frozen constant changed. Model accuracy is NOT shown
improved by any of this; rm-1 / th-1 have 0 eligible forward forecasts so far.
- Copy slip: the server checks every leg (offered line + side, lock rule, one platform, 2+ teams, 2+ picks) BEFORE the
  clipboard is written; any refusal / error / timeout copies nothing and shows the reason. /api/slip_log validates and
  logs only valid slips. Typed "own lines" no platform lists are no longer copied.
- Underdog 36 h reschedule rule applied (platform_rules.reschedule_decision): original scheduled start, re-listings and
  actual-start evidence stored (picklog schedule_obs); <= 36 h grades, > 36 h voids, unknown = pending with reason.
  Identity is never widened. PrizePicks reschedule: unverified, unchanged.
- PrizePicks CS2 forfeit / no-show / partial-map and both platforms' remake rules: re-searched, not published -> still
  pending (platform_rules.SEARCHES); admin-only /admin/rule_pending.json lists the pending picks with missing evidence.
- rm-1 / th-1 decision rule amended before any eligible outcome (research/cs2_accuracy_2y/AMENDMENT_2026-10-23.md,
  cands-amend-1): one-sided match-clustered bootstrap (B=4000), Bonferroni 0.025/6 per look (2 candidates x 3 looks);
  Brier / calibration / coverage / th-1 >= 60 thin matches as conditions; th-1 look counter per its original text.
- Research documentation (corrected reports, frozen REGISTER, amendment, contracts, rules evidence) merged into main.

## Closeout release 2026-10-23 (CS2 model tag unchanged: `aa6696d5d6`; settlement / identity / slips / storage, no model change)

No grade, chance, stake, threshold or frozen experiment changed. Evidence: research/cs2_accuracy_2y/ (LP_BARCA_EVIDENCE.md,
PLATFORM_RULES.md, SHADOW_CONTRACTS.md, OT_RECONCILIATION.md, corrections/).
- Team identity `match-rules-4` (new mapping revision): LP 13304 -> BARCA 14107 from 2026-10-20 18:00 UTC (team's announcement +
  Liquipedia); never while LP has any HLTV match of its own in the window; settling a renamed link needs >= 4 of LP's five HLTV
  player ids in BARCA's lineup, otherwise the pick stays pending (never voided by the clock).
- Settlement per platform (platform_rules.py, Underdog published rules): a forfeit voids only inside the line's maps; a no-show on
  a played in-scope map voids. PrizePicks CS2 rules are in-app only: those forfeit / partial no-show cases stay pending
  (result.rule_pending), never guessed. Lines with no platform keep the previous rule.
- Entry rules: both platforms need picks from 2+ teams (batch builder `batch-4`, manual slip copy and /api/slip_log refuse
  one-team entries; Studio already one pick per team); Underdog same player same side refused; unverified combinations are
  recorded for admin only.
- Slips: one lock rule everywhere = the earlier of the platform's listed start and the graded match start (never identity);
  identity = match_id, else slug, else teams + UTC date; a slip's combined chance = product of each leg's SHOWN chance x (1 -
  push), so the old pipeline's FORM FIGHT halving (which changes the shown chance) is the chance the slip uses.
- Moneyline store `mlstore-2`: one lookup over live + archived quotes; archive moves re-verified before delete (crash-safe);
  alerts for stopped writes (> 30 min), live size > 80% of cap, disk < 1.5x floor (admin / health only); the 2026-10-17..23
  gap rows stay immutable.
- cands_report prints each reached look on its frozen first-W cohort (report only).

## Shadow logging: rm-1 / th-1 (CS2 model tag unchanged: `aa6696d5d6`), 2026-10-23 - shadow only, no model change

rm-1 (rounds-mixture distribution: live mean, kills mixed over a pre-match rounds + overtime distribution; logged for kills Map 1,
kills Maps 1-3, HS Map 1) and th-1 (thin-history level + spread correction, kills Map 1, < 150 weighted rounds), frozen
2026-10-23 07:45 UTC (cands_shadow.py, constants sha 3d00b8c8...). Logged in forecasts.shadow.cands; live grades byte-identical.
Development (research/cs2_accuracy_2y/CANDIDATES.md): rm-1 beats live HLTV-wide in every fold (kills Map 1 +0.0423 nats) but shows
no measurable real-line gain (+0.0004 [-0.0024, +0.0030], 2,692 units); it shifts picks toward Unders as a by-product (not a
promotion reason). Forward rule (CHALLENGERS.md): reviews at 300 / 600 / 1000 distinct forward matches from this deploy; promotion
only with a forward real-line log-loss gain interval > 0, Brier and favoured-side calibration not worse, coverage identical; the
owner decides. No refit or constant change without a new version.

**[Scope correction 2026-10-23, AMENDMENT_2026-10-23 A1]** The sentence above mixes populations: "beats live HLTV-wide in every
fold" holds for all 6 development cells, and "+0.0004 [-0.0024, +0.0030], 2,692 units" is every development real-line unit (all
scopes, mostly Maps 1-2). The shadow's registered scope is only kills Map 1, kills Maps 1-3, HS Map 1 (rm-1) and kills Map 1
< 150 rounds (th-1); the scope-matched development real-line figure is +0.0029 [-0.0073, +0.0125] (297 units / 21 matches,
inconclusive). Maps 1-2 failed the development gate and is not in the shadow. Decision level amended before any eligible forward
outcome (CHALLENGERS.md AMENDMENT 2026-10-23: one-sided 0.025 / 6 per look, conditions as listed there). No model change.

## Night release 2026-10-23 (CS2 model tag unchanged: `aa6696d5d6`; operational + identity repairs, no model change)

Owner-authorized consolidated release. Replay harness: 257 recent production forecasts (tag aa6696d5d6; perf-cm2 kills/HS,
perf-2-bo3, legacy) regraded with the release code -> 257 identical chance / grade / stake / projection (pick_verdict as logged).
- **LP -> BARCA (match-rules-3, mapping revision map-f6f61118424b):** team_aliases.json "renames": HLTV team 13304 (LP) ->
  14107 (BARCA) valid from 2026-10-21, applied only when LP has no own HLTV match in the window and BARCA has exactly one match vs
  that opponent; never a name alias; LP history unchanged. Evidence: LP's last match 2399205 (2026-10-14), BARCA's first 2399805 /
  2399808 (2026-10-21), the same five player ids in LP's last four and BARCA's two matches. Effect: the PrizePicks 'LP vs paiN'
  lines (2026-10-21) link to hltv:2399805 and can settle; a Thunderpick quote for that match can now link.
- **lm-0 shadow (CHALLENGERS.md, frozen 2026-10-23 06:08 UTC):** the legacy Over margin stays 1.0 kills / 0.6 HS live; a shadow
  regrade with the margins at 0 is logged for legacy-pipeline grades only (raw Over/Under/push stored apart from side/grade/units).
- **Board / card / match table / slip consistency:** card carries graded_model + match_id; one pick = one slip identity across
  board / card / Studio; card slip legs keep the platform's start; "excl. push" on whole-number lines everywhere; "Your side" vs
  "Graded pick" labelled when a card is opened on the other side. Display only.
- **Moneyline snapshot store (mlstore-1):** writes had stopped at a 500 MB FILE-size cap (628 MB); cap now on pages in use (900 MB)
  + a 400 MB free-disk floor; raw quotes > 7 days archived to verified gzip files (rows used by evaluation kept live; deletes only
  after a verified manifest); the outage interval is recorded per platform in ml_gaps (no backfill - no genuine copy exists).

## `aa6696d5d6` — bug-fix release (no model change): CS2 accuracy audit fixes (cs2acc-1), 2026-10-23

Base: `f663af8917`. Bug-fix release (no model change): no parameter, coefficient, band, threshold, cap or factor changed; the
cm-2 / hs-cm2 model (cm1.py, cm2.py, cm2_model.json) is unchanged. Source: research/cs2-accuracy-2y AUDIT.md (AU-1) and
UNDER_TRACE.md. Each fix has a regression test (tests/test_au1_duplicate_units.py, tests/test_cs2acc1_fixes.py).
- **D1 duplicate P1 units (evaluation only, no grade changes).** identity rule 5 (identity.RULE_VERSION 5): an hltv-<id>
  record and a BO3.gg-slug record of the same player on the same team with starts within 60 minutes are one evaluation match.
  Fixes the 8 units of MARKandLARRY 2026-10-12 (BRACE, micalis, sav, yourwombat) scored under both
  'martyrdom-vs-markandlarry-12-10-2026' and 'hltv:2399144'. Two BO3.gg slugs are never merged, each hltv id joins one slug,
  a team's same-day series 3 h apart stay two (FORZE Reload 2026-10-14 guard). The learning ledger re-keys once on the
  version change (_migrate_unit_identity; old ledger kept as ledger_v4_*).
- **Player aliases (I3).** hltv.PLAYER_ALIASES, exact names, used only when HLTV shows the aliased player on the graded team:
  Techno4K = HLTV Techno (20275, The MongolZ), brain = HLTV Brain47 (23294, Phantom Academy). dev1ce not added (owner decision).
  Lines that can change: these two players' lines (they leave the perf-2-bo3 BO3.gg fallback for the HLTV route: perf-2, and
  cm-2 / hs-cm2 for Maps 1-2 where eligible) and their HLTV numbers panel.
- **Team aliases (I5).** team_aliases.json: Orgless Aust = LFO 8 (13976), Sökerorg = LFO 10 (14084), Martyrdom = Fruju (14055),
  each verified on HLTV and BO3.gg (same fixture and event, identical five players). The mapping revision changes (recorded as
  mapping_rev). Lines that can change: matches with these spellings (opponent adjustment, H2H, match linking and settlement
  identity of those teams and their opponents). LP -> BARCA (HLTV 2399805, paiN's opponent 2026-10-21) NOT added: the roster
  is the same, but 'LP' is an exact HLTV team (13304), so a name alias cannot express a dated rename; it needs a separate rule.
- **perf-2-bo3 history window (cosmetic).** cs2_scout's BO3.gg fallback reads opponent history from 420 days before the match
  day (as perf_live), not before today. Lines that can change: perf-2-bo3 lines on matches after today (UTC), by under
  0.01 kills (edge weight e^-3.5).

## Slip builder `studio-4` (CS2 model tag unchanged: f663af8917), 2026-10-22

Slips release (no grade, chance, projection or stake changes): "build around" - settings.must_include (up to 2 board row ids,
each checked by why_excluded, the batch's both-sides rule and the other pin; left-out ids reported as pinned_left_out); every slip of
that build holds the eligible pins (stored per slip as built_around). Pins skip the batch's no-repeat / overlap caps (the member
asked for them in every slip); in-slip rules (one pick per match / player / team, never both sides of a stat) still apply.
Also: Verify refuses replaced / changed / dismissed slips (no copy text); copy text header "<Book> - n-pick entry - standard lines -
1Time grader" (no internal ids); member slip-copy logging fixed (slip_key without a board id); Studio legs on HLTV-only matches
settle (board rows carry settle_slug = BO3.gg slug else hltv-<id>); LoL batch keeps building past one failing slip.

## `f663af8917` — audit fixes (65 confirmed bugs) + hs-cm2 (HS Maps 1-2 on cm-2 kills), 2026-10-21

Base: `794a775f51`. Two kinds of change; no parameter, coefficient, band, threshold or cap changed.

**1. hs-cm2 (model change, passed its registered rule).** research/hs_cm2_2026_10_21 (protocol e7e5e12, result c83d446):
HS Maps 1-2 lines on the HLTV route take cm-2's kills (lambda, spread 1.4757 x sqrt) and HS per kill from the same cm-2
tables (cm1.hs_ratio, k_hs 25) under the live HS | kills beta-binomial (kappa 100). Nothing fitted. Hold-out (matches from
2026-10-17): HLTV-wide HS MAE gain +0.063 (95% +0.020, +0.105; mostly players with no N0 history - established players +0.015,
n.s.); P1 offered lines (580, 70 matches) log-loss gain +0.0049 (-0.0013, +0.0112). It projects HS slightly higher (Over lean).
Version `perf-cm2` (same as kills Maps 1-2); perf-2's numbers saved as `perf2`; ineligible lines stay perf-2 with the reason.
Rollback: `CM2_HS_LIVE=0` (HS only) or `CM2_LIVE=0` (all cm-2).

**2. Audit bug fixes (2026-10-21 audit: 16 reviewers, every finding re-checked by 1-3 independent verifiers; 65 confirmed).**
Grade-relevant ones (each with a regression test):
- Cards / grader: H2H no longer crashes on an HLTV-only meeting whose headshots are not scraped (HS lines that errored now
  grade); a very hot form trend no longer crashes performance-model lines (old-pipeline-only number); benched-on-profile
  players are not stand-ins (benched players ignored); the AWPer HS gate retries the player's own team for stand-ins;
  Polymarket / PandaScore opponent-only fallbacks respect the book's start; a background refresh no longer replaces a
  PandaScore-found match with SCOUT; nearby-line chips show the card's letter.
- HLTV / projection: namesake player choice uses team ids/aliases and recent maps; two HLTV teams sharing a name are no longer
  picked arbitrarily; NULL-kills/score player rows filtered (no crash to the old pipeline); a shrunken N0 evaluation is refused
  (last verified set kept); events-lookup timeouts are transient (no silent LAN/online change); context lookups serve the last
  good copy; cm-2's team id has a last-good fallback.
- Odds: Thunderpick win chance oriented by the current team index (never the opponent's); a hashed-id quote survives HLTV
  listing the match.
- Lines: one failed PrizePicks direct read no longer swaps in the scraper's older copy; Underdog records which sides are
  offered (an Under that cannot be placed is no longer staked); a PrizePicks Under that opens after grading regrades at once;
  board grades re-read their row (moved lines graded at the current line).
Everything else (server, memory caps, timeouts, settlement storage, web pages): no grade change. Full list per finding:
scratchpad audit_sorted.json; commits e48343a, 180b6e8, abdf057, 6a36212, e956815, 475514f, ed84924, 72baaa5.

LoL (not in this tag; lol-1f unchanged): live features now use the league of the match being forecast and Elo keyed by team id
(both = the tested A7.1 definition); worker stages isolated; settlement waits for complete scoreboards.

## `794a775f51` — cm-2 live: opponent lookup by the shadow's rule + HLTV blips stay transient, 2026-10-20

Fix to `8404c86d3c` (live 01:14-~01:45 UTC). Only `cs2_scout._cm2_live` changed.
- **Opponent id:** the live perf-2 read gives no opponent id when every one of the opponent's maps sits outside N0 (the pin),
  so 23 of 259 kills Maps 1-2 forecasts on `8404c86d3c` fell back to perf-2 ("own team or opponent not identified in HLTV")
  although cm-2's full-history tables have the team. cm-2 now takes the opponent exactly as the cm-2 shadow record does
  (perf_shadow.build): the live read's id, else the canonical id by name. perf-2 itself is unchanged (still N0).
- **Transient rule:** an HLTV database error during cm-2's team lookup is re-raised to `_perf_input` (retry, then keep the
  last grade) instead of quietly grading on perf-2. No tables = no lookups (perf-2, reason saved).
- No thresholds, bands, caps, stakes or the cm-2 fit changed.

## `8404c86d3c` — cm-2 projects CS2 kills Maps 1-2 live (`perf-cm2`), 2026-10-20

Owner decision 2026-10-20 (answer "1" to: promote cm-2 now for kills Maps 1-2, overriding the 300-match review rule).
This is an explicit owner override, not a passed review: cm-2's registered forward review (300 matches) has not been reached.

- **What changed:** kills Maps 1-2 lines on the HLTV route take their projection AND spread from cm-2
  (`cm2.projection`, artifact `6e586047c5b1823a`, the frozen 14-feature fit; sd = 1.4757 x sqrt(lambda)). The grade's
  `projection_source` is `perf-cm2`. The chance still goes through the same grader path (discretised normal, kills cap
  78%, push handling) and the same stake rules; no thresholds, bands or caps changed.
- **Unchanged:** HS lines, Map 1, Maps 1-3, the BO3.gg fallback (perf-2-bo3), LoL, settlement.
- **Kept beside it:** every perf-cm2 projection saves `perf2` (perf-2's version, lambda, sd, rate, opponent factor,
  rounds) and `cm2_live` (features, inputs, tables sha, artifact sha). A line cm-2 cannot forecast (environment unknown,
  team / opponent not in HLTV, tables not built, any cm-2 error) stays on perf-2 and saves `cm2_live.ineligible`.
- **Comparison continues:** the fh-1 shadow keeps replaying perf-2 on every line (perf-cm2 lines are checked against the
  saved `perf2` numbers); the cm-2 shadow record and its forward clock (`cm-002-9f1db397`) are unchanged.
- **Model tag:** cm1.py, cm2.py and cm2_model.json are now part of the model hash (picklog._model_version).
- **Pre-release impact (production fh-1 records 6102-7301, 738 kills Maps 1-2 lines):** cm-2 computed 738 / 739
  (1 player not in HLTV). Projection change: mean +0.22, median +0.10, sd 0.98 kills; 41 over 2 kills, none over 4.
  Lines at 55%+: 349 -> 371; 57%+: 255 -> 255; 63%+: 69 -> 73; Overs among 55%+: 135 -> 168. Side flips 140.
- **Evidence (supporting, not a passed review):** development MAE 6.238 -> 6.101; real-line eligible kills log-loss gain
  +0.0159 (95% +0.0058, +0.0264); forward cm-2 +0.0097 on 11 matches. The perf-3 projection fix failed its hold-out
  (research/proj_fix_2026_10_20).
- **Rollback:** set `CM2_LIVE=0` on Render (one step, no deploy), or revert this commit. Old forecasts are never rewritten.

## `c36104d079` — BO3.gg environment correction (`bo3-env-2`), 2026-10-18

Base: live tag `807a289529` (main `0fc44c2`). The only grading change is `cs2_scout.py`: the BO3.gg history rows behind
**perf-2-bo3** projections (players HLTV has no history for).

- **Before:** each historical map's environment was `(map label or match label) == "lan"`, so an absent or unexpected
  label made the map an ONLINE map.
- **Now (`hist_env`):**
  - only "lan" / "online" (or a boolean) count;
  - the map's own label comes first, then the same historical match's verified label (its tournament type);
  - tonight's environment is never used for an earlier match;
  - anything else stays unknown.
- perf.project already keeps unknown maps in the overall history and out of both the LAN-only and online-only history.
  The HLTV path already did this (`verified-history-1`); the BO3.gg path did not.
- **Changed cohort, by construction:** perf-2-bo3 forecasts whose match tonight is ONLINE and whose BO3.gg rows include at
  least one map with an unknown environment.
  - Their online-only history loses those maps; the overall rate is unchanged.
  - With all labels known, the rows are identical to the old rule's (tested).
  - For a LAN tonight, the old False and the new None are both outside the LAN subset; this was measured on the fixture,
    not assumed for every input.
- **Saved before/after on identical inputs:** every perf-2-bo3 projection now saves
  - `env_rule` (bo3-env-2);
  - `env_labels` (LAN / online / unknown map counts);
  - and, when any label is unknown, `env_rule_before` = the old rule's lambda and rate, from the same inputs at the same
    moment.
- Old forecasts and settlements are never rewritten. fh-1 snapshots store their rows as saved, so old records replay as
  they were. cm-1 and cm-2 are unaffected (HLTV tables only).
- No weights, thresholds, bonuses or stake rules changed. This is a correctness repair, not an accuracy claim.

## Unreleased correctness candidate — full audit, 2026-10-18

Based on `1735928`; normalized Git/LF model tag **`807a289529`**, builder **`studio-3`**.
This entry records a local release candidate, not a deployment. Deploy time and first production forecast are not yet known.
See `AUDIT_2026-10-18.txt` for evidence, limits and the release checks.

- Historical NULL environment stays unknown; it no longer enters the online-only rate. Player maps require ten distinct
  players; opponent concession totals require five distinct players with valid kills and round scores. Cache policy
  `verified-history-1` separates these inputs from earlier cached rows. N0/n0-r4 inclusion, weights and thresholds stay fixed.
- Full-history shadow cache keys and environment handling follow the live adapter. New snapshots record `row_policy`.
  Preserve prior snapshots and results; report the new live tag/row-policy cohort separately. No challenger is promoted.
- Maps 1–3 only voids a two-map sweep when the stored format confirms BO3. BO5/unknown-format partial data waits.
  No historical settlements are rewritten by this release.
- Copy checks enforce offered side, identity and freshness; the manual-slip keys include the event. New slip records carry
  the original grade's raw Over/Under/push distribution; saved older estimates retain their numbers and get conditional labels.
- UI repairs cover unavailable sides in Compare, first-map context/H2H, and factual IGL-list wording.

The input corrections can change grades and stakes; they are not a display-only change. The known-environment projection
identity check matched 3,000 cases against the base version. That does not establish an accuracy gain. No outcome-driven
parameter tuning was performed.

Every logged pick and forecast carries `model_version` = the first 10 hex characters of SHA-1 over
`grader.py`, `sim.py`, `cs2_scout.py`, `hltv.py`, in that order, as checked out on the server (LF line endings).
From G8 (2026-10-09) the tag also covers `perf.py`, `perf_live.py`, `scope.py` (appended in that order); from 2026-10-11 also `hltv_store.py`;
from 2026-10-13 also `market_odds.py`, `thunderpick.py` (the market input can come from Thunderpick), and from `6f6e2d39d7` also `pick_verdict.py` (side / grade / units);
from `23bea2fe37` also `bo3.py`, `roles.py`, `polymarket.py`, `oddspapi.py` (BO3.gg rows, the AWP role and the fallback market input move grades). Which source actually
supplied a forecast's win probability, and under which odds policy, is saved per forecast in `inputs.odds_provenance`.
A Windows checkout computes different (CRLF) hashes, so always compute tags from `git show <commit>:<file>`.

**Keep every exact tag when reporting.** Tags can be pooled only inside a "same grading behaviour" group, and only
on the evidence listed. To replay a forecast:
1. Check out the commit for its tag.
2. Feed the forecast's stored `inputs` (in `forecasts.inputs`, from 2026-10-08 00:54 UTC) to `grade_leg`.
3. Use the config snapshot for that tag (`model_versions.json` on the data volume).

**Odds-source policy activations (separate from model versions - a policy can switch while a model version is live).**
Measured from production records (policy_log / policy_events, the forecast log and the Thunderpick request log):

| Odds policy | Activated (UTC) | Model version live at activation | First forecast using Thunderpick | Basis | Ended |
|---|---|---|---|---|---|
| `tp-first-1` | 2026-10-13 13:33:00 (automatic) | `acbe039647` (no forecast of that version used Thunderpick) | 13:40:11, forecast 5867, version `4f00a300a1` | price agreement with exchange prices (correlation-based) | replaced by `tp-first-2` with `6f6e2d39d7` |
| `tp-first-2` | at its first activation after the `6f6e2d39d7` deploy - recorded in `policy_log` (evidence-gated: label rule + tested series meaning on >= 15 BO3 matches + inferred timezone + sanity gate) | `6f6e2d39d7` | after activation | see THUNDERPICK.md Status | - |

**Performance-model input (HLTV dataset) revisions (separate from model versions - the data can change without a code
change; every forecast records `data_rev`, and from `23bea2fe37` its `perf_input=` part names the pinned revision).**
Evidence: HLTV_COVERAGE.md ("Staged before/after replay - results", "Controlled rollback").

| Perf-model input | Live from (UTC) | Until | Definition | Status |
|---|---|---|---|---|
| top-200 scan coverage (= N0) | the 2026-10-11 Render rebuild | 2026-10-13 00:49 | matches with both teams in the scraper's VRS top 200 | approved release state |
| partial N (backfill loading) | 2026-10-13 00:49 | 04:26:15 | N0 + part of the backfill; 315 forecasts (data_rev matches 9,658 ... 27,964; complete export - an earlier partial export gave 367) | **unintended activation** - no staged revision, no approval |
| N (repaired history) | 2026-10-13 04:26:15 (first forecast with data_rev matches >= 28,000) | 2026-10-14 22:53:13 (the `23bea2fe37` deploy) | N0 + 19,590 backfill matches + every-tier scan since | **unintended activation** - live before its validation / activation gate |
| N0 pinned, rule `n0-r3` | 2026-10-14 22:53:13 (`23bea2fe37`, commit d1eef32; first answer of the new version) | the `6b6a43f2a6` deploy | as n0-r4 below, except that a match with NO raw page counted as the seed: 3 rows of a new source ('cito', dated 2026-10-14, discovered 22:24 UTC) entered without the rule (pre 8,600) | **defect found by the post-deploy check** - forecasts of `23bea2fe37` read these 3 matches (136 live forecasts by 23:07 UTC); report `23bea2fe37` separately |
| N0 pinned (`perf_live.INPUT_REV`, rule `n0-r4`) | the `6b6a43f2a6` deploy | - | a RECONSTRUCTED pre-repair input policy (not an exact historical restoration), as an INCLUSION list: the known original set kept exactly (matches first fetched before the backfill began; 8,597 on production - the 2026-10-11 seed has raw pages), plus later-fetched matches dated on or after 2026-10-12 whose both teams were in the VRS top 200 of the stored daily team_rankings snapshot on or before their first-fetch day (UTC), by HLTV team id; a missing snapshot = out; a match with no raw page = out; everything else out, incl. any match not evaluated yet (fail closed, never another dataset) | controlled rollback to the APPROVED INPUT POLICY - not a claimed accuracy gain (the 23-match comparison was inconclusive); the repaired data stays in storage. Production read-only check 2026-10-14 ~23:10 UTC: N0 = 8,642 of 28,244 matches (pre 8,597; later arrivals: 45 in, 19 outside the top 200, 19,580 older history; 3 without a raw page out), sha dc7e6a488fc8 |

**Mixed revisions (from `23bea2fe37`; rule n0-r4 from `6b6a43f2a6`).** ONLY the performance model reads N0. The last-10 / H2H records, the stake checks
(maps played, last map date, AWP share), settlement and display read the full tables (repaired history incl. the
backfill and the every-tier scan). Every grade carries `input_revisions` per component and every forecast's `data_rev`
reads `matches=...;max_id=...;max_date=...` (full tables) `;records_input=full;perf_input=N0/n0-r4:pre=..;late_in=..;
history_out=..;late_out=..;no_snapshot=..;no_teams=..;no_raw_page=..;snapshots=..;sha=..` (n0-r3: no `no_raw_page`) (+ `;STALE evaluated <time>` while a refresh
fails). The grader as a whole is NOT on "the old history".
**Limitations of N0 (why it is reconstructed, not exact).** The pre-repair scan compared lowercased team names with the VRS
list it fetched live AT SCAN TIME (its stored team_rankings only as a fallback); N0 uses that stored copy, one snapshot per
UTC day from 2026-10-11 (intra-day ranking changes are invisible; equality with the live list at each scan cannot be
verified) and HLTV team ids instead of names. Matches ingested before 2026-10-12 21:27 UTC are the known original set,
taken as approved without re-checking the rule. Details: HLTV_COVERAGE.md "Controlled rollback".
**d88cc8dd8e** was the tag of this release before the final changes (n0-r3, the 429 backoff, the outage card); it was never
deployed and no forecast carries it.

Affected forecasts = every forecast logged from 2026-10-13 00:49 UTC until the `23bea2fe37` deploy (2026-10-14 22:53:13
UTC) with data_rev matches >= 9,658; their saved inputs and grades are kept as logged (nothing was altered).
**Complete count** (2026-10-15, from the paged export /admin/forecasts_page.json: forecasts 1..26,575, gapless, cutoff
2026-10-15 01:05:40 UTC, joined to the picks export for the origin; member = a member card, board = the Prop Board's own
grade (test=2), load test = test=1). By the dataset revision each forecast records (data_rev):

| Revision read by the performance model | Model version | Logged (UTC) | Member | Board | Total |
|---|---|---|---:|---:|---:|
| partial N (matches 9,658-27,999) | `1088faf157` | 2026-10-13 00:49:50 - 04:23:06 | 203 | 112 | 315 |
| N repaired history (matches >= 28,000) | `1088faf157` | 2026-10-13 04:26:15 - 13:19:50 | 172 | 76 | 248 |
| N | `acbe039647` | 13:28:01 - 13:37:35 | 114 | 41 | 155 |
| N | `4f00a300a1` | 13:38:55 - 13:45:17 | 110 | 41 | 151 |
| N | `822a6b4505` | 13:48:42 - 13:54:44 | 111 | 41 | 152 |
| N | `17e5e85837` | 14:00:16 - 18:08:25 | 341 | 308 | 649 |
| N | `6f6e2d39d7` | 2026-10-13 18:10:12 - 2026-10-14 22:52:18 | 6,546 | 12,074 | 18,620 |
| **affected: partial N + N** | | | **7,597** | **12,693** | **20,290** |
| N0/n0-r3, 3 'cito' matches in (pre=8600) | `23bea2fe37` | 2026-10-14 22:52:52 - 23:59:31 | 102 | 582 | 684 |
| N0/n0-r3 exact (pre=8597) | `23bea2fe37` | 2026-10-15 00:14:42 - 00:35:34 | 6 | 46 | 52 |
| N0/n0-r4 | `6b6a43f2a6` | 00:38:09 - 01:00:44 (to the cutoff) | 61 | 465 (+1 load test) | 527 |

The 3 N0-scan forecasts logged in 00:49-04:26 (matches < 9,658) and the 5,019 forecasts before 00:49 are not affected (5,019 + 318 + 19,975 + 736 + 527 = 26,575).
`23bea2fe37` began logging at 22:52:52, 21 s before its first answer to a member (the new instance grades while the old
one still serves). Forecasts after the cutoff (`6b6a43f2a6` to 01:11, `a310d76b55` and later) are not in this export.

Every forecast also saves its own `odds_policy` (e.g. `odds-source-2|tp-first-2`), `mapping_rev` (team-alias / matching
revision; old mapping states kept in picks.db `mapping_revisions` for replay) and `odds_sig`; from `6f6e2d39d7` a change
of any of them is a new forecast row. **Alias changes before this were NOT versioned:** commit dd75d0a (13:54 UTC,
team_aliases.json: BB Team / MongolZ / EA Copenhagen) changed odds selection for some lines under tag `822a6b4505`.

| Tag | Commit | First committed (UTC) | Grading-behaviour group | Evidence / note |
|---|---|---|---|---|
| `110c4ed1da` | f9c2072 | 2026-10-07 03:11 | G1 frozen | The freeze: spread x1.2, continuity fix, Over margin 1.0/0.6, rest +4%, LAN/online-only stats |
| `38c4271737` | 535d0b4 | 2026-10-07 03:18 | G1 frozen? | Admin veto backtest only (hltv.py) - not re-tested for identity |
| `2dff48ab19` | 0c3a745 | 2026-10-07 03:20 | G1b | Map predictions calibrated (weight 0 in the grade); BO1 LAN/online via HLTV events - can change the environment for BO1 titles |
| `d408f04949` | 4bfb153 | 2026-10-07 03:31 | G1b | Map 1 display record (display only) |
| `34af63e159` | f105ce0 | 2026-10-07 ~04:31 | G1b | Role lookup added to hltv.py (board/slips only) - same grading |
| `d408f04949` | 5bdc59c | 2026-10-07 04:35 | G1b | hltv.py restored exactly - same tag |
| `6021f88807` | 33c01c7 | 2026-10-07 05:01 | **G2** | BUG FIX (owner-approved): last 10 in tonight's environment reaches back a year - changes inputs |
| `9abfe8cf5f` | 856f12b | 2026-10-07 05:14 | **G3** | BUG FIX completed: last 10 = usable series only - changes inputs |
| `e4a0a0d278` | acc882a | 2026-10-08 00:44 | G3 | Logging only: raw Over/Under/push and fix_v2 comparison - live output identical to 9abfe8cf5f on 6,000 cases |
| `11edec8d68` | d4397e3 | 2026-10-08 00:59 | G3 | Refactor only: Maps 1-3 mixing as named functions (mix_p_more_live / mix_three) - live output identical to the frozen grader, fix_v2 identical to e4a0a0d278, on 6,000 cases each; hand-calculated Maps 1-3 example reproduced exactly |
| `f80baad46e` | 5a3ced6 | 2026-10-08 01:02 | **G4** | BUG FIX (owner): a total exactly on a whole line is a push - the last-10 record's n leaves pushes out (form fight / tape fight). Changes grades on WHOLE lines only; x.5 lines identical to G3 |
| `beb4b5ba0c` | ea74078 | 2026-10-08 01:12 (push time below) | **G5** | Environment revision UNDER EVALUATION: no online +6% when the base rate is fully online stats (the +6% was fitted on all-maps projections). Comparisons on identical inputs: online_none (old) and online_taper (provisional). Changes grades for fully-online players only; tonight's replayable board: Over bets 26 -> 10. Not claimed to improve accuracy |
| `4a9d15b1fa` | b24c4ed | 2026-10-08 22:10 | **G6** | PROJECTION UPGRADE: performance model perf-1 (perf.py) drives Maps 1-2 kills + HS projections and spreads; Map 1 / Maps 1-3 stay on the old pipeline. Old pipeline logged beside every forecast as `legacy`. Evidence before deploy: held-out HLTV months (80% intervals 79-83%), 600 verified board lines (Maps 1-2 projection error 5.08 -> 4.83). Final confirmation: matches from 2026-10-09 on |
| `2391c7f756` | (perf-1 transparency) | 2026-10-08 22:21 | G6 | Labels only: Maps 1-2 grades falling back to the old pipeline (no HLTV data) say so; the kills cap is labelled when it changes the shown chance; raw model chance kept. Grades identical to 4a9d15b1fa |
| `25e9e825c6` | (candidates) | 2026-10-08 22:30 | G6 | Comparison-only candidates added (perf2_hs, perf-1-bo3, then perf_map1 at 22:42 - log only); grades identical to 2391c7f756 |
| `457dc4bfab` | 09bcdd3 | **2026-10-08 22:51 (live)** | **G7** | RELEASE, PROVISIONAL: perf2_hs headshot distribution live on Maps 1-2 HS; perf-1-bo3 live for players HLTV lacks; one forecast per card (simulation's overall chance = the grade's). NOT promoted: Map 1 candidate (tied/worse). Rollback: redeploy commit 8441f0f (tag 25e9e825c6). 59/59 production forecasts replay identically |
| `a64083e3c2` | 0c25277 | **2026-10-11 (live, Render)** | G8.5e (same grading) | lambda_maps12 = Maps 1-2 equivalent on every scope (reporting field). Grades identical to fa0ff604d2 - pool. Host moved from Railway to Render (cs2-scout.onrender.com); HLTV database rebuilt on Render Postgres from the Oct 8 export |
| `af09e740c8` | 413ff92 | **2026-10-11 (live, Render)** | G8.5e (same grading) | Transient-failure hardening (hltv.py / cs2_scout.py in the hash): pooled connections, half-open breaker, failed lookups never cached, HLTV blip = flagged transient grade and the board keeps its last grade or hides the line. grade_leg output on identical inputs unchanged (identity tests). Grades identical to a64083e3c2 - pool |
| `fe063dc2e9` | 1c539e2 | **2026-10-11 (live, Render)** | G8.5e (same grading) | Outage hardening follow-up (review): HLTV's own LAN/online label or transient; lost stake inputs = transient; tainted context rebuilt soon; pool 16 + probes one at a time. grade_leg output on identical inputs unchanged. Grades identical to a64083e3c2 - pool |
| `694348fd49` | f883259 | **2026-10-11 (live, Render)** | G8.5e (same grading) | Stored copy of every HLTV answer on the data disk: an HLTV outage (also across a restart) grades from the last good answer - identical output. Tag now also hashes hltv_store.py. Grades identical to a64083e3c2 - pool |
| `313626ab10` | 4724395 | **2026-10-11 (live, Render)** | **G8.5f** | OWNER-DIRECTED FIX: regional extension tag from the roster (3+ players of one country / grouped region; North America grouped); HLTV team flag only as fallback. Changes the regional series for opponents whose org flag differed from the roster (e.g. NRG Canada -> North America) - not pooled with G8.5e for regional-series cohorts |
| `e94c632358` | cd56756 | **2026-10-12 (live, Render)** | **G8.5g** | OWNER-DIRECTED FIX: regional extension search reaches 200 past opponents (was 40), last 12 months; mixed rosters get their region (3+ players); thin country tags filled with same-region series as context only (never a grade input). perf-2 grades identical (regional is context there); older-model fallback grades can change where more same-country series are now found |
| `0d6b117256` | 4c176a4 | **2026-10-12 (live, Render)** | **G8.5h** | OWNER-DIRECTED: Europe stays on country flags - no Europe region tag or European region fill-in (supersedes that part of e94c632358, which was live for minutes). 200-opponent search + 12 months kept. perf-2 grades identical (regional = context) |
| `c80ac64bc8` | 8584249 | **2026-10-12 (live, Render)** | **G8.6** | BUG FIXES (audit, each refuted independently + regression test): same-match 3U cap really holds; forfeited maps out of last-10 / KPR; HLTV id with no maps -> BO3.gg provisional, not pro average; stand-in rules on every match path; exact team matching in settlement / H2H; benched not 'same roster'; H2H rows on HLTV numbers. Changes stakes (cap) and some thin-history / stand-in grades; perf-2 projections otherwise identical |
| `a310d76b55` | ea50391 (pushed 2026-10-15 01:10:17 UTC; the new version answered from 01:11:30); server-only follow-up (tag unchanged): card / board / match table stake by the match id, graded_sides for the 'no longer offered' label | 2026-10-15 | **G8.9c** = G8.9b + outage repairs | Owner 2026-10-15: (1) odds policy odds-source-3 (E2): a Thunderpick blip with a fresh, correctly matched fallback (existing Polymarket / OddsPapi rule) grades on that fallback - not transient, provenance.blip recorded, fallback_reason "Thunderpick quote not current (feed blip) - fallback odds used", its own source and quote age, market effect as recorded; only a blip with no eligible fallback is held (E1). Was: every Thunderpick-listed match held during a blip (market_odds.select marked any fallback transient), which froze those lines on stale / old-version grades while 429 cooldowns lasted 30 min. (2) No automatic esport/cs2 probes (thunderpick.AUTO_POLL = csgo); budget, cooldown, backoff cap and Retry-After unchanged. (3) A side the feed does not offer: board / card / match table say "Unavailable—side no longer offered" (kept) or "…side not offered"; excluded from bets, best plays, the same-match cap, copying and every slip path; the grade stays recorded. Report separately from `6b6a43f2a6`. Offline end-to-end harness on the final merged code (old = the pre-audit live code): 0 unexplained differences in all 10 scenarios, 64/64 lines grade the same on old inputs; covered: fresh Thunderpick, stale with an eligible fallback (E2: graded on Polymarket, not held), stale with no eligible fallback (held, E1), a graded Under the feed then dropped ('no longer offered'), recovery (delayed by the progressive cooldown, E2 bridging). The production fallback path had not occurred naturally at release close. |
| `77d2cdf508` | c27b83e (pushed 2026-10-16) | 2026-10-16 | **G8.9c (grading code unchanged)** | Thunderpick poll pace only: after a 429 the endpoint carrying quotes stays at 150 s (inside the 180 s quote life) for 6 h instead of returning to 60 s when the 30-min cooldown ends (2026-10-15 22:11-00:08 UTC: Thunderpick usable ~37 of 120 min - every cooldown re-tripped the provider within 2-13 requests). Grader, performance model, odds selection and verdict code identical; the market input can be Thunderpick more often (fewer rate-limit gaps). Report separately from `a310d76b55` (exact-tag rule). Same commit, outside the tag: the member site shows no unsure labels (owner 2026-10-16); slip studio studio-2 builds the count asked for. |
| `9cfcbd217a` | 8672c92 (pushed 2026-10-16) | 2026-10-16 | **G8.9d** | OWNER-DIRECTED (2026-10-16): Thunderpick quote life 180 s -> 75 min (odds up to about an hour old are shown AND graded - bookmaker price, 1.5U market-quality cap), and the HLTV scraper's saved read (thunderpick_snapshots, one read per props run from GitHub, hltv-scraper 593ffeb) is taken in like the poller's own answer when it is newer. Why: Thunderpick's edge refused this server on every request from 2026-10-16 00:08 UTC (shared Render IP). More grades can carry a Thunderpick market input (and its 1.5U cap) than under `77d2cdf508`; grader / performance-model / verdict code unchanged. Report separately. |
| `6b6a43f2a6` | 1baad4c (pushed 2026-10-15 00:36:38 UTC; the new version answered from 00:38:11) | 2026-10-14 | **G8.9b** = G8.9 + two post-deploy fixes | Post-deploy checks of `23bea2fe37` (owner-approved second deploy): (1) N0 rule n0-r4 - a match with no raw page is never the original set (3 'cito' rows dated 2026-10-14 had entered without the rule; read-only production check: pre 8,597 exact, N0 8,642, 0.93 s); (2) the outage card's saved-grade lookup: the match id decides when both sides know it (Underdog listed WBT vs ENCE at 14:00, BO3.gg 12:00: 3 of 12 sampled blip cards said 'no saved grade' although the board kept one). Only performance-model projections of players / opponents with a no-raw-page match move (offline delta vs d1eef32: projection fields only, no side / grade / stake change in the fixtures; every other difference is the revision label or Thunderpick harness timing - thunderpick.py identical). Same grading behaviour as G8.9 otherwise; report the tags separately. 928 tests. Post-deploy verification: pin N0/n0-r4 pre=8597, no_raw_page 0 (the 3 'cito' rows now have raw pages); bounded smoke test 40 members, 160/160 HTTP 200, card p95 1.68 s. |
| `23bea2fe37` | d1eef32 (pushed 2026-10-14 22:51:51 UTC; the new version answered from 22:53:13; superseded by `6b6a43f2a6`) | 2026-10-14 | **G8.9** audit fixes + N0 input pin | OWNER-APPROVED AUDIT RELEASE (every fix has a regression test that failed on `6f6e2d39d7`). GRADING CHANGES: (1) performance-model input pinned to N0 (rule n0-r3, fail closed; a reconstructed pre-repair input policy, not an exact historical restoration; validated read-only on production) - controlled rollback of the unintended backfill activation, restoring the approved input policy, not a claimed accuracy gain (table above; mixed revisions labelled per component); (2) inputs: one series never counted twice in last-10 / H2H (both teams' canonical identity + same day + ordered Maps 1-2; ambiguous look-alikes pair only on identical per-map kills, otherwise quarantined; a BO3.gg series listing one map twice is quarantined and HLTV's record counts once), empty BO3.gg scoreboards no longer cached for good, tonight's LAN/online label only from the graded match, environment last-10 over the 12 months before the match, namesake / academy / AWP role / opponent / book opponent by canonical team ids + verified aliases (never substrings), LAN/online blend idempotent on cached contexts (old pipeline), stored copy keeps its query window, a failed HLTV read is transient (never a silent switch to BO3.gg rows), roster confirmation from the graded match's active lineup (unknown stays unknown), rank band by exact names; (3) grader: a performance-model line is never NO GRADE for fields that model doesn't use (sample gate 0U), 50.0% ties by the model's raw chance, no flags claiming unapplied old-pipeline steps, BO3 Maps 1-3 simulation scripts 2-1 / 1-2 only; (4) odds: a Thunderpick blip (event exists, quote stale / endpoint empty / rate limited / failing) is transient like an HLTV blip with NO time limit - board keeps the line's last grade or hides it, card notice, never logged (owner decisions 2026-10-13/14); recovery inside the unchanged budget (429: progressive backoff with Retry-After as its minimum and a persisted 429 streak, so a sustained 429 stays at the 30-min cap; a failed poll waits for both the cooldown and its rate-limit step; one request in flight; never-event endpoint probed every 30 min); fallback odds by canonical team ids + aliases (no squads / academies), live / ended Polymarket events skipped, exact stat names on every feed path incl. the PrizePicks backup copy; (5) sides: Less offered only where the platform feed offers it for that exact line (board AND card); (6) provenance only: detail.market_effect records whether the selected odds changed the projection, probability or stake; (7) end-to-end harness findings, fixed: run_player overwrote the player's slug with the team page's (the AWP hit-group check read the wrong stats - live before the audit), one org-affix rule across hltv / matchid (+ Clan, E-sport: BO3.gg 'FaZe Clan' = HLTV 'FaZe'), a genuine BO3.gg-only rematch is kept when its HLTV look-alike is already paired, and an outage card has no grade of its own: the board's saved grade of exactly this pick (player, match, platform, stat, maps, line, market type, side still offered) with its original time, marked stale, else data unavailable (no side, chance or stake); its temporary projection, chances, ladder, simulation and comparison are withheld; a kept grade is never a slip-studio / shadow-batch / recommended pick and never 'verified' on a member slip (display / slips only - no forecast is logged during an outage). Replay of 910 saved grader inputs: 0 changes in projection, probability, side, grade or stake as saved; on 5,501 perturbed variants every difference is attributed (788 NO GRADE -> graded, 26 0U tie sides), 0 unexplained. Offline end-to-end comparison on identical fixtures (scratchpad e2e/refresh.sh: history, identity, dedup, environment, odds, cold/warm caches, HLTV outage + recovery, Thunderpick stale / empty / recovery, published forecasts): 0 unexplained differences in all 10 scenarios; the 2x2 regrade shows every grade change comes from input assembly (58/58 lines); planted-change controls are detected. Not a production result. Not pooled with G8.8. |
| `6f6e2d39d7` | 411b91f | 2026-10-13 (this release; first forecast time in the release report) | G8.8 odds source `tp-first-2` | Coordinated Thunderpick release. NO projection-formula change for members: perf-2 still takes no market input in any scope. Changes: conservative eligibility (empty / missing / stale / started / BO2 quotes never used), odds re-checked at every regrade (context reuse no longer keeps a stale market input up to 30 min), one selection policy odds-source-2 (Thunderpick -> Polymarket -> OddsPapi live for members / cache for the board -> no market), exact market probability, per-map chance by series format (BO1 / BO5 change the OLD pipeline only - none since 2026-10-11), no false 'projection lowered' market flags on perf lines, pick team = the team he plays for (UNO MILLE label), forecast record with odds_policy / mapping_rev / odds_sig / git_commit, rr-1 shadow candidate logged (FACTOR_AUDIT round 6: PASS -> shadow only). Replay of 945 current-version production forecasts: 0 differences in projection, probability, side, grade or stake. CORRECTION (2026-10-14 audit): the by-format per-map chance DOES change old-pipeline BO1 / BO5 grades whenever the source lists no map prices - always with Thunderpick (that replay's inputs carried Polymarket map prices, so the by-format branch never ran): with map prices removed 48/48 saved BO5 old-pipeline projections and 7 of 47 BO5 Maps 1-3 verdicts change; old-pipeline fallback grades still occur on every scope. |
| `17e5e85837` | 370d63c | 2026-10-13 14:00:16 (first forecast; deploy 48d6b68 13:59:49) | G8.7 odds source `tp-first-1` | Thunderpick restart restore only - grading logic unchanged from `822a6b4505`. At startup each endpoint's last full snapshot is restored from the history with its own retrieval time and hash, only within the 180 s quote age, so a deploy no longer drops current quotes (13:39 UTC: 91 lines fell back to Polymarket for a minute after a restart). |
| `822a6b4505` | b680f05 | 2026-10-13 13:48:42 (first forecast; deploy 646b764 13:48:19) | G8.7 odds source `tp-first-1` | Thunderpick quote freshness only - grading logic unchanged from `4f00a300a1`. A quote is current by its own snapshot's age (<= 180 s): a 429 cooldown no longer voids a fresh quote, one empty answer between full ones no longer wipes it, a feed that stays empty clears its matches; provenance (retrieval time, snapshot sha256) is the quote's own snapshot. Effect: fewer Thunderpick -> Polymarket -> Thunderpick source flips (each flip is a logged forecast); never an older quote. |
| `4f00a300a1` | 3736157 | 2026-10-13 13:38:55 (first forecast; deploy 7fa35e4) | G8.7 odds source `tp-first-1` (policy activated 13:33:00 under `acbe039647`) | Thunderpick ingestion (fixtureId as source id) - selection logic unchanged from `acbe039647`. Policy activated on live evidence: endpoint `esport/csgo` carries CS2 (61 events, competition Counter-Strike; `esport/cs2` empty); main market 'Match Winner', no draws; startTime = UTC (25 matched events, 100% at offset 0); series meaning vs exchange prices of the same matches: 15, MAE 0.0235, corr 0.984. Effect: Maps 1-2 perf-2 projections do not use the win probability - the switch changes their market-quality category (bookmaker rule: SOFT, 1.5U cap) and the shown chance; Map 1 / Maps 1-3 (old pipeline) projections move with p_win. Activation comparison on identical saved inputs: 204 forecasts, 0 grade / stake / side changes (none above 1.5U). Evaluate by `inputs.odds_provenance.selected` / `forecasts.odds_source`. |
| `acbe039647` | 7ad66bd | 2026-10-13 13:28:01 (first forecast; deploy 9b3b550) | G8.6 (same grading until the odds policy activates) | Odds-source selector (market_odds.py) + Thunderpick ingestion/matching (thunderpick.py) join the hash. Odds policy `tp-first-1`: Thunderpick's margin-adjusted series probability replaces the Polymarket input ONLY when thunderpick.policy() is active (timezone and series-winner meaning established from evidence, exact canonical match, current pre-match two-way quote); otherwise the existing Polymarket rule, with the fallback reason saved. While inactive, grades are identical to `1088faf157` (the selector adds only `odds_provenance`, which grade_leg never reads - test_market_odds). Activation is recorded in thunderpick.db (policy_events) with an old-vs-new comparison on identical saved inputs; evaluate forecasts by `inputs.odds_provenance.selected`. |
| `1088faf157` | 0913e67 | **2026-10-12 (live, Render)** | G8.6 (same grading) | Settlement identity by HLTV team id (hltv.py in the hash): settles picks, does not grade them. Grades identical to c80ac64bc8 |
| `fa0ff604d2` | b587208 | 2026-10-11 | G8.5d (same grading) | hltv.py: pooled-endpoint connection (Neon). Grades identical to 70a8247c14 - pool |
| `70a8247c14` | ded1a9b | 2026-10-11 | G8.5c (same grading) | sim.py: Maps 1-3 scripts over three played maps (labels only; chances come from the grade's distribution). Grades identical to 6f26c18ce4 - pool |
| `6f26c18ce4` | d309c5a | 2026-10-11 | G8.5b (implementation fix) | Cached player context now carries the match day and BO format into finish_line: the G8.3 match-day rule applied on fresh grades only - cached ones used today's date |
| `ea44921fd9` | 440708d | 2026-10-11 | G8.5 (Maps 1-3 fix) | Maps 1-3 = maps 1-3 in full: HLTV model x 3 maps (held-out: kills bias -0.59, 80% range 81.9%), no BO3 47% map-3 discount, no 2-map mix; BO3 2-0 voids; BO5 maps 4-5 never count. Map 1 / Maps 1-2 unchanged |
| `c997d119be` | 01503f2, again from a0ece47 | 2026-10-10 to 2026-10-11 | G8.4 (HLTV first) | Map 1 on the HLTV performance model (tied BO3.gg-based: MAE 3.135 vs 3.137 on 186 lines); stake-check inputs HLTV first (AWP share, last map date, Maps 1-2 count), BO3.gg backup. Live again from a0ece47: the PrizePicks reader moved to prizepicks.py (not hashed) and PrizePicks lines are graded on the board - same grading |
| `dd398b4876` | 973bbc8 | 2026-10-10 ~21:30Z to the next deploy | G8.4 + PR #5 (same grading) | PR #5 put the PrizePicks reader in hltv.py (in the hash) - card context only; grades identical to c997d119be. Pool with G8.4 |
| `12f83a9da0` | 1aff90c | 2026-10-10 | G8.3 (implementation fix) | Performance model day = the match day (as in the backtest); live had used today's date, so maps played earlier today were left out until midnight UTC and projections jumped at 00:00 UTC. Member wording / stake display changes are site-only |
| `aedb7b7446` | b398261 | 2026-10-09 to 2026-10-10 | G8.2 (same grading) | Benched players (BO3.gg status 2) recorded on the player block for display (match table, team-kills panel). 595/595 production forecasts replay identically |
| `757f51be04` | c13dc7b | 2026-10-09 19:50Z | G8.2 (same grading) | Search speed-up only (hltv.py index): ~7 ms instead of ~110 ms per distinct search. 618/618 production forecasts replay identically. Rollback: 675a017 (405653024c) |
| `405653024c` | d8f7a80 | 2026-10-09 19:28Z | G8.2 (same grading) | Map predictions (context only) prefer the event's verified pool (latest finished BO3 veto at the same event), else an inferred pool labelled as such. Grades identical to 1118ff120e: 199/199 production forecasts replay identically. Rollback: 9c37c7b (1118ff120e) or bf13754 (G8.1) |
| `1118ff120e` | 56bf17a | 2026-10-09 19:15Z | **G8.2** | Consolidated release. GRADING CORRECTNESS: odd-decimal lines (e.g. 30.2) no longer get a push band - continuity cut floor + 0.5 for every non-whole line; whole and x.5 lines identical to G8.1 (replay below). Everything else is not a grading change: impossible-line validation, active map pool for map predictions (context only), search sharing, data-status wording, diagnostics, shadow M1 ("match_m1"), slip load log. Rollback: redeploy bf13754 (G8.1 `83b2b67d6b`, verified to hash to that tag) |
| `83b2b67d6b` | b9637d1 | 2026-10-08 23:35 - 2026-10-09 | **G8.1** | BUG FIX on G8: the HLTV team lookup matched exact names only, so Underdog's "Team Vitality" / "Chicken Coop Esports" found no HLTV opponent and 99 of 866 performance-model forecasts since G6 (11%) used an average opponent (Falcons, Aurora, Spirit, Chicken Coop, SINNERS, FURIA, Vitality, Ground Zero). Now exact-match name variants (leading "Team", trailing Esports / Gaming / Club), also for the namesake tie-break. Changes the opponent effect on those lines only. Rollback: commit 9d747e0 (G8) or 4cbd3cb (G7) |
| `4527c7974b` | 9b8642a | 2026-10-08 23:20 | **G8** | RELEASE: perf-2 (newcomer prior 0.93, HS shrink 25 rounds; spreads re-measured on TRAIN) on Maps 1-2 kills + HS and the BO3.gg fallback (perf-2-bo3, provisional). Held-out HLTV VALID/TEST: kills MAE -0.035/-0.033, HS MAE -0.035/-0.036 (95% intervals below 0); board lines same direction within noise. fix_v2 live on the legacy paths (Map 1, Maps 1-3, Maps 1-2 without HLTV): gap centred on the line, Maps 1-3 push removed after mixing (4 of 177 G7 forecasts change, Map 1, <= 2.9 points). Simulation samples the grade's own distribution. Slip builder batch-3 (shadow). Replay: 177/177 G7 production forecasts identical with fix_v2 off and perf-1 inputs. Rollback: redeploy commit 4cbd3cb (G7 `457dc4bfab`) |
| `c3505e489e` | none found | 2026-10-07 03:13-03:18 | unknown | 8 member grades; no commit on any branch reproduces this tag - not replayable, report separately |
| `f0fdc11ece` | none found | 2026-10-07 03:09-03:12 | unknown | 4 member grades; same - not replayable |
| untagged | before 2026-10-07 ~03:00 | - | pre-freeze | Old grader; the model_version column did not exist yet |

Comparison versions logged beside every forecast (`shadow`), from the same grading run:
- `old_spread`: c 1.55 / 1.30.
- `no_rest_bonus`: rest bonus 0.
- `fix_v2`: gap compression centred on the line; Maps 1-3 Over/Under/push mixed before the push is removed. LIVE from G8;
  from G8 the comparison is `pre_fix_v2` (the old behaviour).
- `perf1_g7` (from G8): the perf-1 projection (G7 parameters and spreads) on the same HLTV inputs - the forward test of perf-2.
- `prior_smooth` (from 2026-10-09): the smooth newcomer prior (see below). INVALID until the 2026-10-13 fix: graded by the old
  pipeline (its version was not in perf_versions, so it equals `legacy`). Valid rows carry `shadow.prior_smooth.source` ending
  `-prior-smooth`; exclude every other row and report per exact tag (CHALLENGERS.md). Same tags - picklog.py is not hashed.
- `match_m1` (from G8.2): the shared-match challenger (match_model.py, constants fitted on TRAIN) - shadow only.
- `online_none` / `online_taper` (from G5): old +6%-always behaviour / provisional taper 6% x (1 - online weight); `live_online` records each forecast's online weight and the bonus applied.
- `no_bo3`, `perf1_normal_hs` (from G7): the release without the BO3.gg fallback / with the perf-1 normal HS curve.
- `perf_map1` (from 22:42 Oct 8): the Map 1 candidate.
- `legacy` (from G6): the old projection pipeline on identical inputs.
- `live_raw`: the live model's own Over/Under/push chances before the kills cap and the Over margin.

Still open (not fixed live or in fix_v2):
- The Map 1 / BO1 model (half of the Maps 1-2 projection).
- The displayed chance mixes the model's chance with the Over margin (legacy paths only; the card explains the gap to the simulation).
- Whole-line chances are conditional on no push. That is valid, but they must not be shown as unconditional or
  multiplied into slip all-hit chances without handling pushes.

## 2026-10-09 newcomer-prior review (grading unchanged, version aedb7b7446)
- Implementation check: the live path uses perf.PARAMS (prior_m 0.93). Overall rate, environment blend and prior all use the
  same time weights (half-life 120 d, strictly earlier days); k0 300 / ke 800 are in weighted rounds. The prior reaches
  everyone through the shrinkage weight k0/(r+k0) by design. There is no newcomer-only rule applied too broadly, so there is no implementation error to fix.
- Challenger `prior_smooth` (shadow, picklog only): target m(r) = 1 - 0.07 * 800/(800 + r). (m0, T) was chosen on TRAIN kills MAE.
  On development data (VALID/TEST) it ties the current model and is not better: MAE +0.003 to +0.009, log-likelihood about +0.000 to +0.003.
  On verified board lines, log-loss is +0.0005 (kills) and +0.0014 (HS) vs current.
  The previous prior 1.0 is worse for thin-history players (test MAE +0.157, 95% +0.070 to +0.236).
  Decision: keep prior_m 0.93 live and log prior_smooth beside it on every forecast. Not promoted.
  2026-10-13: the LOGGED prior_smooth shadow was the old pipeline until the fix (316/316 Oct 8-11 forecasts = shadow.legacy);
  only rows with a `-prior-smooth` source are evidence about this challenger (CHALLENGERS.md).

## 2026-10-09 headshot calibration check (grading unchanged)
- Board HS lines, Maps 1-2 (169 lines, 51 matches, Oct 3-8 only): Overs came in 8.7 pts below predicted (95% -17.9 to +1.0).
  Not significant. Every probability band's 95% interval contains the prediction.
- Inputs check out: the Underdog HS settlement equals the HLTV count on 169/169 lines.
  Predicted HS/kill 0.523 vs actual 0.518. The +0.45 HS over-projection on those lines is mostly the kills projection (+0.67 kills, contributing +0.32 HS) plus +0.14 HS from the per-kill ratio. Neither is significant.
- HLTV held-out (2,965 player-series, Aug 13+): HS projection -0.25 (slightly LOW, 95% -0.45 to -0.05).
  Randomised PIT: middle 50% holds 52.2%, middle 80% holds 81.5% (kills: 51.0% / 82.2%).
  At synthetic lines around the projection, predicted vs actual Over rates are within 0-4 pts.
- Status: possible Over-probability overstatement on development board data; not confirmed. Broader historical checks are
  encouraging. Forward validation remains pending. The reasons board offers behave differently from the wider HLTV sample are
  unresolved, and the highest band (5 lines) can't be judged yet. No rebuild.
- Forward test (predefined): board HS Maps 1-2 evaluation snapshots logged from 2026-10-09T23:40Z, same bands
  (<0.35, 0.35-0.45, 0.45-0.55, 0.55-0.65, 0.65+ chance of Over). Current model vs previous model (perf1_g7) and prior_smooth,
  with match-grouped 95% intervals. Shown on the admin diagnostics page under "Forward check".
  The prior_smooth line there counts only rows graded by the challenger itself (shadow source ending `-prior-smooth`).
  Rows logged before the 2026-10-13 fix are excluded and shown as invalid.


## Supplemental forecasts, 14 December 2026

n8r-1 and nop-1 are off by default since 21 December (storage-diet-1221; way back: sports/RETENTION.md section 11).

| Version | Sport and purpose | Reversible setting | Member effect |
| --- | --- | --- | --- |
| n8r-1 | NBA eight extra markets, revised rotation and player workload | SPORTS_SHADOW_N8R1 | Private comparison with nba8-1 only |
| nop-1 | NFL seven opportunity markets, independent line benchmark | SPORTS_SHADOW_NOP1 | Private forecast and settlement tables only |
| market-rivals-1 | NBA and NFL exact price, hybrid, calibrated and residual probabilities | SPORTS_MARKET_RIVALS | Private, first pregame observation only |
| volume-prices-1 | Additional 8 NBA and 7 NFL markets with exact price evidence | SPORTS_VOLUME_PRICES | Private, native first observation only. NFL projections with a team price stay out of independent blends. |

See `sports/research/REGISTER.md`, amendment A19. New captures include the
protocol identity and model versions. No changes to display, stakes or letter cutoffs.

# CS2 score mixture feasibility check

The private trial is registered in [cs2-score-mixture-1215.md](cs2-score-mixture-1215.md).
The reviewed code is **cs2-score-mixture-1@e7454cf24572249e9564**. Saved,
pregame inputs from before registration were used only to verify replay
and numerical behavior. No results, forward comparisons, member forecasts,
grades or stakes were changed. Four fixtures cannot establish accuracy.

## Observed coverage

Of 312 scheduled offers and 500 recent stored forecast records, 175 had
reproducible old controls in the N0 incident review. Of those, 128 were
standard two-sided Maps 1–2 offers for BO3. The fitted CM-2 features, mean,
spread and rounded over, under and push probabilities reproduced on all
128. There were 72 kills and 56 headshots. The headshot controls had 48
rifle and eight AWP indicators. Role is retained as a diagnostic. Individual
headshot share comes from the fitted player's pregame record.

The price inputs were 113 Thunderpick series Match Winner quotes and 15
Polymarket moneylines. Sixty-nine of the former had no fixture ID but did
have a source URL identifier. A URL identifier is eligible only when the
event key, HLTV match, both source names in the correct order, date, start
time, quote type and price normalization all agree.

| First reason for exclusion from the saved replay | Offers |
| --- | ---: |
| Source selection later than the stored second | 43 |
| Recheck later than the stored second | 30 |
| Different source start or winner scope | 7 |
| Source team names could not be verified exactly | 4 |
| Price too old at replay | 1 |
| **Eligible** | **43** |

All 73 clock conflicts occurred within the same second. Resolving these
by adding time to a historical stamp could introduce future information.
The prospective collector reads its own precise UTC clock. It requires
the price check and source selection to have happened by then.

## How much the estimates changed

The 43 eligible examples cover four events, 33 Thunderpick and 10
Polymarket quotes. Each probability difference compares over conditional
on no push. Differences are absolute and measured against the saved
published probability. They are movements in a forecast, without results.

| Statistic | Offers | Average absolute change in mean | Average absolute change in probability | Largest absolute probability change |
| --- | ---: | ---: | ---: | ---: |
| Kills | 23 | 0.736 | 4.21 pp | 8.12 pp |
| Headshots | 20 | 0.366 | 2.94 pp | 6.77 pp |

The role split of the 20 headshot examples was 14 rifle and six AWP.
The full score distribution shifts these projections through both the
chance of overtime and the number of rounds won and lost. A mirrored price
can therefore have the same expected length and a different player mean.
The trial retains the live spread at the Elo reference before discretization.
The control variance already includes exposure uncertainty. Subtracting
that reference contribution before conditioning on scores prevents counting
the same component twice.

## Worker and verification

The board worker stores a compact, input-only request in its own queue.
After the board save it checks the existing private journal for previously
sealed offers and processes unseen offers with a cooperative 0.8 second
simulation budget, plus the last calculation. Private writes use a separate
0.2 second budget. A local single-core cold pass for all 43 examples took
about 0.4 seconds. Production workload and timing can differ. Expired quotes
and started matches cannot be sealed. Deferred rows do not become forecasts.

The trial shares the existing CS2 statistical settlement locator. It consumes
no other trial's prediction and performs no new provider lookups. Existing
controls for the opportunity journal, CS2 and probability collection apply.
Private records remain separate by code digest and live model version.

The six targeted test modules passed 220 checks. The 69 new checks cover
probability mass, legal overtime paths, scalar versus accelerated CDF results,
individual headshot support, price direction, clock conflicts, CM-2 control
replay, cross-platform source identifiers, sealed offer deduplication and
verified statistical settlement.

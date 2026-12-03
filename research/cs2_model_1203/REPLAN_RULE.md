# cr-1 re-plan rule after the adversarial review (written 2026-12-03, BEFORE any new development analysis)

DEVELOPMENT ONLY. No holdout exists: cr-1 was never registered, so no post-registration data exists or is used. Data:
`data/dev_props.jsonl.gz` (snap_1128, starts Oct 11 - Nov 28; D2 already used it). Nothing in this file is evidence of
an improvement.

**What was already known when this rule was written (stated so the rule is read with it):**
- the reviewer's market-controlled regression on perf-2 dev rows with a market price: rank direction B(d | market) =
  -0.0038 [-0.0262, +0.0234], market C = +0.202, corr(d, p_win) = 0.67 (REVIEW.json, major 1);
- the reviewer's Map 1 power figure for cr-1: dev TEST Map 1 effect -0.0076, about 526 matches for 80% power (major 2);
- the builder's dev TEST numbers in `s3_dev.out.txt` (cr-1 only; no market arm was scored on TEST).
- Non-outcome check done before writing (row counts only, no errors or hits looked at): "market price present" =
  `odds_source` not null reproduces the reviewer's 2,511 of 2,921 perf-2 dev rows (thunderpick 2,010 / polymarket 501);
  410 rows have no odds source (306 of them p_win = 0.5 exactly; 104 carry a p_win without a source and are treated as
  no market).

## Options (fixed list)

- **O1 cr-1 as frozen** (rank direction, B = 0.0235, perf-2 route; needs the new capture for own-team rank).
- **O2 mk-2p** = market-strength multiplier on the perf-2 route: lam' = lam x (1 + C x (p_win - 0.5)) on perf-2-route
  props whose forecast has a market price (`odds_source` not null); every other prop unchanged and out of its holdout.
  C fitted by OLS of e = clip(actual / lam - 1, -1, 2) on (p_win - 0.5) with an intercept that is never applied (same
  estimator as cr-1). Chance, side and placebo rules as cr-1 (placebo sign from the same hash, magnitude |p_win - 0.5|).
  Needs NO new capture: lambda, p_win, odds_source, model_version, probs_raw and the side are already saved per forecast
  and exported by `/admin/forecasts_page.json` (non-inputs columns).
  How it differs from the closed arms: kills_1116 S1 is the same linear form on the **cm-2** route (kills Maps 1-2, which
  already consumes Elo own / opp / diff); B02 is market favourite / underdog **stake cohorts** judged on staked hit, not
  a projection change; mb-1 (Dec 2) uses the **book prop price at the line**, not the series win price. So O2 = a
  closed form on a new route -> allowed by SELECTION_RULE.md criterion 5 and labelled **low-prior**.
- **O3 drop**: no registrable candidate from this track now.

## Decision rule (applied mechanically; first matching line wins)

Development split (unchanged from s3): fit = perf-2 starts < 2026-11-10, TEST = perf-2 starts >= 2026-11-10. Bootstrap
= match-clustered, 2,000 draws, seed 20261203. Power formula = the one in `s3_dev.py` (two-sided 5%, 80% power, match-level
sd of the paired |error| difference residual).

Reachable holdout size: R = (distinct perf-2 matches with at least one O-eligible prop per day over the TEST window)
x 180 days (the longest holdout this rule allows: one fixed end date at REGISTERED_AT + 180 days).

1. **O1 is dropped** if, on perf-2 dev rows with a market price (all dev), the match-clustered 95% CI of B(d | market)
   (OLS of e on d and (p_win - 0.5)) includes 0 - rank direction then carries no shown information beyond an input that
   production already saves, and a new production capture is not justified for it. O1 is also dropped if its matches
   needed at its own TEST effect (eligible population: all TEST perf-2 rows) exceed R.
2. **O2 is registrable** only if ALL hold on TEST (C fitted on the fit window only):
   a. paired MAE(O2) - MAE(live) point estimate < 0 on TEST O2-eligible props;
   b. matches needed for 80% power at that TEST effect <= R;
   c. the placebo's paired MAE point estimate on the same props is not below O2's.
   If registrable, C is refitted once on all dev O2-eligible rows and frozen (as cr-1 did for B).
3. Otherwise **O3**: nothing is registered from this track now. The capture branch stays default OFF and the capture is
   reported as not needed. Wording: "no registrable candidate"; never "rank / market adds nothing".

Reported (no decision weight): the same numbers on TEST Map 1 only; side hit and flips; calibration slope.

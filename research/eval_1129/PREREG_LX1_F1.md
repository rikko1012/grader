# lx-1 amendment F1: "fade the move" (registered 2026-11-29 AFTER seeing the lx-1 development results; holdout-only test)

**Why it exists.** The registered "follow the move" candidates X1–X3 all failed on the development weeks. The development buckets suggested the opposite: on lines raised above the player's usual line, the model's Under hit 55.8% (CS2), 56.6% (NBA) and 57.2% (NFL); on lowered lines, its Over hit 55.6%, 57.3% and 63.8%. That pattern was seen before this candidate was written, so **the development weeks are not evidence for F1**. Only the untouched W48 holdout is. No lx-1 or F1 code has read W48 outcomes; score_lx1.py scores the holdout only for candidates that pass, and none passed.

**Candidate.**
- **F1:** on a raised line (definition as in PREREG_LX1), the candidate side is Under. On a lowered line, it is Over. Every other unit keeps the baseline side.
- One-sided lines keep the baseline side.

**Test.**
- Scope: W48 only, per sport (CS2, NBA, NFL). NBA uses only rows with revision history.
- Metric: paired Δ hit over all scored units, with a match-clustered bootstrap (2,000 replicates, seed 1129).
- **Pass** requires all of the following:
  - Δ ≥ +0.3 pts.
  - Holm-adjusted one-sided p < 0.05 across the 3 sports.
  - Flipped-unit hit rate ≥ 52%.
  - Neither side's hit rate falls by more than 2 pts.
- **Also reported:** the development-weeks numbers for F1, labelled as in-sample and not evidence.
- **A pass** still means a forward shadow and an owner preview only. F1 cannot be told apart from "the raise had a real reason" without the pre-game news join; that is the next registered test.

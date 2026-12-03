# Candidate selection rule (written 2026-12-03 BEFORE slices.py was run; not edited afterwards)

DEVELOPMENT ONLY. Data: `data/dev_props.jsonl.gz` (build_dev.py; snap_1128, Oct 11 - Nov 28 starts; D2 already used it).

**Unit:** distinct prop = (player_id, canonical match event_id, stat, period); latest standard line before start; cluster =
event_id; 2,000 match-clustered bootstrap draws (seed 20261203) for every CI.

**Slices examined (fixed list, 9 families):** stat x period; live route (projection source); role (AWPer / entry / other);
opponent HLTV rank band as-of; own-minus-opponent rank direction; market favourite / underdog band (p_win); closeness
|p_win - 0.5| (expected-rounds proxy); format for Map 1 (BO1 / BO3); time half (start < / >= 2026-11-10). About 35 cells in
all, so ~2 cells are expected to exclude 0 at 95% by chance alone.

**Metrics per cell (reported separately, never merged):** projection bias mean(lam - actual); MAE(lam) - MAE(line);
book bias mean(line - actual); info slope of (actual - line) on (lam - line); model-side hit at the real line (push
excluded); calibration slope of the raw Over chance; error decomposition into a rate part and a rounds part (rounds part =
log(actual rounds / (21.74 x maps)); actual rounds are post-game and used for decomposition ONLY) and, for HS, a kills part
and an HS-per-kill part.

**A cell "points" to a candidate only if ALL hold:**
1. its projection bias, or its (lam - line) info slope, differs from the complement cell with a 95% clustered CI that
   excludes 0;
2. the same sign holds in BOTH time halves (point estimates);
3. >= 300 props and >= 30 matches in the cell;
4. the input that defines the cell is pregame and saved per forecast by production (or capturable at forecast time);
5. the correction it implies is not one of the closed arms in INVENTORY.md s.4 in the same form (same input, same
   functional form, same route). A new route, or a new functional form on a tested input, is allowed and is labelled
   low-prior.

**Pick:** among pointing cells, the one with the largest error mass |bias| x n (projection error first; a side-hit gap
alone never picks). The candidate corrects the PROJECTION (chance follows from the projection with the live spread; no
recalibration, no quota, no range change).

**If no cell points:** register the best-supported cell (largest |t| on criterion 1 among cells meeting 3 and 4) as a
low-prior candidate and say so; do not manufacture a signal.

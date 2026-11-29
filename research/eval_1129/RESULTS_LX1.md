# lx-1 results: lines above or below the player's usual line (2026-11-29)

> **CORRECTION, 2026-11-29 (after the look; disclosed). The NBA and NFL results below are WITHDRAWN as not validly tested.**
> - **Why NBA/NFL are void:** their line variant is missing ("None" on most NBA rows, "unknown" on every NFL raised/lowered row), and many player-stat-book-events carry 2–5 lines. So goblin, demon and alternate lines were pooled and read as "moves".
> - **CS2 scorer bugs (two departures from the registration):**
>   - the prior line per event was the first in file order, not the latest pre-start revision;
>   - the prior set held scored units only, not every outcome state.
> - **CS2 rerun with the registered rules** (`score_lx1_cs2fix.py` → `results_lx1_cs2fix.json`):
>   - 12,797 units have a usual line: 485 raised, 785 lowered.
>   - X1, X2 and X3 are all within ±0.4 pts, with CIs spanning 0; flipped units hit 44.6–45.5%.
>   - F1 is +0.04 pts on development and +0.13 on W48.
>   - The baseline side on development weeks:
>     - raised + Under 53.6% (379);
>     - raised + Over 55.3% (76);
>     - lowered + Over 55.5% (623);
>     - lowered + Under 38.8% (80).
> - **The "model fades big moves 55–64%" pattern does not survive**, except the small lowered + Under cell.
> - **W48 has now been read** by F1 for all three sports, so it is no longer an untouched holdout. The next clean evidence is the post-Nov 28 window.
> - **Conclusion:** the size of the gap alone carries no usable signal on CS2, and it is untested on NBA/NFL. The owner's feature (find the reason) is built at weight 0. The reason-split test is registered before any reason row is saved.


**Registrations:**
- PREREG_LX1.md (63d425c6), committed before scoring.
- PREREG_LX1_F1.md (ad84e643), registered after seeing the development weeks and scored on the untouched W48 holdout only.

**Scripts and outputs:** score_lx1.py and score_lx1_f1.py → results_lx1.json and results_lx1_f1.json.

**How "usual" and "raised" are defined:**
- **Usual line:** the median of the player's previous 10 events (at least 3) for the same stat, period, platform and line type, from lines only. Each prior line has to start at least 6 h before this one.
- **Raised:** at least 10% and at least 1.0 above usual.
- **Lowered:** at least 10% and at least 1.0 below usual.
- Line units with a usual line: CS2 12,449 of 25,786; NBA 12,216 of 19,284; NFL 2,305 of 13,375.
- Soccer and tennis have under 2 weeks of history, so effectively none have a usual line.

## Follow the move (X1–X3, registered first): all fail
| sport | rule | flipped units | hit on flipped | Δ all units (95% CI) |
|---|---|---|---|---|
| CS2 | raise → Over / cut → Under / both | 448 / 421 / 869 | 44.9 / 45.1 / 45.0% | −0.20 / −0.18 / −0.38 |
| NBA | same | 1,660 / 477 / 2,137 | 43.4 / 43.0 / 43.3% | −1.94 (−3.04, −0.83) / −0.59 / −2.54 |
| NFL | same | 709 / 327 / 1,036 | 42.9 / 35.8 / 40.6% | −0.96 / −0.89 / −1.85 |

## The model already leans against the move (development weeks, baseline side)
| move | model side | CS2 | NBA | NFL |
|---|---|---|---|---|
| raised > +10% | Under | 55.8% (477) | 56.6% (1,809) | 57.2% (712) |
| raised > +10% | Over | 53.9% (102) | 45.4% (218) | 43.7% (119) |
| lowered < −10% | Over | 55.6% (491) | 57.3% (543) | 63.8% (329) |
| lowered < −10% | Under | 51.6% (62) | 42.6% (195) | 55.3% (141) |
| within ±3% | either | about 51.7% | 49.9–51.2% | 50–51% |

## Fade the move (F1: always Under on raised, always Over on lowered), scored on the W48 holdout: fails
| sport | units | flipped | hit on flipped | Δ (95% CI) | Holm p |
|---|---|---|---|---|---|
| CS2 | 2,388 | 13 | 69.2% | +0.21 (−0.20, +0.67) | 0.63 |
| NBA | 4,519 | 180 | 46.7% | −0.27 (−1.13, +0.54) | 1.00 |
| NFL | 1,785 | 25 | 24.0% | −0.73 (−2.30, +0.17) | 1.00 |

The NBA in-sample result was +0.33. It did not hold on the holdout.

## Conclusion
- The size of a line's departure from the player's usual line does not, by itself, justify changing a side in either direction. This matches lg-1 (Nov 9) on bumps.
- The model already sides against most big moves, and those picks are its strongest segment: 55–64%.
- The losing cells are where the model *agrees* with a big move, for example NBA Over on a raised line, 45.4%. Those are the lines where the reason matters.
- **Next test (registered when the archive is joined):** split raised lines by whether a pre-game reason exists (teammate out, role or minutes up, format, and so on), from the pregame_news archive with observed_at before the grade.
- Until then, the reason is shown at weight 0 and does not move grades.

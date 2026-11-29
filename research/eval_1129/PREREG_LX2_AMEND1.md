# lx-2 amendment 1 (owner 2026-11-29, before any lu-1 row exists in production)

1. **The study is observational.** R1 and R2 are scored as descriptive comparisons only. No result from this study switches, promotes or demotes anything automatically. Any rule suggested by it needs:
   - its own registration;
   - a fresh forward window;
   - an owner decision.
2. **W48 (Nov 23–28) and all earlier weeks are development evidence.** They are not an untouched holdout for any lu-1/lx test; lx-1 F1 already read W48.
3. **Unit of record:** the side-store row tied to the exact forecast revision and its originally selected side (forecast id, model version, model side, offer revision, graded and observed timestamps). Sides are never switched afterwards.
4. **Line movement and alternates are kept apart.** A match requires the same book, event, player, stat, period and market variant (standard only), with both observed timestamps and revisions kept.
5. **Closing comparison:** the original side is compared against the verified closing line of the same key, observed before lock. Prices or lines recorded after lock are never used.
   - **Missing closing:** when no verified closing exists the comparison is "unavailable", never zero movement, and unavailable counts are reported separately.
   - **Not profitability:** a closing-line comparison is not evidence of profitability. A reason is not evidence of improved accuracy.
6. **Model factors vs context:** reasons are context and stay weight 0. A factor is described as having influenced a projection only where its contribution was recorded for that forecast revision. None is recorded today, so no reason claims influence.
7. **Records:** frozen predictions and records are never edited. Corrections are appended rows.

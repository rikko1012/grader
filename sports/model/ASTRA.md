# Astra delivery and rollback

The default for each Astra flag is off. The existing forecast, offer, availability, calibration and stake gates remain authoritative. The offline comparison command cannot activate a model. No new data source is required for the flags below.

| Flag | Consumer and effect when enabled |
| --- | --- |
| SPORTS_CHANCE_CAP | NBA/NFL sm-1 board and sheets cap extreme conditional chances symmetrically. Existing calibration runs first. Unchanged views retain their original version and valid push mass is preserved. No new Platt coefficients are loaded. |
| SPORTS_AUTO_PIPELINE | Freshness checks on current NBA/NFL forward inputs, snapshot and member quotes, and slip admission. The results ledger also runs a separate diagnostic stage. Existing tighter expiry and availability rules still apply. |
| SPORTS_MARKET_BIAS_LOG | Results worker reports each mkt- source's probabilities at the target line, separate from sm-1. These can include line translations. They are not raw book prices. |
| SPORTS_GAMEDAY_DISPERSION | Results worker computes a paired diagnostic using the same historical means on recent settled lines. The preset coefficients have no permission to change member grades. |
| SPORTS_UNLOCK_ALL_PROPS | Full-game, two-sided, ordinary NBA and NFL research quotes with verified history can carry the existing point estimate in the compact board even if the separate history view is absent. No synthetic probability or automatic funding. Other markets still require sport-specific evidence. |
| SPORTS_ESPN_FEATURES | NFL ro-1 records dated pregame depth and confirmed absences when the underlying recorder runs. |
| SPORTS_TENNIS_SIM | The opportunity candidate checks source counts and reuses the existing simulation. It does not estimate aces or faults from absent counts. |
| SPORTS_SOCCER_FIT | The dated soccer corpus uses the fitted bridge. The opportunity worker records participation evidence separately. No fitted model is installed by this flag. |

The scheduled results-ledger job stores one rolling report per league in its snapshot directory in astra.sqlite, table report, column body. Its input is the existing recent window of at most 2,000 ledger rows before filtering. It does not estimate realized ROI, provide a full historical comparison, or constitute pre-lock evidence. A failed report never rolls back settlement. Provider circuits require explicit provider-wide evidence and do not replace individual collector retry policies.

For a prospective comparison, see scripts/astra_forward.py for the evidence schema. Use an independent pregame capture joined to the settled offer. The decision requires 300 paired decisions across 60 events in each exact cohort, improved CRPS, an event-clustered Brier improvement and calibration within tolerance. It excludes pushes from the binary comparison. Keep each sport's existing settlement rules and native promotion criteria.

To roll back a flag, disable it on the worker and refresh the affected output using the normal job. Existing receipts and historical results are immutable. Previously published quotes keep their expiry until replaced. When a report is disabled the previous private report remains on disk, so check its flags and as_of before use.

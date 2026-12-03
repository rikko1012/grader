# Addendum to REPLAN_RULE.md (written 2026-12-03 AFTER replan_dev.py ran; REPLAN_RULE.md itself is unchanged and hashed)

1. **A factual error in the rule's O2 description.** REPLAN_RULE.md says kills_1116 S1 is "the same linear form on the
   **cm-2** route". After the run I read `kills_1116/strength/PREREG.md` and `wf_out.txt`: S1 had a SECONDARY population of
   **cm-2 + perf-2 kills pooled with ONE coefficient** (scored weeks Oct 18 - Nov 8): MAE new - live +0.010 [-0.017,
   +0.039]. So perf-2 kills rows were already in a closed arm of the same form. mk-2p differs only by a perf-2-only
   coefficient and by covering HS. It remains allowed by SELECTION_RULE.md criterion 5 by its letter (the route is not
   the same: perf-2 alone vs pooled), but the rule's stated basis for eligibility was wrong, and the prior is lower than
   the rule implied. Registering mk-2p is therefore left to the main session / Codex; nothing in this track registers it.
2. **Rule outcome (unchanged, applied mechanically):** O1 dropped (partial CI includes 0; 408 matches needed > 398
   reach); O2 registrable on the rule's three conditions (TEST -0.046, 94 matches needed <= 313 reach, placebo worse).
3. **Not decision inputs, reported:** O2 TEST Map 1 -0.006 [-0.030, +0.018], ~785 matches for 80% power.
4. After the run the scorer was changed to choose real offered lines before the latest forecast (as `build_dev.py`
   did). That changes only the holdout scorer and the in-sample replay (`replay_dev.json`), not `replan_dev.py`.

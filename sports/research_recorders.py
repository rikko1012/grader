"""storage-diet-1221: the default of the research recorders nothing live reads (owner 2026-12-20 "no more shadow tests",
2026-12-21 "we should never lose data but also not be storing pointless data").

OFF by default: sm-2, sm-nfl-2, sn-1, nrm-1, nba8-1 (forward shadow), n8r-1, ro-1, rvs-1, rvs-2, nop-1. They only wrote rows
for owner-side research reports: no board, card, slip, receipt, settlement, hold or grade reads them (reader table:
sports/RETENTION.md section 11). Rows already stored stay, readable as before.
NOT here: nmr-1 (SPORTS_SHADOW_NMR1, on) - its in-run result is the NBA projection members see (sports/nba_rotation.py).

Way back on: SPORTS_RESEARCH_RECORDERS=1 restores every recorder's previous default; each recorder's own switch
(SPORTS_SHADOW, SPORTS_SHADOW_NFLV2 / _SN1 / _NRM1 / _RO1 / _RVS1 / _RVS2 / _N8R1 / _NOP1, NBA_STATS8_SHADOW) still wins both ways."""
import os

ENV = "SPORTS_RESEARCH_RECORDERS"
FWDREC_ENVS = frozenset(("SPORTS_SHADOW_RVS2", "SPORTS_SHADOW_N8R1"))     # fwdrec cohorts covered here (nmr-1 is live)


def default():
    """"1" / "0": what an unset recorder switch means."""
    return "1" if os.environ.get(ENV, "0").strip().lower() in ("1", "true", "yes", "on") else "0"

"""ue-1204 / cw-1204 replay (sports/tests/fixtures/ue1204_nfl_rows.json): the served hold path - snapshots.guard_row
(calibrated -> quote_x -> side_hold / mark_quote) -> compact_quote - on the live backup-QB pass_yds rows of 2026-12-03.
Reads only APIs origin/main a3c58daf has, so the same function produced the fixture's golden on main."""
import copy


def run(fix):
    from sports import snapshots
    fcs = copy.deepcopy(fix["forecasts"])
    out = {"quotes": [], "logs": []}
    for row in copy.deepcopy(fix["rows"]):
        log = snapshots.guard_row(fix["league"], row, fcs, None, fix["now"])
        out["logs"].extend(log)
        out["quotes"].append([snapshots.compact_quote(q) for q in row["quotes"]])
    return out

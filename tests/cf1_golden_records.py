"""cf-1 golden replay, workspace half (review 2026-12-03): workspace_sports.record_of + card_grade_inputs.sports for every
compact quote of the golden board subset (sports/tests/fixtures/cf1_golden_a11d011d.json; the sports half is
sports/tests/cf1_golden_pipeline.py). No sports import (test_sports_isolation). Used by the golden generator against
origin/main a11d011d too, so it reads only APIs main has. run(board, compact_markets) -> {"records", "x", "cards"}."""


def run(board, markets):
    import card_grade_inputs
    import workspace_sports
    lg = board["league"]
    doc = dict(board, markets=markets)
    out = {"records": [], "x": [], "cards": []}
    for m in markets:
        for cq in m["q"]:
            rec, x = workspace_sports.record_of(lg, doc, m, cq, {})
            out["records"].append(rec)
            out["x"].append(x)
            out["cards"].append(card_grade_inputs.sports(x, rec, {}, lg))
    return out

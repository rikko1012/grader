"""audit_1128 expsettle: before/after of the soccer / tennis record bands (expansion_settle.record) when member-hidden
demon / goblin forecasts (letter_basis 'chance_payout_unknown') are left out. Reads a saved admin export
(/api/sports/admin/expansion/results pages saved as {"rows": [...]}). The export has no player_id, so a prop is keyed
(event, stat, scope, actual) as hitrates_1127/perprop.py does - an approximation of record()'s (event, player, stat, scope).
The filter was default OFF at audit_1128; since Codex F (2026-12-03) it is default ON for tennis (rollback SOCCER_TENNIS_RECORD_VISIBLE=0),
and since unpark-3-1220 (2026-12-20) default ON for soccer too (soccer-only rollback SOCCER_RECORD_VISIBLE=0).
"after" is the population with it on.
usage: python scripts/replay_record_visible_1128.py <export.json> [...]"""
import json
import sys

BANDS = ((0.50, 0.55, "50-55%"), (0.55, 0.60, "55-60%"), (0.60, 0.65, "60-65%"), (0.65, 1.0001, "65%+"))


def bands(rows, visible_only):
    last = {}
    for r in rows:
        if r.get("outcome") is None or (visible_only and r.get("letter_basis") == "chance_payout_unknown"):
            continue
        k = (r["event_id"], r["stat"], r["scope"], r.get("actual"))
        if k not in last or (r.get("made_at") or "") >= (last[k].get("made_at") or ""):
            last[k] = r
    out = {name: [0, 0] for _, _, name in BANDS}
    for r in last.values():
        p = r.get("p_side")
        if r.get("grade") in (None, "Lean") or not isinstance(p, (int, float)) or r["outcome"] == "push":
            continue
        name = next((n for lo, hi, n in BANDS if lo <= p < hi), None)
        if name:
            out[name][0 if r["outcome"] == r["side"] else 1] += 1
    return out


for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    rows = doc["rows"] if isinstance(doc, dict) else doc
    before, after = bands(rows, False), bands(rows, True)
    print(path)
    for name in before:
        (bw, bl), (aw, al) = before[name], after[name]
        print(f"  {name:7} before {bw}-{bl} ({bw / max(1, bw + bl):.1%})  after {aw}-{al} ({aw / max(1, aw + al):.1%})")

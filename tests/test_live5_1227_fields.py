"""live5-1227: two rows read as "the same" only when nothing a member can see or act on differs. The page compares a row in two halves
(web/upgrade.js numbersOf = what our side worked out, offerOf = everything else); both take every field but the short lists of times, so a
field nobody knew of makes two rows different. Checked for every field a row of any sport carries, each one changed on its own."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")
UP = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")

SIDE = {"offered": True, "payout": 1.0, "price": 1.9, "ask": .52}
ROW = {
    "sport": "nba", "key": "k", "slip_ok": True, "view_only": False, "research_only": False, "inventory_only": False, "manual_track": False, "price_ladder_only": False,
    "inventory_until": 1798340000.0, "history_until": 1798340000, "parity": {"ev": .1, "band": "premium", "hit": {"hits": 6}}, "payout": {"edge_vs_own_break_even": .07, "multiplier": {"over": 1}}, "related_games": ["g"], "state": {"kind": "fresh", "label": "Current"},
    "event": {"id": "e", "id_kind": "canonical", "label": "A at B", "teams": ["A", "B"], "competition": "c", "competition_label": "C", "best_of": 3, "start_utc": "2026-12-27T00:00:00Z",
              "lock_utc": "2026-12-27T00:00:00Z", "status": "scheduled"},
    "player": {"id": "p", "key": "p", "name": "N", "team": "A", "team_abbr": "A", "opponent": "B", "role": "G", "aka": "x", "awper": True, "source_id": 1},
    "market": {"stat": "PTS", "stat_label": "Points", "period": "full_game", "period_label": "Full game", "line_type": "standard", "promo": False},
    "offer": {"platform": "prizepicks", "platform_label": "PrizePicks", "offer_id": "1", "revision": "r1", "revision_kind": "derived", "line": 20.5, "seen_at": "2026-12-27T00:00:00Z",
              "expires_at": "2026-12-27T00:05:00Z", "over": SIDE, "under": dict(SIDE), "moved_from": 19.5, "moved_at": "2026-12-26T00:00:00Z", "has_entry_link": True},
    "history": {"avg": 21.2, "recent": [1, 2], "l5": {"n": 5, "over": 3}, "l10": {"n": 10, "over": 6}, "l20": {"n": 20, "over": 11}, "h2h": {"n": 1}, "season": {"n": 30}, "trend": 1, "scope": "s", "scope_label": "S",
                "listed_ids": ["a", "b"]},
    "scout": {"side": "over", "read_rev": "r-1", "p_side": .58, "p_over": .58, "p_under": .42, "p_push": .0, "projection": 22.1, "range80": [15, 29], "grade": "B", "units": 1.0, "units_model": 1.0,
              "stake_reason": "x", "stake_basis": "board", "stake_until": 1798340000, "no_stake": None, "hold": {"label": "l", "reason": "r", "short": "s"}, "chance_withheld": False, "letter_held": False,
              "featured": True, "chance_basis": "b", "chance_until": 1798340000, "model_version": "m", "model_grade": "B", "forecast_at": "2026-12-26T00:00:00Z", "confirmed_at": "2026-12-26T01:00:00Z", "projection_at": "2026-12-26T00:00:00Z",
              "projection_model": "pm", "uncalibrated": False, "elig": "e", "ga": "g", "rotation": 1, "rotation_split": True, "workload_games": 3,
              "shown": {"basis": "excl_push", "label": "l", "p_side": .6, "p_over": .6, "p_under": .4, "p_push": .1},
              "offer_fact": {"actionable": True, "kind": "k", "label": "l", "model_p": .58, "model_side": "over", "stake": 1, "text": "t", "chance_withheld": False},
              "validation": {"kind": "live", "label": "l", "detail": "d"}},
    "market_chance": {"p_over": .55, "p_under": .45, "sources": 3},
    "point_estimate": {"projection": 22.1, "n": 10, "model": "m", "through": "2026-12-25", "version": 1, "reference": "x", "input_digest": "d", "as_of": "2026-12-25", "previous_clubs_only": False},
    "dota_estimate": {"label": "l", "chances": {"over": .5}, "projection": 5.1, "median": 5, "range80": [2, 8], "p_push": 0, "p_void": 0, "explanation": "e", "made_at": "2026-12-26T00:00:00Z"},
    "pair_form": {"valid_until": 1798340000, "n": 3},
}
# the times: when the app was read, a price's or a listing's own end, a board stake's end, when our side looked or worked it out. Each has its own guard on the page
TIMES = {"offer.seen_at", "offer.expires_at", "inventory_until", "scout.stake_until", "scout.forecast_at", "scout.confirmed_at", "scout.projection_at", "dota_estimate.made_at"}
OURS = ("scout", "point_estimate", "dota_estimate", "market_chance", "parity", "payout")


def paths(o, at=""):
    for k, v in o.items():
        yield at + k
        if isinstance(v, dict):
            yield from paths(v, at + k + ".")


def compare(tmp_path, rows):
    """[the numbers are the same, everything else is the same] of the first row beside each of the others."""
    i = UP.index('  const OURS = ["scout"')
    js = ("const isObj=v=>!!v&&typeof v==='object'&&!Array.isArray(v),rows=JSON.parse(require('fs').readFileSync(process.argv[2]));\n" + UP[i:UP.index("  const SHOWN = [", i)]
          + "console.log(JSON.stringify(rows.slice(1).map(r=>[numbersOf(rows[0])===numbersOf(r),offerOf(rows[0])===offerOf(r)])));")
    (tmp_path / "f.js").write_text(js, encoding="utf-8")
    (tmp_path / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    out = subprocess.run([NODE, str(tmp_path / "f.js"), str(tmp_path / "rows.json")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def other(path, how):
    r = json.loads(json.dumps(ROW))
    at = path.split(".")
    o = r
    for k in at[:-1]:
        o = o[k]
    if how == "gone":
        del o[at[-1]]
    elif how == "null":
        o[at[-1]] = None
    else:
        v = o[at[-1]]
        o[at[-1]] = not v if isinstance(v, bool) else v + .0001 if isinstance(v, (int, float)) else {**v, "new": 1} if isinstance(v, dict) else [*v, 1] if isinstance(v, list) else str(v) + "x"
    return r


@pytest.mark.parametrize("how", ["other", "gone", "null"])
def test_every_field_on_its_own_makes_a_row_a_different_one(tmp_path, how):
    names = [p for p in paths(ROW) if "." not in p or p.split(".")[0] in ROW]
    use = [p for p in names if not (how != "other" and p in ("offer", "event", "player", "market", "scout")) and other(p, how) != ROW]
    got = dict(zip(use, compare(tmp_path, [ROW, *(other(p, how) for p in use)])))
    for p, (numbers, rest) in got.items():
        if p in TIMES:
            assert (numbers, rest) == (True, True), p                       # a newer read time alone is no change
        elif p == "offer.line":
            assert (numbers, rest) == (False, False), p
        elif p == "payout.multiplier" or p == "payout" and how != "other" or p.startswith("payout.multiplier."):
            assert (numbers, rest) == (False, False), p                     # the app's own price, named a second time
        elif p.split(".")[0] in OURS or p == "offer.revision":              # a regrade alone gives some sports' rows a new revision
            assert (numbers, rest) == (False, True), p                      # our numbers moved, the offer did not
        else:
            assert (numbers, rest) == (True, False), p
    for p in ("scout.units", "scout.grade", "scout.p_side", "scout.projection", "scout.hold", "scout.side", "offer.line", "offer.over.price", "offer.under.offered", "event.lock_utc", "state.kind"):
        assert p in got or how != "other"


def test_a_field_nobody_knew_of_is_a_difference(tmp_path):
    new = [{**ROW, "brand_new": 1}, {**ROW, "offer": {**ROW["offer"], "brand_new": 1}}, {**ROW, "scout": {**ROW["scout"], "brand_new": 1}}, {**ROW, "market_chance": {**ROW["market_chance"], "x": 1}}]
    assert compare(tmp_path, [ROW, *new]) == [[True, False], [True, False], [False, True], [False, True]]


def test_the_order_the_server_wrote_a_rows_fields_in_is_no_difference(tmp_path):
    back = {k: dict(reversed(v.items())) if isinstance(v, dict) and k in ("offer", "scout") else v for k, v in reversed(ROW.items())}
    assert compare(tmp_path, [ROW, back]) == [[True, True]]


def test_every_field_the_servers_code_writes_into_a_grade_is_in_this_list():
    """A new field of the scout block compares as a difference by itself; this keeps the list above honest about what is there today."""
    import re
    wrote = set()
    for name in ("workspace_sports.py", "workspace_lol.py", "workspace_newsports.py", "workspace_expansion.py", "workspace_dota.py", "workspace_books.py", "grade_every.py"):
        src = (ROOT / name).read_text(encoding="utf-8")
        wrote |= set(re.findall(r'\["scout"\]\["([a-z_0-9]+)"\] = ', src))
    assert wrote - set(ROW["scout"]) == set(), "add it to ROW['scout'] and check what the card does with it"

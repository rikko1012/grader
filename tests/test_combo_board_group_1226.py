"""Display same-game combinations alongside the verified fixture, preserving the original offer IDs."""
from copy import deepcopy
from pathlib import Path
import json
import shutil
import subprocess

import pytest

from history_point import ladders
import workspace_listings as wl


NOW = 1798256000
START = NOW + 6000


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setenv("SCOUT_PP_COMBO_GAMES", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")


def slate():
    rows = [
        ["1", START, "101", "121", "One Guard", "GSW", "DEN", "G", "points", "Points", "full_game", 15.5, True, True, 0],
        ["2", START, "101", "122", "Two Guard", "DEN", "GSW", "G", "points", "Points", "full_game", 12.5, True, True, 0],
        ["3", START, "101", "123", "One Guard + Two Guard", "GSW/DEN", "DEN @ GSW", "G",
         "pp_combo_74de51130861cbed", "Points", "full_game", 30.5, True, True, 1],
    ]
    e = dict(id="nba:espn:31337", id_kind="canonical", teams=["DEN", "GS"], status="scheduled",
             start_utc=wl._iso(START), lock_utc=wl._iso(START), label="DEN @ GS")
    return rows, e


def build(rows, event, *, at=NOW, other=None, prices=()):
    events = [event] if not other else [event, other]
    idx = {("underdog", e["id"]): dict(e=e["id"], start=e["start_utc"], rec=wl._dump(dict(event=e))) for e in events}
    src = dict(books=[dict(book="prizepicks", league="nba", v=1, at=at, rows=rows, ladders=ladders.pack(prices, rows))])
    return wl.build("nba", dict(index=idx), src, NOW)


def combo(view):
    return next(r for r in json.loads(view["body"])["records"] if ":combo:" in r["event"]["id"] and not r.get("price_ladder_only"))


def test_exact_fixture_filter_does_not_move_a_receipt(monkeypatch):
    rows, e = slate()
    old = build(rows, e)
    current = combo(old)
    assert current.pop("board_game") == e["id"]
    assert current["inventory_only"] and current["research_only"] and not current["slip_ok"]
    monkeypatch.setenv("SCOUT_PP_COMBO_GAMES", "0")
    off = build(rows, e)
    assert current == combo(off)
    for key in ("counts", "moved", "omit", "again", "payouts", "missing", "stats", "stop", "limit", "hold"):
        assert old[key] == off[key]


@pytest.mark.parametrize("field,invalid", [
    ("id_kind", "provider"), ("status", "live"), ("start_utc", wl._iso(START + 1)),
    ("lock_utc", wl._iso(NOW - 5)), ("id", "nfl:espn:31337"), ("id", "nba:espn:abc"), ("teams", ["LAL", "DEN"]),
])
def test_unproved_fixture_cannot_attach_but_offer_remains(field, invalid):
    rows, e = slate()
    e[field] = invalid
    assert "board_game" not in combo(build(rows, e))


@pytest.mark.parametrize("slot,index,value", [
    (0, 1, START + 1), (0, 2, "102"), (1, 5, "BOS"), (1, 10, "first_half"), (1, 12, None),
    (2, 2, "102"), (2, 1, START + 1), (2, 6, "Cross-game combo"), (2, 4, "One Guard"),
    (2, 5, "DEN/MIA"), (2, 6, "GSW @ LAL"), (2, 8, "points"),
])
def test_conflicting_source_slots_remain_unlinked(slot, index, value):
    rows, e = slate()
    rows[slot][index] = value
    assert "board_game" not in combo(build(rows, e))


@pytest.mark.parametrize("case", ["ambiguous", "stale", "clock_conflict", "one_club", "two_teams_same_club"])
def test_no_link_without_fresh_unique_game(case):
    rows, e = slate()
    args = {}
    if case == "ambiguous":
        args["other"] = dict(e, id="nba:espn:31338")
    elif case == "stale":
        args["at"] = NOW - wl.FRESH
    elif case == "clock_conflict":
        row = deepcopy(rows[0])
        row[0], row[1] = "4", START + 1
        rows.append(row)
    elif case == "one_club":
        rows.pop(1)
    else:
        rows[1][5:7] = rows[0][5:7]
    assert "board_game" not in combo(build(rows, e, **args))


def test_alternate_only_lead_keeps_own_price_and_scope():
    rows, e = slate()
    extra = deepcopy(rows[-1])
    extra[0], extra[3], extra[10], extra[11], extra[13] = "11", "199", "first_half", 22.5, None
    view = build(rows, e, prices=[("demon", extra)])
    item, = [r for r in json.loads(view["body"])["records"] if r.get("price_ladder_only")]
    assert item["board_game"] == e["id"]
    assert item["offer"]["line"] == 22.5 and item["market"]["period"] == "first_half"
    assert item["event"]["id"] == combo(view)["event"]["id"] and not item["slip_ok"]


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for board grouping")
def test_display_key_leaves_unproved_and_actionable_ids_unchanged():
    file = Path(__file__).resolve().parents[1] / "web" / "upgrade-hub.js"
    key = next(line for line in file.read_text(encoding="utf-8").splitlines() if line.lstrip().startswith("const gameKey ="))
    rows, e = slate()
    rec = combo(build(rows, e))
    script = f"""
      let early=false;
      const firstOf=()=>early;
      {key}
      const r={json.dumps(rec)}, orig=r.sport+'|'+r.event.id, confirm=r.sport+'|'+r.board_game;
      if(gameKey(r)!==confirm || gameKey({{...r,slip_ok:true}})!==orig || gameKey({{...r,board_game:null}})!==orig)process.exit(1);
      early=true;
      if(gameKey(r)!==orig)process.exit(1);
    """
    subprocess.run(["node", "-e", script], check=True, timeout=10)

"""lw-1209 (extreme_check 2026-12-09 'ladder leaks 17', kind opened_withheld_card): NFL Jahmyr Gibbs rush_yds - the PrizePicks
96.5 record was held (l10_contra, scout.chance_withheld) and the card read for it printed a 17-rung ladder. The card was the
moved line's: PrizePicks moved 96.5 -> 92.5 under the SAME offer id between the board read and the card read, and 92.5 is
unheld. Rule (cw-1204b): a card opened from a withheld record prints no chance - no ladder rung, no distribution chart.
  server  the shared card key carries the record's revision / hold / withheld mark and the prop's withheld lines, and the doc is
          built from the snapshot that key was read from: a doc cached while a line was unheld is never served once it is held
          (and the reverse); withheld_line / unquoted_rung / opened_withheld_card cannot come from a cached copy.
  client  the hub card opened from a withheld row draws no ladder or chart even when the doc it reads is the moved, unheld line.
Unheld cards are unchanged. Every name / number is a TEST FIXTURE shaped on the live case."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace_api as api
import workspace_sports as ws

ROOT = Path(__file__).resolve().parents[1]
PROP = ("nfl:espn:401873117", "nfl:player:espn:4429795", "rush_yds", "full_game")
LADDER = [{"line": ln, "p_over": po, "p_under": round(1 - po, 6), "p_push": 0.0, "stored": ln == 92.5}
          for ln, po in ((59.5, 0.703054), (82.5, 0.500545), (92.5, 0.41874), (93.5, 0.410937), (95.5, 0.395),
                         (96.5, 0.388), (112.5, 0.279331))]
BINS = [[90, 5, 0.2]]


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.delenv("SCOUT_CHANCE_WITHHOLD", raising=False)
    monkeypatch.delenv("SCOUT_CW_ALL_HELD", raising=False)


def _ix(book, rid, line, wh=False, hv=None, rev=None):
    rec = {"player": {"opponent": "MIN"}, "history": {"l10": None}, "market_chance": None,
           "offer": {"platform": book, "platform_label": book, "line": line, "over": {}, "under": {},
                     "seen_at": "2026-12-09T22:00:00Z", "revision": rev or f"d-{rid}-{line}"},
           "scout": {"p_side": None, "grade": None, "chance_withheld": True if wh else None}, "key": f"k-{rid}"}
    d = {"rec": json.dumps(rec), "st": PROP[2], "scope": PROP[3], "pid": PROP[1], "l": line, "e": PROP[0], "pkey": "pk",
         "fid": "f1", "books": ([], []), "at": None, "model": "sm-1", "lean": None, "po": None, "pu": None,
         "rev": rev or f"d-{rid}-{line}", "read_rev": f"r-{rid}-{line}-{int(bool(wh))}"}
    if wh:
        d["wh"] = 1
        d["hv"] = hv or "l10-1"
    else:
        d["po"], d["pu"] = 0.42, 0.58
    return d


def _snap(entries, gen=1):
    idx = {(e[0], e[1]): _ix(*e) for e in entries}
    return {"index": idx, "props": {(PROP[0], "pk", PROP[2], PROP[3]): list(idx)}, "body": b"{}", "gen": gen}


def _board(pp_line=96.5, pp_held=True):
    """The live board shape: BetRivers / Unibet 96.5 l10_contra (withheld), FanDuel 95.5 price_old (withheld), Underdog 95.5 and
    Bovada 93.5 unheld; PrizePicks (one offer id) at 96.5 held, or moved to 92.5 unheld."""
    return [("betrivers", "s-br", 96.5, True), ("unibet_au", "s-ub", 96.5, True), ("fanduel", "s-fd", 95.5, True, "po-1204"),
            ("underdog", "s-ud", 95.5, False), ("bovada", "s-bv", 93.5, False),
            ("prizepicks", "s-pp", pp_line, pp_held, None, f"d-pp-{pp_line}")]


@pytest.fixture
def player(monkeypatch):
    pl = {"markets": [], "forecasts": {"f1": {"line": 92.5}}, "details": {"f1": {"bins": BINS, "ladder": copy.deepcopy(LADDER)}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None if path.endswith("history") else pl)
    return pl


def _det(doc):
    return doc["sports_card"]["detail"]


def _lines(doc):
    return [r["line"] for r in _det(doc)["ladder"]]


# ------------------------------------------------------------------------------------------------ line_doc (the case itself)
def test_withheld_record_card_prints_no_rung_and_unheld_card_keeps_its_ladder(monkeypatch, player):
    snap = _snap(_board())
    monkeypatch.setitem(ws._SNAP, "nfl", snap)
    st, held = ws.line_doc(object(), "nfl", "prizepicks", "s-pp")
    assert st == 200 and _det(held)["ladder"] == [] and _det(held)["bins"] == []
    assert not any(r.get("p_over") is not None or r.get("p_under") is not None for r in _det(held)["ladder"])
    # the unheld Underdog 95.5 card: every rung but the lines only withheld records offer (96.5); 95.5 stays (Underdog prints it)
    st, ud = ws.line_doc(object(), "nfl", "underdog", "s-ud")
    assert st == 200 and _lines(ud) == [59.5, 82.5, 92.5, 93.5, 95.5, 112.5] and _det(ud)["bins"] == BINS
    # the snap= argument builds the same doc as the module snapshot (unheld card unchanged)
    assert ws.line_doc(object(), "nfl", "underdog", "s-ud", snap=snap) == (st, ud)


def test_line_state_moves_with_the_hold_and_the_withheld_lines():
    a = ws.line_state(_snap(_board()), "underdog", "s-ud", "nfl")
    assert a == ws.line_state(_snap(_board()), "underdog", "s-ud", "nfl")                   # same board: same key
    held = ws.line_state(_snap(_board()), "prizepicks", "s-pp", "nfl")
    moved = ws.line_state(_snap(_board(92.5, False)), "prizepicks", "s-pp", "nfl")
    assert held[2] is True and moved[2] is False and held != moved
    # a sibling line becoming withheld changes the unheld card's key (its ladder drops that rung)
    b = _board()
    b[4] = ("bovada", "s-bv", 93.5, True)
    assert ws.line_state(_snap(b), "underdog", "s-ud", "nfl") != a
    assert ws.line_state(_snap(_board()), "prizepicks", "s-missing", "nfl") is None


# ------------------------------------------------------------------------------------------------ the shared card (cache) key
class _Srv:
    """srv.shared with every answer kept (a TTL that never runs out): what a cached copy can serve, it serves."""
    def __init__(self):
        self.store, self.built = {}, 0

    def shared(self, key, fn, ttl=None):
        if key not in self.store:
            self.built += 1
            got = fn()
            self.store[key] = got[:2]
        return self.store[key]


def _read(srv, monkeypatch, entries, book="prizepicks", rid="s-pp"):
    snap = _snap(entries)
    monkeypatch.setitem(ws._SNAP, "nfl", snap)
    monkeypatch.setattr(ws, "snapshot", lambda srv_, lg: snap)
    st, body = api._line_for(srv, "nfl", book, rid)
    assert st == 200
    return json.loads(body)


def test_cached_card_is_never_served_across_a_hold_or_a_line_move(monkeypatch, player):
    srv = _Srv()
    # 1) PrizePicks 92.5 unheld: its card has the ladder (the stored rung is this forecast's own line)
    d1 = _read(srv, monkeypatch, _board(92.5, False))
    assert 92.5 in _lines(d1) and _det(d1)["bins"] == BINS
    # 2) the same offer id is now held at 96.5: the cached unheld copy is NOT served - no rung, no chart
    d2 = _read(srv, monkeypatch, _board(96.5, True))
    assert _det(d2)["ladder"] == [] and _det(d2)["bins"] == [] and d2["record"]["offer"]["line"] == 96.5
    # 3) and back: the cached withheld copy is not served for the unheld line either
    d3 = _read(srv, monkeypatch, _board(92.5, False))
    assert _lines(d3) == _lines(d1)
    # 4) nothing changed: one shared copy (members on the same line still cost one build)
    n = srv.built
    _read(srv, monkeypatch, _board(92.5, False))
    assert srv.built == n


def test_sibling_hold_reaches_a_cached_unheld_card(monkeypatch, player):
    srv = _Srv()
    assert 93.5 in _lines(_read(srv, monkeypatch, _board(), "underdog", "s-ud"))
    b = _board()
    b[4] = ("bovada", "s-bv", 93.5, True)                     # Bovada 93.5 is withheld now: the only book at 93.5
    assert 93.5 not in _lines(_read(srv, monkeypatch, b, "underdog", "s-ud"))


# ------------------------------------------------------------------------------------------------ the hub card (client)
CARDS = """
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => 'W(' + x + ')', sideWord: s => s});
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cases.map(([rw, dw]) => P.factors(
  {sport: 'nfl', offer: {line: rw ? 96.5 : 92.5}, market: {stat_label: 'Rush Yards'}, player: {}, scout: {chance_withheld: rw || null}},
  {record: {scout: {chance_withheld: dw || null}}, sports_card: {forecast: {mean: 80.1, at: 'T'}, games: [],
   detail: {bins: %s, ladder: %s}}}))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_hub_card_opened_from_a_withheld_row_draws_no_ladder_or_chart(tmp_path):
    js = tmp_path / "cards.mjs"
    js.write_text(CARDS % (json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), json.dumps(BINS), json.dumps(LADDER)),
                  encoding="utf-8")
    cases = [[True, False], [False, True], [True, True], [False, False]]
    out = subprocess.run(["node", str(js), json.dumps(cases)], capture_output=True, text=True, encoding="utf-8", check=True)
    moved, own, both, unheld = json.loads(out.stdout)
    for h in (moved, own, both):                  # the stale held row + the moved line's doc; a withheld doc; both
        assert "At another line" not in h and "Outcome distribution" not in h and "%" not in h, h
        assert "Projected" in h                   # the rest of the forecast panel is still drawn
    assert "At another line" in unheld and "Outcome distribution" in unheld and "41.9%" in unheld

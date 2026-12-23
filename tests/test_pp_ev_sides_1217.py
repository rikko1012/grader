"""One-sided PrizePicks lines and other books never inherit a 2-pick return."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import time

import pytest

import board_parity
from gradecore import parity
from gradecore.tests.pickem_ref import reference_tables  # noqa: F401
from tests.book_rules_fixture import like_the_app
from tests.test_pickem_ev import book, rec, snap
import workspace_books as wb
import workspace_ev as ev
import workspace_market_edge as edge


def row(missing=None, player="player", sport="cs2"):
    r = dict(rec(player, 20.5, p_over=.65, p_under=.35), sport=sport)
    r["scout"].update(side="under" if missing == "over" else "over", p_side=.65, units=1.)
    if missing:
        r["offer"][missing]["offered"] = False
        r["scout"]["offer_fact"] = {"kind": "one_sided", "actionable": True}
    return r


@pytest.mark.parametrize("missing", ["over", "under"])
def test_no_rating_or_size_and_clear_reused_record(missing, reference_tables, monkeypatch):
    monkeypatch.setattr(board_parity, "rows_on", lambda: True)
    original = row()
    previous = board_parity.attach(original, rated=True)["parity"]
    assert previous["be"] == pytest.approx(3 ** -.5, abs=1e-6) and previous["ev"] > 0
    only = dict(row(missing), parity=deepcopy(previous))
    assert parity.of_record(only, rated=True) is None
    assert "parity" not in board_parity.attach(only, rated=True)
    assert only["scout"] == row(missing)["scout"]
    assert parity.of_record(original, rated=True) == previous


@pytest.mark.parametrize("line", [20.5, 21.5])
def test_external_line_cannot_inherit_entry_ev(line, reference_tables):
    source = row()
    source["parity"] = parity.of_record(source, rated=True)
    held = deepcopy(source)
    opt = dict(offered=True, payout=1.9)
    comp = wb.derive("sleeper", "Sleeper", "pickem", "cs2", [source], line, opt, opt, 10., 10., "offer")
    assert "parity" not in comp and source == held


@pytest.mark.parametrize("missing", ["over", "under"])
def test_real_quote_stays_but_no_pp_edge_even_in_other_app_counts(missing, monkeypatch, reference_tables):
    like_the_app(monkeypatch)
    offered = "under" if missing == "over" else "over"
    prices = (2.40, 1.60) if offered == "under" else (1.60, 2.40)
    graded = row(missing, "one", "nba")
    control = row(None, "two", "nba")
    books = [book(k, 20.5, *prices, 10) for k in ("fanduel", "betrivers")]
    source = snap([(graded, books), (control, books)])
    cs2 = row(missing, "model", "cs2")
    cs2_snapshot = {"body": b"cs2", "index": {}}

    def records(_, sport):
        if sport == "nba":
            return [graded, control], source
        return ([cs2], cs2_snapshot) if sport == "cs2" else (None, None)

    monkeypatch.setattr(wb, "records", records)
    monkeypatch.setattr(ev, "_LEGS", {})
    monkeypatch.setattr(ev, "_FAIR", {})
    allowed = {"nba": True, "cs2": True}

    def build(app, name, n):
        return ev.build(None, ev.params({"app": app, "entry": name, "n": str(n)}, ["fanduel", "betrivers"]), allowed)

    for d in (build("prizepicks", "power", 2), build("prizepicks", "flex", 6)):
        one = [x for x in d["rows"] if x["key"].endswith("pr-one")]
        assert len(one) == 1 and one[0]["side"] == offered and one[0]["p_market"] > .57
        assert all(one[0].get(k) is None for k in ("ev", "ev_model", "be", "entry_ev", "american"))
        assert one[0]["price_basis"] == "payout_required"
        assert all(m["be"] is None and m["ev_model"] is None for m in d["model_only"])
        assert [m["side"] for m in d["model_only"]] == [offered]
        assert d["plays"]["prizepicks"] == 1
        two = [x for x in d["rows"] if x["key"].endswith("pr-two")]
        assert len(two) == 2 and all(x["be"] is not None for x in two)
        assert sum(x["ev"] > 0 for x in two) == 1
    assert build("underdog", "standard", 2)["plays"]["prizepicks"] == 1
    edges = edge.edges(None, "nba", [graded, control], time.time())
    assert "fav" not in edges["prizepicks|pr-one"]
    assert edges["prizepicks|pr-two"]["fav"]["edge"] > 0


def test_a_line_graded_beside_the_model_also_gets_the_books_number_for_its_side(monkeypatch, reference_tables):
    """Dec 23 2026: the board gives every line a side (grade_every); the model's own record keeps none. Where the books favour the
    other side, the card still states their number for Grader's side."""
    import grade_every
    like_the_app(monkeypatch)
    r = row(None, "one", "nba")
    r["scout"] = {"side": None, "grade": None, "units": None, "p_side": None, "hold": {"short": "No clear side", "reason": "x"}}
    r["market_chance"] = {"p_over": .4, "p_under": .6, "sources": 2}
    monkeypatch.setattr(wb, "records", lambda _, sport: ([r], snap([(r, [book(k, 20.5, 1.60, 2.40, 10) for k in ("fanduel", "betrivers")])]))
                        if sport == "nba" else (None, None))
    monkeypatch.setattr(ev, "_LEGS", {})
    monkeypatch.setattr(ev, "_FAIR", {})
    app, rid = r["offer"]["platform"], str(r["offer"]["offer_id"])
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    grade_every.reset()
    grade_every.board_body("nba", json.dumps({"records": [r]}).encode(), wait=True)      # the board members read: this line leans Under
    assert grade_every.shown_side("nba", app, rid) == "under"
    got = edge.edges(None, "nba", [r], time.time())[f"{app}|{rid}"]
    assert got["fav"]["side"] == "over" and got["scout"]["side"] == "under"
    assert got["scout"]["p"] < .5 < got["fav"]["p"] and got["scout"]["edge"] < 0 < got["fav"]["edge"]
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")                        # rollback: as before, no side = no second number
    assert "scout" not in edge.edges(None, "nba", [r], time.time())[f"{app}|{rid}"]
    grade_every.reset()


@pytest.mark.skipif(not shutil.which("node"), reason="node required")
def test_cached_reference_and_app_odds_fallback_are_suppressed():
    js = (Path(__file__).parents[1] / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    def extract(a, b):
        return js[js.index(a):js.index(b, js.index(a))]

    program = """
const assert = require("node:assert/strict");
const num = Number.isFinite, pct = String;
const H = {par:{odds:'decimal'}}, PAR={break_even:{prizepicks:{be:.57735,decimal:1.73}}};
""" + extract("  /* ---- 4.16 parity helpers", "  const evText =") + extract("  function appOdds(r)", "  function oddsLine(r)") + """
const r=""" + json.dumps(row("under", "player", "nba")) + """;
assert(!appOdds(r)?.text.startsWith('Needs'));
r.parity={be:.57735,ev:.1};
assert.equal(parOf(r),null);
assert.equal(evOf(r),null);
assert.equal(edgeBe(r),null);
r.offer.under.offered=true;
delete r.scout.offer_fact;
assert.equal(parOf(r).be,.57735);
assert.equal(evOf(r).ev,.1);
assert(appOdds(r).text.startsWith('Needs'));
"""
    subprocess.run(["node", "-e", program], check=True, timeout=15)

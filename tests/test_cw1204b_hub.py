"""cw-1204b on the member hub (owner 2026-12-04, logs/nfl_contain_1204/AMENDMENT.md Amendment 2): EVERY held NFL / NBA quote
carries Sports' marker (x.wh = "cw-1204b"; "cw-1204" for round-1 rows), so its record, index entry, os-3 label, card grade
inputs, rendered decision strip / Why facts / slip tray, Tools EV and the card ladder print no chance - including the NBA-only
record paths round 1 never exercised (excl-push 'shown' basis on a whole line, hs-1 held side, pb-1, n4s-1). Unheld quotes,
the hub's own 'No clear side' / 'No edge over books' rows and the L5 / L10 history labels keep everything."""
import copy
import json
import shutil
import subprocess

import pytest

import workspace_sports as ws
from tests.test_pb2_surfaces_1203 import GRID, _doc

HOLDS = {"cap": "Held: priced far from even", "l10_contra": "Held: last-10 results contradict the lean",
         "role_low": "Held: the line is more than double the projection", "certain": "Held: the forecast puts all its weight on one side",
         "side": "Side not offered", "av_out": "Ruled out", "gate": "", "unsupported": "Held: t", "ratio_low": "Held: t"}
CHANCE_KEYS = ("p_side", "p_over", "p_under", "p_push", "po", "pu", "pp", "model_p", "pd", "pl")


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.delenv("SCOUT_CHANCE_WITHHOLD", raising=False)
    monkeypatch.delenv("SCOUT_CW_ALL_HELD", raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")


def _pcts(o):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k in CHANCE_KEYS and isinstance(v, float):
                out.append((k, v))
            out += _pcts(v)
    elif isinstance(o, list):
        for v in o:
            out += _pcts(v)
    return out


def _held_cases():
    """Every GRID case (NBA whole + half lines, NFL), held under every hold code, marked by Sports."""
    out = []
    for c in GRID:
        for code, t in HOLDS.items():
            x = {"b": code, "t": t, "v": "v", "wh": "cw-1204b"}
            if c["x"].get("ln") and c["league"] == "nba":
                x["hs"] = c["x"]["ln"]                                  # hs-1: an NBA hold keeps its side (inspectable)
            out.append(dict(c, x=x, name=f"{c['name']}|{code}"))
    return out


def _rec(c):
    return ws.record_of(c["league"], *_doc(c), {})


def test_every_marked_hold_prints_no_chance_on_record_index_or_card():
    import card_grade_inputs as gi
    n = 0
    for c in _held_cases():
        rec, x = _rec(c)
        s = rec["scout"]
        assert s.get("chance_withheld") is True, c["name"]
        assert _pcts(rec["scout"]) == [] and _pcts(x) == [], (c["name"], _pcts(rec["scout"]), _pcts(x))
        assert "shown" not in s and "chance_basis" not in s and (s.get("offer_fact") or {}).get("model_p") is None
        assert s["hold"]["reason"] is not None and s["hold"]["short"]      # the hold reason stays visible
        assert s["projection"] == c["mu"]                                    # the projection stays
        assert rec["history"] == _rec(dict(c, x={k: v for k, v in c["x"].items() if k != "wh"}))[0]["history"]
        g = gi.sports({"fid": "f1", "st": c["stat"]}, rec, {}, c["league"]) or {}
        assert g.get("chance") is None and not g.get("letter"), (c["name"], g)
        n += 1
    assert n >= 100


def test_unheld_rows_keep_their_chance():
    for c in GRID:
        rec, x = _rec(c)
        assert "chance_withheld" not in rec["scout"]
        assert rec["scout"]["p_over"] == c["po"] and x["po"] == c["po"], c["name"]
    # the hub's own 'no grade' rows (not Sports holds) are never withheld: no clear side / no edge keep both chances
    c = dict(GRID[0], x={"v": "cf-2"})
    rec, x = _rec(c)
    assert rec["scout"]["p_over"] == c["po"] and "chance_withheld" not in rec["scout"]


def test_a_stray_mark_on_an_unheld_side_is_ignored():
    c = next(c for c in GRID if c["x"].get("ln"))
    rec, _ = _rec(dict(c, x=dict(c["x"], wh="cw-1204b")))
    assert "chance_withheld" not in rec["scout"] and rec["scout"]["p_side"] is not None


def test_rollback(monkeypatch):
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "0")
    c = _held_cases()[0]
    a, xa = _rec(c)
    b, xb = _rec(dict(c, x={k: v for k, v in c["x"].items() if k != "wh"}))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) and xa == xb


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_rendered_hub_panels_print_no_percent_or_nan_on_a_withheld_row(tmp_path):
    """The hub's decision strip, Why facts and slip tray leg, run in node with the real print helpers (the pb-2 render
    harness), on every NBA / NFL held + marked record: no '%', no 'NaN', no 'undefined' anywhere."""
    from tests.test_pb2_hub_render_1203 import HARNESS, ROOT
    recs = [_rec(c)[0] for c in _held_cases()]
    # combined-1204 fix 1a: withheld AFTER os-3 - one-sided held lines now carry an os-3 fact ("Only X offered") beside the
    # withheld chance; rendered too (decision strip / Why facts / tray with a fact present and no chance)
    for o in ([1, 0], [0, 1]):
        for c in _held_cases():
            doc, m, q = _doc(c)
            recs.append(ws.record_of(c["league"], doc, m, dict(q, o=o), {})[0])
    assert sum(1 for r in recs if r["scout"].get("offer_fact") and r["scout"].get("chance_withheld")) >= 20
    data = tmp_path / "recs.json"
    data.write_text(json.dumps(recs), encoding="utf-8")
    js = tmp_path / "hub.js"
    js.write_text(HARNESS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js"), str(ROOT / "web" / "upgrade.js"), str(data)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert len(out) == len(recs)
    for r, o in zip(recs, out):
        txt = json.dumps([o["dec"], o["why"], o["tray"]])
        assert "%" not in txt and "NaN" not in txt and "undefined" not in txt, (r["key"], txt)
        assert o["raw"] is None


# ------------------------------------------------------------------------- Tools EV (workspace_markets._released_p)
def _grp(*recs, line=24.5):
    return {"recs": list(recs), "line": line, "quotes": []}


def _r(book, p_under, withheld=False):
    s = {"p_under": p_under, "p_over": None if p_under is None else 1 - p_under, "p_push": 0.0, "model_version": "sm-1"}
    if withheld:
        s.update(p_under=None, p_over=None, p_push=None, chance_withheld=True)
    return {"offer": {"line": 24.5, "platform": book}, "market": {"stat": "points"}, "scout": s}


def test_tools_ev_never_prices_with_a_withheld_record(monkeypatch):
    import workspace_markets as wm
    monkeypatch.setattr(wm, "model_released", lambda sport, stat: True)
    held, free = _r("betrivers", 0.86, withheld=True), _r("prizepicks", 0.61)
    held["scout"]["p_under"] = 0.86                                   # even a stray filled field is never read
    assert wm._released_p(_grp(held), "nba", "under") is None
    assert wm._released_p(_grp(held, free), "nba", "under") == (0.61, 0.0, "sm-1")
    assert wm._own_withheld(_grp(held, free), "betrivers") is True     # that book's quote gets no Grader chance
    assert wm._own_withheld(_grp(held, free), "fanduel") is False
    # the hub's generic hold (no marker: 'No edge over books') still prices - the skip is keyed on the marker only
    generic = _r("prizepicks", 0.58)
    generic["scout"]["hold"] = {"short": "No edge over books"}
    assert wm._released_p(_grp(generic), "nba", "under") == (0.58, 0.0, "sm-1")


def test_tools_ev_caller_uses_the_own_book_check():
    import inspect
    import workspace_markets as wm
    assert 'rel = None if _own_withheld(g, q["book"]) else _released_p(g, sport, side)' in inspect.getsource(wm)


# ------------------------------------------------------------------------- card ladder: ue / role props (line_doc)
LADDER = [{"line": ln, "p_over": po, "p_under": round(1 - po, 6), "p_push": 0.0}
          for ln, po in ((14.5, 0.6), (19.5, 0.3), (22.5, 0.2), (24.5, 0.1), (27.5, 0.05))]


def _card(monkeypatch, entries, opened, full=False, lg="nfl"):
    """entries: [(book, rid, line, wh, hv[, has_chance])]; the cached player file holds one ladder (the opened forecast's).
    An unwithheld entry prints a chance (po / pu in the index) unless has_chance is False (no forecast / line read)."""
    def ix(book, rid, line, wh, hv, has_chance=True):
        rec = {"player": {"opponent": "BOS"}, "history": {"l10": None}, "market_chance": None,
               "offer": {"platform_label": book, "over": {}, "under": {}, "seen_at": "2026-12-04T00:00:00Z"},
               "scout": {"p_side": None, "grade": None}, "key": f"k-{rid}"}
        d = {"rec": json.dumps(rec), "st": "points", "scope": "full_game", "pid": f"{lg}:player:espn:1", "l": line, "e": "ev",
             "pkey": "pk", "fid": "f1", "books": ([], []), "at": None, "model": "sm-1", "lean": None}
        d["po"] = d["pu"] = None
        if wh:
            d["wh"] = 1
        elif has_chance:
            d["po"], d["pu"] = 0.4, 0.6
        if hv:
            d["hv"] = hv
        return d
    recs = {(e[0], e[1]): ix(*e) for e in entries}
    monkeypatch.setitem(ws._SNAP, lg, {"index": recs, "props": {("ev", "pk", "points", "full_game"): list(recs)}})
    player = {"markets": [], "forecasts": {"f1": {"line": 14.5}},
              "details": {"f1": {"bins": [[10, 5, 0.2]], "ladder": copy.deepcopy(LADDER)}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None if path.endswith("history") else player)
    st, doc = ws.line_doc(object(), lg, *opened)
    assert st == 200
    if full:
        return doc["sports_card"]["detail"]
    return [r["line"] for r in doc["sports_card"]["detail"]["ladder"]]


def test_role_held_prop_keeps_only_unheld_quoted_rungs(monkeypatch):
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, "rg-1203"),
         ("fanduel", "fd-195", 19.5, False, None)]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5]      # 22.5 / 27.5 unquoted, 24.5 withheld
    e[1] = ("betrivers", "br-245", 24.5, True, "ue-1204")
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5]
    monkeypatch.setenv("SCOUT_CW_ALL_HELD", "0")                       # hub rollback: round 1 (withheld line only)
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5, 22.5, 27.5]


def test_other_held_prop_keeps_unquoted_rungs(monkeypatch):
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, "cap-3")]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5, 22.5, 27.5]   # only the withheld line goes
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, False, None)]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [r["line"] for r in LADDER]


# ------------------------------------------------------------------------- review fixes (2026-12-04, round 2 reviews)
def test_role_held_prop_withholds_the_distribution_chart_on_sibling_cards(monkeypatch):
    """The bins of a ue-1204 / role-held prop's distribution add up to the withheld chances: no sibling card draws them (a
    player file built before Sports dropped its PMF). A prop held only by other codes keeps its chart."""
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, "ue-1204")]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145"), full=True)["bins"] == []
    e[1] = ("betrivers", "br-245", 24.5, True, "cap-3")
    assert _card(monkeypatch, e, ("prizepicks", "pp-145"), full=True)["bins"] == [[10, 5, 0.2]]
    e[1] = ("betrivers", "br-245", 24.5, True, "ue-1204")
    monkeypatch.setenv("SCOUT_CW_ALL_HELD", "0")                        # hub rollback: round 1 (chart kept)
    assert _card(monkeypatch, e, ("prizepicks", "pp-145"), full=True)["bins"] == [[10, 5, 0.2]]


def test_records_that_print_no_chance_never_keep_a_rung(monkeypatch):
    """Free lines are lines a record PRINTS a chance at: a record with no forecast / line read (no po / pu in the index, e.g.
    a one-sided line) does not keep its rung on a ue-1204 / role-held prop."""
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, "rg-1203"),
         ("underdog", "ud-225", 22.5, False, None, False), ("fanduel", "fd-275", 27.5, False, None, False)]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5]


def test_a_withheld_line_an_unheld_record_also_prints_keeps_its_rung(monkeypatch):
    """cap-3 on one book beside an unheld book at the SAME line: the rung is the unheld record's own valid chance and stays on
    every sibling card; a line only withheld records offer is dropped. SCOUT_CW_ALL_HELD=0: round 1's drop exactly."""
    e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, "cap-3"),
         ("fanduel", "fd-245", 24.5, False, None), ("draftkings", "dk-275", 27.5, True, "sg-2")]
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5, 22.5, 24.5]
    # on a role-held prop the shared line is kept as well (an unheld record prints it); unquoted lines are not
    e[1] = ("betrivers", "br-245", 24.5, True, "rg-1203")
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 24.5]
    monkeypatch.setenv("SCOUT_CW_ALL_HELD", "0")
    assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5, 22.5]
    # the withheld record's own card shows no ladder at all (so its line never reaches its own card)
    assert _card(monkeypatch, e, ("betrivers", "br-245")) == []


def test_nba_role_held_prop_keeps_the_unheld_cards_chart_and_ladder(monkeypatch):
    """combined-1204 review (owner correction 3): the row-wide sub-rule is NFL only. NBA role holds are high probability alone
    (NBA_EXTREMES.md), so an NBA prop with a role-held (or ue-1204-marked) record keeps the unheld card's distribution chart
    and every ladder rung except the withheld line; the withheld record's own card still shows nothing."""
    for hv in ("rg-1203", "ue-1204"):
        e = [("prizepicks", "pp-145", 14.5, False, None), ("betrivers", "br-245", 24.5, True, hv),
             ("fanduel", "fd-195", 19.5, False, None)]
        assert _card(monkeypatch, e, ("prizepicks", "pp-145"), lg="nba") == [14.5, 19.5, 22.5, 27.5]   # only 24.5 goes
        assert _card(monkeypatch, e, ("prizepicks", "pp-145"), full=True, lg="nba")["bins"] == [[10, 5, 0.2]]
        assert _card(monkeypatch, e, ("betrivers", "br-245"), lg="nba") == []
        # the same prop on NFL: only unheld quoted rungs, no chart
        assert _card(monkeypatch, e, ("prizepicks", "pp-145")) == [14.5, 19.5]
        assert _card(monkeypatch, e, ("prizepicks", "pp-145"), full=True)["bins"] == []


def test_av1_record_with_no_grader_view_renders_its_hold_and_no_chance():
    """Sports now marks an av-1 hold on a quote with no Grader view (review 2026-12-04): the hub record keeps the hold reason,
    prints no chance and does not error."""
    c = dict(GRID[0], x={"b": "av_out", "t": "Ruled out (ESPN injury report)", "v": "av-1", "wh": "cw-1204b"})
    d, m, q = _doc(c)
    q = {k: v for k, v in q.items() if k != "f"}                        # no forecast, no line read
    rec, x = ws.record_of(c["league"], d, m, q, {})
    assert _pcts(rec["scout"]) == [] and x["po"] is None and x["pu"] is None
    assert (rec["scout"].get("hold") or {}).get("reason") or (rec["scout"].get("hold") or {}).get("short")

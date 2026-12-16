"""pa-1b on the v3 card: the forecast panel prints the corrected projection, never the uncorrected distribution beside it."""
import copy
import json

from tests.test_nbanfl_sweep_1212 import BINS, LADDER, _ix, player  # noqa: F401 (fixture)
import pytest

import workspace_sports as ws


def _doc(monkeypatch, pa):
    e = _ix("underdog", "s-u", 6.5, False)
    rec = json.loads(e["rec"])
    rec["scout"].update(projection=6.2, range80=[3.3, 9.1])
    e["rec"] = json.dumps(rec)
    if pa:
        e["pa"] = 1
    k = ("underdog", "s-u")
    monkeypatch.setitem(ws._SNAP, "nfl", {"index": {k: e}, "props": {(e["e"], "pk", e["st"], e["scope"]): [k]}, "body": b"{}", "gen": 1})
    st, doc = ws.line_doc(object(), "nfl", *k)
    assert st == 200
    return doc


def test_corrected_card(monkeypatch, player):  # noqa: F811
    player["forecasts"]["f1"].update(median=5, contributions=[{"label": "x", "value": 1}], interval=[2, 9])
    before = copy.deepcopy(player)
    c = _doc(monkeypatch, True)["sports_card"]
    assert c["forecast"]["mean"] == 6.2 and c["forecast"]["interval"] == [3.3, 9.1]
    assert "median" not in c["forecast"] and "contributions" not in c["forecast"]
    assert c["detail"]["bins"] == [] and [r["line"] for r in c["detail"]["ladder"]] == [6.5] and player == before


def test_without_the_mark_the_card_is_unchanged(monkeypatch, player):  # noqa: F811
    c = _doc(monkeypatch, False)["sports_card"]
    assert c["forecast"]["mean"] == 5.84 and c["detail"]["bins"] == BINS and len(c["detail"]["ladder"]) == len(LADDER)


def test_the_hub_reads_the_corrected_projection_without_touching_the_cache():
    fc = {"f1": {"po": .25, "pu": .75, "pp": 0, "mu": 3.0, "iv": [1.0, 6.0], "m": "sm-1"}}
    keep = copy.deepcopy(fc)
    ca = {"po": .426383, "pu": .573617, "pp": 0.0, "raw": [.25, .75, 0.0], "v": "pa-1b:2026-12-14", "mode": "L", "mu": 3.855, "mu0": 3.0}
    sc = ws.scout_at({"f": "f1", "ca": ca}, fc)
    assert sc["mu"] == ca["mu"] and sc["po"] == ca["po"] and sc["iv"] == pytest.approx([1.855, 6.855], abs=.006) and fc == keep

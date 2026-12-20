"""grades-cbb-1220: the web shows a cbb-1 CBB row as a Lean (0U, view only) with cbb-1's chance and projection; other rows unchanged."""
import json

import pytest

from sports.new_sports import cbb_grades as G, member
from sports.tests import test_cbb_grades_1220 as T
from sports.tests import test_new_sports_member_1211 as S
from tests.test_workspace_newsports_1211 import SW, call, API, fresh, ns, offer, recs  # noqa: F401  (ns is the fixture)
from tests.test_workspace_all_sports import env  # noqa: F401  (env is the fixture)


def _publish(fx, monkeypatch, offers):
    S.offers_file(fx.root, "cbb", offers)
    rows = []
    for o in offers:
        S.put(fx.root, S.receipt(o, p_over=0.7, ident=dict(S.proof(o), team_id="5", opponent_id="2"),
                                 inputs_hash="h-" + o["offer_id"]))
        rows += T._history(o, S.NOW)[:8]
    rows += T.population(end=S.NOW - __import__("datetime").timedelta(days=1))
    from sports.new_sports import store
    store.append(fx.root / "cbb" / "history.db", rows)
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(fx.root, sports=["cbb"])
    assert out["sports"]["cbb"]["status"] == "ok", out
    fresh()


def test_cbb1_row_shows_a_lean_with_its_own_chance(ns, monkeypatch):
    monkeypatch.setenv(G.FLAG, "1")
    _publish(ns, monkeypatch, [offer("cbb", "c1", line=29.5, stat="points")])
    monkeypatch.setenv(SW["cbb"], "1")
    row = S.joined(S.snap(ns.root, "cbb"))[0]
    rec = next(iter(recs(ns, "cbb").values()))
    sc = rec["scout"]
    dec = row["cbb1"]["p_over"] + row["cbb1"]["p_under"]
    assert (sc["grade"], sc["units"], sc["side"], rec["slip_ok"]) == ("Lean", 0.0, "under", False)
    assert sc["p_side"] == pytest.approx(row["cbb1"]["p_under"] / dec) and sc["p_side"] > 0.5
    assert sc["projection"] == pytest.approx(row["cbb1"]["mean"]) and sc["model_version"] == "cbb-1"
    assert sc["validation"]["label"] == "Lean Under" and sc["hold"] is None
    text = json.dumps(rec)
    for banned in ("hit rate", "Hit rate", "not yet", "shadow", "pending"):
        assert banned not in text, banned


def test_switch_off_keeps_the_model_estimate_row(ns, monkeypatch):
    monkeypatch.setenv(G.FLAG, "0")
    _publish(ns, monkeypatch, [offer("cbb", "c2", line=29.5, stat="points")])
    monkeypatch.setenv(SW["cbb"], "1")
    sc = next(iter(recs(ns, "cbb").values()))["scout"]
    assert sc["grade"] is None and sc["hold"]["short"] == "Model estimate" and sc["p_side"] == pytest.approx(0.7)

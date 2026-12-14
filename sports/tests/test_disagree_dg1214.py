"""dg-1214 (SPORTS_DISAGREE_NOLETTER, default OFF): a PrizePicks / Underdog NBA / NFL side the board's own market chance
prices under 50% (given no push) keeps its side and printed chance but gets no letter - a Lean, 0U, never a slip leg or a
featured best prop. Off: no quote carries a dg field and every output is exactly what it was. An existing hold wins.
Hub / Auto-build / POTD surfaces: tests/test_disagree_dg1214_hub.py (it may not import sports)."""
import json
import re
from pathlib import Path

import pytest

from sports import board_view, grade_rules, snapshots
from sports.slips import pool

FLAG = "SPORTS_DISAGREE_NOLETTER"
L10 = [5, 5, 0, 10]
MK = {"po": 0.54, "pu": 0.46, "n": 3}                    # books: Over 54% - Grader's Under is the other side


def _x(lg="nba", stat="points", po=0.38, pu=0.62, mu=18.0, line=20.5, mkc=MK, l10=L10, platform="prizepicks", **k):
    return board_view.quote_x(lg, stat, po, pu, mu, line, mkc, l10, platform=platform, **k)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(FLAG, "1")


def _cases():
    return [dict(), dict(po=0.48, pu=0.52, mu=20.0), dict(lg="nfl", stat="rush_yds", mu=40.0, line=50.5),
            dict(platform="underdog"), dict(mkc=None), dict(mkc={"po": 0.40, "pu": 0.60, "n": 2}),
            dict(l10=[10, 0, 0, 10]), dict(po=0.02, pu=0.98, mu=5.0), dict(platform="fanduel", own_po=0.52)]


def test_flag_off_is_byte_identical_and_carries_no_dg_field(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    unset = [json.dumps(_x(**c), sort_keys=True) for c in _cases()]
    for v in ("0", "", "off", "false", "no"):
        monkeypatch.setenv(FLAG, v)
        assert [json.dumps(_x(**c), sort_keys=True) for c in _cases()] == unset
    assert not any('"dg' in s for s in unset)
    assert json.loads(unset[0])[0]["gr"] == "A"           # the disagreement row is a staked A today
    # on: only the rows the rule marks change, and only by the dg fields + the letter
    monkeypatch.setenv(FLAG, "1")
    for c, was in zip(_cases(), unset):
        x, code = _x(**c)
        base, bcode = json.loads(was)
        assert code == bcode
        if x.get("dg"):
            assert {k: v for k, v in x.items() if k not in ("dg", "dgm", "gr", "gr0", "mw")} == \
                {k: v for k, v in base.items() if k != "gr"}
        else:
            assert x == base


def test_rule_fires_letter_becomes_lean_side_and_chance_kept(on, monkeypatch):
    x, code = _x()
    assert code is None and x["ln"] == "under" and x["pl"] == 0.62           # side + printed chance unchanged
    assert x["gr"] == "Lean" and x["gr0"] == "A" and x["mw"] == board_view.DG_WHY
    assert x["dg"] == board_view.DG_VERSION == "dg-1214" and x["dgm"] == 0.46
    assert x["pe"] is True and x["e"] == 16.0              # N4 does not fire here: the edge is positive by construction
    lean, _ = _x(po=0.48, pu=0.52, mu=20.0)                # a sub-band Lean is marked too (0U, no leg), no gr0
    assert lean["gr"] == "Lean" and lean["dg"] and "gr0" not in lean and "mw" not in lean
    held, _ = _x(lg="nfl", stat="rush_yds", mu=40.0, line=50.5)   # tests run with NFL contained: the gate hold wins
    assert held["b"] == "gate" and "dg" not in held
    from sports import containment
    monkeypatch.setattr(containment, "contained", lambda lg, stat: False)     # NFL letters released (ct-1b, as live)
    nfl, _ = _x(lg="nfl", stat="rush_yds", mu=40.0, line=50.5)
    assert nfl["gr"] == "Lean" and nfl["gr0"] == "A" and nfl["dg"]
    assert _x(platform="underdog")[0]["dg"]


def test_rule_does_not_fire_without_a_real_disagreement(on):
    assert "dg" not in _x(mkc=None)[0]                                       # no price is never disagreement
    assert "dg" not in _x(mkc={"po": 0.40, "pu": 0.60, "n": 2})[0]           # books agree
    assert "dg" not in _x(mkc={"po": 0.50, "pu": 0.50, "n": 2})[0]           # exactly even: no book side
    assert "dg" not in _x(platform="fanduel", own_po=0.52)[0]                # pick'em only (the evidence)
    assert "dg" not in _x(platform=None)[0]
    assert board_view.disagree_noletter("mlb", "prizepicks", "under", MK) is None
    assert board_view.disagree_noletter("nba", "prizepicks", None, MK) is None


def test_market_is_read_given_no_push_on_every_league(on):
    """An unconditional market with push mass can put BOTH sides under 50%: only the side under 50% given no push fires."""
    mk = {"po": 0.47, "pu": 0.49, "pp": 0.04, "n": 2}
    assert board_view.disagree_noletter("nfl", "underdog", "over", mk) == pytest.approx(0.47 / 0.96)
    assert board_view.disagree_noletter("nfl", "underdog", "under", mk) is None
    assert board_view.disagree_noletter("nba", "underdog", "under", mk) is None


def test_margin_is_the_frozen_one():
    assert board_view.DG_MAX_SIDE_MARKET == 0.50 and board_view.DG_LEAGUES == ("nba", "nfl")


def test_never_overlaps_n4(on):
    """N4 / n4s-1 fires when the market prices Grader's side at least as high as Grader; dg-1214 needs it under 50% while
    Grader's side is over 50% - a positive edge. No quote carries both."""
    for po in (0.30, 0.40, 0.45, 0.49, 0.51, 0.55, 0.60, 0.70):
        for mo in (0.30, 0.42, 0.48, 0.52, 0.58, 0.70):
            x, _ = _x(po=po, pu=1 - po, mu=22.0 if po > 0.5 else 18.0, mkc={"po": mo, "pu": 1 - mo, "n": 2})
            assert not (x.get("dg") and x.get("pe") is False), (po, mo, x)
            if x.get("dg"):
                assert x["e"] > 0


def test_an_existing_hold_wins(on, monkeypatch):
    for kw, code in ((dict(l10=[10, 0, 0, 10]), "l10_contra"), (dict(po=0.02, pu=0.98, mu=5.0), "ratio_low")):
        x, c = _x(**kw)
        monkeypatch.delenv(FLAG)
        assert (x, c) == _x(**kw) and x["b"] == code and c == code and "dg" not in x and "gr" not in x
        monkeypatch.setenv(FLAG, "1")
    # a hold applied after quote_x (os-2 one-sided, av-1) replaces x whole; cf-1 keeps its own reason beside the mark
    cf, _ = _x(calfb="identity-fallback:unrecorded")
    assert cf["cr"] == board_view.CALFB_VERSION and cf["mw"] == board_view.CALFB_WHY and cf["gr0"] == "A" and cf["dg"]


def _quote(rid, x, platform="underdog"):
    return {"record_id": rid, "platform": platform, "line": 20.5, "x": x,
            "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}


def test_marks_letter_and_best_prop_follow(on, monkeypatch, tmp_path):
    monkeypatch.setenv("NBA_BEST_PROP", "1")
    dg = _quote("dg", _x()[0])
    ok = _quote("ok", _x(po=0.42, pu=0.58, mkc={"po": 0.45, "pu": 0.55, "n": 2})[0])
    rows = [{"event_id": "e1", "player_id": "p1", "stat": "points", "quotes": [dg, ok]}]
    assert grade_rules.feature_best("nba", rows) == 1 and ok["x"].get("bp") == 1 and "bp" not in dg["x"]
    marks = grade_rules.marks_of(rows)
    assert marks["dg"] == {"gr": "Lean", "ln": "under", "dg": "dg-1214"}
    root = tmp_path / "snaps"
    snapshots.write_grade_marks(root / "nba", {"league": "nba"}, rows)
    monkeypatch.setattr(snapshots, "snap_root", lambda base=None: root)
    grade_rules._MARKS.clear()
    try:
        assert grade_rules.letter_for("nba", "dg", "under", "A") == "Lean"
        assert grade_rules.letter_for("nba", "dg", "over", "A") == "A"       # the mark is for its own side only
        assert grade_rules.disagree("nba", "dg", "under") and not grade_rules.disagree("nba", "dg", "over")
        assert not grade_rules.disagree("nba", "ok", "under") and not grade_rules.disagree("nba", None, "under")
        monkeypatch.delenv(FLAG)                 # rollback: a mark left by the last build is ignored at once
        assert grade_rules.letter_for("nba", "dg", "under", "A") == "A" and not grade_rules.disagree("nba", "dg", "under")
    finally:
        grade_rules._MARKS.clear()


def test_flag_off_marks_file_has_no_dg(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    rows = [{"event_id": "e1", "player_id": "p1", "stat": "points", "quotes": [_quote("dg", _x()[0])]}]
    assert grade_rules.marks_of(rows) == {}


def test_slip_pool_refuses_the_leg(monkeypatch):
    """sports/slips/pool: the same forecast is a leg with the flag off and refused with it on (the pool's own market_at,
    the board's value); an agreeing and an unpriced leg stay."""
    from sports import store
    from sports.tests import slip_world as w
    c = store.connect()
    try:
        got = w.world(c, [("dis", "TOR", 1, "under", 0.60), ("agree", "BOS", 2, "under", 0.60),
                          ("nomk", "NYK", 3, "over", 0.58)])
        boards = [{"markets": [
            {"mk": {"l": 20.5, "c": {"po": 0.54, "pu": 0.46, "n": 3}, "at": {}}, "q": [{"r": got["dis"][0], "l": 20.5}]},
            {"mk": {"l": 20.5, "c": {"po": 0.45, "pu": 0.55, "n": 3}, "at": {}}, "q": [{"r": got["agree"][0], "l": 20.5}]}]}]
        mk = pool.market_by_record(boards)
        monkeypatch.delenv(FLAG, raising=False)
        off = pool.build(c, "nba", "underdog", now=w.NOW, market_at=mk)
        assert {l["record_id"] for l in off["legs"]} == {got[k][0] for k in ("dis", "agree", "nomk")}
        assert board_view.DG_LEG_TEXT not in off["excluded"]
        monkeypatch.setenv(FLAG, "1")
        p = pool.build(c, "nba", "underdog", now=w.NOW, market_at=mk)
        assert {l["record_id"] for l in p["legs"]} == {got[k][0] for k in ("agree", "nomk")}
        assert p["excluded"][board_view.DG_LEG_TEXT] == 1
        # an existing hold keeps its own reason: the same leg held by the board is refused as held, not as dg-1214
        monkeypatch.setattr(grade_rules, "withheld",        # the board held this record (its cw-1204b mark)
                            lambda league, rid: board_view.CWB_VERSION if rid == got["dis"][0] else None)
        h = pool.build(c, "nba", "underdog", now=w.NOW, market_at=mk)
        assert got["dis"][0] not in {l["record_id"] for l in h["legs"]} and board_view.DG_LEG_TEXT not in h["excluded"]
        assert h["excluded"]["chance withheld on this held line"] == 1
    finally:
        c.close()


def test_hub_fixture_x_is_the_x_quote_x_gives(on):
    src = (Path(__file__).resolve().parents[2] / "tests" / "test_disagree_dg1214_hub.py").read_text(encoding="utf-8")
    lit = eval(re.search(r"X_DG = (\{.*?\})\s+#", src, re.S).group(1), {"True": True, "False": False})   # noqa: S307
    assert lit == _x()[0]
    assert re.search(r'DG_STAKE_TEXT = "([^"]+)"', (Path(__file__).resolve().parents[2] / "workspace_sports.py").read_text(
        encoding="utf-8")).group(1) == board_view.DG_STAKE_TEXT
    js = (Path(__file__).resolve().parents[2] / "web" / "sports" / "table.js").read_text(encoding="utf-8")
    assert 'books_disagree: "' + board_view.DG_STAKE_TEXT + '"' in js

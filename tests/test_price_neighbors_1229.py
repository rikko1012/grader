"""Regression receipts for adjacent alternate estimates. No outcome fitting."""
import json
from datetime import datetime, timezone

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, on, row


def _quote(i, line, estimate, n, prices, stat="points", app="bovada", sc=None, age=1, point=None):
    r = row(i, line=line, app=app, stat=stat, over=prices[0], under=prices[1],
            lt="alternate" if app == "bovada" else "standard", scout=sc,
            market=dict(p_over=estimate, p_under=1 - estimate, sources=n),
            slip_ok=False, research_only=True)
    if point:
        r["point_estimate"] = dict(projection=point, n=20)
    r["offer"].update(revision=str(i), seen_at=datetime.fromtimestamp(NOW - age, timezone.utc).isoformat())
    r["event"].update(id="nba:espn:11", teams=["T", "Q"])
    r["player"].update(id="nba:player:espn:9", key="espn9", name="Sample Name", opponent="Q")
    r["key"] = f"nba.nba:espn:11.espn9.{stat}.full_game.{line}"
    return r


def _model():
    return (_quote(1, 14.5, .6953, 3, (1.344828, 3.1), age=914,
                   sc=dict(chance_withheld=True, projection=17.746589)),
            _quote(2, 15.5, .6475, 3, (1.454545, 2.65), age=914,
                   sc=dict(side="over", grade="Lean", units=0., hold=None, projection=17.746589,
                           p_over=.669608, p_under=.330392, p_side=.669608, p_push=0.,
                           model_version="sm-1", chance_basis="incl_push")))


def _close():
    return (_quote(1, 35.5, .5229, 1, (1.74, 2.16), stat="pr", point=31.1),
            _quote(2, 36.5, .4978, 2, (1., 1.), stat="pr", app="prizepicks", point=31.1))


def _view(rows):
    n = g.STATS["errors"]
    wire, reads, _ = g.build("nba", body(*rows), drop=False, now=NOW, report=False)
    out = json.loads(wire)["records"]
    assert n == g.STATS["errors"]
    assert [r["offer"] for r in out] == [r["offer"] for r in rows]
    return {r["offer"]["line"]: r["scout"] for r in out}, reads


@pytest.mark.parametrize("case,old,anchor", [(_model, .667535, .669608), (_close, .489694, .490917)])
@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("reverse", [False, True])
def test_order_only_corrects_alternate_while_protecting_standard(monkeypatch, case, old, anchor, units, reverse):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    data = case()[::(-1 if reverse else 1)]
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "0")
    prior, _ = _view(data)
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "1")
    fixed, reads = _view(data)
    x, y = sorted(fixed)
    assert prior[x]["p_over"] == old < anchor == prior[y]["p_over"]
    assert fixed[y] == prior[y]
    assert fixed[x]["p_over"] >= anchor
    if case == _model:
        assert fixed[x]["p_over"] == anchor
        assert fixed[x]["source_hold"] == "chance_withheld"
    else:
        assert anchor < fixed[x]["p_over"] < .5
    assert fixed[x]["p_over"] + fixed[x]["p_under"] == pytest.approx(1.)
    assert fixed[x]["p_side"] == fixed[x]["p_" + fixed[x]["side"]]
    assert fixed[x]["grade"] is None and not fixed[x]["units"] and fixed[x]["hold"]["code"] == "std_line"
    assert str(y) in fixed[x]["validation"]["detail"]
    for k in ("std", "model_version", "projection", "side", "donor_until", "hold", "stake_reason"):
        assert fixed[x].get(k) == prior[x].get(k)
    # No new evidence or probability flows backward to the pricing or stake pass.
    assert round(next(iter(reads.values())).said[x][0], 6) == old


@pytest.mark.parametrize("case", [_model, _close])
@pytest.mark.parametrize("reason", ["different_game", "clock", "integer", "standard_off", "one_off", "split_market"])
def test_do_not_repair_an_unproven_pair(monkeypatch, case, reason):
    x, y = case()
    if reason == "different_game":
        y["event"]["id"] = "nba:espn:12"
    elif reason == "clock":
        y["offer"]["expires_at"] = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
    elif reason == "integer":
        x["offer"]["line"] += .5
    elif reason == "standard_off":
        monkeypatch.setenv("SCOUT_STD_LINE", "0")
    elif reason == "one_off":
        monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    elif reason == "split_market":
        y["market"]["period"] = "first_quarter"
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "0")
    prior, _ = _view([x, y])
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "1")
    assert _view([x, y])[0] == prior


@pytest.mark.parametrize("case", [_model, _close])
def test_switching_order_cannot_reuse_a_previously_cached_view_or_change_drafts(monkeypatch, case):
    rows = case()
    data = body(*rows)
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "0")
    old = g.board_body("nba", data, wait=True)
    base = g.for_slips("nba", rows)
    assert g.board_body("nba", data, wait=True) == old
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "1")
    changed = g.board_body("nba", data, wait=True)
    assert changed != old
    assert g.for_slips("nba", rows) == base
    fixed = json.loads(changed)["records"][0]
    assert not fixed["slip_ok"] and fixed["research_only"]
    assert fixed["scout"]["validation"]["adjacent_line"] == rows[1]["offer"]["line"]
    assert g.board_body("nba", data, wait=True) == changed
    monkeypatch.setenv("SCOUT_CURVE_ORDER", "0")
    assert g.board_body("nba", data, wait=True) == old


@pytest.mark.parametrize("conflict", ["one_source", "price_disagrees", "late", "clock", "push", "no_both", "capped"])
def test_no_native_order_when_input_is_insufficient_or_a_safety_rule_applies(conflict):
    rows = _model()
    _, reads = _view(rows)
    read = reads[g.prop_key(rows[0])]
    line, other = 14.5, 15.5
    po, end = .667535, NOW
    if conflict == "one_source":
        read.books[line] = (read.books[line][0], 1, None)
    elif conflict == "price_disagrees":
        read.books[line] = (g._logit(.65), 3, None)
        po = round(g._sig(.72 * read.books[line][0] + .11 * read.model_at(line)[0]), 6)
    elif conflict in ("late", "clock"):
        end = read.one[other][3] + int(conflict == "late")
    elif conflict == "push":
        src = read.one[other]
        fields = list(src[1])
        fields[g.ONE.index("p_push")] = .2
        read.one[other] = (src[0], tuple(fields), *src[2:])
    elif conflict == "no_both":
        read.both.remove(other)
    elif conflict == "capped":
        po = .5956
    assert g._native_price_neighbor(read, line, po, end) is None


@pytest.mark.parametrize("conflict", ["interior", "between", "no_both", "no_price", "native", "tied"])
def test_reflection_needs_an_unambiguous_endpoint(conflict):
    rows = _close()
    _, reads = _view(rows)
    read = reads[g.prop_key(rows[0])]
    line, other = 35.5, 36.5
    po = .489694
    if conflict == "interior":
        read.both.add(34.5)
    elif conflict == "between":
        read.both.add(36.)
    elif conflict == "no_both":
        read.both.remove(other)
    elif conflict == "no_price":
        del read.books[other]
    elif conflict == "native":
        read.model[other] = (.09, True)
    elif conflict == "tied":
        po = .490917
    assert g._near_price_neighbor(read, line, po) is None

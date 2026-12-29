"""Reproduce named policy inputs without changing member, EV or stored draft fields."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

import autobuild_entry as entry
import autobuild_log as log
import slip_modes
import slip_quality as sq
import workspace_api as api
from tests.test_autobuild_entry_price_1228 import opts, pool
from tests.test_autobuild_receipt_1215 import page, slip
from tests.test_slip_generate_api import gen, _log_lines
from tests.test_slip_modes import build as mode_build, nfl
from tests.test_workspace_api import env, get, post  # noqa: F401


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("AUTOBUILD_LOG", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")


def no_private(doc):
    encoded = json.dumps(doc)
    for key in ("entry_policy", "draft-inputs-1", "selection_enabled", "value_enabled",
                "reference_by_losses", "reference_conflict", "rank_p_exact", "market_decided"):
        assert key not in encoded


@pytest.mark.parametrize("origin,anchor", [("generate", False), ("generate", True), ("ev-slips", False)])
def test_build_snapshot_survives_settings_change_without_claiming_an_offered_price(tmp_path, monkeypatch, origin, anchor):
    legs = pool([.70, .69])
    if origin == "ev-slips":
        for leg in legs:
            leg["market_decided"] = True
    initial = deepcopy(legs)
    out = slip_modes.build_around(legs, opts(), legs[0]) if anchor else sq.build(legs, opts())
    one, = out["slips"]
    assert initial == legs
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    monkeypatch.setattr(entry, "tiers", lambda *a: pytest.fail("must not reconstruct from later policy"))
    path = tmp_path / "receipts"
    assert log.record(path, "a", {}, [one], source=origin) == 1
    r, = page(path)
    assert r["used"]["entry_policy"] == {
        "version": "draft-inputs-1", "selection_enabled": True, "value_enabled": True,
        "path": "distinct_game_reference", "same_event": False,
        "reference_by_losses": [3.], "reference_conflict": False}
    assert r["source"] == "autobuild" and r["used"]["origin"] == origin
    assert r["payout_status"] == "not_recorded"
    assert all(l["market_decided"] is (origin == "ev-slips") for l in r["legs"])
    no_private(api._wire_slip(dict(one, payout=None), None, datetime.now(timezone.utc)))


def test_reference_and_each_effective_switch_change_the_identity(tmp_path, monkeypatch):
    path = tmp_path / "receipts"
    def build():
        return sq.build(pool([.70, .69]), opts())["slips"][0]
    cases = []
    for selection, value in [(1, 1), (1, 0), (0, 1), (0, 0)]:
        monkeypatch.setenv("SCOUT_SELECTION_PRICE", str(selection))
        monkeypatch.setenv("SCOUT_GRADE_VALUE", str(value))
        cases.append(build())
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "1")
    assert build()["_entry_policy"] == cases[1]["_entry_policy"]
    monkeypatch.setattr(entry, "tiers", lambda *a: {0: 3.01})
    cases.append(build())
    assert log.record(path, "a", {}, cases) == 5
    log._SEEN.clear()
    log._SEEDED.clear()
    assert log.record(path, "b", {}, cases) == 0
    rows = page(path)
    assert len({r["id"] for r in rows}) == 5
    settings = [r["used"]["entry_policy"] for r in rows]
    assert [p["path"] for p in settings[2:4]] == ["disabled", "disabled"]
    assert settings[-1]["reference_by_losses"] == [3.01]


def test_linked_and_same_game_drafts_never_labelled_distinct():
    legs = pool([.64, .63], "underdog")
    legs[1]["event"] = legs[0]["event"]
    same, = sq.build(legs, opts(kind="standard", book="underdog", same_match=True))["slips"]
    assert same["_entry_policy"]["path"] == "shared_game_research"
    assert same["_entry_policy"]["same_event"] is True
    assert same["all_hit"] is None and same["payout"] is None
    for mode, kw in [("game", {"game": ("nfl", "e1")}), ("corr", {})]:
        linked, = mode_build(nfl(p=.7), mode, size=3, count=1, **kw)["slips"]
        assert linked["_entry_policy"]["path"] == "linked_research"
        assert linked["_entry_policy"]["same_event"] is True
        no_private(api._wire_slip(linked, None, datetime.now(timezone.utc)))


def test_conflict_and_audit_failure_are_not_member_prices(monkeypatch):
    s, = sq.build(pool([.76]*4, "underdog"), opts(4, "flex", "underdog"))["slips"]
    assert s["_entry_policy"]["reference_conflict"] is True and s["payout"] is None
    assert s["_entry_policy"]["reference_by_losses"] == [6., 1.4]
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    def fail(*a):
        raise RuntimeError("unavailable")
    monkeypatch.setattr(entry, "tiers", fail)
    result, = sq.build(pool([.70, .69]), opts())["slips"]
    assert "_entry_policy" not in result


def test_legacy_and_invalid_settings_omitted(tmp_path):
    p = sq.build(pool([.70, .69]), opts())["slips"][0]["_entry_policy"]
    path = tmp_path / "receipts"
    cases = [None, dict(p, private="do-not-echo"), dict(p, path="do-not-echo"),
             dict(p, reference_by_losses=[1, 2]), dict(p, selection_enabled=0),
             dict(p, same_event=True), dict(p, reference_by_losses=[float("nan")])]
    rows = [dict(slip(), at="a", decision_id=f"draft-{i}", **({"entry_policy": v} if v else {}))
            for i, v in enumerate(cases)]
    path.write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf-8")
    data = page(path)
    assert len(data) == len(rows) and all("entry_policy" not in row["used"] for row in data)
    assert "do-not-echo" not in json.dumps(data)


def test_private_receipt_never_enters_response_saved_or_restored_draft(env, monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    status, doc = gen(env, slips=1)
    assert status == 200 and doc["slips"], doc.get("shortage")
    assert _log_lines()[0]["entry_policy"]["path"] == "disabled"
    no_private(doc)
    draft = {"version": 1, "slips": doc["slips"]}
    rev = get(env, "state")[1]["rev"]
    status, saved = post(env, "state", {"rev": rev, "studio": draft})
    assert status == 200
    no_private(saved)
    status, restored = get(env, "state")
    assert status == 200 and restored["studio"] == draft
    no_private(restored)


@pytest.mark.parametrize("logged", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_ev_route_and_actual_market_flag_are_separate_inputs(env, monkeypatch, logged, enabled):
    from tests.test_slip_quality import rec
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", str(int(enabled)))
    legs = [sq.make_leg(rec(f"p{i}", f"e{i}", .61, book="underdog", start="2099-01-01T00:00:00Z"), None)
            for i in range(2)]
    rows = [dict(key="|".join((l["sport"], l["book"], l["row_id"])), side=l["side"], line=l["line"],
                 basis="market", ev=.1, p_market=.67, sources=[dict(kind="sportsbook", age_s=30)]) for l in legs]
    prices = {"rows": rows, "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    monkeypatch.setattr(api, "_slip_table", lambda s: None)
    monkeypatch.setattr(api, "_slip_pool", lambda *a: (legs, {}))
    options = opts(kind="standard", book="underdog", sports=("cs2",), mix="single", same_match=False,
                   no_repeat=True, lines="standard", research=True, exclude=(), side="any")
    code, body = api._generate(None, options, prices, log=logged)
    assert code == 200
    public = json.loads(body)
    out, = public["slips"]
    assert "all_hit" not in out and "ev" not in out and out["price_basis"] == "base_reference"
    no_private(public)
    private = _log_lines()
    assert len(private) == int(logged)
    if logged:
        row, = private
        assert row["source"] == "ev-slips"
        assert row["entry_policy"]["selection_enabled"] is enabled
        assert all(l["market_decided"] is enabled and l["rank_p_exact"] == .67 and l["p"] == .61 for l in row["legs"])

"""Use the native CS2 publisher on saved rows. Supply synthetic price evidence
only at the EV handoff to exercise the shared selection gate."""
import json
import time

import pytest

import server
import workspace_api as api
import workspace_ev as ev
from tests.test_build_modes_api import gen
from tests.test_workspace_api import env, fresh, get, pair, track  # noqa: F401


_native_board = server.board_payload


@pytest.mark.parametrize("case", ["exact", "missing_line", "missing_model", "moved", "held", "risk_zero",
                                  "one_open", "one_missing", "one_modified"])
def test_native_cs2_offer_proof_on_both_generator_routes(env, monkeypatch, case):  # noqa: F811
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: None)
    monkeypatch.setattr(server, "BOARD", {x["id"]: x for x in env.rows})
    monkeypatch.setattr(server, "board_payload", _native_board)
    monkeypatch.setattr(server, "awp_role", lambda *a: (False, "known"))
    monkeypatch.setattr(server.roles, "igl_role", lambda *a: (False, "known"))
    monkeypatch.setattr(server.role_display, "cs2_label", lambda *a: None)
    monkeypatch.setattr(server.cs2_roles, "card_role", lambda *a, **kw: None)
    legs = pair(env)
    assert track(env, legs)[0] == 200
    stored = get(env, "mine")[1]["receipts"]
    assert stored
    prices = []
    for x in env.rows:
        if x["book"] != "underdog":
            continue
        side = "over" if x["side"] == "More" else "under"
        if case.startswith("one_"):
            closed = side if case == "one_missing" else ("under" if side == "over" else "over")
            key = "lower" if closed == "under" else "higher"
            x[closed + "_available"] = False
            x[key] = x["price_" + key] = None
            if case == "one_modified":
                x["higher" if side == "over" else "lower"] = .80
        elif case == "risk_zero":
            x["units"] = 0
        elif case == "held":
            x["hltv_retry"] = True
        elif case == "missing_line":
            x.pop("graded_line")
        elif case == "missing_model":
            x.pop("graded_model")
        elif case == "moved":
            x["graded_line"] += .5
        prices.append(dict(key="cs2|underdog|" + x["id"], side=side, line=x["line"], basis="market",
                           ev=.1, p_market=.65, sources=[dict(kind="sportsbook", age_s=30)]))
    fresh()
    data = dict(as_of=time.time(), app="underdog", entry="standard", n=2, rows=prices)
    monkeypatch.setattr(ev, "shared", lambda *a: (200, json.dumps(data).encode()))
    standard = gen(env, user="second", slips=1)
    priced = get(env, "ev-slips?app=underdog&entry=standard&n=2&slips=1&sports=cs2", user="second")
    assert get(env, "mine")[1]["receipts"] == stored
    if case in ("missing_line", "missing_model"):
        assert standard[1]["pool"]["excluded"].get("no_forecast")
    # A standard one-direction, unmodified Underdog payout covering
    # Grader's own offered side remains intentional under offer_sides.
    assert standard[0] == priced[0] == 200
    assert [bool(d["slips"]) for _, d in (standard, priced)] == [case in ("exact", "one_open")] * 2

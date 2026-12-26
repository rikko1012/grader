"""End-to-end checks for CS2 exposure, independent display stakes and old saved rows."""
import json
import time

import pytest

import grade_every as ge
import server
import units_all
import workspace_api as api
import workspace_ev as ev
from tests.test_build_modes_api import gen
from tests.test_workspace_api import env, fresh, get, pair, track  # noqa: F401
from tests.workspace_fixture import row


_native_board = server.board_payload


def _slate(start, full):
    """Per game, one team has five kills and four HS offers. One uncapped peer on PrizePicks."""
    out = []
    for match in (100, 200):
        for i in range(10):
            t, o = (f"A{match}", f"B{match}") if i < 5 else (f"B{match}", f"A{match}")
            who = f"Q{match+i}"
            side = "More" if full or i != 9 else "Less"
            for stat, line in (("kills", 32.5), ("hs", 13.5)) if i < 4 else (("kills", 32.5),):
                rid = f"11111111-0000-4000-8000-{len(out)+1:012d}"
                out.append(row(rid, "underdog", who, t, o, line, side, .64 if stat == "kills" else .61,
                               match, start, prop=stat, player_id=match+i, units=.5))
            if i == 0:
                out.append(row(f"pp:{match}", "prizepicks", who, t, o, 32.5, "More", .81,
                               match, start, player_id=match+i, units=3.))
    return out


def _load(env, monkeypatch, rows):
    env.rows[:] = rows
    monkeypatch.setattr(server, "BOARD", {x["id"]: x for x in rows})
    fresh()
    api.reset()
    ge.reset()
    status, body = get(env, "board?sport=cs2")
    assert status == 200
    seen = {r["offer"]["offer_id"]: r for r in body["records"]}
    snap = api.snapshot(server)
    legs, _ = api._slip_pool_of(snap, "cs2", api._slip_table(server), srv=server)
    src = {rid: x for (book, rid), x in snap["index"].items() if book == "underdog"}
    return seen, src, {l["row_id"] for l in legs if l["book"] == "underdog"}


@pytest.mark.parametrize("ua", [None, "0", "1"])
def test_caps_are_offer_specific_and_binding(env, monkeypatch, ua):  # noqa: F811
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GRADE_EVERY_WAIT",
                 "SCOUT_DRAFT_TERMS", "SCOUT_ONE_CHANCE", "SCOUT_PICKEM_EV", "SCOUT_ONESIDED_STAKE_RULE",
                 "CS2_CAP_ELIGIBLE_ONLY"):
        monkeypatch.setenv(flag, "1")
    for flag in ("SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(flag, "0")
    if ua is None:
        monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    else:
        monkeypatch.setenv("SCOUT_UNITS_ALL", ua)
    monkeypatch.setattr(api.lc, "state", lambda sport: dict(contained=False, stats=[]))
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: None)
    monkeypatch.setattr(server, "board_payload", _native_board)
    monkeypatch.setattr(server, "awp_role", lambda *a: (False, "known"))
    monkeypatch.setattr(server.roles, "igl_role", lambda *a: (False, "known"))
    monkeypatch.setattr(server.role_display, "cs2_label", lambda *a: None)
    monkeypatch.setattr(server.cs2_roles, "card_role", lambda *a, **kw: None)
    monkeypatch.setattr(server, "BOARD", {x["id"]: x for x in env.rows})
    saved = [dict(x) for x in env.rows]
    assert track(env, pair(env))[0] == 200
    before = get(env, "mine")[1]["receipts"]
    assert before
    seen, src, pool = _load(env, monkeypatch, _slate(saved[0]["start"], False))
    cuts = {k for k, x in src.items() if x.get("cap_n") and not units_all.model_units(x)}
    assert len(cuts) == 6 and len(pool) == 22 and not cuts.intersection(pool)
    for match in (100, 200):
        team = [seen[k]["scout"] for k, x in src.items() if x["team"] == f"A{match}"]
        assert sum(s["units"] for s in team) == server.SAME_RESULT_CAP
        assert seen[f"pp:{match}"]["scout"]["units"] == 3.
        assert any(s["p_side"] == .81 and s["units"] == .5 for s in team)
    for k, x in src.items():
        sc = seen[k]["scout"]
        assert sc["units"] == units_all.model_units(x)
        if k in cuts:
            assert sc["no_stake"] == "model_zero" and sc["stake_reason"] == x["stake_reason"]
    if ua != "1":  # Legacy presentation intentionally disables the newer full-match exposure policy.
        seen, src, pool = _load(env, monkeypatch, _slate(saved[0]["start"], True))
        assert not pool and len(src) == 28
        for k, x in src.items():
            assert x["exposure_hold"] and x["units_full"] == .5
            for r in (seen[k], ge.member_row("cs2", api.record_of(x))):
                s = r["scout"]
                assert s["units"] == 0 and s["stake_reason"] == x["exposure_hold"]
                assert s["no_stake"] == "model_zero" and s["p_side"] and s["grade"]
        # A priced EV fixture and an improved or adjusted payout cannot reopen the hold.
        prices = [dict(key="cs2|underdog|" + k, line=x["line"], side="over", ev=.1, p_market=.65, basis="market",
                       sources=[dict(kind="sportsbook", age_s=30)]) for k, x in src.items()]
        data = dict(as_of=time.time(), app="underdog", entry="standard", n=2, rows=prices)
        monkeypatch.setattr(ev, "shared", lambda *a: (200, json.dumps(data).encode()))
        for result in (gen(env, user="second", slips=1),
                       get(env, "ev-slips?app=underdog&entry=standard&n=2&slips=1&sports=cs2", user="second")):
            assert result[0] == 200 and not result[1]["slips"]
        with monkeypatch.context() as m:
            m.setenv("SCOUT_PRICE_GUARD", "1")
            for amount in (.8, 1., 1.2):
                rec = api.record_of(dict(next(iter(src.values())), higher=amount))
                assert ge.member_row("cs2", rec)["scout"]["units"] == 0
    for flags in (dict(hltv_retry=True), dict(available=False)):
        seen, src, pool = _load(env, monkeypatch, [dict(x, **flags) for x in saved])
        assert src and not pool and not any(seen[k]["scout"].get("units") for k in src)
    # A verified, unmodified 1.0x single direction is still supported.
    one = []
    for x in saved:
        if x["book"] == "underdog":
            one.append(dict(x, lower=None, under_available=False) if x["side"] == "More"
                       else dict(x, higher=None, over_available=False))
    assert _load(env, monkeypatch, one)[2]
    assert gen(env, user="third", slips=1)[1]["slips"]
    assert get(env, "mine")[1]["receipts"] == before
    ge.reset()

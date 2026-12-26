"""A held native forecast cannot be revived by a board read or another book."""
from datetime import datetime, timezone

import pytest

import gen_sports
import grade_every
import slip_quality as sq
from tests.test_chance_withhold_1204 import ROLE
from tests.test_gen_sports_1223 import every, ns  # noqa: F401
from tests.test_gen_board_letters_1224 import (  # noqa: F401
    env, make, nba, picks, put, recheck, rows, seen, wire,
)


def test_reopen_requires_the_exact_private_revision_and_never_mutates_the_board(monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    marker = dict(ap="model", ga=grade_every.MARK, read_rev="reading", source_hold="chance_withheld")
    r = dict(sport="nba", scout=marker, offer=dict(revision="offer"))
    x = dict(gen_hold="gate", gen_wh="cw-1204b", read_rev="reading", rev="offer")
    assert "source_hold" not in gen_sports.checked_layer(r, x)["scout"]
    for stale in (None, {}, dict(x, read_rev="old"), dict(x, rev="replaced"), dict(x, gen_hold="unsupported"),
                  dict(x, gen_wh="cw-1204")):
        assert gen_sports.checked_layer(r, stale) is r
    assert "source_hold" not in gen_sports.checked_layer(r, personal=True)["scout"]
    assert r["scout"]["source_hold"] == "chance_withheld"
    assert gen_sports.checked_layer(dict(r, sport="tennis"), x)["scout"] == marker
    role = dict(r, scout=dict(marker, reliability="review"))
    assert gen_sports.checked_layer(role, x) is role


def withheld(cross):
    data = rows(own=6 if cross else 0, p=.79)
    for market in data[0]:
        for quote in market["q"]:
            if not cross or quote["p"] == "underdog":
                quote["x"] = dict(ROLE, wh=1)
                data[2][quote["f"]].update(po=.09, pu=.91, mu=3.2)
    return data


@pytest.mark.parametrize("board", ["0", "1"])
@pytest.mark.parametrize("cross", [False, True], ids=["all-held", "other-book-live"])
def test_no_held_generated_legs_even_on_first_request(nba, monkeypatch, board, cross):
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", board)
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    put(nba, withheld(cross))
    # The very first read is the actual HTTP generator, before a member visits the board.
    status, doc = make(nba)
    assert status == 200 and not picks(doc)
    shown = [seen(nba, who=f"Player {i}") for i in (10, 11)]
    assert all(r["scout"]["grade"] in ("A", "B") and r["scout"]["units"] == 0 for r in shown)
    assert all(r["scout"]["source_hold"] and r["scout"]["no_stake"] == "model_zero" for r in shown)
    denied = recheck(nba, [wire(r) for r in shown])
    assert len(denied) == 2 and not any(r["ok"] for r in denied.values())
    assert not picks(make(nba)[1])
    if cross:
        status, doc = make(nba, platform="prizepicks", type="power")
        assert status == 200 and picks(doc)
        checks = recheck(nba, [wire(seen(nba, leg)) for leg in doc["slips"][0]["legs"]])
        assert all(r["ok"] for r in checks.values())


@pytest.mark.parametrize("own", [0, 6])
def test_normal_board_and_native_letters_still_generate_and_recheck(nba, monkeypatch, own):
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    put(nba, rows(own=own, p=.79))
    status, doc = make(nba)
    assert status == 200 and len(picks(doc)) == 4
    checks = recheck(nba, [wire(seen(nba, leg)) for leg in doc["slips"][0]["legs"]])
    assert len(checks) == 2 and all(r["ok"] for r in checks.values())


@pytest.mark.parametrize("flag", [
    {"chance_withheld": True}, {"reliability": "expansion-reliability-1"},
    {"source_hold": "chance_withheld"}, {"offer_fact": {"actionable": False}},
    {"offer_fact": {"chance_withheld": True}},
])
def test_overlay_and_relaxed_reserve_cannot_drop_a_native_hold(monkeypatch, flag):
    now = datetime.now(timezone.utc)
    raw = dict(sport="nba", offer=dict(platform="underdog", over={"offered": True}, under={"offered": True}),
               state=dict(kind="ok"), scout=dict(flag, grade="A", units=1, side="over"), slip_ok=True)
    approved = dict(raw, scout=dict(grade="A", units=1, side="over"))
    monkeypatch.setattr(grade_every, "mark", lambda _: 1)
    monkeypatch.setattr(grade_every, "member_row", lambda *_: pytest.fail("native denial must run first"))
    assert gen_sports.row_of("nba", {"rec": raw}) is raw
    assert gen_sports.board_row("nba", None, raw)[0] is None
    assert not gen_sports.letter_ok(raw)
    replaced, = gen_sports.with_board("nba", [approved], [(None, raw)], {}, now)
    for row in (raw, replaced):
        for relaxed in (True, False):
            assert sq.exclusion(row, now, relaxed=relaxed) in ("held", "side")
        spare = []
        assert not sq.pool([row], now=now, reserve=spare)[0] and not spare


@pytest.mark.parametrize("code", [
    "role_low", "role_high", "ratio_low", "ratio_high", "small_low", "unsupported", "certain",
    "books_disagree", "starter_change", "av_out",
])
def test_source_hold_stops_generated_community_only(code, monkeypatch):
    import community_slips
    rec = dict(sport="nba", scout=dict(hold={"code": code}), state=dict(kind="ok"),
               offer=dict(platform="underdog", over={"offered": True}, under={"offered": True}),
               event=dict(start_utc="2099-01-01T00:00:00Z"))
    assert sq.source_exclusion(rec) == "held"
    assert sq.source_exclusion({"scout": {}}, {"gen_hold": code}) == "held"
    shown = dict(rec, scout=dict(side="over", grade="A", units=1, p_side=.8, ga="ga-1", ap="model"))
    monkeypatch.setattr(community_slips, "_layer", lambda _: shown)
    now = datetime.now(timezone.utc).timestamp()
    # _draft and _leg_now stay on the member's path. Only _ours reopens saved Auto-build results.
    assert community_slips._why_not(rec, "over", now) is None
    assert community_slips._why_not(rec, "over", now, generated=True)[0] == "view_only"
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    assert sq.source_exclusion(rec) is None
    assert community_slips._why_not(rec, "over", now, generated=True) is None


@pytest.mark.parametrize("line,projection,held", [
    (1, .4999, True), (1, .5, False), (1, 2., False), (1, 2.001, True), (.5, .01, False),
    (251.5, 110.45, True), (7.5, 27.14, True), (10, None, False),
])
def test_exact_role_boundaries_only_for_a_board_estimate(line, projection, held, monkeypatch):
    raw = dict(sport="nfl", scout=dict(hold=dict(code="gate")), state=dict(kind="ok"),
               offer=dict(platform="underdog", line=line, over={"offered": True}, under={"offered": True}))
    member = dict(raw, scout=dict(side="under", p_side=.68, units=1., grade="B", ga="ga-1", ap="form", projection=projection))
    monkeypatch.setattr(grade_every, "mark", lambda _: 1)
    monkeypatch.setattr(grade_every, "member_row", lambda *_: member)
    monkeypatch.setattr(gen_sports, "readable", lambda *_: True)
    assert (gen_sports.board_row("nfl", None, raw)[0] is None) == held
    assert (sq.source_exclusion(member) == "degenerate") == held
    for only in ({"ga": None}, {"ap": None}):
        assert sq.source_exclusion(dict(member, scout=dict(member["scout"], **only))) is None
    for code in ("gate", "sel-1", "sel_1"):
        assert not sq.source_exclusion(raw, {"gen_hold": code})
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    assert gen_sports.board_row("nfl", None, raw)[0]


@pytest.mark.parametrize("hold", ["0", "1"])
def test_new_list_without_native_forecast_never_funds_a_build(nba, monkeypatch, hold):
    from tests.test_gen_board_letters_1224 import newest
    monkeypatch.delenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", raising=False)
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", hold)
    put(nba, rows(4, p=.52))
    shown = newest(nba, line=2.5)
    assert len(shown) == 4
    for r in shown:
        s = r["scout"]
        assert s["projection"] > 5 and s["units"] == s["units_model"] == 0
        assert s["no_stake"] == "unmatched_forecast" and r["slip_ok"] is False
    st, doc = make(nba, platform="prizepicks", type="power")
    assert st == 200 and not picks(doc)


def test_new_list_ratio_stops_power_build_and_recheck_without_changing_board(nba, monkeypatch):
    # Exercise ratio protection independently when the inventory veto is rolled back.
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
    from tests.test_gen_board_letters_1224 import newest
    put(nba, rows(4, p=.52))
    shown = newest(nba, line=2.5)
    assert len(shown) == 4 and all(r["scout"]["units"] > 0 and r["scout"]["projection"] > 5 for r in shown)
    q = dict(platform="prizepicks", type="power")
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    st, doc = make(nba, **q)
    assert st == 200 and picks(doc)
    legs = [wire(seen(nba, l)) for l in doc["slips"][0]["legs"]]
    assert all(r["ok"] for r in recheck(nba, legs).values())
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    st, doc = make(nba, **q)
    assert st == 200 and not picks(doc)
    assert not any(r["ok"] for r in recheck(nba, legs).values())
    st, result = make(nba, mode="around", around=f"nba|prizepicks|{legs[0]['row_id']}", **q)
    assert st == 200 and not picks(result)
    assert all(seen(nba, leg)["scout"]["units"] == leg["shown_units"] for leg in legs)


def test_rollback_restores_the_unchanged_native_and_board_policy(nba, monkeypatch):
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    put(nba, withheld(True))
    status, doc = make(nba)
    assert status == 200 and len(picks(doc)) == 4
    legs = [wire(seen(nba, l)) for l in doc["slips"][0]["legs"]]
    assert all(r["ok"] for r in recheck(nba, legs).values())
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    assert not picks(make(nba)[1])
    assert not any(r["ok"] for r in recheck(nba, legs).values())


@pytest.mark.parametrize("code,wh,allowed", [
    ("gate", "cw-1204b", True), ("gate", "cw-1204", False),
    ("gate", 1, False), ("unsupported", "cw-1204b", False), ("role_low", "cw-1204b", False),
])
def test_only_confirmed_closed_letters_reopen(nba, monkeypatch, code, wh, allowed):
    import community_slips as cs
    import distinct_api
    import server

    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    data = rows(own=6, p=.79)
    for market in data[0]:
        market["q"][0]["x"] = dict(b=code, wh=wh, v="vg-1", t="Hold")
    put(nba, data)
    st, doc = make(nba)
    assert st == 200 and bool(picks(doc)) == allowed
    legs = [wire(seen(nba, who=f"Player {i}")) for i in (10, 11)]
    assert all(v["ok"] == allowed for v in recheck(nba, legs).values())
    board = distinct_api.board(server, "nba")[0]
    for leg in legs:
        raw = board.by_offer["underdog", leg["row_id"]]
        assert raw["scout"]["chance_withheld"] is True
        now = datetime.now(timezone.utc).timestamp()
        assert cs._why_not(raw, leg["side"], now) is None
        assert (cs._why_not(raw, leg["side"], now, generated=True) is None) == allowed


@pytest.mark.parametrize("cross", [False, True])
def test_member_can_still_recheck_share_and_reopen_held_layer_pick(nba, monkeypatch, cross):
    import community_slips as cs
    from tests.test_community_slips_1223 import share, feed
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_COMMUNITY_SLIPS", "1")
    cs.reset()
    put(nba, withheld(cross))
    status, doc = make(nba)
    assert status == 200 and not picks(doc)
    legs = [wire(seen(nba, who=f"Player {n}")) for n in (10, 11)]
    manual = recheck(nba, legs, automated=False)
    assert len(manual) == 2 and all(it["ok"] for it in manual.values())
    shared = share(nba, ls=[dict(sport="nba", app="underdog", id=v["row_id"], side=v["side"]) for v in legs])
    assert any(c["id"] == shared and c["open"] == 2 for c in feed(nba, user="u2")["slips"])
    assert not any(a["ok"] for a in recheck(nba, legs, automated=True).values())


def test_newer_sport_ratio_stops_generation_and_automated_recheck(ns, every, monkeypatch):
    from tests import test_gen_sports_1223 as newer
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    newer.up(ns, monkeypatch, "cfb")
    st, doc = newer.make(ns, "cfb")
    assert st == 200 and picks(doc)
    legs = [newer.wire(ns, l) for l in doc["slips"][0]["legs"]]
    assert all(v["ok"] for v in newer.recheck(ns, legs)["legs"].values())
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    assert not picks(newer.make(ns, "cfb")[1])
    assert not any(v["ok"] for v in newer.recheck(ns, legs)["legs"].values())

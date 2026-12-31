"""cs2-personal-1231: a CS2 kills pick shown at 0U can go on a member's own slip, and only a clean one. Made-up players only."""
import json
import re
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

import cs2_personal
import grade_every
import self_audit
import server
import workspace_api as api
from tests.test_build_modes_api import gen
from tests.test_workspace_api import check, env, fresh, get, post, track  # noqa: F401
from tests.workspace_fixture import iso, leg_of, row

_native = server.board_payload
_cap = server._cap_same_result
FLAGS = ("SCOUT_GRADE_EVERY", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GRADE_EVERY_WAIT", "SCOUT_DRAFT_TERMS", "SCOUT_ONE_CHANCE",
         "SCOUT_EVERY_TRACK", "CS2_CAP_ELIGIBLE_ONLY", "CS2_SEL1", "SCOUT_SLIP_HEADER_V2")
SWITCH = "SCOUT_CS2_PERSONAL_0U_1231"
MIXED, SECOND, SAME = 100, 200, 300                             # the third match: all ten players lean Over


def slate(start):
    out = []
    for match in (MIXED, SECOND, SAME):
        for i in range(10):
            t, o = (f"Team{match}a", f"Team{match}b") if i < 5 else (f"Team{match}b", f"Team{match}a")
            side = "More" if match == SAME or i not in (1, 6) else "Less"
            for stat, line in (("kills", 32.5), ("hs", 13.5)):
                out.append(row(f"11111111-0000-4000-8000-{len(out) + 1:012d}", "underdog", f"Made{match + i}", t, o, line, side, .58, match, start,
                               prop=stat, player_id=match + i, units=.5, dstat=["ok", ""]))
    return out


def setup_board(env, monkeypatch):  # noqa: F811
    for f in FLAGS:
        monkeypatch.setenv(f, "1")
    for f in ("SCOUT_UNITS_ALL", SWITCH, "SCOUT_SELECTION_PRICE", "SCOUT_PRICE_GUARD"):
        monkeypatch.delenv(f, raising=False)
    monkeypatch.setattr(server, "board_payload", _native)
    monkeypatch.setattr(server, "awp_role", lambda nick, g, *a: (False, g.get("role_src") or "known"))
    monkeypatch.setattr(server.roles, "igl_role", lambda *a: (False, "known"))
    monkeypatch.setattr(server.role_display, "cs2_label", lambda *a: None)
    monkeypatch.setattr(server.cs2_roles, "card_role", lambda *a, **k: None)
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: env.holds if sport == "cs2" else {})
    monkeypatch.setattr(api, "_log_generated", lambda *a, **k: None)
    env.holds = {}
    env.rows[:] = slate(iso(datetime.now(timezone.utc) + timedelta(hours=3)))
    env.seed(env.rows)
    monkeypatch.setattr(server, "BOARD", {x["id"]: x for x in env.rows})
    api.reset()
    grade_every.reset()
    env.of = lambda match, i=0, stat="kills": next(x for x in env.rows if x["nick"] == f"Made{match + i}" and x["prop"] == stat)
    env.board = lambda: _records(env)


def _records(env):  # noqa: F811
    fresh()
    st, doc = get(env, "board?sport=cs2")
    assert st == 200
    return {r["offer"]["offer_id"]: r for r in doc["records"]}


@pytest.fixture
def cs2(env, monkeypatch):  # noqa: F811
    setup_board(env, monkeypatch)
    return env


def legs(fx, *rows):
    seen = fx.board()
    return [leg_of(seen[x["id"]]) for x in rows]


def problems(doc, leg):
    return [p["code"] for p in doc["legs"][leg["id"]]["problems"]]


def test_a_clean_pick_goes_on_an_own_slip_at_0u(cs2):
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    r = cs2.board()[a["row_id"]]
    assert r["personal_0u"] is True and r["slip_ok"] is False and r["research_only"] is True
    assert r["scout"]["units"] == 0 and r["scout"]["no_stake"] == "model_zero" and r["scout"]["grade"] == "B"
    st, card = get(cs2, "line?book=underdog&id=" + a["row_id"])
    assert st == 200 and card["record"]["personal_0u"] is True and card["record"]["slip_ok"] is False
    st, doc = check(cs2, [a, b])
    assert st == 200
    for leg in (a, b):
        got = doc["legs"][leg["id"]]
        assert got["ok"], got
        assert got["current"]["shown"]["units"] == 0 and got["current"]["shown"]["grade"] == "B" and got["current"]["shown"]["p"] == .58
    e = doc["entries"]["underdog"]
    assert e["ok"] and e["trackable"] and e["ev"] == {"available": False, "reason": cs2_personal.NO_EV}
    assert "open" not in e and "slip_header" not in e
    assert cs2_personal.ONLY_HELD not in json.dumps(card)
    assert e["personal"] is True and not any(k.startswith("_") for v in doc["legs"].values() for k in v)
    assert track(cs2, [a, b])[0] == 200
    mine = get(cs2, "mine")[1]["receipts"]
    assert len(mine) == 2
    for x in mine:
        p = x.get("payload") or x
        assert p["units"] == 0 and p.get("units_model", 0) == 0 and p["forecast_units"] == 0 and p["grade"] == "B" and p["displayed_p"] == .58
        assert cs2_personal.ONLY_HELD not in json.dumps(x)


def test_a_staked_pick_beside_it_keeps_its_stake_and_the_entry_has_no_value(cs2):
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND, 1, "hs"))
    doc = check(cs2, [a, b])[1]
    assert doc["entries"]["underdog"]["trackable"] and doc["entries"]["underdog"]["ev"]["available"] is False
    assert "open" not in doc["entries"]["underdog"]
    assert "shown" not in doc["legs"][b["id"]]["current"]                 # an ordinary row is answered as before
    assert track(cs2, [a, b])[0] == 200


def test_the_other_side_has_no_grade_and_no_stake(cs2):
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    a = dict(a, side="under", shown_p=None)
    doc = check(cs2, [a, b])[1]
    assert doc["legs"][a["id"]]["ok"] and "shown" not in doc["legs"][a["id"]]["current"]


HOLDS = {
    "role_benched": (dict(role_benched=True), "personal_benched"),
    "roster": (dict(dstat=["verify", "roster not confirmed"]), "personal_unconfirmed"),
    "stand_in": (dict(dstat=["verify", "stand-in"]), "personal_unconfirmed"),
    "small_sample": (dict(dstat=["limited", "small recent sample"]), "personal_unconfirmed"),
    "no_status": (dict(dstat=None), "personal_unconfirmed"),
    "own_reason": (dict(stake_reason="A made-up reason to hold it."), "personal_other_hold"),
    "no_match_id": (dict(match_id=None, match_slug=None, settle_slug=None), "personal_exposure_unknown"),
}


@pytest.mark.parametrize("name", HOLDS)
def test_each_hold_reason_refuses(cs2, monkeypatch, name):
    change, code = HOLDS[name]
    x = cs2.of(MIXED)
    monkeypatch.setattr(server, "_row_match_id", lambda r: r.get("match_id"))
    x.update(change)
    a, b = legs(cs2, x, cs2.of(SECOND))
    r = cs2.board()[x["id"]]
    assert "personal_0u" not in r and r["slip_ok"] is False
    assert "personal_0u" not in get(cs2, "line?book=underdog&id=" + x["id"])[1]["record"]
    doc = check(cs2, [a, b])[1]
    assert code in problems(doc, a) and doc["legs"][b["id"]]["ok"]
    assert track(cs2, [a, b])[0] == 409 and not get(cs2, "mine")[1]["receipts"]


def test_a_missing_or_other_field_is_a_reason(cs2):
    """The proof itself, one field at a time: rows the board would not even list, and fields that are absent."""
    import time
    fresh()
    good = dict(api.snapshot(server)["index"][("underdog", cs2.of(MIXED)["id"])])
    ask = lambda x: cs2_personal.why(server, x, {}, time.time())
    assert ask(good) is None
    for change, code in ((dict(alt=True), "line_type"), (dict(odds_type="goblin"), "line_type"), (dict(odds_type="demon"), "line_type"),
                         (dict(graded_line=31.5), "moved"), (dict(graded_line=None), "moved"), (dict(side=None), "no_side"),
                         (dict(state="SCOUT"), "no_side"), (dict(state=None), "no_side"), (dict(p=None), "no_side"), (dict(cap_n=2), "other_hold"),
                         (dict(exposure_hold=None), "other_hold"), (dict(units_full=0), "not_approved"), (dict(units_full=None), "not_approved"),
                         (dict(available=False), "unavailable"), (dict(side_unavailable=True), "unavailable"), (dict(hltv_retry=True), "unavailable"),
                         (dict(shadow=True), "unavailable"), (dict(chance_withheld=True), "unavailable"), (dict(player_id=None, nick=None), "exposure_unknown"),
                         (dict(id="not-on-the-board"), "benched"), (dict(prop="hs"), "letter_held")):
        assert ask(dict(good, **change)) == code, change


def test_all_ten_players_on_one_side_stays_locked(cs2):
    kills, hs, b = legs(cs2, cs2.of(SAME), cs2.of(SAME, 1, "hs"), cs2.of(MIXED))
    seen = cs2.board()
    assert seen[kills["row_id"]]["scout"]["stake_reason"] == cs2_personal.ONLY_HELD     # the board text does not name it: read again
    assert not any("personal_0u" in seen[x["id"]] for x in cs2.rows if x["nick"].startswith("Made30"))
    doc = check(cs2, [kills, b])[1]
    assert problems(doc, kills) == ["personal_exposure"]
    text = doc["legs"][kills["id"]]["problems"][0]["text"]
    assert text == "All 10 players in this match lean Over on kills for Maps 1-2, so this pick cannot go on a slip."
    assert track(cs2, [kills, b])[0] == 409
    assert check(cs2, [hs, b])[1]["legs"][hs["id"]]["ok"] is False and track(cs2, [hs, b])[0] == 409


def leave_out(fx, name, match=SAME, i=4):
    """One other player of the match is not in the ten-player count any more. He has no headshot line, so only his kills line tells of him."""
    hs, x = fx.of(match, i, "hs"), fx.of(match, i)
    fx.rows.remove(hs)
    server.BOARD.pop(hs["id"])
    pb = {"player": {"nick": x["nick"], "id": x["player_id"]}, "playing_for": x["team"], "benched": [x["nick"]]}
    if name == "moved_line":
        x["line"] = 33.5                                              # the app moved it; the grade is still for 32.5
    elif name == "hltv_retry":
        x["hltv_retry"] = "2026-12-31T00:00:00+00:00"
    elif name == "dropped_side":
        x.update({"graded_sides": {"over": True, "under": True}, f"{'over' if x['side'] == 'More' else 'under'}_available": False})
    elif name == "benched":
        server.BOARD[x["id"]] = server.avail_hold_row(x, pb)          # no side, no match and no start on it
    elif name == "benched_with_a_side":
        x["role_benched"] = True
    elif name == "missing_team":
        x.update(team=None, team_name=None)
    elif name == "being_graded":
        server.BOARD[x["id"]] = server.outage_placeholder(None, x)
    elif name == "not_graded_yet":
        server.BOARD.pop(x["id"])
    elif name == "only_the_live_grade":
        fx.rows.remove(x)                                             # the app's list has him no more, the newest grade still does
    else:
        raise AssertionError(name)


LEFT_OUT = ["moved_line", "hltv_retry", "dropped_side", "benched", "missing_team", "being_graded", "not_graded_yet", "only_the_live_grade"]


@pytest.mark.parametrize("name", LEFT_OUT)
def test_nine_of_ten_on_one_side_with_one_left_out_stays_locked(cs2, name):
    """Review of c64e1054e: the lock of an all-10 match went away as soon as one of the other nine rows was not counted."""
    a, b = legs(cs2, cs2.of(SAME), cs2.of(MIXED))
    assert problems(check(cs2, [a, b])[1], a) == ["personal_exposure"]
    leave_out(cs2, name)
    seen = cs2.board()
    assert not any("personal_0u" in seen[cs2.of(SAME, i)["id"]] for i in (0, 1, 2, 3, 5, 6, 7, 8, 9))
    assert "personal_0u" not in get(cs2, "line?book=underdog&id=" + a["row_id"])[1]["record"]
    doc = check(cs2, [a, b])[1]
    assert problems(doc, a) == ["personal_exposure_unknown"] and doc["legs"][b["id"]]["ok"]
    assert doc["legs"][a["id"]]["problems"][0]["text"] == cs2_personal.NOT_NOW
    assert track(cs2, [a, b])[0] == 409 and not get(cs2, "mine")[1]["receipts"]


@pytest.mark.parametrize("name", LEFT_OUT + ["benched_with_a_side"])
def test_the_only_two_the_other_way_left_out_is_no_mixed_match(cs2, name):
    """The eight that are counted all lean Over: the two Unders do not count while Grader cannot stand by them. One of them is enough."""
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    leave_out(cs2, name, MIXED, 1)
    assert cs2.board()[a["row_id"]].get("personal_0u") is True and check(cs2, [a, b])[1]["legs"][a["id"]]["ok"]
    leave_out(cs2, name, MIXED, 6)
    assert "personal_0u" not in cs2.board()[a["row_id"]]
    assert problems(check(cs2, [a, b])[1], a) == ["personal_exposure_unknown"] and track(cs2, [a, b])[0] == 409


def test_a_match_that_lists_only_eight_players_is_not_locked_for_it(cs2):
    for i in (4, 9):
        for stat in ("kills", "hs"):
            x = cs2.of(SAME, i, stat)
            cs2.rows.remove(x)
            server.BOARD.pop(x["id"])
    a, b = legs(cs2, cs2.of(SAME), cs2.of(MIXED))
    assert cs2.board()[a["row_id"]]["personal_0u"] is True
    assert track(cs2, [a, b])[0] == 200


def test_a_regrade_of_another_player_counts_before_the_board_copy_shows_it(cs2):
    """The 5 s board copy still has the two Unders; the newest grades of both are gone."""
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    for i in (1, 6):
        x = cs2.of(MIXED, i)
        server.BOARD[x["id"]] = dict(x, side="More", graded_at="2026-12-31T00:00:00+00:00")
    assert problems(check(cs2, [a, b])[1], a) == ["personal_exposure_unknown"]


def test_the_sentence_names_the_side_the_ten_lean_to(cs2):
    """A Map 1 pick on the other side of an all-Over match: the ten lean Over, whatever this pick is."""
    base = cs2.of(SAME)
    x = row("11111111-0000-4000-8000-000000000999", "underdog", base["nick"], base["team"], base["opponent"], 15.5, "Less", .58, SAME, base["start"],
            scope="1", player_id=base["player_id"], units=.5, dstat=["ok", ""])
    cs2.rows.append(x)
    server.BOARD[x["id"]] = x
    cs2.seed([x])
    a, b = legs(cs2, x, cs2.of(MIXED))
    p = check(cs2, [a, b])[1]["legs"][a["id"]]["problems"]
    assert [q["code"] for q in p] == ["personal_exposure"]
    assert p[0]["text"] == "All 10 players in this match lean Over on kills for Maps 1-2, so this pick cannot go on a slip."


def test_the_count_is_the_boards_own_count(cs2):
    """_counted repeats the row test of common_exposure (a frozen model file): any change of one row changes both answers together."""
    from cs2_match_context import common_exposure
    fresh()
    snap = api.snapshot(server)
    ten = [dict(snap["index"][("underdog", cs2.of(SAME, i)["id"])]) for i in range(10)]
    key = f"hltv:{SAME}" if ten[0]["match_id"] else f"slug-{SAME}"
    assert cs2_personal.exposed(server, ten) == {key: "More"} and list(common_exposure(ten, server.SIDE_NOT_OFFERED).values()) == ["More"]
    for change in (dict(prop="hs"), dict(scope="1"), dict(scope=None), dict(unavailable=server.SIDE_GONE), dict(unavailable=server.SIDE_NOT_OFFERED),
                   dict(available=False), dict(hltv_retry="x"), dict(shadow=True), dict(state="SCOUT"), dict(state="UNAVAILABLE"), dict(side=None),
                   dict(odds_type="goblin"), dict(odds_type="demon"), dict(line_type="demon"), dict(line_type="standard"),
                   dict(player_id=None, nick=None), dict(player_id=None), dict(team=None, team_name=None), dict(team=None), dict(state="ANY")):
        live = types.SimpleNamespace(SIDE_NOT_OFFERED=server.SIDE_NOT_OFFERED, BOARD={}, underdog=server.underdog)
        rows = [dict(ten[0], **change)] + ten[1:]
        whole = bool(common_exposure(rows, server.SIDE_NOT_OFFERED))
        assert cs2_personal._counted(live, rows[0]) is whole, change
        assert cs2_personal.exposed(live, rows) == {key: "More" if whole else cs2_personal.UNKNOWN}, change


def test_an_unread_list_or_a_wrong_team_never_clears_a_one_way_match(cs2, monkeypatch):
    fresh()
    snap = api.snapshot(server)
    rows = [dict(x) for (_, _), x in snap["index"].items()]
    of = lambda match: next(cs2_personal._event(x) for x in rows if x["nick"] == f"Made{match}")
    eight = [x for x in rows if x["nick"] not in (f"Made{SAME + 4}", f"Made{SAME + 9}")]
    monkeypatch.setattr(server.underdog, "board", lambda *a, **k: (_ for _ in ()).throw(OSError("made up")))
    assert cs2_personal.exposed(server, eight) == {of(SAME): cs2_personal.UNKNOWN}      # the mixed matches need no list
    six = [dict(x, team_name=f"Team{SAME}a") if x["nick"] == f"Made{SAME + 9}" else x for x in rows]
    assert cs2_personal.exposed(server, six) == {of(SAME): cs2_personal.UNKNOWN}        # ten lean Over, but not 5 against 5


def test_a_match_with_map_1_lines_only_has_no_ten_player_count(cs2):
    """Nothing leans on Maps 1-2 there. With a Maps 1-2 line that is not counted, the answer is unknown."""
    fresh()
    x = dict(api.snapshot(server)["index"][("underdog", cs2.of(MIXED)["id"])], id="m1", scope="1", match_id="hltv:999", match_slug="slug-999",
             settle_slug="slug-999", team="Other a", team_name="Other a", opponent="Other b", opp_name="Other b")
    assert cs2_personal.exposed(server, [x]) == {}
    assert cs2_personal.exposed(server, [x, dict(x, id="m2", scope="12", hltv_retry="x")]) == {"hltv:999": cs2_personal.UNKNOWN}


def test_no_second_copy_of_the_server_is_loaded(cs2, monkeypatch):
    """Production runs server.py as __main__: `import server` there loads the whole file again. Here the running one has another name too."""
    a, b = legs(cs2, cs2.of(SAME), cs2.of(MIXED))
    monkeypatch.setitem(sys.modules, "running_app", server)
    monkeypatch.setattr(server, "__name__", "running_app")
    monkeypatch.delitem(sys.modules, "server")
    try:
        fresh()
        assert get(cs2, "board?sport=cs2")[0] == 200
        assert get(cs2, "line?book=underdog&id=" + b["row_id"])[1]["record"]["personal_0u"] is True
        assert problems(check(cs2, [a, b])[1], a) == ["personal_exposure"]
        again = "server" in sys.modules
    finally:
        sys.modules["server"] = server
    assert not again


@pytest.mark.parametrize("name", ["exposure", "roster", "benched", "audit", "sport_held", "approval", "off_side", "line", "gone", "started", "source"])
def test_a_hold_that_comes_after_the_card_was_opened_refuses_the_save(cs2, monkeypatch, name):
    x = cs2.of(MIXED)
    a, b = legs(cs2, x, cs2.of(SECOND))
    assert check(cs2, [a, b])[1]["legs"][a["id"]]["ok"]
    if name == "exposure":
        for i in (1, 6):
            cs2.of(MIXED, i)["side"] = "More"
    elif name == "roster":
        x["dstat"] = ["verify", "roster not confirmed"]
    elif name == "benched":
        server.BOARD[x["id"]] = dict(x, side=None, state="HELD", graded_at="2026-12-31T00:00:00+00:00")
    elif name == "audit":
        cs2.holds = {("underdog", x["id"]): {"reason": "made up"}}
    elif name == "sport_held":
        monkeypatch.setattr(api.lc, "sel_opened", lambda *a, **k: False)
    elif name == "approval":
        x["shadow"] = True
        monkeypatch.setattr(server, "_cap_same_result", lambda rows: ([r.update(shadow=True) for r in rows if r["id"] == x["id"]], _cap(rows)))
    elif name == "off_side":
        x.update(under_available=False, lower=None)
    elif name == "line":
        x["line"] = x["graded_line"] = 33.5
    elif name == "gone":
        cs2.rows.remove(x)
    elif name == "started":
        x["start"] = x["match_start"] = iso(datetime.now(timezone.utc) - timedelta(minutes=1))
    else:
        x["hltv_retry"] = True
    fresh()
    st, doc = track(cs2, [a, b])
    assert st == 409 and doc["legs"][a["id"]]["ok"] is False and not get(cs2, "mine")[1]["receipts"]


def test_a_regrade_inside_the_kept_board_copy_is_asked_again(cs2):
    x = cs2.of(MIXED)
    a, b = legs(cs2, x, cs2.of(SECOND))
    server.BOARD[x["id"]] = dict(x, side=None, state="HELD", graded_at="2026-12-31T00:00:00+00:00")       # the 5 s board copy still has it
    doc = check(cs2, [a, b])[1]
    p = [p for p in doc["legs"][a["id"]]["problems"] if p["code"] == "personal_updating"]
    assert p and p[0]["retry"] is True


def keep_the_board_copy(fx, monkeypatch, *rows):
    """The slip's legs, and the board copy they came from kept for the whole test. The app's own list is read live."""
    picked = legs(fx, *rows)
    snap = api.snapshot(server)
    monkeypatch.setattr(api, "snapshot", lambda srv: dict(snap, at=datetime.now(timezone.utc).timestamp()))
    return picked, snap["index"]


ENTRY = {"underdog": "standard", "prizepicks": "power"}


def refused(fx, a, b, code, retry=False, book="underdog"):
    doc = check(fx, [a, b])[1]
    got = doc["legs"][a["id"]]
    assert got["ok"] is False and problems(doc, a) == [code] and bool(got["problems"][0].get("retry")) is retry, got
    assert doc["legs"][b["id"]]["ok"] and doc["entries"][book]["trackable"] is False
    st, doc = track(fx, [a, b], key=book, entry_type=ENTRY[book])
    assert st == 409 and problems(doc, a) == [code] and not get(fx, "mine")[1]["receipts"]


@pytest.mark.parametrize("i, gone", [(0, dict(under_available=False, lower=None)), (1, dict(over_available=False, higher=None))])
def test_the_other_side_gone_from_the_app_under_a_kept_board_copy_refuses(cs2, monkeypatch, i, gone):
    x = cs2.of(MIXED, i)
    (a, b), index = keep_the_board_copy(cs2, monkeypatch, x, cs2.of(SECOND))
    assert a["side"] == ("over", "under")[i] and check(cs2, [a, b])[1]["legs"][a["id"]]["ok"]
    x.update(gone)
    assert all(api._offered(index["underdog", x["id"]], k) for k in ("over", "under"))      # the copy still says both
    refused(cs2, a, b, "personal_side")


def on_prizepicks(fx, monkeypatch):
    """The same slate on PrizePicks, the app that has promo lines."""
    fx.rows[:] = [row(f"pp:{8000 + i}", "prizepicks", x["nick"], x["team"], x["opponent"], x["line"], x["side"], .58, x["match_id"].split(":")[1],
                      x["start"], prop=x["prop"], player_id=x["player_id"], units=.5, dstat=["ok", ""]) for i, x in enumerate(fx.rows)]
    fx.seed(fx.rows)
    monkeypatch.setattr(server, "BOARD", {x["id"]: x for x in fx.rows})
    api.reset()
    grade_every.reset()


@pytest.mark.parametrize("book, now", [("prizepicks", dict(odds_type="promo")), ("prizepicks", dict(id="pp:9999", odds_type="promo")),
                                       ("prizepicks", dict(id="pp:9999")), ("underdog", dict(id="22222222-0000-4000-8000-000000000001"))],
                         ids=["same_id_promo", "new_id_promo", "new_id_standard", "new_id_underdog"])
def test_another_offer_at_the_line_under_a_kept_board_copy_refuses(cs2, monkeypatch, book, now):
    """The board copy says a standard line under this id. The app's list must say it too: a promo there counts as standard for the ordinary
    check, which matches the player and the line and not the id."""
    if book == "prizepicks":
        on_prizepicks(cs2, monkeypatch)
    x = cs2.of(MIXED)
    key = (book, x["id"])
    (a, b), index = keep_the_board_copy(cs2, monkeypatch, x, cs2.of(SECOND))
    assert check(cs2, [a, b])[1]["legs"][a["id"]]["ok"]
    x.update(now)
    assert index[key]["id"] == key[1] and index[key].get("odds_type") in (None, "standard")
    refused(cs2, a, b, "personal_side", book=book)


def test_a_clean_prizepicks_pick_is_saved_at_0u_with_a_promo_beside_it(cs2, monkeypatch):
    on_prizepicks(cs2, monkeypatch)
    x = cs2.of(MIXED)
    (a, b), _ = keep_the_board_copy(cs2, monkeypatch, x, cs2.of(SECOND))
    cs2.rows.append(dict(x, id="pp:9999", odds_type="promo"))           # its own standard line is still there
    st, doc = track(cs2, [a, b], key="prizepicks", entry_type="power")
    assert st == 200, doc
    mine = [r.get("payload") or r for r in get(cs2, "mine")[1]["receipts"]]
    assert len(mine) == 2 and all(p["units"] == 0 for p in mine)


def test_an_unread_app_list_refuses_and_asks_again(cs2, monkeypatch):
    """The whole list: the ordinary check says so. The answer for the other side alone: the personal check does."""
    (a, b), _ = keep_the_board_copy(cs2, monkeypatch, cs2.of(MIXED), cs2.of(SECOND, 1, "hs"))
    cs2.feed_ok["underdog"] = False
    doc = check(cs2, [a, b])[1]
    assert problems(doc, a) == ["retry"] and doc["legs"][a["id"]]["problems"][0]["retry"] is True
    assert track(cs2, [a, b])[0] == 409 and not get(cs2, "mine")[1]["receipts"]
    cs2.feed_ok["underdog"] = True
    read = server.comparison.line_check

    def broken(*args, **kw):
        if kw.get("side") == "Less" and kw.get("line", args[4] if len(args) > 4 else None) == a["line"]:
            raise OSError("made up")
        return read(*args, **kw)
    monkeypatch.setattr(server.comparison, "line_check", broken)
    refused(cs2, a, b, "personal_updating", retry=True)


def test_both_sides_on_the_app_is_saved_with_one_read_of_its_list(cs2, monkeypatch):
    (a, b), _ = keep_the_board_copy(cs2, monkeypatch, cs2.of(MIXED), cs2.of(SECOND, 1))
    reads, feed = [], server._slip_feed
    monkeypatch.setattr(server, "_slip_feed", lambda book: reads.append(book) or feed(book))
    doc = check(cs2, [a, b])[1]
    assert doc["legs"][a["id"]]["ok"] and doc["legs"][b["id"]]["ok"] and reads == ["underdog"]
    assert track(cs2, [a, b])[0] == 200 and len(get(cs2, "mine")[1]["receipts"]) == 2


def test_a_held_row_that_leaves_the_board_during_the_check_refuses(cs2, monkeypatch):
    """The board copy is one shared object: a rebuild for another request can replace its rows between the ordinary check and this one."""
    (a, b), _ = keep_the_board_copy(cs2, monkeypatch, cs2.of(MIXED), cs2.of(SECOND, 1, "hs"))
    own = api._own_check

    def rebuilt(srv, l, snap, *args, **kw):
        got = own(srv, l, snap, *args, **kw)
        snap["index"] = {k: x for k, x in snap["index"].items() if k[1] != l["row_id"]}
        return got
    monkeypatch.setattr(api, "_own_check", rebuilt)
    refused(cs2, a, b, "personal_updating", retry=True)               # b has no hold: its answer stays


def test_a_row_without_the_board_hold_is_asked_for_its_own_side_only(cs2, monkeypatch):
    x = cs2.of(SECOND, 1, "hs")
    (a, b), _ = keep_the_board_copy(cs2, monkeypatch, x, cs2.of(MIXED, 1, "hs"))
    before = check(cs2, [a, b])[1]["legs"][a["id"]]
    x.update(over_available=False, higher=None)
    assert a["side"] == "under" and before["ok"] and check(cs2, [a, b])[1]["legs"][a["id"]] == before
    assert track(cs2, [a, b])[0] == 200


def test_the_page_cannot_claim_the_mark(cs2):
    a, b = legs(cs2, cs2.of(SAME), cs2.of(MIXED))
    st, doc = track(cs2, [dict(a, personal_0u=True, shown_units=0, shown_grade="B"), b])
    assert st == 409 and problems(doc, a) == ["personal_exposure"]


def test_switch_0_is_as_before(cs2, monkeypatch):
    on = cs2.board()
    monkeypatch.setenv(SWITCH, "0")
    off = cs2.board()
    assert any(r.get("personal_0u") for r in on.values()) and not any("personal_0u" in r for r in off.values())
    for r in on.values():                                                # the mark and its sentence are all that differs
        if r.pop("personal_0u", None):
            assert r["scout"].pop("stake_reason") == api.GA_STAKE_TEXT
            assert off[r["offer"]["offer_id"]]["scout"].pop("stake_reason") == cs2_personal.ONLY_HELD
    assert json.dumps(on, sort_keys=True) == json.dumps(off, sort_keys=True)
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    monkeypatch.setattr(cs2_personal, "why", lambda *a: pytest.fail("read with the switch off"))
    doc = check(cs2, [a, b])[1]
    assert "shown" not in doc["legs"][a["id"]]["current"] and doc["entries"]["underdog"]["ev"]["reason"] != cs2_personal.NO_EV
    assert "personal" not in doc["entries"]["underdog"]
    assert "personal_0u" not in get(cs2, "line?book=underdog&id=" + a["row_id"])[1]["record"]


def test_auto_build_and_the_automated_check_never_take_it(cs2):
    seen = cs2.board()
    marked = {k for k, r in seen.items() if r.get("personal_0u")}
    assert len(marked) == 20
    snap = api.snapshot(server)
    pool, _ = api._slip_pool_of(snap, "cs2", api._slip_table(server), srv=server)
    assert pool and not marked & {l["row_id"] for l in pool}
    assert all(r["slip_ok"] is False and r["scout"]["units"] == 0 for r in grade_every.for_slips("cs2", [seen[k] for k in marked]))
    st, doc = gen(cs2, slips=2)
    assert st == 200 and not marked & {l["row_id"] for s in doc["slips"] for l in s["legs"]}
    a, b = legs(cs2, cs2.of(MIXED), cs2.of(SECOND))
    st, doc = post(cs2, "recheck", {"idem": "idem-auto-1231", "legs": [a, b], "entry_types": {}, "automated": True})
    assert st == 200 and not doc["legs"][a["id"]]["ok"] and not doc["legs"][b["id"]]["ok"]


def test_no_app_link_for_it(cs2, monkeypatch):
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    a = legs(cs2, cs2.of(MIXED))[0]
    st, doc = post(cs2, "book-line", {"legs": [a]})
    assert st == 409 and doc == {"error": cs2_personal.NO_LINK}


def test_it_is_not_published(cs2):
    import community_slips
    r = cs2.board()[cs2.of(MIXED)["id"]]
    assert r["personal_0u"] and community_slips._why_not(r, "over", datetime.now(timezone.utc).timestamp())


def test_member_words(cs2):
    texts = [cs2_personal.NOT_NOW, cs2_personal.UPDATING, cs2_personal.NO_EV, cs2_personal.NO_LINK, cs2_personal._text("exposure", "Less")]
    assert not re.search(r"hit rate|no bet|withheld|pending|unconfirmed|on hold", " ".join(texts), re.I)


def test_a_kept_card_ends_with_the_mark(cs2, monkeypatch):
    """Another player of the match can take the button away: the copy of this card kept ready is compared with the board's own mark."""
    import card_ready
    rid = cs2.of(MIXED)["id"]
    seen = cs2.board()
    snap = api.snapshot(server)
    assert ("underdog", rid) in snap["personal"] and seen[rid]["personal_0u"]
    before = card_ready.signature("cs2", "underdog", rid)
    for i in (1, 6):
        cs2.of(MIXED, i)["side"] = "More"
    assert "personal_0u" not in cs2.board()[rid]
    after = card_ready.signature("cs2", "underdog", rid)
    assert before and after and before[0] != after[0]


def test_best_prices_tells_which_legs_are_0u(cs2, monkeypatch):
    """the Edge list says it on each leg of a marked line, and every other leg of the answer stays as it was"""
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")

    def read():
        seen = cs2.board()
        doc = get(cs2, "pickem-ev?app=underdog")[1]
        return {(k, r["scout"]["side"]) for k, r in seen.items() if r.get("personal_0u")}, doc["rows"] + doc["model_only"]
    marked, on = read()
    cs = [r for r in on if r["sport"] == "cs2"]
    own = {(r["key"].split("|")[2], r["side"]) for r in cs if r.get("personal_0u") is True}
    assert len(marked) == 20 and own == marked and {s for _, s in own} == {"over", "under"} and len(cs) == 60
    assert not any("personal_0u" in r for r in on if (r["key"].split("|")[2], r["side"]) not in own)
    monkeypatch.setenv(SWITCH, "0")
    off = read()[1]
    assert not any("personal_0u" in r for r in off)
    for r in on:
        r.pop("personal_0u", None)
    assert [r for r in on if r["sport"] == "cs2"] == [r for r in off if r["sport"] == "cs2"]

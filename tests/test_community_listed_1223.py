"""community-1223 on NBA and NFL: Community reads what members read there, the last full board with the apps' newest lists laid over it
(workspace_listings). A line its app has pulled or moved since cannot be shared at its old number, and a shared slip says so. No network."""
import copy
import json
import time

import pytest

import community_slips as cs
import distinct_api
import distinct_core
import server
import workspace_books as wb
import workspace_listings as lists
from tests.test_fresh_lines_1223 import NOW, clean, listed, two_lists  # noqa: F401 (clean: autouse here too)

AT = NOW + 125
PP = "prizepicks"


@pytest.fixture
def board(monkeypatch, tmp_path):
    """put(view, snapshot): a server that read this full board just now, with a second player in another game on it, and holds `view` as
    the apps' newest lists. Any attempt to make another board or another view fails the test."""
    boards = []
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SCOUT_LISTED_PULLED", raising=False)
    cs.reset()

    def put(view, s, now=AT):
        recs = json.loads(s["body"])["records"]
        other = copy.deepcopy(recs[0])
        for r in recs:
            r["player"].update(team="SAS", team_abbr="SAS")
        other["player"].update(name="Second Player", key="second-player", id="p-2", team="BOS", team_abbr="BOS")
        other["event"]["id"], other["offer"]["offer_id"] = "nba:espn:77", "second"
        whole = dict(s, at=now, feeds={PP: {"state": "ok"}, "underdog": {"state": "ok"}},
                     body=json.dumps({"sport": "nba", "records": recs + [other]}).encode())
        monkeypatch.setattr(wb, "snap", lambda srv, sport: whole)
        monkeypatch.setattr(time, "time", lambda: now)
        distinct_api.reset()
        wb.reset()
        real = distinct_core.Board
        monkeypatch.setattr(distinct_core, "Board", lambda rows: boards.append(1) or real(rows))
        for name in ("build", "view"):
            monkeypatch.setattr(lists, name, lambda *a, **k: pytest.fail("Community made the apps' lists itself"))
        lists.LIVE.clear()
        lists.LIVE["nba"] = view
        return boards
    yield put
    cs.reset()
    distinct_api.reset()
    wb.reset()


def ask(rid, side="over"):
    return cs._draft(server, {"nba": True}, [{"sport": "nba", "app": PP, "id": rid, "side": side}, {"sport": "nba", "app": PP, "id": "second", "side": "over"}])


def refused(rid):
    with pytest.raises(cs.Refused) as e:
        ask(rid)
    return e.value.status, e.value.body["message"]


def shared(rid):
    """The first leg of a slip shared while the app still listed that line."""
    view = lists.LIVE.pop("nba")
    try:
        return dict(ask(rid)["legs"][0], app=PP)
    finally:
        lists.LIVE["nba"] = view


def now_of(leg, at=AT):
    held = distinct_api.board(server, "nba")[0]
    return cs._leg_now(leg, {"nba": (held, {})}, lambda *a: True, at)


def second_leg():
    """The second player's leg, as it is on a slip shared now."""
    held = distinct_api.board(server, "nba")[0]
    return cs._leg(dict(held.by_offer[PP, "second"], sport="nba"), "over")


def wire(shared_legs, at=AT):
    """The card members get, from the board and lists held now."""
    held = distinct_api.board(server, "nba")[0]
    return json.loads(cs._wire(cs._state(), "abcd", "Member 1", at, PP, ["nba"], shared_legs, {"nba": (held, {})}, lambda *a: True, at))


def member_lines(view):
    return sorted(r["offer"]["line"] for r in json.loads(view["body"])["records"])


def test_a_line_its_app_pulled_is_gone_in_community_too(board, monkeypatch):
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", .5)
    view, s, x = two_lists(monkeypatch, again_after=120)
    made = board(view, s)
    assert member_lines(view) == [5.5]                                                      # 9.5 has left the board members read
    leg = shared("s-gone")
    assert leg["line"] == 9.5
    assert refused("s-gone") == (422, "Pick 1: this line is not on the board now.")
    assert now_of(leg) == {"st": "closed"} and now_of(shared(x["rid"])) == {"st": "open"}
    assert [l["line"] for l in ask(x["rid"])["legs"]] == [5.5, 5.5] and made == [1]         # the line that stands is as good as before, one Board


def test_a_line_its_app_moved_says_where_it_is_now(board, monkeypatch):
    view, s, x = listed(monkeypatch, (11, 6.5))
    made = board(view, s)
    (_, new), = view["cards"]
    leg = shared(x["rid"])
    assert member_lines(view) == [6.5] and leg["line"] == 5.5
    assert refused(x["rid"]) == (422, "Pick 1: this line is not on the board now.")
    assert refused(new) == (422, "Fixture player: this line is for viewing only and cannot go on a slip.")      # that row is on their board
    assert now_of(leg) == {"st": "moved", "now": 6.5, "nid": new, "wait": True}             # there to look at: no pick before the next full board
    second = dict(second_leg(), app=PP)
    card = wire([leg, second])
    assert (card["legs"][0]["line"], card["legs"][0]["st"], card["legs"][0]["now"]) == (5.5, "moved", 6.5) and made == [1]
    assert [l.get("wait") for l in card["legs"]] == [True, None] and card["open"] == 1       # one pick can be added, not two


def test_a_moved_line_the_full_board_has_is_a_pick_again(board, monkeypatch):
    view, s, x = listed(monkeypatch)
    board(view, s)
    leg = dict(shared(x["rid"]), line=4.5)                                                  # shared at 4.5; the full board has it at 5.5, graded
    assert now_of(leg) == {"st": "moved", "now": 5.5} and wire([leg])["open"] == 1


@pytest.mark.parametrize("change, says", [((1, NOW + 5400), "open"), ((12, None), "closed"), ((13, None), "open")])
def test_the_same_number_with_a_new_start_or_one_side_closed(board, monkeypatch, change, says):
    """(1) the game starts later, (12) the app closed the Over this slip took, (13) it closed the other side."""
    view, s, x = listed(monkeypatch, change)
    board(view, s)
    (_, new), = view["cards"]
    assert now_of(shared(x["rid"])) == ({"st": "open", "nid": new, "wait": True} if says == "open" else {"st": "closed"})


def test_a_moved_line_whose_game_has_started_says_started(board, monkeypatch):
    view, s, x = listed(monkeypatch, (11, 6.5), (1, NOW + 100))
    view["at"] = AT
    board(view, s)
    assert now_of(shared(x["rid"])) == {"st": "started"}


def test_prop_graders_own_slip_never_leads_with_a_pulled_line(board, monkeypatch):
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", .5)
    view, s, x = two_lists(monkeypatch, again_after=120)
    board(view, s)
    held = distinct_api.board(server, "nba")[0]
    side = lambda rid: distinct_core.scout_side(held.by_offer[PP, rid])
    slip = lambda rid, line: [("nba", rid, side(rid), line), ("nba", "second", side("second"), 5.5)]
    ours = lambda *slips: [[l["line"] for l in json.loads(c.json)["legs"]] for c in _ours(cs._state(), {"nba": (held, {})}, slips)]

    def _ours(st, lines, slips):
        with cs._BUILDS_LOCK:
            cs._BUILDS[PP, ("nba",)] = [AT, b"", list(slips)]
        return cs._ours(st, lines, lambda *a: True, AT)
    assert ours(slip("s-gone", 9.5)) == [] and ours(slip("s-gone", 9.5), slip(x["rid"], 5.5)) == [[5.5, 5.5]]
    lists.LIVE.clear()
    assert ours(slip("s-gone", 9.5)) == [[9.5, 5.5]]                                        # what it said while the app still listed it


@pytest.mark.parametrize("off", ["switch", "old"])
def test_without_newer_lists_the_full_board_counts_as_it_does_for_members(board, monkeypatch, off):
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", .5)
    if off == "switch":
        monkeypatch.setenv("SCOUT_LISTED_PULLED", "0")
    view, s, _ = two_lists(monkeypatch, again_after=120)
    late = AT if off == "switch" else view["at"] + lists.NOW_S
    if off == "switch":
        monkeypatch.delenv("SCOUT_LISTED_PULLED")
    board(view, s, now=late)
    leg = shared("s-gone")
    assert ask("s-gone")["legs"][0]["line"] == 9.5 and now_of(leg, late) == {"st": "open"}

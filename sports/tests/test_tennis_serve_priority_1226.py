"""Use existing serve slots first for missing athlete logs. Never award a fixture identity."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from offer_contracts import expansion_context
from sports import expansion_research as research, expansion_tennis as tennis
from sports.contracts import utc


@pytest.fixture
def board(tmp_path):
    now = datetime.now(timezone.utc)
    at = lambda seconds: utc(now + timedelta(seconds=seconds))
    p = dict(sport="tennis", platform="prizepicks", player="Mirra Andreeva", team="Mirra Andreeva",
             opponent="Iga Swiatek", role="Player", offer_id="12", revision="one", line=15.0,
             stat="fantasy_tennis", scope="full_game", label="Fantasy Score", variant="standard",
             player_id="tennis:prizepicks:203182", event_id="tennis:prizepicks:123",
             start=at(3600), observed_at=at(-4), sides={"over": {}, "under": {}})
    doc = dict(sport="tennis", offers=[p], sources={"prizepicks": {"ok": True}})

    def write():
        (tmp_path / "board.json").write_text(json.dumps(doc), encoding="utf8")

    write()
    return now, at, p, doc, write


@pytest.mark.parametrize("case", [
    "eligible", "stale", "future", "locked", "bad_name", "bad_id", "failed", "carried",
    "wrong_stat", "wrong_scope", "other_variant", "already_linked", "wrong_sport",
])
def test_only_current_verified_singles_without_a_tour_fixture(board, tmp_path, case):
    now, at, p, doc, write = board
    events = {}
    if case == "already_linked":
        event = dict(event_id="wta:espn:wta:500:77", competition="wta", status="scheduled", start=p["start"],
                     participants=[dict(id="wta:player:espn:9820", name=p["player"]),
                                   dict(id="wta:player:espn:3730", name=p["opponent"])])
        events = {"wta": {event["event_id"]: event}}
        p.update(tour=None)
    if case == "wrong_sport":
        doc["sport"] = "soccer"
    if case in ("failed", "carried"):
        doc["sources"]["prizepicks"].update(ok=False, carried=case == "carried")
    p.update({
        "stale": dict(observed_at=at(-300)), "future": dict(observed_at=at(2)),
        "locked": dict(start=at(-2)), "bad_name": dict(player="Andreeva"),
        "bad_id": dict(player_id="tennis:prizepicks:5"), "wrong_stat": dict(stat="games_won", label="Games Won"),
        "wrong_scope": dict(scope="set1"), "other_variant": dict(variant="demon"),
    }.get(case, {}))
    write()
    hints = set()
    found = tennis.offered_events(tmp_path, events, missing=hints, now=now)
    assert found == ({"wta:espn:wta:500:77"} if case == "already_linked" else set())
    assert hints == ({("wta:player:espn:9820", "Mirra Andreeva")} if case == "eligible" else set())


def candidates():
    queue, matches = [], {}
    for i in range(8):
        row = {"id": i, "tour": "wta"}
        key = "match-" + str(i)
        me = dict(id=str(i), name="Example " + str(i))
        matches[key] = dict(event_id=key, competition="wta", status="final",
                            participants=[me, dict(id="9", name="Other Player")],
                            set_scores={str(i): [6, 6], "9": [4, 4]})
        queue.append((row, key))
    return queue, {"wta": matches}


@pytest.mark.parametrize("bad", ["unplayed", "duplicate", "mismatched", "retry", "already_read", "retired",
                                  "canceled", "no_scores", "doubles", "wrong_tour", "wrong_event", "wrong_id",
                                  "missing_player", "empty_scores", "partial_scores", "missing_name", "blank_id"])
def test_only_unchecked_matching_finals_can_move(bad):
    queue, catalog = candidates()
    m, row = catalog["wta"]["match-6"], queue[6][0]
    if bad == "duplicate":
        m["participants"].append(m["participants"][0])
    elif bad == "missing_player":
        m["participants"] = [None, m["participants"][0]]
    elif bad == "missing_name":
        del m["participants"][1]["name"]
    elif bad == "blank_id":
        m["participants"][1]["id"] = ""
        m["set_scores"][""] = m["set_scores"].pop("9")
    elif bad == "empty_scores":
        m["set_scores"]["9"] = []
    elif bad == "partial_scores":
        m["set_scores"]["9"] = [4]
    elif bad == "mismatched":
        m["participants"][0]["name"] = "Other Name"
    elif bad == "retry":
        row["attempt_at"] = "earlier"
    elif bad == "already_read":
        row["checked_at"] = "earlier"
    else:
        m.update(dict(unplayed=dict(status="scheduled"), retired=dict(source_status="RET"),
                      canceled=dict(canceled=True), no_scores=dict(set_scores=None), doubles=dict(is_double=True),
                      wrong_tour=dict(competition="atp"), wrong_event=dict(event_id="match-7"),
                      wrong_id=dict(set_scores={"88": [], "9": []}))[bad])
    assert tennis._serve_order(queue, catalog, {("6", "Example 6")}) == [r for r, _ in queue]


def test_reorder_does_not_add_duplicate_or_drop_ids():
    queue, catalog = candidates()
    original = deepcopy((queue, catalog))
    waiting = {(str(i), "Example " + str(i)) for i in range(2, 8)}
    result = tennis._serve_order(queue, catalog, waiting)
    assert [p["id"] for p in result] == [2, 3, 4, 5, 0, 1, 6, 7]
    assert (queue, catalog) == original and len(waiting) == 6
    assert tennis._serve_order(queue, catalog, set()) == [r for r, _ in queue]


@pytest.mark.parametrize("enabled,research_on,expected", [("1", True, 2), ("0", True, 1), ("1", False, 1)])
def test_worker_honors_request_budget_and_opt_out(board, monkeypatch, tmp_path, enabled, research_on, expected):
    now, at, p, _, _ = board
    monkeypatch.setenv("SPORTS_TENNIS_SERVE_PRIORITY", enabled)
    state = {tour + suffix: at(-1) for tour in ("atp", "wta")
             for suffix in ("_checked_at", "_previous_checked_at")}
    state["matches"] = {}
    catalog = {}
    for mid, me, pid in [(1, "An Example", "123"), (2, p["player"], "9820")]:
        eid = "wta:espn:wta:95:" + str(mid)
        a, b = "wta:player:espn:" + pid, "wta:player:espn:100"
        start = at(-86400 * mid)
        state["matches"]["wta:" + str(mid)] = dict(id=mid, tour="wta", start=start, player=me,
                                                   opponent="Another Player")
        catalog[eid] = dict(event_id=eid, competition="wta", status="final", start=start,
                            participants=[dict(id=a, name=me), dict(id=b, name="Another Player")],
                            set_scores={a: [6, 6], b: [2, 3]})
    path = tmp_path / "serve-history-state.json"
    path.write_text(json.dumps(state), encoding="utf8")
    calls = []

    def stop(url, params):
        calls.append((url, params))
        raise StopIteration

    with pytest.raises(StopIteration):
        tennis.collect_details({"wta": catalog}, stop, lambda *_: pytest.fail("unexpected write"), tmp_path,
                               research=research_on)
    assert calls == [("https://api.thescore.com/wta/matches/" + str(expected), {})]
    assert json.loads(path.read_text(encoding="utf8"))["matches"] == state["matches"]


def test_report_counts_only_current_valid_card_logs(board):
    now, at, offer, _, _ = board
    pid = "wta:player:espn:9820"
    game = dict(event_id="wta:espn:wta:177:17", date=at(-86400), known_at=at(-82800),
                value=12.5, source="espn", opponent="Other Player")
    block = dict(athlete=pid, binding=expansion_context.binding(offer), as_of=at(-7), games=[game])
    member = dict(athlete_log=block, games=[], identity=None)

    def count(p, active=True):
        return research._athlete_log_count({"m"} if active else set(), {"m": offer}, {"m": p}, now.timestamp())

    assert count(member) == 1 and count(member, active=False) == 0
    for key in ("games", "identity", "error", "draw_withdrawn", "schedule_history"):
        assert not count(dict(member, **{key: True}))
    for bad in (dict(binding="wrong"), dict(athlete="wta:player:espn:12"), dict(as_of=at(-1200)), dict(games=[])):
        assert not count(dict(member, athlete_log=dict(block, **bad)))

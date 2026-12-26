"""A combo card never borrows a single player's history, side, price or grade."""

import json

import pytest

from history_point import paired_games as pg
from history_point.offer_stats import binding
import workspace_listings as wl

NOW = 1798244321
GAME = "nba:espn:404"
PEOPLE = [("11", "101"), ("12", "102")]


@pytest.fixture
def slate(monkeypatch):
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    monkeypatch.setattr(wl.time, "time", lambda: NOW)
    monkeypatch.setattr(wl, "pulled_on", lambda: False)
    start = NOW + 3600
    rows = [
        ["1", start, "4", "11", "One Guard", "GSW", "DEN", "G", "points", "Points", "full_game", 20, True, True, 0],
        ["2", start, "4", "12", "Two Guard", "DEN", "GSW", "G", "points", "Points", "full_game", 12, True, True, 0],
        ["3", start, "4", "13", "One Guard + Two Guard", "GSW/DEN", "DEN @ GSW", "",
         "pp_combo_74de51130861cbed", "Points", "full_game", 32, True, True, 1],
    ]
    index, series = {}, {}
    event = dict(id=GAME, start_utc=wl._iso(start), teams=["GS", "DEN"], status="scheduled")
    for i, r in enumerate(rows[:2]):
        pid = PEOPLE[i][1]
        series[binding("nba", r)] = [pid, [["2026-12-21", r[6], 12]], None]
        index["prizepicks", str(i)] = dict(e=GAME, pid="nba:player:espn:" + pid, name=r[4], team=r[5],
                                            start=event["start_utc"], rec=wl._dump(dict(event=event)))
    games = [
        [["330", NOW - 86400, NOW - 76000, "GS", "LAL", 6], ["300", NOW - 172800, NOW - 150000, "GS", "DEN", 24]],
        [["332", NOW - 86400, NOW - 76000, "DEN", "PHX", 32], ["300", NOW - 172800, NOW - 150000, "DEN", "GS", 8]],
    ]
    k = pg.key(rows[2])
    book = dict(book="prizepicks", v=1, league="nba", rows=rows, at=NOW - 1)
    proof = dict(league="nba", v=1, series=series, at=NOW - 5, pair_games={k: pg.pack(k, NOW - 5, PEOPLE, games)})
    return dict(index=index), dict(books=[book], research=proof)


def build(slate):
    snap, src = slate
    view = wl.build("nba", snap, src, NOW)
    for slot, (body, _, _) in view["cards"].items():
        if " + " in json.loads(body)["player"]["name"]:
            return view, slot
    raise AssertionError("the optional proof cost a listing")


def document(slate):
    view, slot = build(slate)
    code, body = wl.line(view, *slot)
    assert code == 200
    return json.loads(body)


def test_actuals_stay_on_detail_and_compare_to_the_current_line_only(slate):
    for line, counts in ((31.5, (1, 0, 0)), (32, (0, 0, 1)), (33, (0, 1, 0))):
        slate[1]["books"][0]["rows"][2][11] = line
        doc = document(slate)
        pair = doc["pair_history"]
        assert (pair["over"], pair["under"], pair["equal"]) == counts
        assert pair["common"] == [dict(date=wl._iso(NOW - 172800)[:10], parts=[24, 8], value=32)]
        assert [p["games"][0]["value"] for p in pair["players"]] == [6, 32]
        assert doc["history"]["series"] == [] and not doc["history"]["tally"]
        assert not doc.get("forecast") and not doc.get("h2h")
        assert not doc["record"].get("pair_history") and not doc["record"].get("pair_form")
        assert all(doc["record"]["scout"][k] is None for k in ("grade", "units", "side", "projection"))
        assert b"pair_history" not in build(slate)[0]["body"]


@pytest.mark.parametrize("change", [
    "period", "app", "player_id", "case", "ambiguous", "conflict", "known_late", "old", "corrupt",
    "duplicate", "wrong_event", "wrong_team", "wrong_person", "wrong_label", "future", "fixture_locked",
    "repeated_pid", "cross_game", "unsigned", "same_day",
])
def test_wrong_id_or_clock_never_turns_into_combined_evidence(slate, change):
    snap, source = slate
    book, proof = source["books"][0], source["research"]
    a, b, pair = rows = book["rows"]
    k, (_, games) = next(iter(proof["pair_games"].items()))
    if change in ("period", "wrong_label", "case", "cross_game"):
        i, val = {"period": (10, "q1"), "wrong_label": (9, "Assists"),
                  "case": (4, pair[4].lower()), "cross_game": (6, "Cross-game combo")}[change]
        pair[i] = val
    elif change == "app":
        book["book"] = "underdog"
    elif change == "player_id":
        a[3] = "14"
    elif change == "ambiguous":
        rows.append(["7", *a[1:3], "15", *a[4:]])
    elif change == "repeated_pid":
        proof["series"][binding("nba", b)][0] = "101"
    elif change in ("wrong_person", "wrong_team"):
        snap["index"]["prizepicks", "1"]["name" if change == "wrong_person" else "team"] = "ALT"
    elif change in ("old", "future"):
        proof["at"] = NOW - 2400 if change == "old" else NOW + 60
    elif change == "fixture_locked":
        entry = snap["index"]["prizepicks", "0"]
        event = json.loads(entry["rec"])
        event["event"]["lock_utc"] = wl._iso(NOW)
        entry["rec"] = wl._dump(event)
    elif change == "corrupt":
        games[1][-1][-1] = 100
    elif change == "unsigned":
        proof["pair_games"][k] = None
    else:
        if change == "conflict":
            games[0][-1][4] = "LAL"
        elif change == "known_late":
            games[0][-1][2] = NOW + 1
        elif change == "duplicate":
            games[0][-1][0] = "330"
        elif change == "wrong_event":
            games[0][-1][0] = "404"
        elif change == "same_day":
            games[1][-1][1] -= 1
        proof["pair_games"][k] = pg.pack(k, proof["at"], PEOPLE, games)
    assert "pair_history" not in document(slate)


def test_two_separate_histories_and_no_unknown_totals(slate):
    proof = slate[1]["research"]
    k, (_, games) = next(iter(proof["pair_games"].items()))
    games[0][-1][0] = "299"
    proof["pair_games"][k] = pg.pack(k, proof["at"], PEOPLE, games)
    doc = document(slate)
    assert doc["pair_history"]["common"] == []
    assert len(doc["pair_history"]["players"]) == 2
    assert not any(r["group"] == "Shared games" for r in doc["context"]["rows"])


def test_stale_card_drops_only_the_optional_games(slate, monkeypatch):
    proof = slate[1]["research"]
    proof["at"] = NOW - 2398
    k, (_, games) = next(iter(proof["pair_games"].items()))
    proof["pair_games"][k] = pg.pack(k, proof["at"], PEOPLE, games)
    view, slot = build(slate)
    before = json.loads(wl.line(view, *slot)[1])
    assert "pair_history" in before
    monkeypatch.setattr(wl.time, "time", lambda: NOW + 3)
    # An expired proof invalidates its assembled view. A fresh build must
    # still show this live offer, with no games from the expired receipt.
    assert wl.line(view, *slot) is None
    current = wl.build("nba", *slate, NOW + 3)
    after = json.loads(wl.line(current, *slot)[1])
    assert "pair_history" not in after and not after["history"]["series"]
    assert after["record"]["offer"] == before["record"]["offer"]


@pytest.mark.parametrize("case", ["eligible", "no_common", "damaged", "unstaged"])
def test_owner_pair_count_tracks_actual_card_evidence_only(slate, monkeypatch, case):
    proof = slate[1]["research"]
    k, (_, games) = next(iter(proof["pair_games"].items()))
    if case == "unstaged":
        proof.pop("pair_games")
    elif case == "no_common":
        games[0][-1][0] = "299"
        proof["pair_games"][k] = pg.pack(k, proof["at"], PEOPLE, games)
    elif case == "damaged":
        games[1][-1][-1] = 1234
    view, slot = build(slate)
    monkeypatch.setattr(wl, "LIVE", {"nba":view})
    stats = wl.state()["nba"]["apps"]["prizepicks"]["pairs_at_build"]
    ready = int(case in ("eligible", "no_common"))
    assert stats == dict(proof_at=proof["at"], staged=int(case != "unstaged"),
                         confirmed=ready, listed=1, cards=ready, shared_games=int(case == "eligible"))
    doc = json.loads(wl.line(view, *slot)[1])
    assert ("pair_history" in doc) == bool(ready)
    assert not doc["history"]["series"]
    assert b"pairs_at_build" not in view["body"] and "pairs_at_build" not in doc

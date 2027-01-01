"""Dec 28 PP singles with three archived November/October ATP scorecards.

Each expected full-game value is the independently stored canonical ESPN
stat row. The test never asks the worker to fetch another stat or fixture.
"""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import pytest

from sports import expansion_history as history, expansion_research as worker
import workspace_expansion as view


@pytest.fixture
def data(monkeypatch):
    saved = json.loads(Path(__file__).with_name("data").joinpath("tennis_score_log_1228.json").read_text())
    doc = saved["doc"]
    primary = next(o for o in doc["offers"] if o["variant"] == "standard")
    q = doc["research"][view._key(primary)]
    current = [datetime.fromisoformat(doc["research_at"].replace("Z","+00:00")).timestamp()]
    for k in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(view, k, {})
    for k in ("SCOUT_EXPANSION_PP_LADDER", "SCOUT_RESEARCH_SAMPLES_1226", "EXPANSION_VIEW_ONLY"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setattr(view, "_current_document", lambda *args, **k: (doc, False))
    monkeypatch.setattr(view.time, "time", lambda: current[0])
    monkeypatch.setattr(history, "_file_signature", lambda p: ())
    calls = []

    def already_read(path, signature, pid, stat, scope, when):
        calls.append((pid, stat, scope, when))
        return [{k:v for k,v in g.items() if k != "opponent"} for g in q["athlete_log"]["games"]]

    monkeypatch.setattr(history, "history_games", already_read)

    def worker_read():
        q["athlete_log"] = worker._tennis_player_log(primary, lambda tour: Path(__file__),
                                                        {"atp": saved["finals"]}, None, doc["research_at"])
        assert calls == [("atp:player:espn:2375", "games_played", "full_game", doc["research_at"])]

    def build():
        status, body = view._build(None, "tennis")
        assert status == 200
        return json.loads(body)

    return doc, saved, primary, q, current, worker_read, build


def alternates(board):
    return [r for r in board["records"] if r.get("price_ladder_only") and r.get("research_sample")]


def test_real_scores_are_player_only_at_exact_alt_line(data):
    doc, saved, primary, q, current, worker_read, build = data
    old = build()
    assert len(old["records"]) == 4 and not alternates(old)
    worker_read()
    board = build()
    assert len(alternates(board)) == 3
    for row in alternates(board):
        s = row.pop("research_sample")
        assert s["kind"] == "player" and s["line"] == row["offer"]["line"]
        assert row["view_only"] and row["research_only"] and not row["slip_ok"]
        assert not row["history"]["l10"] and not row["scout"]["units"]
        assert all(row["scout"].get(k) is None for k in ("side", "projection", "grade", "p_side"))
        status, detail = view.line_doc(None, "tennis", "prizepicks", row["offer"]["offer_id"])
        assert status == 200 and not detail["forecast"] and "unverified" in detail["history"]["research_note"]
        games = detail["history"]["series"]
        assert len(games) == len(saved["expected"]) == 3
        assert s["l10"] == detail["history"]["tally"]
        for g in games:
            assert g["value"] == saved["expected"][g["event_id"]][row["market"]["stat"]]
            assert g["source"] == "espn" and g["known_at"] == doc["research_at"]
    assert board == old
    assert not q["identity"] and not q["games"] and not doc["forecasts"]
    assert len(view._SNAP["tennis"]["index"]) == 1


@pytest.mark.parametrize("field", ["status", "competitor", "rival", "score", "identity", "date",
                                    "known_at", "walkover", "doubles", "source", "format"])
def test_skip_bad_finals_only(data, field):
    doc, saved, primary, q, current, worker_read, build = data
    key = next(iter(saved["finals"]))
    m = saved["finals"][key]
    if field == "status": m["status"] = "in_progress"
    if field == "competitor": m["participants"][1]["name"] = primary["opponent"]
    if field == "rival": m["participants"][0]["id"] = m["participants"][1]["id"]
    if field == "score": m["set_scores"]["atp:player:espn:9250"][0] += 1
    if field == "identity": m["event_id"] = primary["event_id"]
    if field == "date": m["start"] = primary["start"]
    if field == "known_at": m["known_at"] = primary["start"]
    if field == "walkover": m["walkover"] = True
    if field == "doubles": m["is_double"] = True
    if field == "source": m["source_status"] = "STATUS_RETIRED"
    if field == "format": m["set_scores"]["atp:player:espn:9250"] = [8]
    worker_read()
    assert key not in q["athlete_log"]["final_sets"]
    assert len(q["athlete_log"]["final_sets"]) == 2


@pytest.mark.parametrize("field", ["source", "carried", "source_clock", "anchor_removed", "anchor_rev",
    "anchor_changed", "anchor_duplicate", "anchor_started", "anchor_withdrawn", "identity", "wrong_id",
    "alternate_removed", "alternate_changed", "alternate_withdrawn", "bad_score", "missing_score",
    "no_scores", "future_read", "stale", "expiry", "disabled"])
def test_no_cross_event_or_stale_samples(data, field, monkeypatch):
    doc, saved, primary, q, current, worker_read, build = data
    worker_read()
    block = q["athlete_log"]
    src = doc["sources"]["prizepicks"]
    if field == "source": src["ok"] = False
    if field == "carried": src["carried"] = True
    if field == "source_clock": src["checked_at"] = doc["built_at"]
    if field == "anchor_removed": doc["offers"].remove(primary)
    if field == "anchor_rev": primary["revision"] = "withdrawn"
    if field == "anchor_changed": primary["opponent"] = "Other Player"
    if field == "anchor_duplicate": doc["offers"].append(deepcopy(primary))
    if field == "anchor_started": q["event"] = {"status":"in_progress"}
    if field == "anchor_withdrawn": q["draw_withdrawn"] = True
    if field == "identity": q["identity"] = {"event_id":primary["event_id"]}
    if field == "wrong_id": block["athlete"] = primary["player_id"]
    if field == "alternate_removed": doc["offers"] = [primary]
    if field == "alternate_changed":
        for o in doc["offers"]:
            if o is not primary: o["line"] += 1
    if field == "alternate_withdrawn":
        for o in doc["offers"]:
            if o is not primary: doc["research"][view._key(o)]["draw_withdrawn"] = True
    if field == "bad_score": next(iter(block["final_sets"].values()))[1][0] += 1
    if field == "missing_score": block["final_sets"][primary["event_id"]] = []
    if field == "no_scores": block.pop("final_sets")
    if field == "future_read": block["as_of"] = primary["start"]
    if field == "stale": block["as_of"] = block["games"][0]["known_at"]
    if field == "expiry": current[0] = datetime.fromisoformat(src["checked_at"]).timestamp() + 300
    if field == "disabled": monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "0")
    assert not alternates(build())


def test_independent_cutoff_on_held_card_and_size_pressure(data):
    doc, saved, primary, q, current, worker_read, build = data
    worker_read()
    old = deepcopy(q)
    old["athlete_log"].pop("final_sets")
    assert worker.fit({"a":q}, {"a":primary["start"]},
                      limit=len(json.dumps(old, separators=(",",":"))) + 40) == {"a":old}
    block = q["athlete_log"]
    before = current[0] - 1199
    block["as_of"] = datetime.fromtimestamp(before, tz=datetime.fromisoformat(primary["observed_at"].replace("Z","+00:00")).tzinfo).isoformat()
    board = build()
    row = alternates(board)[0]
    card = lambda: view.line_doc(None, "tennis", "prizepicks", row["offer"]["offer_id"])
    assert card()[1]["history"]["series"]
    assert view._SNAP["tennis"]["price_due"] == before + 1200
    current[0] = before + 1200
    status, doc = card()
    assert status == 200 and not doc["history"]["series"]
    assert not alternates(build())


@pytest.mark.parametrize("which", ["standard", "demon"])
def test_cached_card_rechecks_both_earlier_reads_and_publication_time(data, which):
    doc, saved, primary, q, current, worker_read, build = data
    worker_read()
    target = next(o for o in doc["offers"] if o["stat"] == "games_won")
    original = current[0]
    earlier = datetime.fromtimestamp(original - 1199, tz=datetime.fromisoformat(
        primary["observed_at"].replace("Z","+00:00")).tzinfo).isoformat()
    doc["research"][view._key(primary if which == "standard" else target)]["checked_at"] = earlier
    row = next(r for r in alternates(build()) if r["market"]["stat"] == "games_won")
    def games():
        return view.line_doc(None, "tennis", "prizepicks", row["offer"]["offer_id"])[1]["history"]["series"]
    assert games()
    assert row["research_sample"]["until"] == int((original + 1) * 1000)
    current[0] = original - 1
    assert not games()
    current[0] = original + 1
    assert not games()

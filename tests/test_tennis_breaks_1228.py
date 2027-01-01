"""PP 18556974 and its exact Total Games sibling. No projection from scores."""
import json
import time

import pytest

from offer_contracts import expansion_context, tennis_player_log, tennis_score_log as score
from sports import expansion_history as history, expansion_research as worker
import workspace_expansion as view


FINAL = "atp:espn:atp:339-2026:187528"
AT = "2026-12-28T02:23:04Z"
SEEN = "2026-12-28T02:23:03.542640Z"
PID = "atp:player:espn:3782"


@pytest.fixture
def replay(monkeypatch, tmp_path):
    common = dict(sport="tennis", platform="prizepicks", player="Carlos Alcaraz", team="Carlos Alcaraz",
                  tour=None, player_id="tennis:prizepicks:201284", event_id="tennis:prizepicks:213500",
                  opponent="Lorenzo Musetti", match="Lorenzo Musetti", role="Player", teams=[],
                  scope="full_game", start="2026-12-28T16:35:00Z")
    anchor = dict(common, offer_id="18556735", stat="games_played", label="Total Games", line=20.5,
                  sides={"over":{"multiplier":None},"under":{"multiplier":None}}, variant="standard",
                  observed_at=SEEN, identity_status="provider_only", forecast=None,
                  revision="b194dc153521edf38268c5f41a55d5a48cc9fcd190d0ec0956ff8e81d279a15d")
    market = dict(common, stat="breakpoints_won", label="Break Points Won")
    alt = dict(market, offer_id="18556974", sides={"over":{"multiplier":None}}, variant="goblin", line=2.5,
               observed_at=SEEN, identity_status="provider_only", forecast=None,
               revision="7eceb3acf589c944e9b0219a8e929d32c4892d07015b9c47aed072933b375dbc")
    assert all(score._revision(o) == o["revision"] for o in (anchor, alt))
    assert tennis_player_log.athlete(alt) is None
    first = dict(event_id="atp:espn:atp:339-2026:187529", date="2026-11-22T17:15:00Z",
                 known_at="2026-11-22T19:18:35Z", opponent="Alexander Zverev", source="espn", value=21.)
    second = dict(event_id=FINAL, date="2026-11-21T13:40:00Z", known_at="2026-11-21T15:49:17Z",
                  opponent="Ben Shelton", source="espn", value=31.)
    # Mock the canonical feed with the recorded model-evaluation result for PP
    # 17250923. The more recent Zverev match deliberately has no serve box.
    rows = [dict(event_id=FINAL, date=second["date"], known_at="2026-11-21T15:54:41Z", source="thescore", value=1.)]
    offers = {worker.key(o):o for o in (anchor, alt)}
    players = {k:dict(fixture_binding=expansion_context.binding(o), identity=None, games=[],
                      scope="full_game", checked_at=AT) for k,o in offers.items()}
    players[worker.key(anchor)]["athlete_log"] = dict(
        athlete=PID, as_of=AT, binding=expansion_context.binding(anchor), games=[first,second],
        final_sets={first["event_id"]:["atp:player:espn:2375",[6,7],[2,6]],
                    FINAL:["atp:player:espn:9250",[3,6,7],[6,3,6]]})
    doc = dict(sport="tennis", built_at=SEEN, research_at=AT, offers=[anchor, alt], research=players,
               forecasts={}, sources={"prizepicks":dict(ok=True, combined=True, checked_at=SEEN, offers=2)},
               pp_ladder=dict(at=SEEN, linked=[], extra=[[market,[["goblin",2.5,1,"18556974",alt["revision"]]]]]))
    now, calls = [score.stamp(AT)], []

    def canonical(path, signature, player, stat, scope, before):
        assert (player, stat, scope, before) == (PID, "breakpoints_won", "full_game", AT)
        calls.append(player)
        return rows

    def run(deadline=None):
        worker._finish_tennis_breaks(offers, players, {worker.key(anchor):anchor}, set(),
                                     lambda _:tmp_path/"canonical.db", deadline or time.monotonic() + 2)

    def card():
        status, body = view._build(None, "tennis")
        assert status == 200
        return next((r for r in json.loads(body)["records"] if r.get("price_ladder_only")), None)

    for k in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(view, k, {})
    for k in ("SCOUT_EXPANSION_PP_LADDER", "SCOUT_RESEARCH_SAMPLES_1226", "EXPANSION_VIEW_ONLY", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(history, "_file_signature", lambda p: ())
    monkeypatch.setattr(history, "history_games", canonical)
    monkeypatch.setattr(worker, "now_utc", lambda: AT)
    monkeypatch.setattr(view, "_current_document", lambda *a, **k: (doc, False))
    monkeypatch.setattr(view.time, "time", lambda: now[0])
    return doc, rows, now, calls, run, card


@pytest.mark.parametrize("value", [1., 0])
def test_verified_exact_breaks_only(replay, value):
    doc, rows, now, calls, run, card = replay
    rows[0]["value"] = value
    old = card()
    assert not old.get("research_sample")
    run()
    run()
    row = card()
    sample = row.pop("research_sample")
    assert row == old and row["view_only"] and not row["slip_ok"] and not row["scout"]["units"]
    assert sample["line"] == 2.5 and sample["avg10"] == value
    rid = row["offer"]["offer_id"]
    status, detail = view.line_doc(None, "tennis", "prizepicks", rid)
    assert status == 200 and not detail["forecast"]
    series = detail["history"]["series"]
    assert [(g["event_id"], g["value"], g["source"]) for g in series] == [(FINAL,value,"thescore")]
    assert calls == [PID] and len(view._SNAP["tennis"]["index"]) == 1
    now[0] = score.stamp(SEEN) + 300
    status, detail = view.line_doc(None, "tennis", "prizepicks", rid)
    assert status != 200 or not detail["history"]["series"]


@pytest.mark.parametrize("change", [
    dict(event_id="atp:espn:atp:339-2026:1234"), dict(date="2026-11-21T13:30:00Z"),
    dict(source="espn"), dict(known_at=SEEN.replace("02:", "03:")), dict(known_at="2026-11-21T13:40:00Z"),
    dict(value=True), dict(value=-1), dict(value=1.5), dict(value=17), dict(value=None), "duplicate"])
def test_reject_bad_box(replay, change):
    doc, rows, now, calls, run, card = replay
    if change == "duplicate":
        rows += rows
    else:
        rows[0].update(change)
    run()
    assert calls == [PID] and not card().get("research_sample")


@pytest.mark.parametrize("bad", ["no_time", "withdrawn", "role", "athlete", "scope", "clock", "rebound", "doubles"])
def test_no_query_without_verified_pair(replay, bad):
    doc, rows, now, calls, run, card = replay
    anchor, alt = doc["offers"]
    primary = doc["research"][worker.key(anchor)]
    if bad == "withdrawn": primary["draw_withdrawn"] = True
    if bad == "role": alt["role"] = "Other"
    if bad == "athlete": primary["athlete_log"]["athlete"] = "atp:player:espn:2375"
    if bad == "scope": alt["scope"] = "set1"
    if bad == "clock": alt["observed_at"] = AT
    if bad == "rebound": alt["opponent"] = "Other Player"
    if bad == "doubles": doc["research"][worker.key(alt)]["doubles"] = True
    run(time.monotonic() if bad == "no_time" else None)
    assert not calls


def test_trim_boxes_before_existing_set_history(replay):
    doc, rows, now, calls, run, card = replay
    players = doc["research"]
    before = json.dumps(players, separators=(",", ":"))
    run()
    assert calls == [PID]
    trimmed = worker.fit(players, {}, limit=len(before) + 16)
    assert json.dumps(trimmed, separators=(",", ":")) == before


@pytest.mark.parametrize("bad", ["revised", "withdrawn", "score", "future", "rival", "carried"])
def test_bad_published_receipt_suppresses_sample(replay, bad):
    doc, rows, now, calls, run, card = replay
    run()
    anchor, alt = doc["offers"]
    block = doc["research"][worker.key(anchor)]["athlete_log"]
    if bad == "revised": alt["revision"] = "changed"
    if bad == "withdrawn": doc["research"][worker.key(alt)]["draw_withdrawn"] = True
    if bad == "score": block["final_sets"][FINAL][1][0] += 1
    if bad == "future": block["serve_breaks"][FINAL][2] = alt["start"]
    if bad == "rival": block["serve_breaks"][FINAL][0] = PID
    if bad == "carried": doc["sources"]["prizepicks"]["carried"] = True
    if bad in ("carried", "withdrawn"):
        assert card() is None
    else:
        assert not card().get("research_sample")

"""Offline collector migrations. No remote, schedule or live state required."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from requests import HTTPError

from scripts.upload_sport_history import upload
from sports.new_sports import handoff, history, nhl_first_period as period, split_collect, splits, store
from sports.tests.test_verified_splits_1213 import ASOF, AT, START, _base, _cfb, _nhl, _role


NOW = datetime.fromisoformat(ASOF)
GID = 2025020412
EID = f"nhl:nhl:{GID}"


def hockey():
    game, boxes = _nhl()
    game.update(id=GID, season=20252026, gameType=2)
    for b in boxes:
        b["event_id"] = EID
        b["stats"].update(shifts=14, shots_on_goal=2)
        b["context"].update(position="C")
    evidence = {b["player_id"]: (1, "C", 2, b["stats"]["minutes"]*60, 14, 100, 1)
                for b in boxes}
    return game, boxes, evidence


class HockeyClient:
    def __init__(self, games, *, http=None):
        self.games, self.http, self.calls, self.remaining = games, http, [], 28

    def get(self, url):
        self.calls.append(url)
        self.remaining -= 1
        if self.http:
            raise HTTPError(response=SimpleNamespace(status_code=self.http))
        if "/score/" in url:
            return json.dumps(dict(currentDate="2025-12-10", games=self.games))
        assert "/skater/faceoffwins?" in url
        return json.dumps(dict(total=0, data=[]))


def migrated(tmp_path, sport, boxes, **old):
    store.append(tmp_path/sport/"history.db", boxes)
    cursor = tmp_path/sport/"splits"/"progress.json"
    cursor.parent.mkdir(exist_ok=True)
    prior = dict(revision=AT, next=NOW.timestamp()+86400, verified=len(boxes), checked=AT, **old)
    cursor.write_text(json.dumps({boxes[0]["event_id"]:prior}), encoding="utf8")
    return cursor


@pytest.mark.parametrize("status", [None, 404, 410])
def test_missing_day_or_game_honors_retry_without_starving_older_games(tmp_path, status):
    _, boxes, _ = hockey()
    cursor = migrated(tmp_path, "nhl", boxes, checked_faces=True)
    client = HockeyClient([], http=status)
    first = split_collect.batch("nhl", None, tmp_path, client=client, clock=lambda:NOW)
    calls = len(client.calls)
    assert first["deferred"] == {"unlisted":1} and first["pages"] == 1 and calls
    state = json.loads(cursor.read_text())[EID]
    assert state["period_checked"] and state["next"] > NOW.timestamp() + 60
    assert not split_collect.batch("nhl", None, tmp_path, client=client,
                                   clock=lambda:NOW+timedelta(seconds=30))["pages"]
    assert len(client.calls) == calls
    assert split_collect.batch("nhl", None, tmp_path, client=client,
                               clock=lambda:NOW+timedelta(seconds=state["next"]-NOW.timestamp()))["pages"] == 1
    assert len(client.calls) == 2*calls
    assert not (cursor.parent/"history.db").exists()


def test_source_hold_keeps_checkpoint_for_retry(tmp_path):
    _, boxes, _ = hockey()
    cursor = migrated(tmp_path, "nhl", boxes, checked_faces=True)
    old = cursor.read_bytes()
    with pytest.raises(HTTPError):
        split_collect.batch("nhl", None, tmp_path, client=HockeyClient([], http=429), clock=lambda:NOW)
    assert cursor.read_bytes() == old


def test_unchanged_boxes_retain_verified_period_on_later_report_outage(tmp_path, monkeypatch):
    game, boxes, evidence = hockey()
    cursor = migrated(tmp_path, "nhl", boxes, checked_faces=True)
    path = cursor.parent/"history.db"
    monkeypatch.setattr(period, "collect", lambda *a: evidence)
    client = HockeyClient([game])
    def run(at):
        return split_collect.batch("nhl", None, tmp_path, client=client, clock=lambda:at)
    assert run(NOW)["new_rows"] == len(boxes)
    old = store.history(path, "nhl", boxes[0]["player_id"])[0]
    assert old["stats"][period.FIELD] == 1
    assert not run(NOW+timedelta(seconds=30))["pages"]
    evidence.clear()
    later = NOW+timedelta(hours=8)
    assert run(later)["new_rows"] == 0
    assert store.history(path, "nhl", boxes[0]["player_id"])[0] == old
    # A corrected primary box must invalidate the previous split.
    boxes[0].update(observed_at=later.isoformat(), known_at=later.isoformat())
    boxes[0]["stats"]["minutes"] += 1
    store.append(tmp_path/"nhl"/"history.db", [boxes[0]])
    assert run(later+timedelta(seconds=10))["new_rows"] >= 1
    assert period.FIELD not in store.history(path, "nhl", boxes[0]["player_id"])[0]["stats"]


def test_cfb_older_quarter_cursor_reopens_once_and_replays_only_after_ack(tmp_path):
    summary, page, boxes = _cfb()
    root = tmp_path/"new_sports"
    cursor = migrated(root, "cfb", boxes, checked_longest=True, quarter_proof=2)
    class Client:
        calls = 0
        def get(self, url):
            self.calls += 1
            return json.dumps(summary if "summary?" in url else page)
    client = Client()
    run = lambda:split_collect.batch("cfb", None, root, client=client, clock=lambda:NOW)
    assert run()["new_rows"] == 2
    assert not run()["pages"] and client.calls == 2
    assert json.loads(cursor.read_text())["cfb:espn:123"]["scorer_proof"] == 1
    inbox, dest = tmp_path/"inbox", tmp_path/"target"
    def send(body=None, packet_id=None):
        assert handoff.decode(body)["version"] == 2
        handoff.flush(body, inbox)
        assert not handoff.drain(inbox, dest)["errors"]
        return handoff.status(body["id"], inbox)
    assert upload(tmp_path, "cfb", send=send, supplement=True)["uploaded"] == 2
    assert not upload(tmp_path, "cfb", send=send, supplement=True)["uploaded"]
    assert not (root/"cfb"/"handoff-cursor.json").exists()
    for b, value in zip(boxes, (0, 1)):
        path = dest/"cfb"/"splits"/"history.db"
        assert not store.history(path, "cfb", b["player_id"], as_of=ASOF)
        fact = store.history(path, "cfb", b["player_id"])[0]
        assert splits.anytime_packet(fact) and fact["stats"][splits.ANYTIME] == value


def test_new_mlb_components_remain_missing_on_conflicting_or_incomplete_boxes():
    stats = dict(batting=dict(hits=1, doubles=1, triples=0, hitByPitch=0),
                 pitching=dict(outs=18, inningsPitched="6.0", wins=1))
    player = dict(person=dict(id=5), stats=stats)
    box = dict(teams=dict(home=dict(team=dict(id=1), players={"ID5":player}), away=dict(team=dict(id=2))))
    def read():
        return history.mlb_box(box, 100, START, AT, completed=True)[0]["stats"]
    first = read()
    assert [first[k] for k in ("doubles","triples","hit_by_pitch","wins")] == [1, 0, 0, 1]
    stats["batting"].pop("hitByPitch")
    stats["pitching"]["inningsPitched"] = "5.2"
    assert not {"hit_by_pitch", "wins"}.intersection(read())


@pytest.mark.parametrize("kind,field", [("Punt Return Touchdown","punt_return_td"),
                                         ("Kickoff Return Touchdown","kick_return_td")])
def test_official_first_return_scorer_and_ordinary_offense_have_distinct_totals(kind,field):
    summary,page,boxes = _cfb()
    ret = _base("cfb",6,{field:1})
    boxes.append(ret)
    p = page["items"][0]
    p.update(scoringPlay=True,scoreValue=6,type={"text":kind},participants=[_role("scorer","6")])
    for play in page["items"]:
        play["homeScore"] += 7
    summary["header"]["competitions"][0]["competitors"][0]["score"] = "14"
    summary["scoringPlays"][0]["homeScore"] = 14
    summary["scoringPlays"].insert(0,dict(summary["scoringPlays"][0],id=p["id"],period=p["period"],homeScore=7))
    facts = {r["player_id"]:r for r in splits.football(summary,page,boxes,ASOF)}
    winner = facts[ret["player_id"]]
    assert winner["stats"]["full_game:first_td_scorer"] == winner["stats"][splits.ANYTIME] == 1
    assert "full_game:rush_rec_td" not in winner["stats"]
    receiver = facts["cfb:espn:3"]["stats"]
    assert receiver["full_game:first_td_scorer"] == 0 and receiver["full_game:rush_rec_td"] == 1
    ret["stats"][field] = 0
    assert winner["context"]["base"] != splits.binding(ret)
    assert not any(r["player_id"] == ret["player_id"] for r in splits.football(summary,page,boxes,ASOF))

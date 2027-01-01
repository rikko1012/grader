"""Local CBB player boxes only. These are synthetic source records, not a replay."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import time
from types import SimpleNamespace

import history_point
import pytest

from offer_contracts import research_boxes
from sports.new_sports import current_quotes, dfs_history, forecast, history, member, member_research as mr
from sports.new_sports.dfs_history import cbb_blocks

# Run by themselves as soon as the website half is in the tree.
needs_reader = pytest.mark.skipif(importlib.util.find_spec("workspace_newsports") is None or not hasattr(importlib.import_module("workspace_newsports"), "_cbb_dfs_blocks"),
                                  reason="the website reader of dfs_blocks is a separate release")

NOW = datetime(2027, 1, 1, 13, tzinfo=timezone.utc)
AT = NOW.isoformat()
FLAG = "SPORTS_CBB_DFS_BOXES_0101"
SEEN = (NOW - timedelta(seconds=30)).isoformat()
START = (NOW + timedelta(hours=1)).isoformat()
PLAYER = "cbb:espn:61"
EVENT = "cbb:espn:810"


def _boxes(i, blocks):
    # Both teammates played the same game with identical points.
    comp = dict(id=str(800+i if i < 10 else 900+i), date=f"2026-12-{i+11}T02:00:00Z", status={"type": {"completed": True}},
                competitors=[{"team": {"id": "8", "abbreviation": "ABC"}},
                             {"team": {"id": "9", "abbreviation": "XYZ"}}])
    players = [{"athlete": {"id": pid, "displayName": player}, "stats": ["28", "12", str(count)]}
               for pid, player, count in (("61", "Test Guard", blocks), ("62", "Test Center", 7))]
    body = {"header": {"competitions": [comp]}, "boxscore": {"players": [{
        "team": {"abbreviation": "ABC"}, "statistics": [{"keys": ["MIN", "PTS", "BLK"], "athletes": players}]
    }]}}
    return history.espn_box(body, "cbb", f"2026-12-{i+11}T06:00:00Z")


def _build(tmp_path, monkeypatch, *, joined=False, counts=(0, 1, 0, 2), extra=()):
    (tmp_path / "history.db").touch()
    event = dict(id=EVENT, sport="cbb", source="espn", status="scheduled", start=START, observed_at=SEEN,
                 teams=[dict(id="8", aliases=["ABC"]), dict(id="9", aliases=["XYZ"])])
    person = dict(id=PLAYER, name="Test Guard", team_id="8", sport="cbb", source="espn", observed_at=SEEN, role="G")
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([event], [person]))
    games = [g for i, val in enumerate(counts) for g in _boxes(i, val)] + list(extra)
    calls = []

    def read(path, sport, player, limit, *, as_of):
        calls.append((sport, player, as_of))
        return games

    o = dict(sport="cbb", platform="prizepicks", offer_id="91", player="Test Guard", player_id="cbb:prizepicks:99",
             team="ABC", opponent="XYZ", teams=["ABC", "XYZ"], role="G", event_id="cbb:prizepicks:100",
             sides={"over": {}, "under": {}}, variant="standard", stat="points", line=12.5, scope="full_game",
             revision="a"*64, start=START, observed_at=SEEN)
    rid = member.row_id("cbb", o["platform"], o["offer_id"])
    row = member._bare_row("cbb", rid, o, NOW)
    if joined:
        raw = dict(period="full_game", inputs=[
            dict(used_for=["rate"], event_id=g["event_id"], start=g["start"], value=g["stats"]["pts"])
            for g in games if g["player_id"] == PLAYER])
        prior, windows = member.history_of(raw, o["line"])
        row = dict(row_id=rid, offer=o, identity=dict(source="espn", player_id=PLAYER, event_id=EVENT),
                   forecast=dict(id="f1", version="ns-base-3", artifact_sha256="b"*64, forecast_at=SEEN),
                   history=dict(games=prior, windows=windows),
                   join=dict(offer_revision=o["revision"], model_version="ns-base-3", artifact_sha256="b"*64,
                             forecast_receipt_id="f1", quote_fresh=True, forecast_confirmed_at=AT,
                             source_checked_at=SEEN, quote_observed_at=SEEN, evaluated_at=AT, expires_at=START))
    logs = {}
    mr._attach(tmp_path, "cbb", [row], AT, 300_000, 6, read, {}, box_logs=logs)
    assert calls == [("cbb", PLAYER, AT)]
    assert rid in logs
    data = research_boxes.collect("cbb", logs, NOW, time.monotonic() + 1)
    doc = dict(sport="cbb", source=dict(last_success=SEEN), rows=[row], built_at=AT,
               expires_at=(NOW + timedelta(seconds=180)).isoformat())
    return doc, row, logs, data


@pytest.mark.parametrize("joined", [True, False])
def test_same_build_source_to_bound_component(tmp_path, monkeypatch, joined):
    args = _build(tmp_path, monkeypatch, joined=joined)
    doc, row, logs, packed = args
    before = deepcopy(args)
    got = cbb_blocks(*args, now=NOW)
    assert got == dict(player_id=PLAYER, event_id=EVENT, row_id=row["row_id"], revision="a"*64,
                       offer_id=row["row_id"], observed_at=SEEN,
                       stat="blocks", scope="full_game", source="research_boxes", expires_at=doc["expires_at"],
                       point=dict(model="history-p1", n=4, through="2026-12-14",
                                  projection=round(history_point.weighted([2, 0, 1, 0]), 2)))
    assert args == before  # No grades, quote, player, history or packet updates.
    assert cbb_blocks(doc, row, logs, deepcopy(packed), now=NOW) is None
    assert cbb_blocks(doc, row, {}, packed, now=NOW) is None
    assert cbb_blocks(*args, now=NOW + timedelta(seconds=180)) is None
    row["source_lock"] = (NOW + timedelta(seconds=8)).isoformat()
    assert cbb_blocks(*args, now=NOW)["expires_at"] == row["source_lock"]
    assert cbb_blocks(*args, now=NOW + timedelta(seconds=8)) is None


def test_zero_correction_and_missing_are_distinct(tmp_path, monkeypatch):
    past = _boxes(1, 1)[0]
    past["known_at"] = "2026-12-25T01:00:00Z"
    del past["stats"]["blk"]
    assert cbb_blocks(*_build(tmp_path, monkeypatch, counts=(0, 0, 0)), now=NOW)["point"]["projection"] == 0
    assert cbb_blocks(*_build(tmp_path, monkeypatch, counts=(0, 1)), now=NOW) is None
    assert cbb_blocks(*_build(tmp_path, monkeypatch, extra=[past]), now=NOW) is None
    past["known_at"] = START
    assert cbb_blocks(*_build(tmp_path, monkeypatch, extra=[past]), now=NOW)["point"]["n"] == 4


def test_declines_conflicts_and_unverified_games(tmp_path, monkeypatch):
    original = _build(tmp_path, monkeypatch)
    for where, changes in [
        ("row", {"prior_only": True}), ("row", {"unsupported": True}), ("row", {"out": True}),
        ("row", {"inferred_roster": True}), ("offer", {"revision": "new"}), ("offer", {"variant": "demon"}),
        ("offer", {"start": AT}), ("offer", {"status": "withdrawn"}), ("offer", {"stat": "rebounds"}),
        ("offer", {"scope": "first_half"}), ("offer", {"sport": "nba"}), ("offer", {"offer_id": "98"}),
        ("quote", {"missing_reason": "forecast_stale"}), ("quote", {"expires_at": AT}),
        ("proof", {"event_id": "cbb:espn:811"}), ("proof", {"player_id": "cbb:espn:62"}),
        ("proof", {"point": None}), ("source", {"last_success": "2026-12-01T00:00:00Z"}),
        ("game", {"value": 13}), ("game", {"known_at": AT}), ("game", {"player_id": "cbb:espn:62"}),
        ("game", {"event_id": EVENT}), ("game", {"event_id": "cbb:espn:802"}),
        ("context", {"completed": False}), ("context", {"did_not_play": True}),
        ("box", {"min": 0}), ("box", {"blk": True}), ("box", {"blk": -1}),
        ("box", {"blk": 1.5}), ("box", {"blk": float("nan")}), ("box", {"blk": None}),
    ]:
        doc, row, logs, packed = deepcopy(original)
        g = logs[row["row_id"]][1][0]
        dest = dict(row=row, offer=row["offer"], quote=row["quote"], proof=row["research_log"], source=doc["source"],
                    game=g, context=g["context"], box=g["box_stats"])
        dest[where].update(changes)
        assert cbb_blocks(doc, row, logs, packed, now=NOW) is None, (where, changes)


def test_rejects_changed_join_published_value_or_source(tmp_path, monkeypatch):
    original = _build(tmp_path, monkeypatch, joined=True)
    for key, val in [("offer_revision", "other"), ("quote_fresh", False), ("forecast_receipt_id", "f2"),
                     ("expires_at", AT), ("source_checked_at", AT), ("forecast_confirmed_at", START)]:
        args = deepcopy(original)
        args[1]["join"][key] = val
        assert cbb_blocks(*args, now=NOW) is None, key
    original[1]["history"]["games"][0]["value"] = 14
    assert cbb_blocks(*original, now=NOW) is None


def _worker(tmp_path, monkeypatch):
    """Actual member build and research reader, with in-memory source observations."""
    directory = tmp_path / "cbb"
    directory.mkdir()
    _, prepared, logs, _ = _build(directory, monkeypatch, joined=True)
    o = prepared["offer"]
    events, people = mr.discover.load()
    ident = mr.identity.resolve(o, events, people, now=AT)
    inputs = [dict(game, used_for=["rate"], scope="full_game", exposure=28)
              for game in prepared["history"]["games"]]
    quote, digest, _ = forecast.quote_of(o, NOW)
    receipt = dict(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256,
                   availability_mode="observed", evidence="prospective", sport="cbb", platform="prizepicks",
                   offer_id=o["offer_id"], market="points", period="full_game", line=12.5, forecast_at=AT,
                   start_at=START, quote_known_at=SEEN, quote=quote, quote_hash=digest,
                   event_id=EVENT, player_id=PLAYER, identity=ident, status="ok", inputs=inputs,
                   projection=12.1, outcome_probs={"over": .45, "under": .55, "push": 0},
                   captured_at=AT, shadow={"clock": "wall"})
    assert member.join_problem(o, receipt, NOW) is None
    (tmp_path / forecast.DB_NAME).touch()
    monkeypatch.setattr(member, "_ro", lambda path: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(member, "_receipt_cursor", lambda *a: [("nsf-" + "7"*32, json.dumps(receipt))])
    monkeypatch.setattr(member, "source_success", lambda *a: member._instant(SEEN).timestamp())
    calls = []
    games = [g for i, val in enumerate((0, 1, 0, 2)) for g in _boxes(i, val)]

    def read(path, sport, player, limit, *, as_of):
        calls.append((sport, player, as_of))
        return games

    def offers(root, sport, now, counts, feeds, prices):
        feeds["prizepicks"] = dict(state="ok", at=SEEN)
        return [("prizepicks", o)]

    monkeypatch.setattr(member, "read_offers", offers)
    monkeypatch.setattr(mr, "attach", lambda *a, **kw: mr._attach(*a, history=read, **kw))
    env = dict(SCOUT_MEMBER_WORKLOAD="0", SPORTS_CBB_ROTATION="0", SPORTS_CBB_PENDING_LOGS="0")

    def build(**overrides):
        calls.clear()
        doc = member.build(tmp_path, "cbb", now=NOW, env={**env, **overrides})
        assert calls == [("cbb", PLAYER, AT)]
        return doc
    return build


def test_real_worker_adds_only_optional_stat_and_honors_budget(tmp_path, monkeypatch):
    build = _worker(tmp_path, monkeypatch)
    baseline = build(**{FLAG: "0"})
    assert "dfs_blocks" not in baseline and baseline["research_boxes"]
    doc = build()
    rid = doc["rows"][0]["row_id"]
    assert doc["dfs_blocks"]["rows"][rid]["point"]["projection"] == .81
    assert member._size(doc) - member._size(baseline) <= dfs_history.MAX_BYTES
    del doc["dfs_blocks"]
    assert member._canon(doc) == member._canon(baseline)
    assert "dfs_blocks" not in build(SCOUT_RESEARCH_1220="0")
    monkeypatch.setattr(research_boxes, "collect", lambda *a: {})
    assert build() == build(**{FLAG: "0"})


def test_deadline_canonical_link_conflict_and_size_guards(tmp_path, monkeypatch):
    doc, row, logs, boxes = _build(tmp_path, monkeypatch)
    doc.update(feeds={"prizepicks": {"state": "ok"}}, research_boxes=boxes)
    publish = lambda limit=member.MAX_BYTES, stop=1: dfs_history.publish(
        doc, logs, NOW, limit, member._size, deadline=time.perf_counter() + stop)
    publish()
    assert "dfs_blocks" not in doc  # Provider-only link cannot be used by the member.
    row["link"] = {"player_id": PLAYER, "event_id": EVENT}
    publish(stop=-1)
    assert "dfs_blocks" not in doc
    publish(limit=member._size(doc) + 180)
    assert "dfs_blocks" not in doc
    publish()
    assert doc.pop("dfs_blocks")["rows"][row["row_id"]]["point"]["n"] == 4
    doc["rows"].append(deepcopy(row))
    publish()
    assert "dfs_blocks" not in doc


def test_caps_priority_and_late_incompatible_sibling(tmp_path, monkeypatch):
    doc, row, original, _ = _build(tmp_path, monkeypatch, joined=True, counts=(2, 0, 1, 0)*5)
    doc.update(feeds={"prizepicks": {"state": "ok"}}, rows=[])
    logs = {}
    for i in range(22):
        r = deepcopy(row)
        p = r["identity"]["player_id"] = f"cbb:espn:{600+i if i < 21 else 600}"
        r["offer"]["offer_id"] = str(i + 100)
        rid = r["row_id"] = member.row_id("cbb", "prizepicks", str(i+100))
        key, games = deepcopy(original[row["row_id"]])
        key[1] = p
        if i == 21:
            games[0]["box_stats"]["blk"] = 3  # Same athlete as first anchor, incompatible totals.
        logs[rid] = (key, games)
        doc["rows"].append(r)
        if i == 20:  # Last distinct athlete has all four other scoring inputs.
            for stat in ("rebounds", "assists", "turnovers", "steals"):
                doc["rows"].append(dict(r, row_id=stat, offer=dict(r["offer"], stat=stat)))
    doc["research_boxes"] = research_boxes.collect("cbb", logs, NOW, time.monotonic() + 1)
    old = member._size(doc)
    dfs_history.publish(doc, logs, NOW, member.MAX_BYTES, member._size, deadline=time.perf_counter()+1)
    items = list(doc["dfs_blocks"]["rows"].values())
    assert len(items) == dfs_history.MAX_INPUTS
    assert member._size(doc) - old <= dfs_history.MAX_BYTES
    assert items[0]["player_id"] == "cbb:espn:620"
    assert all(x["player_id"] != "cbb:espn:600" for x in items)


@needs_reader
def test_worker_to_member_exact_delivery_and_rollback(tmp_path, monkeypatch):
    import workspace_api
    import workspace_newsports as web
    doc = _worker(tmp_path, monkeypatch)()
    rid = doc["rows"][0]["row_id"]
    monkeypatch.setattr(current_quotes, "current", lambda *a: doc)
    monkeypatch.setattr(member, "_BOARD", {})
    env = {member.switch_name("cbb"): "1"}

    def upstream(**kwargs):
        status, data = member.board(tmp_path, "cbb", env={**env, **kwargs}, now=NOW)
        assert status == 200
        return json.loads(data)

    raw = upstream()
    assert raw["dfs_blocks"] == doc["dfs_blocks"]
    assert "dfs_blocks" not in upstream(**{FLAG: "0"})
    assert "dfs_blocks" not in upstream(SCOUT_RESEARCH_1220="0")
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(web, "time", SimpleNamespace(time=NOW.timestamp))
    monkeypatch.setattr(workspace_api, "pools_due", lambda: None)
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    calls = []

    def output(data):
        def serve(_, path, query, **kw):
            calls.append(path)
            return deepcopy(data), None
        calls.clear()
        monkeypatch.setattr(web.remote, "call", serve)
        status, body = web._build(None, "cbb")
        assert status == 200 and calls == ["/api/sports/newsports/board"]
        return json.loads(body)["records"][0]

    rec = output(raw)
    b = rec.pop("dfs_blocks")
    assert b["row_id"] == b["offer_id"] == rid == rec["offer"]["offer_id"]
    assert b["observed_at"] == rec["offer"]["seen_at"] == SEEN
    assert b["player_id"] == rec["player"]["id"] == PLAYER and b["event_id"] == rec["event"]["id"] == EVENT
    assert b["point"]["projection"] == .81 and b["expires_at"] == doc["expires_at"]
    monkeypatch.setenv(FLAG, "0")
    assert output(raw) == rec
    monkeypatch.setenv(FLAG, "1")
    for key in ("research_boxes", "dfs_blocks"):
        broken = deepcopy(raw)
        broken.pop(key)
        assert output(broken) == rec
    for key, value in (("observed_at", AT), ("revision", "other"), ("offer_id", "wrong"),
                       ("player_id", "cbb:espn:62"), ("event_id", "cbb:espn:811"),
                       ("expires_at", AT), ("expires_at", START), ("point", dict(b["point"], projection=6))):
        broken = deepcopy(raw)
        broken["dfs_blocks"]["rows"][rid][key] = value
        assert output(broken) == rec
    broken = deepcopy(raw)
    broken["dfs_blocks"]["built_at"] = SEEN
    assert output(broken) == rec
    renewed = current_quotes._combine("cbb", doc, doc, {
        "prizepicks": (NOW, {rid: dict(doc["rows"][0]["offer"], observed_at=AT)})}, NOW)
    assert renewed["rows"][0]["offer"]["observed_at"] == AT and "dfs_blocks" not in renewed
    assert doc["dfs_blocks"] == raw["dfs_blocks"]


@needs_reader
def test_optional_time_crossing_keeps_points_with_one_conditional_read(tmp_path, monkeypatch):
    import workspace_api
    import workspace_newsports as web
    monkeypatch.setattr(web, "_SNAP", {})
    clock = [NOW.timestamp()]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(workspace_api, "pools_due", lambda: None)
    monkeypatch.setattr(web.remote, "same_on", lambda: True)
    monkeypatch.setenv("SCOUT_NS_RESEARCH_SYNC_1228", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv(FLAG, "1")
    doc = _worker(tmp_path, monkeypatch)()
    rid = doc["rows"][0]["row_id"]
    wire = doc["dfs_blocks"]["rows"][rid]
    wire["expires_at"] = (NOW + timedelta(seconds=10)).isoformat()
    calls = []

    def fetch(_, path, query, **kwargs):
        calls.append(kwargs)
        if kwargs:
            clock[0] = NOW.timestamp() + 10
            return web.remote._NOT_MODIFIED, '"stable"'
        return deepcopy(doc), '"stable"'

    monkeypatch.setattr(web.remote, "call", fetch)
    snap = lambda: web._SNAP["cbb"]
    _, body = web._build(None, "cbb")
    before = snap()
    raw = json.loads(body)
    assert raw["records"][0].pop("dfs_blocks") == wire
    clock[0] += 9
    status, after = web._build(None, "cbb")
    assert status == 200 and json.loads(after) == raw
    assert calls == [{}, {"etag": '"stable"'}]
    assert snap()["hold_rev"] > before["hold_rev"]
    assert snap()["price_due"] == before["price_due"]
    assert snap()["etag"] == before["etag"]
    assert json.loads(before["body"])["records"][0]["dfs_blocks"] == wire
    assert web._build(None, "cbb") == (200, after)
    assert calls[-1] == {"etag": '"stable"'} and len(calls) == 3

"""Reproduce a 10.79 s schedule replacement inside the CFB member build."""
import json
from datetime import datetime, timedelta

import pytest

from sports.new_sports import discover, member, member_research, price_options
from sports.tests.test_cfb_usage_1217 import build as game, enable_usage, T, stamp
from sports.tests.test_cfb_pp_history_1226 import ASOF, AT, NEXT, EID, PID, boxes, offer, wire


def wall(monkeypatch, cutoff, later=40):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (cutoff + timedelta(seconds=later)).astimezone(tz)
    monkeypatch.setattr(discover, "datetime", Clock)


@pytest.mark.parametrize("enabled", [True, False])
def test_primary_history_survives_equivalent_schedule_refresh(tmp_path, monkeypatch, enabled):
    wall(monkeypatch, T)
    monkeypatch.setenv("SPORTS_CFB_CALENDAR_PIN_1228", str(int(enabled)))
    # Every quote and final was already available. The team schedule is rewritten
    # after the cutoff but before member_research opens the source.
    enable_usage(monkeypatch)
    before = member_research.attach
    path = tmp_path / "cfb" / "calendar" / "today.json"
    def replace(*args, **kw):
        doc = json.loads(path.read_bytes())
        when = (T + timedelta(seconds=10.792274)).isoformat()
        doc['observed_at'] = when
        for e in doc["events"]:
            e["observed_at"] = when
        path.write_text(json.dumps(doc))
        return before(*args, **kw)
    monkeypatch.setattr(member_research, 'attach', replace)
    result, _ = game(tmp_path, monkeypatch)
    assert bool(result["rows"][0].get("research_log", {}).get("games")) is enabled
    # Later calls must not inherit our copy, even with exactly the same clock.
    assert not discover.load(tmp_path / "cfb", stamp(0))[0]
    assert not member.build(tmp_path, "cfb", now=T)["rows"][0].get("research_log")


NOW = datetime.fromisoformat(ASOF)


def page(at, air=50):
    return dict(observed_at=at, events=[
        dict(sport="cfb", id=EID, source="espn", observed_at=at, start=NEXT, status="scheduled",
             context={"air": air}, teams=[dict(id="1", aliases=["AAA"]), dict(id="2", aliases=["BBB"])])])


def setup(tmp_path, monkeypatch, age=3600, offset=10.792274):
    wall(monkeypatch, NOW, later=max(20, offset))
    root = tmp_path / "cfb"
    path = root / "calendar" / "day.json"
    path.parent.mkdir(parents=True)
    (root / "history.db").touch()
    (root / "rosters").mkdir()
    player = dict(sport="cfb", id=PID, name="Example", team_id="1", observed_at=AT, role="WR")
    (root / "rosters" / "1.json").write_text(json.dumps(dict(observed_at=AT, players=[player])))
    first = page((NOW - timedelta(seconds=age)).isoformat())
    path.write_text(json.dumps(first))
    pages = discover.pin_cfb(root, NOW)
    second = page((NOW + timedelta(seconds=offset)).isoformat(), air=80)
    path.write_text(json.dumps(second))
    return root, path, pages, second


def test_same_calendar_for_direct_and_ladder_uses_only_earlier_context(tmp_path, monkeypatch):
    root, _, pages, _ = setup(tmp_path, monkeypatch)
    assert not discover.load(root, ASOF)[0]
    assert discover.load(root, ASOF, cfb_pages=pages)[0] == page(AT)["events"]
    o = offer()
    choices = [["demon", .5, 1]]
    bare = [wire.pack(o), [wire.seal(o, choices), choices], None]
    block = dict(seen=ASOF, platform="prizepicks", sport="cfb", other=[bare], main={})
    def attach(*args, **options):
        assert options.get("cfb_pages") is pages and 0 < args[-1] <= 3
        return member_research._attach(*args, lambda *a, **kw: boxes(), **options)
    monkeypatch.setattr(member_research, "attach", attach)
    doc = dict(sport="cfb", rows=[], counts={}, feeds={"prizepicks":{"state":"ok", "at":ASOF}})
    price_options.attach(doc, {"prizepicks":block}, NOW, 100000, directory=root, seconds=4, cfb_pages=pages)
    assert doc["counts"]["cfb_pp_logs"] == 1
    item = doc["research_prices"]["prizepicks"]["other"][0]
    assert item[:2] == bare[:2]
    unpacked, _ = wire.extra("cfb", ASOF, item, NOW.timestamp())
    assert len(unpacked["research_log"]["games"]) == 20
    assert set(unpacked).isdisjoint({"forecast", "join", "grade", "meetings", "units"})


@pytest.mark.parametrize("problem", [
    "start", "removed", "team", "alias", "postponed", "missing", "malformed", "id",
    "source", "sport", "date", "duplicate", "started", "added", "tail", "absent", "scorer",
])
def test_withdrawals_and_ambiguous_events_invalidate_both_passes(tmp_path, monkeypatch, problem):
    root, path, pages, replacement = setup(tmp_path, monkeypatch)
    event = replacement["events"][0]
    if problem == "start":
        event["start"] = (datetime.fromisoformat(NEXT) + timedelta(seconds=1)).isoformat()
    elif problem == "removed":
        replacement["events"].clear()
    elif problem == "team":
        event["teams"][1]["id"] = "9"
    elif problem == "alias":
        event["teams"][0]["aliases"].append("AKA")
    elif problem == "postponed":
        event["status"] = "postponed"
    elif problem == "id":
        event["id"] = "cfb:espn:80"
    elif problem == "source":
        event["source"] = "other"
    elif problem == "sport":
        event["sport"] = "nfl"
    elif problem == "date":
        event["observed_at"] = AT
    elif problem == "duplicate":
        replacement["events"].append(event.copy())
    elif problem == "started":
        event["start"] = ASOF
    elif problem == "added":
        replacement["events"].append(dict(event, id="cfb:espn:32"))
    elif problem == "tail":
        replacement["scorer_tail"] = {EID: "cfb:prizepicks:8"}
    elif problem == "scorer":
        event["scorer"] = "other"
    elif problem == "absent":
        replacement = page(ASOF)
        replacement["events"] = []
    if problem == "missing":
        path.rename(path.with_suffix(".tmp"))
    else:
        path.write_text("!" if problem == "malformed" else json.dumps(replacement))
    assert not discover.load(root, ASOF, cfb_pages=pages)[0]
    assert not pages
    path.write_text(json.dumps(page((NOW + timedelta(seconds=15)).isoformat())))
    assert not discover.load(root, ASOF, cfb_pages=pages)[0]


@pytest.mark.parametrize(("age", "offset", "allow"), [
    (21540, 60, True), (21541, 60, False), (21601, 1, False), (-1, 15, False),
    (0, 60, True), (0, 60.001, False), (1, 0.001, True),
])
def test_pin_window_is_bounded_by_both_clocks(tmp_path, monkeypatch, age, offset, allow):
    root, _, pages, _ = setup(tmp_path, monkeypatch, age=age, offset=offset)
    assert bool(discover.load(root, ASOF, cfb_pages=pages)[0]) is allow


@pytest.mark.parametrize("problem", ["early", "different_build", "roster"])
def test_future_documents_never_supply_facts(tmp_path, monkeypatch, problem):
    root, _, pages, later = setup(tmp_path, monkeypatch)
    at = ASOF
    if problem == "early":
        wall(monkeypatch, NOW, later=10)
    elif problem == "different_build":
        at = (NOW + timedelta(seconds=1)).isoformat()
    else:
        path = root / "rosters" / "1.json"
        data = json.loads(path.read_bytes())
        data["observed_at"] = data["players"][0]["observed_at"] = later["observed_at"]
        path.write_text(json.dumps(data))
    events, players = discover.load(root, at, cfb_pages=pages)
    assert bool(events) == (problem == "roster")
    assert not players


@pytest.mark.parametrize("age,offset", [(21585, 10), (60, 10)])
def test_read_time_expiry_or_kickoff_invalidates_pin(tmp_path, monkeypatch, age, offset):
    root, path, pages, later = setup(tmp_path, monkeypatch, age=age, offset=offset)
    if age == 60:
        first = page((NOW - timedelta(seconds=age)).isoformat())
        first["events"][0]["start"] = later["events"][0]["start"] = (NOW + timedelta(seconds=15)).isoformat()
        path.write_text(json.dumps(first))
        pages = discover.pin_cfb(root, NOW)
        path.write_text(json.dumps(later))
    wall(monkeypatch, NOW, later=23)
    assert not discover.load(root, ASOF, cfb_pages=pages)[0]


def test_same_game_on_second_future_date_vetoes_original(tmp_path, monkeypatch):
    root, path, pages, later = setup(tmp_path, monkeypatch)
    later["events"][0]["start"] = (datetime.fromisoformat(NEXT) + timedelta(days=1)).isoformat()
    path.with_name("other.json").write_text(json.dumps(later))
    assert not discover.load(root, ASOF, cfb_pages=pages)[0]


def test_pin_budget_excludes_large_files_and_other_sports(tmp_path):
    root = tmp_path / "cfb"
    folder = root / "calendar"
    folder.mkdir(parents=True)
    for k in range(20):
        (folder / f"{k:02}.json").write_bytes(b"x" * 65536)
    (folder / "20.json").write_bytes(b"x" * 65537)
    pages = discover.pin_cfb(root, NOW)
    assert set(p.name for p in pages) == {f"{i}.json" for i in range(16, 20)}
    assert sum(len(item[1]) for item in pages.values()) == 256 * 1024
    root.rename(tmp_path / "cbb")
    assert not discover.pin_cfb(tmp_path / "cbb", NOW)

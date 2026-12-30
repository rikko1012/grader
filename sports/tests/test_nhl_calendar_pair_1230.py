"""The price pass may cross one clock-only NHL schedule refresh on a two-day slate."""
from datetime import timedelta
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, member, member_research, store
from sports.tests.test_nhl_calendar_window_1229 import (
    NOW, QUOTED, details, fixture, item, offer, page, rows,
)


def at(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def second_day(path, roster, before):
    other = path.with_name((NOW.date() + timedelta(days=1)).isoformat() + ".json")
    data = page(before)
    data["events"][0].update(id="nhl:nhl:902", start=at(46 * 3600),
                             teams=[dict(id=3, aliases=["CCC"]), dict(id=4, aliases=["DDD"])])
    other.write_text(json.dumps(data))
    club = json.loads(roster.read_text())
    club["players"][0].update(id="nhl:nhl:3", team_id=3, name="Other Player")
    roster.with_name("3.json").write_text(json.dumps(club))
    return other


def refresh(path, seconds=6):
    data = json.loads(path.read_text())
    data["observed_at"] = at(seconds)
    for event in data["events"]:
        event["observed_at"] = at(seconds)
    path.write_text(json.dumps(data))


def test_clock_only_refresh_between_standard_and_pp_read_preserves_both_dates(tmp_path, monkeypatch):
    root, path, roster, before = fixture(tmp_path, monkeypatch)
    second_day(path, roster, before)
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 80)
    boxes, splits = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", splits)
    base = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    first = [offer("goals", scope="full_game", offer_id="8140"), offer("goals", offer_id="8141")]
    second = [dict(o, event_id="nhl:prizepicks:902", player_id="nhl:prizepicks:425", player="Other Player",
                   offer_id=str(8150 + i), team="CCC", opponent="DDD", teams=["CCC", "DDD"], team_name="Charlie",
                   opponent_name="Delta", start=at(46 * 3600), match="CCC @ DDD") for i, o in enumerate(first)]
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(o) for o in first + second])
    source = dict(sport="nhl", platform=wire.PP, offers=[base], built_at=QUOTED, research_prices=panel)
    (root / "offers.json").write_text(json.dumps(source))
    original = member_research.attach

    def build(pin, race):
        path.write_text(json.dumps(page(before)))

        def attach(*args, **kwargs):
            if race and kwargs.get("nhl_prices"):
                refresh(path)
            return original(*args, **kwargs)

        with monkeypatch.context() as exchange:
            exchange.setenv("SPORTS_NHL_CALENDAR_PIN_1229", str(int(pin)))
            exchange.setattr(member_research, "attach", attach)
            return member.build(tmp_path, "nhl", now=NOW)

    reference = build(False, False)
    rejected = build(False, True)
    restored = build(True, True)
    assert [r.get("research_log", {}).get("event_id") for r in rows(rejected)] == [None, None, "nhl:nhl:902", "nhl:nhl:902"]
    assert [r["research_log"]["event_id"] for r in rows(reference)] == ["nhl:nhl:900"] * 2 + ["nhl:nhl:902"] * 2
    assert "research_log" in reference["rows"][0]
    assert restored["rows"] == reference["rows"] == rejected["rows"]
    assert restored["research_prices"] == reference["research_prices"]
    assert restored["counts"]["nhl_pp_sent_logs"] == 4
    assert restored["counts"]["nhl_pp_1p_sent_logs"] == 2


@pytest.mark.parametrize("which", [0, 1])
def test_both_calendar_orders_keep_original_sources_and_exclude_new_rosters(tmp_path, monkeypatch, which):
    root, path, roster, earlier = fixture(tmp_path, monkeypatch)
    other = second_day(path, roster, earlier)
    cutoff = NOW.isoformat()
    old = discover.load(root, cutoff)
    pages = discover.pin_nhl(root, NOW)
    refresh((path, other)[which])
    assert discover.load(root, cutoff, nhl_pages=pages) == old
    data = json.loads(roster.read_text())
    data["observed_at"] = data["players"][0]["observed_at"] = at(8)
    roster.write_text(json.dumps(data))
    assert discover.load(root, cutoff, nhl_pages=pages) == (old[0], old[1][1:])


@pytest.mark.parametrize("fault", [
    "same_event", "shared_club", "shared_alias", "empty_alias", "invalid_club", "duplicate", "conflicting_player",
    "second_refresh", "other_changed", "unpinned", "extra_day", "other_kickoff", "stale", "changed_schedule",
    "relisted", "future_copy", "bad_event_id", "extra_field", "derived_alias", "other_event_clock", "bad_status",
])
def test_conflicts_keep_only_the_ordinary_calendar_and_revoke_the_pin(tmp_path, monkeypatch, fault):
    root, path, roster, earlier = fixture(tmp_path, monkeypatch)
    other = second_day(path, roster, at(-21590) if fault == "stale" else earlier)
    data = json.loads(other.read_text())
    event = data["events"][0]
    if fault == "same_event":
        event["id"] = "nhl:nhl:900"
    if fault == "bad_event_id":
        event["id"] = "nhl:nhl:0900"
    if fault == "extra_field":
        data["other"] = 1
    if fault == "other_event_clock":
        event["observed_at"] = at(-1)
    if fault == "bad_status":
        event["status"] = "cancelled"
    if fault == "shared_club":
        event["teams"][0]["id"] = "1"
    if fault == "shared_alias":
        event["teams"][0]["aliases"].append("A A-A")
    if fault == "derived_alias":
        prior = page(earlier)
        prior["events"][0]["teams"][0]["aliases"].append("TB")
        path.write_text(json.dumps(prior))
        event["teams"][0].update(id=14, aliases=["TBL"])
    if fault == "empty_alias":
        event["teams"][0]["aliases"] = []
    if fault == "invalid_club":
        event["teams"][0]["id"] = "0"
    if fault == "duplicate":
        data["events"].append(event)
    if fault == "other_kickoff":
        event["start"] = at(16)
    if fault == "conflicting_player":
        club = json.loads(roster.read_text())
        club["players"][0]["team_id"] = 3
        roster.with_name("3.json").write_text(json.dumps(club))
    other.write_text(json.dumps(data))
    if fault == "extra_day":
        path.with_name("2025-12-10.json").write_text(json.dumps(data))
    pages = discover.pin_nhl(root, NOW)
    refresh(path)
    if fault == "second_refresh":
        refresh(other, 7)
    if fault == "other_changed":
        refresh(other, -2)
    if fault == "unpinned":
        pages.pop(other)
    if fault == "changed_schedule":
        newer = page(at(6))
        newer["events"][0]["start"] = at(3600)
        path.write_text(json.dumps(newer))
    if fault == "future_copy":
        path.with_name("other.json").write_text(path.read_text())
    if fault == "relisted":
        path.unlink()
        discover.load(root, NOW.isoformat(), nhl_pages=pages)
        path.write_text(json.dumps(page(at(6))))
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == discover.load(root, NOW.isoformat())
    assert path not in pages
    other.write_text(json.dumps(data))
    path.write_text(json.dumps(page(at(7))))
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == discover.load(root, NOW.isoformat())

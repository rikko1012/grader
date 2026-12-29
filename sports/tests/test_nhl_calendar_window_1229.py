"""The NHL collector can replace a schedule between the member cutoff and both history passes."""
from datetime import datetime, timedelta
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, member, store
from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_period_research_1226 import NOW, QUOTED, NEXT, item, offer, rows


def page(at):
    event = dict(sport="nhl", source="nhl", id="nhl:nhl:900", status="scheduled", start=NEXT,
                 observed_at=at, context={"game_type": 2}, teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    return dict(observed_at=at, events=[event])


def clock(monkeypatch, seconds=16):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(seconds=seconds)).astimezone(tz)
    monkeypatch.setattr(discover, "datetime", Clock)


def fixture(tmp_path, monkeypatch, age=600):
    clock(monkeypatch)
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES", "SPORTS_NHL_CALENDAR_PIN_1229"):
        monkeypatch.setenv(name, "1")
    root = tmp_path / "nhl"
    path = root / "calendar" / (NOW.date().isoformat() + ".json")
    path.parent.mkdir(parents=True)
    before = (NOW - timedelta(seconds=age)).isoformat()
    path.write_text(json.dumps(page(before)))
    roster = root / "rosters" / "1.json"
    roster.parent.mkdir()
    player = dict(sport="nhl", id="nhl:nhl:4", name="Fixture Player", team_id=1, observed_at=before, role="D")
    roster.write_text(json.dumps(dict(observed_at=before, players=[player])))
    return root, path, roster, before


@pytest.mark.parametrize("delay", [4.2, 5.9])
def test_both_member_reads_use_only_the_original_history(tmp_path, monkeypatch, delay):
    root, path, _, before = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 80)
    boxes, splits = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", splits)
    base = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(offer())])
    source = dict(sport="nhl", platform=wire.PP, offers=[base], built_at=QUOTED, research_prices=panel)
    (root / "offers.json").write_text(json.dumps(source))

    def build(pin, race):
        monkeypatch.setenv("SPORTS_NHL_CALENDAR_PIN_1229", str(int(pin)))
        path.write_text(json.dumps(page(before)))
        original = member.read_offers

        def read(*args):
            data = original(*args)
            if race:
                path.write_text(json.dumps(page((NOW + timedelta(seconds=delay)).isoformat())))
            return data

        with monkeypatch.context() as exchange:
            exchange.setattr(member, "read_offers", read)
            return member.build(tmp_path, "nhl", now=NOW)

    reference = build(False, False)
    rejected = build(False, True)
    restored = build(True, True)
    assert reference["counts"]["nhl_pp_1p_sent_logs"] == 1
    assert rejected["counts"]["nhl_pp_1p_attempted"] == 0
    assert "research_log" in reference["rows"][0] and "research_log" not in rejected["rows"][0]
    assert restored["rows"] == reference["rows"]
    assert restored["research_prices"] == reference["research_prices"]
    assert restored["counts"]["nhl_pp_1p_sent_logs"] == restored["counts"]["nhl_pp_1p_attempted"] == 1
    row, = rows(restored)
    assert "forecast" not in row and "point" not in row["research_log"]
    assert row["quote"]["evaluated_at"] == NOW.isoformat()
    assert row["offer"]["observed_at"] == QUOTED
    assert row["period_until"] == NOW.timestamp() + wire.ANALYSIS_LIFE


@pytest.mark.parametrize("change", ["withdrawn", "empty", "unreadable", "added", "duplicate", "id", "event_stamp",
                                    "start", "club", "team_order", "alias", "context", "sport", "status", "source",
                                    "cross_day", "wrong_wall", "future", "other_cutoff", "expired", "unknown_clock",
                                    "at_kickoff", "malformed_team", "extra_field", "unrelated_date"])
def test_later_page_can_only_veto(tmp_path, monkeypatch, change):
    root, path, roster, earlier = fixture(tmp_path, monkeypatch, age=21590 if change == "expired" else 300)
    prior = page(earlier)
    current = page((NOW + timedelta(seconds=6)).isoformat())
    if change == "at_kickoff":
        for p in prior, current:
            p["events"][0]["start"] = (NOW + timedelta(seconds=16)).isoformat()
    elif change == "malformed_team":
        for p in prior, current:
            p["events"][0]["teams"][1]["id"] = 1
    elif change == "unknown_clock":
        prior["observed_at"] = prior["events"][0]["observed_at"] = earlier[:-6]
    path.write_text(json.dumps(prior))
    pages = discover.pin_nhl(root, NOW)
    assert path in pages
    target = current["events"][0]
    if change == "cross_day":
        other = path.with_name("other.json")
        other.write_text(json.dumps(current))
    if change == "unrelated_date":
        other = path.with_name("other.json")
        other.write_text(json.dumps(dict(prior, events=[dict(prior["events"][0], id="nhl:nhl:901")])))
    if change == "empty":
        current["events"] = []
    if change == "duplicate":
        current["events"].append(target)
    if change == "added":
        current["events"].append(dict(target, id="nhl:nhl:901"))
    if change == "event_stamp":
        target["observed_at"] = earlier
    if change == "start":
        target["start"] = (NOW + timedelta(minutes=30)).isoformat()
    if change == "club":
        target["teams"][0]["id"] = 8
    if change == "team_order":
        target["teams"].reverse()
    if change == "alias":
        target["teams"][0]["aliases"].append("alt")
    if change == "context":
        target["context"]["game_type"] = 3
    if change == "extra_field":
        current["extra"] = 1
    if change in ("sport", "source", "id", "status"):
        target[change] = "changed"
    if change == "wrong_wall":
        clock(monkeypatch, 61)
    if change == "future":
        clock(monkeypatch, 5)
    when = NOW + timedelta(seconds=1) if change == "other_cutoff" else NOW
    path.write_text(json.dumps(current))
    if change == "withdrawn":
        path.unlink()
    if change == "unreadable":
        path.write_text("{")
    actual = discover.load(root, when.isoformat(), nhl_pages=pages)
    assert actual == discover.load(root, when.isoformat())
    assert path not in pages
    # A withdrawal or contradiction on the first pass also vetoes a later, matching rewrite.
    path.write_text(json.dumps(page((NOW + timedelta(seconds=7)).isoformat())))
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == discover.load(root, NOW.isoformat())


def test_clock_only_rewrite_does_not_import_future_roster_or_move_original_stamp(tmp_path, monkeypatch):
    root, path, roster, earlier = fixture(tmp_path, monkeypatch)
    before = discover.load(root, NOW.isoformat())
    pages = discover.pin_nhl(root, NOW)
    later = (NOW + timedelta(seconds=6)).isoformat()
    path.write_text(json.dumps(page(later)))
    assert discover.load(root, NOW.isoformat()) == ([], [])
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == before
    assert before[0] == page(earlier)["events"]
    newer = json.loads(roster.read_text())
    newer["observed_at"] = newer["players"][0]["observed_at"] = later
    roster.write_text(json.dumps(newer))
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == (before[0], [])


def test_no_reuse_across_builds_and_small_bounded_calendar_only(tmp_path, monkeypatch):
    root, path, _, earlier = fixture(tmp_path, monkeypatch)
    pages = discover.pin_nhl(root, NOW)
    path.write_text(json.dumps(page((NOW + timedelta(seconds=6)).isoformat())))
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages)[0] == page(earlier)["events"]
    fresh = discover.pin_nhl(root, NOW)
    assert discover.load(root, NOW.isoformat(), nhl_pages=fresh) == ([], [])
    assert discover.pin_nhl(tmp_path / "cfb", NOW) == {}
    path.write_bytes(b"x" * 65537)
    assert discover.pin_nhl(root, NOW) == {}

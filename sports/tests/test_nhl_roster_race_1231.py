"""An official NHL roster may be refreshed while a member board reads offers."""
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from sports.new_sports import discover, member
from sports.tests.test_nhl_roster_confirm_1231 import advance, setup_pair
from sports.tests.test_nhl_calendar_window_1229 import NOW, clock, rows


SWITCH = "SPORTS_NHL_ROSTER_START_1231"


@pytest.fixture(autouse=True)
def opening_clock(monkeypatch):
    # Only the optional, local 25 ms pin depends on this clock. Its exhaustion
    # is tested with a controlled slow read below. Leave the worker clocks real.
    monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda: 100.0))
    monkeypatch.setenv(SWITCH, "1")


def opponent(club, source, *, pid="nhl:nhl:9"):
    other = json.loads(json.dumps(source))
    other["team"] = dict(id=2, aliases=["BBB"])
    other["players"][0].update(id=pid, team_id=2, name="Other Skater")
    club.with_name("2.json").write_text(json.dumps(other))
    return other


def board(tmp_path, monkeypatch, change=None, *, age=600, active=True):
    root, day, club, source = setup_pair(tmp_path, monkeypatch, age)
    opponent(club, source)
    ordinary = member.read_offers
    def read(*args):
        if change:
            change(day, club, advance(source, 5))
        return ordinary(*args)
    with monkeypatch.context() as patch:
        patch.setenv(SWITCH, str(int(active)))
        patch.setattr(member, "read_offers", read)
        return member.build(tmp_path, "nhl", now=NOW)


def test_refresh_before_either_lookup_reproves_both_without_changing_a_quote(tmp_path, monkeypatch):
    def rewrite(day, club, doc):
        club.write_text(json.dumps(doc))
    normal = board(tmp_path / "normal", monkeypatch)
    lost = board(tmp_path / "loss", monkeypatch, rewrite, active=False)
    restored = board(tmp_path / "fixed", monkeypatch, rewrite)
    assert not any(r.get("research_log") for r in rows(lost))
    assert len([r for r in rows(normal) if r.get("research_log")]) == 2
    assert normal["rows"] == restored["rows"] != lost["rows"]
    assert normal["research_prices"] == restored["research_prices"]
    assert restored["counts"]["nhl_early_rosters_confirmed"] == 1
    assert restored["counts"]["nhl_pp_rosters_confirmed"] == 1


@pytest.mark.parametrize("reason", [
    "alias", "role", "team", "addition", "duplicate", "clock", "context", "removed", "team transfer",
    "date changed", "new opposing team", "malformed", "aged out", "stale", "future", "slow", "withdrawn",
])
def test_never_accept_new_facts_or_changes(tmp_path, monkeypatch, reason):
    def change(day, club, doc):
        row = doc["players"][0]
        if reason == "alias":
            row["aliases"] = ["different"]
        if reason == "role":
            row["role"] = "R"
        if reason == "team":
            doc["team"]["aliases"] = ["XXX"]
        if reason == "addition":
            doc["players"].append(dict(row, id="nhl:nhl:5678"))
        if reason == "duplicate":
            doc["players"].append(dict(row))
        if reason == "clock":
            row["observed_at"] = NOW.isoformat()
        if reason == "context":
            row["context"]["jersey"] = 8
        if reason == "removed":
            doc["players"] = []
        if reason == "team transfer":
            transfer = json.loads(json.dumps(doc))
            transfer["team"]["id"] = transfer["players"][0]["team_id"] = 2
            club.with_name("2.json").write_text(json.dumps(transfer))
        if reason in ("date changed", "new opposing team"):
            schedule = json.loads(day.read_text())
            if reason == "date changed":
                schedule["events"][0]["start"] = (NOW + timedelta(minutes=90)).isoformat()
            else:
                schedule["events"][0]["teams"][1]["id"] = 3
            day.write_text(json.dumps(schedule))
        if reason == "future":
            clock(monkeypatch, 3)
        if reason == "slow":
            clock(monkeypatch, 61)
        if reason == "withdrawn":
            return club.unlink()
        if reason == "malformed":
            return club.write_text(json.dumps(doc).replace('"role": "D"', '"role": "G","role": "D"'))
        club.write_text(json.dumps(doc))
    current = board(tmp_path, monkeypatch, change, age={"aged out": 21590, "stale": 21601}.get(reason, 600))
    assert not current["counts"].get("nhl_early_rosters_confirmed")
    assert not current["counts"].get("nhl_pp_rosters_confirmed")
    assert not current["counts"].get("history_read_errors")
    assert not any(r.get("research_log") for r in current["rows"])
    assert not any(r.get("research_log") for r in rows(current))


def test_cannot_reuse_a_pin_after_a_missing_read_or_in_a_later_build(tmp_path, monkeypatch):
    root, _, roster, source = setup_pair(tmp_path, monkeypatch)
    opponent(roster, source)
    monkeypatch.setenv(SWITCH, "1")
    pin = discover.pin_nhl(root, NOW)
    assert pin.early
    roster.unlink()
    def still_missing(pages):
        players = discover.load(root, NOW.isoformat(), nhl_pages=pages, nhl_price_pass=False)[1]
        assert [p["id"] for p in players] == ["nhl:nhl:9"]
    still_missing(pin)
    assert not pin.early
    roster.write_text(json.dumps(advance(source)))
    still_missing(pin)
    still_missing(discover.pin_nhl(root, NOW))


@pytest.mark.parametrize("case", ["withdrawn", "duplicate cleared", "malformed transfer", "unreadable at opening",
                                  "missing at opening", "too large", "extra key"])
def test_conflict_or_partial_snapshot_vetoes_both_optional_recoveries(tmp_path, monkeypatch, case):
    root, _, club, source = setup_pair(tmp_path, monkeypatch)
    path = club.with_name("2.json")
    second = opponent(club, source, pid=source["players"][0]["id"] if case == "duplicate cleared" else "nhl:nhl:9")
    if case == "unreadable at opening":
        path.write_text("{")
    elif case == "missing at opening":
        path.unlink()
    elif case == "too large":
        path.write_text(json.dumps(second) + " " * 32768)
    elif case == "extra key":
        path.write_text(json.dumps(dict(second, extra=1)))
    read = member.read_offers
    def refresh(*args):
        club.write_text(json.dumps(advance(source, 5)))
        if case == "withdrawn":
            path.unlink()
        elif case == "malformed transfer":
            second["players"][0]["id"] = source["players"][0]["id"]
            second.pop("observed_at")
            path.write_text(json.dumps(second))
        else:
            second["players"][0]["id"] = "nhl:nhl:9"
            path.write_text(json.dumps(advance(second, 4)))
        return read(*args)
    monkeypatch.setattr(member, "read_offers", refresh)
    result = member.build(tmp_path, "nhl", now=NOW)
    assert not result["counts"].get("nhl_early_rosters_confirmed")
    assert not result["counts"].get("nhl_pp_rosters_confirmed")
    assert not any(r.get("research_log") for r in result["rows"])
    assert not any(r.get("research_log") for r in rows(result))


@pytest.mark.parametrize("change", ["rollback", "alias", "withdrawn", "unreadable"])
def test_ladder_pass_requires_the_entire_exact_confirmation(tmp_path, monkeypatch, change):
    root, _, club, source = setup_pair(tmp_path, monkeypatch)
    second = opponent(club, source)
    pin = discover.pin_nhl(root, NOW)
    club.write_text(json.dumps(advance(source, 10)))
    assert len(discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=False)[1]) == 2
    path = club.with_name("2.json")
    if change == "withdrawn":
        path.unlink()
    elif change == "unreadable":
        path.write_text("{")
    elif change == "alias":
        second["players"][0]["aliases"] = ["new"]
        path.write_text(json.dumps(second))
    else:
        club.write_text(json.dumps(advance(source, 5)))
    players = discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=True)[1]
    assert source["players"][0]["id"] not in {p["id"] for p in players}


@pytest.mark.parametrize("case", ["zero padded", "unicode", "team alias", "event id", "no aliases"])
def test_two_equal_invalid_inputs_cannot_vouch_for_each_other(tmp_path, monkeypatch, case):
    root, day, club, source = setup_pair(tmp_path, monkeypatch)
    other = opponent(club, source)
    doc = json.loads(day.read_text())
    if case in ("zero padded", "unicode"):
        other["players"][0]["id"] = "nhl:nhl:" + ("04" if case == "zero padded" else "\uff14")
    elif case == "event id":
        doc["events"][0]["id"] = "nhl:nhl:INVALID"
    else:
        aliases = ["BBB", "a.a.a."] if case == "team alias" else []
        other["team"]["aliases"] = doc["events"][0]["teams"][1]["aliases"] = aliases
    day.write_text(json.dumps(doc))
    club.with_name("2.json").write_text(json.dumps(other))
    pin = discover.pin_nhl(root, NOW)
    club.write_text(json.dumps(advance(source)))
    for step in (False, True):
        players = discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=step)[1]
        assert not any(p["team_id"] == 1 for p in players)


def test_opening_comparison_never_borrows_extra_time(tmp_path, monkeypatch):
    from sports.new_sports import nhl_roster_confirm as check
    root, _, club, source = setup_pair(tmp_path, monkeypatch)
    opponent(club, source)
    pin = discover.pin_nhl(root, NOW)
    pin.early = None
    ticks = iter((0, .005, .015, .026))
    check.start(root, pin, NOW, .025, lambda: next(ticks))
    assert pin.early is None
    club.write_text(json.dumps(advance(source)))
    assert all(p["team_id"] != 1 for p in discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=False)[1])

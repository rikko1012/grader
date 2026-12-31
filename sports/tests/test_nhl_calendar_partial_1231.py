"""Two NHL member reads with a partial eager pin at the UTC date boundary."""
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, member, member_research, store
from sports.tests.test_nhl_calendar_pair_1230 import at, refresh, second_day
from sports.tests.test_nhl_calendar_window_1229 import (
    NOW, QUOTED, clock, details, fixture, item, offer, rows,
)


def slate(tmp_path, monkeypatch, age=600):
    root, today, roster, earlier = fixture(tmp_path, monkeypatch, age)
    other = second_day(today, roster, earlier)
    yesterday = today.with_name((NOW.date() - timedelta(days=1)).isoformat() + ".json")
    today.rename(yesterday)
    other.rename(today)
    return root, today, yesterday, roster


def lag(monkeypatch, slow=True):
    # At t=25ms yesterday hasn't been opened. The original pin must still stop.
    ticks = iter((0, 0, .025 if slow else 0))
    monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda: next(ticks, .025 if slow else 0)))


def test_late_calendar_keeps_normal_sources_prices_and_proof_deadlines(tmp_path, monkeypatch):
    root, today, prior, roster = slate(tmp_path, monkeypatch)
    original = prior.read_bytes()
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 80)
    boxes, splits = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", splits)
    standard = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    extras = [offer("goals", scope="full_game", offer_id="8140"), offer("goals", offer_id="8141")]
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(o) for o in extras])
    source = dict(sport="nhl", platform=wire.PP, offers=[standard], built_at=QUOTED, research_prices=panel)
    (root / "offers.json").write_text(json.dumps(source))
    attach = member_research.attach

    def build(slow, rewrite, enable=True, change_roster=False):
        prior.write_bytes(original)

        def exchange(*args, **kwargs):
            if kwargs.get("nhl_prices"):
                if rewrite:
                    refresh(prior)
                if change_roster:
                    data = json.loads(roster.read_text())
                    data["observed_at"] = data["players"][0]["observed_at"] = at(5)
                    roster.write_text(json.dumps(data))
            return attach(*args, **kwargs)

        with monkeypatch.context() as m:
            lag(m, slow)
            m.setenv("SPORTS_NHL_CALENDAR_PIN_1229", str(int(enable)))
            m.setattr(member_research, "attach", exchange)
            return member.build(tmp_path, "nhl", now=NOW)

    reference = build(False, False)
    eager = build(False, True)
    disabled = build(True, True, False)
    partial = build(True, True)
    changed = build(True, True, change_roster=True)
    assert "research_log" in reference["rows"][0]
    assert reference["rows"] == eager["rows"] == partial["rows"] == disabled["rows"] == changed["rows"]
    assert partial["research_prices"] == eager["research_prices"] == reference["research_prices"]
    assert [r["research_log"]["event_id"] for r in rows(partial)] == ["nhl:nhl:900"] * 2
    assert all(r["offer"]["observed_at"] == QUOTED and r["quote"]["evaluated_at"] == NOW.isoformat()
               for r in rows(partial))
    assert rows(partial)[1]["period_until"] == NOW.timestamp() + wire.ANALYSIS_LIFE
    assert not any("research_log" in r for d in (disabled, changed) for r in rows(d))


@pytest.mark.parametrize("fill_cap", [False, True])
def test_only_the_existing_ordinary_read_can_supply_the_unopened_date(tmp_path, monkeypatch, fill_cap):
    root, today, prior, _ = slate(tmp_path, monkeypatch)
    if fill_cap:
        prior.write_bytes(prior.read_bytes().ljust(65536 - len(today.read_bytes()), b" "))
    original = prior.read_bytes()
    current = today.read_bytes()
    expected = discover.load(root, NOW.isoformat())
    reads = []
    real = Path.open

    def record(path, *args, **kwargs):
        if path.parent == today.parent:
            reads.append(path)
        return real(path, *args, **kwargs)

    lag(monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(Path, "open", record)
        pages = discover.pin_nhl(root, NOW)
        assert reads == [today] and pages == {today: (NOW, current)}
        assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == expected
        assert reads == [today, prior, today]
    assert pages == {today: (NOW, current), prior: (NOW, original)}
    refresh(prior)
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == expected


@pytest.mark.parametrize("fault", [
    "removed", "partial", "invalid", "future", "oversize", "wrong_cutoff", "partner_replaced",
    "third_day", "already_attempted", "manual_revocation", "shared_skater",
])
def test_first_read_failure_never_gives_a_second_chance(tmp_path, monkeypatch, fault):
    root, today, prior, roster = slate(tmp_path, monkeypatch)
    original = prior.read_bytes()
    if fault == "already_attempted":
        prior.unlink()
    lag(monkeypatch, fault not in ("already_attempted", "manual_revocation"))
    pages = discover.pin_nhl(root, NOW)
    if fault == "manual_revocation":
        pages.pop(prior)
    assert list(pages) == [today]
    if fault == "already_attempted":
        prior.write_bytes(original)
    if fault == "removed":
        prior.unlink()
    if fault == "partial":
        prior.write_bytes(original[:-1])
    if fault == "invalid":
        prior.write_text(json.dumps({"observed_at": at(-1), "events": [{}]}))
    if fault == "future":
        refresh(prior)
    if fault == "oversize":
        prior.write_bytes(original.ljust(65537 - len(today.read_bytes()), b" "))
    if fault == "partner_replaced":
        refresh(today, -1)
    if fault == "third_day":
        today.with_name("other.json").write_bytes(original)
    if fault == "shared_skater":
        club = json.loads(roster.read_text())
        club["players"][0]["team_id"] = 3
        roster.with_name("3.json").write_text(json.dumps(club))
    cutoff = at(1) if fault == "wrong_cutoff" else NOW.isoformat()
    assert discover.load(root, cutoff, nhl_pages=pages) == discover.load(root, cutoff)
    assert prior not in pages
    prior.write_bytes(original)
    discover.load(root, NOW.isoformat(), nhl_pages=pages)
    refresh(prior)
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == discover.load(root, NOW.isoformat())
    assert prior not in pages


@pytest.mark.parametrize("fault", [
    "expired", "late_wall", "wrong_cutoff", "changed_game", "withdrawn", "removed_partner",
    "new_date", "shared_skater", "newer_than_wall", "new_club", "both_clocks", "partial",
])
def test_second_read_must_still_confirm_both_dates(tmp_path, monkeypatch, fault):
    root, today, prior, roster = slate(tmp_path, monkeypatch, 21590 if fault == "expired" else 600)
    lag(monkeypatch)
    pages = discover.pin_nhl(root, NOW)
    discover.load(root, NOW.isoformat(), nhl_pages=pages)
    assert prior in pages
    refresh(prior, 18 if fault == "newer_than_wall" else 6)
    restored = prior.read_bytes()
    if fault == "late_wall":
        clock(monkeypatch, 61)
    if fault in ("changed_game", "new_club"):
        data = json.loads(prior.read_text())
        game = data["events"][0]
        if fault == "changed_game":
            game["start"] = at(900)
        else:
            game["teams"][0]["id"] = 7
        prior.write_text(json.dumps(data))
    if fault == "withdrawn":
        prior.unlink()
    if fault == "removed_partner":
        today.unlink()
    if fault == "new_date":
        today.with_name("other.json").write_bytes(today.read_bytes())
    if fault == "shared_skater":
        club = json.loads(roster.read_text())
        club["players"][0]["team_id"] = 3
        roster.with_name("3.json").write_text(json.dumps(club))
    if fault == "both_clocks":
        refresh(today, 7)
    if fault == "partial":
        prior.write_bytes(restored[:-1])
    cutoff = at(1) if fault == "wrong_cutoff" else NOW.isoformat()
    assert discover.load(root, cutoff, nhl_pages=pages) == discover.load(root, cutoff)
    assert prior not in pages
    prior.write_bytes(restored)
    assert discover.load(root, NOW.isoformat(), nhl_pages=pages) == discover.load(root, NOW.isoformat())

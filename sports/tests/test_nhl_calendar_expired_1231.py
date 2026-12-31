"""Same-build Dec 31 calendar races. Offline only; all identities are fixtures."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, identity, member, member_research, store
from sports.tests.test_nhl_calendar_pair_1230 import at, refresh, second_day
from sports.tests.test_nhl_calendar_rollover_1231 import slate
from sports.tests.test_pp_nhl_period_research_1226 import offer
from sports.tests.test_nhl_calendar_window_1229 import NOW, QUOTED, details, fixture, item, page, rows


AT = datetime.fromisoformat("2026-12-31T19:16:56+00:00")
BEFORE = (AT - timedelta(minutes=42)).isoformat()
LATER = (AT + timedelta(seconds=23)).isoformat()


@pytest.mark.parametrize("withdrawn", [False, True])
@pytest.mark.parametrize("tomorrow", ["missing", "empty"])
@pytest.mark.parametrize("short", [True, False])
def test_empty_tomorrow_preserves_evening_pair(tmp_path, monkeypatch, short, tomorrow, withdrawn):
    root, today, yesterday, _ = slate(tmp_path, monkeypatch)
    monkeypatch.setenv("SPORTS_NHL_NEXT_DATE_1231", "1")
    if tomorrow == "empty":
        save(today.with_name((NOW.date() + timedelta(days=1)).isoformat() + ".json"), [], at(-600))
    # The opening read includes yesterday but can run out of time before tomorrow.
    ticks = iter((0, 0, 0))
    monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda: next(ticks, .03 if short else 0)))
    pin = discover.pin_nhl(root, NOW)
    before = discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=False, nhl_stats={})
    assert [e["id"] for e in before[0]] == ["nhl:nhl:902", "nhl:nhl:900"]
    refresh(today)
    if withdrawn:
        yesterday.unlink()
    after = discover.load(root, NOW.isoformat(), nhl_pages=pin, nhl_price_pass=True, nhl_stats={})
    if withdrawn:
        assert not after[0] and not after[1]
    else:
        assert after == before
        assert all(e["observed_at"] == at(-600) for e in after[0])


def game(n, start, a, b):
    teams = [dict(id=k, aliases=[tag]) for k, tag in (a, b)]
    return dict(sport="nhl", id=f"nhl:nhl:{n}", source="nhl", teams=teams,
                status="scheduled", start=start+"+00:00", observed_at=BEFORE, context={"game_type": 2})


def save(path, events, stamp=BEFORE):
    path.write_text(json.dumps(dict(observed_at=stamp, events=[dict(e, observed_at=stamp) for e in events])))


def replay(tmp_path, monkeypatch, timing, mixed=True, fault=None, rewrite_roster=False):
    root, day, roster, _ = fixture(tmp_path, monkeypatch)
    day = day.rename(day.with_name("2026-12-31.json"))
    peer = day.with_name("2027-01-01.json")
    class Wall(datetime):
        @classmethod
        def now(cls, tz=None):
            return (AT + timedelta(seconds=30)).astimezone(tz)
    monkeypatch.setattr(discover, "datetime", Wall)
    sample = {"today": (0, 0, .025), "yesterday": (0, 0, 0, .025), "full": (0,)}[timing]
    ticks = iter(sample)
    monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda:next(ticks, sample[-1])))
    # The first ordinary read must be the only way to pin a missed tomorrow.
    current = game(900, "2026-12-31T20:00:00", (1,"AAA"), (2,"BBB"))
    other = game(902, "2027-01-01T23:00:00", (3,"MIN"), (4,"PIT"))
    closed = game(903, "2026-12-31T19:00:00", (5,"OTT"), (4,"PIT"))
    if fault == "crossed":
        closed["start"] = (AT+timedelta(seconds=1)).isoformat()
    if fault == "same event":
        closed["id"] = other["id"]
    if fault == "duplicate prior":
        closed["id"] = current["id"]
    if fault == "at cutoff":
        closed["start"] = AT.isoformat()
    if fault == "after cutoff":
        closed["start"] = (AT+timedelta(seconds=120)).isoformat()
    if fault == "prior club":
        closed["teams"][0] = current["teams"][0]
    if fault == "prior alias":
        closed["teams"][0]["aliases"] = ["A A A"]
    if fault == "future club":
        other["teams"][0] = current["teams"][0]
    if fault == "future alias":
        other["teams"][0]["aliases"] = ["A A A"]
    save(day, [closed,current] if mixed else [current])
    save(peer, [other])
    if fault == "oversize":
        peer.write_bytes(peer.read_bytes().ljust(65537-len(day.read_bytes()), b" "))
    if fault == "stale":
        save(day, [closed,current], (AT-timedelta(seconds=21595)).isoformat())
    if fault == "duplicate key":
        day.write_text(day.read_text().replace('"events":', '"events": [], "events":', 1))
    if fault == "off":
        monkeypatch.setenv("SPORTS_NHL_NEXT_DATE_1231", "0")
    data = json.loads(roster.read_text())
    data.update(team=current["teams"][0], observed_at=BEFORE)
    data["players"][0].update(aliases=[], context={}, observed_at=BEFORE)
    roster.write_text(json.dumps(data))
    if mixed and closed["teams"][0]["id"] == 5:
        ott = dict(data["players"][0], name="Removed Player", team_id=5, id="nhl:nhl:55")
        roster.with_name("5.json").write_text(json.dumps(dict(data, team=closed["teams"][0], players=[ott])))
    pages = discover.pin_nhl(root, AT)
    assert (peer in pages) == (timing=="full")
    stats = {}
    first = discover.load(root, AT.isoformat(), nhl_pages=pages, nhl_price_pass=False, nhl_stats=stats)
    assert any(r["id"] == current["id"] for r in first[0]) == (fault not in ("duplicate prior", "duplicate key"))
    assert sum(len(raw) for _,raw in pages.values()) <= 65536
    if fault == "revoked":
        pages.pop(peer, None)
    if fault == "late":
        monkeypatch.setattr(Wall, "now", classmethod(lambda cls,tz=None:(AT+timedelta(seconds=61)).astimezone(tz)))
    if fault == "changed":
        current["context"]["game_type"] = 3
    if fault == "peer change":
        other["context"]["game_type"] = 3
        save(peer,[other])
    if fault == "peer removed":
        peer.unlink()
    if fault == "peer refreshed":
        save(peer,[other],LATER)
    save(day, [] if fault=="withdrawn" else [current], LATER)
    if rewrite_roster:
        data["observed_at"] = data["players"][0]["observed_at"] = LATER
        if fault=="roster change":
            data["players"][0]["aliases"] = ["new"]
        roster.write_text(json.dumps(data))
    after = discover.load(root, AT.isoformat(), nhl_pages=pages, nhl_price_pass=True, nhl_stats=stats)
    return first, after, stats


@pytest.mark.parametrize("timing", ["full", "today", "yesterday"])
@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("rewrite_roster", [False, True])
def test_two_reads_recover_future_only(tmp_path, monkeypatch, timing, mixed, rewrite_roster):
    first, (events, players), stats = replay(tmp_path, monkeypatch, timing, mixed, rewrite_roster=rewrite_roster)
    assert events == [e for e in first[0] if e["id"] != "nhl:nhl:903"]
    assert {p["team_id"] for p in first[1]} == ({1,5} if mixed else {1})
    assert players == [p for p in first[1] if p["team_id"] == 1] and players[0]["observed_at"] == BEFORE
    assert all(e["start"] > AT.isoformat() and e["observed_at"] == BEFORE for e in events)
    o = offer(start=events[0]["start"], observed_at=(AT-timedelta(seconds=1)).isoformat())
    assert identity.resolve(o, events, players, now=AT.isoformat())["event_id"] == "nhl:nhl:900"
    # Even a listing with a later provider timestamp cannot restore the removed game.
    wrong = dict(o, event_id="nhl:prizepicks:903", player="Removed Player", team="OTT", opponent="PIT", teams=["OTT","PIT"],
                 team_name="OTT", opponent_name="PIT", match="OTT @ PIT", start="2026-12-31T19:20:00+00:00")
    assert not identity.resolve(wrong, events, players, now=AT.isoformat())["resolved"]
    if rewrite_roster:
        assert stats["nhl_rosters_confirmed"] == 1


@pytest.mark.parametrize("fault", ["changed", "crossed", "withdrawn", "same event", "duplicate prior", "at cutoff", "after cutoff",
                                   "peer change", "peer removed", "peer refreshed", "prior club", "prior alias",
                                   "future club", "future alias"])
def test_mixed_rejections(tmp_path, monkeypatch, fault):
    _, (events, _), _ = replay(tmp_path, monkeypatch, "full", fault=fault)
    assert not any(e["id"] in {"nhl:nhl:900","nhl:nhl:903"} for e in events)


def test_roster_changes_never_supply_new_facts(tmp_path, monkeypatch):
    _, (_, players), _ = replay(tmp_path, monkeypatch, "today", fault="roster change", rewrite_roster=True)
    assert not players


@pytest.mark.parametrize("fault", ["oversize","stale","duplicate key","off","revoked","late"])
def test_no_second_chance_for_failed_or_late_pin(tmp_path, monkeypatch, fault):
    _, (events, _), _ = replay(tmp_path, monkeypatch, "today", fault=fault)
    assert not any(e["id"] in {"nhl:nhl:900","nhl:nhl:903"} for e in events)


def test_tomorrow_uses_only_an_existing_read(tmp_path, monkeypatch):
    hits = []
    original = Path.open

    def count(path, *args, **kwargs):
        if path.parent.name == "calendar" and "r" in (args[0] if args else kwargs.get("mode","r")):
            hits.append(path.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", count)
    replay(tmp_path, monkeypatch, "today")
    assert hits == ["2026-12-31.json"] + ["2026-12-31.json", "2027-01-01.json"]*2


def test_expiring_game_mid_build_preserves_exact_primary_and_alternate_histories(tmp_path, monkeypatch):
    root, path, roster, before = fixture(tmp_path, monkeypatch)
    second_day(path, roster, before)
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp()-80)
    boxes, splits = details()
    store.append(root/"history.db", boxes)
    store.append(root/"splits"/"history.db", splits)
    base = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    extras = [offer("goals", scope="full_game", offer_id="8140"), offer("goals", offer_id="8141")]
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(o) for o in extras])
    source = dict(sport="nhl", platform=wire.PP, offers=[base], built_at=QUOTED, research_prices=panel)
    (root/"offers.json").write_text(json.dumps(source))
    original = member_research.attach

    def build(enable, race):
        old = page(before)
        old["events"].insert(0,dict(old["events"][0],id="nhl:nhl:903",start=at(-120),
                                    teams=[dict(id=5,aliases=["EEE"]),dict(id=4,aliases=["DDD"])]))
        path.write_text(json.dumps(old))

        def attach(*args, **kwargs):
            if race and kwargs.get("nhl_prices"):
                path.write_text(json.dumps(page(before)))
                refresh(path)
            return original(*args, **kwargs)

        with monkeypatch.context() as turn:
            turn.setenv("SPORTS_NHL_NEXT_DATE_1231",str(int(enable)))
            turn.setattr(member_research,"attach",attach)
            return member.build(tmp_path, "nhl", now=NOW)

    original_build = build(False, False)
    rejected = build(False, True)
    restored = build(True, True)
    assert all("research_log" not in r for r in rows(rejected))
    assert [r["research_log"]["event_id"] for r in rows(restored)] == ["nhl:nhl:900"] * 2
    assert restored["rows"] == original_build["rows"] == rejected["rows"]
    assert restored["research_prices"] == original_build["research_prices"]

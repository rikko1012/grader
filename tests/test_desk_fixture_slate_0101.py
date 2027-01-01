"""The operator resolves the Sports API slate, never a contest entry or an odds feed."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from tools import desk_fixture_slate as fixtures, desk_slates as cli
from tests.test_desk_slate_publisher_0101 import command, folder, publish  # noqa: F401
from tests.test_desk_slates_0101 import FD, DK, LOCK, LATER, NOW, END, local, write  # noqa: F401


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def sports(sport="nba", first=LOCK, second=LATER):
    # sports/snapshots.py: ui-snap-1 slate.json. Coverage need not include any player props.
    def game(n, away, home, tip):
        def club(code, i):
            return dict(team_id=f"{sport}:team:espn:{i}", abbr=code, name="Club")
        eid = f"{sport}:espn:{401900000+n}"
        return dict(event_id=eid, record_id=f"event:espn:{eid}:r1:{n:010x}", start_utc=tip,
                    start_source="espn", observed_at=iso(NOW-45), status="scheduled", reschedules=[],
                    away=club(away, 2*n-1), home=club(home, 2*n), started=False, locked=False,
                    status_label="Scheduled", coverage=dict(markets=0, primary=0, forecasts=0, players=0,
                    scout_chances={}, by_platform={}), game_lines=None, injuries=[dict(detail="private_note")])
    teams = ("MIN", "DEN", "IND", "BOS") if sport == "nba" else ("WAS", "DAL", "JAX", "LAR")
    return dict(version="ui-snap-1", league=sport, built_at=iso(NOW-15), as_of=iso(NOW-25),
                events=[game(1, *teams[:2], first), game(2, *teams[2:], second)], platforms={},
                counts=dict(events=2, markets=0, offers=0, forecasts=0, unmatched_offers=0, players=0))


NFL = (FD.replace("MIN", "WSH").replace("DEN", "DAL").replace("IND", "JAC").replace("BOS", "LA")
       .replace(",PG", ",QB").replace(",C,", ",WR,").replace(",C\r", ",WR\r"))


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_preview_and_publish_exact_private_schedule(command, folder, tmp_path, sport):
    late = iso(END+4*86400) if sport == "nfl" else LATER
    expected = {"WSH@DAL":LOCK, "JAC@LA":late} if sport == "nfl" else {"MIN@DEN":LOCK, "IND@BOS":late}
    source = write(tmp_path/"pool.csv", NFL if sport == "nfl" else FD)
    snapshot = write(tmp_path/"slate.json", json.dumps(sports(sport, second=late)))
    args = [sport, "fanduel", "--csv", source, "--start", "2031-01-01T20:00:00-05:00"]
    auto = [*args, "--fixture-slate", snapshot]
    preview = command(*auto)
    manual = command(*args, "--games", write(tmp_path/"games.json", json.dumps(expected)))
    assert preview["fixture_games"] == expected and not list(folder.iterdir())
    assert preview["candidate"] == manual["candidate"] and "warnings" not in preview
    version = publish(command, *auto)
    result = cli.feed.read(sport, "fanduel", NOW)
    assert result["revision"] == version and result["until"] == END*1000
    assert {g["id"]:g["start"] for g in result["slate"]["games"]} == expected
    path = folder/(sport+"-fanduel.json")
    assert path.stat().st_mtime == NOW-45-300
    assert set(json.loads(path.read_text())) == {"games", "start", "sha256"}
    assert all("private_note" not in x.read_text() for x in folder.iterdir())


@pytest.mark.parametrize("change", [
    "wrong_league", "schema", "count", "missing", "duplicate", "record", "reversed", "crossed", "overlap",
    "duplicate_id", "id_reuse", "team_reuse", "team_mismatch", "postponed", "reschedule", "started", "locked",
    "source", "unknown", "earlier", "day", "edge", "fraction", "ambiguous", "stale", "stale_asof", "future",
    "source_clock", "later_lock", "empty", "label", "partial", "observed_missing", "simultaneous", "stale_marker",
])
def test_no_partial_or_ambiguous_schedule(change):
    doc = sports()
    rows = doc["events"]
    a, b = rows
    if change == "wrong_league": doc["league"] = "nfl"
    if change == "schema": doc["version"] = "other"
    if change == "count": doc["counts"]["events"] = 3
    if change == "missing": rows.pop()
    if change == "duplicate": rows.append(deepcopy(b))
    if change == "record": b["record_id"] = a["record_id"]
    if change == "reversed": b["home"], b["away"] = b["away"], b["home"]
    if change == "crossed": a["home"], b["home"] = b["home"], a["home"]
    if change == "overlap": b["home"] = a["away"]
    if change == "duplicate_id": b["event_id"] = a["event_id"]
    if change == "id_reuse": b["home"]["team_id"] = a["away"]["team_id"]
    if change == "team_reuse": b["away"]["abbr"] = a["away"]["abbr"]
    if change == "team_mismatch": b["away"]["team_id"] = "nfl:team:espn:3"
    if change == "postponed": b["status"] = "postponed"
    if change == "reschedule": b["reschedules"] = [dict(from_utc=LOCK, to_utc=LATER, seen_at=iso(NOW-50))]
    if change == "started": b["started"] = True
    if change == "locked": b["locked"] = 0
    if change == "source": b["start_source"] = "fanduel"
    if change == "unknown": b["home"]["abbr"] = "BOSTON"
    if change == "earlier": b["start_utc"] = iso(END-1)
    if change == "day": b["start_utc"] = iso(END+23*3600)
    if change == "edge": b["start_utc"] = iso(END+86400)
    if change == "fraction": b["start_utc"] = LATER.replace("00Z", "00.01Z")
    if change == "ambiguous":
        eid = "nba:espn:401900003"
        rows.append(dict(b, event_id=eid, record_id=f"event:espn:{eid}:r1:0000000003", start_utc=iso(END+600)))
    if change == "simultaneous":
        eid = "nba:espn:401900003"
        rows.append(dict(b, event_id=eid, record_id=f"event:espn:{eid}:r1:0000000003",
                         away=dict(team_id="nba:team:espn:9", abbr="BKN", name="Club")))
    if change == "stale_marker": b["stale"] = True
    if change == "stale": b["observed_at"] = iso(NOW-fixtures.MAX_AGE)
    if change == "stale_asof": doc["as_of"] = iso(NOW-fixtures.MAX_AGE)
    if change == "future": doc["built_at"] = iso(NOW+1)
    if change == "source_clock": b["observed_at"] = iso(NOW-24)
    if change == "later_lock": a["start_utc"] = iso(END+1)
    if change == "empty": rows.clear()
    if change == "label": b["status_label"] = "Final"
    if change == "partial": doc["partial"] = True
    if change == "observed_missing": b["observed_at"] = None
    if change != "count": doc["counts"]["events"] = len(rows)
    slate, _ = cli.feed.fanduel.import_csv(FD, "nba", start=LOCK)
    with pytest.raises(ValueError):
        fixtures.resolve(slate, doc, LOCK, NOW)


def test_lock_required_exact_and_local(command, tmp_path, folder):
    source = write(tmp_path/"pool.csv", FD)
    snap = write(tmp_path/"slate.json", json.dumps(sports()))
    args = ["nba", "fanduel", "--fixture-slate", snap]
    command(*args, "--start", LOCK, ok=False)
    command("nba", "draftkings", "--csv", write(tmp_path/"dk.csv", DK), "--fixture-slate", snap, ok=False)
    args += ["--csv", source]
    for flags in ([], ["--start", LOCK, "--games", snap], ["--start", LATER],
                  ["--start", LOCK[:-1]], ["--start", LOCK[:-1]+".5Z"], ["--start", LOCK, "--fixture-slate", snap]):
        command(*args, *flags, ok=False)
    write(snap, json.dumps(sports()), NOW-fixtures.MAX_AGE)
    command(*args, "--start", LOCK, ok=False)
    for bad in (b"{}", b"null", b"x"*1_000_001, b"{", b'{"events":[],"events":[]}'):
        write(snap, bad)
        command(*args, "--start", LOCK, ok=False)
    assert not list(folder.iterdir())


def test_manual_export_warnings_do_not_block_publication_candidates(command, tmp_path):
    for sport, content, first, second, days in (("nfl", NFL, "WSH@DAL", "JAC@LA", 7),
                                                 ("nba", FD, "MIN@DEN", "IND@BOS", 1)):
        args = [sport, "fanduel", "--csv", write(tmp_path/"pool.csv", content)]
        warnings = command(*args, "--start", LOCK)["warnings"]
        assert "First lock only" in warnings[0] and ("NFL" in warnings[0]) == (sport == "nfl")
        for offset in (-1, 0):
            games = {first:LOCK, second:iso(END+days*86400+offset)}
            preview = command(*args, "--games", write(tmp_path/"times.json", json.dumps(games)))
            assert ("warnings" in preview) == (offset == 0)
            assert "fixture_games" not in preview


def test_stale_after_staging_never_replaces_a_live_slate(command, folder, tmp_path, monkeypatch):
    source = write(tmp_path/"pool.csv", FD)
    args = ["nba", "fanduel", "--csv", source, "--start", LOCK]
    old = publish(command, *args)
    args += ["--fixture-slate", write(tmp_path/"slate.json", json.dumps(sports()))]
    preview = command(*args)
    original = cli._stage

    def advance(*values):
        original(*values)
        monkeypatch.setattr(cli.feed.time, "time", lambda: NOW+25*60-45)

    monkeypatch.setattr(cli, "_stage", advance)
    command(*args, "--publish", preview["candidate"], "--expect", old, ok=False)
    assert command("nba", "fanduel")["current"] == old
    assert not (folder/".desk-slate-writer").exists()


def test_calendar_windows_and_aliased_matchups_are_exact():
    # UTC midnight can fall within the same Eastern slate date.
    first = iso(END-2*3600)
    body = FD.replace("MIN", "PHO").replace("BOS", "GSW")
    slate = cli.feed.fanduel.import_csv(body, "nba", start=first)[0]
    doc = sports(first=first)
    doc["events"][0]["away"]["abbr"] = "PHX"
    doc["events"][1]["home"]["abbr"] = "GS"
    assert fixtures.resolve(slate, doc, first, NOW)[0] == {"PHO@DEN":first, "IND@GSW":LATER}
    # A different game on the next Eastern day is outside this automatic map.
    doc["events"][1]["start_utc"] = iso(END+4*3600)
    with pytest.raises(ValueError):
        fixtures.resolve(slate, doc, first, NOW)
    slate = cli.feed.fanduel.import_csv(NFL, "nfl", start=LOCK)[0]
    for second in (iso(END+7*86400), iso(END+7*86400-1)):
        with pytest.raises(ValueError):
            fixtures.resolve(slate, sports("nfl", second=second), LOCK, NOW)


def test_candidate_binds_later_game_even_when_first_lock_is_unchanged(command, folder, tmp_path):
    snap = write(tmp_path/"slate.json", json.dumps(sports()))
    args = ["nba", "fanduel", "--csv", write(tmp_path/"fd.csv", FD), "--fixture-slate", snap, "--start", LOCK]
    approved = command(*args)
    write(snap, json.dumps(sports(second=iso(END+900))))
    assert command(*args)["candidate"] != approved["candidate"]
    command(*args, "--publish", approved["candidate"], "--expect", "empty", ok=False)
    assert not list(folder.iterdir())


@pytest.mark.parametrize("repeat", [False, True])
def test_exact_sighting_expiry_includes_cache_and_cannot_renew_on_rebuild(repeat):
    slate, _ = cli.feed.fanduel.import_csv(FD, "nba", start=LOCK)
    doc = sports()
    event = doc["events"][1]
    event["observed_at"] = iso(NOW-7200)
    key = "last_seen_at" if repeat else "observed_at"
    event[key] = iso(NOW-1499)
    games, stamp = fixtures.resolve(slate, doc, LOCK, NOW)
    assert games == {"MIN@DEN": LOCK, "IND@BOS": LATER}
    assert stamp == (NOW-1499-300)*10**9
    doc.update(as_of=iso(NOW), built_at=iso(NOW+1))
    with pytest.raises(ValueError):
        fixtures.resolve(slate, doc, LOCK, NOW+1)


@pytest.mark.parametrize("raw", [None, False, NOW-26, "bad", iso(NOW-46), iso(NOW-45),
                                  iso(NOW-24), iso(NOW+30), iso(NOW-39)[:-1]+".5Z"])
def test_malformed_or_unproven_repeat_never_falls_back(raw):
    slate, _ = cli.feed.fanduel.import_csv(FD, "nba", start=LOCK)
    doc = sports()
    doc["events"][0]["last_seen_at"] = raw
    with pytest.raises(ValueError):
        fixtures.resolve(slate, doc, LOCK, NOW)


def test_later_sighting_preserves_publication_terms_and_oldest_clock(command, folder, tmp_path):
    doc = sports()
    doc["events"][0].update(observed_at=iso(NOW-7200), last_seen_at=iso(NOW-60))
    version = publish(command, "nba", "fanduel", "--csv", write(tmp_path/"pool.csv", FD),
                      "--start", LOCK, "--fixture-slate", write(tmp_path/"slate.json", json.dumps(doc)))
    assert cli.feed.read("nba", "fanduel", NOW)["revision"] == version
    path = folder/"nba-fanduel.json"
    assert path.stat().st_mtime == NOW-60-300
    assert set(json.loads(path.read_text())) == {"games", "start", "sha256"}

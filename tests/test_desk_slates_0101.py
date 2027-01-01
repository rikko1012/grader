"""Operator-published snapshots only. All files are made inside pytest scratch."""
from collections import OrderedDict
from contextlib import nullcontext
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
from types import SimpleNamespace

import pytest

import workspace_desk as desk
import workspace_desk_slates as feed


NOW = datetime.fromisoformat("2031-01-01T12:00:00+00:00").timestamp()
LOCK = "2031-01-02T01:00:00Z"
LATER = "2031-01-02T03:30:00Z"
END = NOW + 13*3600
GAMES = {"MIN@DEN": LOCK, "IND@BOS": LATER}
DK = (
    "Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame\n"
    "PG,A Player (12345),A Player,12345,PG/G/UTIL,5000,MIN@DEN 01/01/2031 08:00PM ET,MIN,20\n"
    "C,B Player (12346),B Player,12346,C/UTIL,4000,IND@BOS 01/01/2031 10:30PM ET,IND,10\n"
)
FD = (
    "Id,Position,First Name,Nickname,Last Name,FPPG,Played,Salary,Game,Team,Opponent,"
    "Injury Indicator,Injury Details,Tier,,,Roster Position\r\n"
    "77-12345,PG,A,A Player,Player,20,3,5000,MIN@DEN,MIN,DEN,Q,private_note,,,,PG\r\n"
    "77-12346,C,B,B Player,Player,10,2,4000,IND@BOS,IND,BOS,,,,,,C\r\n"
)
NO = {"available": False}


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path))
    monkeypatch.setattr(feed, "_CACHE", OrderedDict())
    monkeypatch.setattr(feed, "time", SimpleNamespace(time=lambda: NOW))
    monkeypatch.setattr(feed.draftkings, "_now", lambda: "2031-01-01T12:00:00Z")
    monkeypatch.setattr(feed.fanduel, "_now", lambda: "2031-01-01T12:00:00Z")
    monkeypatch.setattr(feed.membudget, "optional_turn", lambda n: nullcontext(True))
    monkeypatch.setattr(feed.background_turn, "allocation", lambda *a, **kw: nullcontext(True))


def write(path, text, stamp=NOW-10):
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    os.utime(path, (stamp, stamp))
    return path


def manifest(body=FD, **extra):
    return json.dumps({"sha256": hashlib.sha256(body.encode()).hexdigest(), "start": LOCK, **extra})


def publish(directory, site="draftkings", **kwargs):
    file = write(directory / ("nba-"+site+".csv"), DK if site == "draftkings" else FD)
    if site == "fanduel":
        write(file.with_suffix(".json"), manifest(**kwargs))
    return file


def read(site="draftkings", sport="nba", now=NOW):
    return feed.read(sport, site, now)


@pytest.mark.parametrize("site", ["draftkings", "fanduel"])
def test_same_member_payload_as_salary_import_and_no_raw_data(tmp_path, site):
    publish(tmp_path, site)
    assert feed.configured()
    raw = json.dumps({"site": site, "csv": DK if site == "draftkings" else FD,
                      "start": LOCK if site == "fanduel" else None}).encode()
    code, existing = desk._import(raw, "nba")
    assert code == 200
    result = read(site)
    assert set(result) == {"available", "slate", "players", "now", "until", "revision"}
    assert result["available"] and result["now"] == NOW*1000 and result["until"] == END*1000
    assert len(result["revision"]) == 32 and int(result["revision"], 16)
    assert result["players"] == existing["players"] and result["slate"] == existing["slate"]
    assert all(s not in json.dumps(result) for s in ("private_note", "Position,", str(tmp_path), "sha256"))
    assert read(site, now=END) == NO


def test_fanduel_exact_time_map_and_normalized_lock(tmp_path):
    publish(tmp_path, "fanduel", start="2031-01-01T20:00:00-05:00", games=GAMES)
    result = read("fanduel")
    assert result["slate"]["start"] == LOCK
    assert {g["id"]: g["start"] for g in result["slate"]["games"]} == GAMES


def test_change_same_fanduel_slate_id_replaces_or_withdraws_immediately(tmp_path):
    path = publish(tmp_path, "fanduel")
    first = read("fanduel")
    new = FD.replace("5000", "5100")
    write(path, new)
    assert read("fanduel") == NO
    write(path.with_suffix(".json"), manifest(new))
    second = read("fanduel")
    assert first["slate"]["id"] == second["slate"]["id"] == "77"
    assert first["revision"] != second["revision"]
    assert second["players"][0]["salary"] == 5100
    write(path.with_suffix(".json"), manifest(new, games=GAMES))
    assert read("fanduel")["revision"] != second["revision"]
    path.with_suffix(".json").unlink()
    assert read("fanduel") == NO


@pytest.mark.parametrize("manifest_text", [
    "", "[]", "{}", '{"start":"2031-01-02T01:00:00Z"}', "{" + '"start":"fake",' + manifest()[1:],
    manifest(start=None), manifest(start=""), manifest(start=1234),
    manifest(start="2031-01-02T01:00:00"), manifest(start="2031-01-01T12:00:00Z"),
    manifest(start=LATER, games=GAMES), manifest(games={"MIN@DEN": LOCK}),
    manifest(games={**GAMES, "AA@BB": LOCK}), manifest(games="bad"), manifest(games=None),
    manifest(sha256="0"*64), manifest(file="other.csv"), manifest(email="someone@example.test"),
    " "*8193, b"\xff",
], ids=lambda _: "bad")
def test_manifest_absent_malformed_extra_or_ambiguous(tmp_path, manifest_text):
    write(tmp_path/"nba-fanduel.csv", FD)
    assert read("fanduel") == NO
    write(tmp_path/"nba-fanduel.json", manifest_text)
    assert read("fanduel") == NO


def test_revision_and_immutable_normalization_cache(tmp_path, monkeypatch):
    path = publish(tmp_path)
    call = feed._normalize
    calls = []
    def record(*args):
        calls.append(args[:2])
        return call(*args)
    monkeypatch.setattr(feed, "_normalize", record)
    prior = read()
    prior["players"][0]["salary"] = 1
    prior["slate"]["name"] = "private"
    next_ = read()
    assert next_["players"][0]["salary"] == 5000 and next_["slate"]["name"] != "private"
    assert prior["revision"] == next_["revision"] and len(calls) == 1
    write(path, DK.replace("5000", "5200"))
    replacement = read()
    assert replacement["revision"] != prior["revision"]
    assert replacement["players"][0]["salary"] == 5200 and len(calls) == 2
    path.unlink()
    assert read() == NO
    assert read("fanduel") == NO


@pytest.mark.parametrize("site,body", [
    ("draftkings", "Entry ID,Contest ID,Entry Fee,Player\n123,999,$20,SECRET"),
    ("draftkings", DK.replace("08:00PM", "02:00AM")),
    ("draftkings", DK.replace("A Player", "=hidden()")),
    ("draftkings", DK.replace("12345", "12346")),
    ("draftkings", DK+" "*(512*1024)), ("draftkings", b"\xff"),
    ("draftkings", ""), ("draftkings", FD),
    ("fanduel", FD.replace("First Name", "Email Address")),
    ("fanduel", FD.replace("A Player", "profile@example.test")),
    ("fanduel", FD.replace("A Player", "https://example.test")),
    ("fanduel", FD + " " * 1_000_000),
], ids=lambda _: "invalid")
def test_reject_malformed_salary_only_catalog(tmp_path, site, body):
    path = write(tmp_path / ("nba-"+site+".csv"), body)
    if site == "fanduel":
        write(path.with_suffix(".json"), manifest(body))
    assert read(site) == NO


@pytest.mark.parametrize("site,sport", [
    ("draftkings", "NBA"), ("draftkings", "nba/../../"), ("draftkings", "cs2"),
    ("DraftKings", "nba"), ("fanduel.csv", "nba"), ("../salary", "nba"), ("a:b", "nba"),
    ("https://example.test", "nba"), (None, "nba"), ([], "nba"), ("draftkings", {}),
])
def test_no_dynamic_or_unknown_paths(site, sport, monkeypatch):
    monkeypatch.setattr(feed, "_root", lambda: pytest.fail("Unexpected path lookup"))
    assert read(site, sport) == NO


@pytest.mark.parametrize("value", ["", "relative", ".", "..", "/", "//network/example", r"\\network\example"])
def test_directory_configuration_is_opt_in_and_local(monkeypatch, value):
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", value)
    assert not feed.configured() and read() == NO


def test_withdrawal_or_disabled_directory_is_not_a_cache_hit(tmp_path, monkeypatch):
    path = publish(tmp_path)
    assert read()["available"]
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR")
    assert not feed.configured() and read() == NO
    for bad in (path, tmp_path/"missing", tmp_path/"sub"/".."):
        monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(bad))
        assert not feed.configured() and read() == NO


@pytest.mark.parametrize("file", ["nba-draftkings.csv", "nba-fanduel.csv", "nba-fanduel.json"])
def test_oldest_file_sets_cutoff_even_on_warm_read(tmp_path, file):
    site = "draftkings" if "draftkings" in file else "fanduel"
    publish(tmp_path, site)
    assert read(site)["available"]
    for age in (-5, 86400, 86401, 90000):
        os.utime(tmp_path/file, (NOW-age, NOW-age))
        assert read(site) == NO
    os.utime(tmp_path/file, (NOW-86398, NOW-86398))
    assert read(site)["until"] == (NOW+2)*1000
    assert read(site, now=NOW+2) == NO


@pytest.mark.parametrize("now", [None, False, 0, float("nan"), float("inf"), 2_000_000_000_000])
def test_invalid_clock(tmp_path, now):
    publish(tmp_path)
    assert read(now=now) == NO


def test_hardlinks_and_nonfiles_are_not_publications(tmp_path):
    original = write(tmp_path/"private.csv", DK)
    dest = tmp_path/"nba-draftkings.csv"
    dest.hardlink_to(original)
    assert read() == NO
    dest.unlink()
    dest.mkdir()
    assert read() == NO
    assert feed._reparse(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400))


def test_symlink_not_followed_if_supported(tmp_path):
    original = write(tmp_path/"private.csv", DK)
    try:
        (tmp_path/"nba-draftkings.csv").symlink_to(original)
    except OSError:
        pytest.skip("Creating symlinks requires additional local privileges")
    assert read() == NO


@pytest.mark.parametrize("change", ["remove", "replace", "rewrite", "lock", "disable"])
def test_recheck_after_parse_and_before_delivery(tmp_path, monkeypatch, change):
    path = publish(tmp_path)
    parse = feed._normalize
    def mutating(*args):
        result = parse(*args)
        if change == "remove":
            path.unlink()
        if change == "replace":
            write(tmp_path/"new.csv", DK).replace(path)
        if change == "rewrite":
            write(path, DK.replace("5000", "5200"))
        if change == "lock":
            monkeypatch.setattr(feed.time, "time", lambda: END)
        if change == "disable":
            monkeypatch.delenv("SCOUT_DFS_SLATE_DIR")
        return result
    monkeypatch.setattr(feed, "_normalize", mutating)
    assert read() == NO
    assert not feed._CACHE


@pytest.mark.parametrize("change", ["remove", "rewrite", "replace"])
def test_withdrawal_during_warm_read(tmp_path, monkeypatch, change):
    path = publish(tmp_path)
    assert read()["available"]
    read_file = feed._read_file
    def changed(*args):
        raw = read_file(*args)
        if change == "remove":
            path.unlink()
        if change == "rewrite":
            write(path, DK.replace("5000", "5200"))
        if change == "replace":
            write(tmp_path/"new.csv", DK).replace(path)
        return raw
    monkeypatch.setattr(feed, "_read_file", changed)
    assert read() == NO


def test_cache_size_is_bound_and_does_not_evict_returned_values(tmp_path, monkeypatch):
    publish(tmp_path)
    publish(tmp_path, "fanduel")
    dk, fd = read(), read("fanduel")
    assert len(feed._CACHE) == 2
    cap = max(len(row[1]) for row in feed._CACHE.values())
    feed._CACHE.clear()
    monkeypatch.setattr(feed, "_CACHE_BYTES", cap)
    assert read() == dk and read("fanduel") == fd
    assert list(feed._CACHE) == [("nba", "fanduel")]
    assert read() == dk and list(feed._CACHE) == [("nba", "draftkings")]
    feed._CACHE.clear()
    monkeypatch.setattr(feed, "_CACHE_BYTES", 1)
    assert read() == dk and not feed._CACHE


@pytest.mark.parametrize("where", ["file", "root", "ancestor"])
def test_reparse_proofs_block_paths_even_when_links_unavailable(tmp_path, monkeypatch, where):
    file = publish(tmp_path)
    target = {"file": file, "root": tmp_path, "ancestor": tmp_path.parent}[where]
    original = Path.lstat
    def linked(self):
        stats = original(self)
        if self == target:
            return SimpleNamespace(st_mode=stats.st_mode, st_file_attributes=0x400)
        return stats
    monkeypatch.setattr(Path, "lstat", linked)
    assert feed.configured() == (where == "file")
    monkeypatch.setattr(feed, "_read_file", lambda *args: pytest.fail("Opened linked publication"))
    assert read() == NO


PENDING = {"pending": True, "retryAfter": 3}


def test_capacity_and_nonblocking_memory_admission(tmp_path, monkeypatch):
    publish(tmp_path)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(desk, "_IMPORTS", slots)
    # A member uploading their own export cannot block the operator file.
    with slots:
        assert read()["available"]
    feed._CACHE.clear()
    with monkeypatch.context() as m:
        m.setattr(feed.background_turn, "allocation", lambda *a, **kw: nullcontext(False))
        assert read() == PENDING
    assert read()["available"]
    with monkeypatch.context() as m:
        m.setattr(feed.membudget, "optional_turn", lambda n: nullcontext(False))
        assert read() == PENDING
    assert read()["available"]


@pytest.mark.parametrize("change", ["current", "withdrawn", "locked"])
def test_overlap_shares_one_checked_publication_but_never_withdrawal_or_locks(tmp_path, monkeypatch, change):
    from concurrent.futures import ThreadPoolExecutor
    file = publish(tmp_path)
    publish(tmp_path, "fanduel")
    key = "nba", "draftkings"
    initial = read()
    orig, join = feed._published, feed._join
    reached, release, queued = threading.Event(), threading.Event(), threading.Event()
    seen = []
    count = 200 if change == "current" else 13

    def hold(sport, site, now):
        snapshot = orig(sport, site, now)
        if site != key[1]:
            return snapshot
        seen.append(threading.get_ident())
        reached.set()
        assert release.wait(20)
        return snapshot

    def enter(which):
        group, first = join(which)
        if group and which == key and group.waiters == count-1:
            queued.set()
        return group, first

    monkeypatch.setattr(feed, "_READ_WAIT_SECONDS", 20)
    monkeypatch.setattr(feed, "_published", hold)
    monkeypatch.setattr(feed, "_join", enter)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(desk, "_IMPORTS", slots)
    with slots, ThreadPoolExecutor(count) as workers:
        jobs = [workers.submit(feed.read, *key, NOW, encoded=True)]
        try:
            assert reached.wait(4)
            jobs.extend(workers.submit(feed.read, *key, NOW, encoded=True) for _ in range(count-1))
            assert queued.wait(10)
            assert len(seen) == 1 and read("fanduel")["available"]
            monkeypatch.setattr(feed, "_READ_WAIT_LIMIT", count-1)
            assert read() == PENDING
            if change == "withdrawn":
                file.rename(tmp_path / "retired.csv")
            if change == "locked":
                monkeypatch.setattr(feed.time, "time", lambda: END)
        finally:
            release.set()
        replies = [job.result() for job in jobs]
        if change == "current":
            assert all(result is replies[0] for result in replies)
            assert json.loads(replies[0]) == initial
        else:
            assert replies == [NO]*count
    assert len(seen) == 1 and not feed._READERS
    monkeypatch.setattr(feed.time, "time", lambda: NOW)
    publish(tmp_path)
    assert read()["available"] and not feed._READERS


def test_bounded_wait_and_busy_release_all_tickets(tmp_path, monkeypatch):
    key = "nba", "draftkings"
    publish(tmp_path)
    monkeypatch.setattr(feed, "_READ_WAIT_SECONDS", 0)
    with monkeypatch.context() as m:
        group = feed._Flight()
        m.setitem(feed._READERS, key, group)
        assert read() == PENDING
        assert group.waiters == 0
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(feed, "_OPERATORS", slots)
    with slots:
        assert read() == PENDING and not feed._READERS
    assert read()["available"] and not feed._READERS

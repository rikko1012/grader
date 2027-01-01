"""Synthetic salaries, private pytest directories and a frozen reader clock."""
import hashlib
import json
import os

import pytest

from tools import desk_slates as cli
from tests.test_desk_slates_0101 import DK, FD, GAMES, LOCK, LATER, END, NOW, local, write  # noqa: F401


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "private"
    path.mkdir(mode=0o700)
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(path))
    return path


@pytest.fixture
def command(folder, tmp_path, capsys):
    def invoke(*args, ok=True):
        status = cli.main(list(map(str, args)))
        output, error = capsys.readouterr()
        for private in (str(tmp_path), "private_note", "A Player", "12345", "account@example.invalid"):
            assert private not in output+error
        if ok:
            assert status == 0 and not error
            return json.loads(output)
        assert status == 2 and error and not output
    return invoke


def publish(command, *args):
    preview = command(*args)
    assert preview["action"] == "preview"
    doc = command(*args, "--publish", preview["candidate"], "--expect", preview["current"])
    assert doc["action"] == "published" and doc["current"] == preview["candidate"]
    return doc["current"]


@pytest.mark.parametrize("site", ["draftkings", "fanduel"])
def test_preview_publish_replace_and_exact_withdrawal(command, folder, tmp_path, site):
    source = write(tmp_path/"slate.csv", DK if site == "draftkings" else FD)
    args = ["nba", site, "--csv", source]
    if site == "fanduel":
        args += ["--games", write(tmp_path/"games.json", json.dumps(GAMES))]
    preview = command(*args, "--dry-run")
    assert preview["current"] == "empty" and preview["players"] == 2 and preview["start"] == LOCK
    assert not list(folder.iterdir())
    before = publish(command, *args)
    one = cli.feed.read("nba", site, NOW)
    assert one["revision"] == before and one["available"] and one["until"] == END*1000
    assert one["players"][0]["salary"] == 5000
    if site == "fanduel":
        data = (folder/"nba-fanduel.csv").read_bytes()
        assert b"private_note" not in data and b"Injury Details" not in data
        assert json.loads((folder/"nba-fanduel.json").read_text()) == {
            "start": LOCK, "games": GAMES, "sha256": hashlib.sha256(data).hexdigest()}
    command(*args, "--publish", before, "--expect", before, ok=False)
    write(source, source.read_bytes().replace(b"5000", b"5500"))
    command(*args, "--publish", before, "--expect", "empty", ok=False)
    after = publish(command, *args)
    command("nba", site, "--withdraw", before, ok=False)
    assert cli.feed.read("nba", site, NOW)["players"][0]["salary"] == 5500
    assert command("nba", site)["current"] == after != before
    assert command("nba", site, "--withdraw", after)["action"] == "withdrawn"
    assert not cli.feed.read("nba", site, NOW)["available"] and not list(folder.iterdir())
    command("nba", site, "--withdraw", "empty", ok=False)


@pytest.mark.parametrize("data", [
    DK.replace("01/01/2031", "12/31/2030"), DK.replace("A Player", "account@example.invalid"),
    DK.replace("Position,Name", "Entry ID,Name"), DK.replace("5000", "=2500+2500"),
    DK.replace("01/01/2031 08:00PM", "11/02/2031 01:30AM"), b"x"*(512*1024+1), b"",
], ids=["locked", "private", "entry", "formula", "dst-fold", "oversize", "empty"])
def test_dk_invalid_input_never_published(command, tmp_path, folder, data):
    command("nba", "draftkings", "--csv", write(tmp_path/"source.csv", data), ok=False)
    assert not list(folder.iterdir())


@pytest.mark.parametrize("other", [
    [], ["--start", "2031-01-01T10:00:00Z"], ["--start", "2031-01-02T12:00:00"],
    ["--start", LOCK, "--start", LATER], ["--games", '{"MIN@DEN":"'+LOCK+'"}'],
    ["--games", '{"MIN@DEN":"'+LOCK+'","MIN@DEN":"'+LATER+'","IND@BOS":"'+LATER+'"}'],
    ["--games", json.dumps(GAMES), "--start", LATER],
])
def test_fd_requires_one_unambiguous_schedule(command, tmp_path, other):
    args = list(other)
    if "--games" in args:
        args[1] = write(tmp_path/"games.json", args[1])
    command("nba", "fanduel", "--csv", write(tmp_path/"pool.csv", FD), *args, ok=False)


def test_limited_inputs_and_private_destination(command, folder, tmp_path, monkeypatch):
    fd = write(tmp_path/"pool.csv", FD)
    command("nba", "fanduel", "--csv", "pool.csv", "--start", LOCK, ok=False)
    command("nba", "fanduel", "--csv", tmp_path/"sub"/".."/"pool.csv", "--start", LOCK, ok=False)
    command("nhl", "fanduel", "--csv", fd, "--start", LOCK, ok=False)
    command("tennis", "draftkings", "--csv", fd, ok=False)
    command("nba", "fanduel", "--csv", write(fd, FD.replace("Tier", "Member ID")), "--start", LOCK, ok=False)
    command("nba", "fanduel", "--csv", write(fd, FD.replace("A Player", "account@example.invalid")),
            "--start", LOCK, ok=False)
    command("nba", "fanduel", "--csv", write(fd, b"x"*1_000_001), "--start", LOCK, ok=False)
    dk = write(tmp_path/"pool.csv", DK)
    os.link(dk, tmp_path/"duplicate.csv")
    command("nba", "draftkings", "--csv", dk, ok=False)
    (tmp_path/"duplicate.csv").unlink()
    os.link(dk, folder/"nba-draftkings.csv")
    command("nba", "draftkings", ok=False)
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR")
    command("nba", "draftkings", "--csv", dk, ok=False)


def test_source_age_is_not_reset(command, tmp_path, folder):
    path = tmp_path/"salary.csv"
    args = ["nba", "draftkings", "--csv", path]
    for stamp in (NOW+10, NOW-86400):
        write(path, DK, stamp)
        command(*args, ok=False)
    write(path, DK, NOW-86398)
    publish(command, *args)
    assert cli.feed.read("nba", "draftkings", NOW)["until"] == (NOW+2)*1000
    assert not cli.feed.read("nba", "draftkings", NOW+2)["available"]


@pytest.mark.parametrize("event", ["writer", "expiry", "changed"])
def test_final_check_after_staging(command, tmp_path, folder, monkeypatch, event):
    args = ["nba", "draftkings", "--csv", write(tmp_path/"source.csv", DK)]
    revision = command(*args)["candidate"]
    stage = cli._stage
    output = folder/"nba-draftkings.csv"

    def interrupt(*a):
        stage(*a)
        if event == "expiry":
            monkeypatch.setattr(cli.feed.time, "time", lambda: END)
        elif event == "changed":
            write(output, DK.replace("5000", "5200"))
        else:
            # Concurrent attempt sees the same vacant slot and same approved
            # candidate but cannot enter the critical section.
            assert cli.main([str(x) for x in args]+["--publish", revision, "--expect", "empty"]) == 2
            raise OSError("abort first writer")

    monkeypatch.setattr(cli, "_stage", interrupt)
    command(*args, "--publish", revision, "--expect", "empty", ok=False)
    assert not (folder/".desk-slate-writer").exists()
    if event == "changed":
        assert b"5200" in output.read_bytes()
    else:
        assert not output.exists()


@pytest.mark.parametrize("has_old,issue", [(False, "rename"), (True, "rename"), (True, "lock")])
def test_interrupted_fd_commit_never_exposes_mixed_pair(command, tmp_path, folder, monkeypatch, has_old, issue):
    path = write(tmp_path/"pool.csv", FD)
    args = ["nba", "fanduel", "--csv", path, "--start", LATER]
    old = publish(command, *args) if has_old else "empty"
    # A lock-only edit leaves the CSV checksum unchanged.
    args[-1] = LOCK
    new = command(*args)["candidate"]
    rename = os.replace
    observed = []

    def fault(src, dst):
        if issue == "lock" and src.name == "0" and dst.name == "nba-fanduel.csv":
            rename(src, dst)
            observed.append(cli.feed.read("nba", "fanduel", NOW))
            monkeypatch.setattr(cli.feed.time, "time", lambda: END)
            return
        if issue == "rename" and src.name == "1" and dst.name == "nba-fanduel.json":
            observed.append(cli.feed.read("nba", "fanduel", NOW))
            raise OSError("interrupted")
        return rename(src, dst)

    monkeypatch.setattr(cli.os, "replace", fault)
    command(*args, "--publish", new, "--expect", old, ok=False)
    assert observed == [{"available": False}]
    assert command("nba", "fanduel")["current"] == old
    assert cli.feed.read("nba", "fanduel", NOW).get("revision", "empty") == old


@pytest.mark.parametrize("failure", [MemoryError, OSError])
def test_failed_stream_creation_is_private_releases_descriptor_and_preserves_slate(
        command, tmp_path, folder, monkeypatch, failure):
    path = write(tmp_path/"pool.csv", DK)
    args = ["nba", "draftkings", "--csv", path]
    old = publish(command, *args)
    write(path, DK.replace("5000", "5200"))
    new = command(*args)["candidate"]
    seen = []

    def interrupt(fd, *a, **kw):
        if "wb" in a:
            seen.append(fd)
            raise failure("private_note " + str(tmp_path))
        return original(fd, *a, **kw)

    original = cli.os.fdopen
    with monkeypatch.context() as m:
        m.setattr(cli.os, "fdopen", interrupt)
        command(*args, "--publish", new, "--expect", old, ok=False)
    assert len(seen) == 1
    with pytest.raises(OSError):
        os.fstat(seen[0])
    assert not (folder/".desk-slate-writer").exists()
    assert command("nba", "draftkings")["current"] == old
    assert publish(command, *args) == new


@pytest.mark.parametrize("site,ext", [("draftkings", "csv"), ("fanduel", "csv"), ("fanduel", "json")])
@pytest.mark.parametrize("empty", [False, True])
def test_repair_only_the_unchanged_unservable_file(command, folder, tmp_path, monkeypatch, site, ext, empty):
    target = folder / ("nba-" + site + "." + ext)
    bound = 8192 if ext == "json" else cli.feed._LIMIT[site]
    source = write(tmp_path/"input.csv", DK if site == "draftkings" else FD)
    args = ["nba", site, "--csv", source]
    if site == "fanduel":
        args += ["--start", LOCK]
    valid = publish(command, *args)
    target.write_bytes(b"" if empty else b"x" * (bound + 1))
    assert not cli.feed.read("nba", site, NOW)["available"]
    read = cli.feed._read_file

    def observe(path, proof):
        if path == target:
            assert 0 < proof[2] <= bound
        return read(path, proof)

    monkeypatch.setattr(cli.feed, "_read_file", observe)
    damaged = command("nba", site)["current"]
    assert damaged.startswith("repair-") and command(*args)["current"] == damaged
    command(*args, "--publish", valid, "--expect", "empty", ok=False)
    target.write_bytes(b"y" * (bound + 2))
    command(*args, "--publish", valid, "--expect", damaged, ok=False)
    assert target.stat().st_size == bound + 2
    assert command("nba", site)["current"] != damaged
    assert publish(command, *args) == valid
    assert cli.feed.read("nba", site, NOW)["revision"] == valid
    target.write_bytes(b"")
    token = command("nba", site)["current"]
    command("nba", site, "--withdraw", token)
    assert not list(folder.iterdir())

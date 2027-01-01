"""Local operator tool. Run python -m tools.desk_slates --help on the host."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys

import workspace_desk_slates as feed
from tools import desk_fixture_slate as fixtures


class Refused(Exception):
    """Only fixed, non-sensitive diagnostics may reach the console."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("Check the command with --help.")


def _revision(sport, site, pieces):
    # Same public content identifier as workspace_desk_slates._published.
    raw, *manifest = pieces
    body = raw + b"\0" + (manifest[0] if manifest else b"")
    return hashlib.sha256((sport+"|"+site+"|").encode("ascii")+body).hexdigest()[:32]


def _file(path, limit):
    proof = feed._fingerprint(path.lstat())
    if not 0 < proof[2] <= limit:
        raise Refused("Empty or oversized input.")
    return feed._read_file(path, proof), proof


def _input(name, extension, limit, root):
    path = Path(name)
    if (not path.is_absolute() or ".." in path.parts or path.suffix.lower() != extension
            or not name.isprintable() or name.startswith(("//", "\\\\")) or root in path.parents
            or os.name == "nt" and (len(path.drive) != 2 or ":" in name[2:])):
        raise Refused("Use an absolute local input path outside the publication directory.")
    if any(feed._reparse(p.lstat()) for p in path.parents):
        raise Refused("Directory links are not accepted.")
    data, proof = _file(path, limit)
    if not 0 <= feed.time.time()-proof[3]/1e9 < feed._MAX_AGE:
        raise Refused("Use a fresh export and fresh game times.")
    return data, proof[3]


def _fan(raw, args, root, stamp):
    if not (args.start or args.games):
        raise Refused("FanDuel requires --start or --games.")
    meta = {}
    if args.games:
        data, when = _input(args.games, ".json", 8192, root)
        stamp = min(stamp, when)
        games = json.loads(data.decode("utf-8-sig"), object_pairs_hook=feed._unique)
        if not isinstance(games, dict) or not games:
            raise ValueError
        meta["games"] = {k: feed.fanduel._utc(v) for k, v in games.items()}
    meta["start"] = feed.fanduel._utc(args.start) if args.start else min(meta["games"].values())

    # Strip unused columns such as injury notes and exposure preferences.
    # An entry file must never be converted into a shared player list.
    text = raw.decode("utf-8-sig")
    header = next(csv.reader(io.StringIO(text), strict=True))
    if not {h.strip().lower() for h in header} <= feed._FD_FIELDS:
        raise ValueError
    fields = ("id", "position", "nickname", "salary", "game", "team", "opponent",
              "injury indicator", "roster position", "fppg", "played")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fields, extrasaction="ignore")
    writer.writeheader()
    for row in feed.fanduel._rows(text):
        if row.get("played") == "0" and row.get("fppg", "").lower() == "nan":
            row["fppg"] = ""
        if (any(value and (not value.isprintable() or value[0] in "=+-@")
                for key, value in row.items() if key in fields and key != "fppg")
                or not re.fullmatch(r"[0-9]{0,4}", row.get("played", ""))
                or not re.fullmatch(r"(?:-?[0-9]{1,3}(?:\.[0-9]{1,16})?)?", row.get("fppg", ""))):
            raise ValueError
        writer.writerow(row)
    raw = output.getvalue().encode()
    if args.fixture_slate:
        data, when = _input(args.fixture_slate, ".json", 1_000_000, root)
        slate, _ = feed.fanduel.import_csv(output.getvalue(), args.sport, start=meta["start"])
        try:
            snapshot = json.loads(data.decode("utf-8-sig"), object_pairs_hook=feed._unique)
            now = feed.time.time()
            if not 0 <= now - when/1e9 < fixtures.MAX_AGE:
                raise ValueError
            meta["games"], observed = fixtures.resolve(slate, snapshot, args.start, now)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            raise Refused("Use a fresh Sports slate matching every FanDuel game and lock, or supply verified --games.") from None
        stamp = min(stamp, when, observed)
    meta["sha256"] = hashlib.sha256(raw).hexdigest()
    return [raw, json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()], stamp


def _candidate(args, root):
    raw, stamp = _input(args.csv, ".csv", feed._LIMIT[args.site], root)
    parts = [raw]
    if args.site == "fanduel":
        if args.sport not in ("nba", "nfl"):
            raise Refused("Automatic FanDuel lineups support NBA and NFL.")
        parts, stamp = _fan(raw, args, root, stamp)
    elif args.start or args.games:
        raise Refused("DraftKings game times come from the salary file.")
    if len(parts[0]) > feed._LIMIT[args.site] or (len(parts) == 2 and len(parts[1]) > 8192):
        raise ValueError
    doc = feed._normalize(args.sport, args.site, parts[0], parts[1] if len(parts) == 2 else b"")
    slate = doc["slate"]
    lock = datetime.fromisoformat(slate["start"].replace("Z", "+00:00")).timestamp()
    until = int(1000 * min(lock, stamp/1e9 + feed._MAX_AGE))
    summary = dict(candidate=_revision(args.sport, args.site, parts), start=slate["start"],
                   until=until, games=len(slate["games"]), players=len(doc["players"]), format=slate["format"])
    if args.site == "fanduel":
        if args.fixture_slate:
            summary["fixture_games"] = {game["id"]: game["start"] for game in slate["games"]}
        if warning := fixtures.warning(slate):
            summary["warnings"] = [warning]
    return parts, stamp, summary


def _current(args, files):
    parts, proofs = [], []
    unservable = False
    for path, limit in files:
        try:
            info = path.lstat()
        except FileNotFoundError:
            raw, proof = b"", None
        else:
            # Never open oversized files. Links and non-files still fail
            # closed, even if their sizes suggest an empty publication.
            proof = feed._fingerprint(info)
            if 0 < proof[2] <= limit:
                raw = feed._read_file(path, proof)
            else:
                raw, unservable = b"", True
        parts.append(raw)
        proofs.append(proof)
    # Preserve the same compare-and-swap guarantee for a broken slot. Its
    # recovery token must never be mistaken for a public salary revision.
    if unservable:
        key = (args.sport, args.site, proofs, _revision(args.sport, args.site, parts))
        token = hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()[:32]
        return "repair-" + token, proofs
    # Also identify incomplete pairs so an operator can explicitly repair
    # or remove them. A missing half is never treated as an empty slot.
    return (_revision(args.sport, args.site, parts) if any(proofs) else "empty"), proofs


def _stage(path, data, stamp):
    flags = os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    try:
        # Keep ownership even if allocating the buffered stream fails.
        with os.fdopen(fd, "wb", closefd=False) as handle:
            if handle.write(data) != len(data):
                raise OSError("Incomplete slate write")
            handle.flush()
            os.fsync(fd)
    finally:
        os.close(fd)
    os.utime(path, ns=(stamp, stamp))
    if _file(path, len(data))[0] != data:
        raise ValueError


def _apply(files, proofs, work, until):
    # The manifest is the last commit point. Remove it *first* for FD,
    # even when only the lock changes and both CSV digests are identical.
    paths = [path for path, _ in files]
    if until is None:
        for path, proof in reversed(list(zip(paths, proofs))):
            if proof:
                path.unlink()
        return
    if len(paths) == 1:
        os.replace(work / "0", paths[0])
        return
    backups = []
    try:
        for path, proof in reversed(list(zip(paths, proofs))):
            if proof:
                saved = work / path.name
                os.replace(path, saved)
                backups.append((saved, path))
        os.replace(work / "0", paths[0])
        if int(feed.time.time()*1000) >= until:
            raise TimeoutError
        os.replace(work / "1", paths[1])
    except (OSError, MemoryError):
        if not proofs[0]:
            paths[0].unlink(missing_ok=True)
        for saved, path in reversed(backups):
            os.replace(saved, path)
        raise
    for saved, _ in backups:
        saved.unlink()


def run(args):
    if args.sport not in feed.desk.DFS_SPORTS or args.site not in feed._LIMIT:
        raise ValueError
    if args.fixture_slate and (args.site != "fanduel" or not args.csv or not args.start or args.games):
        raise Refused("Use --fixture-slate with a FanDuel --csv and confirmed --start, without --games.")
    root = feed._root()
    directory = root[0]
    web = Path(__file__).resolve().parents[1] / "web"
    if (directory == web or web in directory.parents
            or os.name == "posix" and directory.stat().st_mode & 0o022):
        raise Refused("Use a private directory outside the web root.")
    base = directory / (args.sport + "-" + args.site)
    files = [(base.with_suffix(".csv"), feed._LIMIT[args.site])]
    if args.site == "fanduel":
        files.append((base.with_suffix(".json"), 8192))
    current, proofs = _current(args, files)
    output = dict(sport=args.sport, site=args.site, current=current, action="inspect")
    if bool(args.publish) != bool(args.expect) or (args.withdraw and args.csv) or (
            not args.csv and (args.dry_run or args.publish or args.games or args.start)):
        raise Refused("Preview the CSV, then supply both --publish and --expect, or only --withdraw.")
    parts = []
    if args.csv:
        parts, stamp, summary = _candidate(args, directory)
        output.update(summary, action="preview")
        if int(feed.time.time()*1000) >= summary["until"]:
            raise Refused("This slate has locked or expired.")
    if not (args.publish or args.withdraw):
        return output
    if (current != (args.withdraw or args.expect) or args.withdraw == "empty"
            or args.publish and (args.publish != summary["candidate"] or args.publish == current)):
        raise Refused("Revision mismatch or unchanged contents. Preview again.")

    # Exclusive mkdir serializes all local operators, including creation of
    # a vacant slot. A hard interruption leaves a visible, fail-closed lock.
    work = directory / ".desk-slate-writer"
    work.mkdir(mode=0o700)
    try:
        for i, data in enumerate(parts):
            _stage(work / str(i), data, stamp)
        # A withdrawal or fixture expiry during staging still vetoes this publication.
        if args.fixture_slate and _candidate(args, directory) != (parts, stamp, summary):
            raise Refused("Fixture inputs changed. Preview again.")
        if (feed._root() != root or _current(args, files) != (current, proofs)
                or parts and int(feed.time.time()*1000) >= summary["until"]):
            raise Refused("Publication changed or expired. Preview again.")
        _apply(files, proofs, work, output.get("until"))
    finally:
        for slot in ("0", "1"):
            (work / slot).unlink(missing_ok=True)
        work.rmdir()  # Never recursively remove an interrupted backup.
    output.update(action="published" if parts else "withdrawn", current=args.publish or "empty")
    return output


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("sport", choices=feed.desk.DFS_SPORTS)
    parser.add_argument("site", choices=tuple(feed._LIMIT))
    for name in ("csv", "start", "games", "expect"):
        parser.add_argument("--"+name)
    parser.add_argument("--fixture-slate", metavar="PATH",
                        help="Resolve a local NBA or NFL Sports slate.json against the confirmed FanDuel --start")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--dry-run", action="store_true", help="Preview only (the default for CSV inputs)")
    actions.add_argument("--publish", metavar="CANDIDATE")
    actions.add_argument("--withdraw", metavar="CURRENT")
    try:
        argv = sys.argv[1:] if argv is None else argv
        keys = [s.partition("=")[0] for s in argv if s.startswith("--")]
        if len(keys) != len(set(keys)) or any(not a or (a.startswith("--") and a.endswith("=")) for a in argv):
            raise Refused("Supply each option once, with its value.")
        print(json.dumps(run(parser.parse_args(argv))))
    except Refused as error:
        print(str(error), file=sys.stderr)
        return 2
    except feed._INVALID + (OSError, MemoryError):
        print("Check the salary export, game times, private paths and writer lock.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

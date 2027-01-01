"""Bounded background league aggregates. No provider requests or forecast writes."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

from . import config

SPORTS = ("nba", "nhl", "cbb", "nfl", "soccer", "tennis", "cfb", "valorant", "cod", "wnba", "mlb")
MAX_BYTES = 6 * 1024 * 1024
EXPIRY = 24 * 3600
REFRESH = 3 * 3600


def enabled():
    return os.getenv("SCOUT_ROLE_AVERAGES", "1") == "1"


def folder():
    return Path(config.DATA_DIR) / "role-averages"


def _write(path, data):
    # Single writer via the scheduler. A kill leaves at most one replaceable scratch file.
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _build(sport, seconds):
    root = Path(config.DATA_DIR) / "new_sports"
    if sport in ("nba", "nfl"):
        from . import role_league
        return role_league.build(root, sport, seconds=seconds)
    if sport in ("soccer", "tennis"):
        from . import role_court
        if sport == "soccer":
            # A small share of the turn for what teams allowed (research index); nearly nothing once its archive is read.
            from . import soccer_allowed
            began = time.monotonic()
            try:
                soccer_allowed.update(min(6, seconds / 4))
            except Exception:
                pass  # an extra for another file: role averages never wait for it
            seconds -= time.monotonic() - began
        return role_court.build(sport, seconds=seconds)
    path = root / sport / "history.db"
    if not path.is_file():
        return None
    from .new_sports import role_league
    at = datetime.now(timezone.utc)
    deadline = time.monotonic() + seconds
    if sport == "cod":
        return role_league.build(path, sport, at.isoformat(), deadline=deadline)
    # Save only sums and counts between complete player groups. Long reads
    # resume at the next player, with one frozen lookback and import cutoff.
    checkpoint = folder() / (sport + ".progress")
    page = {}
    try:
        if checkpoint.stat().st_size <= MAX_BYTES:
            saved = json.loads(checkpoint.read_bytes())
            prior = datetime.fromisoformat(saved["partial"]["as_of"])
            if (saved["partial"]["sport"] == sport and saved.get("version") == 1
                    and 0 <= (at - prior).total_seconds() < EXPIRY // 2):
                page, at = saved, prior
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        item = role_league.build(path, sport, at.isoformat(), deadline=deadline, page=page)
    except (KeyError, ValueError, TypeError):
        checkpoint.unlink(missing_ok=True)
        raise
    if item is None and page.get("next"):
        page.update(after=page.pop("next"), version=1)
        data = json.dumps(page, separators=(",", ":"), allow_nan=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("checkpoint over budget")
        _write(checkpoint, data)
        return None
    checkpoint.unlink(missing_ok=True)
    return item


def _publish(path, sport, item):
    if not item or not (item.get("cohorts") or item.get("competitions")):
        return "waiting"
    if item["sport"] != sport:
        raise ValueError("league mismatch")
    data = json.dumps(item, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        raise ValueError("snapshot over budget")
    _write(path, data)
    return "published"


def run(seconds=42):
    if not enabled():
        return {}
    directory = folder()
    directory.mkdir(parents=True, exist_ok=True)
    cursor = directory / "cursor"
    try:
        start = int(cursor.read_text()) % len(SPORTS)
    except (OSError, ValueError):
        start = 0
    until = time.monotonic() + min(seconds, 42)
    report = {}
    for i in range(start, start + len(SPORTS)):
        remaining = until - time.monotonic()
        if remaining < 9:
            break
        sp = SPORTS[i % len(SPORTS)]
        file = directory / (sp + ".json")
        # Partial competition coverage should continue on the next idle slot.
        interval = REFRESH
        if sp in ("soccer", "tennis"):
            from .expansion_board import root
            try:
                resume = json.loads((root(sp) / "role-league" / "resume.json").read_bytes())
                if resume:
                    interval = 900
            except (OSError, ValueError):
                pass
            if sp == "soccer":
                from . import soccer_allowed
                if soccer_allowed.pending():
                    interval = 900
        if file.exists() and 0 <= time.time() - file.stat().st_mtime < interval:
            continue
        _write(cursor, str((i + 1) % len(SPORTS)).encode())
        try:
            report[sp] = _publish(file, sp, _build(sp, min(28, remaining - 1)))
        except Exception as exc:
            # A single bad/missing source never invalidates the previous complete file.
            report[sp] = type(exc).__name__
    return report


def snapshot(req):
    """Authenticated member read of saved position groupings, counts and means only."""
    sp = req.query.get("sport")
    if not enabled() or sp not in SPORTS:
        return 404, {"error": "not_found"}
    path = folder() / (sp + ".json")
    try:
        info = path.stat()
        if 0 <= time.time() - info.st_mtime <= EXPIRY and 0 < info.st_size <= MAX_BYTES:
            with path.open("rb") as f:
                body = f.read(MAX_BYTES + 1)
            if len(body) <= MAX_BYTES:
                return 200, body
    except OSError:
        pass
    return 200, {"sport": sp, "state": "waiting"}


if __name__ == "__main__":
    report = run()
    print(json.dumps(report))
    if report and all(v not in ("waiting", "published") for v in report.values()):
        raise SystemExit(1)

"""PG-06. Worker-only error analysis, never a gate on publication.

The two windows are based on game start, not when a late correction arrived.
Compare only identical version, platform, scope, variant, letter and direction.
No player, member, offer, feature payload, transaction or raw exception leaves
a worker. Distinct games are counts, not an assumption of independence.
"""

from __future__ import annotations
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from collections import Counter
from datetime import datetime
from itertools import islice

DAY = 86400
NEW = ("cbb", "cfb", "nhl", "wnba", "mlb", "valorant", "cod")
SOURCES = ("cs2", "lol", "dota", "soccer", "tennis", "nba", "nfl", "new")
SCHEMA = "quality-1213-v1"
MAX_BYTES = 12 * 1024 * 1024
MAX_GROUPS = 8000
MAX_ROWS = 300_000
PAGE = 60
DIMS = "sport version market scope provider variant record side grade restriction".split()


def _str(x):
    return isinstance(x, str) and 0 < len(x.strip()) <= 176 and x.isprintable()


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def chance(x):
    return number(x) and 0 <= x <= 1


def stamp(value):
    if number(value):
        return float(value)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if not dt.tzinfo:
        raise ValueError("timezone")
    return dt.timestamp()


def tag(*values):
    return hashlib.sha256(
        json.dumps(values, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def loss(p, y):
    return -math.log(max(1e-6, min(1 - 1e-6, p if y else 1 - p)))


def _mean(s, n):
    return round(s / n, 7) if n else None


class Sample:
    __slots__ = "events n wins p brier ll zero_w zero_l miss_w miss_l bands base_n error line pairs".split()

    def __init__(self):
        self.events = set()
        self.bands = {}
        self.pairs = {}
        self.n = self.wins = self.p = self.brier = self.ll = self.zero_w = self.zero_l = self.miss_w = (
            self.miss_l
        ) = self.base_n = self.error = self.line = 0

    def add(self, r):
        p = r["p"]
        y = int(r["result"] == "win")
        ll = loss(p, y)
        b = (p - y) ** 2
        self.events.add(r["event"])
        self.wins += y
        self.n += 1
        self.p += p
        self.brier += b
        self.ll += ll
        if r.get("gate") == "zero":
            self.zero_w += y
            self.zero_l += 1 - y
        if r.get("gate") == "hold":
            self.miss_w += y
            self.miss_l += 1 - y
        band = str(min(95, int((p * 100 + 1e-9) // 5) * 5))
        v = self.bands.setdefault(band, [0, 0, 0])
        v[0] += 1
        v[1] += p
        v[2] += y
        x = r.get("actual")
        error = None
        if number(x) and number(r.get("base")) and number(r.get("line")):
            error = abs(r["base"] - x)
            self.base_n += 1
            self.error += error
            self.line += abs(r["line"] - x)
        for label, value in (r.get("rivals") or {}).items():
            if not _str(label):
                continue
            if isinstance(value, tuple):
                q, mu = value
            else:
                q, mu = value, None
            if not chance(q):
                continue
            pair = self.pairs.setdefault(label, [0, 0, 0, 0, 0, 0, 0, 0])
            pair[0] += 1
            pair[1] += (q - y) ** 2 - b
            pair[2] += loss(q, y) - ll
            if error is not None and number(mu):
                pair[3] += 1
                pair[4] += abs(mu - x) - error
            pair[5] += ll
            pair[6] += b
            pair[7] += y

    def metrics(self):
        n = self.n
        return dict(
            n=n,
            events=len(self.events),
            wins=self.wins,
            chance=_mean(self.p, n),
            hit=_mean(self.wins, n),
            gap=_mean(self.p - self.wins, n),
            brier=_mean(self.brier, n),
            log_loss=_mean(self.ll, n),
            projection_count=self.base_n,
            mae=_mean(self.error, self.base_n),
            line_mae=_mean(self.line, self.base_n),
            zero_would_win=self.zero_w,
            zero_would_lose=self.zero_l,
            held_would_win=self.miss_w,
            held_would_lose=self.miss_l,
            bands={k: dict(n=a, chance=_mean(b, a), hit=_mean(c, a)) for k, (a, b, c) in self.bands.items()},
            ece=_mean(sum(abs(b - c) for a, b, c in self.bands.values()), n),
            pairs={
                k: dict(
                    n=a,
                    brier_change=_mean(b, a),
                    log_loss_change=_mean(c, a),
                    projection_count=d,
                    mae_change=_mean(e, d),
                    original_log_loss=_mean(g, a),
                    original_brier=_mean(h, a),
                    hit=_mean(i, a),
                )
                for k, (a, b, c, d, e, g, h, i) in self.pairs.items()
            },
        )


class Bound(Exception):
    pass


def _file(root, source):
    return Path(root) / (SCHEMA + "-" + source + ".jsonl")


def _meta(file):
    head = file.readline(8193)
    if not head.endswith(b"\n") or len(head) > 8192:
        raise ValueError("header")
    return json.loads(head)


def _output(groups):
    for k in sorted(groups):
        g = dict(zip(DIMS, k))
        prior, recent = (m.metrics() for m in groups[k])
        g.update(prior=prior, recent=recent, log_loss_change=None)
        if prior["n"] and recent["n"]:
            g["log_loss_change"] = round(recent["log_loss"] - prior["log_loss"], 7)
        yield g


def _allowed(source):
    return NEW if source == "new" else (source,)


def _scan(source, stream, now, end):
    counts, issues = Counter(), Counter()
    groups = {}
    seen = outside = rejected = 0
    for r in stream:
        seen += 1
        if seen > MAX_ROWS or (seen % 256 == 1 and time.monotonic() > end):
            raise Bound
        if r is None:
            rejected += 1
            continue
        try:
            at = stamp(r["at"])
            if at <= now - 14 * DAY or at > now:
                outside += 1
                continue
            result = r["result"]
            if result not in ("win", "loss", "push", "void", "pending") or r.get("sport") not in _allowed(
                source
            ):
                raise ValueError("unidentified")
            if result in ("void", "pending"):
                counts[result] += 1
                continue
            side = r.get("side")
            x, ln = r.get("actual"), r.get("line")
            if number(x) and number(ln):
                if (x == ln) != (result == "push") or (
                    side in ("over", "under")
                    and x != ln
                    and ((x > ln) == (side == "over")) != (result == "win")
                ):
                    raise ValueError("settlement")
            if result == "push":
                counts[result] += 1
                continue
            if r.get("skip"):
                issues[r["skip"]] += 1
                counts[result] += 1
                continue
            k = tuple((r.get(c) or "unspecified") if c == "restriction" else r.get(c) for c in DIMS)
            if (
                not all(_str(x) for x in k)
                or not r.get("event")
                or side not in ("over", "under")
                or not chance(r.get("p"))
            ):
                raise ValueError("fields")
            hash(r["event"])
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            rejected += 1
            continue
        if k not in groups:
            if len(groups) >= MAX_GROUPS:
                raise Bound
            groups[k] = (Sample(), Sample())
        groups[k][int(at > now - 7 * DAY)].add(r)
        counts[result] += 1
    return dict(
        schema=SCHEMA,
        source=source,
        as_of=now,
        seen=seen,
        outside=outside,
        rejected=rejected,
        group_count=len(groups),
        status_counts=dict(counts),
        exclusions=dict(issues),
        roi=None,
        release_allowed=False,
    ), groups


def write(root, source, stream, *, now=None, budget=3.0, provenance=None):
    """A daily snapshot replacement. On failure retain the entire prior snapshot."""
    name = None
    try:
        if source not in SOURCES:
            return {"state": "invalid"}
        if os.getenv("SCOUT_QUALITY_1213", "1") == "0":
            return {"state": "off"}
        now = stamp(time.time() if now is None else now)
        path = _file(root, source)
        if path.exists():
            with path.open("rb") as f:
                try:
                    head = _meta(f)
                    if (
                        head["source"] == source
                        and 0 <= now - head["as_of"]
                        and int(head["as_of"] // DAY) == int(now // DAY)
                    ):
                        return {"state": "current"}
                except (KeyError, ValueError, TypeError):
                    pass
        end = time.monotonic() + budget
        if budget <= 0:
            raise Bound
        rows = stream()
        try:
            meta, groups = _scan(source, rows, now, end)
            if provenance is not None:
                meta['provenance'] = provenance()
        finally:
            if hasattr(rows, "close"):
                rows.close()
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix="." + path.name, suffix=".tmp", delete=False
        ) as f:
            name = f.name
            f.write(json.dumps(meta, allow_nan=False).encode() + b"\n")
            if f.tell() > 8192:
                raise Bound
            for item in _output(groups):
                f.write(json.dumps(item, separators=(",", ":"), allow_nan=False).encode() + b"\n")
                if f.tell() > MAX_BYTES or time.monotonic() > end:
                    raise Bound
            if time.monotonic() > end:
                raise Bound
        os.replace(name, path)
        name = None
        return {"state": "ready", "rows": meta["seen"], "groups": len(groups)}
    except Bound:
        return {"state": "deferred"}
    except Exception as exc:
        return {"state": "error", "reason": type(exc).__name__}
    finally:
        if name:
            with contextlib.suppress(OSError):
                os.unlink(name)


def read(root, source, *, now=None, page=0, as_of=None):
    if (
        source not in SOURCES
        or not str(page).isascii()
        or not str(page).isdecimal()
        or len(str(page)) > 4
        or int(page) > MAX_GROUPS // PAGE
    ):
        return {"state": "invalid"}
    if os.getenv("SCOUT_QUALITY_1213", "1") == "0":
        return {"state": "off"}
    try:
        now = stamp(time.time() if now is None else now)
        path = _file(root, source)
        if path.stat().st_size > MAX_BYTES:
            return {"state": "invalid"}
        with path.open("rb") as f:
            h = _meta(f)
            if h["schema"] != SCHEMA or h["source"] != source or h["as_of"] > now:
                return {"state": "invalid"}
            if as_of is not None and str(as_of) != str(h["as_of"]):
                return {"state": "changed"}
            i = PAGE * int(page)
            rows = [json.loads(line) for line in islice(f, i, i + PAGE)]
            if len(rows) != max(0, min(PAGE, h["group_count"] - i)):
                return {"state": "invalid"}
            return dict(
                h,
                state="ready" if now - h["as_of"] <= DAY * 1.5 else "stale",
                groups=rows,
                next_page=int(page) + 1 if i + len(rows) < h["group_count"] else None,
            )
    except FileNotFoundError:
        return {"state": "missing"}
    except (OSError, KeyError, ValueError, TypeError):
        return {"state": "invalid"}


def _reader(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.04)


def _trials(path, now):
    # Scope to a single immutable trial per player/market, including no-meeting cases.
    with contextlib.closing(_reader(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA cache_size=-512")
        for r in db.execute(
            """SELECT t.*, g.labels FROM trials t LEFT JOIN groups_v1 g USING(cohort)
                            WHERE t.start>? AND t.start<=?""",
            (now - 14 * DAY, now),
        ):
            try:
                t = json.loads(r["labels"])
                _, sport, provider, market, scope, version, artifact, component, thin, league, variant = t
                y = r["decided"]
                if r["known"] is None or r["known"] > now:
                    result = "pending"
                elif r["actual"] is None:
                    result = "void"
                elif r["line"] == r["actual"]:
                    result = "push"
                elif y in (0, 1):
                    result = "win" if y == 1 else "loss"
                else:
                    raise ValueError
                if not r["at"] < r["start"] or (r["known"] is not None and r["known"] < r["start"]):
                    raise ValueError
                yield dict(
                    sport=sport,
                    provider=provider,
                    market=market,
                    scope=scope,
                    version=version + "@" + tag(t),
                    variant=variant,
                    record="first-feedback-trial",
                    event=r["event"],
                    at=r["start"],
                    side=r["side"],
                    grade=r["grade"],
                    p=r["p"],
                    actual=r["actual"],
                    line=r["line"],
                    base=r["base"],
                    result=result,
                    rivals={"settled-residual": (r["calibrated"], r["candidate"])} if r["games"] > 0 else {},
                )
            except (KeyError, ValueError, TypeError):
                yield None


def feedback(root, source, now=None, budget=2.0):
    try:
        at = stamp(time.time() if now is None else now)
        return write(root, source, lambda: _trials(Path(root) / "residual-v1.db", at), now=at, budget=budget)
    except Exception as exc:
        return {"state": "error", "reason": type(exc).__name__}


def response(root, source, query):
    doc = read(root, source, page=query.get("page", 0), as_of=query.get("as_of"))
    return ({"invalid": 400, "changed": 409}.get(doc["state"], 200), doc)


def after_traces(root, source, now=None, budget=1.0):
    # Called only by existing non-serving writers. No table creation here.
    try:
        if os.getenv("SCOUT_SETTLED_FEEDBACK", "1") == "0":
            return {"state": "off"}
        if not (Path(root) / "residual-v1.db").is_file():
            return {"state": "awaiting_trials"}
        return feedback(root, source, now=now, budget=budget)
    except Exception as exc:
        return {"state": "error", "reason": type(exc).__name__}

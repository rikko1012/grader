"""Compact, price-free PrizePicks alternate inventory from the same complete slate.

This is a disposable side file. It neither occupies the ordinary board's
capacity nor enters quote history, forecasts, settlement or app comparisons.
"""
from collections import defaultdict
import base64
import json
import os
import zlib

from offer_contracts import expansion_context
from . import expansion_offers as adapters
from .contracts import parse_utc

FILE = "pp-alternates.json"
SECOND = "pp-alternates-next.json"
LIMIT = 8_000_000
MAX_ROWS = 18000
MAX_EXTRAS = {"soccer":192, "tennis":64}
MAX_APPEND = 2_500_000


def enabled():
    return os.getenv("SCOUT_EXPANSION_PP_LADDER", "1") == "1"


def _matches(path, sport, stamp):
    # Capture.document and atomic_json put this fixed header before the
    # groups. Read only the prefix to choose a slot. Verify the full file
    # again after opening it, as a publisher may have replaced it.
    header = json.dumps(dict(sport=sport, observed_at=stamp), separators=(",", ":"))[:-1].encode("ascii")
    try:
        with path.open("rb") as stream:
            return stream.read(len(header)) == header
    except FileNotFoundError:
        return False


def _receipt(raw):
    return dict(state="read", at=raw["observed_at"], groups=len(raw["groups"]),
                prices=sum(len(rungs) for _, rungs in raw["groups"]))


def _counts():
    return dict(linked_groups=0, linked_prices=0, extra_groups=0, extra_prices=0,
                more_groups=0, more_prices=0, omitted_groups=0, omitted_prices=0)


def _eligible(p, games):
    try:
        a = p["attributes"]
        if (a.get("odds_type") not in ("demon", "goblin") or not a.get("allowed_wager_types")
                or not str(p["id"]).isdigit()):
            return False
        gid = str(p["relationships"]["game"]["data"]["id"])
        g = games[gid]
        return (a.get("is_live") is False and a.get("in_game") is False and a.get("end_time") is None
                and g.get("is_live") is False and g.get("end_time") is None
                and g.get("status") in ("pre-game", "scheduled")
                and adapters.timestamp(g["start_time"]) == adapters.timestamp(a["start_time"]))
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


class Capture:
    def __init__(self, sport, at):
        self.sport = sport
        self.at = adapters.timestamp(at)
        self.groups, self.seen, self.invalid = {}, {}, set()
        self.portraits = []
        self.actors = {}

    def add(self, body, lid):
        """Before the quote collector downsizes alternates, using the same native parser."""
        if self.sport == "soccer" and self.portraits is not None:
            try:
                from . import expansion_images
                # Observe even unused players. A second owner can invalidate
                # art accepted in an earlier competition of this same read.
                self.portraits.extend(expansion_images._pairs(body, "soccer"))
                for item in body["included"]:
                    if item.get("type") != "new_player":
                        continue
                    pid = "soccer:prizepicks:" + str(item["id"])
                    pl = item["attributes"]
                    actor = pl.get("display_name") or pl.get("name"), pl.get("team"), pl.get("position")
                    if actor != self.actors.setdefault(pid, actor):
                        self.portraits.append((pid, None))
                if len(self.portraits) > MAX_ROWS:
                    self.portraits = None
            except (ValueError, KeyError, TypeError, AttributeError):
                self.portraits = None
        games = {str(g["id"]): g.get("attributes") or {} for g in body["included"] if g["type"] == "game"}
        rows = [p for p in body["data"] if _eligible(p, games)]
        if len(rows) + len(self.seen) > MAX_ROWS:
            raise ValueError("alternate inventory over budget")
        for i in range(0, len(rows), 512):
            batch = {"data":rows[i:i+512], "included":body["included"]}
            for o in adapters.prizepicks(batch, self.sport, self.at, lid if lid not in (82, 5) else None):
                if (not o["offer_id"].isdigit() or not o.get("player") or not o.get("match")
                        or (self.sport == "tennis" and not o.get("opponent"))
                        or (self.sport == "soccer" and len(o["teams"]) != 2)):
                    continue
                key = expansion_context.binding(o)
                if not key:
                    continue
                prior = self.seen.get(o["offer_id"])
                if prior:
                    if prior != (key, o["revision"]):
                        self.invalid.update((key, prior[0]))
                    continue
                self.seen[o["offer_id"]] = key, o["revision"]
                if key not in self.groups:
                    fields = {k:v for k,v in o.items() if k not in (
                        "observed_at","source_updated_at","offer_id","revision","variant","line",
                        "forecast","identity_status","sides")}
                    self.groups[key] = [fields, []]
                base, rungs = self.groups[key]
                sides = (1 if "over" in o["sides"] else 0) + (2 if "under" in o["sides"] else 0)
                if (not sides or o["label"] != base["label"] or o["match"] != base["match"]
                        or len(rungs) >= 32):
                    self.invalid.add(key)
                    continue
                rungs.append([o["variant"], o["line"], sides, o["offer_id"], o["revision"]])

    def document(self):
        groups = []
        for key, (template, rungs) in self.groups.items():
            if key in self.invalid or not rungs:
                continue
            rungs.sort(key=lambda v: (v[1], v[0], v[3]))
            if len({(t, n) for t, n, *_ in rungs}) != len(rungs):
                continue  # a second offer of the same product at one number is ambiguous
            groups.append([template, rungs])
        doc = dict(sport=self.sport, observed_at=self.at, groups=groups)
        if self.portraits:
            photos = _portraits(groups, self.portraits)
            if photos:
                candidate = dict(doc, portraits=photos)
                if len(json.dumps(candidate, separators=(",", ":"))) <= LIMIT:
                    return candidate
        if len(json.dumps(doc, separators=(",", ":"))) <= LIMIT:
            return doc

    def save(self, directory, *, preserve=None):
        from .expansion_history import atomic_json
        doc = self.document()
        if doc is not None:
            path = directory / FILE
            if self.sport == "soccer":
                # The collector writes this before the UD and odds passes.
                # Never replace the published board's slot while it is live,
                # including when the next board fails and is retried.
                old = adapters.timestamp(preserve) if preserve else None
                other = directory / SECOND
                if (_matches(other, self.sport, self.at)
                        or (old and old != self.at and _matches(path, self.sport, old))):
                    path = other
            atomic_json(path, doc)
            return _receipt(doc)


def _portraits(groups, pairs):
    """One permitted image per unambiguous actor. Never select an actor from a filename."""
    from . import expansion_images
    from .pp_portraits import filename_letters
    try:
        eligible = expansion_images._unique(pairs)
        names, blocked, photos = {}, set(), {}
        for fields, _ in groups:
            pid = fields["player_id"]
            url = eligible.get(pid)
            if not url or pid in blocked:
                continue
            actor = fields["player"], fields.get("team"), fields.get("role")
            if (not all(actor) or "+" in actor[0] or names.setdefault(pid, actor) != actor
                    or "/CMBO_group_" in url):
                blocked.add(pid)
                photos.pop(pid, None)
                continue
            if "/images/manual/" in url:
                stem = filename_letters(url.rsplit("/", 1)[-1].rsplit(".", 1)[0])
                name = filename_letters(actor[0])
                if not name or stem.rstrip("0123456789") not in (name, name + name[-1]):
                    continue
            photos[pid] = url
        return photos
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        return {}


def selection(directory, sport, data, instant, *, current=None, front_only=False):
    """Exact standard siblings first. Round-robin the remaining stats by history and start."""
    src = (data.get("sources") or {}).get("prizepicks") or {}
    if (not enabled() or not src.get("combined") or src.get("ok") is not True
            or src.get("carried") or data.get("omitted_offers") or (data.get("invalid_rows") or {}).get("offers")):
        return
    stamp = adapters.timestamp(src["checked_at"])
    if not 0 <= instant - parse_utc(stamp).timestamp() < 300:
        return
    receipt = src.get("ladder") if sport == "soccer" else None
    if receipt is not None and (not isinstance(receipt, dict) or receipt.get("state") != "read"):
        return
    mismatch = dict(at=stamp, state="unmatched", counts=_counts()) if receipt is not None else None
    try:
        raw = current
        if raw is None:
            path = directory / FILE
            if sport == "soccer" and _matches(directory / SECOND, sport, stamp):
                path = directory / SECOND
            if not path.is_file() or path.stat().st_size > LIMIT:
                return mismatch
            raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("observed_at") != stamp or raw.get("sport") != sport:
            return mismatch
        if receipt is not None and receipt != _receipt(raw):
            return mismatch
        block = _join(sport, data, instant, stamp, raw, front_only=front_only)
    except (AttributeError, TypeError, KeyError, ValueError, OSError, OverflowError, IndexError):
        return mismatch
    if not block and receipt is not None:
        return dict(at=stamp, state="empty", counts=_counts())
    return block


def _join(sport, data, instant, stamp, raw, *, front_only=False):
    from .expansion_research import key
    standards, ids = defaultdict(list), set()
    for o in data.get("offers") or []:
        if o.get("platform") == "prizepicks" and o.get("variant") == "standard":
            standards[key(o)].append(o)
            ids.add(o["offer_id"])
    research = data.get("research") or {}
    by_stat, linked = defaultdict(list), []
    # An ID with competing player or fixture labels is never two markets.
    unique, conflicts = {}, set()
    for fields, rungs in raw["groups"]:
        if (fields.get("sport") != sport or fields.get("platform") != "prizepicks"
                or parse_utc(fields["start"]).timestamp() <= instant
                or any(x[3] in ids for x in rungs)):
            continue
        k = key(fields)
        if k in unique:
            conflicts.add(k)
        unique[k] = fields, rungs
    for k, (fields, rungs) in unique.items():
        if k in conflicts:
            continue
        # Keep the provider receipt intact. Exclude soccer Goblins before
        # allocating the board/page budget or attaching any card siblings.
        if sport == "soccer":
            rungs = [r for r in rungs if r[0] == "demon"]
            if not rungs:
                continue
        if k in standards:
            if len(standards[k]) == 1:
                o = standards[k][0]
                if (o["observed_at"] == stamp and expansion_context.binding(o) == expansion_context.binding(fields)
                        and o["label"] == fields["label"] and o["match"] == fields["match"]):
                    linked.append([o["offer_id"], o["revision"], rungs])
            continue
        facts = research.get(k) or {}
        history = bool(facts.get("games") and facts.get("fixture_binding") == expansion_context.binding(fields))
        by_stat[fields["stat"]].append((not history, fields["start"], fields["player"], fields, rungs))
    for group in by_stat.values():
        group.sort(key=lambda x:x[:3], reverse=True)
    extra = []
    while by_stat and len(extra) < MAX_EXTRAS[sport]:
        for stat in sorted(by_stat):
            *_, fields, rungs = by_stat[stat].pop()
            extra.append([fields, rungs])
            if not by_stat[stat]:
                del by_stat[stat]
            if len(extra) == MAX_EXTRAS[sport]:
                break
    if linked or extra:
        block = dict(at=stamp, linked=linked, extra=extra)
        if sport == "soccer":
            photos = raw.get("portraits")
            if not front_only and isinstance(photos, dict) and photos:
                # The next pages are not part of the current member roster.
                selected = {o.get("player_id") for o, _ in extra}
                current = {pid: url for pid, url in photos.items() if pid in selected and isinstance(url, str)}
                if current:
                    block["portraits"] = current
            counts = _counts()
            counts.update(linked_groups=len(linked), linked_prices=sum(len(r[2]) for r in linked),
                          extra_groups=len(extra), extra_prices=sum(len(r[1]) for r in extra),
                          more_groups=sum(len(rows) for rows in by_stat.values()),
                          more_prices=sum(len(r[-1]) for rows in by_stat.values() for r in rows))
            block.update(state="read", counts=counts)
        if by_stat and not front_only:
            # One bounded stream of compact rows. The member process indexes
            # these once per changed slate and opens only the requested page.
            enc = zlib.compressobj(2)
            chunks = bytearray()
            for stat in sorted(by_stat):
                for *_, fields, rungs in reversed(by_stat[stat]):
                    line = json.dumps([fields, rungs], separators=(",", ":"), allow_nan=False).encode("ascii")
                    chunks.extend(enc.compress(line + b"\n"))
            chunks.extend(enc.flush())
            block["more"] = base64.b64encode(chunks).decode("ascii")
        return block


def append(body, directory, sport, data, instant, *, current=None):
    """Never crowd a primary market out of the service's response."""
    try:
        doc = selection(directory, sport, data, instant, current=current)
        if not doc or not body.endswith(b"}"):
            return body
        photos = doc.pop("portraits", None)
        extra = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("ascii")
        room = min(MAX_APPEND, 16 * 1024 * 1024 - len(body) - 32)
        if len(extra) > room and doc.pop("more", None):
            if "counts" in doc:
                doc["state"] = "limited"
                c = doc["counts"]
                c.update(omitted_groups=c["more_groups"], omitted_prices=c["more_prices"],
                         more_groups=0, more_prices=0)
            extra = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(extra) > room and doc.get("state") in ("read", "limited"):
            photos = None
            c = doc["counts"]
            totals = _counts()
            for field in ("groups", "prices"):
                totals["omitted_" + field] = sum(c[k+"_"+field] for k in ("linked", "extra", "more", "omitted"))
            extra = json.dumps(dict(at=doc["at"], state="limited", counts=totals), separators=(",", ":")).encode("ascii")
        if (sport == "soccer" and doc.get("extra") and doc.get("state") == "read"
                and len(extra) + 256 < room):
            # Optional history always yields to every price and page.
            from . import soccer_ladder_history
            extra = soccer_ladder_history.append(extra, room, doc, data, instant)
        # Ordinary offers, prices, pages and history all take precedence.
        if photos and len(extra) < room:
            suffix = b',"portraits":' + json.dumps(photos, separators=(",", ":")).encode("ascii") + b"}"
            if len(suffix) <= min(128 * 1024, room - len(extra)):
                extra = extra[:-1] + suffix
        if len(extra) <= room:
            sep = b'' if body == b'{}' else b','
            return b"".join((memoryview(body)[:-1], sep, b'"pp_ladder":', extra, b'}'))
    except (AttributeError, TypeError, KeyError, ValueError, OSError, OverflowError, IndexError):
        pass
    return body

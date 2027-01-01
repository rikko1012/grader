"""Optional CBB fantasy input from an existing, same-build player box anchor.

No I/O, cache, row mutation, pricing or grade. This is a reader for the short
interval in member.build when both the source observations and their compact
research_boxes packet exist. A serialized packet alone cannot prove known_at.
"""
from datetime import timedelta
import time

import history_point
from offer_contracts import research_boxes

from . import member

MAX_INPUTS = 16
MAX_BYTES = 8192


def _count(v):
    return type(v) in (int, float) and 0 <= v < 1e6 and v == int(v)


def _blocked(obj):
    return (any(obj.get(k) for k in (
        "prior_only", "stale", "unsupported", "inactive", "out", "withdrawn",
        "locked", "cancelled", "inferred_roster", "inventory_only", "price_ladder_only"))
        or obj.get("available") == 0 or obj.get("open") == 0
        or obj.get("status") not in (None, "active", "open", "scheduled"))


def cbb_blocks(doc, row, box_logs, packed, *, now):
    """Return a bound history-p1 component or None, never a replacement offer.

    Pass the current worker row, its in-memory box_logs and the direct result
    of research_boxes.collect. now is the aware clock at consumption. The
    consumer must still require a current eligible player missing blocks and
    stocks, and discard conflicting anchors or any expired parent input.
    """
    try:
        o, rid = row["offer"], row["row_id"]
        if (doc["sport"] != "cbb" or o["stat"] != "points" or o["scope"] != "full_game"
                or o["platform"] not in ("prizepicks", "underdog") or o["variant"] != "standard"
                or _blocked(row) or _blocked(o) or not isinstance(o["observed_at"], str)
                or len(o["observed_at"]) > 40 or not member._offer_ok("cbb", o["platform"], o, now, {})
                or rid != member.row_id("cbb", o["platform"], o["offer_id"])
                or not any(r is row for r in doc["rows"])):
            return
        at = member._instant
        observed, built, source = at(o["observed_at"]), at(doc["built_at"]), at(doc["source"]["last_success"])
        if not (source <= built <= now and observed <= built):
            return
        limits = [at(doc["expires_at"]), built + timedelta(seconds=member.SNAPSHOT_MAX_AGE_S),
                  source + timedelta(seconds=member.SOURCE_MAX_AGE_S), at(o["start"]),
                  observed + timedelta(seconds=member.QUOTE_MAX_AGE_S)]
        if "source_lock" in row:
            limits.append(at(row["source_lock"]))
        if "forecast" in row:
            f, j, proof, history = row["forecast"], row["join"], row["identity"], row["history"]
            confirmed = at(j["forecast_confirmed_at"])
            if (any(_blocked(x) for x in (f, j, proof, history))
                    or proof["source"] != "espn" or j["quote_fresh"] is not True
                    or j["offer_revision"] != o["revision"] or at(j["quote_observed_at"]) != observed
                    or j["forecast_receipt_id"] != f["id"] or not f["id"]
                    or j["model_version"] != f["version"] or j["artifact_sha256"] != f["artifact_sha256"]
                    or not at(f["forecast_at"]) <= confirmed <= built or at(j["source_checked_at"]) != source
                    or at(j["evaluated_at"]) != built):
                return
            limits.extend((at(j["expires_at"]), confirmed + timedelta(seconds=member.FORECAST_MAX_AGE_S)))
        else:
            # Unjoined rows run first in the box budget. Only use the same
            # canonical games that produced their verified points history.
            proof, quote = row["research_log"], row["quote"]
            if (row["no_forecast"] != "no_forecast" or _blocked(quote) or _blocked(proof)
                    or quote.get("missing_reason") or quote["fresh"] is not True
                    or at(quote["observed_at"]) != observed or at(quote["evaluated_at"]) != built
                    or proof["stat"] != "points" or proof["scope"] != "full_game"
                    or proof.get("schedule_difference") or not 3 <= len(proof["games"]) <= 20
                    or any(proof[k] != v for k, v in row.get("link", {}).items())):
                return
            limits.append(at(quote["expires_at"]))
        until = min(limits)
        key, games = box_logs[rid]
        anchor, past = packed[rid]
        player, event = proof["player_id"], proof["event_id"]
        if (now >= until or anchor is not key  # collect retains this exact in-process key
                or key != [o["revision"], player, event, "points", "full_game"]
                or not 3 <= len(games) == len(past) <= 20
                or len((row.get("history") if "forecast" in row else proof)["games"]) != len(games)):
            return
        # Never shorten a sample around a DNP, missing block, correction,
        # late observation or conflicting published points value.
        by = {}
        for g in games:
            eid = g["event_id"]
            if (eid in by or g.get("player_id", player) != player or g.get("scope", "full_game") != "full_game"
                    or not _count(g["value"]) or not _count(g["box_stats"]["blk"])
                    or not _count(g["box_stats"]["pts"]) or g["box_stats"]["pts"] != g["value"]
                    or research_boxes._observed("cbb", g, observed) != past[eid]):
                return
            by[eid] = {"series_id": eid, "value": g["value"]}
        research_boxes.merge("cbb", packed, row, by)
        if "forecast" not in row:
            points = history_point.estimate(((g["event_id"], g["start"], g["value"]) for g in games),
                                            event, before=doc["built_at"])
            if not points or points != proof["point"]:
                return
        samples = ((g["event_id"], g["start"], by[g["event_id"]]["stats"]["blocks"]) for g in games)
        point = history_point.estimate(samples, event, before=o["observed_at"])
        if point and point["n"] == len(games):
            return {"stat": "blocks", "scope": "full_game", "player_id": player, "event_id": event,
                    "row_id": rid, "offer_id": rid, "revision": o["revision"], "source": "research_boxes",
                    "observed_at": o["observed_at"],
                    "expires_at": member._iso(until), "point": point}
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, OverflowError):
        return


def publish(doc, box_logs, now, max_bytes, measure, *, deadline):
    """Last, optional worker pass. An incomplete scan cannot rule out conflicts."""
    packed = doc.get("research_boxes")
    if (doc.get("sport") != "cbb" or not packed or len(packed) > research_boxes.MAX_OFFERS
            or "dfs_blocks" in doc or "analysis_at" in doc or time.perf_counter() >= deadline):
        return
    # Ranking only. A stat on an unverified sibling cannot supply a value.
    groups, stats, found = {}, {}, set()
    for row in doc["rows"]:
        rid = row["row_id"]
        o = row["offer"]
        identity = (row.get("identity") or row.get("link") or {})
        key = identity.get("event_id"), identity.get("player_id")
        if not all(key) or o["scope"] != "full_game" or o["variant"] != "standard":
            continue
        stats.setdefault(key, set()).add(o["stat"])
        if rid not in packed or o["stat"] != "points":
            continue
        if time.perf_counter() >= deadline or rid in found:
            return
        found.add(rid)
        if doc["feeds"].get(o["platform"], {}).get("state") == "ok":
            groups.setdefault(key, []).append(row)
    if not groups or time.perf_counter() >= deadline:
        return
    # The last size check must include all higher-priority prices and logs.
    packet = {"built_at": doc["built_at"], "source_at": doc["source"]["last_success"], "rows": {}}
    left = min(MAX_BYTES, max_bytes - measure(doc) - 128) - member._size({"dfs_blocks": packet})
    core = {"points", "rebounds", "assists", "turnovers", "steals"}
    def priority(key):
        return bool(stats[key] & {"blocks", "stocks"}), not core <= stats[key]

    def observed(row):
        try:
            return member._instant(row["offer"]["observed_at"]).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return float("-inf")  # Never let a bad clock suppress a valid sibling.

    for key in sorted(groups, key=priority):
        if time.perf_counter() >= deadline or len(packet["rows"]) >= MAX_INPUTS or left < 256:
            break
        # Check all the player's anchors before committing even one. A
        # timeout leaves only fully checked groups from the completed prefix.
        first = packed[groups[key][0]["row_id"]][1]
        if any(packed[r["row_id"]][1] != first for r in groups[key][1:]):
            continue
        item = None
        # Prefer the freshest eligible anchor, keeping prior order for tied
        # instants. Never transfer its proof to a different provider's row.
        siblings = groups[key]
        for row in (sorted(siblings, key=observed, reverse=True) if len(siblings) > 1 else siblings):
            if time.perf_counter() >= deadline:
                break
            item = cbb_blocks(doc, row, box_logs, packed, now=now)
            if item:
                break
        if not item or time.perf_counter() >= deadline:
            continue
        cost = member._size({item["row_id"]: item})
        if cost <= left:
            packet["rows"][item["row_id"]] = item
            left -= cost
    if packet["rows"]:
        doc["dfs_blocks"] = packet


class RotationBoxes:
    """Read the exact rate revisions while the existing rotation worker holds
    them. Only a saturated ordinary box pass can use the compact fallback.
    No extra query, extra public box entry, or lookup by player name.
    """
    def __init__(self, env):
        from . import physical_release
        self.sites = {p for p in ("prizepicks", "underdog") if physical_release._platform_on(p, env)}
        self.saved = {}
        self.cost = 0.

    def observe(self, row, data, games):
        if self.cost >= .008 or len(self.saved) >= MAX_INPUTS:
            return
        started = time.perf_counter()
        try:
            event, player, stat, at, _, revisions, events = data
            f, o, ident = row["forecast"], row["offer"], row["identity"]
            if (stat != "points" or o["stat"] != stat or o["scope"] != "full_game"
                    or o["variant"] != "standard" or o["platform"] not in self.sites
                    or ident["event_id"] != event or ident["player_id"] != player or ident["source"] != "espn"
                    or f["forecast_at"] != at or not 3 <= len(revisions) == len(events) == len(games) <= 20
                    or not isinstance(f["id"], str) or not 0 < len(f["id"]) <= 128
                    or f["sample"] != len(games) or len(set(events)) != len(events)
                    or not all(isinstance(x, str) and 0 < len(x) <= 128 for x in revisions)):
                return
            bound = min(member._instant(at), member._instant(o["observed_at"]))
            sample = []
            for eid, rev, g in zip(events, revisions, games):
                ctx, stats = g["context"], g["stats"]
                stamps = (g["known_at"], g["observed_at"], g.get("imported_at", g["known_at"]))
                if (g["_revision"] != rev or g["sport"] != "cbb" or g["source"] != "espn"
                        or g["player_id"] != player or g["event_id"] != eid or eid == event
                        or g["scope"] != "full_game" or ctx.get("completed") is not True
                        or ctx.get("did_not_play") or ctx.get("participation") == "did_not_play"
                        or _blocked(g) or _blocked(ctx) or not _count(stats["pts"]) or not _count(stats["blk"])
                        or type(stats["min"]) not in (int,float) or not 0 < stats["min"] <= 70
                        or not all(isinstance(x, str) and len(x) <= 40 for x in (*stamps, g["start"]))
                        or not all(member._instant(g["start"]) < member._instant(x) <= bound for x in stamps)):
                    return
                sample.append((eid, g["start"], stats["pts"], stats["blk"], stats["min"], g["known_at"],ctx["completed"]))
            self.saved[player] = (row, event, f["id"], o["revision"], o["observed_at"], sample)
        except Exception:
            pass  # The fantasy observation cannot affect the rotation or a price.
        finally:
            self.cost += time.perf_counter() - started

    @staticmethod
    def _corroborates(other, sample):
        # A separate provider-only display may carry the same official
        # player log. It never supplies a count or replaces a forecast.
        log, quote = other.get("research_log"), other.get("quote")
        if (not log or "forecast" in other or not quote or quote.get("fresh") is not True
                or quote.get("missing_reason") or _blocked(log) or _blocked(other) or _blocked(other["offer"])
                or any(log.get(k) != value for k,value in (other.get("link") or {}).items())
                or log["stat"] != "points" or log["scope"] != "full_game"):
            return False
        games = log["games"]
        exact = {e:(start,pts) for e,start,pts,*_ in sample}
        return (len(games) == len(exact) and len({g[0] for g in games}) == len(games)
                and all(_count(g[3]) and exact.get(g[0]) == (g[1],g[3]) for g in games))

    def supplement(self, doc, logs, now, max_bytes, measure, deadline):
        packed = doc.get("research_boxes")
        if (not self.saved or doc.get("sport") != "cbb" or not packed or "analysis_at" in doc
                or len(logs) != research_boxes.MAX_OFFERS or len(packed) > research_boxes.MAX_OFFERS
                or time.perf_counter() >= deadline):
            return
        # Prove the whole player population before permitting any supplement.
        # A second joined points anchor, separate event, contradictory
        # observation or existing block/stock market forbids a supplement.
        allowed = dict(self.saved)
        row_ids = {r["row_id"]: pid for pid, (r, *_) in allowed.items()}
        if len(row_ids) != len(allowed):
            return
        anchors = set()
        peers = set()
        for r in doc["rows"]:
            if time.perf_counter() >= deadline:
                return
            ident = r.get("identity") or r.get("research_log") or r.get("link") or {}
            pid = ident.get("player_id")
            owner = row_ids.get(r["row_id"])
            if owner in allowed:
                if owner != pid or r is not allowed[owner][0] or owner in anchors:
                    allowed.pop(owner)
                else:
                    anchors.add(owner)
            if pid not in allowed:
                continue
            row, event, _, _, _, sample = allowed[pid]
            offer = r["offer"]
            if (ident.get("event_id") != event
                    or offer["scope"] == "full_game" and
                    (offer["stat"] in ("blocks", "stocks") or
                     offer["stat"] == "points" and offer["variant"] == "standard" and r is not row
                     and not self._corroborates(r, sample))):
                allowed.pop(pid)
            elif (offer["stat"] in ("rebounds", "assists") and offer["scope"] == "full_game"
                  and offer["variant"] == "standard"):
                peers.add(pid)
        prior = doc.get("dfs_blocks", {})
        rows = dict(prior.get("rows", {}))
        packet = {"built_at": doc["built_at"], "source_at": doc["source"]["last_success"],
                  "rows": rows, "rotation": {}}
        if len(rows) >= MAX_INPUTS or not peers.intersection(allowed) or time.perf_counter() >= deadline:
            return
        existing = member._size({"dfs_blocks": prior}) if prior else 0
        limit = min(MAX_BYTES, max_bytes - measure(doc) + existing - 128)
        used = member._size({"dfs_blocks": packet})
        by_player = {}
        for rid, (key, games) in logs.items():
            if time.perf_counter() >= deadline:
                return
            if key[1] in allowed:
                by_player.setdefault(key[1], []).append((key, games))
        for pid, (r, event, fid, rev, seen, sample) in allowed.items():
            if len(rows) >= MAX_INPUTS or limit-used < 256 or time.perf_counter() >= deadline:
                break
            if pid not in anchors or pid not in peers or any(x["player_id"] == pid for x in rows.values()):
                continue
            rid, o, f = r["row_id"], r["offer"], r["forecast"]
            if (rid in packed or rid in logs or f["id"] != fid or o["revision"] != rev or o["platform"] not in self.sites
                    or o["observed_at"] != seen or r["identity"]["player_id"] != pid
                    or r["identity"]["event_id"] != event or r.get("rotation", {}).get("games") != len(sample)
                    or doc["feeds"].get(o["platform"], {}).get("state") != "ok"):
                continue
            witness = [fid, sample]
            extra = member._size({rid: witness}) - 2 + bool(packet["rotation"])
            if used + extra > limit:
                continue
            # Cross-check every existing full-game observation for the same
            # athlete. Never displace, refill or enlarge the normal 96 boxes.
            check = {e:(start,pts,blk) for e,start,pts,blk,*_ in sample}
            if any(k[2] != event or k[4] != "full_game" or any(
                   g["event_id"] in check and (not _count(g["box_stats"].get("pts"))
                   or not _count(g["box_stats"].get("blk")) or check[g["event_id"]] !=
                   (g["start"], g["box_stats"]["pts"], g["box_stats"]["blk"])) for g in games)
                   for k,games in by_player.get(pid, ())):
                continue
            # A private one-row projection through the same validators. The
            # public timeline below is only for a second, independent check.
            games = [dict(event_id=e, start=start, player_id=pid, scope="full_game", known_at=known,
                          value=pts, context={"completed": completed}, box_stats=dict(pts=pts,blk=blk,min=minutes))
                     for e,start,pts,blk,minutes,known,completed in sample]
            private = {rid: ([rev,pid,event,"points","full_game"], games)}
            data = research_boxes.collect("cbb", private, now, time.monotonic()+(deadline-time.perf_counter()))
            item = cbb_blocks(doc, r, private, data, now=now)
            if not item:
                continue
            extra += member._size({rid:item}) - 2 + bool(rows)
            if used + extra <= limit:
                used += extra
                rows[rid] = item
                packet["rotation"][rid] = witness
        if packet["rotation"] and time.perf_counter() < deadline:
            doc["dfs_blocks"] = packet

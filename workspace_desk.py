"""Market Desk. Session-checked sport rules and one-shot salary imports.

Pregame prices stay on the regular member board path. In-play prices and
operator salary slates have independent readers. Never persist a member's
upload, return raw files, or allocate stakes here.
"""
from __future__ import annotations

from datetime import datetime
import json
import threading
import time

MAX_BYTES = 1152 * 1024  # CSV plus JSON quoting, only on the exact upload path
HEADERS = {"Cache-Control": "private, no-store"}  # server supplies nosniff on every response
DFS_SPORTS = ("nba", "nfl", "nhl", "cbb", "cfb")
_READS, _UPLOADS = {}, {}
READS_PER_MINUTE, UPLOADS_PER_MINUTE = 120, 12
# Keep large uploads away from the member board's build slots. The body,
# decoded Unicode and CSV records may briefly coexist for each importer.
_IMPORTS = threading.BoundedSemaphore(6)


def settings(sport):
    from gradecore import book_rules as br, fair, market_tools, payouts
    import workspace_markets as markets
    import workspace_desk_slates

    books = {}
    for book in sorted(set(br.FAMILY) | {b for b, league in br.SETTLEMENT if league == sport}):
        known = br.confirmed(book, sport) and br.family_of(book) != br.UNLISTED
        rule = br.rule(book, sport) or {}
        match, adjustment, _ = br.for_pickem(book, sport)
        books[book] = {
            "family": br.family_of(book), "known": known,
            "arb": known and markets.arb_eligible(book, sport),
            "rule": f"{rule['dnp']}:{rule['overtime']}" if known else "",
            "refund": known and rule.get("push") == "refund",
            # No synthetic sit-out adjustment or foreign execution inferred here.
            "pickem": bool(known and match and not adjustment),
            "compareOnly": book in markets.NOT_FOR_US or book in markets.PREDICTION,
        }
    plans = []
    for row in payouts.entry_types():
        book, kind, n = row["book"], row["entry"], row["n"]
        if payouts.in_app(book, kind, n) and row["break_even"] is not None:
            plans.append({"book": book, "type": kind, "n": n,
                          "tiers": {str(n - hit): value for hit, value in row["tiers"].items()},
                          "be": row["break_even"], "version": row.get("version"),
                          "source": row.get("source"), "read": row.get("read_at")})
    return {"sport": sport, "books": books, "plans": plans,
            "slates": sport in DFS_SPORTS and workspace_desk_slates.configured(),
            "arbMs": market_tools.ARB_MAX_AGE_S * 1000, "fairMs": markets.CONSENSUS_MAX_AGE_S * 1000,
            "maxVig": fair.MAX_WIDTH, "maxAgeMs": market_tools.EV_STALE_S * 1000,
            "now": int(time.time() * 1000)}


def get_desk(h, srv, q, member, scratch, who):
    from workspace_api import _sport_q
    sport = _sport_q(h, srv, q)
    if not sport:
        return h.send(404, {"error": "sport_unavailable"}, headers=HEADERS)
    if not srv.studio_rate_ok(member, bucket=_READS, limit=READS_PER_MINUTE):
        return h.send(429, {"error": "Refresh the desk in a minute."}, headers={**HEADERS, "Retry-After": "60"})
    if q.get("desk_mode") == "slate":
        import workspace_desk_slates
        if sport not in DFS_SPORTS or q.get("site") not in ("draftkings", "fanduel", "auto"):
            return h.send(400, {"error": "unsupported_slate"}, headers=HEADERS)
        # Default to a supported slate without making the member check both sites.
        # An explicit site is always authoritative, including after withdrawal.
        site = q["site"]
        automatic = site == "auto"
        result = workspace_desk_slates.read(sport, "draftkings" if automatic else site, time.time(), encoded=True)
        if automatic and sport in ("nba", "nfl") and isinstance(result, dict) and result.get("available") is False:
            result = workspace_desk_slates.read(sport, "fanduel", time.time(), encoded=True)
        if isinstance(result, dict) and result.get("pending"):
            return h.send(202, result, headers={**HEADERS, "Retry-After": str(result["retryAfter"])})
        return h.send(200, result, headers=HEADERS)
    if q.get("desk_mode") == "live":
        import workspace_desk_live
        code, payload = workspace_desk_live.read(sport, q)
        return h.send(code, payload, headers=HEADERS)
    return h.send(200, settings(sport), headers=HEADERS)


def _upload_fields(pairs):
    doc = {}
    for key, value in pairs:
        if key in doc or key not in ("site", "csv", "start"):
            raise ValueError
        doc[key] = value
    return doc


def post_desk(h, srv, q, member, scratch, who, n):
    from workspace_api import _sport_q
    import reviews

    def reject(code, message):
        h.close_connection = True
        return h.send(code, {"error": message}, headers=HEADERS)

    if n <= 0 or n > MAX_BYTES:
        return reject(413, "Choose a salary file under 1 MB.")
    sport = _sport_q(h, srv, q)
    if sport not in DFS_SPORTS:
        return reject(404, "Choose an available DFS sport.")
    if h.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
        return reject(415, "Expected a salary CSV upload.")
    try:
        same_origin = reviews.same_origin(h) and (h.headers.get("Sec-Fetch-Site") or "same-origin").lower() == "same-origin"
    except ValueError:
        same_origin = False
    if not same_origin:
        return reject(403, "Open the lineup builder in this app.")
    if not srv.studio_rate_ok(member, bucket=_UPLOADS, limit=UPLOADS_PER_MINUTE):
        h.close_connection = True
        return h.send(429, {"error": "Try importing the file again in a minute."}, headers={**HEADERS, "Retry-After": "60"})
    if not _IMPORTS.acquire(blocking=False):
        h.close_connection = True
        return h.send(429, {"error": "Salary imports are busy. Try again in a moment."},
                      headers={**HEADERS, "Retry-After": "2"})
    try:
        raw = h.rfile.read(n)
        if len(raw) != n:
            return reject(400, "Incomplete salary upload.")
        status, result = _import(raw, sport)
        del raw
    finally:
        _IMPORTS.release()
    return h.send(status, result, headers=HEADERS)


def _import(raw, sport):
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_upload_fields)
        if not isinstance(doc, dict) or not isinstance(doc.get("csv"), str) or not isinstance(doc.get("start"), (str, type(None))):
            raise ValueError
        if doc.get("site") == "draftkings":
            from dfs_sources import draftkings as source
        elif doc.get("site") == "fanduel":
            from dfs_sources import fanduel as source
        else:
            raise ValueError
    except (ValueError, RecursionError):
        return 400, {"error": "Choose a DraftKings or FanDuel salary CSV."}
    try:
        if doc["site"] == "fanduel" and not doc.get("start"):
            raise ValueError("Choose the FanDuel slate lock before importing.")
        slate, players = source.import_csv(doc["csv"], sport, start=doc.get("start"))
        now = time.time()
        if datetime.fromisoformat(slate["start"].replace("Z", "+00:00")).timestamp() <= now:
            raise ValueError("This contest has locked. Choose an upcoming slate.")
    except (ValueError, TypeError, OverflowError) as exc:
        # Importers return fixed descriptions. Do not reflect a submitted field or parser error.
        message = str(exc)
        if type(exc) is not ValueError or not message.isascii() or not message or len(message) > 165 or any(
                c in message for c in ("\r", "\n", "<", ">", '"', "'")):
            message = "Check the salary export, sport and contest time."
        return 422, {"error": message}
    return 200, {"slate": slate, "players": players, "now": int(now * 1000)}

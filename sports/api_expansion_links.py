"""GET /api/sports/admin/expansion/links[?sport=soccer|tennis&limit=50] - identity / forecast-key gaps (ADMIN only).

fix-expid-1220 (sweep 2026-12-20 ST-2, ST-4, ST-5, ST-6, ST-10): the misses that sweep found could only be read by
diffing member boards by hand, and the FotMob join rejects (detail-unlinked.json) were written but served by no route.
This report lists, per sport:
  fotmob_unlinked      soccer: FotMob players a matched team fielded with no exact ESPN player (expansion_soccer_detail
                       UNLINKED, newest first) - the spellings a verified exact-id PLAYER_LINKS / GATED_LINKS entry needs;
  zero_link_fixtures   book fixtures (platform + book event id) with offers and no researched identity, each with the
                       ESPN events another book's linked offers reached inside the same 2 h kickoff window (a missing
                       team label shows up the same day);
  unresolved_players   fixtures with SOME linked offers, and the book player names in them with none (a name miss);
  multi_start_events   one book event id carrying more than one start (ST-10);
  revision_gap         offers whose research has an identity and no forecast for the current offer revision while the
                       publication holds one of an older revision of the same offer (ST-2: an Underdog payout-only change
                       waiting for the next publish), as a count and share of the board.
Read only, worker files only: the prepared board (expansion_board.board), the research and forecast publications the
member board already holds in memory (expansion_research.saved, expansion_forecasts._saved) and detail-unlinked.json
(<= 300 KB). Never a provider request, never a store query, never a grade. Cached 120 s, single flight (web.cached).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

CACHE_S = 120
WINDOW_S = 7200                 # expansion_history.resolve's kickoff window


def _limit(req):
    try:
        return max(1, min(200, int(req.query.get("limit") or 50)))
    except (TypeError, ValueError):
        return 50


def admin(req):
    from . import expansion_board as boards
    want = req.query.get("sport")
    sports = [want] if want else list(boards.SPORTS)
    if any(s not in boards.SPORTS for s in sports):
        return 404, {"error": "not found"}
    limit = _limit(req)
    from . import web
    out = {}
    for s in sports:
        out[s] = web.cached(("admin_expansion_links", s, limit), lambda s=s: report(s, limit), ttl=CACHE_S)
    return 200, {"sports": out}


def _ts(v):
    from .contracts import parse_utc
    try:
        return parse_utc(v).timestamp()
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None


def _published(sport):
    """{offer key: entry} of forecasts.json (the copy attach() already holds), or {}."""
    from . import expansion_board as boards, expansion_forecasts as fc
    path = boards.root(sport) / "forecasts.json"
    try:
        st = path.stat()
        if st.st_size > 4_000_000:
            return {}
        saved = fc._saved(str(path), st.st_mtime_ns, st.st_size)
        return saved.get("forecasts") or {} if saved.get("sport") == sport else {}
    except (OSError, ValueError, AttributeError):
        return {}


def fotmob_unlinked(sport, limit):
    if sport != "soccer":
        return None
    from . import expansion_board as boards
    from .expansion_soccer_detail import UNLINKED, UNLINKED_BYTES
    path = boards.root(sport) / UNLINKED
    try:
        if path.stat().st_size > 2 * UNLINKED_BYTES:
            return {"state": "oversize"}
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"state": "absent", "rows": []}
    except (OSError, ValueError):
        return {"state": "unreadable"}
    if not isinstance(rows, dict):
        return {"state": "unreadable"}
    items = sorted(((k, v) for k, v in rows.items() if isinstance(v, dict)),
                   key=lambda kv: str(kv[1].get("last_seen") or ""), reverse=True)
    return {"state": "ok", "total": len(items),
            "rows": [{"fotmob_id": k, "name": v.get("name"), "team_id": v.get("team_id"),
                      "competition": v.get("competition"), "last_seen": v.get("last_seen"),
                      "events": list(v.get("events") or [])[-5:]} for k, v in items[:limit]]}


def _key(offer_key, o):
    try:
        return offer_key(o)
    except (KeyError, TypeError):
        return None


def board_gaps(offers, research, published, limit, key, offer_key):
    """The four board lists (pure: offers / research players / published forecasts in, report out)."""
    fixtures = {}
    linked_events = []                  # (platform, start ts, ESPN event id, teams) of every linked offer
    by_offer_id = {}
    for k, v in published.items():
        if isinstance(v, dict) and v.get("offer_id") is not None:
            by_offer_id.setdefault((v.get("platform"), str(v.get("offer_id"))), set()).add(k)
    gap, eligible = [], 0
    for o in offers:
        try:
            entry = research.get(key(o)) or {}
        except (KeyError, TypeError):
            entry = {}
        ident = entry.get("identity") or {}
        fid = (o.get("platform"), o.get("event_id"))
        f = fixtures.setdefault(fid, {"platform": o.get("platform"), "event_id": o.get("event_id"),
                                      "teams": o.get("teams"), "starts": set(), "offers": 0, "linked": 0,
                                      "names": {}, "linked_names": set()})
        f["offers"] += 1
        f["starts"].add(o.get("start"))
        name = o.get("player")
        if ident.get("event_id"):
            f["linked"] += 1
            f["linked_names"].add(name)
            linked_events.append((o.get("platform"), _ts(o.get("start")), ident["event_id"], tuple(o.get("teams") or ())))
            eligible += 1
            if _key(offer_key, o) not in published and by_offer_id.get((o.get("platform"), str(o.get("offer_id")))):
                gap.append({"platform": o.get("platform"), "offer_id": o.get("offer_id"), "player": name,
                            "stat": o.get("stat"), "line": o.get("line"), "start": o.get("start")})
        else:
            f["names"][name] = f["names"].get(name, 0) + 1
    zero, partial, multi = [], [], []
    for f in fixtures.values():
        starts = sorted(s for s in f["starts"] if s)
        if len(starts) > 1:
            multi.append({"platform": f["platform"], "event_id": f["event_id"], "teams": f["teams"], "starts": starts,
                          "offers": f["offers"]})
        if f["linked"] == 0:
            times = [t for t in (_ts(s) for s in starts) if t is not None]
            others = sorted({e for p, t, e, teams in linked_events
                             if p != f["platform"] and t is not None and any(abs(t - x) <= WINDOW_S for x in times)})
            zero.append({"platform": f["platform"], "event_id": f["event_id"], "teams": f["teams"], "starts": starts,
                         "offers": f["offers"], "other_book_events": others[:10]})
        else:
            missing = {n: c for n, c in f["names"].items() if n not in f["linked_names"]}
            if missing:
                partial.append({"platform": f["platform"], "event_id": f["event_id"], "teams": f["teams"],
                                "starts": starts, "linked": f["linked"], "unresolved": dict(sorted(missing.items()))})
    zero.sort(key=lambda r: (-r["offers"], str(r["starts"][:1])))
    partial.sort(key=lambda r: (-sum(r["unresolved"].values()), str(r["starts"][:1])))
    multi.sort(key=lambda r: str(r["starts"][:1]))
    total = len(offers)
    return {"offers": total, "fixtures": len(fixtures),
            "zero_link_fixtures": {"total": len(zero), "rows": zero[:limit]},
            "unresolved_players": {"total": sum(len(r["unresolved"]) for r in partial), "fixtures": len(partial),
                                   "rows": partial[:limit]},
            "multi_start_events": {"total": len(multi), "rows": multi[:limit]},
            "revision_gap": {"total": len(gap), "linked_offers": eligible,
                             "share": round(len(gap) / total, 4) if total else None, "rows": gap[:limit]}}


def report(sport, limit=50):
    from . import expansion_board as boards
    from . import expansion_research as research
    from .expansion_forecasts import offer_key
    out = {"fotmob_unlinked": fotmob_unlinked(sport, limit)}
    code, data = boards.board(SimpleNamespace(query={"sport": sport}))
    if code != 200 or not isinstance(data, dict):
        out["board"] = {"state": "unavailable", "code": code}
        return out
    players = (research.saved(sport) or {}).get("players") or {}
    out["board"] = {"state": "ok", "built_at": data.get("built_at"),
                    **board_gaps(data.get("offers") or [], players, _published(sport), limit, research.key, offer_key)}
    return out

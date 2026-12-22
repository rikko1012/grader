"""Bounded GitHub collector. Uses the same parser as Render; never substitutes prices."""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sports.books import hardrock as hr
from sports.books.hardrock_relay import pack


class _StopRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward collector credentials or retry a provider on a new URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_StopRedirect)


def request(url, headers=None, data=None):
    headers = {"User-Agent": "sports_scout/0.1 (player-prop research tool)", **(headers or {})}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, data=json.dumps(data).encode() if data is not None else None)
    with _OPENER.open(req, timeout=25) as response:
        raw = response.read(hr.MAX_BYTES + 1)
        if len(raw) > hr.MAX_BYTES:
            raise ValueError("response too large")
        return json.loads(raw)


def compact(event, prices=None, now=None, league="nfl"):
    """Keep all importable selections and two original rungs to preserve alternate identity."""
    keep = None
    if prices is not None:
        ev = hr.event_of(event, league, now or datetime.now(timezone.utc))
        if ev is None:
            raise ValueError("wrong competition or unavailable game")
        keep = {r["provider_selection_id"] for r in hr.parse_props(event, ev, league, prices)}
    out = {k: event.get(k) for k in ("id", "compId", "sport", "inplay", "outright", "name", "eventTime")}
    if league == "nba":
        out["displayed"] = event.get("displayed")
    out["markets"] = []
    for market in event.get("markets") or []:
        if market.get("type") not in hr.STATS[league]:
            continue
        m = {k: market.get(k) for k in ("id", "type", "name", "state", "displayed")}
        selections = market.get("selection") or []
        if keep is not None:
            # The parser decides alternate versus standard from the ORIGINAL valid rungs.
            # Retain two distinct original rungs even when one falls outside the import band.
            rungs = set()
            extra = set()
            for s in selections:
                match = hr._SIDE.fullmatch((s.get("name") or "").strip())
                if match and s.get("displayed") is True and s.get("suspended") is not True and s.get("rootIdx") in prices:
                    if len(rungs) < 2:
                        rungs.add(float(match[2]))
                    if float(match[2]) in rungs:
                        extra.add(str(s.get("id")))
            selections = [s for s in selections if str(s.get("id")) in keep | extra]
        m["selection"] = [{k: s.get(k) for k in ("id", "name", "rootIdx", "displayed", "suspended")}
                          for s in selections]
        out["markets"].append(m)
    return out


def _supported(state):
    """Only an authenticated receiver status can opt into NBA.
    The pre-upgrade receiver supplied the writer counters but no capabilities."""
    if (not isinstance(state, dict) or "error" in state or state.get("queue_full")
            or not all(type(state.get(k)) is int and state[k] >= 0 for k in ("queue", "queued", "written", "errors"))):
        raise RuntimeError("collector receiver unavailable")
    leagues = state.get("supported_leagues", ["nfl"])
    if not isinstance(leagues, list) or "nfl" not in leagues or not all(isinstance(v, str) for v in leagues):
        raise RuntimeError("incompatible collector receiver")
    return set(hr.RELAY_LEAGUES).intersection(leagues)


def _pages(supported=("nfl",)):
    """Use the same 40-page ceiling, gap and shared root ladder across
    both leagues. NFL goes first. Any rejection stops this run immediately."""
    used = 0
    ladder = prices = None
    for league in hr.RELAY_LEAGUES:
        for offset in range(hr.MAX_PAGES - used):
            if league not in supported:
                break
            if used:
                time.sleep(1)
            used += 1
            observed = datetime.now(timezone.utc).isoformat()
            if ladder is None:
                ladder = request(hr.BASE + hr.LADDER_PATH)
                prices = hr.ladder(ladder)
            params = {"compIds": hr.COMP[league], "segment": hr.state(), "region": "us", "language": "enus",
                      "outright": "false", "inplay": "false", "limit": 1, "offset": offset}
            count, rows = hr.page_events(request(hr.BASE + hr.EVENTS_PATH + "?" + urllib.parse.urlencode(params)))
            if type(count) is not int or count < 0 or len(rows) > 1:
                raise ValueError("invalid event count")
            yield league, observed, ladder, prices, rows
            if not rows or offset + 1 >= count:
                break


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run only in the existing GitHub collector")
    headers = {"X-Hardrock-Token": os.environ["HARDROCK_COLLECTOR_TOKEN"]}
    target = "https://scout-sports-api.onrender.com/api/sports/admin/hardrock/collect"
    _collect(target, headers)


def _collect(target, headers):
    # One preflight to the same authenticated status route before any book
    # contact. Later acknowledgements can narrow this run, never expand it.
    supported = _supported(request(target, headers))
    seen, uploaded, offers = set(), 0, 0
    for league, observed, ladder, prices, rows in _pages(supported):
        for event in rows:
            now = datetime.now(timezone.utc)
            ev = hr.event_of(event, league, now)
            if ev is None or (league, ev.provider_event_id) in seen:
                continue
            seen.add((league, ev.provider_event_id))
            trimmed = compact(event, prices, now, league)
            parsed = hr.parse_props(trimmed, ev, league, prices)
            payload = pack({"observed_at": observed, "league": league, "state": hr.state(),
                            "ladder": ladder, "event": trimmed})
            accepted = request(target, headers, payload)
            # 202 is queued, not a durable acknowledgement. Wait for the single writer.
            for _ in range(15):
                state = request(target, headers)
                supported.intersection_update(_supported(state))
                if state.get("last_id") == accepted["id"]:
                    break
                time.sleep(.3)
            else:
                raise RuntimeError("upload was not confirmed written")
            uploaded += 1
            offers += len(parsed)
            print(json.dumps({"league": league, "event": ev.provider_event_id, "offers": len(parsed), "stored": True}), flush=True)
    print(json.dumps({"games_uploaded": uploaded, "priced_sides": offers}), flush=True)


if __name__ == "__main__":
    main()

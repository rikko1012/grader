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


def request(url, headers=None, data=None):
    headers = {"User-Agent": "sports_scout/0.1 (player-prop research tool)", **(headers or {})}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=25) as response:
        raw = response.read(hr.MAX_BYTES + 1)
        if len(raw) > hr.MAX_BYTES:
            raise ValueError("response too large")
        return json.loads(raw)


def compact(event, prices=None, now=None):
    """Keep all importable selections and two original rungs to preserve alternate identity."""
    keep = None
    if prices is not None:
        ev = hr.event_of(event, "nfl", now or datetime.now(timezone.utc))
        keep = {r["provider_selection_id"] for r in hr.parse_props(event, ev, "nfl", prices)}
    out = {k: event.get(k) for k in ("id", "compId", "sport", "inplay", "outright", "name", "eventTime")}
    out["markets"] = []
    for market in event.get("markets") or []:
        if market.get("type") not in hr.STATS["nfl"]:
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


def main():
    headers = {"X-Hardrock-Token": os.environ["HARDROCK_COLLECTOR_TOKEN"]}
    target = "https://scout-sports-api.onrender.com/api/sports/admin/hardrock/collect"
    observed = datetime.now(timezone.utc).isoformat()
    ladder = request(hr.BASE + hr.LADDER_PATH)
    prices = hr.ladder(ladder)
    seen, uploaded, offers = set(), 0, 0
    for offset in range(hr.MAX_PAGES):
        params = {"compIds": hr.COMP["nfl"], "segment": hr.state(), "region": "us", "language": "enus",
                  "outright": "false", "inplay": "false", "limit": 1, "offset": offset}
        count, rows = hr.page_events(request(hr.BASE + hr.EVENTS_PATH + "?" + urllib.parse.urlencode(params)))
        if not isinstance(count, int) or count < 0:
            raise ValueError("invalid event count")
        for event in rows:
            now = datetime.now(timezone.utc)
            ev = hr.event_of(event, "nfl", now)
            if ev is None or ev.provider_event_id in seen:
                continue
            seen.add(ev.provider_event_id)
            trimmed = compact(event, prices, now)
            parsed = hr.parse_props(trimmed, ev, "nfl", prices)
            payload = pack({"observed_at": observed, "league": "nfl", "state": hr.state(),
                            "ladder": ladder, "event": trimmed})
            accepted = request(target, headers, payload)
            # 202 is queued, not a durable acknowledgement. Wait for the single writer.
            for _ in range(15):
                state = request(target, headers)
                if state.get("last_id") == accepted["id"]:
                    break
                time.sleep(.3)
            else:
                raise RuntimeError("upload was not confirmed written")
            uploaded += 1
            offers += len(parsed)
            print(json.dumps({"event": ev.provider_event_id, "offers": len(parsed), "stored": True}), flush=True)
        if not rows or offset + 1 >= count:
            break
        # Fresh ladder per page keeps timestamps conservative without aging long runs.
        time.sleep(1)
        observed = datetime.now(timezone.utc).isoformat()
        ladder = request(hr.BASE + hr.LADDER_PATH)
        prices = hr.ladder(ladder)
    print(json.dumps({"games_uploaded": uploaded, "priced_sides": offers}), flush=True)


if __name__ == "__main__":
    main()

"""Pregame venue/conditions already embedded in ESPN's CFB schedule. No inferred units."""
from .listed import timestamp


def _label(v):
    if isinstance(v, str) and len(v) <= 100 and "://" not in v:
        return " ".join(v.split())
    return ""


def _measure(value, unit, units, low, high):
    if isinstance(value, dict):
        value, unit = value.get("value"), value.get("unit") or value.get("units")
    if (_label(unit).lower() in units and type(value) in (int, float) and low <= value <= high):
        return value


def _context(e, now):
    at, start = timestamp(e.get("observed_at")), timestamp(e.get("start"))
    if (e.get("sport") != "cfb" or e.get("source") != "espn" or e.get("status") != "scheduled"
            or not at or not start or not 0 <= now-at <= 21600 or not now < start):
        return {}
    ctx = e.get("context") or {}
    venue, weather = ctx.get("venue") or {}, ctx.get("weather") or {}
    addr = venue.get("address") or {}
    row = {"as_of": e["observed_at"], "start": e["start"], "venue": _label(venue.get("fullName")),
           "city": _label(addr.get("city")), "state": _label(addr.get("state"))}
    if type(venue.get("indoor")) is bool:
        row["indoor"] = venue["indoor"]
    if venue.get("grass") is True:
        row["surface"] = "Grass"
    if row.get("indoor") is not True:
        row["sky"] = _label(weather.get("displayValue")) or _label(weather.get("condition"))
        row["temperature_f"] = _measure(weather.get("temperature"), weather.get("temperatureUnit"),
                                        ("f", "°f", "fahrenheit"), -100, 150)
        row["wind_mph"] = _measure(weather.get("windSpeed"), weather.get("windSpeedUnit"),
                                   ("mph", "mi/h"), 0, 180)
        row["precipitation_pct"] = _measure(weather.get("precipitationProbability"),
                                            weather.get("precipitationUnit"), ("%", "percent"), 0, 100)
    row = {k: v for k, v in row.items() if v is not None and v != ""}
    return row if any(k in row for k in ("indoor", "sky", "temperature_f", "wind_mph", "precipitation_pct")) else {}


def collect(events, rows, at):
    """Only source-bound current event IDs. A provider guess or team-calendar join is insufficient."""
    wanted = set()
    for row in rows:
        identity = row.get("identity") or row.get("research_log") or {}
        eid = identity.get("event_id")
        if (isinstance(eid, str) and eid.startswith("cfb:espn:") and eid[9:].isdigit()
                and (row.get("link") or {}).get("event_id", eid) == eid):
            wanted.add(eid)
    out, seen = {}, set()
    for e in events[:512]:
        eid = e["id"]
        if eid not in wanted:
            continue
        if eid in seen:
            out.pop(eid, None)
            continue
        seen.add(eid)
        try:
            context = _context(e, at)
            if context and len(out) < 128:
                out[eid] = context
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out

"""Sport-specific panels for the supplemental member endpoint. No model or data-store access."""
from datetime import datetime, timezone
import re

from player_research import bound, compact, count, num, peek, text, ts


def _tennis(x, now):
    research = x["research"]
    ctx = research.get("context") or {}
    rule = research.get("format_rule") or {}
    fmt = ctx.get("best_of")
    stamps, sources = [], []
    if not fmt and research.get("scope") == "full_game" and ts(rule.get("known_at")):
        if ts(rule["known_at"]) <= now:
            fmt = rule.get("best_of")
    known = ts(ctx.get("surface_known_at"))
    surface = text(ctx.get("surface")) if not ctx.get("surface_known_at") or known and known <= now else ""
    format_at = ts(ctx.get("format_known_at"))
    out = compact(surface=surface, best_of=fmt if fmt in (3, 5) and
                  (not ctx.get("format_known_at") or format_at and format_at <= now) else None)
    if out:
        sources.append("Tournament records")
        if surface and known:
            stamps.append(known)
    # These are pregame rows from a unique singles pair. Preserve the provider's
    # names. A spelling difference must not assign one player's numbers to the other.
    people = {}
    for row in (x.get("events") or [])[:64]:
        if row.get("source") != "thescore" or row.get("group") != "Match context":
            continue
        seen, label, value = ts(row.get("known_at")), text(row.get("label")), text(row.get("value"))
        if not seen or seen > now or not value:
            continue
        if label in ("Court", "Round"):
            out[label.lower()] = value
        else:
            name, sep, key = label.rpartition(" · ")
            if not sep or not name or len(people) >= 2 and name not in people:
                continue
            player = people.setdefault(name, {"name": name})
            standing = re.fullmatch(r"(\d{1,6})(?: \((\d{1,8}) pts\))?", value)
            if key in ("ATP rank", "WTA rank") and standing and int(standing[1]) > 0:
                player["rank"] = int(standing[1])
                if standing[2]:
                    player["points"] = int(standing[2])
            elif key == "Seed" and re.fullmatch(r"[1-9]\d{0,2}", value):
                player["seed"] = int(value)
            elif re.fullmatch(r"\d{1,4}-\d{1,4}|[WL]\d{1,3}", value):
                keys = {"H2H": "h2h", "Last 10": "last10", "Streak": "streak", "Season W-L": "season"}
                s = re.fullmatch(r"(H2H|Season W-L) \(([a-zA-Z]{2,16})\)", key)
                if s:
                    if player.get("surface", s[2]) == s[2]:
                        player["surface"] = s[2]
                        player[keys[s[1]] + "_surface"] = value
                elif key in keys:
                    player[keys[key]] = value
                else:
                    continue
            else:
                continue
        if "theScore" not in sources:
            sources.append("theScore")
        stamps.append(seen)
    people = [p for p in people.values() if len(p) > 1]
    if people:
        out["players"] = people
    return compact(**out, source=" / ".join(sources), as_of=max(stamps).isoformat() if stamps else None) if out else {}


def _roster(row, start, now):
    if (row.get("source") != "espn" or row.get("start") != start or type(row.get("seen")) not in (int, float)
            or not start - 21600 <= row["seen"] <= now < start or not 0 < len(row["xi"]) <= 2):
        return []
    people, teams = [], set()
    for team, side in row["xi"]:
        team = text(team)
        if not team or team in teams or not 11 <= len(side) <= 32:
            return []
        teams.add(team)
        names, starters = set(), 0
        for name, role, starter in side:
            name = text(name)
            if not name or name in names or not count(starter) or starter not in (0, 1):
                return []
            names.add(name)
            starters += starter
            people.append(compact(team=team, name=name, role=text(role), starter=bool(starter)))
        if starters != 11:
            return []
    return people


def _listed(snap, eid, start, now):
    """Older/smaller files can carry only players with a prop. Deduplicate repeated lines
    and withhold contradictory statuses. No names/roles from team directories or old games.
    """
    import workspace_expansion
    props = snap.get("props") or {}
    listed = {}
    if len(props) > 6000:
        return [], None
    for key, items in props.items():
        if not key or key[0] != eid:
            continue
        for k in items[:3]:
            x = snap["index"].get(k) or {}
            r, facts = x.get("rec") or {}, x.get("research") or {}
            p, e, i = r.get("player") or {}, r.get("event") or {}, facts.get("identity") or {}
            pid = i.get("player_id")
            if (not pid or pid != p.get("id") or e.get("id") != eid or i.get("event_id") != eid
                    or ts(e.get("start_utc")) != start or not workspace_expansion._eligible(x.get("offer"), "soccer", now)):
                continue
            for row in (facts.get("context_rows") or ())[:8]:
                known = ts(row.get("known_at"))
                if (row.get("source") != "espn" or row.get("label") != "Starting lineup"
                        or row.get("value") not in ("Confirmed starter", "Listed substitute")
                        or not known or not start.timestamp() - 21600 <= known.timestamp() <= now):
                    continue
                name, team = text(p.get("name")), text(p.get("team"))
                if not name or not team:
                    continue
                active = row["value"] == "Confirmed starter"
                prior, state = listed.get(pid, (None, {}))
                if not prior or prior < known:
                    listed[pid] = known, compact(team=team, name=name, role=text(p.get("role")), starter=active)
                elif known == prior and (state.get("team"), state.get("starter")) != (team, active):
                    listed[pid] = known, {}
            if len(listed) > 64:
                return [], None
    return [s for _, s in listed.values() if s], max((t for t, s in listed.values() if s), default=None)


def _soccer(x, snap, eid, start, now):
    form, lineup, stamps, sources = [], [], [], []
    for row in (x.get("events") or ())[:64]:
        if row.get("xi") and not lineup:
            lineup = _roster(row, start.timestamp(), now.timestamp())
            if lineup:
                stamps.append(datetime.fromtimestamp(row["seen"], timezone.utc))
            continue
        if row.get("source") != "football-data" or row.get("group") != "Team form (football-data)":
            continue
        seen, label, value = ts(row.get("known_at")), text(row.get("label")), text(row.get("value"))
        if (not seen or seen > now or len(form) >= 20
                or not re.fullmatch(r".+ · (?:Shots|Shots on target|Corners|Cards|xG) for / against · last (?:5|10)", label)
                or not re.fullmatch(r"\d+(?:\.\d+)? / \d+(?:\.\d+)?", value)):
            continue
        form.append({"label": label, "value": value})
        stamps.append(seen)
    if not lineup and start.timestamp() - now.timestamp() <= 21600:
        lineup, seen = _listed(snap, eid, start, now.timestamp())
        if seen:
            stamps.append(seen)
    if lineup:
        sources.append("ESPN")
    if form:
        sources.append("football-data")
    return compact(lineup=lineup, team_form=form, source=" / ".join(sources),
                   as_of=max(stamps).isoformat() if stamps else None)


def possession(x, ident, games, rows):
    """The approved member card controls which games are visible. No extra rows.
    Scope, fixture, UTC kickoff and an actual appearance all have to agree.
    """
    who = (x.get("research") or {}).get("identity") or {}
    if who.get("player_id") != ident["player"] or who.get("event_id") != ident["event_id"]:
        return
    by_id = {g["event_id"]: g for g in games}
    for row in (x.get("events") or ())[:64]:
        if row.get("source") != "espn" or not row.get("shares"):
            continue
        for eid, start, own, opp, home in (row["shares"].get(ident["player"]) or ())[:40]:
            g = by_id.get(eid)
            kickoff = ts(g.get("date")) if g else None
            if (not kickoff or kickoff.timestamp() != start or eid not in rows or home not in (0, 1)
                    or not all(num(n) and 0 < n < 100 for n in (own, opp)) or abs(own + opp - 100) > .101):
                continue
            entry = rows[eid]
            if "home" in entry and entry["home"] != bool(home):
                continue
            entry["home"] = bool(home)
            entry.setdefault("stats", {}).update(possession=own, opponent_possession=opp)
            teams = text(g.get("match")).split(" vs ")
            opponent = text(g.get("opponent"))
            if len(teams) == 2 and opponent and teams.count(opponent) == 1:
                entry["team"] = teams[1 - teams.index(opponent)]


def _weather(row, now, start):
    seen, when = ts(row.get("as_of")), ts(row.get("forecast_for"))
    if (not seen or not seen <= now < start or (now - seen).total_seconds() > 21600
            or type(row.get("indoor")) is not bool):
        return {}
    indoor = row["indoor"]
    data = compact(indoor=indoor, venue=text(row.get("venue")), city=text(row.get("city")),
                   state=text(row.get("state")), surface=text(row.get("surface")), as_of=seen.isoformat())
    if indoor:
        return dict(data, source="Venue records")
    if not when or not 0 <= (start - when).total_seconds() < 3600:
        return {}
    for key, lo, hi in (("temperature_f", -100, 150), ("wind_mph", 0, 180), ("precipitation_pct", 0, 100)):
        v = row.get(key)
        if num(v) and lo <= v <= hi:
            data[key] = v
    if not any(k in data for k in ("temperature_f", "wind_mph", "precipitation_pct")):
        return {}
    return dict(data, **compact(forecast_for=when.isoformat(), sky=text(row.get("sky")), source="NWS"))


def _cfb(snap, ident, now, start):
    import workspace_newsports as adapter
    item = bound(snap, ident)
    if not item or adapter._row_problem(item["row"], "cfb", now.timestamp()):
        return {}
    proof = item["row"].get("identity") or item["row"].get("research_log") or {}
    event = proof.get("event_id")
    if (not event or not event.startswith("cfb:espn:") or not str(proof.get("player_id")).startswith("cfb:espn:")
            or any((item["row"].get("link") or {}).get(k, proof.get(k)) != proof.get(k)
                   for k in ("event_id", "player_id"))):
        return {}
    if item["row"].get("identity"):
        if (event, proof["player_id"]) != (ident["event_id"], ident["player"]):
            return {}
    elif not adapter._past_games(item["row"], "cfb"):
        return {}
    row = (snap.get("research_weather") or {}).get(event) or {}
    seen = ts(row.get("as_of"))
    if not seen or not 0 <= (now-seen).total_seconds() <= 21600 or ts(row.get("start")) != start:
        return {}
    data = compact(venue=text(row.get("venue")), city=text(row.get("city")), state=text(row.get("state")),
                   surface=text(row.get("surface")), source="ESPN scoreboard", as_of=seen.isoformat())
    if type(row.get("indoor")) is bool:
        data["indoor"] = row["indoor"]
    if not data.get("indoor"):
        if text(row.get("sky")):
            data["sky"] = text(row["sky"])
        for key, lo, hi in (("temperature_f", -100, 150), ("wind_mph", 0, 180), ("precipitation_pct", 0, 100)):
            v = row.get(key)
            if num(v) and lo <= v <= hi:
                data[key] = v
    return data if any(k in data for k in ("indoor", "temperature_f", "wind_mph", "precipitation_pct", "sky")) else {}


ZONES = ("At rim", "Short midrange", "Long midrange", "Corner three")
TRACKING = ("Pull-up attempts", "Jump shots", "Assisted makes",
            "Team misses while on court", "Opponent misses while on court")
# a player file built before these words (each is made again within the day)
_TRACKING_WAS = {"Plain jump shot attempts": "Jump shots", "Own live misses on court": "Team misses while on court",
                 "Opponent live misses on court": "Opponent misses while on court"}


def _shooting(row, now):
    seen = ts(row.get("as_of"))
    games = row.get("games")
    if (not seen or not 0 <= (now - seen).total_seconds() <= 86400 or not count(games)
            or not 0 < games <= 128 or row.get("days") != 120):
        return {}
    zones, tracking = [], []
    for z in (row.get("zones") or [])[:4]:
        made, attempts = z.get("made"), z.get("attempts")
        if (z.get("name") not in ZONES or not count(made) or not count(attempts)
                or not 0 <= made <= attempts <= games * 100 or not attempts):
            continue
        zone = dict(name=z["name"], made=made, attempts=attempts, fg_pct=round(100 * made / attempts, 1))
        n, pct, rank, teams = (z.get(k) for k in ("opp_attempts", "opp_allowed_pct", "opp_rank", "teams"))
        if count(n) and 0 < n <= 30000 and num(pct) and 0 <= pct <= 100:
            zone.update(opp_allowed_pct=pct, opp_attempts=n)
            if count(rank) and count(teams) and 1 <= rank <= teams <= 30 and teams >= 4:
                zone.update(opp_rank=rank, teams=teams)
        zones.append(zone)
    for t in (row.get("tracking") or [])[:5]:
        label = _TRACKING_WAS.get(t.get("label"), t.get("label"))
        if (label in TRACKING and count(t.get("n")) and 0 < t["n"] <= games
                and num(t.get("value")) and 0 <= t["value"] <= 200):
            tracking.append(dict(label=label, n=t["n"], value=t["value"], unit="per game"))
    return compact(games=games, days=120, as_of=seen.isoformat(), zones=zones, tracking=tracking,
                   source="ESPN play-by-play") if zones or tracking else {}


def for_line(srv, rec, ident, now):
    """Only the private, warm file for this exact player and scheduled fixture can add context."""
    sport, event = rec["sport"], rec["event"]
    start = ts(event.get("start_utc"))
    if not start or now >= start or not ident.get("event_id"):
        return {}
    if sport == "cfb":
        import workspace_newsports as ws
        return compact(weather=_cfb(ws._SNAP.get("cfb") or {}, ident, now, start))
    if sport in ("soccer", "tennis"):
        import workspace_expansion as ws
        snap = ws._SNAP.get(sport) or {}
        x = bound(snap, ident)
        if not x or not ws._eligible(x.get("offer"), sport, now.timestamp()):
            return {}
        who = (x.get("research") or {}).get("identity") or {}
        if who and (who.get("event_id") != ident["event_id"] or who.get("player_id") != ident["player"]):
            return {}
        if sport == "tennis":
            return compact(tennis=_tennis(x, now))
        return compact(soccer=_soccer(x, snap, ident["event_id"], start, now))
    import workspace_sports as ws
    pid = rec["player"].get("id")
    if not pid or not str(pid).startswith(sport + ":player:espn:") or not ws._PID_RE.fullmatch(str(pid)):
        return {}
    hist = peek(srv, ("ws_sp_file", "/api/sports/history", sport, pid)) or {}
    sidecar = hist.get("research_context") or {}
    if (hist.get("player_id") != pid or hist.get("league") != sport or
            sidecar.get("event_id") != ident["event_id"] or ts(sidecar.get("start_utc")) != start):
        return {}
    if sport == "nfl":
        return compact(weather=_weather(sidecar.get("weather") or {}, now, start))
    if not rec["player"].get("opponent") or sidecar.get("opponent") != rec["player"]["opponent"]:
        return {}
    return compact(shooting=_shooting(sidecar.get("shooting") or {}, now))

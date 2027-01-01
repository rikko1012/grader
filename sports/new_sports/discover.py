"""Bounded automatic pregame roster/event capture for real expansion sports."""
import json
import hashlib
import os
import time
from datetime import datetime,timedelta,timezone
from pathlib import Path
from . import entities,facts,player_images
from .collect import Client,ESPN
from .archive import save
from .identity import key,instant,team_keys,offer_team_keys


def _calendar_queue(offers, now, state):
    """Prioritize an unseen game without abandoning an unfinished roster or the rotation.

    The date is just a request hint. Both candidate days remain eligible and only
    the provider's event, teams and UTC start prove identity. A new line or a
    price move on the same game must never reset the cursor.
    """
    starts = {}
    dates = set()
    for o in offers:
        start = instant(o["start"])
        if start <= now:
            continue
        # US evening fixtures can still be active after UTC midnight. Never
        # discard the preceding local scoreboard then. DST boundary games
        # still get both days, so this order cannot assign their event.
        early = start.hour < 5
        primary = start.date() - timedelta(days=int(early))
        dates.update((primary,start.date()))
        yesterday = start.date() - timedelta(days=1)
        dates.add(yesterday)
        teams = tuple(sorted({key(o.get("team")), key(o.get("opponent"))} - {""}))
        starts.setdefault(primary, set()).add((start.isoformat(),teams))
    dates = sorted(dates)
    if not dates:
        return [],0,{},False
    fingerprints = {str(k):hashlib.sha256(json.dumps(sorted(v)).encode()).hexdigest() for k,v in starts.items()}
    proof = {k:v for k,v in state.get("calendars",{}).items() if fingerprints.get(k)==v}
    cursor = int(state.get("date_index",0)) % len(dates)
    resume = state.get("date") if state.get("done_teams") or state.get("in_progress") else None
    pending = [k for k in sorted(starts) if str(k) not in proof]
    fast = False
    if resume in {str(d) for d in dates}:
        idx = next(i for i,d in enumerate(dates) if str(d)==resume)
        fast = bool(state.get("promoted"))
    elif pending and not state.get("promoted"):
        idx = dates.index(pending[0])
        fast = idx!=cursor
    else:
        idx = cursor
    chosen = str(dates[idx])
    # Save the proof only after the full date was checked. A mid-batch failure
    # retains the next normal cursor and retries that date without extra calls.
    extra = {"calendars":proof,"promoted":fast,"normal_cursor":state.get("normal_cursor",cursor) if resume else cursor}
    if chosen in fingerprints:
        extra["new_signature"] = fingerprints[chosen]
    return dates,idx,extra,any(str(day)!=chosen for day in pending)


def _calendar_state(dates,offset,extra,done,at,fresh):
    day = str(dates[offset])
    result = dict(extra, date=day, checked_at=at, done_teams=[] if fresh else sorted(done),
                  in_progress=not fresh, date_index=offset)
    signature = result.pop("new_signature",None)
    if fresh:
        if signature:
            result["calendars"] = {**result["calendars"], day:signature}
        result["date_index"] = (result["normal_cursor"] if result["promoted"] else offset+1)%len(dates)
    return result


def _cfb_scorer_events(board, raw, slate, primary, at, hints=None):
    """Find alternate-only fixtures on the scoreboard we already fetched.

    Require a live, sealed Anytime TD quote on each side. These hints never
    resolve players or supply a game log. Only ESPN events enter the calendar.
    """
    from collections import Counter
    from offer_contracts import new_sports_prices as wire, pp_final
    try:
        block = board["research_prices"]
        seen, now = board["built_at"], wire.ts(at)
        if (not wire.enabled(wire.PP) or type(board["inventory_v"]) is not int or board["inventory_v"] != 1
                or (board["sport"], board["platform"]) != ("cfb", wire.PP)
                or (block["sport"], block["platform"], block["seen"]) != ("cfb", wire.PP, seen)
                or not 0 <= now - wire.ts(seen) < wire.LIFE
                or not isinstance(board["offers"], list) or type(board["inventory_rows"]) is not int
                or board["inventory_rows"] != len(board["offers"])
                or type(board["received"]) is not int or board["received"] <= len(board["offers"])
                or not isinstance(block["other"], list) or len(block["other"]) > wire.MAX_GROUPS + wire.MAX_PERIOD_GROUPS):
            return []
        regular = {o["event_id"] for o in board["offers"]}
        active = {str(t["id"]) for e in primary for t in e["teams"]}
        # schedule() already filtered non-pregame and incomplete competitions.
        # A second copy in any state invalidates the optional ID, even if its
        # clubs differ, and must not conflict with a regular event on load().
        counts = Counter("cfb:espn:" + str(c.get("id")) for e in raw["events"] for c in e.get("competitions", ()))
        candidates = [e for e in slate if e["status"] == "scheduled" and e["source"] == "espn"
                      and pp_final.source_id("cfb", e["id"]) and counts[e["id"]] == 1 and wire.ts(e["start"]) > now
                      and all(str(t["id"]).isascii() and str(t["id"]).isdecimal() for t in e["teams"])
                      and not active.intersection(str(t["id"]) for t in e["teams"])]
        if not candidates:
            return []
        groups = list(wire.groups("cfb", block["other"]))
        # Every listed full-game price consumes one original projection. The
        # separately merged first-half tab has its own received count.
        extra_prices = sum(len(prices[1]) for compact, prices, _ in groups
                           if compact[wire.OFFER.index("scope")] == "full_game")
        if board["received"] < len(board["offers"]) + extra_prices:
            return []
        ids = Counter(item[0][wire.OFFER.index("offer_id")] for item in groups)
        ids.update(o.get("offer_id") for o in board["offers"])
        pairs, excluded = {}, set()
        for item in groups:
            compact, prices, analysis = item
            eid = compact[wire.OFFER.index("event_id")]
            if (eid in regular or compact[wire.OFFER.index("stat")] != pp_final.ANY
                    or compact[wire.OFFER.index("scope")] != "full_game"):
                continue
            result = wire.extra("cfb", seen, item, now)
            if not result or analysis is not None:
                excluded.add(eid)
                continue
            o = result[0]["offer"]
            if (not pp_final.eligible(o) or ids[o["offer_id"]] != 1 or not o["offer_id"].isdecimal()
                    or o["match"] != " @ ".join(o["teams"]) or not key(o["team_name"]) or not key(o["opponent_name"])
                    or any(line <= 0 or sides != 1 for _, line, sides in prices[1])):
                excluded.add(eid)
                continue
            start, pair, names = pairs.setdefault(eid, (wire.ts(o["start"]), o["teams"], {}))
            labels = key(o["team_name"]), key(o["opponent_name"])
            if start != wire.ts(o["start"]) or pair != o["teams"] or names.setdefault(o["team"], labels) != labels:
                excluded.add(eid)

        owners = {}
        for event in slate:
            for team in event["teams"]:
                for label in team_keys(event, team):
                    owners.setdefault(label, set()).add(str(team["id"]))

        def club(event, team, tag, nickname, full):
            # A different scoreboard abbreviation is possible. A tag assigned
            # to a different club on this slate is an explicit contradiction.
            ids = {str(team["id"])}
            return (nickname != full and {nickname, full} <= team_keys(event, team) and owners.get(full) == ids
                    and owners.get(key(tag), ids) == ids)

        found = []
        for eid, (start, pair, names) in pairs.items():
            if eid in excluded or len(names) != 2:
                continue
            a, b = pair
            # The opposing quotes give each club's full name. Match both
            # names, including the mascot, without guessing at tag variants.
            matches = []
            for e in candidates:
                if wire.ts(e["start"]) != start:
                    continue
                x, y = e["teams"]
                if str(x["id"]) == str(y["id"]):
                    continue
                if any(club(e, left, a, names[a][0], names[b][1]) and club(e, right, b, names[b][0], names[a][1])
                       for left, right in ((x, y), (y, x))):
                    matches.append(e)
            if len(matches) == 1:
                found.append(matches[0])
                if hints is not None:
                    hints[matches[0]["id"]] = eid
        used = Counter(t["id"] for e in found for t in e["teams"])
        return [e for e in found if all(used[t["id"]] == 1 for t in e["teams"])]
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError, OSError):
        return []


def _cfb_stamp(path):
    try:
        s = path.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns
    except OSError:
        return None


def _cfb_scorer_order(pending, hints, at, path):
    """Order competing pairs on this scoreboard. This file grants no eligibility."""
    from offer_contracts import new_sports_prices as wire
    now = wire.ts(at)
    try:
        with path.open("rb") as f:
            records = json.loads(f.read(8192))
        turns = {k: t for k, t in records.items() if len(k) == 32 and k.isascii() and k.isalnum()
                 and type(t) in (float, int) and 0 <= now - t < 7 * 86400}
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        turns = {}
    tokens = {}

    def priority(item):
        event, _, _, last = item
        start, eid = wire.ts(event["start"]), event["id"]
        token = wire.digest([eid, hints[eid], start, sorted(str(t["id"]) for t in event["teams"])])
        tokens[eid] = token
        last = max(last, turns.get(token, 0))
        # Protect imminent kickoffs inside the official roster window. Beyond
        # it, a new pair should not wait behind the same first pair every turn.
        return (0, start, last) if start - now <= 21600 else (1, last, start)

    pending.sort(key=priority)
    return tokens, turns


def _cfb_scorer_rosters(board, stamp, raw, slate, events, at, calendar, client, base, spare):
    """Best effort, after the primary calendar and cursor are durable.

    Stage both rosters before publishing a game. A failed attempt spends a
    slot, never the collector's extra retry. Keep source-wide blocks intact.
    """
    from offer_contracts import new_sports_prices as wire, pp_final
    root = calendar.parent.parent
    original = _cfb_stamp(calendar)

    def current(event):
        tick = datetime.now(timezone.utc).timestamp()
        return (stamp == _cfb_stamp(root / "offers.json") and tick < wire.ts(event["start"])
                and 0 <= tick - wire.ts(board["built_at"]) < wire.LIFE)

    def valid(doc, team):
        people = doc.get("players")
        return (people and doc.get("requested_limit") == 500 and doc.get("team") == team
                and len({p["id"] for p in people}) == len(people)
                and all(p["team_id"] == team["id"] and p["sport"] == "cfb" and pp_final.source_id("cfb", p["id"])
                        and p["observed_at"] == doc["observed_at"] and isinstance(p["name"], str)
                        and p["name"].strip() for p in people))

    pending, ready, hints = [], [], {}
    for event in _cfb_scorer_events(board, raw, slate, events, at, hints):
        if not current(event):
            continue
        try:
            missing, checks, observed = [], [], []
            for team in event["teams"]:
                path = root / "rosters" / (team["id"] + ".json")
                now = datetime.now(timezone.utc)
                version = _cfb_stamp(path)
                doc, seen = _recent(path, "players", now)
                if seen and valid(doc, team):
                    observed.append(seen.timestamp())
                    if version and (now - seen).total_seconds() < 3600:
                        checks.append((path, version, seen.timestamp()))
                        continue
                missing.append((path, team))
            if len(missing) > spare:
                continue
            if missing:
                pending.append((event, missing, checks, min(observed) if len(observed) == 2 else 0))
            else:
                ready.append((event, [], checks))
        except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, OverflowError):
            continue

    # No new date, scoreboard or detail allowance. Read the small fairness
    # marker only if two eligible pairs actually need the same spare slots.
    tokens, turns, attempted = {}, {}, set()
    marker = root / ".cfb-scorer-turns.json"
    if sum(len(item[1]) for item in pending) > spare:
        tokens, turns = _cfb_scorer_order(pending, hints, at, marker)
    for event, missing, checks, _ in pending:
        if len(missing) > spare:
            continue
        try:
            staged = []
            for path, team in missing:
                if not current(event):
                    break
                spare -= 1
                if tokens:
                    attempted.add(tokens[event["id"]])
                retry = getattr(client, "retry_slot", False)
                if retry:
                    client.retry_slot = False
                try:
                    body = json.loads(client.get(f'{base}/teams/{team["id"]}/roster?limit=500'))
                finally:
                    if retry:
                        client.retry_slot = retry
                seen = datetime.now(timezone.utc).isoformat()
                doc = dict(observed_at=seen, team=team, requested_limit=500,
                           players=entities.roster(body, "cfb", team["id"], seen))
                if not valid(doc, team):
                    break
                staged.append((path, doc))
            else:
                ready.append((event, staged, checks))
        except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, OverflowError, RuntimeError) as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) in (403, 429):
                raise

    if attempted and original and _cfb_stamp(calendar) == original and stamp == _cfb_stamp(root / "offers.json"):
        # Count failed attempts too, so one bad roster cannot consume every
        # turn. Never put these timestamps in the calendar or player records.
        try:
            turns.update(dict.fromkeys(attempted, wire.ts(at)))
            save(marker, dict(sorted(turns.items(), key=lambda it: it[1])[-64:]))
        except (OSError, TypeError, ValueError):
            pass

    added, fetched = [], 0
    try:
        for event, staged, checks in ready:
            if not current(event):
                continue
            now = datetime.now(timezone.utc).timestamp()
            if any(_cfb_stamp(p) != version or not 0 <= now - seen < 3600 for p, version, seen in checks):
                continue
            for path, doc in staged:
                save(path, doc)
                fetched += 1
            added.append(event)
        # A withdrawal, quote expiry or newer primary capture during these
        # reads leaves the original file and primary rotation untouched.
        added = [e for e in added if current(e)]
        if added and original and _cfb_stamp(calendar) == original:
            # This affects only the order of optional PP reads. Keep it
            # outside official event, team, player and offer records.
            save(calendar, {"observed_at": at, "events": events + added,
                            "scorer_tail": {e["id"]: hints[e["id"]] for e in added}})
            return len(added), fetched, spare
    except (OSError, TypeError, ValueError):
        pass
    return 0, fetched, spare


def _roster_turn(sport, max_details):
    """Primary rosters in one turn. With 4 per 5 minutes a day of nine NHL games took over 20 minutes, and the lines of the
    last teams had no game log until then (live 2027-01-01 19:02-19:45Z). One request a second and the stop on 403 / 429
    are the client's own. SPORTS_NHL_ROSTER_TURN_0101=0: 4 as before."""
    if sport == "nhl" and max_details == 4 and os.getenv("SPORTS_NHL_ROSTER_TURN_0101", "1") == "1":
        return 10
    return max_details


def batch(sport,day,root,max_details=4,client=None):
    if sport in ('cod','valorant'):
        from .esports_discover import batch as esports_batch
        return esports_batch(sport,day,root,max_details,client)
    if sport not in ('wnba','cbb','cfb','mlb','nhl'):raise ValueError('unsupported entity source')
    directory=Path(root)/sport
    offer_files=[p for p in (directory/'offers.json',directory/'underdog-offers.json') if p.exists()]
    if not offer_files:return {'sport':sport,'cycle_complete':True,'reason':'awaiting_offers'}
    offers, pp, stamp = [], None, None
    for p in offer_files:
        if p.name == "offers.json" and (
                sport == "cfb" and os.getenv("SPORTS_CFB_SCORER_ROSTERS_1228", "1") == "1"
                or sport == "nhl" and os.getenv("SPORTS_NHL_PP_ROSTERS_1229", "1") == "1"):
            stamp = _cfb_stamp(p)
        data = json.loads(p.read_text())
        offers.extend(data.get("offers", []))
        if stamp and p.name == "offers.json":
            pp = data
        del data
    if not offers and not (sport == "nhl" and pp):return {'sport':sport,'cycle_complete':True,'reason':'no_offered_games'}
    roster_turn=_roster_turn(sport,max_details)
    if client is None:
        client=Client(max_details+2)
        client.remaining+=roster_turn-max_details       # not a larger budget from the start: that one has no retry slot
        if sport=="nhl" and pp:
            from .nhl_price_rosters import roomy
            client.remaining+=4 if roomy() else 0       # the goals-only games' own sends
    spare_deadline = time.monotonic() + 90 if pp else None
    had_retry = bool(pp and getattr(client, "retry_slot", False))
    now=datetime.now(timezone.utc)
    state_path=directory/'entities-progress.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    priority = os.environ.get("SPORTS_ACTIVE_CALENDAR","1")!="0" and sport in ("cbb","cfb","nhl")
    if priority:
        listed = offers
        if sport == "nhl" and pp and offers:
            from . import nhl_price_rosters
            if nhl_price_rosters.roomy():               # a game with only goals lines is a new game too
                listed = offers + nhl_price_rosters.seeds(pp, now.timestamp())
        dates,offset,extra,followup = _calendar_queue(listed, now, state)
    else:
        dates=sorted({d for o in offers for d in (datetime.fromisoformat(o['start']).date(),datetime.fromisoformat(o['start']).date()-timedelta(days=1)) if d>=now.date()-timedelta(days=1)})
        offset=int(state.get('date_index',0))%max(len(dates),1)
        extra,followup={},False
    if not dates and sport == "nhl" and pp and priority:
        from . import nhl_price_rosters
        # An alternate-only date never changes the normal rotation.
        alternates = nhl_price_rosters.seeds(pp, now.timestamp())
        if alternates and stamp == _cfb_stamp(directory / "offers.json"):
            state_path = directory / "price-roster-progress.json"
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
            dates,offset,extra,followup = _calendar_queue(alternates, now, state)
    if not dates:return {'sport':sport,'cycle_complete':True,'reason':'no_upcoming_offers' if offers else 'no_offered_games'}
    date=dates[offset]
    if sport in ESPN:
        base='https://site.api.espn.com/apis/site/v2/sports/'+ESPN[sport]
        group='&groups=80' if sport=='cfb' else '&groups=50' if sport=='cbb' else ''
        url=f'{base}/scoreboard?dates={date:%Y%m%d}&limit=500{group}'
    elif sport=='nhl':url=f'https://api-web.nhle.com/v1/score/{date}'
    else:url=f'https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={date}&hydrate=team,probablePitcher'
    raw=json.loads(client.get(url))
    # Availability starts after the response is received, not when the request
    # began. Slow fetches must not leak new event facts into earlier forecasts.
    at=datetime.now(timezone.utc).isoformat()
    expected='events' if sport in ESPN else 'games' if sport=='nhl' else 'dates'
    if not isinstance(raw.get(expected),list):raise ValueError('source schedule schema missing')
    slate=entities.schedule(raw,sport,at)
    # Capture only events represented in the actual prop feed. An entire college
    # slate can contain hundreds of teams with no offered player at all.
    def relevant(e):
        aliases={v for t in e['teams'] for v in team_keys(e, t)}
        return any(abs((instant(e['start'])-instant(o['start'])).total_seconds())<=900 and
                   offer_team_keys(o)&aliases for o in offers)
    events=[e for e in slate if relevant(e)]
    for event in events:facts.append(directory,sport,'event',event['id'],event,at)
    from forecast_feedback import event_clock
    event_clock.record("schedule",root,sport,events)
    if sport in ("cfb","nhl"):
        event_clock.record("schedule",directory,sport,events)
        from forecast_feedback import period_receipts
        if period_receipts.enabled(sport):
            event_clock.record("schedule", directory / period_receipts.STORE, sport, events)
        if sport == "cfb":
            from forecast_feedback import cfb_receipts
            if cfb_receipts.enabled():
                event_clock.record("schedule", directory / cfb_receipts.STORE, sport, events)
        if sport == "nhl":
            from forecast_feedback import nhl_receipts
            if nhl_receipts.enabled():
                event_clock.record("schedule", directory / nhl_receipts.STORE, sport, events)
    # Keep recent snapshots for other dates, remove cancelled/changed events on
    # this fetched date by replacing that date's bucket, not appending forever.
    calendar=directory/'calendar';calendar.mkdir(parents=True,exist_ok=True)
    save(calendar/(str(date)+'.json'),{'observed_at':at,'events':events})
    teams={str(t['id']):t for e in events for t in e['teams']}
    roster_dir=directory/'rosters';roster_dir.mkdir(parents=True,exist_ok=True)
    completed=0
    done=set(state.get('done_teams',[])) if state.get('date')==str(date) else set()
    # The default ESPN roster stops at 100. On this slate every college
    # football team had additional players. Re-read truncated legacy files
    # on their next turn, retaining earlier data if the source fails.
    def limited(path):
        if sport!='cfb' or not path.exists():return False
        try:
            doc=json.loads(path.read_text())
            return doc.get("requested_limit")!=500 and len(doc.get("players") or ())==100
        except (OSError,ValueError,TypeError,AttributeError):return True
    ordered=sorted(teams.values(),key=lambda t:(roster_dir/(str(t['id'])+'.json')).stat().st_mtime if (roster_dir/(str(t['id'])+'.json')).exists() else 0)
    for t in ordered:
        p=roster_dir/(str(t['id'])+'.json')
        retry=limited(p)
        if retry:done.discard(str(t['id']))
        if str(t['id']) in done:continue
        if not retry and p.exists() and datetime.now(timezone.utc).timestamp()-p.stat().st_mtime<3600:
            done.add(str(t['id']));continue
        if completed>=roster_turn:break
        if sport in ESPN:
            url=f'{base}/teams/{t["id"]}/roster'
            if sport=='cfb':url+='?limit=500'
        elif sport=='nhl':
            # The official score feed's first alias is its exact team abbreviation.
            abbr=t['aliases'][0]
            if not abbr.isalpha() or not 2<=len(abbr)<=3:raise ValueError('invalid NHL team abbreviation')
            url=f'https://api-web.nhle.com/v1/roster/{abbr}/current'
        # mw-1220 (mlb-wnba-1220): hydrate=person carries batSide / pitchHand on the same request (checked 2026-12-20)
        else:url=f'https://statsapi.mlb.com/api/v1/teams/{t["id"]}/roster?rosterType=active&hydrate=person'
        body=json.loads(client.get(url));seen=datetime.now(timezone.utc).isoformat()
        players=entities.roster(body,sport,t['id'],seen)
        if not players:raise ValueError('official roster has no players')
        facts.append(directory,sport,'roster',t['id'],{'team':t,'players':players},seen)
        save(p,{'observed_at':seen,'team':t,'players':players,
                **({'requested_limit':500} if sport=='cfb' else {})});completed+=1
        if sport != 'mlb':
            player_images.remember(directory,sport,'roster',body)
        done.add(str(t['id']))
        save(state_path,_calendar_state(dates,offset,extra,done,at,False) if priority else
             {'date_index':offset,'date':str(date),'done_teams':sorted(done),'checked_at':at})
    # Stay on a date until all its teams have fresh rosters; later batches pick
    # the oldest team first, so a 100-game college slate cannot starve team #5.
    fresh=all(str(t['id']) in done and not limited(roster_dir/(str(t['id'])+'.json')) for t in teams.values())
    save(state_path,_calendar_state(dates,offset,extra,done,at,fresh) if priority else
         {'date_index':(offset+1)%len(dates) if fresh else offset,'date':str(date),
          'done_teams':[] if fresh else sorted(done),'checked_at':at})

    # Price-only teams may use spare slots on this existing turn only.
    added, fcs, skater_reads = 0, None, 0
    if sport == "nhl" and pp and stamp == _cfb_stamp(directory / "offers.json"):
        from . import nhl_price_rosters
        # An unfinished primary roster or unseen primary date can still revalidate local
        # evidence, but it never gives up a send or borrows the collector's retry.
        spare = max(0, min(max_details, 4)-completed) if fresh and not followup else 0
        own = 4 if fresh and not followup and max_details == 4 and nhl_price_rosters.roomy() else spare
        nhl_added, fetched = nhl_price_rosters.collect(
            directory, pp, stamp, raw, slate, events, at, calendar/(str(date)+'.json'), client,
            own, spare_deadline, lambda: datetime.now(timezone.utc))
        completed += fetched
        # Keep a late team roster from blanking an otherwise proven game
        # log. Only unspent official discovery turns, after price rosters.
        room = max(0, spare - fetched)
        if (room >= 2 and not (had_retry and not getattr(client, "retry_slot", False))
                and stamp == _cfb_stamp(directory / "offers.json")):
            from . import nhl_recalled
            skater_reads = nhl_recalled.collect(directory, offers, events, client, room, spare_deadline,
                                                lambda: datetime.now(timezone.utc))
    else:
        nhl_added = 0
    if sport == "cfb" and fresh and pp and stamp == _cfb_stamp(directory / "offers.json"):
        added, fetched, left = _cfb_scorer_rosters(pp, stamp, raw, slate, events, at, calendar/(str(date)+'.json'),
                                                   client, base, max_details-completed)
        # Count attempted requests, not only published rosters. Never use a
        # retry slot, delay a pending date or exceed one index plus four sends.
        if (priority and not followup and not extra.get("promoted") and not state.get("in_progress")
                and not added and left == max_details-completed and 3 <= left <= max_details <= 4
                and not (had_retry and not getattr(client, "retry_slot", False))):
            from . import cfb_spare
            fcs = cfb_spare.collect(directory, pp, stamp, offers, dates, client, base, spare_deadline,
                                    lambda: datetime.now(timezone.utc))
        completed += fetched
    return {'sport':sport,'cycle_complete':fresh,'events':len(events)+added,'rosters_fetched':completed,'date':str(date),
            **({'nhl_pp_events': nhl_added} if nhl_added else {}),
            **({'nhl_skater_reads': skater_reads} if skater_reads else {}),
            **({'cfb_fcs_scorers': fcs} if fcs else {}),
            **({'needs_calendar_followup':True} if followup else {})}


# A pin is local to one member build. Never import a prior board, forecast,
# price, game log or roster. Optional roster comparisons are confined to the
# original calendar budget and the ordinary reads of this same build.
class _NhlPin(dict):
    """Any rollover proof belongs only to these pages and this build."""
    paired_only = False
    prior_pair = None
    roster_read = None
    early = None
    early_proof = None
    next_unread = None
    future_pair = None


class _ShortNhlPin(_NhlPin):
    """Yesterday was never read before the eager pin deadline."""

    def __init__(self, pages, path, room):
        super().__init__(pages)
        self.unread = path, room


def pin_nhl(directory, at):
    """Local schedule and optional opening proof only. Never carry data between builds."""
    if directory.name != "nhl":
        return {}
    pages, room, stop = _NhlPin(), 65536, time.monotonic() + .025
    for offset in (0, -1, 1):
        if room <= 0 or time.monotonic() >= stop:
            if room > 0 and offset == -1 and pages:
                yesterday = (at.date() - timedelta(days=1)).isoformat() + ".json"
                pages = _ShortNhlPin(pages, directory / "calendar" / yesterday, room)
            if room > 0 and offset in (-1, 1) and pages:
                tomorrow = (at.date() + timedelta(days=1)).isoformat() + ".json"
                pages.next_unread = directory / "calendar" / tomorrow, room
                if offset == -1:
                    return pages
            break
        day = at.date() + timedelta(days=offset)
        path = directory / "calendar" / (day.isoformat() + ".json")
        try:
            with path.open("rb") as f:
                raw = f.read(room + 1)
            if 0 < len(raw) <= room:
                pages[path] = at, raw
            room -= len(raw)
        except OSError:
            continue
    if (pages and os.getenv("SPORTS_NHL_ROSTER_START_1231", "1") == "1"
            and os.getenv("SPORTS_NHL_PP_ROSTER_CONFIRM_1231", "1") == "1"):
        from .nhl_roster_confirm import start
        start(directory, pages, at, stop, time.monotonic)
    return pages


def _same_nhl_day(path, at, updated, stamp, pinned, removed=None):
    """A later clock alone may confirm the original page, never contribute a fact."""
    from .nhl_roster_confirm import unique_fields
    cutoff, raw = pinned[path]
    wall = datetime.now(timezone.utc)
    if at != cutoff or not at < stamp <= wall or (wall - at).total_seconds() > 60:
        return
    old = json.loads(raw, object_pairs_hook=unique_fields)
    seen = instant(old["observed_at"])
    if seen > at or (wall - seen).total_seconds() > 21600:
        return

    def schedule(doc, when):
        rows = doc["events"]
        if set(doc) != {"events", "observed_at"} or not isinstance(rows, list) or not 0 < len(rows) <= 32:
            raise ValueError("invalid schedule")
        games = {}
        for row in rows:
            key = row["id"]
            if (row["sport"] != "nhl" or row["source"] != "nhl" or row["status"] != "scheduled"
                    or not key.startswith("nhl:nhl:") or not key[8:].isdecimal() or key in games
                    or instant(row["observed_at"]) != when or instant(row["start"]) <= wall):
                raise ValueError("invalid NHL event")
            games[key] = {k: v for k, v in row.items() if k != "observed_at"}
        return json.dumps(games, sort_keys=True, allow_nan=False)

    # Only a second, optional price read can see this transition. A new
    # calendar may omit already locked games. Never bring those games back,
    # add new games, or accept a kickoff that crossed this build's cutoff.
    closed = []
    if removed is not None:
        old, closed = _future_nhl_games(old, seen, at)
    if schedule(old, seen) == schedule(updated, stamp):
        if closed:
            removed.extend(closed)
        return old, seen


def _future_nhl_games(old, seen, cutoff):
    """Remove only games already closed on the first pass, never a live club's competing identity."""
    if set(old) != {"events", "observed_at"} or not isinstance(old["events"], list) or len(old["events"]) > 32:
        raise ValueError("invalid hockey schedule")
    games, closed, ids, clubs, aliases = [], [], set(), set(), set()
    for game in old["events"]:
        eid = game["id"]
        start = instant(game["start"])
        if (game["source"] != "nhl" or game["sport"] != "nhl" or game["status"] != "scheduled"
                or not eid.startswith("nhl:nhl:") or not eid[8:].isascii() or not eid[8:].isdecimal()
                or eid[8] == "0" or eid in ids or instant(game["observed_at"]) != seen
                or start <= seen or len(game["teams"]) != 2):
            raise ValueError("invalid hockey game")
        ids.add(eid)
        for team in game["teams"]:
            tid = str(team["id"])
            names = team_keys(game, team)
            if (not tid.isascii() or not tid.isdecimal() or tid.startswith("0") or tid in clubs
                    or not team["aliases"] or not all(isinstance(a, str) and key(a) for a in team["aliases"])
                    or not names or not aliases.isdisjoint(names)):
                raise ValueError("ambiguous hockey team")
            clubs.add(tid)
            aliases.update(names)
        (closed if start < cutoff else games).append(game)
    return dict(old, events=games), closed


def _independent_nhl_day(ordinary, pages, at, events, backup, conflicts, restored_path):
    """Accept one other unchanged, pinned date only if neither schedule can identify a game or club on the other."""
    if len(ordinary) != 1 or conflicts.keys() != backup.keys() or not events.keys().isdisjoint(backup):
        return False
    path, count = ordinary[0]
    # _recent drops this pin on any byte change. Count before _latest so a duplicate cannot disappear.
    if path not in pages or pages[path][0] != at or count != len(events) or count > 32:
        return False
    wall = datetime.now(timezone.utc)
    if not 0 <= (wall - at).total_seconds() <= 60:
        return False
    # Yesterday stays an ordinary read (including its earlier-start locks).
    # Never recover a started game or one crossing kickoff during this build.
    past = isinstance(pages, _NhlPin) and pages.prior_pair == (path, restored_path)
    clubs, aliases = set(), set()
    for day in (events, backup):
        for eid, (stamp, event) in day.items():
            if (event is None or not eid.isascii() or not eid[8:].isdecimal() or eid[8] == "0"
                    or (wall - stamp).total_seconds() > 21600):
                return False
            start = instant(event["start"])
            if start <= wall and not (past and day is events and start < at):
                return False
            for team in event["teams"]:
                tid = str(team["id"])
                if (not tid.isascii() or not tid.isdecimal() or tid.startswith("0") or tid in clubs or not team["aliases"]
                        or not all(isinstance(a, str) and key(a) for a in team["aliases"])):
                    return False
                names = team_keys(event, team)
                if not aliases.isdisjoint(names):
                    return False
                clubs.add(tid)
                aliases.update(names)
    return True


def pin_cfb(directory, at):
    if directory.name != 'cfb':
        return {}
    pages, room = {}, 256 * 1024
    deadline = time.monotonic() + .100
    try:
        paths = sorted((directory / "calendar").glob("*.json"))[-16:]
    except OSError:
        return {}
    for path in reversed(paths):
        limit = min(65536, room)
        if not limit or time.monotonic() >= deadline:
            break
        try:
            with path.open("rb") as f:
                raw = f.read(limit + 1)
            if 0 < len(raw) <= limit:
                pages[path] = (at, raw)
                room -= len(raw)
        except OSError:
            continue
    return pages


def _same_cfb_day(path, at, updated, stamp, pinned):
    """Later data may veto the original page but cannot supply facts."""
    cutoff, raw = pinned[path]
    read_at = datetime.now(timezone.utc)
    if at != cutoff or not at < stamp <= read_at or (read_at - at).total_seconds() > 60:
        return
    earlier = json.loads(raw)
    seen = instant(earlier["observed_at"])
    if seen > at or (read_at - seen).total_seconds() > 21600:
        return

    def fixtures(page, when):
        rows = page["events"]
        if not isinstance(rows, list) or not 0 < len(rows) <= 64:
            raise ValueError("invalid schedule")
        out = {}
        for row in rows:
            if (row["sport"] != "cfb" or row["source"] != "espn" or row["status"] != "scheduled"
                    or instant(row["observed_at"]) != when or instant(row["start"]) <= read_at
                    or not row["id"].startswith("cfb:espn:") or row["id"] in out):
                raise ValueError("changed event")
            # Only the earlier context (including weather) may reach the board.
            out[row["id"]] = {k:v for k,v in row.items() if k not in ("observed_at", "context")}
        return out

    if (fixtures(earlier, seen) == fixtures(updated, stamp)
            and earlier.get("scorer_tail") == updated.get("scorer_tail")):
        return earlier, seen


def _recent(path, field, at, pinned=None, conflicts=None, recovered=None, remember=None, later=None, removed=None):
    """A partial local file cannot make a different team's catalog unavailable."""
    try:
        raw = path.read_bytes()
        if field == "events" and isinstance(pinned, _NhlPin):
            from .nhl_roster_confirm import unique_fields
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
        else:
            data = json.loads(raw.decode("utf-8"))
        stamp = instant(data["observed_at"])
        if isinstance(data[field], list) and 0 <= (at - stamp).total_seconds() <= 21600:
            if pinned and path in pinned and raw != pinned[path][1]:
                pinned.pop(path, None)
            if remember is not None:
                room, staged = remember
                if len(raw) <= room:
                    staged[path] = at, raw
            return data, stamp
        if later is not None and field == "players" and stamp > at:
            # A partial second observation cannot disprove a cross-team move.
            later[path] = raw if len(raw) <= 32768 else None
        if conflicts is not None and stamp > at:
            # A second date may already report this same game as rescheduled.
            for row in data[field]:
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    conflicts[row["id"]] = conflicts.get(row["id"], 0) + 1
        if pinned and path in pinned and field == "events" and stamp > at:
            if recovered is not None:
                old = _same_nhl_day(path, at, data, stamp, pinned, removed)
                if old:
                    recovered.add(path)
            else:
                old = _same_cfb_day(path, at, data, stamp, pinned)
            if old:
                return old
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        pass
    if pinned:
        pinned.pop(path, None)  # Do not restore after a withdrawal or failed read.
    return {}, None


def _latest(index, key, row, stamp):
    """One source identity per clock. Do not choose between conflicting copies."""
    old = index.get(key)
    if old is None or stamp > old[0]:
        index[key] = (stamp, row)
    elif stamp == old[0] and row != old[1]:
        index[key] = (stamp, None)


def load(directory,now,scorer_tail=None,*,cfb_pages=None,nhl_pages=None,nhl_price_pass=None,nhl_stats=None):
    """Only bounded recent catalog snapshots; no member request fetches sources."""
    directory=Path(directory);at=datetime.fromisoformat(now.replace('Z','+00:00'))
    if directory.name in ('cod','valorant'):
        from .esports_discover import load as esports_load
        return esports_load(directory,now)
    sport = directory.name
    source = "espn" if sport in ESPN else sport
    prefix = f"{sport}:{source}:"
    events={};players={}
    tails = {}
    pages = cfb_pages if sport == "cfb" else nhl_pages if sport == "nhl" else None
    recovered = set() if pages and sport == "nhl" else None
    # A slow eager read can miss yesterday. The first ordinary lookup already
    # reads that file. Keep its exact bytes once, within the original size cap.
    unread = None
    if isinstance(pages, _ShortNhlPin):
        unread, pages.unread = pages.unread, None
    staged = {}
    paths = sorted((directory/'calendar').glob('*.json'))[-16:]
    next_page = future_pair = None
    removed = []
    if isinstance(pages, _NhlPin):
        if os.getenv("SPORTS_NHL_NEXT_DATE_1231", "1") == "1":
            if nhl_price_pass is False:
                next_page = pages.next_unread
            elif (nhl_price_pass is True and pages.future_pair and pages.roster_read
                  and pages.roster_read[0] == at and pages.roster_read[3] == paths):
                future_pair = pages.future_pair
        pages.next_unread = pages.future_pair = None
    backup = {}
    ordinary = []
    if pages:
        for missing in pages.keys() - set(paths):
            pages.pop(missing)
    conflicts = {} if pages else None
    for p in paths:
        remember = (unread[1], staged) if unread and p == unread[0] else None
        if next_page and p == next_page[0] and not staged:
            remember = (next_page[1], staged)
        data, stamp = _recent(p, "events", at, pages, conflicts, recovered, remember,
                              removed=removed if future_pair and p == future_pair[0] else None)
        source_events = backup if recovered and p in recovered else events
        if recovered is not None and source_events is events and data.get("events"):
            ordinary.append((p, len(data["events"]) if set(data) == {"events", "observed_at"} else 0))
        for e in data.get("events", ()):
            if not isinstance(e, dict) or not str(e.get("id") or "").startswith(prefix):
                continue
            try:
                teams = e["teams"]
                valid = (e["sport"] == sport and e["source"] == source and e["status"] == "scheduled"
                         and instant(e["observed_at"]) == stamp and instant(e["start"]) > stamp
                         and isinstance(teams, list) and len(teams) == 2
                         and all(t["id"] and str(t["id"]).isalnum() and isinstance(t["aliases"], list)
                                 for t in teams) and str(teams[0]["id"]) != str(teams[1]["id"]))
            except (ValueError, TypeError, KeyError, OverflowError):
                valid = False
            # An official reschedule can cross midnight or the year boundary.
            # The capture clock wins over the date on the filename.
            _latest(source_events, e["id"], e if valid else None, stamp)
            if valid and scorer_tail is not None and sport == "cfb":
                hints = data.get("scorer_tail")
                book = hints.get(e["id"]) if isinstance(hints, dict) else None
                if not (isinstance(book, str) and book.startswith("cfb:prizepicks:") and len(book) <= 160):
                    book = None
                pair = e["id"], stamp
                # An ordinary copy at the same clock retains its original priority.
                tails[pair] = book if tails.get(pair, book) == book else None
    # A timestamp-only rewrite can happen between the standard and alternative
    # reads. Keep both dates in their original order with their original clocks.
    paired = None
    retain_pair = False
    roster_safe = False
    if recovered is not None:
        roster_safe = not conflicts
        pair_required = isinstance(pages, _NhlPin) and pages.paired_only
        candidate = next(iter(recovered)) if len(recovered) == 1 else None
        if (candidate and backup and (not removed or (
                len(ordinary) == 1 and ordinary[0][0] == future_pair[1]
                and all(e["id"] not in events for e in removed)))
                and all(conflicts.get(k) == 1 and row is not None for k, (_, row) in backup.items())
                and ((not events and not pair_required)
                     or _independent_nhl_day(ordinary, pages, at, events, backup, conflicts, candidate))):
            if events:
                paired = candidate
                events = backup | events if paired < ordinary[0][0] else events | backup
            else:
                events = backup
            roster_safe = conflicts.keys() == backup.keys()
        else:
            for path in recovered:
                pages.pop(path, None)
        upcoming = (len(ordinary) == 2 and ordinary[0][0].name == at.date().isoformat() + ".json"
                    and ordinary[1][0].name == (at.date() + timedelta(days=1)).isoformat() + ".json"
                    and ordinary[0][0] in pages and pages[ordinary[0][0]][0] == at)
        # A valid empty tomorrow can be staged by the first normal read
        # after the opening deadline. It must not mask yesterday's pin or
        # let today's rewritten schedule stand alone if yesterday goes away.
        if next_page and not upcoming:
            staged.pop(next_page[0], None)
        new_pair = (upcoming and next_page and next_page[0] == ordinary[1][0]
                    and next_page[0] in staged and staged[next_page[0]][0] == at)
        retain_pair = (isinstance(pages, _NhlPin) and not conflicts and not recovered and len(ordinary) == 2
                       and (new_pair or (ordinary[0][0] in (staged or pages)
                                         and ordinary[1][0] in pages and pages[ordinary[1][0]][0] == at))
                       and all(0 < n <= 32 for _, n in ordinary) and sum(n for _, n in ordinary) == len(events)
                       and all(e is not None for _, e in events.values()))
        conflicts = None  # Never change the ordinary NHL result on another date.
    live = [e for _, e in events.values() if e is not None
            and (not conflicts or conflicts.get(e["id"], 0) < 2)]
    if scorer_tail is not None:
        for e in live:
            book = tails.get((e["id"], events[e["id"]][0]))
            if book:
                scorer_tail.add((book, e["start"]))
    team_ids={str(t['id']) for e in live for t in e['teams']}
    before = after = original = early = changed = None
    proof = current = None
    if isinstance(pages, _NhlPin) and nhl_price_pass is not None:
        original, pages.roster_read = pages.roster_read, None
        early, pages.early = pages.early, None
        proof, pages.early_proof = pages.early_proof, None
        if (pages and roster_safe and 0 < len(team_ids) <= 32 and len(live) <= 32
                and all(path in pages or path in staged for path, _ in ordinary)
                and sum(size for _, size in ordinary) + len(backup) == len(live)
                and os.getenv("SPORTS_NHL_PP_ROSTER_CONFIRM_1231", "1") == "1"):
            if not nhl_price_pass:
                before = {}
                if early and early[0] == at:
                    changed = {}
            elif original and original[0] == at and original[3] == paths:
                after = {}
                if proof:
                    current = {}
    for tid in sorted(team_ids):
        p=directory/'rosters'/(tid+'.json')
        if before is not None:
            data, stamp = _recent(p, "players", at, remember=(32768, before), later=changed)
        elif after is not None:
            data, stamp = _recent(p, "players", at, later=after,
                                  remember=(32768, current) if current is not None else None)
        else:
            data, stamp = _recent(p, "players", at)
        if "team" in data and (not isinstance(data["team"], dict) or str(data["team"].get("id")) != tid):
            continue
        for player in data.get("players", ()):
            if not isinstance(player, dict) or not str(player.get("id") or "").startswith(prefix):
                continue
            try:
                valid = (player["sport"] == sport and str(player["team_id"]) == tid
                         and instant(player["observed_at"]) == stamp
                         and isinstance(player["name"], str) and player["name"].strip()
                         and isinstance(player.get("aliases", []), list))
            except (ValueError, TypeError, KeyError, OverflowError):
                valid = False
            _latest(players, (player["id"],tid), player if valid else None, stamp)
    if retain_pair and len(players) == len({pid for pid, _ in players}):
        # Never influence this lookup. Only a subsequent recheck of both
        # dates can admit a clock-only rewrite on the price pass.
        if staged:
            pages.update(staged)
            pages.paired_only = True
        if upcoming and nhl_price_pass is False:
            pages.future_pair = ordinary[0][0], ordinary[1][0]
        (prior, count), (today, _) = ordinary
        # The pre-cutoff slate already included all of yesterday's starts.
        # Only today's all-future schedule can be rechecked for a clock change.
        # Paths are sorted, and the exact counts above exclude duplicates.
        if (os.getenv("SPORTS_NHL_CALENDAR_ROLLOVER_1231", "1") == "1"
                and prior.name == (at.date() - timedelta(days=1)).isoformat() + ".json"
                and today.name == at.date().isoformat() + ".json" and pages[prior][0] == at
                and all(instant(e["start"]) < at for e in live[:count])):
            pages.prior_pair = (prior, today)
            pages.paired_only = True
    if paired and len(players) != len({pid for pid, _ in players}):
        # The same official skater on two clubs cannot justify adding a date.
        # Keep the ordinary result exactly as it would be without the pin.
        pages.pop(paired, None)
        live = [e for e in live if e["id"] not in backup]
        ordinary_teams = {str(t["id"]) for e in live for t in e["teams"]}
        players = {k: v for k, v in players.items() if k[1] in ordinary_teams}
    if changed and len(players) == len({pid for pid, _ in players}):
        from .nhl_roster_confirm import confirm, unchanged
        wall, accepted = datetime.now(timezone.utc), {}
        if unchanged(early, before, changed, live, wall):
            confirm((*early, paths), changed, live, players, wall, None, accepted=accepted)
            if accepted:
                pages.early_proof = before.copy(), changed, tuple(accepted)
                before.update(accepted)
        if nhl_stats is not None:
            nhl_stats["nhl_early_rosters_later"] = len(changed)
            nhl_stats["nhl_early_rosters_confirmed"] = len(accepted)
    if before and len(players) == len({pid for pid, _ in players}):
        try:
            pages.roster_read = (at, before, json.dumps(live, sort_keys=True, allow_nan=False), paths)
        except (ValueError, TypeError, RecursionError):
            pass
    elif after:
        from .nhl_roster_confirm import confirm
        if paired and removed:
            # Keep original roster bytes and the entire unchanged partner
            # calendar. Only the validated, already closed IDs may disappear.
            closed = {game["id"] for game in removed}
            opening = json.loads(original[2])
            if [game for game in opening if game["id"] in closed] == removed:
                active = [game for game in opening if game["id"] not in closed]
                original = (*original[:2], json.dumps(active, sort_keys=True, allow_nan=False), original[3])
        if proof and (current != proof[0] or after != proof[1]):
            # A further rewrite, rollback or withdrawal cancels the optional
            # opening evidence. Ordinary proofs still stand on their own.
            for path in proof[2]:
                original[1].pop(path, None)
        confirm(original, after, live, players, datetime.now(timezone.utc), nhl_stats)
    return live, [p for _, p in players.values() if p is not None]

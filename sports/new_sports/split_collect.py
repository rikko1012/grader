"""Resumable GitHub-only acquisition of missing CFB/NHL research stats.

Read final game ids from preserved history. Never create new games, copy play
descriptions to disk, or change the tables used to fit and settle forecasts.
"""
import hashlib
import json
import time
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from requests import HTTPError, ReadTimeout

from . import history_capacity, nhl_first_period, settle, splits, store, source_archive
from .archive import save
from .collect import Client
from .identity import instant


class _SplitReads:
    """Record the exact NHL day, game revisions and GET without logging URLs.
    The existing client retains its budget, pacing, timeouts and source holds.
    """
    def __init__(self, client, day, batch):
        self.client = client
        self.page = json.dumps([day, batch], separators=(",", ":"))
        self.returned = []

    @property
    def remaining(self):
        return getattr(self.client, "remaining", 0)

    def get(self, url):
        target = hashlib.sha256((self.page + "\n" + url).encode()).hexdigest()
        try:
            data = self.client.get(url)
        except ReadTimeout as exc:
            if exc.response is None:
                exc.nhl_split_target = target
            raise
        self.returned.append(target)
        return data


def _inventory(path, sport, at):
    # The store is local to this sport's isolated runner. Only final full-game
    # boxes can authorize the next fetch. Corrections re-open a previous game.
    lower=(at-timedelta(days=370)).isoformat()
    sport_id = "cfb:espn:" if sport=="cfb" else "nhl:nhl:"
    condition = "sport=? AND scope='full_game' AND start>=? AND start<? AND observed<=?"
    args = (sport,lower,at.isoformat(),at.isoformat())
    with source_archive.view(path,"history",condition,args,start_from=lower) as db:
        result=db.execute("SELECT event,MAX(start),MAX(observed) FROM observations WHERE "+condition+
                          " GROUP BY event ORDER BY MAX(start) DESC,event LIMIT 5000",args).fetchall()
    return [(e,start,seen) for e,start,seen in result if e.startswith(sport_id) and e[len(sport_id):].isdigit()]


def _football(eid, client):
    mid=eid.split(":")[-1]
    a=json.loads(client.get("https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event="+mid))
    b=json.loads(client.get("https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/"
                            f"events/{mid}/competitions/{mid}/plays?limit=500"))
    if str(a["header"]["id"])!=mid:raise ValueError("unexpected football game")
    return a,b


def _faceoffs(day,client):
    """NHL's per-game report caps pages at 100 even with a larger limit.
    Require the complete day in a stable order before using any faceoff values.
    """
    from urllib.parse import urlencode
    sort=[dict(property=k,direction="ASC") for k in ("gameId","playerId")]
    result=defaultdict(list)
    last=(0,0)
    total=None
    for offset in range(0,600,100):
        params=urlencode(dict(isAggregate="false",isGame="true",start=offset,limit=100,
                              sort=json.dumps(sort),cayenneExp=f'gameDate="{day}"'))
        doc=json.loads(client.get("https://api.nhle.com/stats/rest/en/skater/faceoffwins?"+params))
        if total is None:
            total=doc.get("total")
        data=doc.get("data")
        if (type(total) is not int or not 0<=total<=600 or doc.get("total")!=total
                or not isinstance(data,list) or len(data)!=min(100,total-offset)):
            raise ValueError("incomplete faceoff report")
        for r in data:
            key=(r["gameId"],r["playerId"])
            if not all(type(k) is int for k in key) or key<=last or r["gameDate"]!=day:
                raise ValueError("invalid faceoff report")
            last=key
            result["nhl:nhl:"+str(r["gameId"])].append(r)
        if offset+len(data)==total:
            return result
    raise ValueError("faceoff report overflow")


def _keep_period(path, eid, facts, at, *, boxes, unreported=None, no_faceoff_report=False, score_check=None):
    """Skip only exact, weaker rereads during a period-report outage.

    Never copy earlier counts into a new observation. A corrected game,
    changed box binding, or changed full-game fact must still supersede it.
    """
    prior = {r["player_id"]: r for r in settle.event_rows(path, "nhl", eid, at)
             if r["scope"] == splits.SCOPE and nhl_first_period.packet(r)}
    skaters = _skaters(boxes) if unreported is not None else {}
    absent_fields = {nhl_first_period.FIELD, *nhl_first_period.SCORE_FIELDS}
    if no_faceoff_report:
        # A second missing report does not revise the earlier faceoff count.
        # A present report, including an explicit zero, is still compared.
        absent_fields.add("full_game:faceoffs_won")
    updates = []
    for fact in facts:
        row = prior.get(fact["player_id"])
        if unreported is not None and row:
            pid = fact["player_id"]
            if not nhl_first_period.unchanged(skaters.get(pid), row, unreported.get(pid)):
                row = None
        if (row and "first_period" not in fact["context"] and row["context"]["base"] == fact["context"]["base"]
                and {k:v for k,v in row["stats"].items() if k not in absent_fields} == fact["stats"]):
            if score_check is not None and unreported is not None and nhl_first_period.score_packet(row):
                # A moved goal or assist may leave the full box and period shots
                # unchanged. Withdraw only contradicted scoring, without turning
                # a partial report into a new appearance or clearing the retry.
                key = (fact["team"], pid.rsplit(":", 1)[1])
                if tuple(score_check.get(key, (0, 0))) != tuple(
                        row["stats"][k] for k in nhl_first_period.SCORE_FIELDS[:2]):
                    # unchanged() verified this exact shift proof and the NEW
                    # play-by-play count. Keep the original proof's timestamp.
                    ctx = dict(fact["context"], first_period=row["context"]["first_period"],
                               first_period_ice_at=row["observed_at"])
                    stats = dict(fact["stats"])
                    stats[nhl_first_period.FIELD] = unreported[pid][-1]
                    updates.append(dict(fact, context=ctx, stats=stats))
            continue
        updates.append(fact)
    return updates


def _skaters(boxes):
    return {b["player_id"]: b for b in boxes
            if b["scope"] == "full_game" and b["source"] == "nhl"
            and (b.get("context") or {}).get("role") == "skater"
            and b["context"].get("completed") is True and not b["context"].get("did_not_play")
            and type(b["stats"].get("minutes")) in (int, float) and b["stats"]["minutes"] > 0}


def _score_upgrade(eid, old):
    """Only reopen an audited success. Failed or incomplete reads keep their own next check."""
    return (nhl_first_period.active(eid) and old.get("checked_faces") is True
            and old.get("period_checked") is True and old.get("period_audit") == 1
            and type(old.get("period_missing")) is int and old["period_missing"] == 0
            and type(old.get("verified")) is int and old["verified"] > 0
            and not old.get("reason") and "score_checked" not in old)


def _period_backlog(events, state):
    """Carry open reports across quiet runs. A missing log never means zero shots."""
    remaining = unverifiable = incomplete = players = 0
    old_packets = unconfirmed = 0
    for eid, _, rev in events:
        if not nhl_first_period.active(eid):
            continue
        row = state.get(eid) or {}
        if row.get("revision") == rev:
            old_packets += int(_score_upgrade(eid, row))
            unconfirmed += int(row.get("score_checked") == 1 and row.get("score_complete") is not True)
        if row.get("revision") != rev or row.get("period_audit") != 1:
            remaining += 1
        elif row.get("period_missing") is None:
            unverifiable += 1
        elif row["period_missing"]:
            incomplete += 1
            players += row["period_missing"]
    return dict(period_scoring_pending=old_packets, period_scoring_incomplete=unconfirmed,
                period_audit_pending=remaining, period_unverified_games=unverifiable,
                period_incomplete_games=incomplete, period_missing_skaters=players)


def _audit_saved_periods(path, cursor, events, state, at):
    """Migrate game-level successes in small local batches. Do not refetch
    a complete source day just to establish what was already on disk.
    Never alter a player's fact or observation time while measuring it.
    """
    started = time.monotonic()
    changed = 0
    for eid, start, rev in events:
        if changed >= 24 or time.monotonic() - started >= 1:
            break
        old = state.get(eid) or {}
        if (not nhl_first_period.active(eid) or old.get("revision") != rev
                or not old.get("period_checked") or old.get("period_audit") == 1
                or old.get("next", 0) <= at.timestamp()):
            continue
        if old.get("reason") or not old.get("verified"):
            # Keep a failed source's retry window even when no stats were saved.
            old.update(period_audit=1, period_missing=None)
            changed += 1
            continue
        skaters = _skaters(settle.event_rows(path, "nhl", eid, at.isoformat()))
        proved = set()
        for r in settle.event_rows(cursor.parent / "history.db", "nhl", eid, at.isoformat()):
            b = skaters.get(r["player_id"])
            if (b and r["scope"] == splits.SCOPE and r["context"].get("completed") is True
                    and not r["context"].get("did_not_play") and r["context"].get("base") == splits.binding(b)
                    and all(r[k] == b[k] for k in ("source", "team", "opponent"))
                    and instant(r["start"]) == instant(b["start"]) and nhl_first_period.status(b, r) is not None):
                proved.add(r["player_id"])
        missing = len(skaters) - len(proved) if skaters else None
        old.update(period_audit=1, period_missing=missing)
        if missing or missing is None:
            retry = 6 * 3600 if (at - instant(start)).total_seconds() < 172800 else 86400
            try:
                checked = instant(old.get("checked")).timestamp()
            except (ValueError, TypeError, AttributeError, OverflowError):
                checked = at.timestamp()
            old["next"] = min(old["next"], checked + retry)
        changed += 1
    if changed:
        save(cursor, state)


def batch(sport, day, root, *, max_details=4, client=None, clock=None):
    if sport not in splits.KEYS or not 1<=max_details<=6:
        raise ValueError("invalid split collector")
    clock = clock or (lambda:datetime.now(timezone.utc))
    at=clock()
    path=Path(root)/sport/"history.db"
    folder=path.parent/"splits"
    cursor=folder/"progress.json"
    if not path.exists():
        return dict(sport=sport,cycle_complete=True,stored=0,new_rows=0,status_detail="no_official_history")
    events=_inventory(path,sport,at)
    state=json.loads(cursor.read_text()) if cursor.exists() else {}
    if not isinstance(state,dict):raise ValueError("invalid split cursor")
    valid={e for e,_,_ in events}
    state={e:t for e,t in state.items() if e in valid}
    pending=defaultdict(list)
    eastern=ZoneInfo("America/New_York") if sport=="nhl" else None
    # New finals and corrected boxes retain priority over parser catch-up.
    # Reopen old failures first, then previously partial game logs, once.
    if sport=="cfb":
        def priority(e):
            old=state.get(e[0],{})
            if old.get("revision")!=e[2]:
                return 0
            if old.get("quarter_proof")==2 and old.get("scorer_proof")==1:
                return 3
            return 1 if not old.get("verified") else 2
        events.sort(key=priority)
    # A first-period backfill cannot outrank a new or corrected full-game result.
    def current(e):
        old = state.get(e[0]) or {}
        return (old.get("revision") == e[2] and old.get("checked_faces")
                and old.get("next", 0) > at.timestamp())
    if sport == "nhl":
        _audit_saved_periods(path, cursor, events, state, at)
        events.sort(key=lambda e: bool(current(e)))
    scoring = []
    for eid,start,rev in events:
        old=state.get(eid) or {}
        checked_stat=old.get("checked_faces") if sport=="nhl" else (old.get("quarter_proof")==2 and old.get("scorer_proof")==1)
        if sport == "nhl" and nhl_first_period.active(eid) and not old.get("period_checked"):
            checked_stat = False
        if old.get("revision")==rev and old.get("next",0)>at.timestamp() and checked_stat:
            if sport == "nhl" and _score_upgrade(eid, old):
                scoring.append((eid, start, rev))
            continue
        key=instant(start).astimezone(eastern).date().isoformat() if eastern else eid
        pending[key].append((eid,start,rev))
    # The newest corrected boxes and all due retries go first. An extra
    # legacy game must not take a report slot from another day's due game.
    waiting_scores = (len({instant(item[1]).astimezone(eastern).date() for item in scoring})
                      if pending else 0)
    if not pending:
        for item in scoring:
            pending[instant(item[1]).astimezone(eastern).date().isoformat()].append(item)
    client=client or Client(max_details*(2 if sport=="cfb" else 7))
    total=0
    attempted=0
    expected = verified = 0
    reasons=Counter()
    verified_reads = []
    for key,batch in list(pending.items())[:max_details]:
        if (clock()-at).total_seconds()>75:break
        if sport == "nhl" and getattr(client, "remaining", 7) < 7:
            break  # reserve a complete index and its original faceoff budget
        absent=False
        scores={}
        gamecenter, periods, unreported = {}, {}, {}
        try:
            if sport=="cfb":
                a,b=_football(key,client)
            else:
                reads = _SplitReads(client, key, batch)
                data=json.loads(reads.get("https://api-web.nhle.com/v1/score/"+key))
                if data["currentDate"]!=key or not isinstance(data["games"],list):
                    raise ValueError("bad hockey score index")
                for game in data["games"]:
                    k="nhl:nhl:"+str(game["id"])
                    if k in scores or game["gameDate"]!=key:raise ValueError("ambiguous hockey index")
                    scores[k]=game
                try:
                    faces=_faceoffs(key,reads)
                except HTTPError as exc:
                    if getattr(exc.response,"status_code",None)!=400:
                        raise
                    # Two index calls and at most four game calls per page.
                    # Leave other games unvisited so the next pass resumes them.
                    from .nhl_draws import fallback
                    del reads.returned[1:]  # incomplete faceoff pagination is never a receipt
                    if len(batch)>2:
                        pending[key+"-deferred"]=batch[2:]
                        batch=batch[:2]
                    faces=fallback(batch,scores,reads,gamecenter=gamecenter)
                # No new calls on a member request. The background collector
                # stays within its existing absolute request and wall budgets.
                for event in batch:
                    eid = event[0]
                    if eid not in scores or not nhl_first_period.active(eid):
                        continue
                    cost = 2 if eid in gamecenter else 4
                    if (getattr(client, "remaining", 0) < cost or (clock() - at).total_seconds() > 65):
                        break
                    unreported[eid] = {}
                    periods[eid] = nhl_first_period.collect(scores[eid], reads, gamecenter.get(eid), unreported[eid])
        except HTTPError as exc:
            if getattr(exc.response,"status_code",None) not in (404,410):
                raise  # shared source holds include 403, 429 and Retry-After
            absent=True
        checked=clock()
        at_iso=checked.isoformat()
        proved_games = 0
        for eid,start,rev in batch:
            reason=None
            boxes = []
            if sport == "nhl" and not absent and eid in scores and nhl_first_period.active(eid) and eid not in periods:
                # Keep any existing verified period until its own box changes.
                # Resume this game on the next pass without resetting its cursor.
                pending[key+"-period"] = True
                if current((eid, start, rev)) or ((state.get(eid) or {}).get("period_checked")
                                                  and (state.get(eid) or {}).get("revision") == rev):
                    continue
            try:
                boxes=settle.event_rows(path,sport,eid,at_iso)
                if absent or (sport=="nhl" and eid not in scores):
                    reason="unlisted"
                    facts=[]
                elif sport=="cfb":
                    facts=splits.football(a,b,boxes,at_iso)
                else:
                    facts=splits.hockey(scores[eid],boxes,at_iso,faces.get(eid,()),first_period=periods.get(eid))
                    if facts and not any("full_game:faceoffs_won" in x["stats"] for x in facts):
                        reason="faceoffs_pending"
                        reasons[reason]+=1
            except (KeyError,ValueError,TypeError,IndexError,AttributeError):
                reason="unverified_feed"
                facts=[]
            if facts:
                destination = folder / "history.db"
                updates = facts
                if (sport == "nhl" and eid in periods and (not periods[eid] or unreported[eid])
                        and (state.get(eid) or {}).get("revision") == rev and destination.exists()):
                    updates = _keep_period(destination, eid, facts, at_iso, boxes=boxes,
                                           unreported=unreported[eid] or None,
                                           score_check=nhl_first_period.scoring(scores[eid], periods[eid]),
                                           no_faceoff_report=reason == "faceoffs_pending" and not faces.get(eid))
                if updates:
                    total += store.append(destination, updates, max_mb=history_capacity.split_limit(destination, sport))
            else:
                reason=reason or "unreconciled"
                reasons[reason]+=1
            # Prioritize new finals. Recheck fresh results for late changes and
            # retry incomplete old results without monopolizing the queue.
            age=(checked-instant(start)).total_seconds()
            delay=(3*3600 if age<172800 else 86400) if reason else (
                12*3600 if age<259200 else 30*86400)
            prior = state.get(eid) or {}
            state[eid]={"revision":rev,"next":checked.timestamp()+delay,"verified":len(facts),
                        "reason":reason,"checked":at_iso,"checked_faces":sport=="nhl","checked_longest":sport=="cfb"}
            if sport=="cfb":
                state[eid]["quarter_proof"]=2
                state[eid]["scorer_proof"]=1
            elif absent or eid not in scores:
                # The index cannot supply a report for an unlisted game.
                # Observe the retry delay above, even on a migrated cursor.
                state[eid].update(period_checked=True, period_audit=1, period_missing=None)
            elif eid in periods:
                state[eid]["period_checked"] = True
                # Mark a real read once, including missing scoring. Do not turn
                # a missing goal log into zero or repeat the migration on failure.
                state[eid]["score_checked"] = 1
                # An official no-ice period is accounted for. No report is not
                # a zero, and one verified player cannot clear the entire game.
                state[eid]["period_audit"] = 1
                skaters = set(_skaters(boxes))
                proved = skaters.intersection(f["player_id"] for f in facts if nhl_first_period.packet(f))
                expected += len(skaters)
                verified += len(proved)
                missing = state[eid]["period_missing"] = len(skaters) - len(proved)
                scored = {f["player_id"] for f in facts if nhl_first_period.score_packet(f)
                          or (nhl_first_period.packet(f) and f["context"]["first_period"][0] == 0)}
                state[eid]["score_complete"] = bool(skaters) and skaters <= scored
                if not reason and not missing and state[eid]["score_complete"]:
                    proved_games += 1
                if not skaters:
                    state[eid]["period_missing"] = None
                if not proved or missing:
                    reasons["period_partial" if proved else "period_pending"] += 1
                    retry = 6 * 3600 if age < 172800 else 86400
                    if proved and age >= 259200:
                        # Two earlier looks for a partial archive game, then
                        # fall back to the normal cadence until a correction.
                        waits = (1, 7, 30)
                        tries = prior.get("partial_retries", 0) if prior.get("revision") == rev else 0
                        tries = tries if type(tries) is int and 0 <= tries <= 2 else 0
                        retry = waits[tries] * 86400
                        state[eid]["partial_retries"] = min(2, tries + 1)
                    state[eid]["next"] = checked.timestamp() + min(delay, retry)
        save(cursor,state)
        # Only the newly checked, completely reconciled page after its cursor
        # commit. Deferred games, retained packets and old totals cannot attest.
        if sport == "nhl" and proved_games == len(pending[key]) and proved_games:
            verified_reads.extend(reads.returned)
        attempted+=1
    return dict(sport=sport,cycle_complete=not waiting_scores and attempted>=len(pending),new_rows=total,pages=attempted,
                **({"verified_split_reads": verified_reads} if verified_reads else {}),
                **(dict(period_expected=expected, period_verified=verified, **_period_backlog(events, state)) if sport == "nhl" else {}),
                queued_pages=len(pending)-attempted+waiting_scores,source_games=len(events),verified_games=sum(
                    1 for r in state.values() if r["verified"]),deferred=dict(reasons),
                deferred_total=sum(1 for r in state.values() if not r["verified"]))

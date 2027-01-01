"""Polymarket live scores and displayed asks for the member desk.

Use the existing Gamma sports feed for event identity/status, never a
pregame price. Read both outcomes from public /books by token and condition,
not response order. No trading API, user tokens, grade or board dependency.
https://docs.polymarket.com/api-reference/events/list-events
https://docs.polymarket.com/api-reference/market-data/get-order-books-request-body
"""
from __future__ import annotations

import collections
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import re
import sys
import time

import background_turn
import feedgate
from workspace_desk_budget import Busy, Exchange

_EVENTS = "https://gamma-api.polymarket.com/events"
_BOOKS = "https://clob.polymarket.com/books"
# League tags and Games tag verified with Gamma /sports and /events. The
# ncaa-basketball tag includes other series, so require the men's series too.
TAGS = {"nba":745, "nfl":450, "cbb":102114, "cfb":100351, "nhl":899,
        "wnba":100254, "mlb":100381, "soccer":100350, "tennis":864,
        "cs2":100780, "lol":100639, "dota":102366, "valorant":101672, "cod":100230}
SUPPORTED = tuple(TAGS)
LEAGUE_SERIES = {"lol":"10311"}
STATUS_MS, PRICE_MS = 90_000, 25_000
DISCOVERY_S = 32
MAX_MARKETS = 88
MAX_PAGES = 24
_LISTING_PAGES = 12
_COMPACT_PAGES = 16
_COMPACT_BYTES = 128 * 1024
_GAMES = collections.OrderedDict()
_LIMITS = {}
_SENDS = collections.deque(maxlen=210)
_BUDGET = Exchange(40)  # Gamma plus CLOB, one shared rolling minute
_LISTING_ACCEPT = ContextVar("desk_gamma_accept", default=None)
_LISTING_AFTER = ContextVar("desk_gamma_after", default=0)
_TURN = ContextVar("desk_gamma_group", default=None)
_BATCH_BYTES = 6*1024*1024
_AGENT = {"User-Agent":"prop-grader/1.0", "Accept":"application/json"}
_KINDS = {"moneyline":"winner","spreads":"spread","totals":"total","draw":"winner"}
_PLAYER = frozenset("points rebounds assists threes steals blocks turnovers passing_yards passing_touchdowns passing_attempts "
                    "passing_completions rushing_yards rushing_attempts receiving_yards receptions shots_on_goal strikeouts "
                    "player_points player_rebounds player_assists player_passing_yards player_rushing_yards".split())
_BAD_STATE = re.compile(r"\b(?:final|ft|postponed|suspended|abandoned|cancelled|canceled|ended|completed|delayed|scheduled|pregame|closed)\b",re.I)
_NUMERIC = re.compile(r"[0-9]{1,78}\Z")
_CONDITION = re.compile(r"0x[0-9a-fA-F]{64}\Z")


@dataclass(frozen=True)
class _Known:
    discovered: float
    refreshed: float
    size: int
    ids: tuple
    games: tuple
    digest: bytes
    status: tuple
    after: int | None = None


class _Turn:
    """A bounded snapshot of the demand plan handed to one exchange worker."""
    def __init__(self, sport, known, renew):
        self.sport = sport
        self.known = known
        self.renew = renew
        self.changes = {}
        self.siblings = {}
        self.size = 0
        self.withdraw = None
        self.empty = False


def _groups(known):
    """Pack whole first pages. Never group an ambiguous identity. Use the
    prior payload sizes as an estimate; the actual 6 MiB gate remains final.
    """
    ids = collections.Counter(x for row in known.values() for x in row.ids)
    games = collections.Counter(x for row in known.values() for x in row.games)
    pages = [(s, r) for s, r in known.items() if all(ids[i]==1 for i in r.ids)
             and all(games[g]==1 for g in r.games) and r.size<=_BATCH_BYTES]
    if len(pages)<3:
        return {}
    count=max(math.ceil(sum(len(r.ids) for s,r in pages)/12),
              math.ceil(sum(r.size for s,r in pages)/_BATCH_BYTES))
    bins = [[] for _ in range(count)]
    for sport, r in sorted(pages, key=lambda p:(-len(p[1].ids),-p[1].size,p[0])):
        options=[b for b in bins if sum(len(known[s].ids) for s in b)+len(r.ids)<=12
                 and sum(known[s].size for s in b)+r.size<=_BATCH_BYTES]
        if not options:
            bins.append([sport])
        else:
            min(options, key=len).append(sport)
    return {s:tuple(b) for b in bins if len(b)>=3 for s in b}


class Schedule:
    """Demand-only discovery shared by active listings, favoring first pages.

    One immutable status receipt may serve several independent CLOB reads.
    There is never an extension to its 90s deadline. At higher concurrency
    compact identity receipts let us verify several known games in one call.
    Never cache prices here. Called under the source lock only.
    """
    def __init__(self):
        self.seen = collections.OrderedDict()
        self.blocked = 0
        self.known = {}
        self.groups = {}
        self._members = None
        self._rotation = 0
        self.empty = set()

    def record(self, changes, empty=None):
        if not changes:
            return
        for sport, snapshot in changes.items():
            self.empty.discard(sport)
            if sport==empty:
                self.empty.add(sport)
            if snapshot is None:
                self.known.pop(sport,None)
            else:
                self.known[sport]=snapshot
        self._members=None

    def plan(self,key,now,listing):
        sport,offset,page=key
        if offset or page:
            return None
        batch=self.groups.get(sport,())
        ceiling=self._rotation
        # A regular tag/series discovery always takes priority over renewing
        # existing IDs. Do not let another sport reset that deadline.
        if sport in batch and self.known[sport].discovered+ceiling>now:
            batch=[s for s in batch if self.known[s].discovered+ceiling>now]
            if len(batch)>=2:
                return _Turn(sport,{s:self.known[s] for s in batch},listing<=now)
        return _Turn(sport,{},False)

    def due(self, key, now, old):
        target = key[:2]
        # Viewers with a long wait check in within 30s. Let departed tabs
        # relinquish capacity. Pages of CLOB tokens use one listing.
        while self.seen and now - next(iter(self.seen.values()))[0] > 46:
            self.seen.popitem(last=False)
        current = _GAMES.get(target)
        previous = self.seen.pop(target, (0, None))[1]
        stamp = current[0] if current else (old or {}).get("revision", previous)
        self.seen[target] = (now, stamp)
        while len(self.seen) > 48:
            self.seen.popitem(last=False)
        # Split evenly while all listings fit one score window. Otherwise
        # assign three shares per first page and one per continuation.
        # Express demand in first-page equivalents for empty-league borrowing.
        demand = collections.Counter(k[0] for k in self.seen)
        count = len(self.seen)
        pressure = 3600_000 * count > STATUS_MS * _SENDS.maxlen
        weight = 3 if pressure else 1
        first = sum(offset == 0 for _, offset in self.seen)
        units = first + (count - first) / weight
        period = 3600 * units / _SENDS.maxlen
        listing = max(self.blocked, _BUDGET.next_attempt(now, hourly=_SENDS, burst=42))
        members = frozenset(s for s,o in self.seen if not o and demand[s]==1)
        if self._members!=members:
            self.empty.intersection_update(members)
            self.known={s:r for s,r in self.known.items() if (s,0) in self.seen}
            self.groups=_groups({s:r for s,r in self.known.items() if s in members}) if len(members)>=6 else {}
            self._members=members
        # A genuine empty discovery can give half its share to games in
        # progress. Never do this on an error, a stale status, a partial
        # page or a held request. Every quiet league keeps its own slot.
        off=len(self.empty) if pressure else 0
        if off and off<units:
            # Only borrow enough for a nominal 75 s status, adjusted by
            # the smallest proved batch. Leave slack for network delays.
            active=units-off
            size=min((len(self.groups.get(s,())) for s in demand if s not in self.empty),default=0)
            goal=75*max(1,size/2)
            share=min(.5,max(0,active*(period/goal-1)/off))
            period*=1/(1-share) if key[0] in self.empty else active/(active+share*off)
        # A paginated league must not join a first-page ID batch. Give
        # independent first pages the first claim on excess batch capacity.
        # Quiet leagues retain their discovery quota. Never assume
        # more than one renewal per complete batch per score window, or
        # stretch a donor's normal discovery beyond ten minutes to lend.
        grouped = len(self.groups)
        independent = first - off - grouped
        if (grouped and independent > 0 and first < count
                and key[0] not in self.empty):
            batches = len(set(self.groups.values()))
            goal = min(300, STATUS_MS / 2000 * grouped / batches)
            share = min(.5, max(0, 1 - period / goal),
                        max(0, independent * (period / 75 - 1) / grouped))
            # If every active page fits, use remaining slack for later
            # pages without changing any independent first-page interval.
            # Keep a 15s margin on grouped status checks. Only a verified
            # empty listing can open this extra allocation. Count active
            # pages conservatively. Wire and memory limits still apply.
            extra = 0
            children = count - first
            if off and count - off <= _LISTING_PAGES:
                safe = min(300, 75 * min(map(len, self.groups.values())) / 2)
                spare = grouped * (min(.5, 1 - period / safe) - share)
                extra = max(0, min(spare, children * (period / 150 - 1 / weight)))
            if target[1]:
                period *= children / (children + extra * weight)
            elif key[0] in self.groups:
                period /= 1 - share - extra / grouped
            else:
                period *= independent / (independent + share * grouped)
        spacing=max(DISCOVERY_S,period * (weight if target[1] else 1))
        self._rotation=2*period
        group=self.groups.get(key[0]) if key[1:]==(0,0) else None
        if group:
            info=self.known[key[0]]
            # Half the sport's share for real discovery, the rest for
            # verifying the *same* events. Never touch the source deadlines.
            normal=max(info.discovered+self._rotation,info.refreshed+DISCOVERY_S)
            renew=info.refreshed+max(50,self._rotation/len(group))
            listing=max(listing,min(normal,renew))
        elif stamp is not None:
            listing = max(listing, stamp + spacing)
        if old and old.get("failed"):
            listing = max(listing, old["retry"])
        usable = bool(current and current[0] <= now and
                      any(game["until"] > now*1000 for game, _ in current[1][0]))
        return listing, usable


@contextmanager
def listing_window(earliest,turn=None,*,accept=None):
    """Bind one reader turn, including injected transports, to its decision."""
    token = _LISTING_AFTER.set(earliest)
    listener = _LISTING_ACCEPT.set(accept)
    packet = _TURN.set(turn)
    try:
        yield
    finally:
        _TURN.reset(packet)
        _LISTING_ACCEPT.reset(listener)
        _LISTING_AFTER.reset(token)


def _text(v, limit=148):
    if not isinstance(v,str) or len(v)>limit or not v.strip() or any(ord(c)<32 for c in v):
        return ""
    return v.strip()


def _stamp(value):
    if not isinstance(value, str) or len(value)>48:
        return 0
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return int(dt.timestamp()*1000) if dt.tzinfo is not None else 0
    except (ValueError, OverflowError, OSError):
        return 0


def _num(value, ceiling):
    if type(value) not in (float, int, str) or isinstance(value,str) and len(value)>32:
        return None
    try:
        n=float(value)
        return n if math.isfinite(n) and 0<n<ceiling else None
    except (TypeError,ValueError,OverflowError):
        return None


def _two(x):
    if isinstance(x,str) and len(x)<600:
        try:
            x=json.loads(x)
        except (ValueError,RecursionError):
            return ()
    if not isinstance(x,list) or len(x)!=2 or not all(_text(v) for v in x):
        return ()
    a,b=(_text(v) for v in x)
    return (a,b) if a.casefold()!=b.casefold() else ()


def _ready(item):
    return (isinstance(item,dict) and item.get("active") is True and item.get("closed") is False
            and item.get("archived") is False and not item.get("suspended")
            and not item.get("resolved") and not item.get("paused")
            and item.get("resolutionStatus","active")=="active"
            and not _BAD_STATE.search(str(item.get("status",""))))


def _game(event, sport, now):
    if not _ready(event) or event.get("live") is not True or event.get("ended") is not False:
        return None
    tags=event.get("tags")
    if not isinstance(tags,list):
        return None
    actual={str(t.get("id")) for t in tags if isinstance(t,dict)}
    if not {"100639",str(TAGS[sport])}.issubset(actual):
        return None
    if sport=="cbb" and event.get("seriesSlug")!="ncaa-cbb":
        return None
    if sport in LEAGUE_SERIES:
        series=event.get("series")
        if not isinstance(series,list) or not any(isinstance(x,dict) and str(x.get("id"))==LEAGUE_SERIES[sport] for x in series):
            return None
    eid=_text(event.get("id"),36)
    start, stamp = _stamp(event.get("startTime")), _stamp(event.get("updatedAt"))
    title,score=_text(event.get("title")),_text(event.get("score"),92)
    period,clock=_text(event.get("period"),36),_text(event.get("elapsed"),30)
    if (not eid.isdecimal() or not title or not score or not re.search(r"\d",score)
            or not (0<start<=now and start<=stamp and now-start<12*3600_000)
            or not (-3000<=now-stamp<STATUS_MS)
            or _BAD_STATE.search(" ".join((period,score,clock)))):
        return None
    stamp=min(now,stamp)
    return dict(id=eid,source="polymarket",title=title,start=start,score=score,period=period,
                clock=clock,stamp=stamp,until=stamp+STATUS_MS,markets=[])


def _candidate(m,start,now):
    if (not _ready(m) or m.get("acceptingOrders") is not True or m.get("enableOrderBook") is not True
            or m.get("ended") or m.get("closedTime") or m.get("winner") or _stamp(m.get("gameStartTime"))!=start):
        return None
    tokens=_two(m.get("clobTokenIds"))
    labels=_two(m.get("outcomes"))
    key,condition=_text(m.get("id"),36), _text(m.get("conditionId"),66)
    name,kind=_text(m.get("question"),168),_text(m.get("sportsMarketType"),64)
    if (not key.isdecimal() or not name or not kind or not labels or not tokens or not _CONDITION.fullmatch(condition)
            or not all(_NUMERIC.fullmatch(t) for t in tokens)):
        return None
    expires=min((_stamp(m[k]) for k in ("expiration","expiresAt") if m.get(k) is not None),
                default=start+12*3600_000)
    if (expires<=now or "race_to_" in kind or "_to_score_first" in kind or "first_scorer" in kind
            or kind in ("first_basket","first_goal","first_touchdown","first_blood")):
        return None
    category=_KINDS.get(kind,"player" if kind in _PLAYER else "other")
    # Gamma price fields only order the queue. They can never reach a quote.
    bid,ask=_num(m.get("bestBid"),1),_num(m.get("bestAsk"),1)
    width=ask-bid if ask and bid and ask>bid else 1
    liquidity=_num(m.get("liquidityClob"),1e13) or 0
    sort=(width, -liquidity, key)
    return dict(id=key,kind=category,title=name,condition=condition.lower(),tokens=tokens,labels=labels,sort=sort,
                expires=expires,scope=kind if kind=="moneyline" else None)


def _finished_market(kind, period):
    # Only full game markets pass while the period cannot be identified.
    # Never keep first-half or period markets past their period.
    scope = re.match(r"^(first_half|second_half|q[1-4]|[1-3](?:st|nd|rd)_period)_",kind)
    if not scope:
        return False
    current=period.strip().lower()
    halves={"h1":1,"h2":2,"q1":1,"q2":1,"q3":2,"q4":2}
    allowed={"first_half":halves.get(current)==1,"second_half":halves.get(current)==2}
    for i in range(1,5):
        allowed["q"+str(i)]=current=="q"+str(i)
    for i,name in enumerate(("1st_period","2nd_period","3rd_period"),1):
        allowed[name]=current=="p"+str(i)
    return not allowed.get(scope.group(1),False)


def select(events,sport,now):
    """Keep a small round-robin queue by game and by type, so a 90-line
    total ladder cannot evict a later game's winner or its player markets."""
    games=[]
    by_fixture={}
    if not isinstance(events,list) or len(events)>12 or sport not in TAGS:
        raise ValueError("Unexpected game list")
    codes=collections.Counter(str(row.get("id")) for row in events if isinstance(row,dict))
    all_tokens=collections.Counter()
    all_markets=collections.Counter()
    # A single game may carry secondary "Exact Margin" events. One game,
    # one score. A final receipt always overrides an overlapping live one.
    ended={str(row["gameId"]) for row in events if isinstance(row,dict) and row.get("gameId")
           and (row.get("ended") is True or _BAD_STATE.search(str(row.get("period",""))))}
    ordered=sorted((x for x in events if isinstance(x,dict)),key=lambda row:
                   (" - " in str(row.get("title")), -_stamp(row.get("updatedAt"))))
    for row in ordered:
        game=_game(row,sport,now)
        if not game or codes[game["id"]]!=1:
            continue
        fixture=str(row.get("gameId") or "")
        if fixture in ended:
            continue
        existing=by_fixture.get(fixture) if fixture else None
        if existing:
            previous,queues=existing
            if (game["start"]!=previous["start"] or game["score"]!=previous["score"] or
                    game["period"]!=previous["period"] or
                    not (game["title"]==previous["title"] or game["title"].startswith(previous["title"]+" - "))):
                continue
            previous["until"]=min(game["until"],previous["until"])
        else:
            queues={k:[] for k in ("winner","spread","total","player","other")}
            games.append((game,queues))
            if fixture:
                by_fixture[fixture]=(game,queues)
        if isinstance(row.get("markets"),list):
            for raw in row["markets"][:800]:
                market=_candidate(raw, game["start"],now)
                if not market or _finished_market(raw["sportsMarketType"],game["period"]):
                    continue
                slug,parent=_text(raw.get("slug"),290),_text(row.get("slug"),290)
                if (slug or parent) and (not parent or not (slug==parent or slug.startswith(parent+"-"))):
                    continue
                if not (slug or (raw.get("gameId") and fixture)):
                    continue
                if not raw.get("gameId") or str(raw["gameId"])==fixture:
                    all_tokens.update(market["tokens"])
                    all_markets[market["id"]]+=1
                    queues[market["kind"]].append(market)
    for _,queues in games:
        for q in queues.values():
            q.sort(key=lambda m:m["sort"],reverse=True)
    bucket=[(g,[]) for g,_ in games]
    slots=MAX_MARKETS*MAX_PAGES
    while slots:
        previous=slots
        for kind in ("winner","spread","total","player","other"):
            for i,(_,queues) in enumerate(games):
                q=queues[kind]
                while q and slots:
                    market=q.pop()
                    if all_markets[market["id"]]!=1 or any(all_tokens[t]!=1 for t in market["tokens"]):
                        continue
                    market["page"]=MAX_PAGES-(slots-1)//MAX_MARKETS-1
                    bucket[i][1].append(market)
                    slots-=1
                    break
        if slots==previous:
            break
    return bucket


def _level(rows,lowest):
    if not isinstance(rows,list) or not rows or len(rows)>2500:
        return None
    top=amount=None
    for level in rows:
        if not isinstance(level,dict):
            return None
        p,n=_num(level.get("price"),1),_num(level.get("size"),1e10)
        if p is None or n is None:
            return None
        if top is None or (p<top if lowest else p>top):
            top,amount=p,n
        elif top==p:
            return None
    return top,amount


def _book_time(raw,market,game,index,now):
    if not isinstance(raw,dict) or str(raw.get("market","")).lower()!=market["condition"]:
        return None
    token=market["tokens"][index]
    if raw.get("asset_id")!=token:
        return None
    seen=str(raw.get("timestamp",""))
    if not re.fullmatch(r"[0-9]{13}",seen) or not -3000<=now-int(seen)<PRICE_MS or int(seen)<game["start"]:
        return None
    return int(seen)


def _withdrawal(raw,market,game,index,now):
    # Absence, malformed levels and duplicate tokens are not a clock.
    seen=_book_time(raw,market,game,index,now)
    if seen is not None and (raw.get("closed") is True or raw.get("suspended") is True
                             or raw.get("asks")==[] or raw.get("bids")==[]):
        return seen
    return None


def _quote(raw,market,game,index,now):
    seen=_book_time(raw,market,game,index,now)
    if seen is None or raw.get("closed") or raw.get("suspended"):
        return None
    bid,ask=_level(raw.get("bids"),False),_level(raw.get("asks"),True)
    if not bid or not ask or bid[0]>=ask[0]:
        return None
    return seen,dict(label=market["labels"][index],ask=ask[0],bid=bid[0],size=ask[1])


def attach(games,books,now):
    """IDs, condition, clock and both sides must all match in this response."""
    if not isinstance(books,list) or len(books)>MAX_MARKETS*2:
        raise ValueError("Unexpected order book batch")
    found={}
    for row in books:
        token=row.get("asset_id") if isinstance(row,dict) else None
        if isinstance(token,str):
            found[token]=row if token not in found else None
    output=[]
    for game,candidates in games:
        if game["until"]<=now or game["stamp"]>now or game["start"]>now:
            continue
        markets=[]
        for market in candidates:
            if market["expires"]<=now:
                continue
            pair=[_quote(found.get(t),market,game,i,now) for i,t in enumerate(market["tokens"])]
            observer=_LISTING_ACCEPT.get()
            if not all(pair):
                if observer:
                    # Match the same complete, synchronized receipt required
                    # for a price. A partial or malformed peer clears the
                    # display but cannot poison the next valid order book.
                    stamps=[q[0] if q else _withdrawal(found.get(t),market,game,i,now)
                            for i,(t,q) in enumerate(zip(market["tokens"],pair))]
                    if all(stamps) and abs(stamps[0]-stamps[1])<=2500:
                        observer.current_book(game,market,stamps[0] if not pair[0] else None,
                                              stamps[1] if not pair[1] else None,now,withdrawn=True)
                continue
            (at,a),(bt,b)=pair
            if (abs(at-bt)>2500 or a["bid"]+b["bid"]>1+1e-8 or a["ask"]+b["ask"]<1-1e-8):
                continue
            if observer and not observer.current_book(game,market,at,bt,now):
                continue
            price=min(now,at,bt)
            markets.append(dict(id=market["id"],kind=market["kind"],title=market["title"],seen=price,
                                until=min(price+PRICE_MS,game["until"],market["expires"]),sides=[a,b],
                                **({"scope":"moneyline"} if market.get("scope")=="moneyline" else {})))
        output.append({**game,"markets":markets})
    return output

class _Large(Exception):
    pass


def _send(url, send, now, **kwargs):
    """Place the dispatch counter inside the existing Gamma host gate.
    A rejected host reservation never costs a wire send. Recheck the
    exchange hold after any host wait and before either endpoint.
    """
    if url not in (_EVENTS, _BOOKS):
        raise ValueError("Unexpected endpoint")
    listing = url == _EVENTS
    hourly = _SENDS if listing else None
    if send is None:
        import requests
        raw = requests.get if listing else requests.post
    else:
        raw = send

    def dispatch(endpoint, **options):
        _BUDGET.reserve(now(), hourly=hourly)
        return raw(endpoint, **options)

    if send is None and listing:
        _BUDGET.reserve(now(), hourly=hourly, check_only=True)
        try:
            return feedgate.wrap_get(dispatch, "web", max_wait=0.5)(url, **kwargs)
        except feedgate.Held as exc:
            if exc.reason == "hold" and math.isfinite(exc.until):
                _BUDGET.hold(exc.until)
            raise
    return dispatch(url, **kwargs)


def moneyline_books(post, *, now=time.time, **options):
    """The legacy CS2 reader shares this process's CLOB holds and capacity."""
    response = _send(_BOOKS, post, now, allow_redirects=False, **options)
    _BUDGET.observe(response, now())
    return response


def _receive(url, send, now, transform, limit, **kwargs):
    """Bound the *decoded* payload before JSON, and yield to member board
    work during pressure. No board allocation slot is held awaiting network."""
    deadline=time.monotonic()+7
    with _send(url, send, now, headers=_AGENT, stream=True, allow_redirects=False, timeout=(2.8,3.4), **kwargs) as response:
        if response.status_code!=200:
            _BUDGET.observe(response, now())
            response.raise_for_status()
            raise ValueError("Unexpected redirect")
        dt=parsedate_to_datetime(response.headers.get("Date",""))
        age=int(response.headers.get("Age",0))
        max_age=35 if url==_EVENTS else 10
        if (dt is None or dt.tzinfo is None or age<0 or age>max_age or not -5<=now()-dt.timestamp()<=max_age+2):
            raise ValueError("Old response")
        body=bytearray()
        for piece in response.iter_content(64*1024):
            if len(body)+len(piece)>limit:
                raise _Large()
            if time.monotonic()>deadline:
                raise TimeoutError("Slow response")
            body.extend(piece)
    with background_turn.allocation(70,optional=True,kind="other") as ok:
        if not ok:
            raise RuntimeError("Yield to member work")
        if url==_EVENTS and _TURN.get() is not None:
            _TURN.get().size=len(body)
        return transform(json.loads(body),int(now()*1000))


def _snapshot(events,groups,sport,t,size,prior=None,*,after=None):
    """Price-free proof for complete fixtures. Page order may change with
    liquidity. Every identity, including the parent of each token, must not.
    """
    if not events or not groups or len(events)>12 or not 0<size<=_BATCH_BYTES:
        return None

    def team_proof(teams,labels):
        # Titles alone can include both team labels on the same side.
        # A standalone listing stays visible without joining a peer group.
        if not isinstance(teams,list) or len(teams)!=2 or not all(isinstance(x,dict) for x in teams):
            return None
        # Older receipts carry IDs and names only. Never infer a role or
        # match an alias without explicit league and home/away proof.
        ordered=any(any(k in x for k in ("league","ordering","alias")) for x in teams)
        if ordered:
            if (any(x.get("league")!=sport for x in teams)
                    or sorted(_text(x.get("ordering")) for x in teams)!=["away","home"]):
                return None
            teams=sorted(teams,key=lambda x:x["ordering"])
        pair=[]
        for i,x in enumerate(teams):
            name=_text(x.get("name"))
            alias=_text(x.get("alias"))
            provider=str(x["providerId"]) if "providerId" in x else ""
            identity=str(x.get("id",""))
            if (not re.fullmatch(r"[1-9][0-9]{0,22}",identity) or not name
                    or ("providerId" in x and not re.fullmatch(r"[1-9][0-9]{0,22}",provider))
                    or ("alias" in x and not alias)):
                return None
            choices={name.casefold(),alias.casefold()}
            if [j for j,v in enumerate(labels) if v.casefold() in choices]!=[i]:
                return None
            pair.append((identity,name,alias,provider,x.get("ordering"),x.get("league")))
        if (pair[0][0]==pair[1][0] or pair[0][1].casefold()==pair[1][1].casefold()
                or bool(pair[0][3])!=bool(pair[1][3]) or pair[0][3] and pair[0][3]==pair[1][3]):
            return None
        return tuple(pair)

    raw={r["id"]:r for r in events if isinstance(r,dict) and isinstance(r.get("id"),str)}
    if len(raw)!=len(events):
        return None
    ids,fixtures,stamps=[],[],[]
    used=set()
    digest=hashlib.sha256()
    for game,markets in sorted(groups,key=lambda pair:pair[0]["id"]):
        primary=raw.get(game["id"])
        if not primary or not markets:
            return None
        fixture=str(primary.get("gameId",""))
        if not re.fullmatch(r"[1-9][0-9]{0,22}",fixture) or fixture in fixtures:
            return None
        fixtures.append(fixture)
        members=[r for r in events if str(r.get("gameId"))==fixture]
        # The only verified shared-fixture exception is the NBA Exact Margin
        # companion. No loose title matches, alternate parent or orphan.
        if len(members)>1 and (sport!="nba" or len(members)!=2):
            return None
        winners=[m for m in markets if m["scope"]=="moneyline"]
        if len(winners)!=1:
            return None
        labels=winners[0]["labels"]
        title=game["title"].casefold()
        if not all(re.search(r"(?<!\w)"+re.escape(v.casefold())+r"(?!\w)",title) for v in labels):
            return None
        base=_text(primary.get("slug"),256)
        teams=team_proof(primary.get("teams"),labels)
        if not base or teams is None or len(members)>1 and (not teams or teams[0][4]!="away"):
            return None
        selected={m["id"]:m for m in markets}
        for r in sorted(members,key=lambda row:row is not primary):
            eid=r["id"]
            child=r is not primary
            slug=base+("-exact-margin" if child else "")
            expected=game["title"]+(" - Exact Margin" if child else "")
            status=_game(r,sport,int(t*1000))
            if (not re.fullmatch(r"[1-9][0-9]{0,17}",eid) or not status
                    or any(status[k]!=game[k] for k in ("start","score","period","clock"))
                    or status["title"]!=expected or r.get("slug")!=slug
                    or team_proof(r.get("teams"),labels)!=teams):
                return None
            tags={str(v.get("id")) for v in r["tags"] if isinstance(v,dict)}
            other=tags.intersection(str(tag) for tag in TAGS.values())-{"100639",str(TAGS[sport])}
            series=r.get("series") or []
            if (other or not isinstance(series,list) or len(series)>16
                    or not all(isinstance(v,dict) for v in series)):
                return None
            leagues=sorted((str(v.get("id","")),_text(v.get("slug"))) for v in series)
            if any(x in LEAGUE_SERIES.values() and x!=LEAGUE_SERIES.get(sport) for x,_ in leagues):
                return None
            league=(_text(r.get("seriesSlug")),leagues)
            if not child:
                parent_league=league
            elif league!=parent_league:
                return None
            terms=[]
            contracts=r.get("markets")
            if not isinstance(contracts,list) or not 0<len(contracts)<=800:
                return None
            for m in contracts:
                if not isinstance(m,dict):
                    return None
                mid=_text(m.get("id"),36)
                kind=_text(m.get("sportsMarketType"),64)
                question=_text(m.get("question"),168)
                condition=_text(m.get("conditionId"),66).lower()
                tokens=_two(m.get("clobTokenIds"))
                sides=_two(m.get("outcomes"))
                key=_text(m.get("slug"),290)
                match=str(m.get("gameId",""))
                if (not mid.isdecimal() or not kind or not question or not sides or not tokens
                        or not _CONDITION.fullmatch(condition) or not all(_NUMERIC.fullmatch(v) for v in tokens)
                        or match and match!=fixture or not (key==slug or key.startswith(slug+"-"))
                        or _stamp(m.get("gameStartTime"))!=game["start"]
                        or child and kind!="exact_margin"):
                    return None
                identity=(("id",mid),("condition",condition),("token",tokens[0]),("token",tokens[1]))
                if used.intersection(identity):
                    return None
                used.update(identity)
                active=selected.get(mid)
                terms.append((mid,kind,question,condition,tokens,sides,key,match,active["expires"] if active else None))
            if not any(q[0] in selected for q in terms) or (not child and
                    not any(q[0]==winners[0]["id"] for q in terms)):
                return None
            proof=(eid,fixture,game["start"],expected,slug,teams,league,sorted(terms))
            digest.update(json.dumps(proof,separators=(",",":")).encode())
            ids.append(eid)
            stamps.append((_stamp(r["updatedAt"]),status["score"],status["period"],status["clock"]))
    if len(ids)!=len(events):
        return None
    signature=digest.digest()
    if prior and (signature!=prior.digest or any(a[0]<b[0] or a[0]==b[0] and a!=b
            for a,b in zip(stamps,prior.status))):
        return None
    return _Known(prior.discovered if prior else t,t,prior.size if prior else size,
                  tuple(ids),tuple(fixtures),signature,tuple(stamps),prior.after if prior else after)


def _listing_bytes(value):
    """Conservative charge for the bounded tree of normalized listings.

    Count every reference to shared data. An unknown shape gets no extra
    slots. This measures retained objects, not the size of a response.
    """
    charge = sys.getsizeof(value)
    if type(value) in (dict, collections.OrderedDict):
        return charge + sum(_listing_bytes(k) + _listing_bytes(v) for k, v in value.items())
    if type(value) in (tuple, list, set, frozenset):
        return charge + sum(_listing_bytes(v) for v in value)
    if type(value) in (str, int, float, bool, type(None)):
        return charge
    return _COMPACT_BYTES + 1


def _within_listing_limit(key):
    """Only use the small overflow for competing sports with active pagination."""
    if len(_GAMES) <= _LISTING_PAGES:
        return True
    if len(_GAMES) > _COMPACT_PAGES:
        return False
    # Prefer an empty prior listing over allocating more space. Keep
    # scheduling independent of retention, including every retry clock.
    if any(k != key and not v[1][0] for k, v in _GAMES.items()):
        return False
    if not any(k[1] and v[1][0] for k, v in _GAMES.items()):
        return False
    if sum(len(q) for _, (groups, _), _ in _GAMES.values() for _, q in groups) > MAX_MARKETS:
        return False
    try:
        return _listing_bytes(_GAMES) <= _COMPACT_BYTES
    except (TypeError, RecursionError, OverflowError):
        return False


def _store(key,t,data,identities=None):
    _GAMES[key]=(t,data,identities)
    _GAMES.move_to_end(key)
    while (not _within_listing_limit(key) or (len(_GAMES)>1 and
            sum(len(q) for _,(groups,_),_ in _GAMES.values() for _,q in groups)>3500)):
        victim=next((k for k,(_,v,_) in _GAMES.items() if k!=key and not v[0]),None)
        if victim is None:
            _GAMES.popitem(last=False)
        else:
            _GAMES.pop(victim)


def _window(t):
    # Use the same bounded observation window on league and ID queries.
    return datetime.fromtimestamp(t-t%30,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _renew(turn,t,now,get):
    """One /events?id=...&id=... call for complete known fixtures.
    Omit live/closed filters to see explicit terminal receipts. A missing
    event withdraws its entire sport's old page, never reconstruct a hole.
    """
    ids=[eid for v in turn.known.values() for eid in v.ids]
    if len(ids)>12 or len(ids)!=len(set(ids)):
        raise ValueError("Ambiguous event batch")
    def verify(events,seen):
        if not isinstance(events,list) or len(events)>len(ids):
            raise ValueError("Unexpected event count")
        found={}
        used=set()
        fixtures={}
        owners={eid:sport for sport,catalog in turn.known.items() for eid in catalog.ids}
        for event in events:
            eid=event.get("id") if isinstance(event,dict) else None
            if eid not in ids or eid in found:
                raise ValueError("Unexpected event identity")
            found[eid]=event
            # A primary and its proved companion can share a fixture only
            # inside the same league. _snapshot validates the exact pair.
            fixture=str(event.get("gameId"))
            if fixtures.setdefault(fixture,owners[eid])!=owners[eid]:
                raise ValueError("Ambiguous event league")
            # One token or condition cannot price two games even if one of
            # the received markets is terminal or otherwise unusable.
            raw=event.get("markets")
            if not isinstance(raw,list) or len(raw)>800:
                raise ValueError("Incomplete event receipt")
            for m in raw:
                if not isinstance(m,dict):
                    raise ValueError("Invalid event market")
                identity=[("token",x) for x in _two(m.get("clobTokenIds"))]
                for k in ("id","conditionId"):
                    if m.get(k):
                        identity.append((k,str(m[k]).lower()))
                if used.intersection(identity):
                    raise ValueError("Conflicting event contracts")
                used.update(identity)
        result={}
        for sport,prior in turn.known.items():
            rows=[found[x] for x in prior.ids if x in found]
            games=_current(rows,sport,seen)
            saved=_snapshot(rows,games,sport,t,turn.size,prior) if len(rows)==len(prior.ids) else None
            turn.changes[sport]=saved
            result[sport]=(games,saved.after) if saved else ([],None)
        observer=_LISTING_ACCEPT.get()
        if observer and len(found)<len(ids):
            # This exact-ID request fits in one page. Missing IDs invalidate
            # only the requested fixtures, never other pages in the league.
            for sport,prior in turn.known.items():
                rows=[found[x] for x in prior.ids if x in found]
                if len(rows)<len(prior.ids):
                    scope={("id",x) for x in prior.ids} | {("gameId",x) for x in prior.games}
                    observer.retire(sport,_listing_ids(rows),seen,scope)
        return result
    try:
        data=_receive(_EVENTS,get,now,verify,_BATCH_BYTES,
                      params={"id":[int(x) for x in ids],"limit":len(ids),"offset":0,
                              "start_date_max":_window(t)})
    except (Busy,feedgate.Held):
        raise
    except Exception:
        # A rejected or malformed response is never a license to keep any
        # affected price. Revert to paced league discovery next time.
        turn.changes=dict.fromkeys(turn.known)
        turn.withdraw(turn.known)
        for sport in turn.known:
            _store((sport,0),t,([],None))
        raise
    turn.withdraw(turn.known)
    # Keep cache limits unchanged. Rotate the within-batch eviction order
    # rather than repeatedly evicting the first two leagues at 14 active.
    peers=sorted(s for s in data if s!=turn.sport)
    start=int(t//60)%max(len(peers),1)
    for sport in peers[start:]+peers[:start]+[turn.sport]:
        # A filtered ID renewal cannot prove there are no more offsets.
        known=turn.known[sport]
        identities=frozenset([('id',i) for i in known.ids]+[('gameId',i) for i in known.games])
        _supersede(sport,0,identities,False)
        _store((sport,0),t,data[sport],identities)
    return data[turn.sport]


class ReceiptOrder:
    """One reader owns this compact record, independent of page eviction.
    A second Gamma request may return an older observation from another
    cache. It cannot reverse a score, move a contract or reopen a market.
    No prices are retained and replay never extends a score deadline.
    """
    def __init__(self,accept):
        self.accept=accept
        self.status=collections.OrderedDict()
        self.owners=collections.OrderedDict()
        self.books=collections.OrderedDict()

    def current_book(self,game,market,at,bt,now,*,withdrawn=False):
        """Keep only the earliest acceptable millisecond for each exact token."""
        key=_fingerprint((game["source"],game["id"],game["start"],market["id"],
                          market["condition"],market["tokens"],market["labels"]))
        while self.books and next(iter(self.books.values()))[0]<=now:
            self.books.popitem(last=False)
        prior=self.books.get(key)
        if withdrawn:
            # A definite empty or closed book beats the same clock. Do
            # not move the companion's clock without its own proof.
            at=max(prior[1] if prior else 0,at+1 if at is not None else 0)
            bt=max(prior[2] if prior else 0,bt+1 if bt is not None else 0)
        elif prior and (at<prior[1] or bt<prior[2]):
            return False
        if not prior or (at,bt)!=prior[1:]:
            # An exchange can be up to 3 s ahead. Keep the ordering proof
            # through its replay window. Display deadlines stay clamped.
            self.books[key]=(max(now,at,bt)+PRICE_MS,at,bt)
            self.books.move_to_end(key)
            # Even a full minute of 40 wire turns, each a full book page.
            if len(self.books)>40*MAX_MARKETS:
                self.books.popitem(last=False)
        return not withdrawn

    def retire(self,sport,present,seen,scope=None):
        """A complete negative listing needs no new cache or synthetic ID.
        Keep its cutoff in the existing bounded status history. A repeat
        absence never extends the lifetime of an already retired identity.
        """
        if present is None:
            return  # Unidentified rows cannot prove absence.
        for key in tuple(self.status):
            league,field,value=key
            identity=("gameId" if field=="game" else field,value)
            if (league!=sport or identity in present or
                    scope is not None and identity not in scope):
                continue
            expiry,stamp,proof=self.status[key]
            if proof is not None:
                expiry=seen+STATUS_MS
                self.status.move_to_end(key)
            self.status[key]=(expiry,max(stamp,seen),None)

    def check(self,events,sport,seen,groups):
        for table in (self.status,self.owners):
            while table and next(iter(table.values()))[0]<=seen:
                table.popitem(last=False)
        current={g["id"]:(g,ms) for g,ms in groups}
        rejected=set()
        for row in events:
            if not isinstance(row,dict):
                continue
            eid=_text(row.get("id"),36)
            fixture=str(row.get("gameId") or "")
            if len(fixture)>40:
                rejected.add(eid)
                continue
            game,markets=current.get(eid,(None,()))
            # The same fixture can have an Exact Margin companion. Judge
            # the combined offers on the primary row, not the child's time.
            keys=[(sport,"id",eid)] if eid else []
            if fixture.isdecimal() and len(fixture)<=40 and (game or row.get("ended") is True):
                keys.append((sport,"game",fixture))
            stamp=_stamp(row.get("updatedAt"))
            if not seen-STATUS_MS<stamp<=seen+3000:
                if not stamp and not game and (row.get("ended") is True or row.get("closed") is True):
                    stamp=seen
                else:
                    continue
            proof=None
            if game:
                terms=sorted((m["id"],m["condition"],m["tokens"],m["labels"],m["title"],m["expires"]) for m in markets)
                proof=_fingerprint((eid,fixture,game["start"],game["title"],game["score"],game["period"],terms))
            for key in keys:
                prior=self.status.get(key)
                if prior and prior[1]>stamp:
                    rejected.add(eid)
                    continue
                if prior and prior[1]==stamp:
                    if prior[2]!=proof:
                        rejected.add(eid)
                        # Keep tied conflicting receipts closed in both
                        # directions. Only a genuinely newer one can reopen.
                        self.status[key]=(prior[0],stamp,None)
                    continue
                self.status[key]=(seen+STATUS_MS,stamp,proof)
                self.status.move_to_end(key)
            if not game or eid in rejected:
                continue
            for market in markets:
                # Start-time corrections need new event + market proof above,
                # but cannot move this contract to a different fixture.
                owner=_fingerprint((eid,fixture,market["id"],market["condition"],
                                    market["tokens"],market["labels"],market["title"]))
                ids=tuple(_fingerprint((sport,kind,val)) for kind,val in
                     (("id",market["id"]),("condition",market["condition"]),
                      ("token",market["tokens"][0]),("token",market["tokens"][1])))
                if any(self.owners[k][1]!=owner for k in ids if k in self.owners):
                    rejected.add(eid)
                    break
                for k in ids:
                    self.owners[k]=(seen+STATUS_MS,owner)
                    self.owners.move_to_end(k)
                    if len(self.owners)>14000:
                        self.owners.popitem(last=False)
        while len(self.status)>2048:
            self.status.popitem(last=False)
        return [(g,m) for g,m in groups if g["id"] not in rejected]


def _fingerprint(values):
    # Only bounded, already parsed offer terms. Exclude liquidity and order.
    return hashlib.blake2s(repr(values).encode("utf-8","surrogatepass"),digest_size=16).digest()


def _current(events,sport,seen):
    groups=select(events,sport,seen)
    observer=_LISTING_ACCEPT.get()
    return observer.check(events,sport,seen,groups) if observer else groups


def _listing_ids(events):
    """Include terminal, companion and unpriced events omitted by select()."""
    ids=set()
    for event in events:
        if not isinstance(event,dict):
            return None
        for field in ("id","gameId"):
            raw=event.get(field)
            if type(raw) not in (int,str) or not re.fullmatch(r"[1-9][0-9]{0,39}",str(raw)):
                return None  # A different page cannot be proved independent.
            ids.add((field,str(raw)))
    return frozenset(ids)


def _supersede(sport,offset,identities,terminal):
    """Only the single Gamma reader writes. Keep disjoint pages with a
    continuation, never a previous score from an overlapping fixture."""
    keep=set()
    for (league,peer),(_,_,older) in tuple(_GAMES.items()):
        if league!=sport or peer==offset:
            continue
        if (terminal and peer>offset or identities is None or older is None
                or not older.isdisjoint(identities)):
            del _GAMES[(league,peer)]
        else:
            keep.add(peer)
    observer=_LISTING_ACCEPT.get()
    if observer:
        observer.accept(sport,keep)


def _discover(sport, offset, now, get):
    # This provider is shared with pregame work. Only one live caller across
    # all leagues enters here; enforce a sub-budget as well as the host gate.
    t=now()
    cache=_GAMES.get((sport,offset))
    if cache and t>=cache[0] and (t-cache[0]<DISCOVERY_S or t<_LISTING_AFTER.get()):
        return cache[1]
    if t < _LISTING_AFTER.get():
        raise Busy("Listing slot pending")
    turn=_TURN.get()
    if turn and turn.renew:
        return _renew(turn,t,now,get)
    # The sport list is cacheable for five minutes, which outlives a score.
    # Use the official listing upper bound for this observation window.
    # No newly listed market joins a partially completed batch. A separate
    # live flag, score update, game start and order-book receipt are required.
    as_of=_window(t)
    params={"closed":"false","live":"true","start_date_max":as_of,"order":"startTime","ascending":"false",
            "offset":offset, "limit":_LIMITS.get(sport, 6 if sport in ("nba","nfl","nhl","mlb") else 10)}
    if sport in LEAGUE_SERIES:
        params["series_id"]=LEAGUE_SERIES[sport]
    else:
        params["tag_id"]=TAGS[sport]

    def compact(events, seen):
        games=_current(events,sport,seen)
        after=offset+len(events)
        more=after if len(events)==params["limit"] and after<=160 else None
        if turn and offset==0:
            turn.empty=not events
            # Carry the existing navigation cursor only when the exact
            # full first page is reproved. An independent listing still
            # supplies every later page and replaces the catalog on change.
            turn.changes[sport]=_snapshot(events,games,sport,t,turn.size,after=more)
        identities=_listing_ids(events)
        terminal=len(events)<params["limit"]
        observer=_LISTING_ACCEPT.get()
        if observer and not offset and terminal:
            # Only a complete first page establishes absence league-wide.
            observer.retire(sport,identities,seen)
        return (games,more),identities,terminal

    try:
        discovery,identities,terminal=_receive(_EVENTS,get,now,compact,_BATCH_BYTES,params=params)
    except _Large:
        _LIMITS[sport]=max(1,params["limit"]//2)
        raise
    _supersede(sport,offset,identities,terminal)
    _store((sport,offset),t,discovery,identities)
    return discovery


def _pack(turn,games,t):
    """A single normal /books page. Include whole peer leagues only.
    Reject overlapping contracts even if two leagues initially discovered
    them separately. Never combine different revisions of one event.
    """
    packed=[]
    owners={}
    used=set()
    count=0
    for sport,prior in sorted(turn.known.items(),key=lambda pair:pair[0]!=turn.sport):
        known=turn.changes.get(sport,prior)
        cache=_GAMES.get((sport,0))
        if not known or not cache or cache[0]!=known.refreshed:
            if sport==turn.sport and games:
                return games,{}
            continue
        rows=games if sport==turn.sport else cache[1][0]
        if any(game["until"]<=t for game,_ in rows):
            if sport==turn.sport:
                return games,{}
            continue
        size=sum(len(markets) for _,markets in rows)
        if count+size>MAX_MARKETS:
            continue
        identities=[(label,value) for _,markets in rows for m in markets
                    for label,value in (("condition",m["condition"]),("market",m["id"]),
                                        ("token",m["tokens"][0]),("token",m["tokens"][1]))]
        # An ordinary refresh may become due between planning and the
        # first read. Prove disjoint events and fixtures again before the
        # response is partitioned by event ID, including companion IDs.
        identities.extend(("event",eid) for eid in known.ids)
        identities.extend(("fixture",gid) for gid in known.games)
        if used.intersection(identities) or len(set(identities))!=len(identities):
            turn.changes=dict.fromkeys(turn.known)
            turn.withdraw(turn.known)
            for peer in turn.known:
                _GAMES.pop((peer,0),None)
            raise ValueError("Overlapping live books")
        used.update(identities)
        count+=size
        packed.extend(rows)
        if sport!=turn.sport:
            owners[sport]=known
    return packed,owners


def fetch(sport, *, offset=0, page=0, now=time.time, get=None, post=None):
    """Called by the desk's one shared Polymarket reader, never per visitor.
    A new or failed check replaces the previous prices, even with none."""
    if (sport not in TAGS or type(offset) is not int or not 0<=offset<=160
            or type(page) is not int or not 0<=page<MAX_PAGES):
        raise ValueError("Invalid live league")
    prior = _GAMES.get((sport,offset),(None,))[0]
    games,after=_discover(sport,offset,now,get)
    pages=1+max((m["page"] for _,markets in games for m in markets),default=0)
    games=[(g,[m for m in markets if m["page"]==page]) for g,markets in games]
    turn=_TURN.get()
    companions={}
    if turn and turn.known and pages==1 and not page and not offset:
        games,companions=_pack(turn,games,int(now()*1000))
    batch=[{"token_id":token} for g,markets in games if g["until"]>now()*1000
           for m in markets if m["expires"]>now()*1000 for token in m["tokens"]]
    delayed=False
    if batch:
        try:
            # Public read of the book, no wallet, order placement or credential.
            rows=_receive(_BOOKS,post,now,lambda books,t:attach(games,books,t),3*1024*1024,json=batch)
        except Exception as exc:
            # No wire attempt is not a withdrawal. Only preserve the earlier
            # receipt when the same discovery revision is still current.
            if (isinstance(exc, Busy) and _BUDGET.until<=now()
                    and prior == _GAMES[(sport,offset)][0]):
                raise
            rows=attach(games,[],int(now()*1000))
            delayed=True
    else:
        rows=attach(games,[],int(now()*1000))
    for other,info in companions.items():
        turn.siblings[(other,0,0)]=dict(games=[row for row in rows if row["id"] in info.ids],
                after=info.after,pages=1,delayed=delayed,revision=info.refreshed)
        rows=[row for row in rows if row["id"] not in info.ids]
    return dict(games=rows,after=after,pages=pages,delayed=delayed,revision=_GAMES[(sport,offset)][0])

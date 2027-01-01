"""Polymarket live scores and displayed asks for the member desk.

Use the existing Gamma sports feed for event identity/status, never a
pregame price. Read both outcomes from public /books by token and condition,
not response order. No trading API, user tokens, grade or board dependency.
https://docs.polymarket.com/api-reference/events/list-events
https://docs.polymarket.com/api-reference/market-data/get-order-books-request-body
"""
from __future__ import annotations

import collections
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import re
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
_GAMES = collections.OrderedDict()
_LIMITS = {}
_SENDS = collections.deque(maxlen=210)
_BUDGET = Exchange(40)  # Gamma plus CLOB, one shared rolling minute
_LISTING_ACCEPT = ContextVar("desk_gamma_accept", default=None)
_LISTING_AFTER = ContextVar("desk_gamma_after", default=0)
_AGENT = {"User-Agent":"prop-grader/1.0", "Accept":"application/json"}
_KINDS = {"moneyline":"winner","spreads":"spread","totals":"total","draw":"winner"}
_PLAYER = frozenset("points rebounds assists threes steals blocks turnovers passing_yards passing_touchdowns passing_attempts "
                    "passing_completions rushing_yards rushing_attempts receiving_yards receptions shots_on_goal strikeouts "
                    "player_points player_rebounds player_assists player_passing_yards player_rushing_yards".split())
_BAD_STATE = re.compile(r"\b(?:final|ft|postponed|suspended|abandoned|cancelled|canceled|ended|completed|delayed|scheduled|pregame|closed)\b",re.I)
_NUMERIC = re.compile(r"[0-9]{1,78}\Z")
_CONDITION = re.compile(r"0x[0-9a-fA-F]{64}\Z")


class Schedule:
    """Demand-only discovery shared by active listings, favoring first pages.

    One immutable status receipt may serve several independent CLOB reads.
    There is never an extension to its 90s deadline. Beyond five concurrent
    sports the budget cannot continuously cover every score, so rotate access
    and return no prices between verified windows. Stored values are times,
    never games/boards. Called under the source lock only.
    """
    def __init__(self):
        self.seen = collections.OrderedDict()
        self.blocked = 0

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
        # Split evenly while all active listings fit within one score window.
        # Under pressure give every first page three shares and each additional
        # listing one, so following a page never divides just its own league.
        spacing = 3600 * len(self.seen) / _SENDS.maxlen
        if spacing * 1000 > STATUS_MS:
            shares = len(self.seen) + 2 * sum(offset == 0 for _, offset in self.seen)
            weight = 3 if target[1] == 0 else 1
            spacing = 3600 * shares / (_SENDS.maxlen * weight)
        spacing = max(DISCOVERY_S, spacing)
        listing = max(self.blocked, _BUDGET.next_attempt(now, hourly=_SENDS, burst=42))
        if stamp is not None:
            listing = max(listing, stamp + spacing)
        if old and old.get("failed"):
            listing = max(listing, old["retry"])
        usable = bool(current and current[0] <= now and
                      any(game["until"] > now*1000 for game, _ in current[1][0]))
        return listing, usable


@contextmanager
def listing_window(earliest,*,accept=None):
    """Bind one reader turn, including injected transports, to its decision."""
    token = _LISTING_AFTER.set(earliest)
    listener = _LISTING_ACCEPT.set(accept)
    try:
        yield
    finally:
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


def _quote(raw,market,game,index,now):
    if not isinstance(raw,dict) or str(raw.get("market","")).lower()!=market["condition"]:
        return None
    token=market["tokens"][index]
    if raw.get("asset_id")!=token or raw.get("closed") or raw.get("suspended"):
        return None
    seen=str(raw.get("timestamp",""))
    if not re.fullmatch(r"[0-9]{13}",seen) or not -3000<=now-int(seen)<PRICE_MS or int(seen)<game["start"]:
        return None
    bid,ask=_level(raw.get("bids"),False),_level(raw.get("asks"),True)
    if not bid or not ask or bid[0]>=ask[0]:
        return None
    return min(now,int(seen)),dict(label=market["labels"][index],ask=ask[0],bid=bid[0],size=ask[1])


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
            if not all(pair):
                continue
            (at,a),(bt,b)=pair
            if (abs(at-bt)>2500 or a["bid"]+b["bid"]>1+1e-8 or a["ask"]+b["ask"]<1-1e-8):
                continue
            observer=_LISTING_ACCEPT.get()
            if observer and not observer.current_book(game,market,at,bt,now):
                continue
            price=min(at,bt)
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
        return transform(json.loads(body),int(now()*1000))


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

    def current_book(self,game,market,at,bt,now):
        """Only the two token clocks, never a price to fall back to."""
        key=_fingerprint((game["source"],game["id"],game["start"],market["id"],
                          market["condition"],market["tokens"],market["labels"]))
        while self.books and next(iter(self.books.values()))[0]<=now:
            self.books.popitem(last=False)
        prior=self.books.get(key)
        if prior and (at<prior[1] or bt<prior[2]):
            return False
        if not prior or (at,bt)!=prior[1:]:
            self.books[key]=(now+PRICE_MS,at,bt)
            self.books.move_to_end(key)
            # Even a full minute of 40 wire turns, each a full book page.
            if len(self.books)>40*MAX_MARKETS:
                self.books.popitem(last=False)
        return True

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
    # The sport list is cacheable for five minutes, which outlives a score.
    # Use the official listing upper bound for this observation window.
    # No newly listed market joins a partially completed batch. A separate
    # live flag, score update, game start and order-book receipt are required.
    as_of=datetime.fromtimestamp(t-t%30,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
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
        identities=_listing_ids(events)
        terminal=len(events)<params["limit"]
        observer=_LISTING_ACCEPT.get()
        if observer and not offset and terminal:
            # Only a complete first page establishes absence league-wide.
            observer.retire(sport,identities,seen)
        return (games,more),identities,terminal

    try:
        discovery,identities,terminal=_receive(_EVENTS,get,now,compact,6*1024*1024,params=params)
    except _Large:
        _LIMITS[sport]=max(1,params["limit"]//2)
        raise
    _supersede(sport,offset,identities,terminal)
    _GAMES[(sport,offset)]=(t,discovery,identities)
    _GAMES.move_to_end((sport,offset))
    while (len(_GAMES)>12 or (len(_GAMES)>1 and
            sum(len(q) for _,(groups,_),_ in _GAMES.values() for _,q in groups)>3500)):
        _GAMES.popitem(last=False)
    return discovery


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
    return dict(games=rows,after=after,pages=pages,delayed=delayed,revision=_GAMES[(sport,offset)][0])

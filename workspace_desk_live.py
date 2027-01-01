"""Demand-only in-play reads shared across verified desk members.

At most one network reader per exchange. Requests never wait for it and
never start more work for a different league while its lane is occupied.
Only immutable public quote fields are cached, never member identifiers.
"""
from __future__ import annotations

from collections import OrderedDict
import os
import re
import threading
import time

import membudget
import workspace_desk_kalshi as kalshi
import workspace_desk_poly as poly
from workspace_desk_budget import Busy, delay


def enabled():
    return os.environ.get("SCOUT_DESK_LIVE","1").strip().lower() not in ("0","false","off","no")


class _Source:
    def __init__(self,name,fetch,clock=time.time,spawn=threading.Thread):
        self.name=name
        self.provider=poly if name=="polymarket" else kalshi
        self.fetch=fetch
        self.clock=clock
        self.spawn=spawn
        self.lock=threading.Lock()
        self.recent=OrderedDict()
        self.active=None
        self.cool=0
        self.schedule=poly.Schedule() if name=="polymarket" else None
        self.receipts=poly.ReceiptOrder(self._accept_listing) if self.schedule else None

    def _withdraw(self,sports):
        with self.lock:
            for peer in tuple(self.recent):
                if peer[0] in sports and not peer[1]:
                    del self.recent[peer]

    def _row(self,batch,stamp):
        any_games=bool(batch["games"])
        interval=(10 if self.name=="kalshi" else 15) if any_games else 35
        if any_games:
            # Refresh before the last usable side expires. A single old
            # outlier cannot schedule a hot refresh loop for everybody.
            last=max((m["until"] for g in batch["games"] for m in g["markets"]),default=0)
            if last:
                interval=max(7,min(interval,last/1000-stamp-1))
        return {**batch,"at":stamp,"retry":stamp+interval,"failed":False}

    def _accept_listing(self,sport,keep):
        # A fixture can migrate in either direction when an event starts
        # or ends. Invalidate before the next order book is requested.
        with self.lock:
            for peer in tuple(self.recent):
                if peer[0]==sport and peer[1] not in keep:
                    del self.recent[peer]
            if 0 not in keep:
                self.schedule.record({sport:None})

    def _load(self,key,listing=0,turn=None):
        sport,offset,page=key
        pause=0
        try:
            # Budget the transient buffers without holding a board queue slot
            # while remote I/O is pending. Gamma acquires one for decoding.
            with membudget.optional_turn(84 if self.name=="polymarket" else 22) as allowed:
                if not allowed:
                    raise RuntimeError("Member priority")
                if self.name=="polymarket":
                    if turn:
                        turn.withdraw=self._withdraw
                    with poly.listing_window(listing,turn,accept=self.receipts):
                        batch=self.fetch(sport,offset=offset,page=page,now=self.clock)
                else:
                    games=self.fetch(sport,now=self.clock)
                    batch=dict(games=games,after=None,pages=1,delayed=any(g.get("delayed") for g in games))
            stamp=self.clock()
            row=self._row(batch,stamp)
        except Exception as exc:
            stamp=self.clock()
            if self.schedule and (isinstance(exc,Busy) or
                    isinstance(exc,poly.feedgate.Held) and exc.reason!="hold"):
                # No provider result. Retain prior checks only to their
                # original deadlines. The minute stop applies to both
                # endpoints; a Gamma-only hold must not stop fresh books.
                with self.lock:
                    self.cool=max(stamp+1,self.provider._BUDGET.next_attempt(stamp))
                    if isinstance(exc,poly.feedgate.Held):
                        self.schedule.blocked=exc.until
                    self.active=None
                return
            pause=delay(getattr(exc,"response",None),stamp)
            row=dict(games=[],after=None,pages=1,delayed=False,failed=True,at=stamp,retry=stamp+max(pause,8))
        with self.lock:
            self.cool=max(stamp+max(pause,1),self.provider._BUDGET.next_attempt(stamp))
            if self.name=="polymarket":
                if turn:
                    self.schedule.record(turn.changes, sport if turn.empty and not row['failed'] else None)
                    for peer,receipt in turn.siblings.items():
                        self.recent[peer]=self._row(receipt,stamp)
                        self.recent.move_to_end(peer)
                elif not offset and (sport in self.schedule.known or sport in self.schedule.empty):
                    # A secondary token page can obtain a new primary league
                    # receipt. Never rediscover the prior event set by ID.
                    if sport in self.schedule.empty or self.schedule.known[sport].refreshed!=row.get("revision"):
                        self.schedule.record({sport:None})
                if row["failed"]:
                    poly._GAMES.pop(key[:2],None)
                    if not offset:
                        self.schedule.record({sport:None})
                for peer, cached in tuple(self.recent.items()):
                    # A new listing, even empty, supersedes every earlier
                    # batch. Do not replay a price from a sibling cache.
                    if peer[:2]==key[:2] and (row["failed"] or not row["games"] or
                            "revision" not in row or row["revision"]!=cached.get("revision")
                            or row["pages"]!=cached["pages"]):
                        del self.recent[peer]
            self.recent[key]=row
            self.recent.move_to_end(key)
            while len(self.recent)>16:
                self.recent.popitem(last=False)
            self.active=None

    def read(self,key):
        now=self.clock()
        launch=False
        listing=0
        turn=None
        with self.lock:
            old=self.recent.get(key)
            if old and now<old["at"]:
                # A backwards system clock must not resurrect an offer.
                self.recent.pop(key)
                old=None
            due=not old or old["retry"]<=now
            if self.schedule:
                listing,reusable=self.schedule.due(key,now,old)
                if old and "revision" in old and listing<=now:
                    due=True  # Renew a score before the next price tick.
                # Admit a cold first turn through the normal memory gate
                # even in the brief interval between two Gamma sends.
                # listing_window still prevents any premature dispatch.
                if listing>now and not reusable and (self.recent or listing>now+2):
                    due=False
            self.cool=max(self.cool,self.provider._BUDGET.next_attempt(now))
            if due and self.active is None and self.cool<=now:
                self.active=key
                if self.schedule:
                    turn=self.schedule.plan(key,now,listing)
                launch=True
            loading=self.active==key
            retry=self.cool
        if launch:
            try:
                self.spawn(target=self._load,args=(key,listing,turn),name="desk-"+self.name,daemon=True).start()
            except Exception:
                with self.lock:
                    self.active=None
                    self.cool=self.clock()+5
                loading=False
                retry=now+5
        with self.lock:
            # A very fast completion can replace the old response between
            # launch and serialization. Read the settled generation.
            old=self.recent.get(key)
            checked=self.clock()
            due=not old or old["retry"]<=checked
            if self.schedule:
                listing,reusable=self.schedule.due(key,checked,old)
                if old and "revision" in old and listing<=checked:
                    due=True
            loading=self.active==key
            retry=self.cool
        if loading:
            state="checking"
            retry=now+1.35
        elif due:
            state="waiting"
            retry=max(retry,now+2.5)
            if self.schedule and not reusable:
                retry=max(retry,min(listing,now+30),self.schedule.blocked,
                          poly._BUDGET.next_attempt(checked,hourly=poly._SENDS))
        else:
            state="failed" if old["failed"] else "ready"
            retry=old["retry"]
            if self.schedule and "revision" in old:
                retry=min(retry,listing)
        ms=int(self.clock()*1000)
        # A refused book may still return a fresh score. Suppress quotes
        # exchange-wide, including every existing page and other leagues.
        stopped=self.provider._BUDGET.until
        held=stopped*1000>ms
        if held:
            retry=max(retry,stopped)
        games=[]
        # Never reissue refresh-time timestamps for a cached score or price.
        # Empty and failed refreshes are authoritative on the next delivery.
        if old and not old["failed"]:
            for game in old["games"]:
                if not (0<game["start"]<=ms and game["start"]<=game["stamp"]<=ms+4000 and ms<game["until"]):
                    continue
                markets=[] if held else [m for m in game["markets"] if game["start"]<=m["seen"]<=ms+4000 and ms<m["until"]<=game["until"]]
                games.append({**game,"markets":markets})
        # A peer refresh can withdraw this fixture while we copy its markets.
        # Compare the row itself, not its timestamp (two turns can tie). No
        # retry loop or extra send, and keep all filtering outside the lock.
        with self.lock:
            replaced=self.recent.get(key) is not old
            stopped=max(stopped,self.provider._BUDGET.until)
        delivered=int(self.clock()*1000)
        if replaced or delivered<ms:
            return {"source":self.name,"state":"waiting","checked":None,
                    "retry":max(delivered+1350,int(stopped*1000)),"delayed":True,
                    "games":[],"after":None,"pages":1}
        if stopped*1000>ms:
            retry=max(retry,stopped)
            if not held:
                held=True
                for game in games:
                    game["markets"]=[]
        if delivered>ms:
            games=[game for game in games if delivered<game["until"]]
            for game in games:
                game["markets"]=[m for m in game["markets"] if delivered<m["until"]]
        return {"source":self.name,"state":state,"checked":int(old["at"]*1000) if old else None,
                "retry":int(retry*1000),"delayed":held or bool(old and old.get("delayed")),
                "games":games,"after":old.get("after") if old else None,"pages":old.get("pages",1) if old else 1}


_POLY=_Source("polymarket",poly.fetch)
_KALSHI=_Source("kalshi",kalshi.fetch)


def read(sport,query):
    if not enabled() or sport not in poly.SUPPORTED:
        return 404,{"error":"Live prices are unavailable for this league."}
    start,band=query.get("offset","0"),query.get("batch","0")
    if (not isinstance(start,str) or not isinstance(band,str)
            or not re.fullmatch(r"0|[1-9][0-9]{0,2}",start) or int(start)>160
            or not re.fullmatch(r"0|[1-9][0-9]?",band) or int(band)>=poly.MAX_PAGES):
        return 400,{"error":"Invalid live page."}
    offset,page=int(start),int(band)
    rows=[_POLY.read((sport,offset,page))]
    if not offset and not page and sport in kalshi.SUPPORTED:
        rows.append(_KALSHI.read((sport,0,0)))
    return 200,dict(v=1,sport=sport,offset=offset,batch=page,now=int(time.time()*1000),sources=rows)

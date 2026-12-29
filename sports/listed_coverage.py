"""Audit one completed NBA/NFL source read against its exact published inventory.

The worker temporarily keeps only the incoming choice terms. The service sees
bounded counts. Nothing on this path creates, grades, repairs or reprices an offer.
"""
from collections import Counter
import json
import math
import os
from pathlib import Path
import time

from history_point import ladders
from . import jsonstream, listed, pp_wager


PP, UD = listed.APPS
MAX_CHOICES = 24000                 # per league, including optional prices
MAX_STATUS = 4096
GAP_TTL = 6 * 3600
GAP_OBSERVATIONS = frozenset({"live_fixture", "fixture_due", "quote_later", "quote_earlier",
                              "missing_link", "standard", "alternate", "unknown"})
FIELDS = ("received","inactive","no_side","disabled","invalid","duplicate","truncated",
          "expected","published","same","missing","unexpected","changed","incomplete","started_fixture","locked_fixture")
FAILURES = ("invalid","duplicate","truncated","missing","unexpected","changed","incomplete","source_gap")


def enabled():
    return listed.enabled() and os.getenv("SCOUT_MAJOR_INVENTORY_AUDIT","1") == "1"


def _recent(report, lg, at):
    """Never copy vendor data or arbitrary keys from a previous audit."""
    try:
        proof = report["last_gap"][lg]
        stamp, n, counts = proof["at"], proof["missing"], proof["observations"]
        if (type(stamp) in (int, float) and 0 < stamp <= report["at"] <= at and at - stamp <= GAP_TTL
                and type(n) is int and 0 < n <= MAX_CHOICES and isinstance(counts, dict)
                and all(k in GAP_OBSERVATIONS and type(v) is int and 0 < v <= n for k,v in counts.items())
                and sum(counts.values()) == n):
            return dict(at=stamp, missing=n, observations=counts)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass


def _previous(path, book):
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_STATUS + 1)
        if len(raw) <= MAX_STATUS:
            doc = json.loads(raw)
            if isinstance(doc, dict) and doc.get("book") == book:
                return doc
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def expected():
    """Mirror the scheduler's combined readers. A missing receipt is different from a disabled reader."""
    if not enabled():
        return []
    from . import pp_slate, ud_slate
    default = os.getenv("SCOUT_NEW_SPORTS_HISTORY", "0")
    return [app for app, active in (
        (PP, pp_slate.enabled() and os.getenv("SCOUT_NEW_SPORTS_PP_SCHED", "1") != "0"),
        (UD, ud_slate.enabled()),
    ) if active and os.getenv("SCOUT_NEW_SPORTS_"+app.upper(), default) == "1"]


def _name(value):
    if not isinstance(value,str) or not 0 < len(value) <= 160:
        raise ValueError("term")
    return value.strip()


class Read:
    def __init__(self, observer, at):
        self.obs = observer
        self.book, self.at = observer.app, at
        self.counts = {lg:Counter() for lg in listed.LEAGUES}
        self.pending = {lg:{} for lg in listed.LEAGUES}
        self.unlabelled = {}
        self.unlabelled_n = 0
        self.period_ids = {lg: {} for lg in listed.LEAGUES}
        self.live_games = {}
        self.early_locks = {}

    def accept(self, k, r):
        """Observe before any optional parser filtering, in the existing stream."""
        lg = None
        try:
            if self.book == PP and k == "data":
                a = r["attributes"]
                lg = {"NBA":"nba","NFL":"nfl"}.get(a.get("league_ppid"))
                if not lg and not a.get("league_ppid"):
                    lid = _name(str(r["relationships"]["league"]["data"]["id"]))
                    if self.unlabelled_n < 1024:
                        self.unlabelled.setdefault(lid,[]).append((_name(str(r["id"])), self._pp(r,a)))
                        self.unlabelled_n += 1
                    return
            elif self.book == PP and k == "included" and r.get("type") == "game":
                # Later NBA and NFL periods can still say pre_game
                # after play begins. Require independent proof of actual play.
                a = r["attributes"]
                meta = a.get("metadata") or {}
                gid, external = _name(str(r["id"])), a.get("external_game_id")
                if gid in self.live_games:
                    self.live_games[gid] = None
                elif (a.get("is_live") is True and a.get("status") == meta.get("status")
                        and a.get("status") in ("in-progress", "halftime")
                        and meta.get("league_name") in ("NBA", "NFL") and meta.get("game_id") == external
                        and isinstance(external, str) and len(external) <= 90
                        and external.startswith(meta["league_name"] + "_game_")
                        and a.get("end_time") is None
                        and 0 < (listed.timestamp(a.get("start_time")) or 0) <= self.at
                        and 0 < (listed.timestamp((meta.get("timing") or {}).get("started_at")) or 0) <= self.at
                        and len(self.live_games) < 256):
                    self.live_games[gid] = external
                return
            elif self.book == PP and k == "included" and r.get("type") == "league":
                tab = listed.PP_NAMES.fullmatch(r["attributes"].get("name") or "")
                if tab:
                    for rid,terms in self.unlabelled.pop(str(r["id"]),()):
                        self._keep(tab[1].lower(),rid,terms)
                return
            elif self.book == UD and k == "over_under_lines":
                link = r["over_under"]["appearance_stat"]
                if link.get("match_type") == "Game":
                    game = self.obs.games.get(str(link.get("match_id")))
                    lg = game[0] if game else None
            if lg not in self.pending:
                return
            rid = _name(str(r["id"]))
            terms = self._pp(r,a) if self.book == PP else self._ud(lg,r,link,game)
            # Only the quote being audited can prove its fixture link.
            # A suspended or repeated copy of the ID must not supply it.
            if (self.book == PP and not isinstance(terms, str) and rid not in self.pending[lg]
                    and (a.get("event_type") == "team_with_duration" or (
                        lg == "nfl" and a.get("event_type") == "combo"
                        and (terms[0] == "standard" or
                             (terms[0] == "goblin" and terms[7] is True and terms[8] is None))
                        and a.get("projection_type") == "Single Stat"
                        and a.get("stat_type") == a.get("stat_display_name") == "FG Made (Combo)"
                        and a.get("is_live") is False and a.get("in_game") is False
                        and a.get("is_promo") is False and a.get("end_time") is None
                        and isinstance(a.get("description"), str) and 0 < len(a["description"]) <= 40))
                    and isinstance(a.get("game_id"), str) and a["game_id"].startswith(lg.upper() + "_game_")
                    and 9 < len(a["game_id"]) <= 90 and len(self.period_ids[lg]) < 4096):
                league = r["relationships"]["league"]["data"]
                if league["type"] == "league" and league.get("id"):
                    combo = a["description"] if a["event_type"] == "combo" else None
                    self.period_ids[lg][rid] = a["game_id"], _name(str(league["id"])), combo
            if (self.book == PP and lg == "nba" and not isinstance(terms, str)
                    and rid not in self.pending[lg] and 0 < terms[-1] - self.at <= 600
                    and a.get("is_live") is False and a.get("in_game") is False
                    and a.get("is_promo") is False and a.get("end_time") is None
                    and a.get("event_type") in ("team", "team_with_duration", "combo")
                    and isinstance(a.get("game_id"), str) and a["game_id"].startswith("NBA_game_")
                    and 9 < len(a["game_id"]) <= 90 and len(self.early_locks) < 4096):
                league = r["relationships"].get("league", {}).get("data") or {}
                if league.get("type") == "league" and league.get("id"):
                    self.early_locks[rid] = (a["game_id"], str(league["id"]), a["event_type"], a["start_time"])
            self._keep(lg,rid,terms)
        except (AttributeError, ValueError, KeyError, TypeError, IndexError, OverflowError):
            if lg in self.counts:
                self.counts[lg]["received"] += 1
                self.counts[lg]["invalid"] += 1

    def _keep(self,lg,rid,terms):
        count,rows = self.counts[lg],self.pending[lg]
        count["received"] += 1
        if isinstance(terms,str):
            count[terms] += 1
        elif len(rows) >= MAX_CHOICES:
            count["truncated"] += 1
        elif rid in rows:
            count["duplicate"] += 1
        else:
            rows[rid] = terms
            count["expected"] += 1

    def _pp(self, r, a):
        kind = a.get("odds_type")
        quoted = listed.timestamp(a.get("start_time"))
        if (kind not in ("standard","goblin","demon") or a.get("status") != "pre_game"
                or a.get("is_live") or a.get("in_game") or a.get("is_promo")
                or a.get("flash_sale_line_score") is not None
                or (quoted or 0) <= self.at):
            return "inactive"
        if kind != "standard" and not ladders.enabled():
            return "disabled"
        state, sides = pp_wager.classify(a.get("allowed_wager_types"))
        if state != "known" and not (kind == "standard" and state == "absent"):
            return "no_side"
        if kind == "standard":
            sides = ("over","under")
        def ref(key):
            obj = r["relationships"][key]["data"]
            if obj["type"] != key or not obj["id"]:
                raise ValueError("link")
            return _name(str(obj["id"]))
        raw = _name(a["stat_type"])
        if raw[:2] in listed.PARTS and raw[2:3] == " ":
            raw = raw[3:]
        return (kind, ref("game"), ref("new_player"), ref("duration"), raw,
                _name(a.get("stat_display_name") or raw), listed.num(a.get("line_score")),
                True if "over" in sides else None, True if "under" in sides else None, quoted)

    def _ud(self, lg, r, link, game):
        from .adapters import _ud_scope
        start, end = listed.timestamp(game[1]), listed.end_at(r)
        if (r.get("line_type") != "balanced" or r.get("status") != "active" or r.get("live_event")
                or r.get("non_discounted_stat_value") is not None or game[2] != "scheduled"
                or r["over_under"].get("category") != "player_prop" or not start or start <= self.at
                or (r.get("expires_at") and (not end or end <= self.at))):
            return "inactive"
        values = {}
        for o in r.get("options") or ():
            k = o.get("choice")
            if k not in ("higher","lower") or o.get("status") != "active":
                continue
            if k in values or (o.get("over_under_line_id") and o["over_under_line_id"] != r["id"]):
                return "invalid"
            v = listed.num(o.get("payout_multiplier"))
            values[k] = v if v and v > 0 else True
        if not values:
            return "no_side"
        pid, gid, team = self.obs.apps[str(link["appearance_id"])]
        if gid != str(link["match_id"]) or team not in game[4:6]:
            return "invalid"
        scope, raw = _ud_scope(_name(link["stat"]))
        label = _name(link["display_stat"])
        if label[:2] in listed.PARTS and label[2:3] == " ":
            label=label[3:]
        return ("standard",gid,pid,scope,listed.stat_key(lg,raw,label,False),label,listed.num(r.get("stat_value")),
                values.get("higher"),values.get("lower"),start,min(start,end or start))

    def _compare(self, lg, kind, row):
        count = self.counts[lg]
        count["published"] += 1
        terms = self.pending[lg].pop(row[0],None)
        if terms is None:
            count["unexpected"] += 1
            return
        if self.book == PP:
            variant,gid,pid,dur,raw,label,value,over,under,quoted = terms
            refs = self.obs.refs if variant=="standard" else self.obs.ladder_refs
            game = refs[("game",gid)]
            player = refs[("new_player",pid)]
            scope = listed.DURATIONS[refs[("duration",dur)]]
            duo = player[3] and (game[4] or pp_wager.is_combo(True,player[0],player[1],game[2],game[3],raw))
            if (lg == "nfl" and variant == "goblin" and scope == "q1" and raw == label == "FG Made (Combo)"
                    and row[0] in self.obs.confirmed_quarters):
                duo = True
            stat = listed.stat_key(lg,raw,label,True,duo)
            start = listed.timestamp(game[0])
            # Audit the quote's original, earlier lock independently of
            # the collector. The later fixture must never reopen its price.
            if (lg == "nba" and start and game[1] == "created" and not duo
                    and scope in ("full_game", "q1") and start - quoted == 600):
                start = quoted
            prior = self.obs.fixture_caps.get(lg, {}).get(gid)
            lock = min(start, prior[0]) if prior else start
            terms = variant,gid,pid,scope,stat,label,value,over,under,start,lock
        actual = (kind,row[2],row[3],row[10],row[8],row[9],row[11],row[12],row[13],
                  row[1],row[15] if len(row)==16 else row[1])
        # Numeric 1.0 and 'offered with no quoted payout' are not interchangeable.
        matches = actual == terms and all((terms[i] is True)==(actual[i] is True) for i in (7,8))
        count["same" if matches else "changed"] += 1

    def _locked_nba(self):
        # A quote can still say pre_game for ten minutes after the verified
        # fixture lock. It is closed under our existing earlier-clock rule,
        # but this is not evidence of play. A leaked price is still unexpected.
        from datetime import datetime

        for rid, (external, league, kind, quote) in self.early_locks.items():
            terms = self.pending["nba"].get(rid)
            if not terms:
                continue
            refs = self.obs.refs if terms[0] == "standard" else self.obs.ladder_refs
            fixture = ("game", terms[1])
            game = refs.get(fixture)
            player = refs.get(("new_player", terms[2]))
            tab = refs.get(("league", league))
            scope = listed.DURATIONS.get(refs.get(("duration", terms[3])))
            match = listed.PP_NAMES.fullmatch(tab or "")
            # A matched opening board may still say scheduled for the ten
            # minutes after its official lock. No other scheduled gap closes.
            opening = (game and game[1] == "scheduled" and rid in self.obs.nba_openers
                       and terms[0] == "standard" and kind == "team" and scope == "full_game")
            opening = opening or (game and game[1] == "scheduled" and rid in self.obs.nba_stat_tips
                                  and scope == "full_game" and kind in ("team","combo")
                                  and terms[0] in ("standard","demon"))
            opening = opening or (game and game[1] == "scheduled" and rid in self.obs.nba_period_tips
                                  and terms[0] in ("goblin", "demon")
                                  and (kind, scope) in (("team_with_duration", "q1"), ("team", "full_game")))
            if (not game or (game[1] != "created" and not opening) or game[4] or game[5] != "NBA"
                    or external != self.obs.nba_clocks.get(fixture)
                    or not match or match[1] != "NBA" or not player or player[4] != tab
                    or listed.PARTS.get(match[2], "full_game") != scope
                    or (kind == "team_with_duration") != bool(match[2])
                    or not game[2] or not game[3] or game[2] == game[3]):
                continue
            scheduled = listed.timestamp(game[0])
            if not scheduled or not (scheduled <= self.at < terms[-1]):
                continue
            diff = terms[-1] - scheduled
            if opening and diff != 600:
                continue
            if diff == 60:
                # The one-minute slip is not a general grace period. Only
                # verified singles with this exact opposing club may close.
                if (player[3] is not False or player[1] not in game[2:4]
                        or not self.obs.minute_tip(rid, fixture, ("new_player", terms[2]), scope,
                            game[3] if player[1] == game[2] else game[2], game[0], quote)):
                    continue
            elif diff != 600:
                continue
            if (datetime.fromisoformat(quote.replace("Z", "+00:00"))
                    - datetime.fromisoformat(game[0].replace("Z", "+00:00"))).total_seconds() != diff:
                continue
            del self.pending["nba"][rid]
            self.counts["nba"]["expected"] -= 1
            self.counts["nba"]["inactive"] += 1
            self.counts["nba"]["locked_fixture"] += 1

    def _check(self, root, lg):
        """Read the bytes after the writer's own capacity and atomic replace decisions."""
        path = listed._path(root,lg,self.book)
        if self.obs.failed or path.stat().st_size > listed.MAX_BYTES:
            raise ValueError("incomplete")
        if self.book == PP and lg == "nba" and self.early_locks:
            self._locked_nba()
        if self.book == PP:
            # Only an otherwise accepted price may be accounted for this way.
            # Unresolved clocks, bad links and malformed rows still alert.
            for rid, pair in self.obs.closed_prices[lg].items():
                terms = self.pending[lg].get(rid)
                prior = self.obs.fixture_caps.get(lg, {}).get(pair[1])
                if terms and terms[:2] == pair and prior and prior[0] <= self.at < prior[1]:
                    del self.pending[lg][rid]
                    self.counts[lg]["expected"] -= 1
                    self.counts[lg]["inactive"] += 1
                    self.counts[lg]["locked_fixture"] += 1
        if self.book == PP and self.live_games:
            for rid, (external, league, combo) in self.period_ids[lg].items():
                terms = self.pending[lg].get(rid)
                if not terms or self.live_games.get(terms[1]) != external:
                    continue
                refs = self.obs.refs if terms[0] == "standard" else self.obs.ladder_refs
                game = refs.get(("game", terms[1]))
                scope = listed.DURATIONS.get(refs.get(("duration", terms[3])))
                # The same player can also have a full game or another period.
                # Require agreement across the player, league and duration.
                tab = refs.get(("league", league))
                match = listed.PP_NAMES.fullmatch(tab or "")
                player = refs.get(("new_player", terms[2]))
                if (not match or match[1].lower() != lg or not match[2] or listed.PARTS[match[2]] != scope
                        or not player or player[4] != tab):
                    continue
                if combo is not None:
                    # The second-half pair has a later quote clock. Require
                    # both team orders and the same live, single-game fixture.
                    if (not game or game[4] or tab != "NFL2H" or scope != "second_half"
                            or player[2] != "K" or player[3] is not True or not isinstance(player[0], str)):
                        continue
                    away, home = game[2:4]
                    names = player[0].split(" + ")
                    orders = {(f"{away}/{home}", f"{home}/{away} 2nd Half")}
                    if terms[0] == "goblin":
                        # The two kicker names may start with the home team.
                        # The quote must independently contain the reversed pair.
                        orders.add((f"{home}/{away}", f"{away}/{home} 2nd Half"))
                    if (not away or not home or away == home or (player[1], combo) not in orders
                            or len(names) != 2
                            or not all(names) or names[0].casefold() == names[1].casefold()):
                        continue
                if game and game[1] in ("in-progress", "halftime"):
                    # Count this once as inactive. A leaked live row would
                    # now be unexpected and continue to raise the alarm.
                    del self.pending[lg][rid]
                    self.counts[lg]["expected"] -= 1
                    self.counts[lg]["inactive"] += 1
                    self.counts[lg]["started_fixture"] += 1
        header = {}
        with path.open("rb") as f:
            for key, array, item in jsonstream.members(iter(lambda:f.read(65536),b"")):
                if not array:
                    if key in ("v","league","book","at"):
                        header[key] = item
                    continue
                if item is jsonstream.START:
                    continue
                if key == "rows":
                    if header != dict(v=1,league=lg,book=self.book,at=self.at):
                        raise ValueError("different read")
                    self._compare(lg,"standard",item)
                elif key == "ladders":
                    ident, options = item
                    for rid,kind,line,mask in options:
                        self._compare(lg,kind,[rid,*ident[:10],line,True if mask&1 else None,
                                               True if mask&2 else None,*ident[10:]])
        if header != dict(v=1,league=lg,book=self.book,at=self.at):
            raise ValueError("different read")
        self.counts[lg]["missing"] = len(self.pending[lg])

    def _observation(self, terms):
        # An observation is not a new eligibility rule. Rows with ambiguous
        # clock evidence remain missing and the current alert still fires.
        if self.book == UD:
            return "standard"
        try:
            kind, gid, pid, duration = terms[:4]
            refs = self.obs.refs if kind == "standard" else self.obs.ladder_refs
            game = refs.get(("game", gid))
            if not game or not refs.get(("new_player", pid)) or not refs.get(("duration", duration)):
                return "missing_link"
            if game[1] in ("in-progress", "halftime"):
                return "live_fixture"
            start = listed.timestamp(game[0])
            if not start:
                return "missing_link"
            if start <= self.at:
                return "fixture_due"
            if start != terms[-1]:
                return "quote_later" if terms[-1] > start else "quote_earlier"
            return "standard" if kind == "standard" else "alternate"
        except (TypeError, ValueError, IndexError, AttributeError, OverflowError):
            return "unknown"

    def finish(self, root):
        """Diagnostics cannot fail a committed stream or retain partial rows as current."""
        for lg in listed.LEAGUES:
            try:
                self._check(root,lg)
            except Exception:
                self.counts[lg]["incomplete"] = 1
        try:
            report = {lg:{key:values[key] for key in FIELDS} for lg,values in self.counts.items()}
            path = _path(root,self.book)
            before = _previous(path, self.book)
            last_gap = {}
            for lg, row in report.items():
                if row["missing"] and not row["incomplete"]:
                    observations = Counter(self._observation(t) for t in self.pending[lg].values())
                    last_gap[lg] = dict(at=self.at, missing=row["missing"], observations=observations)
                elif proof := _recent(before, lg, self.at):
                    last_gap[lg] = proof
            temp = path.with_suffix(".part")
            temp.write_bytes(json.dumps(dict(at=self.at,book=self.book,sports=report,last_gap=last_gap),separators=(",",":")).encode())
            os.replace(temp,path)
        except OSError:
            pass


def begin(observer, at):
    if getattr(observer,"app",None) in listed.APPS and enabled():
        return Read(observer,at)


def _path(root,book):
    return Path(root)/("listed-coverage-"+book+".json")


def status(root, sources, now=None):
    """Read only two small aggregate summaries, each tied to its completed ZIP clock."""
    if not enabled():
        return []
    from . import pp_slate
    now = time.time() if now is None else now
    rows = []
    for app in (PP,UD):
        source = sources.get(app) or {}
        at = source.get("at")
        if type(at) not in (int,float) or not math.isfinite(at) or not 0 <= now-at < pp_slate.MAX_AGE:
            continue
        try:
            with _path(root,app).open("rb") as f:
                d = json.loads(f.read(MAX_STATUS+1))
            if d.get("book")!=app or d.get("at")!=at:
                raise ValueError("old")
            for lg in listed.LEAGUES:
                raw_counts = d["sports"][lg]
                c = {k:raw_counts.get(k, 0) if k in ("started_fixture", "locked_fixture") else raw_counts[k] for k in FIELDS}
                if any(type(v) is not int or not 0 <= v <= 100000 for v in c.values()):
                    raise ValueError("counts")
                if (c["started_fixture"] + c["locked_fixture"] > c["inactive"] or c["received"]!=sum(c[k] for k in FIELDS[1:8]) or (not c["incomplete"] and
                        (c["published"]!=c["same"]+c["changed"]+c["unexpected"] or
                         c["expected"]!=c["same"]+c["changed"]+c["missing"]))):
                    raise ValueError("accounting")
                # The splitter's denominator is independent of the optional observer.
                if app == PP:
                    raw = sum(v[1] for v in source["leagues"].values()
                              if listed.PP_NAMES.fullmatch(v[0]) and v[0].startswith(lg.upper()))
                else:
                    raw = source["lines"].get(lg.upper(),0)
                if type(raw) is not int or not 0 <= raw <= 100000:
                    raise ValueError("invalid source total")
                c["source_gap"] = abs(raw-c["received"])
                if proof := _recent(d, lg, now):
                    c["last_gap"] = proof
                rows.append(dict(book=app,sport=lg,at=at,source_rows=raw,state="partial" if any(c[k] for k in FAILURES) else "ok",**c))
        except (OSError, AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
            rows = [r for r in rows if r["book"]!=app]
            rows.append(dict(book=app,state="unknown"))
    return rows


def alerts(rows):
    return [{"level":"warn","code":"major_inventory_coverage","detail":{
        k:r[k] for k in ("book","sport",*FAILURES)}} for r in rows if r.get("state")=="partial"]

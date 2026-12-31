"""The standard line of a prop (std-1).

Owner, Dec 23 2026: "make sure we are grading off standard line for all sports not demons, goblins or alt lines".

A prop is one player, game, stat and period, over every app that lists it. Its standard numbers:
  PrizePicks    the lines it calls standard; a promo only where it is the one such line of the prop
  Underdog      its line with both sides (several: the one nearest even; the same distance: PrizePicks' number, then the lower one)
  a sportsbook  the number one of those two uses; where it lists neither, its own two-sided number nearest even, and beside a
  or exchange   PrizePicks / Underdog line only where that number is near even (NEAR)
Every other number is a SIDE LINE: goblins, demons, alternates, the other rungs of an exchange's ladder, and a one-sided line at
another number than the standard one. A side line is listed with its own chance and never carries a letter or a stake.
A prop nobody lists with both sides (Underdog's "higher only" props, a book's "2+") has only its one-sided line: that is its standard
line, for an app with several of them the one nearest even.

Names alone do not settle it: the exchanges' whole ladders arrive as "standard" and the comparison lists (Novig, Sleeper, HotStreak,
FanDuel) as "alternate". No other module is imported here, so the board, the cards and the slip pool can all ask."""
import os

PICKEM = ("prizepicks", "underdog")
NAMED = frozenset(("goblin", "demon", "promo", "alternate", "alt", "taco", "boost", "discount"))
NEAR = .1                            # 40% to 60%: a book's own main line; further out it is a price for another number
SIDES = ("over", "under")
KALSHI = frozenset(("kalshi", "kalshi_props"))       # one exchange, two names: its contracts on a board, and its own tab


def on():
    """Off switch: SCOUT_STD_LINE=0 on cs2-scout (every line keeps its own letter, as before)."""
    return os.environ.get("SCOUT_STD_LINE", "1").strip().lower() not in ("0", "false", "no", "off")


def kalshi_on():
    """Off switch: SCOUT_KALSHI_STD_1230=0 on cs2-scout (a Kalshi rung keeps the letter of before)."""
    return on() and os.environ.get("SCOUT_KALSHI_STD_1230", "1").strip().lower() not in ("0", "false", "no", "off")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def app_of(rec):
    return str((rec.get("offer") or {}).get("platform") or "").split(":")[-1].lower()


def named(rec):
    """The app itself calls this line a goblin, a demon or an alternate. A comparison list's "alternate" is only a placeholder."""
    kind = str((rec.get("market") or {}).get("line_type") or "").lower()
    return kind in NAMED and not rec.get("comparison_only")


PROMO = "promo"                      # not True: an ordinary line of the app until it lists another standard number beside it


def called(rec):
    """named(), or PROMO: CS2 and LoL keep a PrizePicks promo (a standard line that pays more) as "standard" and mark it on the row."""
    return named(rec) or (PROMO if (rec.get("market") or {}).get("promo") is True and app_of(rec) == "prizepicks" else False)


def its_own(rec):
    """PrizePicks itself calls this row standard: a standard line whatever was read before it (the number may just have moved)."""
    return app_of(rec) == "prizepicks" and (rec.get("market") or {}).get("line_type") == "standard" and not called(rec)


def both(rec):
    o = rec.get("offer") or {}
    a, b = o.get("over"), o.get("under")
    return bool(isinstance(a, dict) and a.get("offered") and isinstance(b, dict) and b.get("offered"))


def _quoted(side):
    ask = side.get("ask")
    return 1 / ask if _num(ask) and 0 < ask < 1 else side.get("price")


def gap(rec):
    """How far this number is from even (0 = even, .5 = certain): by its own two prices, else by the books' chance here, else by the
    chance printed on the row; None where nothing says."""
    o, mc, sc = rec.get("offer") or {}, rec.get("market_chance"), rec.get("scout") or {}
    a, b = o.get("over"), o.get("under")
    if not isinstance(a, dict) or not a.get("offered"):
        a = {}
    if not isinstance(b, dict) or not b.get("offered"):
        b = {}
    if app_of(rec) in PICKEM:
        x, y = a.get("payout"), b.get("payout")
        if _num(x) and _num(y) and x > 0 and y > 0:
            return abs((1 / x) / (1 / x + 1 / y) - .5)
    else:
        x, y = _quoted(a), _quoted(b)
        if _num(x) and _num(y) and x > 1 and y > 1 and 1 / x + 1 / y <= 1.2:
            return abs((1 / x) / (1 / x + 1 / y) - .5)
    if isinstance(mc, dict) and _num(mc.get("p_over")) and _num(mc.get("p_under")) and mc["p_over"] + mc["p_under"] > 0:
        return abs(mc["p_over"] / (mc["p_over"] + mc["p_under"]) - .5)
    for p in (sc.get("p_over"), sc.get("p_side")):
        if _num(p) and 0 < p < 1:
            return abs(p - .5)
    return None


def even_asks(rec):
    """Do this contract's own two asks put it near even? Without a usable pair (a side missing, no price between 0 and 1, more than
    1.20 together) the answer is no: nothing else speaks for a price here, unlike in gap()."""
    o = rec.get("offer") or {}
    pair = [v.get("ask") if isinstance(v := o.get(k), dict) and v.get("offered") is True else None for k in SIDES]
    if not all(_num(x) and 0 < x < 1 for x in pair) or round(sum(pair), 6) > 1.2:
        return False
    return round(abs(pair[0] / sum(pair) - .5), 4) <= NEAR


def entry(rec, *, known=None):
    """What the rule needs of one row: (app, number, called a side line by its app, both sides offered, distance from even), or None.
    For an existing app, Lines.side only consults the first three fields.
    Always read the full entry when collecting or updating the standards."""
    line = (rec.get("offer") or {}).get("line")
    if not _num(line):
        return None
    app = app_of(rec)
    if known is not None and app in known:
        return app, float(line), called(rec), None, None
    return app, float(line), called(rec), both(rec), gap(rec)


def _even(x):
    return .25 if x[4] is None else round(x[4], 4)


class Lines:
    """The standard numbers of one prop. main: {app: its standard numbers}; at: (app, number) of the one line the prop's grade is
    named after, or None where the prop lists no standard line at all."""
    __slots__ = ("main", "at")

    def __init__(self, rows=()):
        self.main, self.at = {}, None
        self.more(rows)

    def numbers(self, apps=None):
        """Every standard number of the prop (of these apps only)."""
        return {n for a, v in self.main.items() if apps is None or a in apps for n in v}

    def more(self, rows):
        """Add rows of apps not known yet (an app's own tab, a price list). An app already read keeps its numbers."""
        by, had = {}, self.main
        for x in rows:
            if x is not None and x[0] not in had:
                by.setdefault(x[0], []).append(x)
        main = dict(had)                                       # changed as a whole at the end: cards read this while a tab adds to it
        of = lambda apps=None: {n for a, v in main.items() if apps is None or a in apps for n in v}
        for app in PICKEM:
            own = [x for x in by.get(app, ()) if not x[2] and (x[3] or app == "prizepicks")] or [x for x in by.get(app, ()) if x[2] == PROMO]
            if own and app == "prizepicks":
                main[app] = tuple(sorted({x[1] for x in own}))
            elif own:
                here = main.get("prizepicks") or ()
                main[app] = (min(own, key=lambda x: (_even(x), x[1] not in here, x[1]))[1],)
        std = of(PICKEM)
        for app, rows_ in by.items():                          # a book's "alternate" at the standard number is that very line
            own = [x for x in rows_ if x[3]]
            if app in PICKEM or not own:
                continue
            hit = tuple(sorted({x[1] for x in own if x[1] in std}))
            best = min(own, key=lambda x: (x[2], _even(x), x[1]))
            if hit or not std or not best[2] and _even(best) <= NEAR:
                main[app] = hit or (best[1],)
        two = of()
        for app, rows_ in by.items():                          # one side only: the standard number, or the only kind there is
            own = [x for x in rows_ if not x[2] and not x[3]]
            if app in main or not own:
                continue
            hit = tuple(sorted({x[1] for x in own if x[1] in two}))
            if hit or not two:
                main[app] = hit or (min(own, key=lambda x: (_even(x), x[1]))[1],)
        self.main = main
        if self.at is None:
            for app in PICKEM + tuple(sorted(a for a in main if a not in PICKEM)):
                if app in main:
                    self.at = app, main[app][0]
                    break
        return self

    def without_kalshi(self):
        """The same standards as the other apps and sportsbooks alone set them, or None where no other one has a standard."""
        main = {a: v for a, v in self.main.items() if a not in KALSHI}
        if not main:
            return None
        out = Lines()
        out.main = main
        app = self.at[0] if self.at and self.at[0] in main else next((a for a in PICKEM + tuple(sorted(main)) if a in main))
        out.at = app, self.at[1] if self.at and self.at[0] == app else main[app][0]
        return out

    def halves(self):
        """The standard numbers a contract ("21 or more" = 20.5) can stand at. A whole number is never one of them: where every standard is
        whole, the contracts right beside it count (4.5 and 5.5 for 5)."""
        std = self.numbers()
        return {n for n in std if n % 1} or {n + d for n in std for d in (-.5, .5)}

    def side(self, x):
        """Is this row (entry) a side line of the prop?"""
        if x is None:
            return False
        app, number, called = x[0], x[1], x[2] is True
        if called and app in PICKEM:
            return True
        if app in self.main:
            return number not in self.main[app]
        std = self.numbers()
        return bool(std) and number not in std and (called or not x[3] or _even(x) > NEAR)

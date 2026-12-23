"""ap-1: a model grade and a stake on every prop a member can take.

Owner, Dec 23 2026: "we need to have every single player prop available with a model grade and stake no expectations".

WHERE. Only the copy members READ is changed: the board answer (board_body), an extra app's tab (board_body with book=) and a
line's card (card_body), each after the self-audit step. Everything that PICKS reads the untouched snapshot, so Auto-build, Slip
Studio, prop of the day, the bell, alerts, posts, the pick log, saved forecasts and receipts keep the model's own letter and stake
(PG-02 stays). A row graded here carries scout.ga, the mark every selection guard already refuses.

HOW A CHANCE IS MADE. One read per prop (event, player, stat, period), so two apps never show opposite sides of one line:
  published  the sport's own model already prints a chance at this line on any app: exactly that number
  books      the no-vig chance of the independent books at this line, or of their nearest line moved with the stat's spread
  model      a chance the model itself held back: a small weight next to a price, close to even without one
  form       the projection or average against the line: a small push only
  share      one side offered: the player's own results at this line, pulled hard to what the payout asks
  usual      no result and no price yet: the usual share of the sport's lines
Weights fitted on games before Dec 1, 2026 and checked on games after it (cs2_scout_ops/logs/grade_all_1223/weights.py): next to a
book price the held model chance earned 0.11 of 0.85 in the NBA and nothing in the NFL. See MODEL_VERSIONS.md "ap-1".

LETTER. The sport's own bands on min(p, p x payout / standard payout): a long payout never raises a letter, a short one lowers it.
D is new: the app offers one side only and that side is less likely than not. STAKE: the owner's table (Nov 30: "Every prop, Leans
0.5U"); long payouts and D are smaller.

NOT GRADED (facts, not opinions): a started or finished game, a player ruled out, an unconfirmed start time, a line with no side
offered. Off switch: SCOUT_GRADE_EVERY=0 on cs2-scout (the answers are then the same objects as before); scout_flags turns it on."""
import collections
import json
import math
import os
import re
import threading
import time
from datetime import datetime

VERSION = "ap-1"
MARK = "ga-1"                       # the existing "display grade" mark: never a slip leg, alert or build by itself
SIDES = ("over", "under")
WORD = {"over": "Over", "under": "Under"}
STANDARD_DECIMAL = 1.87             # -115, the price the letter bands are built on
BASE = -0.03                        # logit of the usual Over share (49.2%)
# the same share per sport on lines offered both ways at the standard payout (PrizePicks standard, settled to Dec 22, 2026)
USUAL = {"soccer": -.16, "lol": -.16, "dota": -.14, "cs2": -.02, "tennis": -.04, "nfl": .02, "cbb": .02, "cfb": .02, "nhl": .02}

# letter bands (gradecore/cal_tier CUTS, grader.grade_from_p, gradecore/policy.LETTER_CUTS) and the owner's stake table
_SPORTS = (("A", .60), ("B", .5559), ("C", .5345))
_ESPORTS = (("A+", .80), ("A", .74), ("A-", .68), ("B+", .63), ("B", .57), ("B-", .55))
_OTHER = (("A+", .72), ("A", .66), ("A-", .62), ("B+", .585), ("B", .55))
CUTS = {"nba": _SPORTS, "nfl": _SPORTS, "cs2": _ESPORTS, "lol": _ESPORTS, "dota": _ESPORTS}
_ST_SPORTS = {"A+": 1.0, "A": 1.0, "A-": 1.0, "B": .5, "C": .5}
_ST_OTHER = {"A+": 3.0, "A": 2.0, "A-": 1.5, "B+": 1.0, "B": .5, "B-": .5}
LEAN_STAKE, D_STAKE = .5, .1

# a hold that states a fact about the game or the player, never an opinion about the line
FACTS = frozenset(("Ruled out", "Injured reserve", "Check start time", "Short sets", "Suspended", "Not in the lineup"))
# (weight of the book price, weight of a held model chance beside it, weight of a held model chance alone)
WEIGHTS = {"nba": (.72, .11, .30), "nfl": (.92, .03, .15)}
WEIGHT = (.80, .15, .35)
# NBA: where the books price a side at 58% or more and the app still pays the standard price, that side won 46-57% of 700 later
# lines (the app's line is the newer one), so the chance is drawn in towards 60% and the letter stops at B
CROWDED = {"nba": (.58, .02, .06)}
EXCHANGES = ("polymarket", "kalshi", "novig")
FORM_SLOPE = {"nba": .24, "nfl": .20}
FORM = .08                          # other sports: own results won 48-51% of later lines, so form alone never earns a letter
SHARE_K = 80.                       # a 17-for-20 player went Over the next line 57% of the time: 20 games weigh 1 in 5

# how far one result lands from its line (median size -> standard deviation), 150,000 settled lines
_COUNT = ((.3, .7), (.5, .8), (1.5, 1.4), (2.5, 1.8), (4., 2.3), (6.5, 3.1), (9., 4.2), (12., 5.4), (19.5, 7.4), (28., 8.0),
          (45., 10.), (75., 13.5), (150., 22.))
_YARDS = ((1.5, 10.), (4., 13.), (7., 16.), (12., 19.), (20., 25.), (32., 27.), (48., 31.), (73., 42.), (100., 50.), (180., 72.),
          (240., 73.), (320., 80.))
_PASSES = ((13., 6.1), (20., 7.6), (33., 10.7), (49., 15.9), (71., 23.3), (100., 32.))


def enabled():
    return os.environ.get("SCOUT_GRADE_EVERY", "").strip().lower() in ("1", "true", "yes", "on")


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _logit(p):
    p = min(.995, max(.005, p))
    return math.log(p / (1 - p))


def _sig(x):
    return 1 / (1 + math.exp(-x))


def _phi(x):
    return .5 * (1 + math.erf(x / 1.4142135623730951))


def _probit(p):
    p = min(.995, max(.005, p))
    lo, hi = -3., 3.
    for _ in range(26):
        m = (lo + hi) / 2
        if _phi(m) < p:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2


def _interp(table, x):
    if x <= table[0][0]:
        return table[0][1]
    for (a, u), (b, v) in zip(table, table[1:]):
        if x <= b:
            return u + (v - u) * (x - a) / (b - a)
    a, u = table[-1]
    return u * x / a


def _is_yards(stat, label=""):
    t = f"{stat} {label}".lower()
    return "yd" in t or "yard" in t


def spread(sport, stat, size, label=""):
    """The standard deviation of one result around a line of this size."""
    if _is_yards(stat, label):
        return _interp(_YARDS, max(size, 1.5))
    if sport == "soccer" and "pass" in str(stat).lower() and size >= 10:
        return _interp(_PASSES, size)
    return _interp(_COUNT, max(size, .3))


def _over(mean, line, sport, stat, label):
    """P(result over line) for a prop whose centre is `mean`: a count model on low lines, a normal one above."""
    if line < 7 and not _is_yards(stat, label):
        m = max(mean, .01)
        r = 1 / .09                                          # var = m + 0.09 m^2 (the measured spread of low counts)
        q = r / (r + m)
        p = q ** r
        tot, k, top = 0., 0, math.floor(line)
        while k <= top:
            tot += p
            p *= (k + r) / (k + 1) * (1 - q)
            k += 1
        push = 0.
        if line == top:                                      # a whole number: results on the line are given back
            push = p / ((top + r) / (top + 1) * (1 - q)) if top >= 0 else 0.
            tot -= push
        return min(.995, max(.005, (1 - tot - push) / max(1e-9, 1 - push)))
    return _phi((mean - line) / spread(sport, stat, max(line, mean), label))


def _centre(p, line, sport, stat, label):
    """The centre a chance `p` at `line` implies (inverse of _over)."""
    if line < 7 and not _is_yards(stat, label):
        lo, hi = .01, max(4., line * 4 + 4)
        for _ in range(24):
            m = (lo + hi) / 2
            if _over(m, line, sport, stat, label) < p:
                lo = m
            else:
                hi = m
        return (lo + hi) / 2
    return line + _probit(p) * spread(sport, stat, line, label)


# ------------------------------------------------------------------------------------------------------------ one row's facts
def _epoch(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _side(rec, side):
    o = (rec.get("offer") or {}).get(side)
    return o if isinstance(o, dict) and o.get("offered") else None


def prop_key(rec):
    m = rec.get("market") or {}
    return ((rec.get("event") or {}).get("id"), (rec.get("player") or {}).get("key"), m.get("stat"), m.get("period"))


def _own(sc):
    """The sport's own chance of Over on a decided result, also where its row was held; None when it published none."""
    sh = sc.get("shown") if isinstance(sc.get("shown"), dict) and sc["shown"].get("basis") == "excl_push" else sc
    po, pu = sh.get("p_over"), sh.get("p_under")
    if _num(po) and _num(pu) and 0 < po + pu <= 1.001:
        return po / (po + pu)
    side, p = sc.get("side"), sc.get("p_side")
    if side in SIDES and _num(p) and 0 < p < 1:
        push = sc.get("p_push") if _num(sc.get("p_push")) else 0.
        p = min(.995, p / (1 - push)) if 0 <= push < 1 else p
        return p if side == "over" else 1 - p
    f = sc.get("offer_fact")
    if isinstance(f, dict) and f.get("model_side") in SIDES and _num(f.get("model_p")) and not sc.get("chance_withheld"):
        return f["model_p"] if f["model_side"] == "over" else 1 - f["model_p"]
    return None


def _decimal(rec, side):
    """What this side pays on 1 staked, at an app that prices each side; None = no price of its own."""
    o = _side(rec, side)
    if o is None:
        return None
    if _num(o.get("ask")) and 0 < o["ask"] < 1:
        return 1 / o["ask"]
    for k in ("price", "payout"):
        if _num(o.get(k)) and o[k] > 1:
            return o[k]
    return None


def ratio(rec, side):
    """This side's payout against the standard pick's (1.0 = standard, 2.0 = pays twice as much); None = not published."""
    offer, plat = rec.get("offer") or {}, str((rec.get("offer") or {}).get("platform") or "").split(":", 1)[0]
    lt = str((rec.get("market") or {}).get("line_type") or "standard").lower()
    if plat == "prizepicks":
        return None if lt in ("goblin", "demon", "promo", "alternate", "alt") else 1.
    o = _side(rec, side)
    if o is None:
        return None
    if plat == "underdog":
        m = o.get("payout")
        return float(m) if _num(m) and m > 0 else 1.
    d = _decimal(rec, side)
    if d is not None:
        return d / STANDARD_DECIMAL
    be = ((rec.get("payout") or {}).get("break_even") or {}).get(side)
    return 1 / STANDARD_DECIMAL / be if _num(be) and 0 < be < 1 else None


def _own_price(rec):
    """(chance of Over from the row's own two prices, weight) or None. Even prices say nothing about the side."""
    a, b = _side(rec, "over"), _side(rec, "under")
    if not a or not b:
        return None
    plat = str(rec["offer"].get("platform") or "").split(":", 1)[0]
    if plat == "prizepicks":
        return None
    if plat == "underdog":
        x, y = a.get("payout"), b.get("payout")
        if not (_num(x) and _num(y)) or x <= 0 or y <= 0 or x == y:
            return None
        return (1 / x) / (1 / x + 1 / y), 1.
    x, y = _decimal(rec, "over"), _decimal(rec, "under")
    if not x or not y:
        return None
    s = 1 / x + 1 / y
    if not .97 <= s <= (1.08 if plat in EXCHANGES else 1.2):     # a wide exchange spread is not a price
        return None
    return (1 / x) / s, 1.


# ---------------------------------------------------------------------------------------------------------------- one prop's read
class Read:
    """What is known about one prop over every app: prices and model chances per line."""
    __slots__ = ("sport", "stat", "label", "books", "own", "model", "form", "both")

    def __init__(self, sport, stat, label=""):
        self.sport, self.stat, self.label = sport, stat, label
        self.books, self.own, self.model, self.form, self.both = {}, {}, {}, None, set()

    def add(self, rec):
        sc, line = rec.get("scout") or {}, (rec.get("offer") or {}).get("line")
        if not _num(line):
            return
        f = _form(rec)                                       # one centre per prop: a projection beats an average, more games beat fewer
        if f and (self.form is None or f[2:] + f[1:2] > self.form[2:] + self.form[1:2]):
            self.form = f
        if _side(rec, "over") and _side(rec, "under"):
            self.both.add(line)
        mc = rec.get("market_chance")
        if isinstance(mc, dict) and _num(mc.get("p_over")) and _num(mc.get("p_under")) and mc["p_over"] + mc["p_under"] > 0:
            n = mc.get("sources") if type(mc.get("sources")) is int else 1
            if n >= self.books.get(line, (0, 0))[1]:
                self.books[line] = (_logit(mc["p_over"] / (mc["p_over"] + mc["p_under"])), n)
        op = _own_price(rec)
        if op:
            self.own.setdefault(line, []).append((_logit(op[0]), op[1]))
        p = None if sc.get("chance_withheld") else _own(sc)
        if p is not None:
            sure = sc.get("grade") is not None and not sc.get("hold")
            if line not in self.model or (sure and not self.model[line][1]):
                self.model[line] = (_logit(p), sure)

    def _moved(self, table, line):
        """The nearest known line's chance moved to this line."""
        best = min(table, key=lambda x: abs(x - line))
        p = _sig(table[best])
        got = _over(_centre(p, best, self.sport, self.stat, self.label), line, self.sport, self.stat, self.label)
        return _logit(got), best

    def price(self, line):
        """(logit, number of books, line it was read at) or None."""
        if line in self.books:
            return self.books[line][0], self.books[line][1], line
        own = {k: sum(a * w for a, w in v) / sum(w for _, w in v) for k, v in self.own.items()}
        if line in own:
            return own[line], len(self.own[line]), line
        table = {**own, **{k: v[0] for k, v in self.books.items()}}
        if not table:
            return None
        x, at = self._moved(table, line)
        return x, self.books[at][1] if at in self.books else len(self.own[at]), at

    def model_at(self, line):
        if line in self.model:
            return self.model[line] + (line,)
        if not self.model:
            return None
        x, at = self._moved({k: v[0] for k, v in self.model.items()}, line)
        return x, self.model[at][1], at

    def bare(self):
        return not (self.books or self.own or self.model or self.form)


def _form(rec):
    """(centre, games, how sure: 2 the model's projection, 1 a form estimate, 0 an average) of the row, or None."""
    sc, h, pe = rec.get("scout") or {}, rec.get("history") or {}, rec.get("point_estimate") or {}
    n = 0
    for k in ("l20", "l10", "l5"):
        if isinstance(h.get(k), dict) and type(h[k].get("n")) is int:
            n = max(n, h[k]["n"])
    for k, v in ((2, sc.get("projection")), (1, pe.get("projection")), (0, h.get("avg"))):
        if _num(v):
            return float(v), max(n, pe.get("n") if type(pe.get("n")) is int else 0), k
    t = h.get("trend")
    if isinstance(t, list) and t and _num(t[0]) and n:
        return float(t[0]), n, 0
    return None


def _share(rec, side):
    """One side offered: the player's own share past this line pulled to what the payout asks. -> (chance, games, over count)"""
    h, m = rec.get("history") or {}, rec.get("market") or {}
    won = lost = 0
    for k in ("l20", "l10", "l5"):
        x = h.get(k)
        if isinstance(x, dict) and _num(x.get("over")) and _num(x.get("under")) and x["over"] + x["under"] > 0:
            won, lost = (x["over"], x["under"]) if side == "over" else (x["under"], x["over"])
            break
    r, plat = ratio(rec, side), str((rec.get("offer") or {}).get("platform") or "").split(":", 1)[0]
    d = _decimal(rec, side) if plat not in ("underdog", "prizepicks") else None
    lt = str(m.get("line_type") or "").lower()
    if d is not None:
        ask = min(.97, (.95 if plat in EXCHANGES else .88) / d)
    elif r is None:
        ask = .55 if lt == "goblin" else .42
    else:
        ask = min(.9, .42 / r)                              # one-sided 1.0x lines: Over won 43.8% (CS2) and 40.2% (LoL)
    n = won + lost
    return (won + SHARE_K * ask) / (n + SHARE_K), n, won


def _crowded(sport, rec, po):
    """A price-made chance, drawn in where the app's own standard payout does not agree with it (CROWDED)."""
    lim = CROWDED.get(sport)
    side = "over" if po >= .5 else "under"
    p = max(po, 1 - po)
    if not lim or p <= lim[0]:
        return po
    r = ratio(rec, side)
    if r is None or r < .95:
        return po
    p = lim[0] + lim[1] * math.tanh((p - lim[0]) / lim[2])
    return p if side == "over" else 1 - p


def chance(rec, read):
    """(chance of Over, how it was made, numbers for the sentence). Never None: every prop gets one."""
    line = rec["offer"]["line"]
    sport, m = rec.get("sport"), rec.get("market") or {}
    one = [s for s in SIDES if _side(rec, s)]
    form = read.form or _form(rec)
    z = 0.
    if form:
        z = max(-1.5, min(1.5, (form[0] - line) / spread(sport, m.get("stat"), max(line, .3), m.get("stat_label") or "")))
    price, model = read.price(line), read.model_at(line)
    wb, wm, alone = WEIGHTS.get(sport, WEIGHT)
    if model and model[1] and (model[2] == line or not price):
        return _sig(model[0]), "model", {}
    cap = lambda x: _crowded(sport, rec, _sig(x))
    if model and price:
        return cap(wb * price[0] + wm * model[0]), "model+books", {"books": price[1]}
    if model:
        return cap(alone * model[0]), "model", {}
    if price:
        return cap(wb * price[0] + .05 * z), "books", {"books": price[1], "at": price[2]}
    if len(one) == 1 and line not in read.both:              # another app offers both sides of this very line: read it as that one
        p, n, won = _share(rec, one[0])
        return (p if one[0] == "over" else 1 - p), "share" if n else "payout", {"n": n, "won": won}
    base = USUAL.get(sport, BASE)
    if form:
        return _sig(base + FORM_SLOPE.get(sport, FORM) * z), "form", {"n": form[1], "centre": form[0]}
    return _sig(base), "usual", {}


# -------------------------------------------------------------------------------------------------------------- letter and stake
def letter(sport, p, r):
    """The sport's own band; a payout under the standard one lowers it, a longer one never raises it."""
    if p < .5:
        return "D"
    if r is None:                                           # the app does not publish this line's payout
        return "Lean"
    q = min(p, p * r)
    for name, lo in CUTS.get(sport, _OTHER):
        if q >= lo:
            return name
    return "Lean"


def stake(sport, name, r=1., cap=None):
    if name == "D":
        return D_STAKE
    u = (_ST_SPORTS if sport in ("nba", "nfl") else _ST_OTHER).get(str(name or "").replace("−", "-"), LEAN_STAKE)
    if cap is not None:
        u = min(u, cap)
    if r is not None and r >= 3:
        u = min(u, .1)
    elif r is not None and r >= 1.5:
        u = min(u, .25)
    return u


def _cap(sc):
    import units_all
    return units_all.flag_cap({"flags": [sc.get("stake_reason") or ""]}, line_level=False)


def _basis(how, x, rec, side, p, one):
    app = (rec.get("offer") or {}).get("platform_label") or "This app"
    n = x.get("n") or 0
    if how == "model+books":
        text = f"Our model and {x['books']} book price{'s' if x['books'] != 1 else ''} at this line, averaged."
    elif how == "model":
        text = "Our model's chance at this line."
    elif how == "books":
        text = f"From {x['books']} two-way price{'s' if x['books'] != 1 else ''} on this prop, fees taken out."
    elif how == "form":
        text = f"Projection {x['centre']:.1f} from the last {n} games against this line." if n else \
               f"Projection {x['centre']:.1f} against this line."
    elif how == "share":
        text = f"{WORD[one]} in {x['won']} of the last {n} games, weighed against what this line pays."
    elif how == "payout":
        text = "No past results yet: read from what this line pays."
    else:
        text = "No past results yet: the usual share of all lines."
    if one and p < .5:
        other = "under" if one == "over" else "over"
        text += f" {app} offers {WORD[one]} only; {WORD[other]} is the likelier side."
    return text


def graded(rec):
    """The row already shows the sport's own pick: a side members can take, with its letter or Lean."""
    sc = rec.get("scout") or {}
    f = sc.get("offer_fact")
    return (sc.get("side") in SIDES and not sc.get("hold") and _num(sc.get("p_side")) and bool(_side(rec, sc["side"]))
            and not (isinstance(f, dict) and f.get("actionable") is False) and (rec.get("state") or {}).get("kind") != "held")


def closed(rec, now):
    """Facts that leave a row as it is: nothing to take, or the game is no longer open."""
    ev, sc, st = rec.get("event") or {}, rec.get("scout") or {}, rec.get("state") or {}
    if ev.get("status") not in (None, "scheduled") or not (_side(rec, "over") or _side(rec, "under")):
        return True
    if not _num((rec.get("offer") or {}).get("line")):
        return True
    t = _epoch(ev.get("lock_utc") or ev.get("start_utc"))
    if t is not None and t <= now:
        return True
    h = sc.get("hold") if isinstance(sc.get("hold"), dict) else {}
    if h.get("short") in FACTS or str(h.get("code") or "").startswith("av_"):
        return True
    return st.get("kind") not in (None, "ok", "fresh", "ready", "live") and "not offered" not in str(st.get("reason") or "")


_DROP = ("hold", "chance_withheld", "reliability", "uncalibrated", "no_stake", "letter_held", "shown", "chance_basis", "offer_fact",
         "line_chance", "featured", "rotation_split", "model_grade")


def view(rec, read=None, now=None):
    """The member's copy of one row (a new dict), or the row itself when nothing changes."""
    now = time.time() if now is None else now
    if not isinstance(rec, dict) or closed(rec, now):
        return rec
    sc, sport = rec.get("scout") or {}, rec.get("sport")
    if graded(rec):
        if _num(sc.get("units")) and sc["units"] > 0:
            return rec
        side = sc["side"]
        name = None if sc.get("letter_held") else sc.get("grade")
        u = stake(sport, name, ratio(rec, side), _cap(sc))
        new = dict(sc, units=u, units_model=0.0, stake_reason=_stake_text(name, u))
        return dict(rec, scout=new)
    if read is None:
        m = rec.get("market") or {}
        read = Read(sport, m.get("stat"), m.get("stat_label") or "")
        read.add(rec)
    one = [s for s in SIDES if _side(rec, s)]
    po, how, x = chance(rec, read)
    side = one[0] if len(one) == 1 else ("over" if po >= .5 else "under")
    p = po if side == "over" else 1 - po
    r = ratio(rec, side)
    name = letter(sport, p, r)
    u = stake(sport, name, r)
    form = _form(rec)
    text = _basis(how, x, rec, side, p, one[0] if len(one) == 1 else None)
    new = {k: v for k, v in sc.items() if k not in _DROP}
    if new.get("range80") is None:
        new.pop("range80", None)
    new.update(side=side, p_side=round(p, 6), p_over=round(po, 6), p_under=round(1 - po, 6), p_push=0.0, grade=name, units=u,
               units_model=0.0, hold=None, ga=MARK, ap=how, stake_reason=_stake_text(name, u),
               validation={"kind": "every_prop", "label": "Model grade", "detail": text})
    if not _num(new.get("projection")) and form:
        new["projection"] = round(form[0], 2)
    if not new.get("model_version"):
        new["model_version"] = VERSION
    out = dict(rec, scout=new, slip_ok=False, research_only=True)     # the same marks the new sports' grade-only rows carry
    out.pop("manual_track", None)
    if (rec.get("state") or {}).get("kind") == "held":
        out["state"] = {"kind": "ok", "reason": None}
    if isinstance(rec.get("extra"), dict):
        out["extra"] = dict(rec["extra"], graded=rec["extra"].get("graded") or VERSION, line_chance=False)
    out.pop("parity", None)
    import board_parity
    return board_parity.attach(out)                          # the break-even of the side now shown, as on every other row


def _stake_text(name, u):
    if name == "D":
        return "D: the only side offered is less likely than not. Smallest stake."
    what = "A Lean" if not name or name == "Lean" else f"Grade {name}"
    return f"{what} carries {u:g}U."


# --------------------------------------------------------------------------------------------------------------------- the answers
_LOCK = threading.Lock()
_LOCKS = {}
_OUT = {}                            # (sport, book) -> {"src": input body, "body": answer, "reads": {...}, "rows": {...}, "at": epoch}
_CARDS = collections.OrderedDict()    # (sport, app, line id) -> (card body, board body its reads came from, answer)
CARDS_KEEP, PAGES_KEEP, TAB_KEEP_S = 200, 24, 900
_BUSY = set()
STATS = {"built": 0, "ms": 0.0, "rows": 0, "graded": 0, "errors": 0}
SERVE_OLD_S = 90                     # while a new board is graded (about a second) members keep the last one, at most this much longer


def reset():
    with _LOCK:
        _OUT.clear()
        _CARDS.clear()
        _BUSY.clear()


_LIST = re.compile(r'"records"\s*:\s*\[\s*')


def _rows(text):
    """Where the first row of the "records" list starts in the answer's text, or None."""
    m = _LIST.search(text)
    return m.end() if m else None


def empty(rec):
    """Neither side can be taken right now (an exchange line without a price): not an available prop, so not on the board."""
    o = rec.get("offer")
    return isinstance(o, dict) and all(isinstance(o.get(s), dict) and not o[s].get("offered") for s in SIDES) \
        and (rec.get("event") or {}).get("status") in (None, "scheduled")


def build(sport, body, base=None, now=None, drop=True):
    """(answer body, {prop: Read}, {(app, offer id): member scout block}) from one board body. Two passes over the rows: first
    what every app says about each prop, then each row's own grade. base: the board's reads, for an extra app's tab (a prop the
    board knows keeps the board's read, so the tab never disagrees with it). drop: leave out lines nobody can take now."""
    now = time.time() if now is None else now
    text = body.decode("utf-8")
    start = _rows(text)
    if start is None:
        return body, {}, {}
    dec = json.JSONDecoder().raw_decode
    known = {k: v for k, v in (base or {}).items() if not v.bare()}
    reads, i, spans = {}, start, []
    n = len(text)
    while i < n and text[i] != "]":
        rec, j = dec(text, i)
        spans.append((i, j))
        try:
            if isinstance(rec, dict) and not closed(rec, now):
                k = prop_key(rec)
                if k in known:
                    reads[k] = known[k]
                else:
                    if k not in reads:
                        m = rec.get("market") or {}
                        reads[k] = Read(rec.get("sport") or sport, m.get("stat"), m.get("stat_label") or "")
                    reads[k].add(rec)
        except Exception:                                    # noqa: BLE001 - one odd row never stops the other apps' lines on its prop
            STATS["errors"] += 1
        i = j
        while i < n and text[i] in ", \n\r\t":
            i += 1
    parts, rows, changed, gone = [], {}, 0, 0
    dump = json.JSONEncoder(separators=(",", ":"), ensure_ascii=True).encode
    for a, b in spans:
        rec, _ = dec(text, a)
        new = rec
        try:
            if drop and empty(rec):
                gone += 1
                continue
            new = view(rec, reads.get(prop_key(rec)), now)
        except Exception:                                    # noqa: BLE001 - one odd row stays as it was, the board goes out
            STATS["errors"] += 1
        if new is rec:
            parts.append(text[a:b])
            continue
        changed += 1
        parts.append(dump(new))
        o = rec.get("offer") or {}
        rows[str(o.get("platform")), str(o.get("offer_id"))] = new["scout"]
    STATS["rows"], STATS["graded"] = len(spans), changed
    if not (changed or gone):
        return body, reads, rows
    return (text[:start] + ",".join(parts) + text[i:]).encode("utf-8"), reads, rows


def _make(key, body):
    sport, book = key
    t = time.perf_counter()
    base = (_OUT.get((sport, None)) or {}).get("reads") if book is not None else None
    try:
        if book == "+":
            new = _tail(body.decode("utf-8"), sport, base, time.time())
            out, reads, rows = (new.encode("utf-8") if new else body), {}, {}
        else:
            out, reads, rows = build(sport, body, base, drop=book is None)
    except Exception:                                        # noqa: BLE001 - never a broken board: the body goes out as it was
        STATS["errors"] += 1
        out, reads, rows = body, {}, {}
    STATS["built"] += 1
    STATS["ms"] = round((time.perf_counter() - t) * 1000, 1)
    _OUT[key] = {"src": body, "body": out, "reads": reads if book is None else {}, "rows": rows if book is None else {},
                 "n": len(rows), "at": time.time()}
    if book not in (None, "+"):                              # an app's tab nobody opened for a while; its further pages: the last few
        gone = [k for k, v in list(_OUT.items()) if k[1] not in (None, "+") and time.time() - v["at"] > TAB_KEEP_S]
        pages = [k for k in list(_OUT) if "#" in str(k[1] or "")]
        for k in gone + pages[:max(0, len(pages) - PAGES_KEEP)]:
            _OUT.pop(k, None)
    return out


def tail_body(sport, base, attached, wait=False):
    """The price-only rows the comparison step added after the board (Novig, Kalshi, Splash ...): the grade and stake of the board's
    own read at each line. Same rules as board_body: one copy per answer, the last one stays while the next is made."""
    if not enabled() or attached is base or not isinstance(attached, (bytes, bytearray)):
        return attached
    return board_body(sport, attached, "+", wait=wait)


def origin(sport, body):
    """The answer whose price-only rows `body` carries graded (their deadlines are known by that object), else `body` itself."""
    hit = _OUT.get((sport, "+"))
    return hit["src"] if hit and hit["body"] is body else body


def _tail(text, sport, base, now):
    dec, dump = json.JSONDecoder().raw_decode, json.JSONEncoder(separators=(",", ":"), ensure_ascii=True).encode
    out, last, n = [], 0, 0
    for name in ("novig_rows", "comparison_rows"):
        m = re.search(r'"%s"\s*:\s*\[\s*' % name, text[last:])
        if not m:
            continue
        i = last + m.end()
        out.append(text[last:i])
        parts = []
        while i < len(text) and text[i] != "]":
            rec, j = dec(text, i)
            new = rec
            try:
                new = view(rec, (base or {}).get(prop_key(rec)), now)
            except Exception:                                # noqa: BLE001 - one odd row stays as it was
                STATS["errors"] += 1
            n += new is not rec
            parts.append(text[i:j] if new is rec else dump(new))
            i = j
            while i < len(text) and text[i] in ", \n\r\t":
                i += 1
        out.append(",".join(parts))
        last = i
    out.append(text[last:])
    return "".join(out) if n else None


def _wait():
    return os.environ.get("SCOUT_GRADE_EVERY_WAIT", "").strip() == "1"


def board_body(sport, body, book=None, wait=False):
    """The board answer with every prop graded: one copy per board body, shared by all members. While the next copy is made the
    last one is served (at most SERVE_OLD_S old), so nobody waits for it. wait: a background pass that needs this very board."""
    if not enabled() or not isinstance(body, (bytes, bytearray)) or not body:
        return body
    key = (sport, book)
    hit = _OUT.get(key)
    if hit and hit["src"] is body:
        return hit["body"]
    with _LOCK:
        lk = _LOCKS.setdefault(key, threading.Lock())
        old_ok = False
        if hit is not None and not (wait or _wait()):        # from the moment the next board arrived, not from when this one was made
            old_ok = time.time() - hit.setdefault("next_at", time.time()) < SERVE_OLD_S
        kick = old_ok and key not in _BUSY
        if kick:
            _BUSY.add(key)
    if old_ok:
        if kick:
            def run():
                try:
                    with lk:
                        cur = _OUT.get(key)
                        if not cur or cur["src"] is not body:
                            _make(key, body)
                finally:
                    with _LOCK:
                        _BUSY.discard(key)
            threading.Thread(target=run, name=f"grade-every-{sport}", daemon=True).start()
        return hit["body"]
    with lk:
        hit = _OUT.get(key)
        if hit and hit["src"] is body:
            return hit["body"]
        return _make(key, body)


def mark(sport):
    """The board body the current grades were made from (identity only), or None: for caches built from member_row."""
    return (_OUT.get((sport, None)) or {}).get("src") if enabled() else None


def member_row(sport, rec):
    """One board or tab record with the grade and stake the board shows, for the card's list of every app's line."""
    base = _OUT.get((sport, None)) if enabled() else None
    if not base or not isinstance(rec, dict):
        return rec
    try:
        return view(rec, base["reads"].get(prop_key(rec)))
    except Exception:                                        # noqa: BLE001 - the line shows as it was
        STATS["errors"] += 1
        return rec


def card_body(sport, book, rid, body):
    """A line's card with the same grade and stake the board shows for it (its own record, and the other apps' rows it lists)."""
    if not enabled() or not isinstance(body, (bytes, bytearray)):
        return body
    key, src = (sport, str(book), str(rid)), (_OUT.get((sport, None)) or {}).get("src")
    kept = _CARDS.get(key)
    if kept and kept[0] is body and kept[1] is src and time.time() - kept[3] < 60:
        return kept[2]
    out = _card(sport, body)
    with _LOCK:
        _CARDS[key] = (body, src, out, time.time())
        _CARDS.move_to_end(key)
        while len(_CARDS) > CARDS_KEEP:
            _CARDS.popitem(last=False)
    return out


def _card(sport, body):
    try:
        doc = json.loads(body)
        rec = doc.get("record") if isinstance(doc, dict) else None
        if not isinstance(rec, dict) or not isinstance(rec.get("offer"), dict):
            return body
        base = _OUT.get((sport, None)) or {}
        new = view(rec, (base.get("reads") or {}).get(prop_key(rec)))
        hit = new is not rec
        if hit:
            doc["record"] = new
        for q in doc.get("books") or ():
            if not isinstance(q, dict) or "row_id" not in q:
                continue
            s = (base.get("rows") or {}).get((str(q.get("platform")), str(q.get("row_id"))))
            if s and not q.get("grade"):
                q.update({k: v for k, v in (("grade", s.get("grade")), ("p_side", s.get("p_side"))) if k in q})
                for k in ("scout_side", "side"):
                    if k in q:
                        q[k] = s.get("side")
                hit = True
        return json.dumps(doc, default=str, separators=(",", ":")).encode() if hit else body
    except Exception:                                        # noqa: BLE001 - the card opens as it was
        STATS["errors"] += 1
        return body


def receipt(sport, payload):
    """A tracked pick keeps the stake the member saw beside the model's own (units_model). Only on Grader's side."""
    if not enabled() or not isinstance(payload, dict) or not payload.get("on_side") or payload.get("scout_side") not in SIDES:
        return payload
    if _num(payload.get("units")) and payload["units"] > 0:
        return payload
    name = payload.get("grade")
    u = stake(sport, name)
    return dict(payload, units=u, units_model=payload.get("units_model") or 0.0, stake_reason=_stake_text(name, u))


def state():
    """For the admin page: is it on, how many rows it graded and how long the last copy took."""
    return {"version": VERSION, "on": enabled(), **STATS,
            "boards": {f"{s}{'/' + b if b else ''}": {"graded": v["n"], "age_s": round(time.time() - v["at"])}
                       for (s, b), v in list(_OUT.items())}}

"""EV slip eligibility: ONE count shared by the EV rows, the ready slips and manual EV generation (audit 2026-12-10).

The live audit saw three different numbers for one NBA board: the status line said "Only 1 eligible legs ... without AWPer
headshot lines", the rows listed 5 legs that beat the entry across 4 games, and a third message said 2 more games were needed
for a 6-pick entry. Each came from a different count. This module is the one count, stage by stage:

  priced     the selected app's legs with a current book price (the rows of the EV board)
  positive   of those, legs whose books' chance beats what this entry needs (positive EV)
  supported  of those, legs that can go in a slip of this app: open in the slip pool (not started, not held, graded), the app's
             standard line at the same number, price ages inside the rule the generator uses (workspace_price_slips.positive_pool)
  unique     one leg per game (and so one per player) per slip: the most picks one slip can hold = games with a supported leg
  allocated  with "No repeat props" each prop is used once across the batch: the most full slips of this size
             (with repeats allowed: the number of different slips one-leg-per-game can make, capped at MAX_SLIPS)

Counts only: nothing here picks, ranks, prices or changes a leg, and no threshold is read or set here. O(legs)."""

MAX_SLIPS = 12


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _game(x):
    return (x.get("sport"), x.get("event"))


def _counts(items, prop_of):
    games = {}
    for x in items:
        g = _game(x)
        games.setdefault(g, set()).add(prop_of(x))
    return {"legs": len(items), "games": len(games)}, sorted((len(v) for v in games.values()), reverse=True)


def max_slips_no_repeat(per_game, size):
    """The most slips of `size` legs, each leg from a different game, no leg (prop) used twice: the largest k with
    sum(min(c, k)) >= k * size over the games' leg counts c (a round-robin fill reaches it), capped at MAX_SLIPS."""
    if size <= 0 or len(per_game) < size:
        return 0
    k = min(MAX_SLIPS, sum(per_game) // size)
    while k > 0 and sum(min(c, k) for c in per_game) < k * size:
        k -= 1
    return k


def distinct_slips(per_game, size):
    """How many different slips of `size` legs, one leg per game, the legs can make (repeats across slips allowed, the same slip
    never twice): the elementary symmetric sum of the games' leg counts, capped at MAX_SLIPS."""
    if size <= 0 or len(per_game) < size:
        return 0
    e = [1] + [0] * size
    for c in per_game:
        for j in range(size, 0, -1):
            e[j] = min(MAX_SLIPS, e[j] + e[j - 1] * c)
    return min(MAX_SLIPS, e[size])


def scope(rows, supported, size, sizes=()):
    """rows: the EV board rows of the selected app in this scope (basis market, each with sport, event, ev); supported: the slip
    pool legs of that app that pass positive_pool in this scope (each with sport, event, prop). sizes: the app's verified entry
    sizes, for the largest entry that can be filled. -> the stage counts of this scope."""
    priced = [r for r in rows if r.get("basis") == "market"]
    positive = [r for r in priced if isinstance(r.get("ev"), (int, float)) and r["ev"] > 0]
    key = lambda r: (r.get("key"), r.get("side"))          # noqa: E731
    pc, _ = _counts(priced, key)
    vc, _ = _counts(positive, key)
    sc, per_game = _counts(supported, lambda l: l.get("prop") or (l.get("key"), l.get("side")))
    fits = [n for n in sizes if 2 <= n <= sc["games"]]
    return {"priced": pc, "positive": vc, "supported": sc, "max_picks": sc["games"], "size": size,
            "slips_no_repeat": max_slips_no_repeat(per_game, size), "slips_repeat": distinct_slips(per_game, size),
            "largest_n": max(fits) if fits else None}


def breakdown(rows, supported, size, sports, sizes=()):
    """{"all": scope, <sport>: scope, ...} for the sports listed (the EV page's Sport filter reads its own scope)."""
    out = {"all": scope(rows, supported, size, sizes)}
    for s in sports:
        out[s] = scope([r for r in rows if r.get("sport") == s], [l for l in supported if l.get("sport") == s], size, sizes)
    return out


def available(sc):
    """'5 legs · 4 games available' (the supported stage)."""
    s = sc["supported"]
    return f"{plural(s['legs'], 'leg')} · {plural(s['games'], 'game')} available"


def shortage(sc, size, count, no_repeat, app_label):
    """The one sentence for a batch this breakdown cannot fill, or None when the counts allow it (the slip search then speaks)."""
    s, p, v = sc["supported"], sc["priced"], sc["positive"]
    if not s["legs"]:
        if not p["legs"]:
            return f"No {app_label} leg has a current book price right now."
        if not v["legs"]:
            return f"No {app_label} leg beats this entry right now ({plural(p['legs'], 'priced leg')} checked)."
        return (f"{plural(v['legs'], 'leg')} {'beats' if v['legs'] == 1 else 'beat'} this entry, but none can go in a {app_label} slip "
                f"right now (started, held, or not on the app's standard line).")
    if s["games"] < size:
        out = (f"{available(sc)}. A {size}-pick entry needs {size} different games; "
               f"{plural(s['games'], 'game')} {'has' if s['games'] == 1 else 'have'} a qualifying leg.")
        if sc.get("largest_n"):
            out += f" The largest entry that can be filled is {sc['largest_n']}-pick."
        return out
    fill = sc["slips_no_repeat"] if no_repeat else sc["slips_repeat"]
    if fill < count:
        return (f"{available(sc)}. {fill} of {plural(count, 'slip')} can be filled at {size} picks"
                f"{' without repeat props' if no_repeat else ''}.")
    return None

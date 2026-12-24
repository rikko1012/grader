"""std-1 on the classic NBA / NFL pages (/sports?view=classic: Board, Sheets, Compare, the player page). Those pages read the sports
service's own snapshot, so the letters there are the model's before the board's standard-line and payout rules. The same functions decide
(grade_every.for_slips, standard_line); this only says it beside each quote and leaves q["x"] as it is, because the main board reads that:
  q["std"] = {"n": 6.5}   another line than the prop's standard one: no letter there, "Standard line 6.5"
  q["std"] = {"g": "C"}   this side pays less than a standard pick: the letter that counts it
Nothing on a quote whose letter stands. SCOUT_STD_LINE=0 / SCOUT_LETTER_PAYS=0 on this service: no quote carries it."""
import sys

import grade_every

ORDINARY = (None, "", "standard", "balanced", "main")


def _rec(league, q):
    """One compact quote (snapshots.compact_quote) in the main board's row shape (workspace_sports)."""
    x, v, o, app = q.get("x") or {}, q.get("v"), q.get("o") or [0, 0], q.get("p")
    pick = app in ("prizepicks", "underdog")
    kind = ("standard" if v in ORDINARY or v == "ladder_rung" and pick else "alternate" if v == "ladder_rung"
            else "over only" if v == "one_sided" else str(v).replace("_", " "))

    def side(i):
        m, d, k = ((q.get(name) or [None, None])[i] for name in ("m", "d", "k"))
        out = {"offered": bool(o[i]), "payout": m if pick or d is None else d, "price": d}
        bid_ask = q.get("k") or [None, None]
        ask = bid_ask[1] if i == 0 else None if bid_ask[0] is None else 1 - bid_ask[0]
        return dict(out, ask=ask) if o[i] and ask is not None else out
    ca, lr = q.get("ca") or {}, q.get("lr") or {}
    p = next((n for n in (x.get("pd"), x.get("pl")) if isinstance(n, (int, float))), None)
    sc = {"side": x.get("ln"), "p_side": p, "grade": x.get("gr") or "Lean", "units": None, "hold": x.get("b"),
          "p_over": ca.get("po", lr.get("po")), "p_under": ca.get("pu", lr.get("pu"))}
    if p is not None:                                    # the chance the row prints is the one its letter was made from
        sc.update(p_over=p if x["ln"] == "over" else 1 - p, p_under=1 - p if x["ln"] == "over" else p)
    return {"sport": league, "event": {"id": "e"}, "player": {"key": "p"}, "market": {"stat": "s", "period": "full_game", "line_type": kind},
            "offer": {"platform": app, "line": q.get("l"), "over": side(0), "under": side(1)}, "scout": sc}


def marks(league, quotes):
    """[None or the mark] for one prop's compact quotes, every app's together."""
    if not any((q.get("x") or {}).get("ln") and not q["x"].get("b") for q in quotes):
        return [None] * len(quotes)
    recs = [_rec(league, q) for q in quotes]
    out = []
    for q, was, now in zip(quotes, recs, grade_every.for_slips(league, recs)):
        sc, x = now["scout"], q.get("x") or {}
        out.append(None if now is was or x.get("b") or not x.get("ln") else {"n": sc["std"]["line"]} if sc.get("std")
                   else {"g": sc["grade"]} if x.get("gr") and sc.get("grade") != x["gr"] else None)
    return out


def stamp(league, quotes, compact=None, beside=()):
    """quotes: the dicts that get q["std"] (compact ones, or raw ones with compact = snapshots.compact_quote); beside: compact quotes of
    the same prop that only help to name its standard line. Never breaks a build: on an error the quotes stay as they are."""
    try:
        for q, m in zip(quotes, marks(league, [compact(q) if compact else q for q in quotes] + list(beside))):
            q.pop("std", None)
            if m:
                q["std"] = m
    except Exception as e:                               # noqa: BLE001
        sys.stderr.write(f"  std_lines: {type(e).__name__}: {str(e)[:160]}\n")

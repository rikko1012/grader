"""Load fixture for combined-1204 FIX 4 (owner: 700 members at once, every server change load-tested): full-slate NBA / NFL
boards and soccer / tennis expansion boards whose rows carry the held / withheld / one-sided / elig cases the change touches.
LABELLED TEST FIXTURES, no network, no production data. Tree-agnostic on purpose: it imports only helpers that exist on
origin/main eba4d813 too, so the same file times main and the branch on the same rows (a quote's x.wh mark is simply ignored
by main's hub, which prints the chance).

NBA / NFL (stub sports service, tests/workspace_other_fixture.Sports) - one market per player, 3 books at 2-3 lines, kind = i % 8:
  0 unheld, sided                      4 one-sided unheld (Over only, model Under: os-3 fact)
  1 ue-1204 hold on every quote, wh    5 sg-1 hold without the mark (main's hold, chance printed)
  2 rg-1203 role hold on ONE book, wh  6 unheld cf-2 lean
    (the sibling books' card ladders drop the rung)
  3 cap-3 hold on PrizePicks only, wh, 7 av-1 ruled out, every quote, wh
    one-sided Over, model Under
Every player has a player file with forecasts + a distribution (bins) + a ladder over the quoted lines and two unquoted rungs.

Soccer / tennis (expansion board doc, workspace_sports.call patched) - kind = i % 8: unheld letter, zero-game Lean (elig-1s/1d),
elig-1 held Lean, hc-1 held Lean, failed-tier carried A+ (elig-1f), passed thin tier (elig-1p), failed component model (elig-1c),
one-sided Underdog higher-only line with the model on Under (os-3)."""
import copy
import hashlib
import json
from datetime import timedelta

from tests.workspace_other_fixture import event, forecast, games, iso, market, quote, soon

NBA_STATS = ("points", "rebounds", "assists", "threes")
NFL_STATS = ("pass_yds", "rush_yds", "receptions", "rec_yds")
UE = {"b": "unsupported", "t": "Held: the model rates this player outside the range it was tested on", "v": "ue-1204", "wh": "cw-1204"}
ROLE = {"b": "role_low", "t": "Held: the line is more than double the projection", "v": "rg-1203", "wh": "cw-1204b"}
CAP = {"b": "cap", "t": "Held: priced far from even", "v": "cap-3", "wh": "cw-1204b"}
SG = {"b": "ratio_low", "t": "Held: projection is under 25% of the line", "v": "sg-1"}
AV = {"b": "av_out", "t": "Held: ruled out", "v": "av-1", "wh": "cw-1204b"}
LEAN = {"v": "cf-2", "ln": "over", "pl": 0.58, "gr": "B", "e": 3.1, "g": 3.1, "c": 3, "cw": [], "s": 3.0}


def _fid(lg, i, k):
    return "fc-%s%016x" % ("a" if lg == "nba" else "b", i * 4 + k)


def sports_board(lg, n):
    """(board doc, board view, {pid: player file}, {pid: history}) for one league; n markets over 12 games."""
    s = soon(3 if lg == "nba" else 26)
    stats = NBA_STATS if lg == "nba" else NFL_STATS
    events, markets, fc, view, players, hist = {}, [], {}, {}, {}, {}
    for i in range(n):
        g, kind = i % 12, i % 8
        eid = f"{lg}:espn:L{g}"
        home, away = f"H{g:02d}", f"A{g:02d}"
        events[eid] = event(home, away, s + timedelta(minutes=30 * g), lg)
        team = home if i % 2 else away
        pid = f"{lg}:player:espn:L{i}"
        st = stats[i % len(stats)]
        base = 20.5 + (i % 9) if lg == "nba" else (40.5 + (i % 30) * 5)
        alt = base + (1.0 if lg == "nba" else 10.0)
        po = round(0.40 + (i % 11) * 0.02, 4)
        mu = base + (po - 0.5) * 10
        ids = [_fid(lg, i, k) for k in range(3)]
        for k, ln in enumerate((base, base, alt)):
            p = po if k < 2 else round(po - 0.08, 4)
            fc[ids[k]] = forecast(p, round(1 - p, 4), mu, line=ln, iv=[mu * 0.6, mu * 1.4])
        xs = [None, None, None]
        o = [(1, 1), (1, 1), (1, 1)]
        if kind == 1:
            xs = [dict(UE)] * 3
        elif kind == 2:
            xs = [None, None, dict(ROLE)]
        elif kind == 3:
            xs, o = [dict(CAP), None, None], [(1, 0), (1, 1), (1, 1)]
            for f in ids:
                fc[f].update(po=0.31, pu=0.69)
        elif kind == 4:
            o = [(1, 0), (1, 0), (1, 1)]
            for f in ids:
                fc[f].update(po=0.36, pu=0.64)
        elif kind == 5:
            xs = [dict(SG), None, None]
        elif kind == 6:
            xs = [dict(LEAN), dict(LEAN), None]
        elif kind == 7:
            xs = [dict(AV)] * 3
        qs = []
        for k, (bk, ln) in enumerate((("prizepicks", base), ("underdog", base), ("betrivers", alt))):
            kw = {"x": copy.deepcopy(xs[k])} if xs[k] else {}
            if bk == "underdog":
                kw["mult"] = [1.0, 1.0]
            if bk == "betrivers":
                kw["decimal"] = [1.87, 1.95]
            qs.append(quote(bk, f"{bk[:2]}:L{lg}{i}", ln, ids[k], over=o[k][0], under=o[k][1], **kw))
        m = market(lg, eid, pid, f"{lg.upper()} Player {i:04d}", "G" if lg == "nba" else "WR", team, f"{lg}:team:espn:{team}", st, qs)
        markets.append(m)
        view[m["k"]] = {"lines": {str(base): [5, 5, 0, 10, 3, 2, 0, 5], str(alt): [4, 6, 0, 10, 2, 3, 0, 5]}, "played": 12,
                        "seasons10": [2027], "from10": iso(s), "to10": iso(s), "sd10": 4.0}
        rungs = sorted({base - 2, base, alt, alt + 2})
        lad = [{"line": ln, "p_over": round(max(0.02, po - (ln - base) * 0.04), 6),
                "p_under": round(1 - max(0.02, po - (ln - base) * 0.04), 6), "p_push": 0.0} for ln in rungs]
        bins = [[mu - 10 + j, mu - 9 + j, 0.05] for j in range(20)]
        players[pid] = {"version": "ui-snap-1", "player_id": pid, "player": m["n"], "position": m["pos"], "status": "active",
                        "team": {"abbr": team}, "injury": None, "next_event": {"event_id": eid, "home": bool(i % 2), "opponent": {"abbr": home}},
                        "markets": [{"stat": st, "scope": "full_game", "quotes": [], "alternates": [], "kalshi": []}],
                        "forecasts": {f: {"line": fc[f]["ln"], "projection_mean": mu, "forecast_at": fc[f]["at"], "model_version": "sm-1",
                                          "reason_codes": [], "detail": {"interval": [mu * 0.6, mu * 1.4], "median": mu}} for f in ids},
                        "forecast_detail": {f: {"pmf": {"bins": bins}, "ladder": lad} for f in ids},
                        "factors": {"stats": [], "context": [], "engine": None}}
        hist[pid] = games(st, [base - 3 + (j % 7) for j in range(12)])
    doc = {"version": "ui-snap-1", "league": lg, "built_at": iso(soon(0)), "as_of": iso(soon(0)), "part": "primary", "secondary_markets": 0,
           "stats": {k: k.replace("_", " ").title() for k in stats}, "models": [], "events": events, "injuries": {}, "markets": markets, "fc": fc}
    return (doc, {"version": "ui-snap-1", "league": lg, "part": "view", "rule": "bv-1", "rows": view}), players, hist


ELIG = {  # forecast fields per kind (the expansion worker's own field names, as tests/test_expansion_elig_1204_web.py uses them)
    0: dict(grade="A", sample=20),
    1: dict(grade="Lean", sample=0, lean_cap={"version": "thin-3-lean-cap", "model_letter": "A"},
            thin_model={"version": "thin-1", "games": 0, "tier": "passed"}, stake_tier="passed"),
    2: dict(grade="Lean", sample=0, lean_cap={"version": "elig-1", "model_letter": "A+"},
            thin_model={"version": "thin-t2", "games": 0, "tier": "failed"}, stake_tier="failed"),
    3: dict(grade="Lean", sample=2, lean_cap={"version": "hc-1", "model_letter": "A+"},
            thin_model={"version": "thin-t2", "games": 2, "tier": "failed"}, stake_tier="failed"),
    4: dict(grade="A+", sample=3, thin_model={"version": "thin-t2", "games": 3, "tier": "failed"}, stake_tier="failed"),
    5: dict(grade="A-", sample=3, thin_model={"version": "thin-1", "games": 3, "tier": "passed"}, stake_tier="passed"),
    6: dict(grade="A+", sample=9, component_model="fantasy_goalie", stake_tier="failed"),
    7: dict(grade="Lean", sample=20, side="over", p_over=0.1183653, p_under=0.8816347, p_side=0.1183653),   # graded on the offered side
}


def _fkey(o):
    return hashlib.sha256(json.dumps([o[k] for k in ("sport", "platform", "offer_id", "revision")], separators=(",", ":")).encode()).hexdigest()


def expansion_doc(sport, n, key):
    """The expansion board doc with n offers (key = workspace_expansion._key, passed in so this module never imports it)."""
    from tests.test_expansion_main_board import forecast_fixture, source
    doc = source(sport)
    tmpl, research = doc["offers"][0], doc["research"][key(doc["offers"][0])]
    offers, res, fcs = [], {}, {}
    for i in range(n):
        kind = i % 8
        o = dict(tmpl, offer_id=f"x{sport[:2]}{i:05d}", player_id=f"{sport}-p{i}", player=f"{sport.title()} Player {i:04d}",
                 event_id=f"{sport}-e{i % 20}", line=1.5 + (i % 4), revision=f"rev{i}",
                 sides={"over": {}} if kind == 7 else {"over": {}, "under": {}},
                 platform="underdog" if kind == 7 else tmpl["platform"])      # Underdog higher-only (PP standard = both sides)
        r = copy.deepcopy(research)
        r["identity"] = dict(r["identity"], event_id=f"{sport}:event:{i % 20}", player_id=f"{sport}:player:{i}")
        f = forecast_fixture(o, r)
        f.update(units=0.0, **ELIG[kind])
        f["id"] = f"saved-{sport}-{i}"
        offers.append(o)
        res[key(o)] = r
        fcs[_fkey(o)] = f
    doc.update(offers=offers, research=res, forecasts=fcs)
    return doc


def withheld_count(records):
    return sum(1 for r in records if (r.get("scout") or {}).get("chance_withheld"))


def chance_leaks(records):
    """Withheld records that still print a chance (must be 0 on the branch)."""
    return sum(1 for r in records if (r.get("scout") or {}).get("chance_withheld")
               and any((r["scout"].get(k) is not None) for k in ("p_side", "p_over", "p_under")))


def one_sided_facts(records):
    return sum(1 for r in records if ((r.get("scout") or {}).get("offer_fact") or {}).get("kind") == "model_side_not_offered")

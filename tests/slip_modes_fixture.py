"""Made-up pair rows and legs for the bm-1 tests (slip_modes.py). Every number here is invented for tests: this is never the real
slip_correlation.json at the repo root, which only the correlation study writes."""
from datetime import datetime, timedelta, timezone

import slip_quality as sq

NOW = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)


def pair(sport, rel, a, b, sides="same", period="full_game", lift=0.14, rho=0.3, **kw):
    end = lambda e: {"stat": e[0], "role": e[1]} if isinstance(e, tuple) else {"stat": e, "role": None}   # noqa: E731
    return {"sport": sport, "rel": rel, "a": end(a), "b": end(b), "period": period, "sides": sides, "rho": rho if lift > 0 else -rho, "lift": lift,
            "n_games": 800, "holdout_lift": lift * 0.8, "holdout_ci": sorted([lift * 0.4, lift * 1.2]), **kw}


def table_doc(extra=()):
    return {"version": "corr-test", "as_of": "2026-12-17", "pairs": [
        pair("nfl", "team", ("pass_yds", "QB"), ("rec_yds", "WR"), lift=0.2),
        pair("nfl", "team", ("pass_yds", "QB"), ("rec_yds", "TE"), lift=0.12),
        pair("nfl", "team", ("pass_cmp", "QB"), ("rec", None), lift=0.15),
        pair("nfl", "team", ("pass_att", "QB"), ("targets", None), lift=0.1),
        pair("nfl", "opp", ("pass_yds", "QB"), ("pass_yds", "QB"), lift=0.08),
        pair("nfl", "team", ("pass_att", "QB"), ("rush_att", "RB"), sides="opposite", lift=0.09),
        pair("nfl", "opp", ("rush_att", "RB"), ("rush_att", "RB"), sides="opposite", rho=0.15),
        pair("nba", "opp", "points", "points", lift=0.06),
        pair("nba", "team", "assists", "threes", lift=0.07),
        pair("cs2", "team", "kills", "kills", period="maps12", lift=0.11),
        pair("cs2", "opp", "kills", "kills", period="maps12", lift=0.06, rho=0.18),
        pair("nhl", "team", "shots", "shots", rho=0.08),
        *extra]}


def leg(pid, sport="nfl", event="e1", team="AAA", stat="pass_yds", role="QB", side="over", p=0.62, book="underdog", period="full_game", line=50.5,
        line_type="standard", start_h=4.0, label=None, rid=None, awper_hs=False):
    """One pool leg in slip_quality.make_leg's shape."""
    rid = rid or f"{pid}-{stat}-{line}"
    return {"key": sq.leg_key(book, rid, side), "sport": sport, "book": book, "row_id": rid, "side": side, "line": line, "line_type": line_type, "event": event,
            "event_label": label or f"{event} game", "start": (NOW + timedelta(hours=start_h)).isoformat(timespec="seconds"), "player": f"P {pid}", "pkey": pid,
            "nick": f"P {pid}", "team": team, "role": role, "stat": stat, "stat_label": stat.replace("_", " ").capitalize(), "period": period, "period_label": "Full game",
            "p": p, "p_push": 0.0, "rank_p": p, "band": None, "research": sport in sq.RESEARCH_SPORTS, "model_staked": True, "grade": "B", "multiplier": 1.0,
            "model_version": "t", "prop": (sport, event, pid, stat, period), "revision": "r1", "read_rev": "q1", "projection": line + 5, "awper_hs": awper_hs}


def ranked(legs):
    legs = sorted((dict(l) for l in legs), key=sq.order_key)
    seen = {}
    for l in legs:
        seen[l["book"]] = seen.get(l["book"], 0) + 1
        l["rank"] = seen[l["book"]]
    return legs


def opts(mode, **kw):
    return dict({"platform": "underdog", "entry_type": "standard", "count": 4, "size": 2, "sports": ("nfl",), "mix": "any", "same_match": mode in ("corr", "game"),
                 "no_repeat": False, "lines": "no_goblins", "side": "any", "awp_hs": "out", "stats": (), "exclude": (), "mode": mode}, **kw)

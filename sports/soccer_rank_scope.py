"""A closed, result-free roster correction for the soccer Auto-build record.

Before soccer-subvoid-1220 some appeared-as-substitute picks were settled.
They stay in the historical record. They do not describe the chance of winning
a full-game, start-required leg today. Use affirmative evidence only and apply
it AFTER the record selected one receipt per player prop. A missing role,
unconfirmed kickoff, different rules, or newer result remains untouched.

Rebuild the pinned archive with scripts/build_soccer_rank_roles_1229.py.
No match pages, scores, projections, prices or pick IDs in this archive.
"""
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from .contracts import parse_utc
from .soccer_subvoid import SUBVOID_PLATFORMS

VERSION = "soccer-starter-1229"
ARCHIVE = Path(__file__).with_name("soccer_starter_roles_1229.jsonl")
SHA256 = "eecaf5797577c617c70bf7d4c0d0aec182bba841ef531e8c381971aa58be06be"
MODELS = frozenset(("expansion-count-predictive-v1.1", "expansion-components-v1"))


def enabled(sport):
    return (sport == "soccer" and os.getenv("SOCCER_STARTER_RANK_1229", "1") == "1"
            and os.getenv("SOCCER_SUBVOID_1220", "1") != "0")


@lru_cache(maxsize=1)
def archive():
    try:
        with ARCHIVE.open("r", encoding="ascii") as f:
            text = f.read(65537)
        if len(text) > 65536 or hashlib.sha256(text.encode("ascii")).hexdigest() != SHA256:
            return {}
        games = {}
        for line in text.splitlines():
            comp, event, start, checked, home, away = json.loads(line)
            used = frozenset("soccer:player:espn:" + p for team in (home, away) for p in team[2])
            games[f"soccer:espn:{comp}:{event}:{event}"] = (comp, parse_utc(start), parse_utc(checked), used)
        return games
    except (OSError, ValueError, TypeError):
        return {}


def confirmed(c, proof, key, pick, outcome, review_row=None):
    """One indexed lookup for a selected, settled player with an explicit
    nonstart. The rollback reader without reviews_forecast pins the exact
    review row in its usual single scan instead of scanning again per pick.
    """
    comp, start, checked, _ = proof
    event, player, stat, scope = key
    if scope != "full_game":
        return False
    by_id = isinstance(pick["id"], str)
    selector = "f.id" if by_id else "f.rowid"
    if review_row is None:
        latest = "(SELECT max(x.rowid) FROM reviews x WHERE x.forecast_id=f.id)"
        args = (pick["id"],)
    else:
        latest = "?"
        args = (review_row, pick["id"])
    row = c.execute(f"SELECT f.id,f.payload,r.payload FROM forecasts f JOIN reviews r ON r.rowid={latest} "
                    f"AND r.forecast_id=f.id WHERE {selector}=?", args).fetchone()
    if row is None:
        return False
    try:
        fid, f, r = row[0], json.loads(row[1]), json.loads(row[2])
        ident = f["identity"]
        return (fid == f["id"] == r["forecast_id"] and f["sport"] == "soccer"
                and (ident["competition"], ident["event_id"], ident["player_id"]) == (comp, event, player)
                and f["scope"] == scope and f["stat"] == stat and f["history_scope"] == "regulation"
                and f.get("settlement_scope") in (None, "regulation")
                and f.get("settle_scopes") in (None, ["regulation"])
                and f["platform"] in SUBVOID_PLATFORMS and f["grade_policy"] == "gp-3"
                and f["model_version"] in MODELS and bool(f["offer_id"]) and bool(f["offer_revision"])
                and f["side"] == pick["side"] and f["grade"] == pick["grade"] and f["p_side"] == pick["p"]
                and parse_utc(f["start"]) == start and parse_utc(f["made_at"]) < start
                and start < parse_utc(r["known_at"]) <= checked and r["outcome"] == outcome
                and not r.get("void_rule") and not r.get("supersedes") and r.get("participation") in (None, ["played"]))
    except (TypeError, KeyError, IndexError, ValueError, AttributeError, OverflowError):
        return False


def ranking(doc, removed, tally):
    """Remove directly from the original bands. No change to quotes or raw historical results."""
    if not removed:
        return doc
    n = sum(x[k] for x in removed.values() for k in ("wins", "losses", "pushes"))
    if not n:
        return doc
    adjusted = []
    for band in doc["bands"]:
        name = band["name"]
        old = removed[name]
        counts = {k: band[k] - old[k] for k in ("wins", "losses", "pushes")}
        decisions = counts["wins"] + counts["losses"]
        p = round((tally[name]["_p"] - old["_p"]) / decisions, 4) if decisions else None
        adjusted.append(dict(name=name, printed=p, **counts))
    return dict(doc, ranking_bands=adjusted, ranking_scope=dict(
        version=VERSION, basis="unique_prop", excluded_nonstarters=n, games_verified=len(archive())))

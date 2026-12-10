"""Which provider supplies which book, and the health probes for books whose own feeds refuse this server.

ROUTES: book -> providers that can supply it (a book may come from its own public feed AND the documented feed; both
are stored with their provider, and comparisons count a book once - its most recently seen two-sided price).
BLOCKED: books whose public sites answered our plain, honestly identified request with a refusal (2026-10-23, Ohio
server). They are probed once per PROBE_EVERY_H with ONE such request so the health table shows a dated, real result;
a refusal is never worked around (no browser, no disguised client, no proxy). Their prices come from The Odds API.
"""
from .. import net
from .base import FetchResult
from .betrivers import BetRivers
from .fanduel import FanDuel
from .oddspapi import OddsPapi
from .bovada import Bovada
from .unibet_au import UnibetAU
from .pointsbet_au import PointsBetAU
from . import hardrock

# The Odds API is NOT here: it is polled once, by the canonical path sports/books/sources.oddsapi_ingest (credit
# ledger, resolved events / players -> sc-1 offers "oddsapi:<book>"). theoddsapi.py stays as a parser only.
PROVIDERS = {"fanduel": FanDuel(), "betrivers": BetRivers(), "oddspapi": OddsPapi(), "bovada": Bovada(),
             "unibet_au": UnibetAU(), "pointsbet_au": PointsBetAU()}
BOOKS = ("draftkings", "fanduel", "betmgm", "caesars", "betrivers", "bovada", "unibet_au", "pointsbet_au")
ROUTES = {"draftkings": ("oddspapi",), "fanduel": ("fanduel", "oddspapi"), "betmgm": ("oddspapi",),
          "caesars": ("oddspapi",), "betrivers": ("betrivers", "oddspapi"), "bovada": ("bovada",)}
ROUTES.update(unibet_au=("unibet_au",), pointsbet_au=("pointsbet_au",))
# Hard Rock Bet (more-books-1209): registered only with SPORTS_HARDROCK=1 (default OFF since hardrock-1210 - its API refused
# the Render service with HTTP 403; read at import, the worker's start), so with it unset PROVIDERS / BOOKS / ROUTES - and
# every health / ops table built from them - are exactly main's and the worker sends Hard Rock no request.
if hardrock.enabled():
    PROVIDERS["hardrockbet"] = hardrock.HardRock()
    BOOKS += ("hardrockbet",)
    ROUTES["hardrockbet"] = ("hardrockbet",)
PROBE_EVERY_H = 6
BLOCKED = {
    "draftkings": "https://sportsbook-nash.draftkings.com/api/sportscontent/dkusoh/v1/leagues/42648",
    "betmgm": "https://www.oh.betmgm.com/en/api/clientconfig",
    "caesars": ("https://api.americanwagering.com/regions/us/locations/oh/brands/czr/sb/v3/sports/basketball/events/"
                "schedule?competitionIds=5806c896-4eec-4de1-874f-afed93114b8c"),
}


def probe(book):
    """One plain request to a blocked book's public endpoint -> FetchResult (blocked=True on 401 / 403)."""
    res = FetchResult(requests=1)
    try:
        r = net.get(BLOCKED[book], headers={"Accept": "application/json"}, tries=1)
        res.http_status = r.status_code
    except net.HttpError as e:
        res.http_status, res.error, res.blocked = e.status, f"direct feed refused: {e}", e.status in (401, 403)
        res.not_before = e.not_before_iso
    return res

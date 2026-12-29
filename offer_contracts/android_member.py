"""Native Android presentation only. Never change a shared result or its proof.

Use the declared transfer fields of the server's own JSON encoders. Do not
materialize another board tree. A shell marker never authenticates a request.
"""
import re


def native(headers):
    return "PropGraderAndroid/1.1" in ((headers or {}).get("User-Agent") or "").split()


# The main board, sports tabs and price inventories have no handoff. Their
# has_entry_link metadata only reports availability. Both buttons additionally
# require /me's book_links, and the book-line endpoint enforces the gate again.
_AUTH = frozenset(("me", "token"))
_ORDERS = frozenset(("recheck", "track", "generate", "generate-view", "auto-slips",
                     "ev-slips", "market-slips", "slip-advice", "slip_log", "validate"))
_CLASSIC = frozenset(("/api/board", "/api/lol/board", "/api/grade", "/api/line_check",
                      "/api/search", "/api/match_compare"))
# JSON strings cannot include a bare quote. Anchoring keys to both unescaped
# quotes keeps quoted text in player notes, citations and copy_text intact.
_TEXT = rb'"[^"\\]*(?:\\.[^"\\]*)*"'
_FLAGS = re.compile(rb'("(?:pp_open_link|book_links)"\s*:\s*)true')
_LINE = re.compile(rb'("(?:ud_app_link|pp_projection_id|pp_url|pp_link|pp_reason|open_url|tail_url|entry_url|entry_link|book_url|transfer_url)"\s*:\s*)' + _TEXT)
_CARD = re.compile(rb'("(?:link|url)"\s*:\s*)' + _TEXT)
_MARKET = re.compile(rb'("url"\s*:\s*)"https://(?:[\w-]+\.)*(?:thunderpick\.io|polymarket\.com|kalshi\.com)/[^"\\]*"')
# run_check's open = {url,label,legs?} and research_room's tail = {url,n,until}
# are flat, with a possible array of URL strings. Keep numerical opening prices.
_ENTRY = re.compile(rb'("(?:open|tail)"\s*:\s*)\{(?:[^"{}]|' + _TEXT + rb')*\}')
_LEGS = re.compile(rb'("(?:legs_open|ud_legs)"\s*:\s*)\[(?:[^"\[\]]|' + _TEXT + rb')*\]')
_ACTION = re.compile(rb'("action"\s*:\s*)"(?:transfer|open-entry|open-line|auto-open|open-generated)"')


def response(path, data):
    """Run before ETag/compression. Substitutions never edit the shared bytes."""
    path = path.partition("?")[0].partition(";")[0]
    if path != "/auth/me" and not path.startswith(("/api/", "/preview/workspace/api/")):
        return data
    route = path.rsplit("/", 1)[-1]
    if route in _AUTH:
        return _FLAGS.sub(rb'\1false', data)
    if path in _CLASSIC:
        return _LINE.sub(rb'\1null', data)
    if route in ("card-lines", "book-line"):
        return _CARD.sub(rb'\1null', data)
    if route in ("moneylines", "moneyline-games", "game-books"):
        return _MARKET.sub(rb'\1null', data)
    if route not in _ORDERS and route not in ("onetime-room", "onetime-drafts") and not path.startswith("/api/slip_studio/"):
        return data
    # Generated and EV research normally contain no such fields. The actual
    # entry action is offered only after a fresh recheck of the selected legs.
    data = _FLAGS.sub(rb'\1false', data)
    data = _LINE.sub(rb'\1null', data)
    data = _LEGS.sub(rb'\1null', data)
    data = _ACTION.sub(rb'\1null', data)
    return _ENTRY.sub(lambda m: m[1] + b"null" if b'"url"' in m[0] else m[0], data)

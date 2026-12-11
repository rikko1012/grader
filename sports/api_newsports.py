"""Member routes of the hidden new sports (ns-member-1). Thin: every answer is read from the persisted snapshot or the
append-only settlement receipts by sports/new_sports/member.py; no request builds, fits or forecasts anything.
Registered in sports/web.py ROUTES only while member.routes_on() (all switches off: these paths are unknown routes)."""
from .new_sports import member


def _root():
    return member._default_root()


def _sport(req):
    s = req.query.get("sport")
    return s if isinstance(s, str) else ""


def board(req):
    return member.board(_root(), _sport(req))


def validate(req):
    return member.validate(_root(), _sport(req), req.query)


def settle(req):
    return member.settle_route(_root(), _sport(req), req.query)

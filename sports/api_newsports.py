"""Member routes of the hidden new sports (ns-member-1). Thin: every answer is read from the persisted snapshot or the
append-only settlement receipts by sports/new_sports/member.py; no request builds, fits or forecasts anything.
Registered in sports/web.py ROUTES only while member.routes_on() (all switches off: these paths are unknown routes)."""
import hashlib

from .new_sports import member


def _root():
    return member._default_root()


def _sport(req):
    s = req.query.get("sport")
    return s if isinstance(s, str) else ""


def board(req):
    sport = _sport(req)
    answer = member.board(_root(), sport)
    answer = _with_alternates(req, sport, answer)
    from .books.supplemental_leagues import leagues, panel       # all-props-1222: NHL, MLB, WNBA and the two college sports
    if (sport in leagues() and req.query.get("supplemental") == "1" and answer[0] == 200
            and isinstance(answer[1], bytes) and answer[1].startswith(b'{"') and answer[1].endswith(b"}")):
        try:
            # The member snapshot is an immutable, already encoded object.
            # Keep its cache and all grading / validation fields untouched.
            quotes = panel(sport)
            if quotes:
                return 200, b"".join((memoryview(answer[1])[:-1], b',"supplemental_books":', quotes, b"}"))
        except Exception:
            pass  # Optional comparison evidence never disables the primary board.
    return answer


def _with_alternates(req, sport, answer):
    """every-line-1223: PrizePicks' goblins and demons beside the board, for a caller that asks (?alternates=1)."""
    if (req.query.get("alternates") != "1" or answer[0] != 200 or not isinstance(answer[1], bytes)
            or not answer[1].startswith(b'{"') or not answer[1].endswith(b"}")):
        return answer
    from scout_flags import pp_all_lines
    from .new_sports import alternates
    if not pp_all_lines.on():
        return answer
    try:
        lines = alternates.panel(_root(), sport)
    except Exception:
        lines = None                                    # the standard board never waits for them
    # stamp: what this answer holds, so the caller knows an unchanged board without reading it again
    h = hashlib.blake2b(answer[1], digest_size=12)
    h.update(lines or b"")
    return 200, b"".join((memoryview(answer[1])[:-1], *((b',"alternates":', lines) if lines else ()),
                          b',"stamp":"', h.hexdigest().encode(), b'"}'))


def validate(req):
    return member.validate(_root(), _sport(req), req.query)


def settle(req):
    return member.settle_route(_root(), _sport(req), req.query)

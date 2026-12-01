"""The card route (/api/grade) in the owner's smoke-test namespace (smoke_ns, 2026-12-01): a card built for X-Load-Test (admin
token) + X-Test-Member is its own build and is never written to the pick log (the store the record, cohorts, content book and post
drafts read); a member's card right after is built and logged as before, and a plain load test still logs with its test flag."""
import picklog
import server
from tests.test_audit13_site import get, site  # noqa: F401  (site is a fixture)
from tests.test_audit_load_security import card  # noqa: F401  (fixture: stub grade, counted)

TOKEN = "T" * 40
Q = "/api/grade?player=s0und&line=36.5&prop=kills&maps=12"


def test_card_in_the_namespace_is_never_logged_and_never_the_members_build(card, site):
    site.setattr(server, "ADMIN_TOKEN", TOKEN)
    logs = []
    site.setattr(picklog, "log_async", lambda res, v, test=False: logs.append(test))
    h = get(Q, headers={"X-Load-Test": TOKEN, "X-Test-Member": "smoke1"})
    assert h.code == 200 and dict(h.sent).get("X-Test-Namespace") == "1"
    assert logs == [] and len(card) == 1                             # graded, not logged
    h = get(Q)                                                        # a member right after: a build of its own, logged
    assert h.code == 200 and len(card) == 2 and logs == [False] and dict(h.sent).get("X-Test-Namespace") is None
    h = get(Q, headers={"X-Load-Test": TOKEN, "X-Test-Member": "smoke1"})
    assert h.code == 200 and len(card) == 2 and logs == [False]       # the test's own cached card, still nothing logged
    h = get(Q.replace("36.5", "35.5"), headers={"X-Load-Test": TOKEN})
    assert h.code == 200 and logs == [False, True]                    # a plain load test: logged with its test flag, as before

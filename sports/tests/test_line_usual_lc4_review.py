"""lc-4 final review probe (owner 2026-11-29 item 1): an under-only standard Underdog closing counts with its side recorded;
Underdog alternate one-sided, PrizePicks goblin / demon and promotional lines stay excluded."""
from sports import line_vs_usual as lvu, store
from sports.contracts import SideQuote
from sports.tests import helpers as h
from sports.tests.test_line_vs_usual import NOW, _t


def test_review_alternates_goblin_demon_promo_stay_out_and_an_under_only_closing_records_its_side():
    con = store.connect()
    st = _t("2026-11-01T23:00:00Z", 96)
    eid = "nba:espn:pr1"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
    one = (SideQuote("over", False), SideQuote("under", True))
    for oid, plat, var, ex, promo in (("ud:u", "underdog", "one_sided", (("line_type", "balanced"),), False),
                                      ("ud:w", "underdog", "one_sided", (("line_type", "alternate"),), False),
                                      ("pp:g", "prizepicks", "goblin", (), False),
                                      ("pp:d", "prizepicks", "demon", (), False),
                                      ("ud:p", "underdog", "balanced", (), True)):
        store.put(con, h.offer(oid=oid, platform=plat, variant=var, line=20.5, event_id=eid, observed_at=_t(st, -3),
                               sides=one, extras=ex, promotional=promo))
    con.commit()
    lvu.fill("nba", now=NOW, scon=con)
    lc = lvu.connect()
    got = {r[0]: r[1] for r in lc.execute("SELECT offer_id, sides_available FROM closings")}
    miss = {r[0]: r[1] for r in lc.execute("SELECT offer_id, reason FROM closings_miss")}
    assert got == {"ud:u": "under"}, got
    assert set(miss) == {"ud:w", "pp:g", "pp:d", "ud:p"} and set(miss.values()) == {"alternate"}, miss
    lc.close(); con.close()

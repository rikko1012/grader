"""po-1204 (repair R3): a sportsbook quote Sports held for a too-old price (q.x b "price_old") reaches the hub record as a
plain fact - no side, letter, stake or p_side, short "Price too old" - exactly like the other held rows."""
import workspace_sports as ws

TEXT = "Held: this price was last checked more than 30 minutes ago"


def _rec(x, p="fanduel", lg="nfl"):
    q = {"p": p, "r": "offer:fd1", "l": 7.5, "o": [1, 1], "d": [2.10, 1.684932], "f": "f1", "t": "2026-12-04T01:27:34Z", "x": x}
    m = {"k": "nfl:e1|p1|rec|full_game", "e": "nfl:e1", "pid": "p1", "n": "CeeDee Lamb", "st": "rec", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": 0.3367, "pu": 0.6633, "pp": 0, "mu": 6.92}}}
    return ws.record_of(lg, doc, m, q, {})


def test_price_age_hold_reaches_the_hub_with_no_letter_or_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    rec, x = _rec({"b": "price_old", "t": TEXT, "v": "po-1204"})
    s = rec["scout"]
    assert s["side"] is None and s["grade"] is None and s["p_side"] is None and s["units"] is None and x["lean"] is None
    assert s["hold"] == {"label": ws.HOLD_LABEL, "reason": TEXT, "short": "Price too old"}
    assert x["hv"] == "po-1204"
    for bad in ("may ", "might", "unsure", "unconfirmed", "updating", "doubtful", "no bet"):
        assert bad not in (s["hold"]["reason"] + s["hold"]["short"]).lower(), bad


def test_same_quote_unheld_keeps_its_letter_and_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    rec, x = _rec({"v": "cf-2", "ln": "under", "gr": "A", "gp": "sports-gp-1"})
    assert rec["scout"]["grade"] == "A" and rec["scout"]["units"] == 1.0 and x["lean"] == "under"


# ------------------------------------------------------------------- R3 review 2026-12-04: chance, hub re-check, forced rebuild
import copy
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from tests.workspace_other_fixture import event, forecast, iso, market, quote, soon

SIGNAL_A = {"v": "cf-2", "ln": "under", "gr": "A", "gp": "sports-gp-1"}


def test_price_age_hold_prints_no_chance_on_the_record_or_the_index(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    rec, x = _rec({"b": "price_old", "t": TEXT, "v": "po-1204"})
    s = rec["scout"]
    assert s["p_over"] is None and s["p_under"] is None and s["p_push"] is None and s["p_side"] is None
    assert "shown" not in s and "chance_basis" not in s and s["chance_withheld"] is True
    assert x["po"] is None and x["pu"] is None and x["pp"] is None and x["wh"] == 1


def test_other_holds_and_the_rollback_keep_main_chance_output(monkeypatch):
    rec, x = _rec({"b": "cap", "t": "Held: priced far from even", "v": "cap-3"})
    assert rec["scout"]["p_over"] == 0.3367 and x["po"] == 0.3367 and "chance_withheld" not in rec["scout"]
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", "0")
    rec, x = _rec({"b": "price_old", "t": TEXT, "v": "po-1204"})
    assert rec["scout"]["p_over"] == 0.3367 and x["po"] == 0.3367 and "wh" not in x and "chance_withheld" not in rec["scout"]


# The hub's copies of Sports' po-1204 values. tests/ never imports sports (sports/tests/test_sports_isolation.py), so the
# hub == Sports check is two halves against the same literals: this one (hub) and sports/tests/test_price_age_hold_1204.py
# test_hub_copies_match_sports (Sports' board_view), both also equal to gradecore.market_tools.EV_STALE_S.
PO_SHARED = {"code": "price_old", "version": "po-1204", "clamp_s": 300, "hs_leagues": {"nba"}}


def test_hub_constants_match_sports():
    from gradecore.market_tools import EV_STALE_S
    assert (ws.PRICE_AGE_CODE, ws.PRICE_AGE_VERSION, ws.PRICE_CLAMP_S) == (PO_SHARED["code"], PO_SHARED["version"], PO_SHARED["clamp_s"])
    assert ws.PRICE_AGE_TEXT == TEXT
    assert ws.price_max_age_s() == float(ws.PRICE_MAX_AGE_S) == EV_STALE_S == 1800.0
    assert set(ws.PRICE_HS_LEAGUES) == PO_SHARED["hs_leagues"]


NOW = datetime(2026, 12, 4, 7, 0, 0, tzinfo=timezone.utc)


def _q(p="fanduel", age_s=0.0, x=SIGNAL_A, t=None):
    return {"p": p, "r": "offer:" + p, "l": 7.5, "t": t if t is not None else iso(NOW - timedelta(seconds=age_s)), "x": dict(x) if x else x}


def test_hub_hold_follows_the_limit_at_its_own_clock():
    lim = ws.price_max_age_s()
    q = _q(age_s=lim)                                        # exactly at the limit: still fresh, due when it crosses
    q2, due = ws.price_age_hub("nfl", q, NOW)
    assert q2 is q and due == NOW.timestamp()
    for bad in (_q(age_s=lim + 1), _q(t="not a time"), _q(t=""), _q(t=iso(NOW + timedelta(seconds=ws.PRICE_CLAMP_S + 1)))):
        before = copy.deepcopy(bad)
        q2, due = ws.price_age_hub("nfl", bad, NOW)
        assert q2["x"] == {"b": "price_old", "t": TEXT, "v": "po-1204"} and due is None
        assert bad == before                                 # the board's own quote is never changed
    q2, _ = ws.price_age_hub("nfl", _q(t=iso(NOW + timedelta(seconds=ws.PRICE_CLAMP_S))), NOW)
    assert "b" not in q2["x"]                                # inside the clock-skew clamp: fresh
    q2, _ = ws.price_age_hub("nba", _q(age_s=lim + 1), NOW)
    assert q2["x"]["hs"] == "under" and "ln" not in q2["x"]  # hs-1: NBA keeps the side inspectable, never a lean


@pytest.mark.parametrize("q", [_q(p="prizepicks", age_s=99999), _q(p="underdog", age_s=99999), _q(age_s=99999, x=None),
                               _q(age_s=99999, x={"b": "cap", "t": "x", "v": "cap-3"})])
def test_hub_hold_leaves_pickem_no_view_and_held_quotes_alone(q):
    assert ws.price_age_hub("nfl", q, NOW) == (q, None)


# ---- the forced re-read: a board served from the hub's snapshot is re-checked when a price crosses the limit

class Feed:
    """The sports board parts; a read with the current etag answers 304 (the board itself never changes here)."""

    def __init__(self):
        s = soon(30)
        now = datetime.now(timezone.utc)
        fc = {"fc-dddddddd00000001": forecast(0.34, 0.66, 6.9, line=7.5), "fc-dddddddd00000002": forecast(0.34, 0.66, 6.9, line=7.5)}
        book = quote("fanduel", "fd:1", 7.5, "fc-dddddddd00000001", decimal=[2.1, 1.68], x=dict(SIGNAL_A), t=iso(now))
        pick = quote("prizepicks", "pp:1", 7.5, "fc-dddddddd00000002", x=dict(SIGNAL_A))
        m = market("nfl", "nfl:espn:9", "nfl:player:espn:901", "Cee Lamb", "WR", "DAL", "nfl:team:espn:DAL", "rec", [pick, book])
        self.primary = {"version": "ui-snap-1", "league": "nfl", "built_at": iso(now), "as_of": iso(now), "part": "primary",
                        "secondary_markets": 0, "stats": {"rec": "Receptions"}, "models": [], "events": {"nfl:espn:9": event("SEA", "DAL", s, "nfl")},
                        "injuries": {}, "markets": [m], "fc": fc}
        self.view = {"version": "ui-snap-1", "league": "nfl", "part": "view", "rule": "bv-1", "rows": {}}
        self.more = {"version": "ui-snap-1", "part": "secondary", "markets": [], "fc": {}}
        self.reads, self.lock = [], threading.Lock()

    def __call__(self, srv, path, query=None, etag=None, timeout=None):
        part = (query or {}).get("part") or "primary"
        with self.lock:
            self.reads.append((part, etag))
        tag = '"%s-1"' % part
        if etag == tag:
            return ws._NOT_MODIFIED, tag
        return copy.deepcopy(getattr(self, part)), tag


@pytest.fixture
def feed(monkeypatch):
    ws.reset()
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    f = Feed()
    monkeypatch.setattr(ws, "call", f)
    monkeypatch.setattr(ws, "price_max_age_s", lambda: 3.0)     # a 3 s limit so the test can cross it
    monkeypatch.setattr(ws, "PRICE_RECHECK_S", 0)
    yield f
    ws.reset()


def _fanduel(body):
    return next(r for r in json.loads(body)["records"] if r["offer"]["platform"] == "fanduel")


def test_a_served_board_holds_a_book_price_once_it_crosses_the_limit(feed):
    st, body = ws._build(None, "nfl")
    r = _fanduel(body)
    assert r["scout"]["grade"] == "A" and r["scout"]["units"] and r["scout"]["p_over"] == 0.34
    time.sleep(0.2)
    st, again = ws._build(None, "nfl")                          # before the due time: the 304 keeps the same body
    assert again is body and feed.reads[-2][1] is not None
    time.sleep(3.9)
    n = len(feed.reads)
    st, body2 = ws._build(None, "nfl")
    assert ("primary", None) in feed.reads[n:]                  # the crossing forced a full read (no etag)
    r = _fanduel(body2)
    s = r["scout"]
    assert s["side"] is None and s["grade"] is None and s["units"] is None and s["p_side"] is None and s["p_over"] is None
    assert s["hold"]["short"] == "Price too old"
    pp = next(x for x in json.loads(body2)["records"] if x["offer"]["platform"] == "prizepicks")
    assert pp["scout"]["grade"] == "A" and pp["scout"]["p_over"] == 0.34      # pick'em never held for age
    assert ws._SNAP["nfl"]["price_due"] is None                 # nothing fresh left to watch: no further forced reads


def test_rollback_reads_by_etag_and_keeps_the_letter(feed, monkeypatch):
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", "0")
    st, body = ws._build(None, "nfl")
    assert ws._SNAP["nfl"].get("price_due") is None
    time.sleep(3.9)
    n = len(feed.reads)
    st, body2 = ws._build(None, "nfl")
    assert body2 is body and all(e is not None for _, e in feed.reads[n:n + 1])
    assert _fanduel(body2)["scout"]["grade"] == "A"


def test_700_members_after_the_crossing_share_one_rebuild(feed, monkeypatch):
    import server
    # The independent book-lines refresh can come due during the crossing.
    # Its request has no board part and this board-only feed would count it as primary.
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_BOOKS", "0")
    builds, lock, real = [0], threading.Lock(), ws._build

    def counted(srv, lg):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(srv, lg)
    monkeypatch.setattr(ws, "_build", counted)
    ws.snapshot(server, "nfl")
    assert builds[0] == 1
    time.sleep(3.9)
    server._RESULTS.clear()                                     # the BOARD_TTL window has passed (shared() keeps answers for it)
    n = len(feed.reads)
    with ThreadPoolExecutor(64) as ex:
        snaps = list(ex.map(lambda _: ws.snapshot(server, "nfl"), range(700)))
    assert builds[0] == 2                                       # one shared rebuild for 700 members
    assert sum(1 for part, e in feed.reads[n:] if part == "primary") == 1
    assert all(s is not None and _fanduel(s["body"])["scout"]["grade"] is None for s in snaps)


def test_held_line_card_prints_no_chance_in_the_grader_projection_panel(feed, monkeypatch):
    """Integration 2026-12-04: the card's 'Grader projection' panel (forecast ladder 'At another line' with the held line
    marked 'this forecast', and the outcome distribution) printed the chance the record withholds."""
    fid = "fc-dddddddd00000001"
    player = {"forecasts": {fid: {"line": 7.5, "mean": 6.9}},
              "details": {fid: {"bins": [[6, 1, 0.2], [8, 1, 0.3]],
                                "ladder": [{"line": 6.5, "p_over": 0.45, "p_under": 0.55, "p_push": 0, "stored": False},
                                           {"line": 7.5, "p_over": 0.34, "p_under": 0.66, "p_push": 0, "stored": True}]}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: copy.deepcopy(player) if path.endswith("player") else None)
    ws._build(None, "nfl")
    key = next(k for k in ws._SNAP["nfl"]["index"] if k[0] == "fanduel")
    st, doc = ws.line_doc(None, "nfl", *key)
    assert st == 200 and doc["sports_card"]["detail"]["ladder"][1]["p_under"] == 0.66     # fresh price: shown
    time.sleep(3.9)
    ws._build(None, "nfl")
    st, doc = ws.line_doc(None, "nfl", *key)
    assert st == 200 and doc["record"]["scout"]["p_over"] is None
    assert doc["sports_card"]["detail"] == {"bins": [], "ladder": [], "ladder_withheld": "po-1204"}
    assert doc["sports_card"]["forecast"] == {"line": 7.5, "mean": 6.9}                  # the projection itself stays
    assert player["details"][fid]["ladder"][1]["p_under"] == 0.66                        # cached file untouched
    # nothing else on the held card prints the withheld chance (Behind the grade, context, books, forecast)
    assert "grade_inputs" in doc
    fd = [b_ for b_ in doc["books"] if b_["platform"] == "fanduel"]
    blob = json.dumps({k: doc.get(k) for k in ("record", "forecast", "grade_inputs", "context", "sports_card")} | {"fd": fd})
    for v in ("0.34", "0.66", "34%", "66%", "34.0", "66.0", "33.7", "66.3"):
        assert v not in blob, v
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", "0")                                 # rollback: main's card
    ws._SNAP["nfl"]["price_due"], ws._SNAP["nfl"]["ua"] = None, None                     # (read in full again)
    ws._build(None, "nfl")
    st, doc = ws.line_doc(None, "nfl", *key)
    assert doc["sports_card"]["detail"]["ladder"][1]["p_under"] == 0.66 and doc["record"]["scout"]["p_over"] == 0.34


# ----------------------------------------------- combined-1204 merge ask 2: price_old ladder rung on a sibling PP / UD card
SIB_LADDER = [{"line": ln, "p_over": po, "p_under": round(1 - po, 6), "p_push": 0.0, "stored": ln == 6.5}
              for ln, po in ((6.5, 0.45), (7.5, 0.3367), (8.5, 0.22))]


def _sibling_card(monkeypatch, opened):
    """FanDuel 7.5 held price_old (po-1204) through the REAL record_of; PrizePicks 6.5 and Underdog 8.5 unheld siblings of
    the same prop. The player file holds one forecast ladder with rungs at all three lines."""
    rec, x = _rec({"b": "price_old", "t": TEXT, "v": "po-1204"})
    fd = dict(x, rec=json.dumps(rec), fid="f1", books=([], []), pid="nfl:player:espn:4432762")

    def sib(book, rid, line):
        r = {"player": {"opponent": "DAL"}, "history": {"l10": None}, "market_chance": None,
             "offer": {"platform_label": book, "over": {}, "under": {}, "seen_at": "2026-12-04T01:27:34Z"},
             "scout": {"p_side": 0.55, "grade": "Lean"}, "key": f"k-{rid}"}
        return dict({k: fd[k] for k in ("e", "pkey", "st", "scope", "pid")}, rec=json.dumps(r), l=line, fid="f1",
                    books=([], []), at=None, model="sm-1", lean="under", po=0.45, pu=0.55, pp=0.0)
    recs = {("fanduel", fd["rid"]): fd, ("prizepicks", "pp-65"): sib("prizepicks", "pp-65", 6.5),
            ("underdog", "ud-85"): sib("underdog", "ud-85", 8.5)}
    monkeypatch.setitem(ws._SNAP, "nfl", {"index": recs, "props": {(fd["e"], fd["pkey"], fd["st"], fd["scope"]): list(recs)}})
    player = {"markets": [], "forecasts": {"f1": {"line": 6.5}},
              "details": {"f1": {"bins": [[6, 1, 0.2]], "ladder": [dict(r) for r in SIB_LADDER]}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None if path.endswith("history") else player)
    st, doc = ws.line_doc(object(), "nfl", *opened)
    assert st == 200
    return rec, fd, doc


@pytest.mark.parametrize("cw_all,cw", [("1", "1"), ("0", "1"), ("1", "0"), ("0", "0")])
@pytest.mark.parametrize("opened", [("prizepicks", "pp-65"), ("underdog", "ud-85")])
def test_price_old_line_rung_is_dropped_on_sibling_pickem_cards(monkeypatch, cw_all, cw, opened):
    """withheld_lines_of reads the index mark record_of stamps on a price_old hold (one print path: withhold_record), so a
    sibling PP / UD card never prints the held line's chance as a ladder rung - with the cw-1204b reader off
    (SCOUT_CW_ALL_HELD=0) and with cw-1204 off (SCOUT_CHANCE_WITHHOLD=0) too: the price_old withholding is main's po-1204
    rule, never a printed %."""
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    monkeypatch.setenv("SCOUT_CW_ALL_HELD", cw_all)
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", cw)
    rec, fd, doc = _sibling_card(monkeypatch, opened)
    s = rec["scout"]
    assert s["p_over"] is None and s["p_under"] is None and s["p_side"] is None and s["chance_withheld"] is True
    assert fd["wh"] == 1 and fd["po"] is None and fd["pu"] is None and fd["hv"] == "po-1204"
    assert ws.withheld_lines_of(ws._SNAP["nfl"], fd) == {7.5}
    assert [r["line"] for r in doc["sports_card"]["detail"]["ladder"]] == [6.5, 8.5]
    assert "0.3367" not in json.dumps(doc["sports_card"]) and "0.6633" not in json.dumps(doc["sports_card"])
    st, own = ws.line_doc(object(), "nfl", "fanduel", fd["rid"])        # the held line's own card: no ladder, no chart
    assert own["sports_card"]["detail"] == {"bins": [], "ladder": [], "ladder_withheld": "po-1204"}


def test_price_old_rung_rollback_is_mains_card(monkeypatch):
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", "0")
    rec, fd, doc = _sibling_card(monkeypatch, ("prizepicks", "pp-65"))
    assert rec["scout"]["p_over"] == 0.3367 and "wh" not in fd
    assert [r["line"] for r in doc["sports_card"]["detail"]["ladder"]] == [6.5, 7.5, 8.5]


@pytest.mark.parametrize("age", ["0", "1"])
def test_provider_start_closes_only_that_offer_even_with_unchanged_etag(feed, monkeypatch, age):
    import workspace_listings
    from types import SimpleNamespace
    # A single quote closes during the 60 s price recheck floor, and the
    # platform had enough lines for the transient-empty fallback to apply.
    monkeypatch.setattr(ws, "price_age_hub_on", lambda: age == "1")
    monkeypatch.setattr(ws, "PRICE_RECHECK_S", 60)
    monkeypatch.setattr(ws, "KEEP_MIN", 1)
    start = datetime.now(timezone.utc).replace(microsecond=0)
    clock = [start]
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]
    monkeypatch.setattr(ws, "time", SimpleNamespace(time=lambda: clock[0].timestamp()))
    monkeypatch.setattr(ws, "datetime", Clock)
    event = feed.primary["events"]["nfl:espn:9"]
    early = start + timedelta(seconds=2)
    pick, book = feed.primary["markets"][0]["q"]
    pick.update(source_start_utc=iso(early), t=iso(start))
    book["t"] = iso(start)
    code, first = ws._build(None, "nfl")
    assert code == 200
    prices = {r["offer"]["platform"]:r for r in json.loads(first)["records"]}
    assert prices["prizepicks"]["event"]["start_utc"] == event["start_utc"]
    assert prices["prizepicks"]["event"]["lock_utc"] == iso(early)
    assert prices["prizepicks"]["offer"]["expires_at"] == iso(early)
    assert prices["fanduel"]["event"]["lock_utc"] == event["start_utc"]
    shared, = workspace_listings._maps("nfl", ws._SNAP["nfl"]).values()
    assert shared["lock_utc"] == shared["start_utc"] == event["start_utc"]
    clock[0] = early
    code, second = ws._build(None, "nfl")
    assert code == 200 and [r["offer"]["platform"] for r in json.loads(second)["records"]] == ["fanduel"]
    assert all(book != "prizepicks" for book, _ in ws._SNAP["nfl"]["index"])

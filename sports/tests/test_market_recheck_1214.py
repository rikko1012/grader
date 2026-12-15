"""A later-available market must never be mistaken for an earlier input."""

import copy
import json
import sqlite3
from types import SimpleNamespace as Obj

import pytest

from forecast_feedback import market_recheck as late, opportunity as op, workload_evidence as we
from gradecore import market_rivals as mr
from sports.model import fwdrec
from sports.tests.test_market_rivals_1214 import AT, KICK, base, quote, row
from scripts import opportunity_report as rp


SEEN = "2026-12-15T10:12:00Z"
CUT = "2026-12-15T10:13:00Z"
SEALED = op.ts(CUT) + 3
FINAL = op.ts(KICK) + 7200


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture")
    monkeypatch.setenv("SPORTS_MARKET_RECHECK", "1")
    monkeypatch.setenv("SPORTS_MARKET_RIVALS", "1")
    monkeypatch.setenv("SCOUT_SETTLED_FEEDBACK", "1")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_TRIALS", "1")
    con = sqlite3.connect(tmp_path / "shadow.db")
    for prefix in ("nmr1", "rvs2"):
        con.executescript(fwdrec.schema(prefix))

    def add(sport="nba", index=0, initial=False, line=25.5):
        pre = late.PREFIX[sport]
        stat = "pts" if sport == "nba" else "rec_yds"
        key = f"key{index}"
        rid = f"r{index}"
        o = quote(league=sport, stat=stat, line=line, offer_id=f"ud-{index}")
        event = Obj(event_id=o.event_id, league=sport, start_utc=KICK, known_at=AT, status="scheduled")
        rec = Obj(con=con, SPORT=sport, PREFIX=pre, forecast_at=AT, c={})
        raw = []
        for book in ("fanduel", "betrivers"):
            q = quote(book, league=sport, stat=stat, line=line)
            raw.append((book, q, SEEN, None))
        first = {("e0", "p0", stat): [(i, q, AT, t) for i, q, s, t in raw]} if initial else {}
        r = dict(
            row(),
            sport=sport,
            stat=stat,
            offer_record_id=rid,
            offer=o.offer_id,
            revision="1",
            lock=KICK,
            line=line,
            flags=[],
            version="sm-1:abc",
            candidate_version=pre + ":abc",
            protocol=op.PROTOCOL,
            candidate=26.8,
            raw_candidate_over=0.63,
            raw_baseline_push=0.01 if line.is_integer() else 0,
            raw_candidate_push=0.02 if line.is_integer() else 0,
            **fwdrec._quote(o),
        )
        mr.begin(rec, first).attach(r, o, base())
        assert r["rivals"]["reason"] == (None if initial else "no_verified_prices")
        body = dict(registered=op.REGISTERED, sealed=AT, forecasts=[r])
        dg = op.digest(body)
        with con:
            con.execute(f"INSERT INTO {pre}_last VALUES (?,?,?)", (rid, "c", key))
            con.execute(
                f"INSERT INTO {pre}_rows(row_id,batch_id,seq,offer_record_id,row_json) VALUES (?,?,0,?,?)",
                (key, key, rid, json.dumps(r)),
            )
            con.execute(
                f"INSERT INTO {pre}_seals(batch_id,registered,sealed,digest,n) VALUES (?,?,?,?,1)",
                (key, op.REGISTERED, AT, dg),
            )
        rec.forecast_at = CUT
        rec.rivals = mr.begin(rec, {("e0", "p0", stat): raw})
        window = Obj(
            stamp=(0, 1),
            league=sport,
            rows=[(rid, o)],
            by_id={rid: (SEEN, None), **{i: (s, t) for i, q, s, t in raw}},
        )

        def check(when=SEALED, **kw):
            return late.capture(rec, window, {"e0": event}, clock=lambda: when, **kw)

        def page(**args):
            code, p = we.response(tmp_path, sport, args)
            assert code == 200
            return p

        return Obj(con=con, rec=rec, o=o, raw=raw, window=window, event=event, r=r, check=check, page=page)

    yield add
    con.close()


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_separate_receipt_once_only(run, sport):
    a = run(sport)
    initial = a.page()
    assert a.check()["written"] == 1
    assert not a.check().get("written")
    after = a.page()
    pristine = copy.deepcopy(after)
    late.verify(pristine["rows"][0], FINAL)
    x = after["rows"][0].pop("later_market")
    assert x["prices"][0][3] == op.ts(SEEN) and x["over"] == 0.5 and x["original_sealed"] == AT
    assert after == initial
    report = rp.evaluate([pristine], now=FINAL)
    extra = report.pop("later_market")
    assert extra["counts"] == {"originals_missing_price": 1, "with_later_pair": 1, "pending": 1}
    assert extra["automatic_release"] is extra["same_time"] is False
    assert report == rp.evaluate([initial], now=FINAL)
    for cmd in ("UPDATE fwd_market_retry SET receipt='x'", "DELETE FROM fwd_market_retry"):
        with pytest.raises(sqlite3.IntegrityError), a.con:
            a.con.execute(cmd)


@pytest.mark.parametrize(
    "case",
    [
        "already_priced",
        "too_late",
        "same_sighting",
        "provider_expired",
        "bad_stamp",
        "lost_side",
        "rescheduled",
        "altered_price",
        "different_rule",
        "changed_id",
        "changed_window",
        "off",
        "one_family",
        "kickoff",
        "market_closes",
        "book_closes",
        "target_closes",
        "moved",
        "market_too_old",
        "conflicting_price",
        "later_news",
        "event_in_progress",
        "window_busy",
        "no_time",
        "out_of_space",
        "cap",
    ],
)
def test_no_false_comparisons(run, case, monkeypatch):
    a = run(initial=case == "already_priced")
    when = SEALED
    q = a.raw[0][1]
    if case == "too_late":
        when = op.ts(KICK)
    if case == "same_sighting":
        a.window.by_id["r0"] = (AT, None)
    if case == "provider_expired":
        a.window.by_id["r0"] = (SEEN, op.iso(SEALED - 1800))
    if case == "bad_stamp":
        a.window.by_id["r0"] = (SEEN, CUT)
    if case == "lost_side":
        a.o.sides = a.o.sides[:1]
    if case == "rescheduled":
        a.event.start_utc = op.iso(FINAL)
    if case == "altered_price":
        a.o.sides = quote("fanduel", sides=a.o.sides[::-1]).sides
    if case == "different_rule":
        a.o.rule_version = "new"
    if case == "changed_id":
        a.o.offer_id = "changed"
    if case == "changed_window":
        a.window.by_id["fanduel"] = (AT, None)
    if case == "off":
        monkeypatch.setenv("SPORTS_MARKET_RECHECK", "0")
    if case == "one_family":
        q.platform = "oddsapi:betrivers"
    if case == "kickoff":
        a.o.listed_start_utc = CUT
    if case == "market_closes":
        q.availability = "closed"
    if case == "book_closes":
        q.listed_start_utc = op.iso(when)
    if case == "target_closes":
        a.o.listed_start_utc = op.iso(when)
    if case == "moved":
        q.line = 26.5
    if case == "market_too_old":
        q.source_updated_at = op.iso(when - 1800)
    if case == "conflicting_price":
        from sports.contracts import SideQuote

        q.sides = (SideQuote("over", True, "decimal", 1.50), SideQuote("under", True, "decimal", 2.80))
    if case == "later_news":
        q.known_at = op.iso(when)
    if case == "event_in_progress":
        a.event.status = "live"
    if case == "window_busy":
        a.window.stamp = None
    if case == "out_of_space":
        monkeypatch.setattr(late.shutil, "disk_usage", lambda f: Obj(free=0))
    if case == "cap":
        monkeypatch.setattr(late, "LIMIT", 0)
    p = a.page()
    assert not a.check(when, budget=0 if case == "no_time" else 1).get("written")
    assert a.page() == p


def test_snapshot_top_bound_includes_only_prior_rechecks(run, monkeypatch):
    a, b = run(), run(index=1)
    monkeypatch.setattr(we, "LIMIT", 1)
    a.check()
    p = a.page()
    assert "later_market" in p["rows"][0]
    b.check()
    old = b.page(cursor=p["next"])
    assert "later_market" not in old["rows"][0]
    new = b.page(cursor=a.page()["next"])
    assert "later_market" in new["rows"][0]
    assert rp.evaluate([p, old], now=FINAL)["later_market"]["counts"]["without_later_pair"] == 1


def test_corrupt_sidecar_rejected_independently(run):
    a = run()
    a.check()
    for k, v in (("over", 0.6), ("cut", FINAL), ("until", FINAL), ("parent", "changed"), ("prices", [])):
        p = a.page()
        data = p["rows"][0]["later_market"]
        data[k] = v
        with pytest.raises(ValueError):
            rp.evaluate([p], now=FINAL)
        data.pop("signature")
        data["signature"] = op.digest(data)
        with pytest.raises(ValueError):
            rp.evaluate([p], now=FINAL)


def test_missing_whole_line_refund_rule_cannot_be_inferred(run, monkeypatch):
    rules = late.book_rules.rule
    monkeypatch.setattr(late.book_rules, "rule", lambda b, s: dict(rules(b, s), push=None))
    assert run(line=25.0).check()["no_verified_prices"] == 1


@pytest.mark.parametrize("out", ["timing_unconfirmed", "void", "push", "decided"])
def test_later_seal_has_its_own_pregame_gate(run, out, monkeypatch):
    # Exercise whole-number settlement with two explicit test refund rules.
    rules = late.book_rules.rule
    monkeypatch.setattr(late.book_rules, "rule", lambda b, s: dict(rules(b, s), push="refund"))
    a = run(line=25.0)
    assert a.check()["written"] == 1
    p = a.page()
    f = p["rows"][0]
    f["settled_at"] = op.iso(FINAL)
    f["result"] = dict(
        f["row"],
        status="void" if out == "void" else "played",
        actual=None if out == "void" else 25 if out == "push" else 26,
        available=op.iso(FINAL),
        sealed=AT,
        scheduled_start=KICK,
        scheduled_start_changed=False,
        timing_unresolved=False,
        actual_start={"not_started_seen_at": op.iso(SEALED if out == "timing_unconfirmed" else SEALED + 1)},
    )
    result = rp.evaluate([p], now=FINAL)["later_market"]
    assert result["counts"][out] == 1
    if out != "decided":
        assert not result["groups"]
    else:
        score = result["groups"][0]["scores"]
        assert score["baseline"]["brier"] == pytest.approx(0.42**2)
        assert score["candidate"]["brier"] == 0.25
        assert score["candidate"]["at_half"] == 1
        assert "brier_with_push" not in score["candidate_minus_baseline"]

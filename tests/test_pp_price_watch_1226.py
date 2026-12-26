"""The service and owner monitor share one current, count-only price warning."""
from copy import deepcopy
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import capture_health
import site_watch as watch

NOW = 1800000000
CODE = "new_sports_price_coverage"


@pytest.fixture(autouse=True)
def gates(monkeypatch):
    for key in ("SCOUT_RESEARCH_1220","SCOUT_PP_LADDERS","SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key,"1")


def tab(n=0,missing=0,rejected=0,shown=0):
    return dict(received=n+missing+rejected+shown,prices=shown,groups=min(shown,2),
                capacity=n,unavailable=missing,rejected=rejected)


def row(sport="nhl",book=wire.PP,**kwargs):
    base = dict(sport=sport, platform=book, state="fresh", source="combined", received=20, offers=5,
                age_s=23, within_quote_window=True, over_member_ttl=False, limit_s=300)
    base.update(kwargs)
    return base


def observe(*override,book=wire.PP):
    rows={s:row(s,book) for s in watch.CAPTURE_SPORTS[book]}
    rows.update({x["sport"]:x for x in override})
    captures=list(rows.values())
    before=deepcopy(captures)
    doc=dict(scheduler={"jobs":{}}, scheduler_alive=True, new_sports_capture=captures)
    seen=watch.read_sports_doc(doc,{},NOW,up=True)["newer_"+book]
    warnings=[x for x in capture_health.alerts(captures) if x["code"]==CODE]
    assert before == captures
    assert "private" not in seen.note and "private" not in json.dumps(warnings)
    return seen,warnings


def test_same_fresh_evidence_reports_separate_totals():
    a=row("nhl",price_capacity=7,period_prices=dict(tab(n=1,shown=4),raw="private"))
    b=row("cfb",period_prices=dict(tab(missing=13),player="private"))
    c=row("mlb",price_capacity=3)
    seen,warnings=observe(a,b,c)
    assert seen.level=="look" and seen.still
    assert "Prices over limit (11)" in seen.note and "Period prices unavailable (13)" in seen.note
    assert all(s in seen.note for s in ("nhl","cfb","mlb"))
    assert len(warnings)==3 and all(x["level"]=="warn" for x in warnings)
    assert all(set(x["detail"]) <= {"sport","platform","price_capacity","period_prices"} for x in warnings)
    assert observe()[0].level=="good"


def test_empty_main_feed_can_have_a_verified_separate_period_partition():
    r=row("cfb",received=0,offers=0,state="empty",period_prices=tab(n=4,shown=1))
    seen,warnings=observe(r)
    assert seen.level=="look" and len(warnings)==1 and "over limit (4)" in seen.note
    r["period_prices"]=tab(rejected=5)
    assert observe(r)[0].level=="good" and not observe(r)[1]


@pytest.mark.parametrize("report", [
    row(period_prices=tab()), row(period_prices=tab(rejected=3)),row(period_prices=tab(shown=4)),
    row(state="empty",received=0,offers=0,price_capacity=1),
    row("cbb",period_prices=tab(n=1)), row("mlb",period_prices=tab(missing=2)),
    row(price_capacity=True),row(price_capacity="3"),row(price_capacity=99999999),row(price_capacity=-3),
    row(price_capacity=21),row(period_prices=dict(tab(n=1),received=0)),
    row(period_prices=dict(tab(n=1),capacity=True)),row(period_prices=dict(tab(n=1),unavailable="private")),
    row(period_prices=dict(tab(n=1,shown=5),groups=0)),row(period_prices=dict(tab(n=1,shown=1),groups=3)),
    row(source="own",period_prices=tab(n=1)),row(source="single",price_capacity=2),
    row(age_s=300,period_prices=tab(n=1)),row(within_quote_window=False,price_capacity=1),
    row(within_quote_window="yes",price_capacity=1),row(period_prices="private")])
def test_no_signal_for_unsupported_empty_rejected_old_or_untrusted_counts(report):
    seen,warnings=observe(report)
    assert seen.level == "good" and not seen.note and not warnings


@pytest.mark.parametrize("state",["stale","missing","provider_retry","history_write_failed"])
def test_feed_failure_keeps_its_own_rule(state):
    seen,warnings=observe(row(state=state,age_s=340,price_capacity=4,period_prices=tab(missing=2)))
    assert seen.level!="good" and "prices" not in seen.note.lower() and not warnings


def test_primary_loss_stays_wrong_even_with_optional_coverage_warning():
    seen,warnings=observe(row(unaccounted=2,period_prices=tab(n=1)))
    assert seen.level=="wrong" and seen.still and "over limit (1)" in seen.note and len(warnings)==1


def test_no_unsupported_book_or_league_can_trigger():
    seen,warnings=observe(row("nhl",wire.UD,price_capacity=1,period_prices=tab(missing=1)),book=wire.UD)
    assert seen.level=="good" and not warnings
    assert not observe(row("private",price_capacity=1))[1]
    assert watch._capture_seen(wire.PP,[],{},NOW) == watch.UNKNOWN


@pytest.mark.parametrize("flag",["SCOUT_PP_PERIOD_PRICES","SCOUT_RESEARCH_1220","SCOUT_PP_LADDERS"])
def test_switches_while_the_last_report_is_cached(monkeypatch,flag):
    monkeypatch.setenv(flag,"0")
    seen,warnings=observe(row(period_prices=tab(missing=2)))
    assert seen.level=="good" and not warnings
    seen,warnings=observe(row(price_capacity=1))
    assert (seen.level=="look" and bool(warnings)) == (flag=="SCOUT_PP_PERIOD_PRICES")


def test_real_service_status_path_and_age_boundary(tmp_path):
    out=tmp_path/"nhl"/"quote-status.json"
    out.parent.mkdir()
    data=dict(sport="nhl",platform=wire.PP,status="captured",source="combined",
              checked_at=NOW,received=26,offers=5,price_capacity=3,
              period_prices=dict(tab(missing=2),raw="private"))
    out.write_text(json.dumps(data))
    env={"SCOUT_NEW_SPORTS_PRIZEPICKS":"1"}
    def read(delta):
        return next(x for x in capture_health.status(tmp_path,env=env,now=NOW+delta) if x["sport"]=="nhl")
    current=read(299)
    assert "private" not in json.dumps(current)
    seen,warnings=observe(current)
    assert seen.level=="look" and "over limit (3)" in seen.note and "unavailable (2)" in seen.note
    assert warnings[0]["detail"]["period_prices"]==tab(missing=2)
    assert not observe(read(300))[1] and not observe(read(301))[1]
    assert json.loads(out.read_text()) == data

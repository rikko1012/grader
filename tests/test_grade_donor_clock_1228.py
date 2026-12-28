"""A shared line cannot borrow a letter or probability past its source clock."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

import gen_sports
import grade_every as ge
import offer_sizing
import slip_quality as sq
import workspace_api as api
from tests.test_audit1128_autobuild import _nba_snap, rec
from tests.test_autobuild_stages import _gen, _opts
from tests.test_grade_every_1223 import body, read


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        at = datetime.now(timezone.utc).replace(microsecond=0)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    for key in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_EVERY_WAIT", "SCOUT_ONE_CHANCE", "SCOUT_STD_LINE",
                "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_SELECTION_PRICE", "SCOUT_EVERY_TRACK",
                "SLIP_QUALITY_V2", "SLIP_BOOK_CHECK", "SCOUT_GEN_SOURCE_HOLDS"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setattr(ge.time, "time", lambda: Clock.at.timestamp())
    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(sq, "datetime", Clock)
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setattr(api, "_slip_table", lambda _: None)
    monkeypatch.setattr(gen_sports, "laid_over", lambda *args: None)
    ge.reset()
    yield Clock
    ge.reset()


def offer(clock, book="underdog", *, seconds=190, name="target", p=.51, **kwargs):
    at = clock.at
    r = rec(book=book, rid=name+"-"+book, team=name, player=name, event=name,
            p=p, now=at, grade="Lean" if p < .55 else "A", **kwargs)
    r["offer"].update(seen_at=(at-timedelta(seconds=90)).isoformat(),
                      expires_at=(at+timedelta(seconds=seconds)).isoformat())
    r["scout"].update(p_side=p, chance_basis="incl_push", read_rev=name+"-"+book+"-read",
                      forecast_at=(at-timedelta(seconds=180)).isoformat())
    return r


def generate(rows, monkeypatch):
    snap = _nba_snap([(r, "f-"+r["offer"]["offer_id"], True) for r in rows])
    snap["body"] = body(*rows)
    monkeypatch.setattr(api, "_sport_snap", lambda *a: snap)
    return _gen(_opts(platform="underdog", entry_type="standard", count=1, size=2, lines="standard"))


@pytest.mark.parametrize("reverse", [False, True])
def test_expired_source_cannot_turn_a_current_lean_into_a_generated_pick(clock, monkeypatch, reverse):
    weak = offer(clock)
    rows = [offer(clock, "prizepicks", p=.74, seconds=-1), weak, offer(clock, name="good", p=.74)]
    if reverse:
        rows.reverse()
    original = deepcopy(rows)
    assert offer_sizing.for_selection(weak)["scout"]["no_stake"] == "entry_price"
    doc = generate(rows, monkeypatch)
    assert not doc["slips"] and doc["pool"]["legs"] == 1
    assert doc["pool"]["excluded"]["no_stake"] >= 1
    assert rows == original


@pytest.mark.parametrize("why", ["expired", "future", "malformed", "earlier_start", "earlier_lock",
                                 "inventory", "stale", "closed", "cancelled", "withdrawn"])
def test_source_cannot_supply_model_form_letter_or_anchor(clock, why):
    donor = offer(clock, "prizepicks", p=.74)
    o, ev, at = donor["offer"], donor["event"], clock.at
    if why == "expired":
        o["expires_at"] = at.isoformat()
    elif why == "future":
        o["seen_at"] = (at + timedelta(seconds=1)).isoformat()
    elif why == "malformed":
        o["expires_at"] = "bad"
    elif why in ("earlier_lock", "earlier_start"):
        ev["lock_utc" if why == "earlier_lock" else "start_utc"] = at.isoformat()
        ev["start_utc" if why == "earlier_lock" else "lock_utc"] = (at+timedelta(minutes=20)).isoformat()
    elif why == "inventory":
        donor["inventory_until"] = at.timestamp()
    elif why == "cancelled":
        ev["cancelled"] = True
    elif why == "withdrawn":
        o["status"] = "withdrawn"
    else:
        o[why] = True
    target, alt = offer(clock), offer(clock, "prizepicks", p=.81, line=17.5, line_type="goblin")
    alt["offer"]["offer_id"] = "goblin"
    for rows in ([donor, target, alt], [alt, target, donor]):
        ge.reset()
        shown = read(ge.board_body("nba", body(*rows)))
        s = shown["target-underdog"]["scout"]
        assert (s["p_side"], s["grade"]) == (.51, "Lean")
        assert shown["goblin"]["scout"]["std"] == {"line": 20.5, "grade": "Lean"}
        ge.reset()
        assert ge.for_slips("nba", rows)[1]["scout"]["p_side"] == .51
    # A line with no native input must not rediscover the stale donor via
    # Read.model_at, _form or Read.price after the shared letter was removed.
    target["scout"] = {}
    donor["market_chance"] = {"p_over": .25, "p_under": .75, "sources": 3}
    out = read(ge.board_body("nba", body(donor, target)))["target-underdog"]["scout"]
    assert out.get("p_side") is out.get("grade") is None and not out.get("units")


def test_standard_tie_does_not_follow_a_withdrawn_number(clock):
    old = offer(clock, "prizepicks", p=.74, seconds=0)
    high, low = offer(clock, p=.62), offer(clock, line=19.5, p=.65)
    low["offer"]["offer_id"] = "lower"
    rows = [old, high, low]
    for got in (ge.for_slips("nba", rows), json.loads(ge.board_body("nba", body(*rows)))["records"]):
        assert got[1]["scout"]["std"]["line"] == 19.5
        assert got[2]["scout"]["grade"] == "A"


def test_warm_card_board_and_generated_cache_stop_at_exact_source_boundary(clock, monkeypatch):
    donor, target = offer(clock, "prizepicks", p=.74, seconds=7), offer(clock, p=.65)
    until = clock.at.timestamp()+7
    rows = [target, donor]
    raw = body(*rows)
    full = ge.board_body("nba", raw)
    prior = read(full)["target-underdog"]
    assert prior["scout"]["p_side"] == .74
    assert ge.cache_limits("nba", full)[0] == until
    detail = json.dumps({"record":target, "forecast":dict(target["scout"]),
                         "books":[dict(platform="underdog", row_id="target-underdog", p_side=.65, grade="A")]}).encode()
    card = lambda: json.loads(ge.card_body("nba", "underdog", "target-underdog", detail))
    assert card()["record"]["scout"]["p_side"] == .74
    chosen = offer_sizing.for_selection(ge.for_slips("nba", rows)[0], target)
    leg, = sq.pool([chosen], research_ok=True)[0]
    assert leg["p"] == .74 and sq.quote_end(leg) == until
    monkeypatch.setattr(api, "_gen_publication", lambda *a: b"same")
    generated = api._gen_batch({"slips":[{"legs":[leg]}]}, ("nba",), {})
    assert generated.receipt[1] == until
    clock.at += timedelta(seconds=7)
    assert ge.mark("nba") is None
    assert ge.shown_row("nba", "underdog", "target-underdog") is None
    assert not api._gen_current(generated, ("nba",))
    assert not api._held_legs("nba", [leg])
    assert ge.member_row("nba", target)["scout"]["p_side"] == .65
    out = card()
    assert out["record"]["scout"]["p_side"] == out["forecast"]["p_side"] == out["books"][0]["p_side"] == .65
    assert ge.for_slips("nba", rows)[0]["scout"]["p_side"] == .65
    assert read(ge.board_body("nba", raw))["target-underdog"]["scout"]["p_side"] == .65
    # An already graded copy no longer contains the target's own probability.
    # It may not reappear as an independent native forecast after expiry.
    carried = json.dumps({"record": prior, "forecast":dict(prior["scout"])}).encode()
    regraded = json.loads(ge.card_body("nba", "underdog", "target-underdog", carried))
    assert regraded["forecast"]["p_side"] is regraded["forecast"]["grade"] is None
    assert regraded["forecast"]["units"] == 0
    for expired in (ge.member_row("nba", prior), ge.for_slips("nba", [prior])[0],
                    regraded["record"], read(ge.board_body("nba", body(prior)))["target-underdog"]):
        s = expired["scout"]
        assert not s.get("units") and s.get("p_side") is s.get("grade") is None


def test_other_period_and_other_player_do_not_limit_the_current_source(clock):
    donor = offer(clock, "prizepicks", p=.74, seconds=17)
    target = offer(clock, p=.65)
    period = offer(clock, "prizepicks", p=.76, period="first_half", seconds=3)
    period["offer"]["offer_id"] = "half"
    player = offer(clock, "prizepicks", p=.75, name="other", seconds=5)
    rows = [target, period, player, donor]
    ge.board_body("nba", body(*rows))
    for at in (0, 6):
        clock.at += timedelta(seconds=at)
        actual = ge.for_slips("nba", rows)[0]
        assert actual["scout"]["p_side"] == .74
        assert sq.quote_end(sq.make_leg(actual, None)) == clock.at.timestamp()+17-at


@pytest.mark.parametrize("standard", ["0", "1"])
def test_current_withdrawal_supersedes_unexpired_cached_lead(clock, monkeypatch, standard):
    monkeypatch.setenv("SCOUT_STD_LINE", standard)
    donor, target = offer(clock, "prizepicks", p=.74), offer(clock, p=.65)
    ge.board_body("nba", body(donor, target))
    assert ge.for_slips("nba", [target, donor])[0]["scout"]["p_side"] == .74
    donor["offer"]["status"] = "withdrawn"
    for rows in ([donor, target], [target, donor]):
        shown = ge.for_slips("nba", rows)[rows.index(target)]["scout"]
        assert (shown["p_side"], shown["grade"]) == (.65, "A")


@pytest.mark.parametrize("sport,limit", [("nba", 1800), ("soccer", 300)])
def test_last_seen_boundary_and_legacy_records(clock, sport, limit):
    donor, target = offer(clock, "prizepicks", p=.74, sport=sport), offer(clock, p=.65, sport=sport)
    donor["offer"].pop("expires_at")
    donor["offer"]["seen_at"] = (clock.at-timedelta(seconds=limit-1)).isoformat()
    raw = body(donor, target, sport=sport)
    shown = read(ge.board_body(sport, raw))["target-underdog"]
    assert shown["scout"]["p_side"] == .74
    assert shown["scout"]["donor_until"] == clock.at.timestamp()+1
    clock.at += timedelta(seconds=1)
    assert ge.member_row(sport, target)["scout"]["p_side"] == .65
    assert read(ge.board_body(sport, raw))["target-underdog"]["scout"]["p_side"] == .65
    donor["offer"].pop("seen_at")
    donor["offer"].pop("revision")
    # A genuinely undated legacy model remains a model, never a priced quote.
    ge.reset()
    assert ge.for_slips(sport, [donor, target])[1]["scout"]["p_side"] == .74


def test_cold_pool_and_app_tab_cannot_outlive_their_source(clock):
    donor, target = offer(clock, "prizepicks", p=.74, seconds=7), offer(clock, p=.65)
    raw = body(target)
    alone = ge.board_body("nba", body(donor))
    before = read(ge.board_body("nba", raw, book="underdog"))["target-underdog"]
    assert before["scout"]["p_side"] == .74
    assert ge.member_rows("nba", [target])[0]["scout"]["p_side"] == .74
    assert ge.cache_limits("nba", alone)[0] == float("inf")
    ge.reset()
    fresh = ge.for_slips("nba", [donor, target])[1]
    assert sq.quote_end(sq.make_leg(fresh, None)) == clock.at.timestamp()+7
    ge.board_body("nba", body(donor))
    ge.board_body("nba", raw, book="underdog")
    clock.at += timedelta(seconds=7)
    assert read(ge.board_body("nba", raw, book="underdog"))["target-underdog"]["scout"]["p_side"] == .65
    assert ge.member_rows("nba", [target])[0]["scout"]["p_side"] == .65
    assert not sq.pool([fresh], research_ok=True)[0]

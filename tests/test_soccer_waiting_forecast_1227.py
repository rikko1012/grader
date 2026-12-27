"""A one-sided soccer history row has no offered-side forecast of its own."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

import gen_sports
import grade_every as ge
import slip_quality as sq
import workspace_expansion as wx
from tests.test_expansion_guard_1226 import adapters, encode, fixture


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for name in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE", "SCOUT_SIDE_FACTS",
                 "SCOUT_ONESIDED_STAKE_RULE", "GRADE_ALL_OPEN", "EXPANSION_OPEN", "EXPANSION_RELIABILITY"):
        monkeypatch.setenv(name, "1")
    ge.reset()
    yield
    ge.reset()


def waiting(app="underdog", side="over"):
    now = datetime.now(timezone.utc) - timedelta(seconds=2)
    o = dict(platform=app, sport="soccer", offer_id="pending-"+app, revision="updated",
             role="Goalkeeper", stat="saves", label="Saves", scope="full_game", player="First Player",
             opponent="Other Player", match="Example match", team="Example FC", line=1.5,
             start=(now+timedelta(hours=3)).isoformat(), observed_at=now.isoformat(),
             variant="balanced" if app=="underdog" else "standard", sides={side: dict(multiplier=1.13)})
    facts = dict(identity=dict(event_id="soccer:event:9", player_id="soccer:player:7", competition="eng.1"),
                 scope="regulation", games=[dict(event_id=str(i), date=(now-timedelta(days=i+1)).isoformat(),
                                                  opponent="Earlier", source="espn", value=i%3) for i in range(16)])
    rec = wx._record(o, facts, None)
    rec["point_estimate"] = dict(model="history-p1", n=16, projection=1.3)
    return rec


def safe(row, original):
    s = row["scout"]
    assert s["grade"] is None and s["units"] == s["units_model"] == 0.
    assert all(s.get(k) is None for k in ("p_side", "p_over", "p_under", "p_push", "side"))
    assert s.get("hold") and not s.get("ap") and not s.get("featured")
    assert s.get("no_stake") and not row["slip_ok"] and row["research_only"]
    for k in ("offer", "history", "point_estimate"):
        assert row[k] == original[k]


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("app,side", [("underdog", "over"), ("underdog", "under"), ("prizepicks", "over")])
def test_one_sided_wait_for_exact_forecast_across_views_and_pool(monkeypatch, units, app, side):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    rec = waiting(app, side)
    saved = deepcopy(rec)
    other, _ = fixture("soccer", .65, "prizepicks" if app=="underdog" else "underdog", grade="A")
    views = list(adapters(rec, other))
    assert views[0] == rec
    for row in views[1:]:
        safe(row, rec)
        assert ge.view(row) == row
    payload = dict(on_side=True, scout_side=side, grade="A", units=1., displayed_p=.8)
    receipt = ge.receipt("soccer", payload, rec)
    assert receipt["grade"] is receipt["displayed_p"] is None and receipt["units"] == 0.
    for source in (rec, views[-1]):
        picked = ge.for_slips("soccer", [source, other])[0]
        safe(picked, rec)
        at = datetime.now(timezone.utc)
        selected = gen_sports.with_board("soccer", [picked], [({"rec":rec}, rec)], {}, at)
        safe(selected[0], rec)
        reserve = []
        assert not sq.pool(selected, now=at, research_ok=True, reserve=reserve)[0] and not reserve
    assert rec == saved


def test_reprocessed_generic_positive_cannot_survive_in_card_or_sizing():
    rec = waiting()
    rec["scout"].update(side="over", p_side=.7, p_over=.7, p_under=.3, p_push=0., grade="A",
                        units=1., units_model=0., ga="ga-1", ap="share", model_version="ap-3",
                        forecast_at=None, featured=True, hold=None, validation={"detail":"Generic 70%"})
    rec["slip_ok"] = True
    prior = dict(grade="A", p_side=.7, units=1.)
    book = dict(prior, platform="underdog", row_id=rec["offer"]["offer_id"])
    doc = encode(dict(record=rec, forecast=prior, books=[book]))
    card = json.loads(ge.card_body("soccer", "underdog", book["row_id"], doc))
    for row in (card["record"], ge.view(rec), ge.for_slips("soccer", [rec])[0]):
        safe(row, rec)
        assert "%" not in str(row["scout"]["validation"])
    for s in (card["forecast"], card["books"][0]):
        assert s["grade"] is s["p_side"] is None and s["units"] == 0.


def test_known_source_terms_and_other_markets_are_unchanged():
    rec = waiting()
    assert not ge._soccer_decision(dict(rec, sport="tennis"))
    assert not ge._soccer_decision(dict(rec, extra={"source":"book"}))
    assert not ge._soccer_decision(dict(rec, price_ladder_only=True))
    assert not ge._soccer_decision(dict(rec, offer=dict(rec["offer"], under={"offered":True})))
    assert ge._soccer_decision(dict(rec, price_pending=True)) == "pending"
    assert ge._soccer_decision(dict(rec, market=dict(rec["market"], stat="goalie_saves_combo"))) == "pair"
    for p in (.37, .65):
        dated, _ = fixture("soccer", p, "underdog", one=True)
        shown = ge.view(dated)
        assert shown["scout"]["p_side"] == dated["scout"]["p_side"]
        if p < .5:
            assert shown["scout"]["grade"] is None and ge._soccer_decision(dated) == "unavailable"
        else:
            assert shown["scout"]["grade"] == dated["scout"]["grade"]


@pytest.mark.parametrize("units", ["0", "1"])
def test_a_new_history_hold_preempts_a_warm_positive_once(monkeypatch, units):
    from types import SimpleNamespace
    import threading
    import publication_watch as watch

    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "0")
    # No spare turn available for a background rebuild.
    monkeypatch.setattr(ge, "threading", SimpleNamespace(
        Lock=threading.Lock, Thread=lambda **kw: SimpleNamespace(start=lambda: None)))
    pending = waiting()
    before = deepcopy(pending)
    before["offer"]["revision"] = "earlier-price"
    before["scout"].update(grade="B+", units=1., units_model=1., p_side=.65, p_over=.65,
                           p_under=.35, p_push=0., hold=None, side="over", model_version="soccer-test",
                           read_rev="earlier-proof", forecast_at=before["offer"]["seen_at"],
                           offer_fact=dict(kind="one_sided", actionable=True))
    def publish(previous, rec, note):
        index = {("underdog", rec["offer"]["offer_id"]): {"rec": rec}}
        body = encode(dict(sport="soccer", records=[rec], note=note))
        return dict(index=index, body=body, hold_rev=watch.hold_revision(previous, index, body))

    def first(snap):
        return json.loads(ge.board_body("soccer", snap["body"], hold_rev=snap["hold_rev"]))["records"][0]

    initial = publish(None, before, "open")
    locked = publish(initial, pending, "waiting")
    repeat = publish(locked, pending, "still waiting")
    assert first(initial)["scout"]["units"] > 0
    current = first(locked)
    assert current["scout"]["units"] == 0 and not current["scout"]["grade"]
    assert locked["hold_rev"] == repeat["hold_rev"] == initial["hold_rev"] + 1
    safe(current, pending)
    safe(first(repeat), pending)


def test_dated_letter_loss_still_alerts_on_the_same_offer():
    import member_coverage as coverage

    rec, _ = fixture("soccer", .67, "underdog", one=True, grade="B")
    prior = ge.view(rec)
    assert prior["scout"]["grade"]
    changed = deepcopy(rec)
    changed["scout"]["offer_fact"] = dict(kind="model_side_not_offered", actionable=False)
    changed["scout"].update(side="over", p_side=.35, p_over=.35, p_under=.65)
    after = ge.view(changed)
    assert after["scout"]["grade"] is None and after["scout"]["p_side"] == .35
    mem = {}
    for row in (prior, after):
        body = encode(dict(sport="soccer", records=[row]))
        item = coverage.measure("soccer", body, body)
        lost, _, _ = coverage._sample_losses(item, mem, datetime.now(timezone.utc).timestamp())
    assert lost["letters"] == 1


@pytest.mark.parametrize("units", ["0", "1"])
def test_grader_off_leaves_raw_history_unstaked(monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    rec = waiting()
    assert ge.member_row("soccer", rec) is rec
    assert not rec["scout"]["grade"] and not rec["scout"]["units"]
    assert not sq.pool(ge.for_slips("soccer", [rec]), research_ok=True)[0]

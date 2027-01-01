"""Last-mile NHL history from the current worker only. No second book required."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_reverified as proof
from sports.new_sports import identity, member
from sports.tests.test_nhl_pending_form_1226 import NOW, at, facts
from sports.tests.test_nhl_position_1227 import seal

UD = wire.UD


@pytest.fixture
def slate(monkeypatch):
    for name in (proof.SWITCH, "SCOUT_RESEARCH_1220", "SCOUT_QUOTE_HISTORY", "SCOUT_NEWSPORT_MEMBER_NHL",
                 "SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS", "SCOUT_NS_CLOCK_1228"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    clock = [NOW.timestamp() + 2]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(web, "_SNAP", {})
    raw, _, events, players, _ = facts()
    games = [[f"nhl:nhl:{201+i}", at(-86400*(i+1)), 8, n] for i,n in enumerate((1, 0, 0, 2, 0))]

    def make(stat="goals", label="Anytime Goalscorer", line=.5, **more):
        o = seal(dict(raw, identity_status="provider_only", stat=stat, label=label, line=line, **more))
        resolved = identity.resolve(o, events, players, now=at(0))
        packet = proof.issue(o, at(0), resolved, deepcopy(games))
        assert packet
        row = member._bare_row("nhl", wire.rid(o), o, NOW, pending=True)
        return row, packet

    row, packet = make()
    key = UD, row["row_id"]
    doc = dict(sport="nhl", schema=web.SCHEMA, built_at=at(0), source=dict(last_success=at(-12)),
               feeds={UD:dict(state="ok", at=at(-2))}, rows=[row])
    doc[proof.FIELD] = {key[1]:packet}
    calls = []

    def call(*args, **kw):
        calls.append(kw)
        return deepcopy(doc), "etag"

    monkeypatch.setattr(web.remote, "call", call)
    monkeypatch.setattr(web.remote, "same_on", lambda: True)

    def snap():
        assert web._build(None, "nhl")[0] == 200
        return web._SNAP["nhl"]

    return SimpleNamespace(doc=doc, row=row, packet=packet, games=games, clock=clock, key=key,
                           snap=snap, make=make, calls=calls)


def test_recounts_only_and_keeps_pending_price_and_grade(slate, monkeypatch):
    s = slate
    original = deepcopy(s.doc)
    with monkeypatch.context() as mp:
        mp.setenv(proof.SWITCH, "0")
        before = s.snap()
    after = s.snap()
    assert original == s.doc and before["price_flags"] != after["price_flags"]
    assert "etag" not in s.calls[-1]
    item = after["index"][s.key]
    plain, rec = before["index"][s.key]["rec"], item["rec"]
    assert not plain["history"]["l10"] and rec["history"]["nhl_linked_games"] is True
    assert rec["history"]["l10"] == dict(n=5, over=2, under=3, push=0)
    assert after["coverage"]["with_history"] == 1 and after["coverage"]["pending_history"] == 0
    assert {k:v for k,v in rec.items() if k not in ("history", "history_until")} == {
        k:v for k,v in plain.items() if k != "history"}
    assert not {"identity","link","forecast","research_log","policy"} & item["row"].keys()
    assert ge._donor_until(rec, s.clock[0]) == ge._donor_until(plain, s.clock[0])
    assert ge._form(rec) is None and ge._share(rec,"over") == ge._share(plain,"over")
    old, new = [ge.view(r, now=s.clock[0]) for r in (plain, rec)]
    assert new["research_only"] and not new["slip_ok"] and new["scout"]["units"] == 0
    assert {k:v for k,v in new["scout"].items() if k != "validation"} == {
        k:v for k,v in old["scout"].items() if k != "validation"}
    assert not new.get("point_estimate") and rec["scout"]["projection"] is None
    assert new["scout"]["projection"] == old["scout"]["projection"]
    status, card = web.line_doc(None,"nhl",*s.key,after)
    assert status == 200 and card["forecast"] is None and card["record"] == rec
    assert [g["value"] for g in card["history"]["series"]] == [g[3] for g in s.games]
    assert proof.FIELD.encode() not in after["body"] and s.packet[0].encode() not in after["body"]


@pytest.mark.parametrize("cause", [
    "no_packet", "corrupt", "oversized", "wrong_offer", "no_analysis", "other_analysis", "future_source",
    "old_source", "no_source", "bad_source", "bad_feed", "older_feed", "not_pending", "not_fresh", "prior_lock",
    "inferred", "extra_quote", "with_link", "period", "reprice", "duplicate", "bad_copy", "relist", "other_role",
    "other_name", "other_team", "other_start", "other_owner", "other_player", "other_event", "inferred_sibling",
    "locked_sibling", "raw_marker", "clock_before_build", "wrong_official", "expired_analysis", "other_fixture",
])
def test_rejected_packets_leave_offers_alone(slate, monkeypatch, cause):
    s = slate
    doc, row, q = s.doc, s.row, s.row["quote"]
    packets, o = doc[proof.FIELD], row["offer"]
    sibling, _ = s.make("points", "Points", offer_id="b")
    if cause == "no_packet": doc.pop(proof.FIELD)
    if cause == "corrupt": s.packet[0] = "z"*32
    if cause == "oversized": packets.update((str(i), None) for i in range(proof.LIMIT))
    if cause == "wrong_offer": doc[proof.FIELD] = {sibling["row_id"]:s.packet}
    if cause == "no_analysis": doc["analysis_at"] = None
    if cause == "other_analysis": doc["analysis_at"] = at(-1)
    if cause == "future_source": doc["source"]["last_success"] = at(1)
    if cause == "old_source": doc["source"]["last_success"] = at(-web.SOURCE_MAX_AGE_S+web.SNAPSHOT_MAX_AGE_S-1)
    if cause == "no_source": doc.pop("source")
    if cause == "bad_source": doc["source"]["last_success"] = "bad"
    if cause == "bad_feed": doc["feeds"][UD]["state"] = "stale"
    if cause == "older_feed": doc["feeds"][UD]["at"] = at(-3)
    if cause == "not_pending": q["missing_reason"] = "forecast_stale"
    if cause == "not_fresh": q["fresh"] = False
    if cause == "prior_lock": row["source_lock"] = at(60)
    if cause == "inferred": row["inferred_roster"] = True
    if cause == "extra_quote": q["history_requirement"] = {"until":at(9)}
    if cause == "with_link": row["link"] = {"event_id":"nhl:nhl:900"}
    if cause == "period": o["scope"] = "first_period"
    if cause == "reprice": o["line"] += 1
    if cause == "duplicate": doc["rows"].append(deepcopy(row))
    if cause == "bad_copy": doc["rows"].append(dict(deepcopy(row),source_lock=at(15)))
    if cause == "relist": sibling["offer"].update(stat="goals",label="Anytime Goalscorer")
    if cause == "other_role": sibling["offer"]["role"] = "C"
    if cause == "other_name": sibling["offer"]["player"] += " Jr"
    if cause == "other_team": sibling["offer"]["team_name"] = "Another"
    if cause == "other_start": sibling["offer"]["start"] = at(8000)
    if cause == "other_fixture": sibling["offer"]["event_id"] = "nhl:underdog:777"
    if cause == "other_owner": sibling["offer"]["player_id"] = o["player_id"].replace("aa00","bb00")
    if cause == "other_player": sibling["link"] = {"player_id":"nhl:nhl:84"}
    if cause == "other_event": sibling["link"] = {"event_id":"nhl:nhl:999"}
    if cause == "inferred_sibling": sibling["inferred_roster"] = True
    if cause == "locked_sibling": sibling["source_lock"] = at(30)
    if cause == "raw_marker": row["_linked_games"] = True
    if cause == "clock_before_build": doc.update(built_at=at(1),analysis_at=at(0))
    if cause == "wrong_official": s.packet[1][3] = "nhl:nhl:100"
    if cause == "expired_analysis": s.clock[0] = NOW.timestamp()+180
    doc["rows"].append(sibling)
    with monkeypatch.context() as mp:
        mp.setenv(proof.SWITCH,"0")
        before = s.snap()
    after = s.snap()
    assert before["body"] == after["body"]
    assert "_nhl_reference" not in after["index"][s.key]["row"]


@pytest.mark.parametrize("switch", [proof.SWITCH, "SCOUT_RESEARCH_1220", "SCOUT_QUOTE_HISTORY"])
def test_disabling_drops_pinned_history_and_requires_fresh_document(slate, monkeypatch, switch):
    s = slate
    before = s.snap()
    assert web.price_state(before, *s.key) and before["index"][s.key]["rec"]["history"]["l10"]
    monkeypatch.setenv(switch,"0")
    assert not web.price_state(before, *s.key)
    assert web._price_flags("nhl") != before["price_flags"]
    code, line = web.line_doc(None,"nhl",*s.key,before)
    assert code == 200 and not line["history"]["series"]
    monkeypatch.setattr(web,"enabled",lambda: {"nhl"})
    retired = web.snapshot(SimpleNamespace(shared=lambda *a,**kw:None), "nhl")
    assert not retired["index"][s.key]["rec"]["history"]["l10"]
    assert retired["index"][s.key]["rec"]["offer"] == before["index"][s.key]["rec"]["offer"]
    assert retired["hold_rev"] != before["hold_rev"] and not retired["etag"]
    assert not s.snap()["index"][s.key]["rec"]["history"]["l10"] and "etag" not in s.calls[-1]


def test_quote_reobservation_never_renews_analysis(slate, monkeypatch):
    s = slate
    s.doc.update(analysis_at=at(0), built_at=at(70))
    s.row["offer"]["observed_at"] = s.doc["feeds"][UD]["at"] = at(70)
    s.row["quote"].update(observed_at=at(70), evaluated_at=at(70), expires_at=at(365), age_s=0.)
    s.clock[0] = NOW.timestamp()+179.9
    view = s.snap()
    assert view["history_until"] == NOW.timestamp()+180
    assert web.line_doc(None, "nhl", *s.key, view)[1]["history"]["series"]
    s.clock[0] += .1
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (web.remote._NOT_MODIFIED, None))
    assert not s.snap()["index"][s.key]["rec"]["history"]["l10"]
    assert not web.line_doc(None, "nhl", *s.key, view)[1]["history"]["series"]
    assert not web.price_state(view,*s.key)


def test_two_matching_packets_share_an_identity_without_sharing_their_tallies(slate):
    s = slate
    row, packet = s.make("blocked_shots","Blocked Shots",line=1.5,offer_id="b")
    s.doc["rows"].append(row)
    s.doc[proof.FIELD][row["row_id"]] = packet
    view = s.snap()
    assert view["coverage"]["with_history"] == 2
    assert view["index"][s.key]["rec"]["history"]["l10"]["over"] == 2
    assert view["index"][UD,row["row_id"]]["rec"]["history"]["l10"]["over"] == 1


def test_parser_to_card_after_quote_rollover(slate):
    from datetime import datetime
    from sports.new_sports import current_quotes
    from tests import test_nhl_reverified_wire_0101 as parsed

    o, resolved, games = parsed.facts()
    packet = proof.issue(o, parsed.at(), resolved, games)
    row = parsed.pending(o)
    rid = row["row_id"]
    base = dict(slate.doc, built_at=parsed.at(), source=dict(last_success=parsed.at(-20)),
                feeds={UD: dict(state="ok", at=parsed.at(-20))}, rows=[row])
    base.pop(proof.FIELD, None)
    observed = dict(o, observed_at=parsed.at(30))
    captures = {UD: (datetime.fromisoformat(parsed.at(30)), {rid: observed})}
    doc = current_quotes._combine("nhl", base, base, captures, datetime.fromisoformat(parsed.at(31)))
    assert proof.FIELD not in doc
    doc[proof.FIELD] = {rid: packet}  # A separate worker produces the sibling proof.
    slate.doc.update(doc)
    slate.clock[0] = parsed.NOW + 32
    view = slate.snap()
    status, card = web.line_doc(None, "nhl", UD, rid, view)
    assert status == 200 and card["forecast"] is None
    assert card["record"]["history_until"] == parsed.NOW + 180
    assert [g["value"] for g in card["history"]["series"]] == [g[3] for g in games]
    assert view["coverage"]["with_history"] == 1

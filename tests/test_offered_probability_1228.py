"""Separate non-actionable probabilities for the offered side only."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

import pytest
import grade_every as g
from tests.test_grade_every_1223 import NOW, body, on  # noqa: F401


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def check_views(rec, probability, kind="model"):
    sport, o = rec["sport"], rec["offer"]
    assert rec.get("offered_proof")
    raw = deepcopy(rec)
    card = json.dumps(dict(record=rec)).encode()
    rid = o["offer_id"]
    direct = json.loads(g.card_body(sport, o["platform"], rid, card))["record"]
    board = json.loads(g.board_body(sport, body(rec, sport=sport)))["records"][0]
    for member in (board, direct, g.member_row(sport, rec), g.view(board)):
        sc = member["scout"]
        assert sc["offered_estimate"] == dict(kind=kind, p=round(probability, 6), side="over",
                                             n=rec["offered_proof"][0], model_grade="D", until=sc["alternate_until"])
        assert sc["units"] == sc["units_model"] == 0 and not member["slip_ok"]
        assert sc["grade"] is None and sc["side"] == raw["scout"]["side"]
        assert sc["p_side"] == raw["scout"]["p_side"]
        assert not g.view(member, now=sc["alternate_until"])["scout"].get("offered_estimate")
    assert rec == raw
    for v in g.for_slips(sport, [board, raw]):
        assert not v.get("slip_ok") and not v["scout"].get("units") and not v["scout"].get("grade")
    for field, name, val in (("offer", "revision", "changed"), ("offer", "line", 3.25),
                             ("player", "id", "nba:player:espn:12"), ("event", "lock_utc", stamp(NOW)),
                             ("market", "period", "first_half"), ("market", "stat", "other"),
                             ("scout", "read_rev", "newer"), ("scout", "chance_withheld", True),
                             ("scout", "p_over", .33), ("scout", "reliability", "held")):
        bad = deepcopy(board)
        bad[field][name] = val
        assert "offered_estimate" not in g.view(bad)["scout"]
    return board


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("which,hits,probability", [(0,1,5/28), (1,0,.5/21), (1,3,3.5/21)])
def test_binary_milestone_exact_lookup_lead_and_card(monkeypatch, units, which, hits, probability):
    from history_point import ladders, nba_forms
    import workspace_listings as w
    from tests import test_nba_binary_history_1226 as nba
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    monkeypatch.setattr(nba, "NOW", NOW)
    base, offerings = nba.slate()
    offer = offerings[which][1]
    token = nba_forms._key(nba_forms._milestone(offer), offer[8])
    proof_time = NOW - 2397
    games = [[stamp(NOW-86400*i)[:10], "DEN", int(i <= hits)] for i in range(1, 21)]
    item = ["101", games, None]
    sealed = [nba_forms._checksum(token, proof_time, item), item]
    proof = dict(at=proof_time, series={}, league="nba", v=1, nba_milestones={token: sealed})
    book = dict(league="nba", book="prizepicks", at=NOW-1, v=1, rows=[base], ladders=ladders.pack(offerings, [base]))
    start = stamp(base[1])
    event = dict(id="nba:espn:123", id_kind="canonical", status="scheduled", start_utc=start, lock_utc=start,
                 teams=["GSW", "DEN"], competition="NBA")
    snap = dict(index={("other", "test"): dict(e="123", start=start, rec=json.dumps({"event": event}))})
    def build():
        built = w.build("nba", snap, dict(books=[book], research=proof), NOW)
        raw = next(r for r in json.loads(built["body"])["records"] if r["market"]["stat"] == offer[8])
        return built, raw
    built, raw = build()
    rec = check_views(raw, probability, "binary")
    bad_label = deepcopy(raw)
    bad_label["market"]["stat_label"] = offerings[1-which][1][9]
    g.bind_offered(bad_label, *bad_label["offered_proof"][:3])
    assert not g.view(bad_label)["scout"].get("offered_estimate")
    assert rec["scout"]["alternate_until"] == NOW + 3
    assert rec["scout"]["projection"] is None and not rec.get("point_estimate")
    code, card = w.line(built, "prizepicks", raw["offer"]["offer_id"])
    assert code == 200 and json.loads(card)["record"]["offered_proof"] == raw["offered_proof"]
    games[-1][2] = 2
    sealed[0] = nba_forms._checksum(token, proof_time, item)
    assert "offered_proof" not in build()[1]


@pytest.mark.parametrize("sport", ["cfb", "cbb"])
def test_worker_policy_chance_must_agree_with_joined_forecast(monkeypatch, sport):
    import workspace_newsports as web
    from offer_contracts import new_sports_prices as prices
    o = dict(sport=sport, platform="underdog", offer_id="10", observed_at=stamp(NOW-30),
             revision="a"*64, player="Real Player", team="AL", opponent="GA", teams=["GA","AL"],
             sides={"over":{"multiplier":.85}}, variant="standard", start=stamp(NOW+6000), stat="points",
             scope="full_game", line=15.5)
    f = dict(id="nsf-"+"b"*32, version="ns-base-3", forecast_at=stamp(NOW-100), artifact_sha256="a"*64,
             sample=9, p_over=.37, p_under=.63, p_push=0, projection=12.5)
    j = dict(expires_at=stamp(NOW+45), quote_fresh=True, quote_observed_at=o["observed_at"], evaluated_at=stamp(NOW-1),
             forecast_confirmed_at=stamp(NOW-50), source_checked_at=stamp(NOW-70),
             offer_revision=o["revision"], forecast_receipt_id=f["id"], model_version=f["version"],
             artifact_sha256=f["artifact_sha256"])
    identity = dict(event_id=sport+":espn:4", player_id=sport+":espn:5", proof_sha256="c"*64,
                    source="espn", checked_at=stamp(NOW-100))
    policy = dict(letters=False, slip_ok=False, stake_units=0, chances=dict(over=.37))
    row = dict(offer=o, forecast=f, identity=identity, join=j, row_id=prices.rid(o), policy=policy,
               history=dict(windows=dict(l20=dict(n=9, over=4, under=5, push=0))))
    doc = dict(schema=web.SCHEMA, sport=sport, built_at=stamp(NOW-1), rows=[row],
               feeds=dict(underdog=dict(state="ok", at=o["observed_at"])))
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw:(doc, None))
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    def build():
        return json.loads(web._build(None, sport)[1])["records"][0]
    out = check_views(build(), .37)
    assert out["scout"]["alternate_until"] == NOW+45 and out["scout"]["side"] is None
    policy["chances"]["over"] = .4
    assert "offered_proof" not in build()


@pytest.mark.parametrize("p", [.04, .37])
def test_offered_soccer_estimate_never_reconstructs_an_omitted_inverse(monkeypatch, p):
    import workspace_expansion as web
    from offer_contracts import expansion_context as context, expansion_reliability as rel
    app, start = "underdog", stamp(NOW+7200)
    ident = dict(event_id="soccer:espn:eng.1:13:13", player_id="soccer:player:espn:27", competition="eng.1")
    offer = dict(platform=app, sport="soccer", offer_id="uleg", revision="a"*64, stat="goals", label="Goals",
                 scope="full_game", player="First Player", team="Example FC", opponent="Rivals",
                 event_id="soccer:underdog:12", player_id="soccer:underdog:9", match="Example FC vs Rivals",
                 line=.5, start=start, observed_at=stamp(NOW-30), variant="balanced", sides={"over":{"multiplier":1.2}})
    research = dict(identity=ident, scope="regulation", fixture_binding=context.binding(offer), checked_at=stamp(NOW-60),
                    event=dict(event_id=ident["event_id"], status="scheduled", start=start),
                    games=[dict(event_id=str(i), date=stamp(NOW-86400*i), known_at=stamp(NOW-86400*i+11),
                                opponent="A Team", source="espn", value=i%2) for i in range(1, 12)])
    f = dict(identity=ident, sport="soccer", platform=app, stat=offer["stat"], scope="full_game", history_scope="regulation",
             offer_id=offer["offer_id"], offer_revision=offer["revision"], id="issued", model_version=rel.COUNT,
             start=start, made_at=stamp(NOW-100), sample=11, grade="Lean", projection=.22, p_over=p,
             p_under=1-p, p_side=p, p_push=0, side="over", range80=[0,2], grade_reason=[], stake_reason="Held.",
             calibrated=False, line=offer["line"])
    key = hashlib.sha256(json.dumps(["soccer",app,offer["offer_id"],offer["revision"]],separators=(",",":")).encode()).hexdigest()
    doc = rel.publication(dict(sport="soccer", offers=[offer], research={web._key(offer):research}, forecasts={key:f},
                               built_at=stamp(NOW-1), forecasts_at=stamp(NOW-2), sources={app:dict(ok=True,checked_at=stamp(NOW-2))}))
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setattr(web, "_current_document", lambda *a, **k:(doc,False))
    for field in ("_SNAP", "_LINKED", "_TAG", "_WATCH"):
        monkeypatch.setattr(web, field, {})
    def build():
        return json.loads(web._build(None, "soccer")[1])["records"][0]
    raw = build()
    out = check_views(raw, p)
    s = out["scout"]
    assert s["alternate_until"] == NOW+270
    assert s["offer_fact"]["actionable"] is False
    if p < .15:
        assert s["p_under"] is None and "model_p" not in s["offer_fact"]
        assert s["offer_fact"]["chance_withheld"] and s["p_over"] == p
    doc["forecasts"][key]["sample"] = 0
    assert not build().get("offered_proof")

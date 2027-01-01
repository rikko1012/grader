"""Only current UD siblings can witness a detached, full-game PP history."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire
from sports.new_sports import current_quotes
from sports.tests.test_nhl_position_1227 import build, fixture, seal
from tests.test_nhl_linked_games_1229 import NOW, PP, UD, at, pack as pack_demon

MARKETS = {"assists": ("Assists", "Assists"), "goals": ("Anytime Goalscorer", "Goals"),
           "blocked_shots": ("Blocked Shots", "Blocked Shots"),
           "points": ("Points", "Points"), "shots_on_goal": ("Shots on Goal", "Shots On Goal")}


def pack(other, checked, log):
    packed = pack_demon(other, checked, log)
    if other["variant"] == "goblin":
        choices = [["goblin", other["line"], 1]]
        packed[1] = [wire.seal(other, choices), choices]
    return packed


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    path = tmp_path_factory.mktemp("nhl")
    with pytest.MonkeyPatch.context() as mp:
        fixture(path, mp, book="C", official="C")
        return build(path, on="0")


@pytest.fixture(scope="module")
def defender(tmp_path_factory):
    path = tmp_path_factory.mktemp("nhl_blocks")
    with pytest.MonkeyPatch.context() as mp:
        fixture(path, mp, book="D", official="D")
        return build(path, on="0")


def _seal(offer):
    offer["revision"] = seal(dict(offer, identity_status="provider_only"))["revision"]


@pytest.fixture
def setup(monkeypatch, original, request):
    clock = [NOW.timestamp() + 2]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(web, "_SNAP", {})
    for key in ("SCOUT_NHL_LINKED_GAMES_1229", "SCOUT_QUOTE_HISTORY",
                "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS"):
        monkeypatch.setenv(key, "1")

    def make(mode="assists", seen=1):
        base = deepcopy(request.getfixturevalue("defender") if mode == "blocked_shots" else original)
        main, blank = base["rows"][:2]
        base["rows"] = [main]    # The worker did not supply a row at the pending price.
        if mode == "shots_on_goal":
            main["offer"].update(stat="assists", label="Assists")
            _seal(main["offer"])
            main["join"]["offer_revision"] = main["offer"]["revision"]
        o = dict(blank["offer"], observed_at=at(seen), stat=mode, scope="full_game", label=MARKETS[mode][0])
        _seal(o)
        current = {main["row_id"]: dict(main["offer"], observed_at=at(seen)), blank["row_id"]: o}
        doc = current_quotes._combine("nhl", base, base, {UD: (NOW + timedelta(seconds=seen), current)},
                                      NOW + timedelta(seconds=2))
        doc["feeds"][PP] = {"state": "ok", "at": at(-2)}
        target = next(r for r in doc["rows"] if r["row_id"] == blank["row_id"])
        anchor = next(r for r in doc["rows"] if r is not target)
        assert "link" not in target and target["quote"]["missing_reason"] == "refresh_pending"
        pp = dict(o, platform=PP, stat=mode, label=MARKETS[mode][1], player_id="nhl:prizepicks:12",
                  event_id="nhl:prizepicks:10", role="F", offer_id="456", variant="demon", line=1.5,
                  revision="f"*64, observed_at=at(-2), sides={"over": {"multiplier": None}})
        if mode == "blocked_shots":
            pp.update(role="D", variant="goblin")
        log = {k: main["identity"][k] for k in ("event_id", "player_id")}
        log.update(stat=mode, scope="full_game",
                   games=[[f"nhl:nhl:{i+201}", at(-86400*(1+i)), 8, n] for i,n in enumerate([0,1,2,0,0])])
        doc["research_prices"] = {PP: dict(sport="nhl", platform=PP, seen=at(-2),
                                           other=[pack(pp, base["built_at"], log)])}
        monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (deepcopy(doc), "etag"))

        def snap():
            assert web._build(None, "nhl")[0] == 200
            return web._SNAP["nhl"]
        return doc, target, anchor, pp, log, clock, snap, (UD, target["row_id"])
    return make


@pytest.mark.parametrize("mode", MARKETS)
@pytest.mark.parametrize("seen", [-2, 1])
def test_only_the_comparison_appears(setup, monkeypatch, mode, seen):
    d, target, anchor, peer, log, clock, snap, k = setup(mode, seen)
    original = deepcopy(d)
    with monkeypatch.context() as mp:
        mp.setenv("SCOUT_NHL_LINKED_GAMES_1229", "0")
        off = snap()
    on = snap()
    assert d == original and off["index"].keys() == on["index"].keys()
    assert on["coverage"]["with_history"] == 1 + off["coverage"]["with_history"]
    before, item = off["index"][k]["rec"], on["index"][k]
    r = item["rec"]
    assert not before["history"]["l10"] and r["history"]["nhl_linked_games"] is True
    assert r["history"]["l10"] == dict(n=5, over=2, under=3, push=0)
    assert on["index"][PP,wire.rid(peer)]["rec"]["history"]["l10"]["over"] == 1
    assert {a:v for a,v in r.items() if a not in ("history", "history_until")} == {
        a:v for a,v in before.items() if a != "history"}
    assert not {"link", "identity", "forecast", "research_log"} & item["row"].keys()
    assert item["row"]["quote"] == target["quote"]
    assert ge._donor_until(r, clock[0]) == ge._donor_until(before, clock[0]) and ge._form(r) is None
    assert ge._share(r, "over") == ge._share(before, "over")
    baseline, amended = [ge.view(x, now=clock[0]) for x in (before, r)]
    assert amended["research_only"] and not amended["slip_ok"] and amended["scout"]["units"] == 0
    assert {k:v for k,v in amended["scout"].items() if k != "validation"} == {
        k:v for k,v in baseline["scout"].items() if k != "validation"}
    assert all(v["rec"] == off["index"][key]["rec"] for key,v in on["index"].items() if key != k)
    status, card = web.line_doc(None, "nhl", *k, on)
    assert status == 200 and card["forecast"] is None and card["record"] == r
    assert [g["value"] for g in card["history"]["series"]] == [g[3] for g in log["games"]]


@pytest.mark.parametrize("cause", [
    "no_analysis", "explicit_null", "no_sibling", "no_history", "wrong_stat", "period", "wrong_role",
    "new_raw_player", "new_raw_event", "duplicate", "rejected", "missing", "original_wrong_id", "bad_target",
    "bad_sibling", "new_anchor_clock", "new_price_clock", "bad_actor", "alias", "ambiguous", "hold",
    "inferred", "replaced", "old_anchor", "disabled", "forecast", "donor_id", "wrong_game", "prior",
    "negative", "too_late", "corrupt", "second_source", "stale", "missing_quote", "other_payload",
    "other_source", "other_raw_id", "renewal_skew", "unreadable_source", "renamed_team",
])
def test_no_substitutions(setup, monkeypatch, cause):
    d, q, a, p, log, clock, snap, k = setup()
    o, m = q["offer"], a["offer"]
    if cause == "no_analysis": d.pop("analysis_at")
    if cause == "explicit_null": d["analysis_at"] = None
    if cause == "no_sibling": d["rows"].remove(a)
    if cause == "no_history": log["games"] = []
    if cause == "wrong_stat": log["stat"] = "goals"
    if cause == "period": p["scope"] = log["scope"] = "first_period"
    if cause == "wrong_role": p["role"] = "D"
    if cause == "new_raw_player": o["player_id"] = o["player_id"].replace("aa00","bb00")
    if cause == "new_raw_event": o["event_id"] = "nhl:underdog:99"
    if cause == "duplicate": d["rows"].append(deepcopy(a))
    if cause == "rejected": d["rows"].append(dict(a, source_lock=at(70)))
    if cause == "missing": q["quote"].pop("missing_reason")
    if cause == "original_wrong_id": a["identity"]["event_id"] = "nhl:nhl:999"
    if cause == "new_anchor_clock": a["join"]["evaluated_at"] = at(1)
    if cause == "new_price_clock": q["quote"]["evaluated_at"] = at(5)
    if cause == "bad_actor": o["team_name"] = "Unexpected"
    if cause == "alias": p["player"] += " A"
    if cause == "ambiguous": d["rows"].append(dict(a, identity=dict(a["identity"],player_id="nhl:nhl:66")))
    if cause == "hold": q["source_lock"] = at(110)
    if cause == "inferred": a["inferred_roster"] = True
    if cause == "replaced": d["feeds"][UD]["at"] = at(2)
    if cause == "old_anchor": a["identity"]["checked_at"] = at(-21600)
    if cause == "disabled": monkeypatch.setenv("SCOUT_QUOTE_HISTORY","0")
    if cause == "forecast": q["quote"]["missing_reason"] = "forecast_stale"
    if cause == "donor_id": log["player_id"] = "nhl:nhl:56"
    if cause == "wrong_game": log["games"][1][0] = log["event_id"]
    if cause == "prior": log["prior_only"] = True
    if cause == "negative": log["games"][0][-1] = -1
    if cause == "too_late": log["games"][0][1] = at(1)
    if cause == "stale": clock[0] = NOW.timestamp() + 180
    if cause == "missing_quote": q["quote"]["fresh"] = False
    if cause == "other_payload": q["quote"]["history_requirement"] = {"until":at(3)}
    if cause == "other_source": d["source"]["last_success"] = at(-100)
    if cause == "unreadable_source": d.pop("source")
    if cause == "renewal_skew": d["built_at"] = at(0)
    if cause == "renamed_team": o["opponent_name"] = "Other"
    if cause == "other_raw_id":
        alias = deepcopy(a)
        alias["offer"].update(offer_id="e", player_id=m["player_id"].replace("aa00", "bb00"))
        _seal(alias["offer"])
        alias["join"]["offer_revision"] = alias["offer"]["revision"]
        alias["row_id"] = wire.rid(alias["offer"])
        d["rows"].append(alias)
    _seal(o)
    if cause == "bad_target": o["revision"] = "7"*64
    if cause == "bad_sibling": m["revision"] = a["join"]["offer_revision"] = "a"*64
    data = d["research_prices"][PP]["other"]
    data[0] = pack(p, at(0), log)
    if cause == "corrupt": data[0][2][0] = "f"*64
    if cause == "second_source": data.append(pack(dict(p,offer_id="934"),at(0),log))
    item = snap()["index"][k]
    assert not item["rec"]["history"].get("l10") and "_nhl_reference" not in item["row"]


@pytest.mark.parametrize("issue", ["role", "stat", "label", "scope", "stale", "missing"])
def test_blocks_require_the_exact_full_game_defender(setup, issue):
    doc, row, anchor, pp, log, clock, snap, key = setup("blocked_shots")
    if issue == "role":
        pp["role"] = "F"
    elif issue == "stat":
        pp["stat"] = log["stat"] = "shots_on_goal"
        pp["label"] = "Shots On Goal"
    elif issue == "label":
        pp["label"] = "Blocks + Hits"
    elif issue == "scope":
        pp["scope"] = log["scope"] = "first_period"
    elif issue == "stale":
        clock[0] = NOW.timestamp() + 180
    else:
        doc["rows"].remove(anchor)
    doc["research_prices"][PP]["other"][0] = pack(pp, at(0), log)
    assert not snap()["index"][key]["rec"]["history"].get("l10")


@pytest.mark.parametrize("first", ["analysis", "sibling", "identity", "price"])
def test_no_renewal_after_the_original_clock(setup, first):
    d, q, a, p, log, clock, snap, k = setup()
    if first == "sibling": a["join"]["expires_at"] = at(15)
    if first == "identity": a["identity"]["checked_at"] = at(-21600+15)
    if first == "price": q["quote"]["expires_at"] = at(15)
    end = NOW.timestamp() + (180 if first == "analysis" else 15)
    current = snap()
    assert current["index"][k]["rec"]["history_until"] == end
    clock[0] = end - .001
    assert web.line_doc(None,"nhl",*k,current)[1]["history"]["series"]
    clock[0] = end
    status, card = web.line_doc(None,"nhl",*k,current)
    if first == "price":
        assert status != 200
    else:
        assert status == 200 and not card["history"]["series"]
        assert not snap()["index"][k]["rec"]["history"]["l10"]

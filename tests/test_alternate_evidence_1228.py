"""Exact-line research must never authorize a recommendation or escape its evidence clock."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, on, read, row  # noqa: F401


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def rung():
    r = row(sport="nhl", app="prizepicks", stat="shots_on_goal", line=3.5, lt="demon",
            under=None, slip_ok=False, research_only=True, view_only=True, price_ladder_only=True,
            inventory_until=NOW + 120, scout={"units": 0, "read_rev": "no-forecast"},
            point_estimate=dict(model="history-p1", n=20, through=stamp(NOW-86400)[:10], projection=3.24))
    r["event"].update(id="nhl:nhl:12", id_kind="canonical", teams=["MIN", "VGK"])
    r["player"].update(team="MIN", opponent="VGK", id="nhl:nhl:55", key="nhl:nhl:55")
    r["key"] = "nhl:nhl:12|nhl:nhl:55|shots_on_goal|full_game|3.5"
    r["offer"].update(seen_at=stamp(NOW-60), revision_kind="exact", revision="5"*64)
    r["history"] = dict(scope="full_game", avg=3.4, l5=dict(n=5, over=3, under=2, push=0),
                        l10=dict(n=10, over=5, under=5, push=0), l20=dict(n=20, over=7, under=13, push=0))
    return r


@pytest.mark.parametrize("line", [3, 3.0, 3.5])
def test_alternate_requires_the_producers_exact_line_text(line):
    r = rung()
    r["offer"]["line"] = line
    base = r["key"].rsplit("|", 1)[0] + "|"
    r["key"] = base + str(line)
    assert g._alternate_read(r, NOW)[:3] == (7, 13, 0)
    assert not g.view(r)["slip_ok"] and not g.view(r)["scout"]["units"]
    changed = deepcopy(r)
    changed["offer"]["line"] = line + .000001
    assert g._alternate_read(changed, NOW) is None
    for spelling in ("3.000", "3.500", "3e0", "3.000001", "3.499999"):
        assert g._alternate_read(dict(r, key=base + spelling), NOW) is None


def card(doc):
    return json.loads(g.card_body("nhl", "prizepicks", "o1", doc))["record"]


def test_offer_only_over_below_even_never_shows_unavailable_under():
    r = rung()
    original = deepcopy(r)
    uncached = card(json.dumps(dict(record=r)).encode())
    board = read(g.board_body("nhl", body(r)))["o1"]
    assert r == original
    for out in (uncached, board, g.member_row("nhl", r), g.view(board)):
        s = out["scout"]
        assert s["projection"] == 3.24 and s["validation"]["kind"] == "alternate_history"
        assert s["p_side"] == s["p_over"] == round(9/24, 6) and s["p_under"] is None
        assert s["side"] == "over" and s["model_grade"] == "D" and s["grade"] is None
        assert s["hold"]["code"] == "std_line" and s["units"] == s["units_model"] == 0
        assert out["view_only"] and out["research_only"] and not out["slip_ok"]
    assert not g.for_slips("nhl", [board])[0]["slip_ok"]


def test_two_sides_push_mass_and_payout_independence():
    r = rung()
    r["offer"]["line"] = 3.
    r["key"] = r["key"].replace("|3.5", "|3")
    r["offer"]["under"]["offered"] = True
    r["history"]["l20"].update(under=11, push=2)
    s = g.view(r)["scout"]
    assert s["p_side"] == s["p_under"] == round(13/22, 6)
    assert s["p_push"] == .1 and s["side"] == "under"
    assert s["model_grade"] == g.letter("nhl", s["p_side"], 1.)
    r["offer"]["over"]["payout"] = .1
    r["offer"]["under"]["payout"] = 8.
    assert g.view(r)["scout"] == s


@pytest.mark.parametrize("field,value", [
    ("market.period", "first_period"), ("market.stat", "goals"), ("market.stat", "pp_fantasy"),
    ("history.scope", "first_period"), ("history.nhl_position_reference", True),
    ("history.prior_only", True), ("history.l20.over", True), ("history.l20.n", 19),
    ("history.l10.under", 99), ("history.l5.over", -1), ("player.id", "nhl:nhl:77"),
    ("player.team", "BOS"), ("event.id", "nhl:nhl:13"), ("event.status", "cancelled"),
    ("event.lock_utc", stamp(NOW)), ("event.start_utc", stamp(NOW)), ("offer.seen_at", stamp(NOW+1)),
    ("point_estimate.through", stamp(NOW)[:10]), ("point_estimate.n", 4),
    ("point_estimate.projection", float("inf")), ("point_estimate.previous_clubs_only", True),
    ("point_estimate.model", "unknown"), ("scout.chance_withheld", True), ("scout.reliability", "held"),
    ("offer.revision", ""), ("offer.platform", "underdog"), ("price_pending", True),
    ("inventory_until", NOW), ("history_until", NOW), ("stale", True), ("sport", "cfb"),
])
def test_publication_mismatch_never_grades(field, value):
    rec = rung()
    node = rec
    *fields, last = field.split(".")
    for key in fields:
        node = node[key]
    node[last] = value
    s = g.view(rec)["scout"]
    assert s.get("model_grade") is s.get("p_side") is None and not s.get("units")


def test_exact_sport_model_wins_but_another_start_or_display_copy_cannot():
    r = rung()
    src = deepcopy(r)
    src.pop("price_ladder_only")
    src["offer"].update(platform="underdog", offer_id="o2")
    src["offer"]["under"]["offered"] = True
    src["market"]["line_type"] = "standard"
    src["scout"].update(side="over", p_side=.56, p_over=.56, p_under=.44, hold=None, grade="B",
                        model_version="ns-base-3", read_rev="native", forecast_at=stamp(NOW-30))
    def result():
        return read(g.build("nhl", body(r, src), now=NOW)[0])["o1"]["scout"]
    assert result()["p_side"] == .56 and result()["model_grade"] == "B"
    src["scout"].update(ap="payout")
    assert result()["p_side"] == round(9/24, 6)
    src["scout"].pop("ap")
    src["event"].update(start_utc=stamp(NOW+3000))
    assert result()["p_side"] == round(9/24, 6)


@pytest.mark.parametrize("field", ["history_until", "inventory_until", "lock_utc", "expires_at"])
def test_exact_expiry_of_hot_card_board_and_revisited_results(monkeypatch, field):
    r = rung()
    if field == "lock_utc":
        r["event"][field] = stamp(NOW+3)
    elif field == "expires_at":
        r["offer"][field] = stamp(NOW+3)
    else:
        r[field] = NOW+3
    raw, doc = body(r), json.dumps(dict(record=r)).encode()
    hot = g.board_body("nhl", raw)
    assert g.cache_limits("nhl", hot) == (NOW+3, NOW+3)
    shown = read(hot)["o1"]
    assert card(doc)["scout"]["p_side"] == shown["scout"]["p_side"] == round(9/24, 6)
    monkeypatch.setattr(g.time, "time", lambda: NOW+3)
    for out in (card(doc), read(g.board_body("nhl", raw))["o1"], g.view(shown)):
        assert out["scout"].get("model_grade") is out["scout"]["p_side"] is None


@pytest.mark.parametrize("tie", ["projection", "decisions"])
def test_exact_tie_no_recommendation_on_uncached_card_or_slip(tie):
    r = rung()
    if tie == "projection":
        r["point_estimate"]["projection"] = r["offer"]["line"]
    else:
        r["history"]["l20"].update(over=10, under=10)
    shown = card(json.dumps(dict(record=r)).encode())
    for out in (shown, g.member_row("nhl", r), g.for_slips("nhl", [shown])[0]):
        s = out["scout"]
        assert s["side"] is s["p_side"] is s.get("model_grade") is s["grade"] is None
        assert s["units"] == 0 and not out["slip_ok"]


def test_real_one_way_decided_tie_and_cached_lean_have_no_uncached_recommendation():
    # Kaprizov 1P SOG in fresh-z28last. Ten of twenty, same .84 one-sided multiplier.
    r = row(sport="nhl", stat="shots_on_goal", period="first_period", line=.5, over=.84, under=None,
            history=dict(scope="first_period", avg=.5, l20=dict(n=20, over=10, under=10, push=0)),
            scout={"read_rev": "no-forecast"}, point_estimate=dict(model="history-p1", n=20, projection=.64))
    old = deepcopy(r)
    old["scout"].update(ap="share", ga=g.MARK, p_side=.5, p_over=.5, p_under=.5, side="over",
                        grade="Lean", hold=None, units=0, projection=.64)
    for rec in (r, old):
        shown = json.loads(g.card_body("nhl", "underdog", "o1", json.dumps(dict(record=rec)).encode()))["record"]
        for out in (shown, g.view(rec), g.member_row("nhl", old), g.for_slips("nhl", [old])[0]):
            s = out["scout"]
            assert s["side"] is s["p_side"] is s["grade"] is None
            assert s["units"] == 0 and not out["slip_ok"]


def test_renewed_period_price_does_not_extend_sealed_analysis(monkeypatch):
    from offer_contracts import new_sports_prices as wire, nhl_period
    from sports.tests.test_pp_nhl_period_research_1226 import item, offer
    import workspace_newsports as web
    for k in ("SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(k, "1")
    start, seen, at = stamp(NOW+3600), stamp(NOW-10), stamp(NOW-160)
    o = offer(start=start, observed_at=seen)
    log = dict(event_id="nhl:nhl:900", player_id="nhl:nhl:4", scope=o["scope"], stat=o["stat"],
               verified_splits=True, games=[[f"nhl:nhl:{i}", stamp(NOW-86400*i), 2, int(i!=1)] for i in range(1, 7)])
    proof = ["D", 1, 2, start, at, at]
    log["nhl_1p"] = [nhl_period.seal(o, log, at, proof), proof]
    entry = item(o)
    entry[2] = [wire.digest(["nhl", seen, entry[0], at, start, log]), at, start, log]
    source, opts = wire.extra("nhl", seen, entry, NOW)
    raw = web._ladder_record(source, "nhl", len(opts[1]), now=NOW)
    due = NOW-160+wire.ANALYSIS_LIFE
    assert raw["history_until"] == due < raw["inventory_until"]
    assert raw["point_estimate"]["n"] == 6 and "point" not in log
    shown = g.view(raw)
    assert shown["scout"]["alternate_until"] == due
    assert shown["scout"]["p_side"] == round(6/8, 6) and shown["scout"]["validation"]["label"] == "Recent form"
    assert g.view(shown, now=due)["scout"]["p_side"] is None
    assert "point_estimate" not in g.view(shown, now=due)
    assert "point_estimate" not in web._ladder_record(source, "nhl", len(opts[1]), now=due)
    for field in ("listed_ids", "scope"):
        bad = deepcopy(raw)
        bad["history"].pop(field)
        assert g.view(bad)["scout"]["p_side"] is None
    source["research_log"]["games"][0][3] += 1
    assert "point_estimate" not in web._ladder_record(source, "nhl", len(opts[1]), now=NOW)


def test_soccer_regulation_requires_own_identity_scope_and_live_proof(monkeypatch):
    r = rung()
    r.update(sport="soccer", history_until=NOW + 3)
    r["scout"].update(read_rev="history-only")
    r["market"].update(stat="assists", stat_label="Assists")
    r["history"].update(scope="regulation", verified_regulation=True)
    r["event"].update(id="soccer:espn:eng.2:19:19", competition="eng.2")
    r["player"].update(id="soccer:player:espn:55", key="soccer:player:espn:55")
    r["key"] = "soccer:espn:eng.2:19:19|soccer:player:espn:55|assists|full_game|3.5"
    raw = body(r, sport="soccer")
    shown = read(g.board_body("soccer", raw))["o1"]
    assert shown["scout"]["model_grade"] == "D" and shown["scout"]["alternate_until"] == NOW+3
    for key, field, value in (("event", "competition", "ita.1"), ("history", "scope", "full_game"),
                              ("history", "verified_regulation", 1), ("player", "id", "soccer:player:espn:66")):
        bad = deepcopy(r)
        bad[key][field] = value
        assert g.view(bad)["scout"]["p_side"] is None
    assert not g.view(dict(r, history_until=None))["scout"].get("model_grade")
    monkeypatch.setattr(g.time, "time", lambda: NOW+3)
    for out in (g.view(shown), read(g.board_body("soccer", raw))["o1"], g.member_row("soccer", r),
                g.for_slips("soccer", [shown])[0]):
        assert not out["scout"].get("model_grade") and not out["scout"].get("p_side") and not out["slip_ok"]

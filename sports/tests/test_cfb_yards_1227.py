"""cfb-yards-1: from the stored box scores to the member's row. One distribution for every app's line, 0U, and nothing else moves."""
import json
import math
import random

import pytest

import grade_every
import workspace_newsports as web
import workspace_points
from sports.new_sports import cfb_yards as cy
from sports.new_sports import forecast, identity, member, member_research, store
from sports.tests.test_usage_trials_1214 import T, _fixture, stamp

OFF = "SPORTS_PROJ_CFBYARDS_1227"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setenv(OFF, "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")


def build(tmp_path, monkeypatch, lines, games=8, change=None):
    """A back's board: lines = (app, stat, line, sides, variant)."""
    fixtures, doc, box = _fixture(tmp_path, "cfb")
    base = tmp_path / "cfb"
    first = doc["rows"][0]["offer"]
    first.update(role="RB")
    for folder, name, content in (("calendar", "today", {"events": fixtures[0]}), ("rosters", "11", {"players": fixtures[1]})):
        (base / folder).mkdir(exist_ok=True)
        (base / folder / (name + ".json")).write_text(json.dumps(dict(content, observed_at=stamp(0))))
    for old in base.glob("history.db*"):
        old.unlink()
    rows = []
    for i in range(1, games + 1):
        r = box(50 + i, 0, -7 * 24 * i + 5, -7 * 24 * i)
        r["stats"] = dict(rush_att=14 - i % 3, rush_yds=70 - 9 * (i % 4), rec=3 + i % 2, rec_yds=22 + 5 * (i % 3))
        if change:
            change(r, i)
        rows.append(r)
    store.append(base / "history.db", rows)
    offers = [dict(first, offer_id=f"o{n}", platform=app, stat=stat, line=line, sides=sides, variant=variant, player_id=f"cfb:{app}:p",
                   event_id=f"cfb:{app}:g") for n, (app, stat, line, sides, variant) in enumerate(lines)]
    for app, name in (("prizepicks", "offers.json"), ("underdog", "underdog-offers.json")):
        mine = [o for o in offers if o["platform"] == app]
        if mine:
            (base / name).write_text(json.dumps(dict(sport="cfb", offers=mine, built_at=stamp(0))))
    monkeypatch.setattr(member, "source_success", lambda *_: T.timestamp() - 10)
    return member.build(tmp_path, "cfb", now=T)


TWO = {"over": {}, "under": {}}
LINES = [("prizepicks", s, x, TWO, "standard") for s, x in (("rush_yds", 45.5), ("rec_yds", 24.5), ("rush_rec_yds", 80.5), ("rec", 3.5))]


def packets(doc):
    return {(r["offer"]["stat"], r["offer"]["line"]): r[cy.FIELD] for r in doc["rows"] if cy.FIELD in r}


def test_the_counting_model_is_untouched():
    """Every stored receipt names this hash: a new one would drop all of them from the board."""
    assert forecast.ARTIFACT_SHA256 == "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"


def test_yards_get_a_projection_and_catches_keep_the_average(tmp_path, monkeypatch):
    doc = build(tmp_path, monkeypatch, LINES)
    got = packets(doc)
    assert set(got) == {("rush_yds", 45.5), ("rec_yds", 24.5), ("rush_rec_yds", 80.5)}
    for (_, line), p in got.items():
        assert abs(p["p_over"] + p["p_under"] + p["p_push"] - 1) < 1e-5 and p["games"] == 8 and p["at"] == stamp(0)
        assert (p["projection"] > line) == (p["p_over"] > p["p_under"])
    assert got["rush_yds", 45.5]["projection"] < got["rush_rec_yds", 80.5]["projection"]


def test_the_shipped_numbers_are_the_studied_formula(tmp_path, monkeypatch):
    doc = build(tmp_path, monkeypatch, LINES)
    row = next(r for r in doc["rows"] if r["offer"]["stat"] == "rush_yds")
    at = stamp(0)
    events, players = member_research.discover.load(tmp_path / "cfb", at)
    proof = identity.resolve(row["offer"], events, players, now=at)
    prior = store.history(tmp_path / "cfb" / "history.db", "cfb", proof["player_id"], 40, as_of=at)
    prior = sorted((g for g in prior if "rec" in g["stats"]), key=lambda g: g["start"], reverse=True)
    m = cy.model()
    part = cy.component("rush", [(g["stats"]["rush_att"], g["stats"]["rush_yds"], "42") for g in prior], "RB", "42", m["fit"],
                        lambda t, side: m["teams"].get(t, (1., 0.))[0] if side == "rush" else 1., 0.)
    assert row[cy.FIELD]["projection"] == round(cy.distribution("rush_yds", {"rush": part}, m["fit"]).middle(), 2)


def test_switch_off_is_the_old_document(tmp_path, monkeypatch):
    on = build(tmp_path, monkeypatch, LINES)
    monkeypatch.setenv(OFF, "0")
    off = member.build(tmp_path, "cfb", now=T)
    assert not packets(off)
    for r in on["rows"]:
        r.pop(cy.FIELD, None)
    assert on["rows"] == off["rows"]


@pytest.mark.parametrize("change", [
    lambda r, i: r["stats"].pop("rush_att"), lambda r, i: r["context"].update(did_not_play=True), lambda r, i: r["context"].update(completed=False)])
def test_missing_inputs_give_no_projection(tmp_path, monkeypatch, change):
    assert ("rush_yds", 45.5) not in packets(build(tmp_path, monkeypatch, LINES, change=change))


def test_two_games_give_no_projection(tmp_path, monkeypatch):
    doc = build(tmp_path, monkeypatch, [("prizepicks", "rec_yds", 24.5, TWO, "standard")], games=2)
    assert not packets(doc)


def test_every_app_reads_one_distribution(tmp_path, monkeypatch):
    ud = {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}
    doc = build(tmp_path, monkeypatch, [("prizepicks", "rush_yds", 45.5, TWO, "standard"), ("underdog", "rush_yds", 45.5, ud, "standard"),
                                        ("prizepicks", "rush_yds", 60.5, TWO, "demon")])
    got = [r[cy.FIELD] for r in doc["rows"] if cy.FIELD in r]
    assert len(got) >= 1 and len({json.dumps(p, sort_keys=True) for p in got}) == 1        # the special line has none of its own


def test_chances_fall_as_the_line_rises_and_add_to_one():
    rnd = random.Random(3)
    for _ in range(60):
        mean, shift = rnd.uniform(1, 140), rnd.choice((0, 40))
        d = cy.Yards(mean, rnd.uniform(200, 4000), shift)
        last = 1.1
        for half in range(0, 400, 3):
            line = half / 2
            p = cy.shown(d, line)
            assert abs(sum(p[k] for k in ("p_over", "p_under", "p_push")) - 1) < 1e-5 and min(p.values()) >= 0
            if line % 1:
                assert p["p_over"] <= last + 1e-6 and (p["p_push"] == 0)
                last = p["p_over"]
                if abs(d.middle() - line) > .02 and d.middle() > 0:
                    assert (d.middle() > line) == (p["p_over"] > .5)


def test_the_gamma_is_right():
    for k in (.3, 1, 2.5, 30, 400):
        for x in (.01 * k, .5 * k, k, 1.7 * k):
            n = 40000                                                  # the integral itself, in the logarithm of the variable
            lo, hi = math.log(x) - 60 / k - 5, math.log(x)
            step = (hi - lo) / n
            area = sum(math.exp(k * (lo + (i + .5) * step) - math.exp(lo + (i + .5) * step) - math.lgamma(k)) for i in range(n)) * step
            assert abs(cy._gamma_cdf(k, x) - area) < 1e-4


def member_view(row):
    rec = web._bare_record(row, "cfb")
    return rec, grade_every.view(json.loads(json.dumps(rec)))


@pytest.mark.parametrize("sides", [TWO, {"over": {"multiplier": 1.0}}, {"under": {"multiplier": 1.0}}])
def test_the_member_row_is_the_model_at_zero_units(tmp_path, monkeypatch, sides):
    doc = build(tmp_path, monkeypatch, [("underdog", "rush_yds", 45.5, {k: {"multiplier": 1.0} for k in sides}, "standard")])
    row = doc["rows"][0]
    rec, shown = member_view(row)
    s, p = shown["scout"], row[cy.FIELD]
    assert s["forecast_at"] and s["model_version"] == cy.VERSION and "point_estimate" not in rec
    assert s["units"] == 0 and s["units_model"] == 0 and s["no_stake"] == "model_zero" and shown["slip_ok"] is False
    said = json.dumps([rec["scout"], s]).lower()
    assert not any(w in said for w in ("no sport model forecast", "no bet", "hit rate", "does not settle", "model has a hold"))
    if s.get("side"):
        assert s["side"] in sides and abs(s["p_" + s["side"]] - p["p_" + s["side"]]) < 1e-5
        assert (s["projection"] > 45.5) == (s["side"] == "over") and s["stake_reason"] == workspace_points.NO_STAKE
    else:
        assert "unavailable" in s["stake_reason"]


def test_the_web_side_drops_a_wrong_packet_and_has_its_own_switch(tmp_path, monkeypatch):
    row = build(tmp_path, monkeypatch, [("prizepicks", "rush_yds", 45.5, TWO, "standard")])["rows"][0]
    plain = web._bare_record({k: v for k, v in row.items() if k != cy.FIELD}, "cfb")
    assert plain["point_estimate"]
    for wrong in (dict(line=46.5), dict(p_over=.9), dict(model="x"), dict(projection=float("nan")), dict(stat="rec_yds"), dict(games=2)):
        assert web._bare_record(dict(row, **{cy.FIELD: dict(row[cy.FIELD], **wrong)}), "cfb") == plain
    assert web._bare_record(dict(row, **{cy.FIELD: None}), "cfb") == plain
    monkeypatch.setenv(OFF, "0")
    assert web._bare_record(row, "cfb") == plain


def test_role_from_the_box_scores():
    assert cy.role([{"pass_att": 30, "rush_att": 5}] * 5) == "QB"
    assert cy.role([{"rush_att": 12, "rec": 3}] * 5) == "RB"
    assert cy.role([{"rec": 5}] * 4 + [{"rec": 4, "rush_att": 1}]) == "WR"
    assert cy.role([]) == "WR"


@pytest.mark.parametrize("held", [
    lambda r: r["quote"].update(missing_reason="quote_differs"), lambda r: r["quote"].update(missing_reason="forecast_stale"),
    lambda r: r["quote"].update(missing_reason="identity_not_bound"), lambda r: r["research_log"].update(late_roster_at=stamp(0)),
    lambda r: r["research_log"].update(prior_only=True), lambda r: r.update(source_lock=stamp(-1)),
    lambda r: r["research_log"].pop("point"), lambda r: r["research_log"]["point"].update(n=3)])
def test_no_projection_where_the_average_is_held_back(tmp_path, monkeypatch, held):
    row = build(tmp_path, monkeypatch, LINES[:1])["rows"][0]
    assert web._bare_record(json.loads(json.dumps(row)), "cfb")["scout"]["projection"] == row[cy.FIELD]["projection"]
    held(row)
    rec = web._bare_record(row, "cfb")
    assert row[cy.FIELD] and "point_estimate" not in rec and rec["scout"]["projection"] is None and not rec["scout"].get("grade")


def test_a_small_average_stays(tmp_path, monkeypatch):
    """Under the size it was tested at the projection was worse than the average: the average is what the member reads."""
    small = lambda r, i: r["stats"].update(rush_yds=16 + i % 3, rec_yds=17 + i % 3)
    doc = build(tmp_path, monkeypatch, LINES, change=small)
    assert set(packets(doc)) <= {("rush_rec_yds", 80.5)}
    row = next(r for r in doc["rows"] if r["offer"]["stat"] == "rush_yds")
    assert row["research_log"]["point"]["projection"] < 20 and web._bare_record(row, "cfb")["point_estimate"]["projection"] < 20

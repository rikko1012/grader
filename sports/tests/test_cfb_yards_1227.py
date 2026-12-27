"""cfb-yards-1: from the stored box scores to the member's row. One distribution for every app's line, 0U, and nothing else moves."""
import json
import math
import random

import pytest

import grade_every
import workspace_newsports as web
import workspace_points
from sports.new_sports import cfb_yards as cy
from sports.new_sports import forecast, identity, member, member_research, splits, store
from sports.tests.test_usage_trials_1214 import T, _fixture, stamp

OFF = "SPORTS_PROJ_CFBYARDS_1227"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setenv(OFF, "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")


def build(tmp_path, monkeypatch, lines, games=8, change=None, details=None):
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
    if details:
        store.append(base / "splits" / "history.db", [splits._detail(r, details(r, i), r["observed_at"]) for i, r in enumerate(rows, 1)])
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


def test_yards_get_a_projection_and_catches_and_the_sum_keep_the_average(tmp_path, monkeypatch):
    doc = build(tmp_path, monkeypatch, LINES)
    got = packets(doc)
    assert set(got) == {("rush_yds", 45.5), ("rec_yds", 24.5)}
    for (_, line), p in got.items():
        assert abs(p["p_over"] + p["p_under"] + p["p_push"] - 1) < 1e-5 and p["games"] == 8 and p["at"] == stamp(0)
        assert (p["projection"] > line) == (p["p_over"] > p["p_under"])


def test_a_small_average_stays(tmp_path, monkeypatch):
    small = lambda r, i: r["stats"].update(rush_yds=12 + i, rec_yds=16 + i)
    doc = build(tmp_path, monkeypatch, LINES, change=small)
    point = {r["offer"]["stat"]: r["research_log"]["point"]["projection"] for r in doc["rows"]}
    assert point["rush_yds"] < 20 <= point["rec_yds"] < 21
    assert set(packets(doc)) == {("rec_yds", 24.5)}


STATES = {
    "quote_differs": lambda r: r["quote"].update(missing_reason="quote_differs"),
    "forecast_stale": lambda r: r["quote"].update(missing_reason="forecast_stale"),
    "identity_not_bound": lambda r: r["quote"].update(missing_reason="identity_not_bound"),
    "late line-up": lambda r: r["research_log"].update(late_roster_at=stamp(0)),
    "previous games only": lambda r: r["research_log"].update(prior_only=True),
    "after the lock": lambda r: r.update(source_lock=stamp(-1)),
    "no average": lambda r: r["research_log"].pop("point"),
    "another number of games": lambda r: r["research_log"]["point"].update(n=3)}


def test_where_the_average_may_not_stand_the_projection_may_not_either(tmp_path, monkeypatch):
    row = build(tmp_path, monkeypatch, LINES[:1])["rows"][0]
    assert web._bare_record(row, "cfb")["scout"]["projection"]
    for name, change in STATES.items():
        r = json.loads(json.dumps(row))
        change(r)
        new = web._bare_record(r, "cfb")
        assert "point_estimate" not in new and new["scout"]["projection"] is None, name
        r.pop(cy.FIELD)
        assert new == web._bare_record(r, "cfb"), name


def open_view(row):
    """The row as graded before its game (the fixture's day lies in the past)."""
    return grade_every.view(json.loads(json.dumps(web._bare_record(row, "cfb"))), now=T.timestamp())


def test_not_proven_means_no_better_letter_than_recent_games_give(tmp_path, monkeypatch):
    assert grade_every.form_letter("cfb") == grade_every.form_letter("cfb", False) == grade_every.form_letter("nhl", False) == "Lean"
    ud = {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}
    row = said(build(tmp_path, monkeypatch, [("underdog", "rush_yds", 45.5, ud, "standard")])["rows"][0], .59)
    shown = open_view(row)
    assert shown["scout"]["side"] == "under" and shown["scout"]["p_side"] > .56 and shown["scout"]["grade"] == "Lean"
    monkeypatch.setitem(workspace_points.PROVEN, cy.VERSION, True)
    shown = open_view(row)
    assert shown["scout"]["grade"] in ("A+", "A", "A-", "B+", "B") and shown["scout"]["units"] == 0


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


UD = {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}


def board_and_cards(rows, monkeypatch):
    """What members see of these rows: {line id: record} of the board, and of every card opened from it."""
    monkeypatch.setattr(grade_every.time, "time", lambda: T.timestamp())
    grade_every.reset()
    recs = [web._bare_record(r, "cfb") for r in rows]
    key = lambda r: (r["offer"]["platform"], r["offer"]["offer_id"])
    out = grade_every.board_body("cfb", json.dumps({"sport": "cfb", "records": recs}, separators=(",", ":")).encode(), wait=True)
    board = {key(r): r for r in json.loads(out)["records"]}
    cards = {key(r): json.loads(grade_every.card_body("cfb", *key(r), json.dumps({"record": r}).encode()))["record"] for r in recs}
    grade_every.reset()
    assert len(board) == len(rows)
    return board, cards


def said(row, p, top=None):
    """The row with a projection that says `p` for its Under."""
    packet = dict(row[cy.FIELD], p_under=p, p_over=round(1 - p, 6), p_push=0., projection=row["offer"]["line"] - 1)
    packet.pop("top")
    return dict(row, **{cy.FIELD: dict(packet, **({} if top is None else {"top": top}))})


def test_an_unproven_projection_prints_no_pick_of_sixty_percent(tmp_path, monkeypatch):
    rows = build(tmp_path, monkeypatch, [("underdog", "rush_yds", 45.5, UD, "standard"), ("prizepicks", "rush_yds", 60.5, TWO, "demon")])["rows"]
    first = next(i for i, r in enumerate(rows) if cy.FIELD in r)
    today = [{k: v for k, v in r.items() if k != cy.FIELD} for r in rows]
    usual = board_and_cards(today, monkeypatch)
    for p, stands in ((.59, True), (.5994, True), (.5996, False), (.60, False), (.71, False)):
        now = [said(r, p) if i == first else r for i, r in enumerate(rows)]
        board, cards = board_and_cards(now, monkeypatch)
        assert board == cards
        if stands:
            row = next(r for r in board.values() if r["offer"]["line"] == 45.5)
            assert row["scout"]["p_under"] == p and row["scout"]["model_version"] == cy.VERSION and row["scout"]["grade"] == "Lean"
        else:                                                # projection, side, chance, letter, words, Track, and the demon beside it
            assert (board, cards) == usual, p
    monkeypatch.setitem(workspace_points.PROVEN, cy.VERSION, True)
    board, cards = board_and_cards([said(r, .71) if i == first else r for i, r in enumerate(rows)], monkeypatch)
    assert board == cards and next(r for r in board.values() if r["offer"]["line"] == 45.5)["scout"]["p_under"] == .71


def test_one_too_sure_line_withholds_the_prop_on_every_app(tmp_path, monkeypatch):
    near = [("underdog", "rush_yds", 45.5, UD, "standard")]
    alone = build(tmp_path, monkeypatch, near)["rows"]
    middle = math.floor(alone[0][cy.FIELD]["projection"]) + .5
    rows = build(tmp_path, monkeypatch, [("underdog", "rush_yds", middle, UD, "standard"), ("prizepicks", "rush_yds", middle + 90, TWO, "standard")])["rows"]
    got = {r["offer"]["platform"]: r[cy.FIELD] for r in rows}
    assert len(got) == 2 and got["underdog"]["top"] == got["prizepicks"]["top"] >= .6 > max(got["underdog"]["p_over"], got["underdog"]["p_under"])
    assert board_and_cards(rows, monkeypatch) == board_and_cards([{k: v for k, v in r.items() if k != cy.FIELD} for r in rows], monkeypatch)
    # a line of the other app without a projection of its own does not borrow such a chance either
    other = next(r for r in rows if r["offer"]["platform"] == "prizepicks")
    other.pop(cy.FIELD)
    mine = next(r for r in rows if r["offer"]["platform"] == "underdog")
    mine[cy.FIELD].pop("top")
    board, cards = board_and_cards(rows, monkeypatch)
    plain = grade_every.view(web._bare_record(other, "cfb"), now=T.timestamp())["scout"]
    shown = {r["offer"]["platform"]: r["scout"] for r in board.values()}
    assert board == cards and shown["underdog"]["model_version"] == cy.VERSION
    assert {k: shown["prizepicks"][k] for k in ("side", "p_side", "projection", "ap")} == {k: plain[k] for k in ("side", "p_side", "projection", "ap")} and plain["ap"] != "model"


def test_the_pick_of_a_line_sold_on_one_side_is_that_side():
    p = {"p_over": .3, "p_under": .6, "p_push": .1}
    assert cy.picked(p, {"over": {}}) == pytest.approx(1 / 3) and cy.picked(p, TWO) == cy.picked(p, ()) == pytest.approx(2 / 3)

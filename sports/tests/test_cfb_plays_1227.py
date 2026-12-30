"""cfb-td-1 and cfb-span-1: touchdowns, the first scorer, quarter and half lines, from the box scores to the member's row."""
import json
import random

import pytest

import grade_every
import workspace_newsports as web
import workspace_points
from sports.new_sports import cfb_plays as cp
from sports.new_sports import cfb_yards as cy
from sports.new_sports import member
from sports.tests.test_cfb_yards_1227 import STATES, build, open_view
from sports.tests.test_usage_trials_1214 import T, stamp

TD, SPAN = "SPORTS_PROJ_CFBTD_1227", "SPORTS_PROJ_CFBPERIODS_1227"
OVER = {"over": {"multiplier": 1.6}}
LINES = [("underdog", s, x, OVER, "standard") for s, x in (("rush_rec_td", .5), ("first_td_scorer", .5), ("rush_yds", 45.5))]
PERIODS = [("first_half", "rec_td", .5), ("first_half", "rush_td", .5), ("q1", "rec", .5), ("q1", "rush_yds", 9.5), ("first_half", "rush_yds", 22.5)]


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for name in (TD, SPAN, "SPORTS_PROJ_CFBYARDS_1227", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(name, "1")


def scores(r, i):
    r["stats"].update(rush_td=int(i % 2 == 0), rec_td=int(i % 5 == 0))


def details(r, i):
    s = r["stats"]
    return {"full_game:rush_rec_td": s["rush_td"] + s["rec_td"], "full_game:first_td_scorer": int(i == 4), "first_half:rec_td": 0,
            "first_half:rush_td": int(i % 4 == 0), "q1:rec": i % 2, "q1:rec_yds": 9 * (i % 2), "q1:rush_yds": 8 + i, "first_half:rush_yds": 20 + i}


def board(tmp_path, monkeypatch):
    from sports.new_sports import offers  # noqa: F401  (the offer snapshots name the scope themselves)
    doc = build(tmp_path, monkeypatch, LINES, change=scores, details=details)
    path = tmp_path / "cfb" / "underdog-offers.json"
    saved = json.loads(path.read_text())
    first = saved["offers"][0]
    saved["offers"] += [dict(first, offer_id=f"p{n}", scope=scope, stat=stat, line=line) for n, (scope, stat, line) in enumerate(PERIODS)]
    path.write_text(json.dumps(saved))
    return doc and member.build(tmp_path, "cfb", now=T)


def packets(doc):
    return {(r["offer"]["scope"], r["offer"]["stat"]): r[cy.FIELD] for r in doc["rows"] if cy.FIELD in r}


def test_board_rows_and_switches(tmp_path, monkeypatch):
    doc = board(tmp_path, monkeypatch)
    got = packets(doc)
    td = {("full_game", "rush_rec_td"), ("full_game", "first_td_scorer"), ("first_half", "rec_td"), ("first_half", "rush_td")}
    span = {("first_half", "rush_yds")}
    assert set(got) == td | span | {("full_game", "rush_yds")}
    whole = got["full_game", "rush_rec_td"]
    assert all(got[k]["p_over"] <= whole["p_over"] and got[k]["projection"] <= whole["projection"] for k in td)
    assert got["first_half", "rush_yds"]["projection"] < got["full_game", "rush_yds"]["projection"]
    for k, p in got.items():
        assert abs(p["p_over"] + p["p_under"] + p["p_push"] - 1) < 1e-5 and p["at"] == stamp(0)
    # the member's row: the model's chance, 0U, no wrong words, and the average gone
    for r in doc["rows"]:
        rec = web._bare_record(r, "cfb")
        if r["offer"]["scope"] == "q1":       # said more than came true: these keep the average
            assert cy.FIELD not in r and rec["point_estimate"] and rec["scout"]["projection"] is None
            continue
        p = r[cy.FIELD]
        assert rec["scout"]["model_version"] == p["model"] and "point_estimate" not in rec and rec["scout"]["projection"] == p["projection"]
        shown = grade_every.view(json.loads(json.dumps(rec)))
        s = shown["scout"]
        assert s["units"] == 0 and s["units_model"] == 0 and s["no_stake"] == "model_zero" and shown["slip_ok"] is False
        said = json.dumps([rec["scout"], s]).lower()
        assert not any(w in said for w in ("no sport model forecast", "no bet", "hit rate", "does not settle", "model has a hold"))
        if s.get("side"):
            assert s["side"] == "over" and abs(s["p_over"] - p["p_over"]) < 1e-5
        else:
            assert s["offer_fact"]["model_side"] == "under" and s["offer_fact"]["model_p"] == pytest.approx(p["p_under"], abs=1e-5)
        moved = dict(r, **{cy.FIELD: dict(p, scope="q1" if p.get("scope") != "q1" else "first_half")})
        assert "point_estimate" in web._bare_record(moved, "cfb")
    # each part goes off by itself, and off is the document without its packets
    for off, left in ((TD, span | {("full_game", "rush_yds")}), (SPAN, td | {("full_game", "rush_yds")})):
        monkeypatch.setenv(off, "0")
        less = member.build(tmp_path, "cfb", now=T)
        assert set(packets(less)) == left
        assert [{k: v for k, v in r.items() if k != cy.FIELD} for r in less["rows"]] == [{k: v for k, v in r.items() if k != cy.FIELD} for r in doc["rows"]]
        monkeypatch.setenv(off, "1")


def test_withheld_states_and_the_letter_limit_on_every_line(tmp_path, monkeypatch):
    doc = board(tmp_path, monkeypatch)
    rows = [r for r in doc["rows"] if cy.FIELD in r and r[cy.FIELD]["model"] != cy.VERSION]
    assert {(r["offer"]["scope"], r["offer"]["stat"]) for r in rows} == {k for *_, lines in cp.PARTS.values() for k in lines}
    for row in rows:
        what = row["offer"]["scope"], row["offer"]["stat"]
        assert web._bare_record(row, "cfb")["scout"]["projection"] is not None, what
        for name, change in STATES.items():
            r = json.loads(json.dumps(row))
            change(r)
            new = web._bare_record(r, "cfb")
            assert "point_estimate" not in new and new["scout"]["projection"] is None and new["scout"]["p_over"] is None, (what, name)
            r.pop(cy.FIELD)
            assert new == web._bare_record(r, "cfb"), (what, name)
        # an Over just under the limit of an unproven part, sold on this side only and on both: a Lean at most, a letter once the part is proven
        for sides in ({"over": {"multiplier": 1.0}}, {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}):
            r = json.loads(json.dumps(row))
            r["offer"]["sides"] = sides
            line = r["offer"]["line"]
            r[cy.FIELD].update(p_over=.59, p_under=.41, p_push=0., projection=line + 2, top=.59)
            part = r[cy.FIELD]["model"]
            s = open_view(r)["scout"]
            assert (s["side"], s["units"]) == ("over", 0) and s["grade"] in ("Lean", "D"), (what, s)
            with monkeypatch.context() as m:
                m.setitem(workspace_points.PROVEN, part, True)
                assert open_view(r)["scout"]["grade"] in ("A+", "A", "A-", "B+", "B"), what
            for p, top in ((.6, .6), (.71, .71), (.59, .6)):       # .59 here and .60 on another app: one prop, one source
                r[cy.FIELD].update(p_over=p, p_under=round(1 - p, 6), top=top)
                assert web._bare_record(r, "cfb") == web._bare_record({k: v for k, v in r.items() if k != cy.FIELD}, "cfb"), (what, p)


def person(pid, tds, plays=12, games=8, opp="251"):
    rows = [dict(event_id=f"cfb:espn:{pid}{i}", player_id=pid, scope="full_game", start=stamp(-24 * 7 * (i + 1)), context={"completed": True, "opponent_id": opp},
                 stats=dict(rush_att=plays, rush_yds=5 * plays, rush_td=tds, rec=2, rec_yds=15, rec_td=0)) for i in range(games)]
    proof = dict(player_id=pid, event_id="cfb:espn:next", source_start=stamp(3), team_id="61", opponent_id=opp)
    return proof, lambda _: rows


def row(stat, line=.5, scope="full_game", usual=60):
    return dict(offer=dict(stat=stat, scope=scope, variant="standard", line=line), research_log=dict(point=dict(projection=usual)))


def finish(b, rows):
    for r, pid in rows:
        r["research_log"] = dict(player_id=pid, event_id="cfb:espn:next", stat=r["offer"]["stat"], scope=r["offer"]["scope"])
    b.put(10 ** 6)
    return [r.get(cy.FIELD) for r, _ in rows]


def test_the_players_of_a_game_share_one_first_touchdown():
    b, rows = cp.Board(stamp(0)), []
    for n in range(14):
        proof, prior = person(f"cfb:espn:{n + 1}", 3)
        for _ in range(2):                                  # two apps list him: still one share
            r = row("first_td_scorer")
            b.add(r, proof, prior)
            rows.append((r, proof["player_id"]))
    got = finish(b, rows)
    assert all(got) and sum(p["p_over"] for p in got[::2]) <= 1 and got[0]["p_over"] == got[1]["p_over"]
    assert sum(p["p_over"] for p in got[::2]) > .95                       # fourteen scorers of three a game: the sum is the limit


def test_more_touches_and_scores_mean_a_higher_chance():
    b, rows = cp.Board(stamp(0)), []
    for pid, tds, plays in (("cfb:espn:1", 0, 4), ("cfb:espn:2", 0, 18), ("cfb:espn:3", 1, 18), ("cfb:espn:4", 2, 18)):
        proof, prior = person(pid, tds, plays)
        for stat in ("rush_rec_td", "first_td_scorer"):
            r = row(stat)
            b.add(r, proof, prior)
            rows.append((r, pid))
    got = finish(b, rows)
    assert got[0]["p_over"] < got[2]["p_over"] < got[4]["p_over"] < got[6]["p_over"]
    assert all(a["p_over"] < w["p_over"] for w, a in zip(got[::2], got[1::2]))


def slate(order, clock=None, n=30, app_rows=2):
    b, rows = cp.Board(stamp(0)), []
    for g in range(n):
        for pid in range(3):
            proof, prior = person(f"cfb:espn:{100 * g + pid + 1}", pid)
            proof.update(event_id=f"cfb:espn:e{g}", source_start=stamp(3 + g))
            for app in range(app_rows):
                for stat, scope in (("rush_rec_td", "full_game"), ("first_td_scorer", "full_game"), ("rush_yds", "first_half")):
                    rows.append((dict(row(stat, .5 if "td" in stat else 9.5, scope), row_id=f"{g}-{pid}-{app}-{stat}"), proof, prior))
    order(rows)
    for r, proof, prior in rows:
        b.add(r, proof, prior)
    for r, proof, _ in rows:
        r["research_log"] = dict(player_id=proof["player_id"], event_id=proof["event_id"], stat=r["offer"]["stat"], scope=r["offer"]["scope"])
    b.put(10 ** 7)
    return {r["row_id"]: r.get(cy.FIELD) for r, *_ in rows}


def test_no_clock_and_no_row_order_decides_who_gets_a_projection(monkeypatch):
    plain = slate(lambda rows: None)
    assert all(plain.values())
    ticks = iter(range(0, 10 ** 9, 50))                     # a machine that needs 50 seconds for every step
    monkeypatch.setattr(cy.time, "perf_counter", lambda: next(ticks))
    assert slate(lambda rows: None) == plain
    assert slate(random.Random(4).shuffle) == plain
    monkeypatch.setattr(cy, "PEOPLE", 40)                   # thirteen whole games of three fit, the same thirteen every time
    some = slate(random.Random(5).shuffle)
    assert some == slate(random.Random(6).shuffle)
    assert {k.split("-")[0] for k, p in some.items() if p} == {str(g) for g in range(13)}
    assert all(bool(p) == (int(k.split("-")[0]) < 13) for k, p in some.items())


def test_an_average_across_the_line_is_shown_as_the_middle_game():
    for tds, plays in ((1, 6), (1, 12), (2, 12), (3, 20), (0, 4)):
        proof, prior = person("cfb:espn:1", tds, plays)
        b, rows = cp.Board(stamp(0)), []
        for stat, scope in (("rush_rec_td", "full_game"), ("rush_td", "first_half")):
            for line in (.5, 1.5):
                r = row(stat, line, scope)
                b.add(r, proof, prior)
                rows.append((r, "cfb:espn:1"))
        got = finish(b, rows)
        for p in got:
            assert (p["projection"] > p["line"]) == (p["p_over"] > .5)
        assert got[2]["projection"] <= got[0]["projection"] and got[3]["projection"] <= got[1]["projection"]


def test_a_small_average_stays_for_volume_and_not_for_touchdowns():
    proof, prior = person("cfb:espn:1", 1)
    for stat, scope, low, high in (("rush_yds", "first_half", 7.9, 8), ("rush_rec_td", "full_game", None, 0)):
        for usual, there in ((low, False), (high, True)):
            if usual is not None:
                b, r = cp.Board(stamp(0)), row(stat, .5, scope, usual)
                b.add(r, proof, prior)
                assert bool(finish(b, [(r, "cfb:espn:1")])[0]) is there


def test_a_half_follows_its_whole_game_line():
    both, over = {"over": {}, "under": {}}, {"over": {}}
    for sides, strong in ((both, True), (over, False)):    # hardly a scorer: the Under is likely, and it is a pick only where it is sold
        proof, prior = person("cfb:espn:1", 0, 4)
        b, rows = cp.Board(stamp(0)), []
        for stat, scope in (("rush_rec_td", "full_game"), ("rush_td", "first_half")):
            r = row(stat, .5, scope)
            r["offer"]["sides"] = sides if scope == "full_game" else over
            b.add(r, proof, prior)
            rows.append((r, "cfb:espn:1"))
        whole, half = finish(b, rows)
        assert half["p_over"] < .5 and (half["top"] >= .6) == (whole["top"] >= .6) == strong


def test_too_few_games_or_a_damaged_box_give_nothing():
    for change in (lambda g: g[:2], lambda g: [dict(x, stats={"tackles": 3}) for x in g], lambda g: [dict(x, player_id="other") for x in g]):
        proof, prior = person("cfb:espn:1", 1)
        b, r = cp.Board(stamp(0)), row("rush_rec_td")
        b.add(r, proof, lambda _: change(prior(None)))
        assert finish(b, [(r, "cfb:espn:1")]) == [None]


def test_distributions_are_whole_and_ordered():
    rnd = random.Random(5)
    for _ in range(40):
        plays, per = rnd.uniform(.3, 14), rnd.uniform(1, 16)
        for d in (cp.Span(plays, per, rnd.choice((2, 6, 60)), 1.4, rnd.choice((0, 3))), cp.Counts(cp.nb(plays / 3, 6))):
            last = 1.
            for half in range(-9, 200, 5):
                over, under, push = cy.chances(d, half / 2)
                assert min(over, under, push) >= -1e-9 and abs(over + under + push - 1) < 1e-9
                if half % 2:
                    assert over <= last + 1e-9
                    last = over
            mid = d.middle()
            assert mid >= 0 and (mid == 0 or abs(1 - cy.chances(d, int(mid) + .5)[0] - .5) < .5)


def test_words():
    lines = {k: words for *_, stats in workspace_points.FORECASTS.values() for k, words in stats.items()}
    assert lines and all("{n}" in w for w in lines.values())
    for part, (switch, version, stats) in cp.PARTS.items():
        assert workspace_points.FORECASTS[version][0] == switch and set(workspace_points.FORECASTS[version][2]) == stats

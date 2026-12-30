"""nhl-first-1 and nhl-shots1p-1: from the stored boxes and period facts to the member's row. 0U, a Lean at most, and nothing else moves."""
from datetime import datetime, timedelta
import json
import random

import pytest

import grade_every
import workspace_newsports as web
import workspace_points
from sports.new_sports import member_research, nhl_first_period as period, nhl_projection as np_, splits, store
from sports.tests.nhl_period_case import GAME, fixture
from sports.tests.test_verified_splits_1213 import AT, ASOF, NEXT, START

FIRST, SHOTS = (np_.PARTS[k][0] for k in (("full_game", "first_goal_scorer"), ("first_period", "shots_on_goal")))
OVER = {"over": {"multiplier": 1.0}}
WHO, EVENT = "nhl:nhl:3", "nhl:nhl:900"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for name in (FIRST, SHOTS, "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(name, "1")


def rows_of(sides=OVER, link=True):
    out = []
    for stat, scope, line in (("first_goal_scorer", "full_game", .5), ("shots_on_goal", "first_period", .5), ("shots_on_goal", "first_period", 1.5), ("power_play_points", "full_game", .5)):
        offer = dict(sport="nhl", platform="underdog", event_id="nhl:underdog:8", player_id="nhl:underdog:3", start=NEXT, player="Example", team="AAA", opponent="BBB",
                     teams=["AAA", "BBB"], stat=stat, scope=scope, line=line, role="D", variant="standard", sides=sides, revision="r1", observed_at=ASOF)
        row = dict(row_id=f"{stat}{line}", offer=offer, no_forecast="stat_not_graded", quote=dict(evaluated_at=ASOF, missing_reason=None))
        if link:
            row["link"] = dict(player_id=WHO, event_id=EVENT)
        out.append(row)
    return out


def board(tmp_path, monkeypatch, rows, games=8):
    game, boxes, feed, rail, reports = fixture()
    proof = dict(period.reconcile(game, feed, rail, reports))      # the shots alone, for every date
    if not (tmp_path / "history.db").exists():
        for n in range(games):
            start = (datetime.fromisoformat(START) - timedelta(days=n)).isoformat()
            game.update(id=GAME - n, startTimeUTC=start)
            for b in boxes:
                b.update(event_id=f"nhl:nhl:{GAME - n}", start=start)
            store.append(tmp_path / "history.db", boxes)
            store.append(tmp_path / "splits" / "history.db", splits.hockey(game, boxes, AT, first_period=proof))
    event = dict(sport="nhl", id=EVENT, source="nhl", observed_at=AT, start=NEXT, status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id=WHO, name="Example", team_id=1, observed_at=AT, role="D")
    monkeypatch.setattr(member_research.discover, "load", lambda *_: ([event], [player]))
    metrics = {}
    member_research.attach(tmp_path, "nhl", rows, ASOF, 100_000, 5, metrics=metrics)
    return rows, metrics


def packets(rows):
    return {(r["offer"]["stat"], r["offer"]["line"]): r[np_.FIELD] for r in rows if np_.FIELD in r}


def open_view(row):
    now = datetime.fromisoformat(ASOF.replace("Z", "+00:00")).timestamp()
    return grade_every.view(json.loads(json.dumps(web._bare_record(row, "nhl"))), now=now)


def test_two_lines_get_a_projection_the_rest_keeps_the_average(tmp_path, monkeypatch):
    rows, metrics = board(tmp_path, monkeypatch, rows_of())
    got = packets(rows)
    assert set(got) == {("first_goal_scorer", .5), ("shots_on_goal", .5), ("shots_on_goal", 1.5)} and metrics["nhl_plays"] == 3
    assert all(r.get("research_log") for r in rows)
    assert got["shots_on_goal", 1.5]["p_over"] < got["shots_on_goal", .5]["p_over"]
    for (_, line), p in got.items():
        assert abs(p["p_over"] + p["p_under"] + p["p_push"] - 1) < 1e-6 and p["games"] == 8 and (p["projection"] > line) == (p["p_over"] > .5)
    for off, left in ((FIRST, {("shots_on_goal", .5), ("shots_on_goal", 1.5)}), (SHOTS, {("first_goal_scorer", .5)})):
        monkeypatch.setenv(off, "0")
        less, _ = board(tmp_path, monkeypatch, rows_of())
        assert set(packets(less)) == left
        assert [{k: v for k, v in r.items() if k != np_.FIELD} for r in less] == [{k: v for k, v in r.items() if k != np_.FIELD} for r in rows]
        monkeypatch.setenv(off, "1")


def test_no_link_or_too_few_games_no_projection(tmp_path, monkeypatch):
    rows, _ = board(tmp_path, monkeypatch, rows_of(link=False))
    got = packets(rows)
    assert ("first_goal_scorer", .5) not in got and next(r for r in rows if r["offer"]["stat"] == "first_goal_scorer")["research_log"]
    for r in rows:                                          # a period row gets its link together with its log
        assert np_.FIELD not in r or r["link"] == dict(player_id=WHO, event_id=EVENT)
    (tmp_path / "few").mkdir()
    assert not packets(board(tmp_path / "few", monkeypatch, rows_of(), games=4)[0])


STATES = {
    "quote_differs": lambda r: r["quote"].update(missing_reason="quote_differs"),
    "forecast_stale": lambda r: r["quote"].update(missing_reason="forecast_stale"),
    "identity_not_bound": lambda r: r["quote"].update(missing_reason="identity_not_bound"),
    "late line-up": lambda r: r["research_log"].update(late_roster_at=ASOF),
    "previous games only": lambda r: r["research_log"].update(prior_only=True),
    "after the lock": lambda r: r.update(source_lock=START),
    "no average": lambda r: r["research_log"].pop("point"),
    "another number of games": lambda r: r["research_log"]["point"].update(n=3)}


def test_the_member_row(tmp_path, monkeypatch):
    rows, _ = board(tmp_path, monkeypatch, rows_of())
    for row in rows:
        p = row.get(np_.FIELD)
        rec = web._bare_record(row, "nhl")
        if not p:
            assert rec["point_estimate"] and rec["scout"]["projection"] is None
            continue
        assert rec["scout"]["projection"] == p["projection"] and rec["scout"]["model_version"] == p["model"] and "point_estimate" not in rec
        shown = open_view(row)
        s = shown["scout"]
        assert s["units"] == 0 and s["units_model"] == 0 and s["no_stake"] == "model_zero" and shown["slip_ok"] is False
        assert not any(w in json.dumps([rec["scout"], s]).lower() for w in ("no sport model forecast", "no bet", "hit rate", "does not settle"))
        for name, change in STATES.items():
            r = json.loads(json.dumps(row))
            change(r)
            new = web._bare_record(r, "nhl")
            assert new["scout"]["projection"] is None and "point_estimate" not in new, (row["row_id"], name)
            r.pop(np_.FIELD)
            assert new == web._bare_record(r, "nhl"), (row["row_id"], name)
        for switch in (FIRST, SHOTS):
            monkeypatch.setenv(switch, "0")
        plain = web._bare_record(row, "nhl")
        assert plain["point_estimate"] and plain["scout"]["projection"] is None
        for switch in (FIRST, SHOTS):
            monkeypatch.setenv(switch, "1")
        # an Over just under the limit of an unproven part: a Lean at most on a line sold on one side only, more once the part is proven
        r = json.loads(json.dumps(row))
        r[np_.FIELD].update(p_over=.59, p_under=.41, projection=row["offer"]["line"] + 1, top=.59)
        assert open_view(r)["scout"]["grade"] in ("Lean", "D") and open_view(r)["scout"]["units"] == 0
        with monkeypatch.context() as m:
            m.setitem(workspace_points.PROVEN, p["model"], True)
            assert open_view(r)["scout"]["grade"] in ("A+", "A", "A-", "B+", "B")
        # only Over offered and ours says Under: the row keeps a side and a letter as today, 0U, on no slip; another model's row has neither (main)
        r[np_.FIELD].update(p_over=.1, p_under=.9, projection=.1, top=0)
        s = open_view(r)
        assert (s["scout"]["side"], s["scout"]["grade"], s["scout"]["p_side"], s["scout"]["units"], s["slip_ok"]) == ("over", "D", .1, 0, False)
        assert s["scout"]["validation"]["detail"].startswith("Model: Under 90.0% · only Over offered. ") and s["scout"]["projection"] == .1
        bare = json.loads(json.dumps(web._bare_record(r, "nhl")))
        slip = grade_every.for_slips("nhl", [bare])[0]
        assert slip["slip_ok"] is False and not slip["scout"].get("units")
        bare["scout"]["model_version"] = "ns-base-3"
        other = grade_every.view(bare, now=datetime.fromisoformat(ASOF.replace("Z", "+00:00")).timestamp())["scout"]
        assert other["side"] is None and other["grade"] is None and other["units"] == 0
        for over, top in ((.6, .6), (.71, .71), (.59, .6)):          # .60 on this line or on another app's: the whole prop keeps today's reading
            r[np_.FIELD].update(p_over=over, p_under=round(1 - over, 6), top=top)
            assert web._bare_record(r, "nhl") == plain and open_view(r) == open_view({k: v for k, v in r.items() if k != np_.FIELD})


def test_a_first_period_never_says_more_than_the_whole_game():
    for whole, there in ((.2, False), (3., True), (None, True)):
        b, (proof, boxes) = np_.Board(ASOF), skater(WHO, 0)
        ids = dict(player_id=WHO, event_id=proof["event_id"])
        row = dict(offer=dict(stat="shots_on_goal", scope="first_period", line=.5, variant="standard", sides=OVER), link=ids, research_log=dict(ids, stat="shots_on_goal", scope="first_period"))
        b.add(row, proof, lambda _: boxes, [dict(event_id=x["event_id"], value=1) for x in boxes])
        full = dict(offer=dict(stat="shots_on_goal", scope="full_game"), identity=ids, forecast=dict(projection=whole))
        b.put(10 ** 6, None, [row, full])
        assert (np_.FIELD in row) is there


def test_the_highest_pick_of_a_prop_is_on_every_line():
    b, (proof, boxes) = np_.Board(ASOF), skater(WHO, 0)
    ids, rows = dict(player_id=WHO, event_id=proof["event_id"]), []
    for line, sides in ((.5, OVER), (1.5, OVER), (1.5, {"over": {}, "under": {}})):
        rows.append(dict(offer=dict(stat="shots_on_goal", scope="first_period", line=line, variant="standard", sides=sides), link=ids,
                         research_log=dict(ids, stat="shots_on_goal", scope="first_period")))
        b.add(rows[-1], proof, lambda _: boxes, [dict(event_id=x["event_id"], value=0) for x in boxes])
    b.put(10 ** 6)
    assert {r[np_.FIELD]["top"] for r in rows} == {rows[2][np_.FIELD]["p_under"]} and rows[0][np_.FIELD]["p_over"] < .6 < rows[0][np_.FIELD]["top"]


def skater(pid, goals, event="nhl:nhl:e", start=NEXT):
    at = datetime.fromisoformat(NEXT.replace("Z", "+00:00"))
    boxes = [dict(event_id=f"nhl:nhl:20260200{i:02d}", player_id=pid, scope="full_game", start=(at - timedelta(days=2 + i)).isoformat(),
                  context=dict(role="skater", completed=True, position="C"), stats=dict(minutes=18., goals=goals)) for i in range(10)]
    return dict(player_id=pid, event_id=event, source_start=start), boxes


def slate(order=None, players=24, games=3):
    b, rows = np_.Board(ASOF), []
    for g in range(games):
        for i in range(players):
            proof, boxes = skater(f"nhl:nhl:{100 * g + i}", i % 3, f"nhl:nhl:e{g}", (datetime.fromisoformat(NEXT.replace("Z", "+00:00")) + timedelta(hours=g)).isoformat())
            ids = dict(player_id=proof["player_id"], event_id=proof["event_id"])
            for stat, scope in (("first_goal_scorer", "full_game"), ("shots_on_goal", "first_period")):
                row = dict(row_id=f"{g}-{i}-{stat}", offer=dict(stat=stat, scope=scope, line=.5, variant="standard"), link=ids, research_log=dict(ids, stat=stat, scope=scope))
                rows.append((row, proof, boxes, [dict(event_id=x["event_id"], value=i % 2) for x in boxes]))
    if order:
        order(rows)
    for row, proof, boxes, values in rows:
        b.add(row, proof, lambda _: boxes, values)
    b.put(10 ** 7)
    return {r["row_id"]: r.get(np_.FIELD) for r, *_ in rows}


def test_one_first_goal_a_game_and_no_clock_decides(monkeypatch):
    got = slate()
    assert all(got.values())
    for g in range(3):
        ps = [p["p_over"] for k, p in got.items() if k.startswith(f"{g}-") and k.endswith("scorer")]
        assert .95 < sum(ps) <= 1
    ticks = iter(range(0, 10 ** 9, 50))
    monkeypatch.setattr(np_.time, "perf_counter", lambda: next(ticks))
    assert slate() == got and slate(random.Random(2).shuffle) == got
    monkeypatch.setattr(np_, "PEOPLE", 50)                  # two whole games fit, the same two every time
    some = slate(random.Random(3).shuffle)
    assert {k[0] for k, p in some.items() if p} == {"0", "1"} and some == slate()

"""soccer-home-1: home and away in the soccer shots projection, through each app's own parser and the real make_forecast."""
import copy
import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from offer_contracts import expansion_reliability as reliability
from sports import expansion_board as boards, expansion_forecasts as model, expansion_offers as offers, expansion_research as research
from sports import expansion_scope, service, soccer_home
from sports.tests.test_expansion_offers import ud_soccer
from sports.tests.test_pp_soccer_leagues_1119 import pp_tab

NOW = "2026-11-17T23:00:00Z"
GAMES = [5, 2, 4, 3, 5, 2, 4, 1, 3, 4]              # projection 3.35
UP, DOWN = math.exp(.102), math.exp(-.102)


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SOCCER_HOME_SIDE", "1")


def underdog(home=True, line="2.5", choices=("higher", "lower"), **kw):
    body = ud_soccer(choices=choices, team="h" if home else "a", **kw)
    body["over_under_lines"][0].update(stat_value=line)
    return offers.underdog_soccer(body, NOW)[0]


def prizepicks(home=True, line=2.5, stat="Shots", odds="standard", **player):
    """The EPL tab: feed game away = Newcastle, home = Arsenal. The player's label is the short club name."""
    names = ("Newcastle", "Arsenal")
    body = pp_tab(14, "EPL", [("1", "p1", stat, line, odds)], teams=names, full=(("Newcastle United", "Newcastle United FC"), ("Arsenal", "Arsenal FC")),
                  start="2026-11-20T19:30:00Z")
    mine = next(x for x in body["included"] if x["type"] == "new_player")["attributes"]
    mine.update({"team": names[1] if home else names[0], **player})
    return offers.prizepicks(body, "soccer", NOW, league=14)[0]


def facts(offer, values=GAMES, competition="eng.1", scope="regulation"):
    ident = {"event_id": "soccer:event:1", "player_id": "soccer:player:1", "competition": competition}
    out = {"identity": ident, "scope": scope, "context": {}, "games": [],
           "event": {"event_id": ident["event_id"], "status": "scheduled", "start": offer["start"]}}
    for i, v in enumerate(values):
        at = (datetime(2026, 11, 16, tzinfo=timezone.utc) - timedelta(days=i)).isoformat()
        out["games"].append({"event_id": f"soccer:old:{i}", "date": at, "known_at": at, "value": v, "source": "espn"})
    return out


def both(monkeypatch, offer, fact):
    """(as main makes it, with this step): one forecast each from the real make_forecast."""
    monkeypatch.setenv("SOCCER_HOME_SIDE", "0")
    old, why = model.make_forecast(offer, fact, NOW)
    monkeypatch.setenv("SOCCER_HOME_SIDE", "1")
    assert why is None
    return old, model.make_forecast(offer, fact, NOW)[0]


def pmf(mean, alpha, top=400):
    """The same negative binomial by its recurrence, not by the module's formula."""
    r = 1 / alpha
    p, out = (r / (r + mean)) ** r, []
    for k in range(top):
        out.append(p)
        p *= (k + r) / (k + 1) * mean / (r + mean)
    return out


@pytest.mark.parametrize("make", [underdog, prizepicks])
@pytest.mark.parametrize("home", [True, False])
def test_each_apps_own_home_field_moves_the_projection_and_everything_with_it(monkeypatch, make, home):
    offer = make(home)
    old, new = both(monkeypatch, offer, facts(offer))
    k = UP if home else DOWN
    assert soccer_home.side_of(offer) == ("home" if home else "away")
    assert old["projection"] == pytest.approx(3.35) and new["projection"] == pytest.approx(3.35 * k, rel=1e-6)
    alpha = max(1 / 33.5, (sum((v - 3.3) ** 2 for v in GAMES) / 9 - 3.35) / 3.35 ** 2)
    want = pmf(3.35 * k, alpha)
    over = sum(want[3:])
    assert new["p_over"] == pytest.approx(over, abs=1e-6) and new["p_under"] == pytest.approx(1 - over, abs=1e-6) and new["p_push"] == 0
    assert new["side"] == ("over" if over > .5 else "under") and new["p_side"] == pytest.approx(max(over, 1 - over), abs=1e-6)
    total, low, high = 0, None, None
    for n, p in enumerate(want):
        total += p
        low = n if low is None and total >= .1 else low
        if total >= .9:
            high = n
            break
    assert new["range80"] == [low, high]
    assert new["home_side"] == {"version": "soccer-home-1", "side": "home" if home else "away", "factor": round(k, 4),
                                "projection": round(old["projection"], 6), "p_over": round(old["p_over"], 6), "p_under": round(old["p_under"], 6)}
    # the name the px-1 step, the holds and Pick of the Day look for stays, the inputs stay, the id is a new one
    assert new["model_version"] == old["model_version"] == reliability.COUNT and new["inputs"] == old["inputs"] and new["id"] != old["id"]
    assert set(new) - set(old) == {"home_side"} and set(old) <= set(new)


def test_the_letter_is_read_at_the_new_chance(monkeypatch):
    offer = underdog(True, "3.5")
    old, new = both(monkeypatch, offer, facts(offer, [6, 3, 5, 4, 6, 3, 5, 2, 4, 5]))
    letter = model.policy.grade(new["p_side"], "underdog", offer["variant"], multiplier=offer["sides"][new["side"]]["multiplier"]).letter
    assert new["p_side"] > old["p_side"] and new["side"] == "over" and new["grade"] == letter


@pytest.mark.parametrize("value", [None, "", "0", "off", "false"])
def test_switch_off_is_main(monkeypatch, value):
    monkeypatch.delenv("SOCCER_HOME_SIDE", raising=False) if value is None else monkeypatch.setenv("SOCCER_HOME_SIDE", value)
    offer = underdog()
    fact = facts(offer)
    got = model.make_forecast(offer, fact, NOW)
    monkeypatch.setattr(soccer_home, "apply", lambda fitted, offer, facts: fitted)    # make_forecast without this step
    assert model.encode(got[0]) == model.encode(model.make_forecast(offer, fact, NOW)[0]) and "home_side" not in got[0]


def test_the_sports_service_starts_with_it_on_and_a_zero_in_render_turns_it_off(monkeypatch):
    for env, want in (({}, True), ({"SOCCER_HOME_SIDE": "0"}, False)):
        service.apply_default_flags(env)
        monkeypatch.setenv("SOCCER_HOME_SIDE", env["SOCCER_HOME_SIDE"])
        assert soccer_home.enabled() is want


def test_lines_that_were_not_scored_keep_every_byte(monkeypatch):
    def same(offer, fact):
        old, new = both(monkeypatch, offer, fact)
        assert model.encode(old) == model.encode(new), offer["stat"]
        return old
    for stat in ("shots_on_target", "tackles", "clearances", "passes_attempted", "goals"):
        same({**underdog(), "stat": stat}, facts(underdog()))
    assert same(underdog(), facts(underdog(), GAMES[:4]))["thin_model"]                                    # under 5 games
    half = {**underdog(line="1.5"), "scope": "first_half"}
    assert same(half, facts(half, scope="first_half"))["history_scope"] == "first_half"
    rule = {"extra_time": "possible", "p_extra_time": .3, "basis": "knockout_or_unseen_stage"}
    cup = prizepicks()
    for share in (0.0, 1 / 3):                                                                            # 0 = live: the plain name
        monkeypatch.setattr(expansion_scope, "ET_SHARE", share)
        assert same(cup, {**facts(cup, competition="mex.1"), "scope_rule": rule})["settlement_scope"] == "regulation_plus_extra_time"
    ninety = {"scope_rule": {**rule, "extra_time": "none"}}                                                # the same cup, 90 minutes only
    assert "home_side" in both(monkeypatch, cup, {**facts(cup, competition="mex.1"), **ninety})[1]
    for name in ("fifa.friendly", "uefa.nations", "fifa.world", "ned.1"):                                 # not in the fit; national teams
        same(cup, {**facts(cup, competition=name), **ninety})                                             # often play on neutral ground


def test_no_club_no_change(monkeypatch):
    def without(offer):
        assert soccer_home.side_of(offer) is None
        old, new = both(monkeypatch, offer, facts(offer))
        assert old == new
    o = underdog()
    without({**o, "teams": []})
    without({**o, "team": "Chelsea"})                                          # neither club
    without({**o, "team": "KOE", "team_names": ["Bayern München"]})            # both clubs
    without({**o, "platform": "sleeper"})
    for key in ("teams", "team", "team_names", "team_aliases"):               # missing, empty or of the wrong type: never an error
        for value in (None, "", [], [[], []], {}, {1: 2, 3: 4}, 5, True, [1, 2], [None, None], [5, [6]]):
            odd = {**o, "team": "Nobody", key: value}
            assert soccer_home.side_of(odd) is None or key == "team_aliases", (key, value)
            old, new = both(monkeypatch, odd, facts(o))
            assert model.encode(old) == model.encode(new)
        gone = {k: v for k, v in o.items() if k != key}
        assert model.make_forecast(gone, facts(o), NOW)[0]
    # PrizePicks: a short label that is neither side's name, with the player's own full club name beside it
    mine = prizepicks(True, team="Gunners", team_name="Arsenal FC")
    assert mine["team_names"] == ["Arsenal FC"] and soccer_home.side_of(mine) == "home"


def moved(values, line, side, rule=True):
    mean, alpha = soccer_home.spread(values)
    before = soccer_home.read(mean, alpha, line)
    return before, soccer_home.move(before, mean, alpha, line, "shots", side, rule)


def test_a_line_at_85_percent_before_or_after_keeps_its_numbers(monkeypatch):
    seen = set()
    for line in (.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5):
        for side, k in (("home", UP), ("away", DOWN)):
            before, after = moved(GAMES, line, side)
            mean, alpha = soccer_home.spread(GAMES)
            raw = soccer_home.read(mean * k, alpha, line)
            top = [max(r["p_over"], r["p_under"]) for r in (before, raw)]
            if max(top) >= .85:
                seen.add((top[0] >= .85, top[1] >= .85))
                assert after is None
            elif after:
                assert max(after["p_over"], after["p_under"]) < .85
    assert {(True, True), (False, True)} <= seen
    for line, two in (("0.5", ("higher", "lower")), ("6.5", ("higher",))):       # held today: published without a chance, and no copy of it
        offer = underdog(line=line, choices=two)
        old, new = both(monkeypatch, offer, facts(offer))
        assert old == new and "home_side" not in json.dumps(reliability.publication({"forecasts": {"k": new}}))


def test_a_withheld_row_never_carries_the_old_chance():
    offer = underdog()
    f = {k: v for k, v in model.make_forecast(offer, facts(offer), NOW)[0].items() if k != "inputs"}
    assert "home_side" in f
    held = reliability.publication({"forecasts": {"k": {**f, "p_side": .9}}})["forecasts"]["k"]
    assert reliability.protected(held) and "home_side" not in held


def test_a_line_never_newly_sits_across_from_its_projection():
    kept = across = 0
    for n in range(400):
        values = [(n * 7 + i * i * 3 + i * n) % 6 for i in range(5 + n % 9)]
        for line in (.5, 1.5, 2.5, 3.5):
            for side in ("home", "away"):
                before, after = moved(values, line, side)
                free = moved(values, line, side, rule=False)[1]
                if after is None and free is not None:
                    kept += 1
                    assert soccer_home.across(free, line) > soccer_home.across(before, line)
                if after is not None:
                    was, now = ([r["projection"] > line, round(r["projection"], 1) > line] if r["p_under"] > r["p_over"] else [False] * 2 for r in (before, after))
                    across += now[0]
                    assert was[0] >= now[0] and was[1] >= now[1]                                          # exactly, and as printed
                    assert not (after["p_over"] > after["p_under"] and after["projection"] < line)        # never an Over under its line
    assert kept > 50 and across > 20


def test_one_line_prints_the_same_numbers_at_both_apps(monkeypatch):
    """Underdog often offers the Over only. The same player, games and line never read one projection there and another at PrizePicks."""
    moves = keeps = 0
    for values in (GAMES, [1, 2, 0, 1, 3, 1, 2, 1], [2, 0, 1, 1, 3], [1, 4, 0, 3, 1, 2]):
        for line in (.5, 1.5, 2.5, 3.5, 4.5):
            for home in (True, False):
                seen = []
                for offer in (prizepicks(home, line), underdog(home, str(line)), underdog(home, str(line), choices=("higher",))):
                    new = both(monkeypatch, offer, facts(offer, values))[1]
                    seen.append([new.get(k) for k in ("projection", "range80", "p_over", "p_under", "home_side")])
                assert seen[0] == seen[1] == seen[2], (values, line, home)
                moves += seen[0][-1] is not None
                keeps += seen[0][-1] is None and moved(values, line, "home" if home else "away", rule=False)[1] is not None
    assert moves > 10 and keeps >= 2                                           # lines that move and lines the rule keeps


def test_an_over_only_line_moves_and_keeps_its_side(monkeypatch):
    offer = underdog(line="3.5", choices=("higher",))
    old, new = both(monkeypatch, offer, facts(offer))
    assert old["side"] == new["side"] == "over" and new["p_over"] > old["p_over"] and new["home_side"]["side"] == "home"


def test_another_model_under_the_same_name_is_left_alone():
    offer = underdog()
    fitted, _ = model.fit(offer, facts(offer), NOW)
    assert "home_side" in soccer_home.apply(fitted, offer, facts(offer))
    for change in ({"p_over": fitted["p_over"] + .01}, {"projection": fitted["projection"] * 1.01}):
        other = {**fitted, **change}
        assert soccer_home.apply(other, offer, facts(offer)) is other


def test_publish_reissues_a_line_once_and_the_switch_brings_the_old_one_back(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    offer = underdog()
    fact = facts(offer)
    monkeypatch.setattr(boards, "board", lambda req: (200, {"offers": [offer]}))
    monkeypatch.setattr(research, "saved", lambda sport: {"players": {research.key(offer): fact}})

    def run(at, value):
        monkeypatch.setenv("SOCCER_HOME_SIDE", value)
        assert model.publish("soccer", at)["published"] == 1
        with model.connect("soccer") as c:
            stored = [json.loads(r[0]) for r in c.execute("SELECT payload FROM forecasts ORDER BY rowid")]
        return stored, next(iter(json.loads((boards.root("soccer") / "forecasts.json").read_text(encoding="utf-8"))["forecasts"].values()))
    first = run(NOW, "0")
    second = run("2026-11-17T23:05:00Z", "1")
    third = run("2026-11-17T23:10:00Z", "1")
    back = run("2026-11-17T23:15:00Z", "0")
    assert [len(x[0]) for x in (first, second, third, back)] == [1, 2, 2, 2]
    assert back[1] == first[1] and third[1] == second[1] and second[1]["made_at"] == "2026-11-17T23:05:00Z"
    assert second[0][0] == first[0][0] and second[0][1]["home_side"]["p_over"] == round(first[1]["p_over"], 6)
    # the settled record reads the stored row: its side and chance are the ones published
    assert {k: second[0][1][k] for k in ("side", "p_side", "grade", "projection")} == {k: second[1][k] for k in ("side", "p_side", "grade", "projection")}


def test_the_offer_and_the_facts_are_not_changed():
    offer = underdog()
    fact = facts(offer)
    keep = copy.deepcopy((offer, fact))
    model.make_forecast(offer, fact, NOW)
    assert (offer, fact) == keep

"""narrow-1231 (league_cut.NARROW, SCOUT_LEAGUE_NARROW_1231): in hockey and the two college leagues a line that left or changed closes the lines
of its own player and stat, not everything he has. The real publication, grading and answer path of test_league_cut_1231, made-up documents."""
import json
import random
import time

import pytest

import grade_every as ge
import league_cut
import league_ready as lr
import server
from tests.test_league_cut_1231 import evening, key, opened, partial, said, slow, speaks, stats, true_to  # noqa: F401

THREE = pytest.mark.parametrize("evening", ["nhl", "cfb", "cbb"], indirect=True)
HIM = "Player N1 Last1"


def his(doc, name=HIM):
    """{stat: do the lines of this player with it still say something?}"""
    out = {}
    for r in doc["records"]:
        if r["player"]["name"] == name:
            out.setdefault(r["market"]["stat"], set()).add(speaks(r))
    return out


def forecasts(e, players=(1, 2)):
    for a, p, s in e.lines:
        if p in players:
            e.lines[a, p, s] = dict(over=.7)


def official(e, monkeypatch):
    """The links carry the leagues' own player ids, the ones the grader trusts to tell two players of one name apart."""
    row, prefix = e.row, ge._SOURCES[e.sport]
    monkeypatch.setattr(e, "row", lambda *a, **k: json.loads(json.dumps(row(*a, **k)).replace(f"{e.sport}:off:P", prefix)))


@THREE
@pytest.mark.parametrize("what", ["left", "moved", "other games", "new"])
def test_only_his_lines_of_that_stat_close(evening, what):
    e = evening
    forecasts(e)
    k = "prizepicks", 1, "points"
    if what == "new":
        e.lines.pop(k)
    before = opened(e)
    assert set(map(frozenset, his(before).values())) == {frozenset({True})}
    change = {"left": lambda: e.lines.pop(k), "moved": lambda: e.lines[k].update(line=3.5, rev="r9"),
              "other games": lambda: e.lines[k].update(over=.36), "new": lambda: e.lines.update({k: dict(over=.7)})}[what]
    doc = partial(e, change, fresh=False)
    now = his(doc)
    assert now.pop("points") == {False} and set(map(frozenset, now.values())) == {frozenset({True})} and len(now) == 3
    assert his(doc, "Player N2 Last2")["points"] == {True}
    old, one = {key(r): r for r in before["records"]}, 0
    for r in doc["records"]:                                 # what stays is what was there, to the byte
        if r["player"]["name"] != HIM or r["market"]["stat"] != "points":
            assert r == old[key(r)]
            one += 1
    assert one > 60
    assert true_to(doc, e.complete()) > 20


@pytest.mark.parametrize("evening", ["nhl", "wnba", "mlb", "valorant", "cod"], indirect=True)
def test_a_league_without_proof_and_the_switch_close_all_he_has(evening, monkeypatch):
    e = evening
    if e.sport == "nhl":
        monkeypatch.setenv("SCOUT_LEAGUE_NARROW_1231", "0")
    assert not league_cut.narrow(e.sport)
    forecasts(e)
    doc = partial(e, lambda: e.lines.pop(("prizepicks", 1, "points")))
    assert not any(True in v for v in his(doc).values()) and True in his(doc, "Player N2 Last2")["points"]


@THREE
@pytest.mark.parametrize("what", ["start", "name"])
def test_a_change_of_the_player_or_his_game_closes_all_he_has(evening, what):
    e = evening
    forecasts(e)
    k = "prizepicks", 1, "points"
    doc = partial(e, lambda: e.lines[k].update({"start": dict(start=e.start + 7200), "name": dict(name="Player N1 Other")}[what]))
    assert not any(True in v for v in his(doc).values()) and True in his(doc, "Player N2 Last2")["points"]
    assert true_to(doc, e.complete()) > 10


@THREE
def test_two_players_of_one_name_close_whole(evening, monkeypatch):
    """A line without an official id is read with the lines of its name. Whether one or two players have that name can hang on one line."""
    e = evening
    official(e, monkeypatch)
    forecasts(e, (3, 4))
    for (a, p, s), v in e.lines.items():
        if p in (3, 4):
            v.update(name="Twin Name")
    for s in stats(e.sport)[:3]:                             # the second one has a single line left
        e.lines.pop(("prizepicks", 4, s))
        e.lines.pop(("underdog", 4, s))
    e.lines.pop(("prizepicks", 4, stats(e.sport)[3]))
    e.lines["underdog", 3, stats(e.sport)[0]] = dict(games=False, name="Twin Name")
    doc = partial(e, lambda: e.lines.pop(("underdog", 4, stats(e.sport)[3])))
    assert not any(True in v for v in his(doc, "Twin Name").values())
    whole = e.complete()
    assert true_to(doc, whole) > 10
    assert any(True in v for v in his(whole, "Twin Name").values())


def test_a_pair_closes_with_either_player_and_closes_neither(evening):
    e, both = evening, "Player N1 Last1 + Player N2 Last2"
    forecasts(e)
    e.lines["prizepicks", 50, "points"] = dict(name=both, over=.7)
    doc = partial(e, lambda: e.lines.pop(("prizepicks", 2, "goals")))
    assert his(doc, both) == {"points": {False}} and his(doc)["points"] == his(doc, "Player N2 Last2")["points"] == {True}
    e.lines["prizepicks", 51, "goals"] = dict(name=both, over=.7)
    doc = partial(e, lambda: e.lines.pop(("prizepicks", 50, "points")))
    assert his(doc, both) == {"goals": {False}}
    assert set(map(frozenset, his(doc).values())) == {frozenset({True})}


def cut(e, body, gone, now, **more):
    recs = {key(r): r for n in ("records", "novig_rows") for r in json.loads(body).get(n) or ()}
    changed = frozenset(gone), frozenset((*league_cut._who(recs[k]), recs[k]["market"]["stat"]) for k in gone), frozenset()
    return json.loads(league_cut._cut(e.sport, body, dict(lr._READY[e.sport], tail_until=now + 60, **more), changed, {}, now)[0])


def test_a_price_row_stays_only_beside_an_open_line_of_its_player_stat_and_period(evening):
    e = evening
    forecasts(e)
    whole = opened(e)
    now = time.time()
    mine = {r["market"]["stat"]: r for r in whole["records"] if r["player"]["name"] == HIM and r["offer"]["platform"] == "prizepicks"}
    price = [dict(r, offer=dict(r["offer"], platform="novig", offer_id="q-" + s)) for s, r in mine.items()]
    price.append(dict(price[0], market=dict(price[0]["market"], stat="hits"), offer=dict(price[0]["offer"], offer_id="q-hits")))
    price.append(dict(price[1], market=dict(price[1]["market"], period="first_period"), offer=dict(price[1]["offer"], offer_id="q-period")))
    body = lr._text(server, lr._READY["nhl"])[:-1] + b',"novig_rows":' + json.dumps(price, separators=(",", ":")).encode() + b"}"
    doc = cut(e, body, [key(mine["points"])], now)
    assert {r["offer"]["offer_id"] for r in doc["novig_rows"]} == {"q-" + s for s in stats("nhl") if s != "points"}
    other = next(r for r in whole["records"] if r["player"]["name"] == "Player N2 Last2")
    assert len(cut(e, body, [key(other)], now)["novig_rows"]) == 6                    # nothing happened to him: all stay


@pytest.mark.parametrize("evening", ["cfb"], indirect=True)
def test_a_quarter_closes_with_the_full_game_it_was_read_from(evening):
    e = evening
    forecasts(e)
    whole = opened(e)
    lines = [r for r in whole["records"] if r["player"]["name"] == HIM and r["offer"]["platform"] == "underdog"]
    for r in lines[:2]:
        whole["records"].append(json.loads(json.dumps(dict(r, market=dict(r["market"], period="q1"), offer=dict(r["offer"], offer_id="q" + r["offer"]["offer_id"])))))
    body = json.dumps(whole, separators=(",", ":")).encode()
    a, b = lines[:2]
    doc = {key(r): r for r in cut(e, body, [key(a)], time.time())["records"]}
    assert not speaks(doc["underdog", "q" + a["offer"]["offer_id"]]) and speaks(doc["underdog", "q" + b["offer"]["offer_id"]]) and speaks(doc[key(b)])


@THREE
@pytest.mark.parametrize("seed", range(2))
def test_what_stays_open_is_what_the_complete_board_says_and_more_stays(evening, monkeypatch, seed):
    """Lines that leave, move, come new, get other games or another forecast, two players of one name, pairs: line by line."""
    e, r = evening, random.Random(100 + seed)
    official(e, monkeypatch)
    e.fill(30)
    chances = [None, None, .36, .42, .58, .66, .73]
    for (a, p, s), v in e.lines.items():
        v.update(games=r.random() < .7, over=r.choice(chances), **({"name": "Twin Name"} if p in (3, 4) else {}))
    for n in range(4):
        e.lines["prizepicks", 50 + n, "points"] = dict(name=f"Player N{n} Last{n} + Player N{n + 9} Last{n + 9}", over=r.choice(chances))
    narrow = wide = 0
    for _ in range(3):
        opened(e)
        for _ in range(2):
            for k in r.sample(sorted(e.lines), 3):
                e.lines.pop(k)
            for k in r.sample(sorted(e.lines), 4):
                e.lines[k].update(rev=f"r{r.randrange(10**6)}", line=r.choice((.5, 1.5, 2.5)))
            for k in r.sample(sorted(e.lines), 4):
                e.lines[k].update(games=r.random() < .5)
            for k in r.sample(sorted(e.lines), 3):
                e.lines[k].update(over=r.choice(chances))
            e.lines[r.choice(("prizepicks", "underdog")), r.randrange(40), r.choice(stats(e.sport))] = dict(over=r.choice(chances))
            e.publish()
        slow(e)
        doc = e.read()[1]
        assert doc["partial"] == 1
        kept = lr._READY[e.sport]
        kept.pop("cut", None)
        monkeypatch.setenv("SCOUT_LEAGUE_NARROW_1231", "0")
        old = league_cut.serve(server, e.sport, (kept,))
        wide += sum(map(speaks, json.loads(lr._text(server, old))["records"]))
        monkeypatch.setenv("SCOUT_LEAGUE_NARROW_1231", "1")
        narrow += true_to(doc, e.complete())
    assert narrow > 1.3 * wide > 0, (narrow, wide)


def test_nothing_of_another_stat_moves_when_a_stat_leaves_the_board(evening):
    """The rule itself, in the grader: change how it borrows and this fails."""
    e, r = evening, random.Random(3)
    e.fill(20)
    for v in e.lines.values():
        v.update(games=r.random() < .6, over=r.choice([None, .36, .58, .7]))
    e.publish()
    import workspace_newsports as wn
    body = wn._SNAP["nhl"]["body"]
    rows = json.loads(body)["records"]

    def graded(some):
        ge.reset()
        out = ge.build("nhl", json.dumps(dict(sport="nhl", records=some), separators=(",", ":")).encode(), now=time.time())[0]
        return {key(x): said(x) for x in json.loads(bytes(out))["records"]}
    whole = graded(rows)
    assert sum(v[0] is not None for v in whole.values()) > 40
    for s in stats("nhl"):
        rest = graded([x for x in rows if x["market"]["stat"] != s])
        assert len(rest) == 120 and all(whole[k] == v for k, v in rest.items())

"""Same roster proof, pinned revisions and published logs on the fast NHL price pass."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import identity, member_research, nhl_pp_facts as facts, nhl_pp_keep as keep, splits, store
from sports.tests.test_nhl_pp_facts_1227 import db, publish  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import ASOF, NOW, offer

SWITCH = "SPORTS_NHL_PP_FAST_1229"


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setenv(SWITCH, "1")


def test_index_keeps_source_order_namesakes_stale_rows_and_every_current_check(db):
    events, players = member_research.discover.load()
    one, = players
    alt = dict(one, name="Another player", aliases=["FIXTURE-PLAYER", "Fixture Player"], id="nhl:nhl:55")
    stale = dict(alt, observed_at=(NOW - timedelta(hours=7)).isoformat())
    future = dict(alt, observed_at=(NOW + timedelta(seconds=1)).isoformat())
    for roster in ([one, alt], [alt, one], [one, stale], [future, one], [stale, alt, one], [alt],
                   [one, dict(alt, team_id=2)], [one, dict(alt, event_id="nhl:nhl:22")],
                   [one, dict(alt, roster_basis=["pp", "other", ASOF])]):
        memo = {}
        for name in ("Fixture Player", "Another player", "Missing"):
            o = offer(player=name)
            expected = identity.resolve(o, events, roster, now=ASOF)
            assert identity.resolve(o, events, roster, now=ASOF, memo=memo) == expected
        assert memo[identity._INDEX].nhl_slots <= 1024
    ix = identity._Catalog(events, [alt, one])
    assert ix.nhl_prices(1, "fixtureplayer") == [alt, one]
    assert not identity.resolve(offer(), events, [one, alt], now=ASOF, memo={})["resolved"]
    assert identity.resolve(offer(), events, [one, stale], now=ASOF, memo={})["resolved"]


def test_a_broken_clock_on_an_unrelated_player_is_not_hidden(db):
    events, players = member_research.discover.load()
    roster = players + [dict(players[0], id="nhl:nhl:230", name="Other", observed_at="not-a-clock")]
    for memo in (None, {}):
        with pytest.raises(ValueError):
            identity.resolve(offer(), events, roster, now=ASOF, memo=memo)


def test_nonstandard_spelling_and_underdog_never_depend_on_the_shortlist(db, monkeypatch):
    events, players = member_research.discover.load()
    def forbidden(*args):
        pytest.fail("a special spelling or another provider needs its full roster")
    monkeypatch.setattr(identity._Catalog, "nhl_prices", forbidden)
    for o in (offer(platform="underdog"), offer(player_id="nhl:prizepicks:348301", player="Jeff Viel")):
        assert identity.resolve(o, events, players, now=ASOF, memo={}) == identity.resolve(o, events, players, now=ASOF)


def test_too_many_candidates_retain_the_full_roster(db):
    events, players = member_research.discover.load()
    many = [dict(players[0], id=f"nhl:nhl:{i}") for i in range(200)]
    ix = identity._Catalog(events, many)
    assert ix.nhl_prices(1, "unknown") == many and ix.nhl_slots == 0
    many = [dict(players[0], aliases=[f"name{i}" for i in range(1025)])]
    ix = identity._Catalog(events, many)
    assert ix.nhl_prices(1, "unknown") == many and ix.nhl_slots == 0


def seed(db):
    boxes = store.history(db / "history.db", "nhl", "nhl:nhl:4", 40, as_of=ASOF)
    extra, details = [], []
    for n in range(19):
        b = deepcopy(boxes[0])
        b.pop("_revision")
        b.update(start=(NOW - timedelta(days=n+3)).isoformat(), event_id=f"nhl:nhl:{2025020400-n}")
        d = splits._detail(b, {"full_game:power_play_points": 1}, ASOF)
        d["stats"]["first_period:shots_on_goal"] = 1
        d["context"]["first_period"] = [240, 2, 6, "D"]
        extra.append(b)
        details.append(d)
    store.append(db / "history.db", extra)
    store.append(db / "splits" / "history.db", details)
    _, first = publish(db)
    assert len(first[0]["research_log"]["games"]) == 20
    assert first[0]["research_log"]["point"]["n"] == 20
    return (db / facts.NAME).read_bytes()


def test_full_and_period_outputs_and_next_pins_do_not_change(db, monkeypatch):
    raw = seed(db)
    path = db / facts.NAME
    calls, original = [], keep._block
    def count(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(keep, "_block", count)
    outcomes = []
    for mode in ("0", "1"):
        monkeypatch.setenv(SWITCH, mode)
        path.write_bytes(raw)
        calls.clear()
        doc, rows = publish(db, 70)
        assert doc["counts"]["nhl_pp_fact_hits"] == 5 and doc["counts"]["nhl_pp_1p_fact_hits"] == 4
        assert not doc["counts"].get("nhl_pp_detail_reads") and not doc["counts"].get("nhl_pp_box_reads")
        outcomes.append((rows, wire.digest(doc["research_prices"]), path.read_bytes(), len(calls)))
    assert outcomes[0][:3] == outcomes[1][:3]
    assert outcomes[1][3] == 2 < outcomes[0][3]  # one on opening, one on publishing


@pytest.mark.parametrize("problem", ["duplicate", "order", "naive", "future", "length", "current"])
def test_authentic_checksum_is_insufficient_without_order_clocks_and_scope(db, problem):
    raw = seed(db)
    header, frame = raw[32:].splitlines()
    data = json.loads(frame)
    games = data[4]
    if problem == "duplicate":
        games[1][0] = games[0][0]
    elif problem == "order":
        games[0], games[1] = games[1], games[0]
    elif problem == "naive":
        games[1][1] = "2025-01-02T12:00:00"
    elif problem == "future":
        games[0][1] = (NOW + timedelta(hours=4)).isoformat()
    elif problem == "length":
        next(iter(data[5].values()))[1].pop()
    else:
        games[0][0] = "nhl:nhl:900"
    facts._publish(db / facts.NAME, header + b"\n" + facts._raw(data) + b"\n")
    doc, rows = publish(db, 60)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    assert rows[0]["research_log"]["games"][0][0] != "nhl:nhl:900"

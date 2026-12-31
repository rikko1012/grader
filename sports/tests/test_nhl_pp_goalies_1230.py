"""Five goalie lines behind the ready skater queue on the Dec 30 slate."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_full
from sports.new_sports import history, member, member_research as mr, nhl_pp_goalies as goalies
from sports.new_sports import nhl_pp_keep as keep, nhl_sources, price_options, store
from sports.tests.test_nhl_pp_middle_1230 import AT, board, clock, db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import AT as OBSERVED, START, attach, item, offer

SWITCH = "SPORTS_NHL_PP_GOALIES_1230"


def cards(index=0):
    pid, name = 8000 + index, "Keeper " + chr(65 + index)
    base = dict(offer("goals", scope="full_game"), role="G", player=name, player_id=f"nhl:prizepicks:{16000+index}")
    person = dict(id=f"nhl:nhl:{pid}", name=name, role="G", team_id=1, sport="nhl", observed_at=OBSERVED)
    saves = dict(base, stat="saves", label="Goalie Saves", line=22.5, variant="standard",
                 offer_id=str(64000+index), sides={s: {"multiplier": None} for s in ("over", "under")})
    primary = member._bare_row("nhl", wire.rid(saves), saves, AT)
    primary["link"] = dict(player_id=person["id"], event_id="nhl:nhl:900")
    lines = [dict(base, stat=k, label=goalies.LABELS[k], line=2.5 if k == "goals_allowed" else 59.25,
                  offer_id=str(30000+index*10+j)) for j, k in enumerate(("goals_allowed", "minutes"))]
    boxes = []
    for i in range(10):
        player = dict(playerId=pid, position="G", toi=f"59:{59-i}", saves=20+i,
                      goalsAgainst=i%4, shotsAgainst=20+i+i%4)
        game = dict(id=2025020412-i, gameState="OFF", homeTeam=dict(id=1), awayTeam=dict(id=2),
                    startTimeUTC=(datetime.fromisoformat(START) - timedelta(days=2*i)).isoformat(),
                    playerByGameStats=dict(homeTeam=dict(goalies=[player])))
        boxes.extend(history.nhl_box(game, OBSERVED))
    return person, primary, lines, boxes


def test_only_five_unread_goalie_terms_join_after_every_ordinary_receipt(board, db, clock, monkeypatch):
    _, offers, roster = board
    rows, extras, boxes = [], [], []
    for i, markets in enumerate(((0,), (1, 0), (1,), (0,))):
        person, primary, lines, games = cards(i)
        roster.append(person)
        rows.append(primary)
        boxes.extend(games)
        extras.extend(lines[j] for j in markets)
    store.append(db / "history.db", boxes)
    offers = offers + extras
    normal = attach(db, offers, seconds=9)
    assert normal["counts"]["nhl_pp_logs"] == 1560 and normal["counts"]["nhl_pp_facts_kept"] == 1555
    expected = normal["research_prices"][wire.PP]["other"][-5:]
    handoff = {}
    mr.attach(db, "nhl", rows, AT.isoformat(), 9000000, 10, nhl_handoff=handoff)
    assert all(r["research_log"]["stat"] == "saves" for r in rows)
    seen = offers[0]["observed_at"]
    block = dict(sport="nhl", platform=wire.PP, seen=seen, main={}, other=[item(o) for o in offers])
    original, lookup = mr._attach, keep.Kept.lookup

    def delay(directory, sport, pending, at, room, left, history, *args):
        clock[0] += 1.55
        return original(directory, sport, pending, at, room, left-1.55, history, *args)

    def pressure(reader, row, proof, detail, warm):
        clock[0] += 1.45/960.5 if clock[0] < 3 else .00055
        return lookup(reader, row, proof, detail, warm)

    def cold(*args, **kwargs):
        pytest.fail("optional goalie work attempted a new player read")

    monkeypatch.setattr(keep.Kept, "lookup", pressure)
    monkeypatch.setattr(mr, "_attach", delay)
    monkeypatch.setattr(nhl_sources.Window, "single", cold)
    monkeypatch.setattr(store, "history", cold)

    def replay(enabled, pending=None):
        clock[0] = 0.
        monkeypatch.setenv(SWITCH, str(int(enabled)))
        doc = dict(sport="nhl", rows=deepcopy(rows), counts={}, feeds={wire.PP: dict(at=seen, state="ok")})
        price_options.attach(doc, {wire.PP: block}, AT, 12000000, directory=db, seconds=9,
                             nhl_handoff=dict(handoff), nhl_pending=pending)
        counts = doc["counts"]
        assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        assert counts["nhl_pp_1p_sent_logs"] == 607 and doc["rows"] == rows
        assert len(price_options._encode(doc["research_prices"])) <= wire.MAX_WIRE
        assert clock[0] <= 3.55
        return doc["research_prices"][wire.PP]["other"]

    old, new = replay(False), replay(True)
    assert new[:-5] == old[:-5] and all(not entry[2] for entry in old[-5:])
    assert replay(True, SimpleNamespace(peers=[1])) == old
    # A measured worker can protect all five verified UD identity packets and
    # still seal the same PP goalie histories. Publication still runs last.
    from sports.tests.test_nhl_peer_room_1231 import issued
    pending, doc = issued(5, AT)
    doc["rows"].extend(deepcopy(rows))
    doc["feeds"][wire.PP] = dict(at=seen, state="ok")
    clock[0] = 0.
    price_options.attach(doc, {wire.PP: block}, AT, 12000000, directory=db, seconds=9,
                         nhl_handoff=dict(handoff), nhl_pending=pending,
                         nhl_publish=lambda size: pending.publish(doc, 7000, 12000000, priced_size=size))
    assert doc["research_prices"][wire.PP]["other"] == new
    assert doc["counts"]["nhl_peers"] == 5 and clock[0] <= 3.55
    assert doc["rows"][5:] == rows
    assert all("nhl_peer" in r and "research_log" not in r for r in doc["rows"][:5])
    for prior, result, ordinary in zip(old[-5:], new[-5:], expected, strict=True):
        assert prior[:2] == result[:2]
        row = wire.extra("nhl", seen, result, AT.timestamp())[0]
        log = row["research_log"]
        assert len(log["games"]) == 10 and log["games"] == ordinary[2][3]["games"]
        assert row["price_ladder_only"] and "point" not in log
        assert not nhl_full.eligible(row["offer"], log, AT.timestamp())
        assert not ({"forecast", "policy", "units", "join"} & row.keys())
        assert not wire.extra("nhl", seen, result, wire.ts(seen)+wire.LIFE)


@pytest.fixture
def run():
    person, primary, lines, boxes = cards()
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=OBSERVED, start=lines[0]["start"],
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    rows = [dict(offer=o, _ladder_key="key") for o in lines]
    state = SimpleNamespace(primary=[primary], players=[person], boxes=boxes, rows=rows, events=[event], late={},
                            tick=3.4, cost=0., alive=True, source=True, count=0, unpin=False, oldest=0)

    def warm(path, pid, *, as_of):
        state.count += 1
        state.tick += state.cost
        state.alive = not state.unpin
        return state.boxes

    def view(path, checked):
        return ("stamp", {}, lambda: state.alive, None) if state.source else None

    data = SimpleNamespace(nhl_fact_source=view, warm_nhl=warm)

    def issue():
        tail = data, None, state.rows, state.oldest, state.late, state.events, state.players
        return list(goalies.seal(state.primary, tail, lines[0]["observed_at"], AT.isoformat(),
                                 3.55, lambda: state.tick, price_options._size))
    return state, issue


def test_each_source_game_is_explicit_and_shared_only_by_exact_keeper(run):
    state, issue = run
    result = issue()
    assert state.count == 1 and len(result) == 2
    assert [r[1][3]["games"][0][-1] for r in result] == [0, 59+59/60]
    assert all(row[1][1:3] == [AT.isoformat(), None] for row in result)
    state.oldest = 1
    assert len(issue()) == 1
    state.late[id(state.rows[1])] = True
    assert not issue()


@pytest.mark.parametrize("fault", [
    "cold", "unpinned", "lost", "nostamp", "slow", "expired", "ambiguous", "duplicate", "stale", "shift",
    "other_id", "other_event", "other_team", "other_role", "other_offer", "prior_lock", "sibling_lock",
    "missing_value", "wrong_count", "skater", "wrong_player", "future", "duplicate_event", "partial", "bench",
    "pending", "missing_link", "inactive", "side", "scope", "price", "stat", "offer_id", "team_name", "fraction",
])
def test_no_unproven_recovery(run, fault):
    state, issue = run
    b, p, primary = state.boxes[0], state.players[0], state.primary[0]
    if fault == "cold": state.boxes = None
    if fault == "unpinned": state.alive = False
    if fault == "lost": state.unpin = True
    if fault == "nostamp": state.source = False
    if fault == "slow": state.cost = .021
    if fault == "expired": state.tick = 3.55
    if fault == "ambiguous": state.players.append(dict(p, id="nhl:nhl:99999"))
    if fault == "duplicate": state.primary.append(deepcopy(primary))
    if fault == "stale": p["observed_at"] = wire.iso(AT.timestamp()-21601)
    if fault == "shift": state.events[0]["start"] = wire.iso(wire.ts(state.events[0]["start"])-60)
    if fault == "other_id": primary["link"]["player_id"] = "nhl:nhl:99999"
    if fault == "other_event": primary["link"]["event_id"] = "nhl:nhl:99999"
    if fault == "other_team": p["team_id"] = 2
    if fault == "other_role": p["role"] = "D"
    if fault == "other_offer": primary["offer"]["player_id"] = "nhl:prizepicks:22222"
    if fault == "prior_lock": primary["source_lock"] = wire.iso(AT.timestamp()+100)
    if fault == "missing_value": b["stats"].pop("goals_allowed")
    if fault == "wrong_count": b["stats"]["saves"] += 1
    if fault == "skater": b["context"]["role"] = "skater"
    if fault == "wrong_player": b["player_id"] = "nhl:nhl:99999"
    if fault == "future": b["known_at"] = wire.iso(AT.timestamp()+1)
    if fault == "duplicate_event": state.boxes.append(deepcopy(b))
    if fault == "partial": b["context"]["completed"] = False
    if fault == "bench": b["stats"]["minutes"] = 0
    if fault == "pending": primary["quote"]["missing_reason"] = "refresh_pending"
    if fault == "missing_link": del primary["link"]
    if fault == "inactive": primary["quote"]["expires_at"] = AT.isoformat()
    if fault == "team_name": primary["offer"]["team_name"] = "Different"
    if fault == "fraction": b["stats"].update(saves=19.5, goals_allowed=.5)
    for r in state.rows:
        if fault == "sibling_lock": r["source_lock"] = wire.iso(AT.timestamp()+100)
        if fault == "side": r["offer"]["sides"] = {"under": {}}
        if fault == "scope": r["offer"]["scope"] = "first_period"
        if fault == "price": r["offer"]["variant"] = "demon"
        if fault == "stat": r["offer"]["label"] = "Goalie Saves"
        if fault == "offer_id": r["offer"]["offer_id"] = primary["offer"]["offer_id"]
    assert not issue()

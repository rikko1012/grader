"""Provider-specific period history on a quoted ladder, never a forecast or settlement."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from offer_contracts import new_sports_prices as wire, nhl_market, nhl_period
from sports.new_sports import member, member_research, price_options, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_verified_splits_1213 import START, AT, ASOF, NEXT

NOW = datetime.fromisoformat(ASOF)
QUOTED = wire.iso(NOW.timestamp() - 1)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for key in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key, "1")


def offer(stat="shots_on_goal", **changes):
    o = dict(sport="nhl", platform=wire.PP, event_id="nhl:prizepicks:901", player_id="nhl:prizepicks:423",
             offer_id=str(8100 + list(nhl_period.LABELS).index(stat)), role="D", team="AAA", opponent="BBB",
             teams=["AAA", "BBB"], team_name="Alpha", opponent_name="Bravo", player="Fixture Player",
             scope="first_period", label=nhl_period.LABELS[stat], stat=stat, start=NEXT, match="AAA @ BBB",
             variant="goblin", line=.5, observed_at=QUOTED, sides={"over":{"multiplier":None}}, revision="a"*64)
    return dict(o, **changes)


def item(o):
    values = [[o["variant"], o["line"], wire.mask(o)], ["demon", 1.5, 1]]
    return [wire.pack(o), [wire.seal(o, values), values], None]


def setup(path, monkeypatch, *, who=4, fault=""):
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id=f"nhl:nhl:{who}", name="Fixture Player", team_id=1, observed_at=AT, role="D")
    players = [player]
    if fault == "duplicate":
        players.append(dict(player, id="nhl:nhl:999"))
    elif fault == "role":
        player["role"] = "C"
    elif fault == "stale":
        player["observed_at"] = START
    elif fault == "team":
        player["team_id"] = 2
    elif fault == "shift":
        event["start"] = wire.iso(wire.ts(NEXT)-60)
    monkeypatch.setattr(member_research.discover, "load", lambda *a: ([event], players))
    boxes, facts = details()
    if fault == "other_player":
        facts[0]["player_id"] = "nhl:nhl:999"
    elif fault == "later":
        facts[0].update(known_at=NEXT, observed_at=NEXT)
    elif fault == "revision":
        boxes[0]["stats"]["minutes"] += 2
    elif fault == "legacy":
        for f in facts:
            f["context"].pop("first_period_score", None)
            for field in ("goals", "assists", "points"):
                f["stats"].pop("first_period:" + field, None)
    store.append(path/"history.db", boxes)
    if fault != "missing":
        store.append(path/"splits"/"history.db", facts)


def attach(path, offers, *, now=NOW, seconds=3, previous=None, limit=member.MAX_BYTES):
    seen = offers[0]["observed_at"]
    block = dict(sport="nhl", platform=wire.PP, seen=seen, main={}, other=[item(o) for o in offers])
    doc = dict(sport="nhl", rows=[], counts={}, feeds={wire.PP:dict(at=seen, state="ok")})
    price_options.attach(doc, {wire.PP:block}, now, limit, directory=path, seconds=seconds, previous=previous)
    return doc


def rows(doc, now=NOW):
    block = doc["research_prices"][wire.PP]
    return [wire.extra("nhl", block["seen"], e, now.timestamp())[0] for e in block["other"]]


@pytest.mark.parametrize("who,values", [(4,[1,1,0,1]), (3,[0,0,1,1])])
def test_exact_first_period_enters_the_real_optional_reader_only(tmp_path, monkeypatch, who, values):
    setup(tmp_path, monkeypatch, who=who)
    offers = [offer(stat) for stat in nhl_period.LABELS]
    doc = attach(tmp_path, offers)
    assert doc["counts"]["nhl_pp_logs"] == 4
    evidence = rows(doc)
    assert len(evidence) == 4
    for row, o, value in zip(evidence, offers, values):
        log = row["research_log"]
        assert log["games"] == [["nhl:nhl:2025020412", START, 2, value]]
        assert row["link"] == dict(player_id=f"nhl:nhl:{who}", event_id="nhl:nhl:900")
        assert row["price_ladder_only"] and "point" not in log and "forecast" not in row
        assert not nhl_market.result_key(wire.PP,log["event_id"],log["player_id"],o["stat"],o["scope"])
        assert not splits.supported("nhl",o)
        assert not splits.games("nhl", o, {}, [], [], ASOF)
        assert not splits.games("nhl", o, {}, [], [], ASOF, pp_research=True, include_void=True)
        primary = member._bare_row("nhl",wire.rid(o),o,NOW)
        assert not member_research.attach(tmp_path, "nhl", [primary], ASOF, 50000, 3)
        assert "research_log" not in primary


@pytest.mark.parametrize("fault", ["duplicate","role","stale","team","shift","other_player","revision","later","missing","void"])
def test_failed_proof_never_becomes_full_game_or_zero(tmp_path, monkeypatch, fault):
    setup(tmp_path, monkeypatch, who=6 if fault=="void" else 4, fault=fault)
    result = rows(attach(tmp_path, [offer(k) for k in nhl_period.LABELS]))
    assert len(result) == 4
    assert all("research_log" not in row and "link" not in row for row in result)
    if fault == "shift":
        assert all(wire.ts(row["source_lock"]) == wire.ts(NEXT)-60 for row in result)


@pytest.mark.parametrize("fault", ["duplicate","role","team","stale","revision","missing","other_player","legacy","later","void","failure"])
def test_failed_or_superseded_current_proof_retires_old_results(tmp_path, monkeypatch, fault):
    before, after = tmp_path / "earlier", tmp_path / "current"
    setup(before,monkeypatch)
    prior = attach(before, [offer("goals")])
    assert rows(prior)[0]["research_log"]["games"][0][-1] == 1
    now = NOW + timedelta(seconds=25)
    setup(after,monkeypatch,who=6 if fault=="void" else 4,fault=fault)
    if fault == "failure":
        def broken(*args, **kwargs):
            raise OSError("unavailable")
        monkeypatch.setattr(member_research, "attach", broken)
    renewed = [offer("goals",observed_at=wire.iso(now.timestamp()-1))]
    current, = rows(attach(after,renewed,now=now,previous=prior),now)
    assert "research_log" not in current and "link" not in current


@pytest.mark.parametrize("fault", ["","revision","legacy","missing","role","empty_roster"])
def test_known_earlier_start_survives_missing_facts_and_repeated_refreshes(tmp_path,monkeypatch,fault):
    setup(tmp_path,monkeypatch,fault=fault)
    events, players = member_research.discover.load()
    if fault == "empty_roster":
        players.clear()
    lock = NOW + timedelta(seconds=60)
    events[0]["start"] = lock.isoformat()
    source = offer("goals", start=(lock + timedelta(seconds=60)).isoformat())
    doc = attach(tmp_path,[source])
    current, = rows(doc)
    assert current["source_lock"] == lock.isoformat()
    assert not wire.extra("nhl",QUOTED,doc["research_prices"][wire.PP]["other"][0],lock.timestamp())
    for offset in (1, 6):
        now = lock + timedelta(seconds=offset)
        price = dict(source,observed_at=wire.iso(now.timestamp()-1))
        doc = attach(tmp_path,[price],now=now,previous=doc)
        assert not doc.get("research_prices")


def test_existing_shots_only_packet_does_not_fabricate_zeroes(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, fault="legacy")
    shots, *scoring = rows(attach(tmp_path, [offer(k) for k in nhl_period.LABELS]))
    assert shots["research_log"]["games"][0][3] == 1
    assert all("research_log" not in row for row in scoring)


def test_keep_prices_and_age_through_renewal_without_a_second_query(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    source = [offer(k) for k in nhl_period.LABELS]
    previous = attach(tmp_path, source)
    now = NOW + timedelta(seconds=150)
    renewed = [dict(o, observed_at=now.isoformat()) for o in source]
    doc = attach(None, renewed, now=now, previous=previous)
    assert all(x["quote"]["evaluated_at"] == ASOF and x["research_log"] for x in rows(doc, now))
    assert all("research_log" not in x for x in rows(doc, now+timedelta(seconds=31)))
    different = [dict(o, revision="b"*64) for o in renewed]
    assert all("research_log" not in x for x in rows(attach(None,different,now=now,previous=previous), now))
    # Every compact quote must still fit even if there is no room for renewals.
    plain = attach(None, renewed, now=now)
    limit = len(price_options._encode(plain)) + 1200
    short = attach(None, renewed, now=now, previous=previous, limit=limit)
    assert len(rows(short, now)) == 4 and len(price_options._encode(short)) <= limit


@pytest.mark.parametrize("fault", ["player","event","count","opponent","scope","stamp","grade","duplicate","late","line","revision","role","provider"])
def test_repacking_outer_envelope_cannot_transplant_a_split(tmp_path, monkeypatch, fault):
    setup(tmp_path,monkeypatch)
    entry, = attach(tmp_path,[offer()])["research_prices"][wire.PP]["other"]
    compact, quote, (_, checked, lock, log) = deepcopy(entry)
    o = wire.unpack("nhl", QUOTED, compact)
    if fault == "player":
        log["player_id"] = "nhl:nhl:9"
    elif fault == "event":
        log["event_id"] = "nhl:nhl:9"
    elif fault == "count":
        log["games"][0][3] = 7
    elif fault == "opponent":
        log["games"][0][2] = 9
    elif fault == "scope":
        log["scope"] = "full_game"
    elif fault == "stamp":
        checked = QUOTED
    elif fault == "grade":
        log["point"] = {"projection":14}
    elif fault == "duplicate":
        log["games"] *= 2
    elif fault == "late":
        log["games"][0][1] = NEXT
    elif fault == "line":
        o["line"] = 2.5
    elif fault == "revision":
        o["revision"] = "b"*64
    elif fault == "role":
        o["role"] = "F"
    else:
        o["player_id"] = "nhl:prizepicks:99"
    compact, quote, _ = item(o)
    stamp = wire.digest(["nhl", QUOTED, compact, checked, lock, log])
    assert not wire.extra("nhl", QUOTED, [compact,quote,[stamp,checked,lock,log]], NOW.timestamp())


def test_already_reserved_event_locks_do_not_displace_a_price(tmp_path, monkeypatch):
    setup(tmp_path,monkeypatch,fault="shift")
    block = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={},
                 other=[item(offer(s)) for s in nhl_period.LABELS])
    full = offer(offer_id="11111",player_id="nhl:prizepicks:1001",scope="full_game")
    primary = member._bare_row("nhl",wire.rid(full),full,NOW)
    primary["source_lock"] = wire.iso(wire.ts(NEXT)-60)
    def render(directory, limit):
        doc = dict(sport="nhl", rows=[primary], counts={}, feeds={wire.PP:dict(at=QUOTED,state="ok")})
        price_options.attach(doc,{wire.PP:block},NOW,limit,directory=directory,seconds=3)
        return doc
    limit = price_options._size(render(None,member.MAX_BYTES)) + 1500
    without = rows(render(None,limit))
    with_reader = rows(render(tmp_path,limit))
    assert len(without) == len(with_reader) == 4
    assert all(x["source_lock"] == primary["source_lock"] for x in with_reader)


def test_same_read_one_pass_full_game_first_even_when_supplier_order_is_reversed(tmp_path, monkeypatch):
    setup(tmp_path,monkeypatch)
    called = []
    original = member_research.attach
    def observe(directory,sport,rows,at,room,seconds,**kwargs):
        called.append((len(rows),seconds))
        return original(directory,sport,rows,at,room,seconds,**kwargs)
    monkeypatch.setattr(member_research,"attach",observe)
    full = offer(offer_id="11111",player_id="nhl:prizepicks:1001",scope="full_game")
    doc = attach(tmp_path,[*[offer(stat) for stat in nhl_period.LABELS],full])
    assert len(called)==1 and called[0][0]==5 and 0 < called[0][1] <= 3
    full_log = rows(doc)[-1]["research_log"]
    assert full_log["scope"]=="full_game" and full_log["games"][0][3]==2
    assert rows(doc)[0]["research_log"]["games"][0][3]==1

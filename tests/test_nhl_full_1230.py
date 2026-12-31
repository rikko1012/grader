"""A restart between NHL worker passes, using synthetic game reports and actual quote and member readers."""
from copy import deepcopy
import json

import pytest

import grade_every
import server
import workspace_ladders
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_full as full
from sports.new_sports import current_quotes, member, member_research, nhl_full, quotes
from sports.tests.test_pp_nhl_period_research_1226 import NOW, item, offer, setup
from tests.test_nhl_blink_1230 import C, ENV, at, lock_at, periods, site


def feed(site, seen, change=None, *, other=None, gone=False, witnessed=True):
    standard = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal", observed_at=at(seen))
    offers = [dict(o, observed_at=at(seen)) for o in site.offers]
    if gone:
        offers.pop()
    if change:
        offers[-1].update(change)
    items = [item(o) for o in offers]
    if other:
        prices = items[-1][1]
        prices[1][1][1] = other
        prices[0] = wire.seal(offers[-1], prices[1])
    block = dict(sport="nhl", platform=wire.PP, seen=at(seen), main={}, other=items)
    parsed = dict(offers=[standard], received=1 + 2 * len(items), research_prices=block)
    doc = quotes._inventory("nhl", wire.PP, at(seen), parsed, directory=site.dir if witnessed else None)
    member.write(site.dir / "offers.json", doc)
    return doc


def worker(site, *, seen=-100, source=-10, roster=-30, event=-40, start=None):
    setup(site.dir, site.mp)
    cal, people = member_research.discover.load()
    cal[0]["observed_at"], people[0]["observed_at"] = at(event), at(roster)
    if start is not None:
        cal[0]["start"] = at(start)
        for o in site.offers:
            o["start"] = at(start)
    site.mp.setattr(member, "source_success", lambda *_: C + source)
    feed(site, seen)
    doc = member.build(site.path, "nhl", now=NOW)
    site.worker(doc)
    return doc


def block(doc):
    return doc["research_prices"][wire.PP]


def card():
    snap = web._SNAP["nhl"]
    key = next(k for k, x in snap["index"].items() if x["offer"]["offer_id"] == "8000")
    return snap, key, snap["index"][key]


def test_two_skater_markets_share_only_the_game_check_within_each_pass(site):
    site.offers.append(offer("assists", scope="full_game", label="Assists", offer_id="8001"))
    calls, check = [], full._game_time

    def counted(*args):
        calls.append(args)
        return check(*args)

    site.mp.setattr(full, "_game_time", counted)
    first = worker(site)[nhl_full.PASS]
    assert set(first[1]) == {"8000", "8001"} and len(calls) == 1
    second = member.build(site.path, "nhl", now=NOW)[nhl_full.PASS]
    assert second == first and calls == [calls[0]] * 2


def test_cached_game_still_checks_each_count_opponent_order_and_cutoff():
    from functools import lru_cache
    game_time = lru_cache(maxsize=1024, typed=True)(full._game_time)
    o = offer("goals", scope="full_game", offer_id="8000")
    log = dict(player_id="nhl:nhl:4", event_id="nhl:nhl:900", stat="goals", scope="full_game")
    game = ["nhl:nhl:42", at(-300), 2, 1.0]

    def valid(*games, cutoff=C):
        current = dict(log, games=list(games))
        result = full.eligible(o, current, cutoff, game_time=game_time)
        assert result == full.eligible(o, current, cutoff)
        return result

    assert valid(game) and valid([*game[:3], 0])
    assert not valid(game, cutoff=C-300)
    for i, invalid in ((0, "nhl:nhl:0"), (0, log["event_id"]), (1, at(0)), (2, 0),
                       (3, True), (3, -1), (3, 1.5), (3, 201)):
        changed = game.copy()
        changed[i] = invalid
        assert not valid(changed)
    assert not valid(game, [game[0], at(-600), 2, 0])
    assert not valid(game, ["nhl:nhl:41", at(-299), 2, 0])


@pytest.mark.parametrize("first", [False, True])
def test_goalie_never_takes_away_another_skaters_restart_history(site, first):
    from sports.tests.test_nhl_pp_goalies_1230 import cards
    from sports.new_sports import store
    setup(site.dir, site.mp)
    cal, people = member_research.discover.load()
    person, _, lines, boxes = cards()
    people.append(person)
    store.append(site.dir / "history.db", boxes)
    site.offers.insert(0 if first else len(site.offers), lines[0])
    site.mp.setattr(member, "source_success", lambda *_: C - 10)
    feed(site, -100)
    doc = member.build(site.path, "nhl", now=NOW)
    evidence = {x[0][wire.OFFER.index("offer_id")]: x[2] for x in block(doc)["other"]}
    assert evidence[lines[0]["offer_id"]][3]["stat"] == "goals_allowed"
    assert evidence["8000"][3]["stat"] == "goals"
    assert set(doc[nhl_full.PASS][1]) == {"8000"}
    site.worker(doc)
    feed(site, 76)
    site.underdog(163)
    assert site.board(181)["8000"]
    assert site.board(299)["8000"]
    assert not site.board(300)["8000"]


def test_restart_on_dec_30_keeps_just_the_official_games(site):
    original = worker(site)
    assert nhl_full.PASS in original
    feed(site, 76)
    assert site.board(179)["8000"]
    assert full.FIELD not in block(site.read(180))
    site.underdog(163)
    for t in [181, 251, 286, 299.999]:
        current_quotes._CACHE.clear()
        member._READ.clear()
        got = site.board(t)
        assert got["8000"] and periods(got) == 4
        snap, key, x = card()
        row, rec = x["row"], x["rec"]
        assert row["link"] == {"player_id": "nhl:nhl:4", "event_id": "nhl:nhl:900"}
        assert rec["player"]["id"] == row["offer"]["player_id"] and rec["event"]["id"] == row["offer"]["event_id"]
        assert rec["history_until"] == C + 300
        assert rec["history"]["l10"]["n"] == 1 and rec["history"]["l10"]["over"] == 1
        assert row["offer"]["observed_at"] == row["quote"]["observed_at"] == at(76)
        assert row["quote"]["expires_at"] == at(376)
        assert rec["research_only"] and rec["view_only"] and not rec["slip_ok"] and rec["scout"]["units"] == 0
        assert all(rec["scout"][k] is None for k in ("side", "grade", "projection", "p_side"))
        assert "point_estimate" not in rec and "point" not in row["research_log"] and "forecast" not in row
        assert web.line_doc(server, "nhl", *key, snap=snap)[1]["history"]["series"]
        assert next(r for r in json.loads(snap["body"])["records"] if r["offer"]["offer_id"] == key[1]) == rec
    before = web.price_state(snap, *key)
    site.now = C + 300
    assert not web.line_doc(server, "nhl", *key, snap=snap)[1]["history"]["series"]
    assert web.price_state(snap, *key) != before
    after = web._retire_periods(server)
    assert not after["index"][key]["rec"]["history"]["l10"]
    assert not site.board(300)["8000"]
    assert not site.board(301)["8000"]


@pytest.mark.parametrize("change", [
    dict(revision="b" * 64), dict(line=1.0), dict(start=at(3000)), dict(team_name="Someone else"),
    dict(player_id="nhl:prizepicks:222"), dict(event_id="nhl:prizepicks:222"), dict(role="F"), "rung", "gone", "no_witness",
])
def test_changes_and_relisting_require_another_pass_even_if_reader_missed_them(site, change):
    worker(site)
    options = dict(change=change) if isinstance(change, dict) else {
        "rung": dict(other=2.5), "gone": dict(gone=True), "no_witness": dict(witnessed=False),
    }[change]
    feed(site, 76, **options)
    got = site.board(200)
    assert not got.get("8000") and periods(got) == 4
    feed(site, 215)
    current_quotes._CACHE.clear()
    member._READ.clear()
    assert not site.board(251)["8000"]


@pytest.mark.parametrize("which", ["source", "roster", "event"])
def test_worker_source_age_is_never_renewed(site, which):
    worker(site, **{which: -21380})
    feed(site, 76)
    assert site.board(219.999)["8000"]
    assert card()[2]["rec"]["history_until"] == C + 220
    assert not site.board(220)["8000"]
    assert not site.board(251)["8000"]


@pytest.mark.parametrize("when", ["worker", "reader", "web"])
def test_switch_on_either_side_and_old_worker_keep_the_price(site, when):
    site.mp.setenv(full.SWITCH, "0" if when == "worker" else "1")
    original = worker(site)
    assert (nhl_full.PASS in original) == (when != "worker")
    site.mp.setenv(full.SWITCH, "1")
    feed(site, 76)
    site.mp.setenv(full.SWITCH, "0" if when == "reader" else "1")
    answer = site.read(251)
    assert (full.FIELD in block(answer)) == (when == "web")
    site.mp.setenv(full.SWITCH, "0" if when == "web" else "1")
    got = site.shown(answer, 251)
    assert not got["8000"] and periods(got) == 4
    assert all(row[2] is None for row in block(answer)["other"])


@pytest.mark.parametrize("which", ["stamp", "clock", "count", "identity", "scope", "projection", "receipt", "rung"])
def test_detached_proof_cannot_move_or_change(site, which):
    worker(site)
    feed(site, 76)
    doc = deepcopy(site.read(251))
    receipt, _, by_id = block(doc)[full.FIELD]
    entry = by_id["8000"]
    if which == "stamp":
        entry[1] = "wrong"
    elif which == "clock":
        entry[0][4] = at(-2)
    elif which == "count":
        entry[2]["games"][0][3] += 1
    elif which == "identity":
        entry[2]["player_id"] = "nhl:nhl:5"
    elif which == "scope":
        entry[2]["scope"] = "first_period"
    elif which == "projection":
        entry[2]["point"] = {"projection": 9}
    elif which == "receipt":
        receipt[2] = at(1)
    elif which == "rung":
        terms, prices, _ = block(doc)["other"][-1]
        prices[1][1][1] = 3.5
        prices[0] = wire.seal(wire.unpack("nhl", at(76), terms), prices[1])
    got = site.shown(doc, 251)
    assert not got["8000"] and periods(got) == 4


def test_the_original_price_itself_can_expire_first(site):
    worker(site, seen=-50)
    site.underdog(163)
    assert site.board(249.999)["8000"]
    snap, key, x = card()
    assert x["rec"]["history_until"] == C + 250
    before = web.price_state(snap, *key)
    site.now = C + 250
    assert web.line_doc(server, "nhl", *key, snap=snap)[0] == 404
    assert web.price_state(snap, *key) != before
    assert "8000" not in (site.board(250) or {})


def test_a_price_alone_cannot_keep_an_expired_board_alive(site):
    worker(site)
    feed(site, 76)
    assert site.board(251)["8000"]
    assert not site.read(256.001)  # no other book refreshed the board in those 180 s


def test_missing_latest_worker_evidence_never_uses_the_cached_result(site):
    old = worker(site)
    feed(site, 76)
    assert site.board(251)["8000"]
    del old[nhl_full.PASS]
    site.worker(old)
    assert not site.board(252)["8000"]


def test_start_wins_even_if_the_quote_and_evidence_still_have_time(site):
    worker(site, start=220)
    feed(site, 76)
    assert site.board(219.999)["8000"]
    snap, key, x = card()
    assert x["rec"]["history_until"] == C + 220
    site.now = C + 220
    assert web.line_doc(server, "nhl", *key, snap=snap)[0] == 404
    assert "8000" not in (site.board(220) or {})


@pytest.mark.parametrize("scope", ["first_period", "full_game"])
def test_earlier_event_lock_is_never_dropped(site, scope):
    old = worker(site)
    lock_at(block(old), scope, 240)
    site.worker(old)
    feed(site, 76)
    assert not site.board(239)["8000"]
    snap, key, x = card()
    assert x["row"]["source_lock"] == at(240)
    site.now = C + 240
    assert web.line_doc(server, "nhl", *key, snap=snap)[0] == 404
    assert "8000" not in (site.board(240) or {})
    assert "8000" not in (site.board(251) or {})


@pytest.mark.parametrize("change", ["move", "withdraw", "unchanged", "gap", "ambiguous"])
def test_even_a_reader_that_never_saw_the_intermediate_capture_needs_continuity(site, change):
    worker(site, seen=-224 if change == "gap" else -100)
    if change in {"move", "withdraw", "unchanged"}:
        feed(site, 40, change={"line": 1.0} if change == "move" else None, gone=change == "withdraw")
    if change == "ambiguous":
        site.offers.append(dict(site.offers[-1], line=1.0, offer_id="8001"))
    feed(site, 76)
    assert not site.board(251)["8000"]


def test_normal_response_hides_receipts_and_does_not_change_before_restart(site):
    worker(site)
    status, body = member.board(site.path, "nhl", {**ENV, member.switch_name("nhl"): "1"}, now=NOW)
    assert status == 200 and nhl_full.PASS not in json.loads(body)
    feed(site, 76)
    for t in (179, 180):
        site.mp.setenv(full.SWITCH, "1")
        current_quotes._CACHE.clear()
        enabled = deepcopy(site.read(t))
        site.mp.setenv(full.SWITCH, "0")
        current_quotes._CACHE.clear()
        assert site.read(t) == enabled


def test_wire_doc_and_web_caps_leave_prices_and_periods_first(site):
    old = worker(site)
    raw = feed(site, 76)["research_prices"]
    live = deepcopy(site.read(251))
    # Older web ignores both detached fields. Prices and their own clocks remain usable.
    old_web = [wire.extra("nhl", at(76), item, C+251) for item in wire.groups("nhl", block(live)["other"])]
    assert len(old_web) == 5 and all(old_web) and not any("research_log" in row for row, _ in old_web)
    legacy = deepcopy(live)
    del block(legacy)[full.FIELD]
    plain = site.shown(legacy, 251)
    assert not plain["8000"] and periods(plain) == 4
    before = deepcopy(card()[2]["rec"])
    rows = [x["rec"] for x in web._SNAP["nhl"]["index"].values() if x["row"].get("price_ladder_only")]
    assert site.shown(live, 251)["8000"]
    after = deepcopy(card()[2]["rec"])
    assert after.pop("history_until") == C + 300
    assert after.pop("history")["l10"] and not before.pop("history")["l10"]
    assert before == after
    site.mp.setattr(workspace_ladders, "MAX_BOARD", sum(member._size(r) + 1 for r in rows))
    assert site.shown(live, 251) == plain
    nhl_full.renew(legacy, old, raw, C+251, member._size(legacy)+512)
    assert full.FIELD not in block(legacy)
    site.mp.setattr(wire, "MAX_WIRE", member._size(legacy["research_prices"])+1)
    nhl_full.renew(legacy, old, raw, C+251, member.MAX_BYTES)
    assert full.FIELD not in block(legacy)


def test_twenty_games_never_restore_a_point_or_an_alternate_grade(site):
    real = member_research.attach

    def twenty(directory, sport, rows, *args, **kw):
        result = real(directory, sport, rows, *args, **kw)
        if kw.get("nhl_prices"):
            log = next(r["research_log"] for r in rows if r["offer"]["offer_id"] == "8000")
            log["games"] = [[f"nhl:nhl:{300-i}", at(-86400*(i+1)), 4, int(i < 18)] for i in range(20)]
            log["point"] = {"n": 20, "projection": .9, "model": "history-p1"}
        return result

    site.mp.setattr(member_research, "attach", twenty)
    site.mp.setenv(wire.PROOF_SWITCH, "0")
    worker(site)
    feed(site, 76)
    got = site.board(251)
    assert got["8000"] and not periods(got)
    rec = card()[2]["rec"]
    assert rec["history"]["l20"] == dict(n=20, over=18, under=2, push=0)
    assert "point_estimate" not in rec
    rendered = grade_every._special_view(rec, None, C+251)
    assert not rendered["slip_ok"] and rendered["scout"]["units"] == 0.
    assert all(rendered["scout"].get(k) is None for k in ("side", "grade", "projection", "p_side", "model_grade"))


def test_web_rechecks_evidence_even_if_the_seal_matches(site):
    worker(site)
    feed(site, 76)
    packet = block(site.read(251))[full.FIELD]
    compact, prices, _ = block(site.read(251))["other"][-1]
    row, options = wire.extra("nhl", at(76), [compact, prices, None], C+251)
    assert full.read(row, options, packet, C+251)
    for bad in ("role", "opponent", "start", "future", "expired", "result", "same_game", "repeated", "fraction", "wrong_id"):
        broken = deepcopy(packet)
        evidence, _, log = entry = broken[2]["8000"]
        if bad == "role":
            evidence[0] = "C"
        elif bad == "opponent":
            evidence[2] = evidence[1]
        elif bad == "start":
            evidence[3] = at(999)
        elif bad == "future":
            evidence[4] = at(1)
        elif bad == "expired":
            evidence[5] = at(-21349)
        elif bad == "result":
            log["games"][0][1] = at(-50)
        elif bad == "same_game":
            log["games"][0][0] = log["event_id"]
        elif bad == "repeated":
            log["games"].append(log["games"][0])
        elif bad == "fraction":
            log["games"][0][-1] = 1.5
        elif bad == "wrong_id":
            log["player_id"] = "nhl:prizepicks:123"
        entry[1] = full.seal(broken[0], compact, prices[1], evidence, log)
        assert full.read(row, options, broken, C+251) is None, bad


def test_only_the_eight_skater_markets_and_verified_power_play_splits(site):
    worker(site)
    feed(site, 76)
    log = block(site.read(251))[full.FIELD][2]["8000"][2]
    for stat, label in full.LABELS.items():
        o = dict(site.offers[-1], stat=stat, label=label)
        games = dict(log, stat=stat)
        if stat == "power_play_points":
            assert not full.eligible(o, games, C)
            games["verified_splits"] = True
        assert full.eligible(o, games, C)
        assert not full.eligible(dict(o, scope="first_period"), games, C)
        assert not full.eligible(dict(o, role="G"), games, C)
        assert not full.eligible(dict(o, label="Other"), games, C)
    assert len(full.LABELS) == 8 and not {"goals_allowed", "minutes", "pp_skater_fantasy"} & full.LABELS.keys()

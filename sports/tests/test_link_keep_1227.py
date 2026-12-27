"""A pass that ends early must not take the player, the game and the past games off a line an earlier pass proved."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import shutil
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import current_quotes, link_keep as keep, member, member_research, research, splits, store
from sports.tests.test_new_sports_member_1211 import on
from sports.tests.test_pp_nhl_period_research_1226 import NOW, item, offer, setup

FOUR, THREE = "nhl:nhl:4", "nhl:nhl:3"
UUID = "nhl:underdog:00000000-0000-4000-8000-00000000000%d"


def pp(who, offer_id, stat="goals", scope="full_game", **kw):
    name = {4: "Fixture Player", 3: "Second Player"}[who]
    return offer(stat, scope=scope, player=name, player_id=f"nhl:prizepicks:42{who}", offer_id=str(offer_id), **kw)


def ud(who, offer_id, stat="goals", **kw):
    o = pp(who, offer_id, stat)
    o.update(platform=wire.UD, event_id="nhl:underdog:77", player_id=UUID % who, variant="standard",
             sides={"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}})
    return dict(o, **kw)


NHL_SWITCH, CFB_SWITCH = "SPORTS_NHL_LINK_KEEP_1227", "SPORTS_CFB_LINK_KEEP_1227"


def forget():
    for sport, memory in keep._MEMORY.items():
        memory.__init__(sport)


class Service:
    """The collector's two files, the pass that writes the snapshot, and the reader the board asks."""
    sport = "nhl"

    def __init__(self, root, monkeypatch):
        self.root, self.folder, self.monkeypatch = root, root / self.sport, monkeypatch
        self.events, self.players = deepcopy(member_research.discover.load())
        monkeypatch.setattr(member_research.discover, "load", lambda *a: (self.events, self.players))
        self.players.append(dict(self.players[0], id=THREE, name="Second Player"))
        self.pp = [pp(4, 1), pp(4, 2, "assists"), pp(3, 3), pp(3, 4, "assists"),
                   pp(4, 5, scope="first_period"), pp(3, 6, scope="first_period")]
        self.ud = [ud(4, "u1"), ud(4, "u2", "assists"), ud(3, "u3"), ud(3, "u4", "assists")]
        self.env = on("nhl")

    def quotes(self, t):
        at = wire.iso(NOW.timestamp() + t)
        other = [item(dict(o, observed_at=at)) for o in self.pp]
        block = dict(sport=self.sport, platform=wire.PP, seen=at, main={}, other=other)
        for name, app, offers in (("offers.json", wire.PP, []), ("underdog-offers.json", wire.UD, self.ud)):
            offers = [dict(o, observed_at=at) for o in offers]
            member.write(self.folder / name, dict(sport=self.sport, inventory_v=1, platform=app, built_at=at, offers=offers,
                                                  received=len(offers) + 9, inventory_rows=len(offers),
                                                  **({"research_prices": block} if app == wire.PP else {})))

    def work(self, t, reach=99, quotes=True):
        """One pass. `reach`: lines of each book its time is enough for."""
        if quotes:
            self.quotes(t - 1)
        now, tick, seen = NOW + timedelta(seconds=t), [0.0], {}
        resolve = member_research.identity.resolve

        def counted(o, *a, **kw):
            app = o["platform"]
            seen[app] = seen.get(app, 0) + 1
            if seen[app] >= reach:
                tick[0] += 900
            return resolve(o, *a, **kw)
        with self.monkeypatch.context() as m:
            m.setattr(member_research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
            m.setattr(member_research.identity, "resolve", counted)
            if not reach:
                m.setattr(member_research, "_attach", lambda *a: 0)
            m.setattr(member, "source_success", lambda *a: now.timestamp() - 12)
            doc = member.build(self.root, self.sport, now=now, env=self.env)
        member.write(self.folder / member.SNAPSHOT_NAME, doc)
        return doc

    def board(self, t):
        now = NOW + timedelta(seconds=t)
        doc = current_quotes.current(self.root, self.sport, self.env, now)
        found = {r["offer"]["offer_id"]: r for r in doc["rows"]}
        block = doc["research_prices"][wire.PP]
        for x in block["other"]:
            row = wire.extra(self.sport, block["seen"], x, now.timestamp())
            assert row, "a kept proof may never cost the line itself"
            found[row[0]["offer"]["offer_id"]] = row[0]
        assert len(found) == len(self.pp) + len(self.ud)
        return found

    def games(self, t):
        return {k: r["research_log"]["games"] for k, r in self.board(t).items() if "research_log" in r}


ALL = {"1", "2", "3", "4", "5", "6", "u1", "u2", "u3", "u4"}


@pytest.fixture(scope="module")
def games(tmp_path_factory):
    """The two history files, written once."""
    folder = tmp_path_factory.mktemp("history") / "nhl"
    with pytest.MonkeyPatch.context() as m:
        setup(folder, m)
        return folder, member_research.discover.load()


@pytest.fixture
def service(games, tmp_path, monkeypatch):
    shutil.copytree(games[0], tmp_path / "nhl")
    monkeypatch.setattr(member_research.discover, "load", lambda *a: games[1])
    monkeypatch.setattr(member.os, "fsync", lambda fd: None)
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES", NHL_SWITCH, CFB_SWITCH):
        monkeypatch.setenv(name, "1")
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()
    forget()
    yield Service(tmp_path, monkeypatch)
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()
    forget()


def test_line_the_pass_did_not_reach_keeps_player_game_and_games(service):
    service.work(0)
    first = service.board(1)
    assert set(service.games(1)) == ALL
    doc = service.work(130, reach=1)
    assert sum(bool(x[2] and x[2][3]) for x in doc["research_prices"][wire.PP]["other"]) < 6
    now = service.board(131)
    assert {k for k, r in now.items() if "research_log" in r} == ALL
    for k, row in now.items():
        old = first[k]
        for name in ("player_id", "event_id", "games", "stat", "scope", "point"):
            assert row["research_log"].get(name) == old["research_log"].get(name)
        assert row.get("link") == old.get("link")
        assert "forecast" not in row and "policy" not in row
        assert {n: v for n, v in row["offer"].items() if n != "observed_at"} == {
            n: v for n, v in old["offer"].items() if n != "observed_at"}


def test_the_board_reads_the_kept_line_as_the_proven_one(service):
    import workspace_newsports as web
    service.work(0)
    first = service.board(1)
    service.work(130, reach=1)
    for k, row in service.board(131).items():
        assert not web._bare_problem(row, "nhl", NOW.timestamp() + 131, alternative=k not in {"u1", "u2", "u3", "u4"})
        read = (lambda r: web._ladder_record(r, "nhl", 2)) if row.get("price_ladder_only") else (lambda r: web._bare_record(r, "nhl"))
        new, old = read(row), read(first[k])
        assert new["history"]["l10"]["n"] == 1
        if row.get("price_ladder_only"):
            assert new["player"]["id"] in (FOUR, THREE) and new["event"]["id"] == "nhl:nhl:900"
        for part in ("player", "event", "history", "market", "scout"):
            if part == "history":
                new[part].pop("listed_ids", None), old[part].pop("listed_ids", None)
            assert new[part] == old[part]
        assert not new["slip_ok"]


def test_several_short_passes_in_a_row_then_the_end(service):
    service.work(0)
    service.board(1)
    for t in range(130, 881, 125):
        service.work(t, reach=0)
        assert set(service.games(t + 1)) == ALL
    service.work(keep.LIFE + 5, reach=0)
    assert not service.games(keep.LIFE + 6)


def test_line_that_was_never_proven_stays_without(service):
    service.work(0, reach=1)
    some = set(service.games(1))
    assert some and some != ALL
    service.work(130, reach=0)
    assert set(service.games(131)) == some


def test_a_pass_that_says_no_match_ends_it_for_good(service):
    service.work(0)
    service.board(1)
    del service.players[1]                      # the roster no longer names him
    service.work(130)
    left = {"1", "2", "5", "u1", "u2"}
    assert set(service.games(131)) == left
    service.work(260, reach=0)
    assert set(service.games(261)) == left


def test_refusal_of_one_line_takes_his_other_unreached_lines_with_it(service):
    service.work(0)
    service.board(1)
    service.players[1]["team_id"] = 2           # traded: his first line is refused, then the clock ends
    doc = service.work(130, reach=1)
    assert not any(r.get("research_log") for r in doc["rows"])
    # No line of that game was proven in this pass either: the other skater waits for his own proof too.
    assert not service.games(131)


def test_a_refusal_in_a_document_nobody_asked_for_still_counts(service):
    service.work(0)
    service.board(1)
    del service.players[1]
    service.work(130)
    service.work(250, reach=0)
    assert not {"3", "4", "6", "u3", "u4"} & set(service.games(251))


@pytest.mark.parametrize("field,value", [("line", 2.5), ("revision", "b" * 64), ("offer_id", "77"),
                                         ("start", wire.iso(wire.ts(offer()["start"]) + 60)),
                                         ("event_id", "nhl:prizepicks:902"), ("player_id", "nhl:prizepicks:777"),
                                         ("role", "F"), ("player", "Fixture Plaier")])
def test_another_offer_never_takes_over_the_games(service, field, value):
    service.work(0)
    service.board(1)
    if field == "offer_id":
        service.pp[0], service.ud[0] = dict(service.pp[0], offer_id="77"), dict(service.ud[0], offer_id="u77")
        service.work(130, reach=0)
        assert set(service.games(131)) == ALL - {"1", "u1"}
        return
    # The whole market moves, as a real change does. One changed name in a group is refused by the collector.
    service.pp[0] = dict(service.pp[0], **{field: value})
    service.ud[0] = dict(service.ud[0], **{field: value.replace("prizepicks", "underdog") if field.endswith("_id") else value})
    service.work(130, reach=0)
    assert set(service.games(131)) == ALL - {"1", "u1"}


def test_player_id_now_bound_to_somebody_else(service):
    service.work(0)
    service.board(1)
    service.players[0]["id"], service.players[1]["id"] = THREE, FOUR            # the same card id, another skater
    doc = service.work(130, reach=2)
    assert {r["research_log"]["player_id"] for r in doc["rows"] if "research_log" in r} == {FOUR}
    board = service.board(131)
    for k in ("3", "4", "u3", "u4"):
        assert (board[k].get("research_log") or {}).get("player_id") != THREE


def test_a_new_start_lock_or_a_started_game(service):
    service.work(0)
    service.board(1)
    lock = wire.iso(NOW.timestamp() + 600)
    service.events[0]["start"] = lock
    service.work(130, reach=1)
    kept = service.board(131)
    assert all("research_log" not in kept[k] for k in ("1", "2", "3", "4", "5", "6"))


def test_restart_and_a_gap_in_the_answers_remember_nothing(service):
    service.work(0)
    service.board(1)
    (service.folder / keep.NAME).unlink()
    service.work(130, reach=0)
    assert not service.games(131)
    service.work(260)
    service.board(261)
    forget()
    current_quotes._CACHE.clear()
    service.work(390, reach=0)
    assert not service.games(391)


def test_unreadable_page_is_not_an_answer(service, monkeypatch):
    service.work(0)
    old = service.games(1)

    @contextmanager
    def busy(**kw):
        def read(*a, **k):
            raise OSError("busy")
        yield read
    with monkeypatch.context() as m:
        m.setattr(store, "history_batch", busy)
        doc = service.work(130)
    assert not any(r.get("research_log") for r in doc["rows"]) and doc["counts"]["history_read_errors"]
    assert service.games(131) == old


def test_a_pass_that_broke_down_is_not_an_answer(service, monkeypatch):
    service.work(0)
    old = service.games(1)
    with monkeypatch.context() as m:
        m.setattr(member_research, "settle", SimpleNamespace(positions=lambda *a: 1 / 0))
        m.setattr(member_research.research, "nhl_price_reader", lambda: (lambda *a: 1 / 0))
        doc = service.work(130)
    assert doc["counts"]["research_unavailable"] and doc["counts"]["nhl_pp_unavailable"]
    assert service.games(131) == old


def test_first_period_proof_is_checked_again_and_still_ends(service):
    service.work(0)
    service.board(1)
    service.work(130, reach=0)
    row = service.board(131)["5"]
    checked = row["quote"]["evaluated_at"]
    assert nhl_period.checked(row["offer"], row["research_log"], checked)
    assert row["period_until"] == wire.ts(checked) + wire.ANALYSIS_LIFE
    assert wire.ts(checked) <= NOW.timestamp() + 131
    # The source's own times stay the ones that were read, and they still end the proof.
    assert row["research_log"]["nhl_1p"][1] == keep._MEMORY["nhl"].lines[wire.rid(row["offer"])].log["nhl_1p"][1]
    line = keep._MEMORY["nhl"].lines[wire.rid(row["offer"])]
    line.log["nhl_1p"][1][4] = wire.iso(NOW.timestamp() - 21600)
    service.quotes(200)
    assert "5" not in service.games(201)


@pytest.mark.parametrize("t", [178, 250])       # just before and well after the last document is too old to be read
def test_newer_prices_after_the_old_limit_do_not_empty_the_board(service, t):
    service.work(0)
    service.board(1)
    service.quotes(t)
    assert set(service.games(t + 1)) == ALL
    doc = current_quotes.current(service.root, "nhl", service.env, NOW + timedelta(seconds=t + 1))
    if t == 178:
        assert doc["counts"]["nhl_pp_sent_logs"] == 6


def test_full_leaves_first_period_as_before(service, monkeypatch):
    monkeypatch.setenv(NHL_SWITCH, "full")
    service.env = dict(service.env, **{NHL_SWITCH: "full"})
    service.work(0)
    service.board(1)
    service.work(130, reach=0)
    assert set(service.games(131)) == ALL - {"5", "6"}


def test_switch_off_is_the_board_of_before(service, monkeypatch):
    monkeypatch.setenv(NHL_SWITCH, "0")
    service.env = dict(service.env, **{NHL_SWITCH: "0"})
    service.work(0)
    assert set(service.games(1)) == ALL
    assert not (service.folder / keep.NAME).exists()
    service.work(130, reach=0)
    assert not service.games(131)
    assert not keep._MEMORY["nhl"].lines


def test_the_snapshot_and_the_last_answer_are_never_written_into(service):
    service.work(0)
    service.board(1)
    service.work(130, reach=1)
    prior = member._load_snapshot(service.root, "nhl")
    before = json.dumps(prior, sort_keys=True)
    service.board(131)
    service.quotes(140)
    service.board(141)
    assert json.dumps(member._load_snapshot(service.root, "nhl"), sort_keys=True) == before
    assert "nhl_links_kept" not in prior["counts"]


def test_full_document_gives_way_before_a_line_does(service, monkeypatch):
    service.work(0)
    service.board(1)
    service.work(130, reach=0)
    size = (service.folder / member.SNAPSHOT_NAME).stat().st_size
    monkeypatch.setattr(member, "MAX_BYTES", size + 300)
    assert not service.games(131)


def test_no_more_reads_or_requests(service, monkeypatch):
    service.work(0)
    service.board(1)
    service.work(130, reach=0)
    monkeypatch.setattr(store, "history", lambda *a, **k: pytest.fail("a board read may not open a history store"))
    assert set(service.games(131)) == ALL


# ---------------------------------------------------------------- the shapes that were lost on Dec 27 (names and ids made up)

def raw(doc):
    """What the pass itself proved: {offer id: log or None} of the alternate groups, in the order of the document."""
    return {x[0][wire.OFFER.index("offer_id")]: x[2] and x[2][3] for x in doc["research_prices"][wire.PP]["other"]}


def test_hockey_slate_cut_inside_its_second_game(service):
    """Goblin and demon groups of two games, first periods, a book with both sides. The clock ends in game two."""
    late = wire.iso(wire.ts(offer()["start"]) + 7200)
    service.events.append(dict(service.events[0], id="nhl:nhl:901", start=late,
                               teams=[dict(id=3, aliases=["CCC"]), dict(id=9, aliases=["DDD"])]))
    service.players[1].update(team_id=3)
    second = dict(team="CCC", opponent="DDD", teams=["CCC", "DDD"], team_name="Charlie", opponent_name="Delta",
                  match="CCC @ DDD", start=late)
    markets = ("goals", "assists", "points", "shots_on_goal")
    service.pp = [pp(4, 100 + i, k, variant=v, line=n) for i, (k, v, n) in enumerate(zip(markets, ("demon", "goblin") * 2, (2.5, .5) * 2))]
    service.pp += [pp(3, 200 + i, k, event_id="nhl:prizepicks:902", variant="demon", line=2.5, **second) for i, k in enumerate(markets)]
    service.pp += [pp(4, 300 + i, k, "first_period") for i, k in enumerate(markets)]
    service.pp += [pp(3, 400 + i, k, "first_period", event_id="nhl:prizepicks:902", **second) for i, k in enumerate(markets)]
    service.ud = [ud(4, "u%d" % i, k) for i, k in enumerate(markets[:3])]
    service.ud += [ud(3, "w%d" % i, k, **dict(second, event_id="nhl:underdog:78")) for i, k in enumerate(markets[:3])]
    everything = {o["offer_id"] for o in service.pp + service.ud}
    service.work(0)
    first = service.board(1)
    assert {k for k, r in first.items() if r.get("research_log")} == everything
    proven = {k for k, log in raw(service.work(130, reach=5)).items() if log}
    assert {k for k in proven if k < "300"} == {"100", "101", "102", "103", "200"}      # all of game one, one line of game two
    now = service.board(131)
    for k, row in now.items():
        log, old = row["research_log"], first[k]["research_log"]
        assert (log["player_id"], log["event_id"], log["games"]) == (old["player_id"], old["event_id"], old["games"])
        assert (log["player_id"], log["event_id"]) == ((THREE, "nhl:nhl:901") if k[0] in "24w" else (FOUR, "nhl:nhl:900"))


class College(Service):
    sport = "cfb"

    def __init__(self, root, monkeypatch):
        self.root, self.folder, self.monkeypatch = root, root / "cfb", monkeypatch
        (self.folder / "splits").mkdir(parents=True)
        for path in (self.folder / "history.db", self.folder / "splits" / "history.db"):
            path.touch()
        start, at = offer()["start"], wire.iso(NOW.timestamp() - 3600)
        self.late = wire.iso(wire.ts(start) + 86400)
        self.events = [dict(sport="cfb", id="cfb:espn:900", source="espn", observed_at=at, start=start, status="scheduled",
                            teams=[dict(id="1", aliases=["AAA"]), dict(id="2", aliases=["BBB"])]),
                       dict(sport="cfb", id="cfb:espn:901", source="espn", observed_at=at, start=self.late, status="scheduled",
                            teams=[dict(id="3", aliases=["CCC"]), dict(id="4", aliases=["DDD"])])]
        self.players = [dict(sport="cfb", id="cfb:espn:31", name="Made Up", team_id="1", observed_at=at, role="WR"),
                        dict(sport="cfb", id="cfb:espn:32", name="Not Real", team_id="3", observed_at=at, role="RB")]
        monkeypatch.setattr(member_research.discover, "load", lambda *a: (self.events, self.players))
        boxes, detail = {}, {}
        for n, p in enumerate(self.players):
            boxes[p["id"]] = [dict(sport="cfb", source="espn", event_id=f"cfb:espn:{150 - i}", player_id=p["id"], scope="full_game",
                                   start=wire.iso(NOW.timestamp() - 86400 * (7 * i + 3)), known_at=at, observed_at=at, team="AAA",
                                   opponent="ZZZ", stats={k: (i + n) % 3 for k in research.MARKETS["cfb"]},
                                   context={"opponent_id": "22", "completed": True}) for i in range(6)]
            detail[p["id"]] = [splits._detail(b, {splits.ANYTIME: b["stats"]["rec_td"], "first_half:rec_yds": 40 + i}, at)
                               for i, b in enumerate(boxes[p["id"]])]
            for d in detail[p["id"]]:
                d["context"]["pp_td_proof"] = "espn.scorer.1"

        @contextmanager
        def batch(**kw):
            yield lambda path, sport, pid, n, as_of: (detail if "splits" in str(path) else boxes).get(pid, [])
        monkeypatch.setattr(store, "history_batch", batch)
        lines = (("pp_anytime_td", "Anytime TDs", "full_game", "demon", 2.5), ("rec_td", "Receiving TDs", "full_game", "demon", .5),
                 ("rec", "Receptions", "full_game", "goblin", 2.5), ("rec_yds", "1H Receiving Yards", "first_half", "goblin", 19.5))
        self.pp, self.ud = [], []
        for n, p in enumerate(self.players):
            a, b = ("AAA", "BBB") if n == 0 else ("CCC", "DDD")
            for i, (stat, label, scope, kind, line) in enumerate(lines):
                self.pp.append(dict(sport="cfb", platform=wire.PP, stat=stat, scope=scope, label=label, variant=kind, line=line,
                                    offer_id=str(100 * (n + 1) + i), event_id=f"cfb:prizepicks:{8 + n}",
                                    player_id=f"cfb:prizepicks:{41 + n}", start=start if n == 0 else self.late, player=p["name"],
                                    team=a, opponent=b, teams=[a, b], team_name=a, opponent_name=b, match=a + " @ " + b,
                                    role=p["role"], sides={"over": {"multiplier": None}}, revision="abcdef"[i] * 64))
        self.env = on("cfb")


@pytest.fixture
def college(tmp_path, monkeypatch):
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES", NHL_SWITCH, CFB_SWITCH):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(member.os, "fsync", lambda fd: None)
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()
    forget()
    yield College(tmp_path, monkeypatch)
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()
    forget()


GAME1, GAME2 = {"100", "101", "102", "103"}, {"200", "201", "202", "203"}


def test_college_slate_cut_inside_its_second_game(college):
    import workspace_newsports as web
    college.work(0)
    first = college.board(1)
    assert {k for k, r in first.items() if r.get("research_log")} == GAME1 | GAME2
    doc = college.work(130, reach=5)
    assert {k for k, log in raw(doc).items() if log} == GAME1 | {"200"}
    for k, row in college.board(131).items():
        log, old = row["research_log"], first[k]
        assert (log["player_id"], log["event_id"]) == (("cfb:espn:31", "cfb:espn:900") if k in GAME1 else ("cfb:espn:32", "cfb:espn:901"))
        new, was = web._ladder_record(row, "cfb", 2), web._ladder_record(old, "cfb", 2)
        assert new["history"]["l10"]["n"] == 6
        for part in ("player", "event", "history", "market", "scout"):
            assert new[part] == was[part]
        assert not new["slip_ok"] and new["scout"]["grade"] is None and not new["scout"]["units"]


def test_college_refusal_change_and_end(college):
    college.work(0)
    college.board(1)
    college.pp[4] = dict(college.pp[4], revision="9" * 64)      # another offer now
    college.pp[5] = dict(college.pp[5], player_id="cfb:prizepicks:99")
    college.work(130, reach=0)
    assert set(college.games(131)) == GAME1 | {"202", "203"}
    del college.players[1]
    college.work(260)
    assert set(college.games(261)) == GAME1
    college.work(390, reach=0)
    assert set(college.games(391)) == GAME1
    college.work(260 + keep.LIFE, reach=0)
    assert not college.games(261 + keep.LIFE)


def test_college_has_its_own_switch(college):
    college.env = dict(college.env, **{CFB_SWITCH: "0"})
    college.work(0)
    college.board(1)
    college.work(130, reach=0)
    assert not college.games(131) and not (college.folder / keep.NAME).exists()


def test_hockey_does_not_listen_to_the_college_switch(service):
    service.env = dict(service.env, **{CFB_SWITCH: "0"})
    service.work(0)
    service.board(1)
    service.work(130, reach=0)
    assert set(service.games(131)) == ALL


def test_other_sports_are_not_touched():
    assert set(keep.SWITCH) == {"nhl", "cfb"}

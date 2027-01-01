"""cut-1231 (league_cut, SCOUT_LEAGUE_CUT_1231): hockey answered "board_starting" on about 3 of 35 one-minute samples on December 31, 2026.
The real publication, grading, waiting and answer path over made-up documents of the sports service. A reader gets the finished board
without what changed since it was made, and never a line, a letter, a chance or a stake that the complete board of that moment does not have."""
import hashlib
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import board_handoff as bh
import grade_every as ge
import league_cut
import league_ready as lr
import membudget
import prizepicks
import self_audit
import server
import supplemental_quotes as sq
import workspace_api as api
import workspace_newsports as wn
import workspace_ready as wr
import workspace_sports as ws

APPS = ("prizepicks", "underdog")
STATS = {"nhl": ("shots_on_goal", "points", "assists", "goals")}
STARTING, NO_BOARD = (503, {"error": "board_starting"}), (503, {"error": "board_unavailable"})


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def stats(sport):
    return STATS.get(sport, ("points", "rebounds", "assists", "pra"))


class Evening:
    """The sports service, the readers, and a clock that can jump."""

    def __init__(self, monkeypatch, sport):
        self.sport, self.jump, self.grade, self.seconds, self.lines = sport, 0.0, None, 0.0, {}
        self.doc, self.etag, self.shared, self.asked, self.down, self.builds = None, 0, "", 0, False, 0
        real, board_body = time.time, ge.board_body
        monkeypatch.setattr(time, "time", lambda: real() + self.jump)

        def call(srv, path, query=None, etag=None, **kw):
            self.asked += 1
            if self.down:
                raise ConnectionError("the sports service starts again")
            if etag and etag == str(self.etag):
                return ws._NOT_MODIFIED, etag
            return json.loads(json.dumps(self.doc)), str(self.etag)

        def graded(*a, **k):
            out = board_body(*a, **k)
            self.builds += bool(k.get("wait"))
            if k.get("wait") and self.grade:
                self.grade()
            if k.get("wait") and self.seconds:
                time.sleep(self.seconds)
            return out
        monkeypatch.setattr(ws, "call", call)
        monkeypatch.setattr(ge, "board_body", graded)
        monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: q["sport"])
        monkeypatch.setattr(api, "_v3_request", lambda h: True)

    def row(self, app, p, stat, line=1.5, rev="r1", games=True, name=None, start=None, ends=None, seen=None, over=None, stake=False):
        """One line of the service's document. over: a sealed forecast with that chance of Over (stake: with a letter and a stake)."""
        sport, now = self.sport, time.time()
        seen = now - 5 if seen is None else seen
        o = dict(sport=sport, platform=app, offer_id=f"{app[0]}{p}{stat}", event_id=f"{sport}:{app}:e{p % 8}", player_id=f"{sport}:{app}:p{p}",
                 player=name or f"Player N{p} Last{p}", team="AAA", opponent="BBB", match="AAA @ BBB", stat=stat, label=stat, scope="full_game",
                 line=line, variant="standard", start=iso(start or self.start), revision=rev, observed_at=iso(seen),
                 sides={s: {"multiplier": m if app == "underdog" else 1.} for s, m in (("over", .84), ("under", 1.09))})
        r = dict(row_id="n-" + hashlib.sha256(f"{sport}|{app}|{o['offer_id']}".encode()).hexdigest()[:24], offer=o)
        link = dict(event_id=f"{sport}:off:E{p % 8}", player_id=f"{sport}:off:P{p}")
        if over is None:
            r.update(no_forecast="no_forecast", quote=dict(evaluated_at=iso(seen), expires_at=iso(ends or seen + 300)))
            if games:
                r.update(link=link, research_log=dict(link, stat=stat, scope="full_game", games=[
                    [f"{sport}:off:g{i}", iso(now - 86400 * (i + 2)), "Opp", (p + i) % 5] for i in range(12)]))
            return r
        side, chance = ("over", over) if over > .5 else ("under", 1 - over)
        fid = "nsf-" + hashlib.md5(f"{p}{stat}{over}".encode()).hexdigest()
        r.update(identity=dict(link, source="espn", proof_sha256="a" * 64, checked_at=iso(seen)),
                 forecast=dict(id=fid, version="ns-base-3", artifact_sha256="b" * 64, p_over=over, p_under=1 - over, p_push=0.,
                               projection=line + (.6 if over > .5 else -.6), forecast_at=iso(self.start - 25000), sample=12),
                 join=dict(offer_revision=rev, forecast_receipt_id=fid, model_version="ns-base-3", artifact_sha256="b" * 64,
                           expires_at=iso(ends or seen + 300), evaluated_at=iso(seen), forecast_confirmed_at=iso(seen),
                           source_checked_at=iso(seen), quote_observed_at=iso(seen), quote_fresh=True),
                 policy=dict(letters=stake, letter=("A" if chance > .68 else "B") if stake else None, slip_ok=stake,
                             stake_units=(1. if chance > .68 else .5) if stake else 0, chosen_side=side if stake else None,
                             chosen_p=chance if stake else None, chances=dict(over=over, under=1 - over)),
                 history=dict(windows={}, games=[], avg=None))
        return r

    @property
    def start(self):
        return self.day + 6 * 3600

    def fill(self, players=12):
        self.day = time.time()
        self.lines = {(a, p, s): {} for a in APPS for p in range(players) for s in stats(self.sport)}
        return self

    def publish(self, read=True, feeds=None):
        """Another document; read: some card or picker has just read it (in the live site several times a minute)."""
        now = time.time()
        rows = [self.row(a, p, s, **v) for (a, p, s), v in self.lines.items()]
        self.doc = dict(schema=wn.SCHEMA, sport=self.sport, built_at=iso(now - 1), rows=rows,
                        feeds={a: dict(state="ok", at=iso(now - 5)) for a in APPS} | (feeds or {}))
        self.etag += 1
        if read:
            self.fetch()

    def fetch(self):
        with server._RG:
            server._RESULTS.pop(bh.primary_key(self.sport), None)
        assert wn.snapshot(server, self.sport)

    def read(self):
        h = SimpleNamespace(headers={}, _br_body=lambda: False, send=lambda status, body=None, *a, **k: (status, body))
        status, body = api.get_board(h, server, {"sport": self.sport}, None, None, "board")
        return (status, body) if isinstance(body, dict) else (status, json.loads(body))

    def complete(self):
        """The complete board of this very publication, made anew."""
        self.grade, self.seconds = None, 0.0
        for run in list(lr._RUNS.values()):
            assert run.wait(30)
        lr._READY.pop(self.sport, None)
        ge._OUT.clear()
        wait, bh.FIRST_WAIT_S = bh.FIRST_WAIT_S, 20.
        try:
            status, doc = self.read()
        finally:
            bh.FIRST_WAIT_S = wait
        assert status == 200 and "partial" not in doc
        return doc

    def id(self, app, p, stat):
        return app, self.row(app, p, stat)["row_id"]


def key(r):
    return r["offer"]["platform"], r["offer"]["offer_id"]


def said(r):
    s = r["scout"]
    return s.get("side"), s.get("grade"), s.get("p_side"), s.get("p_over"), s.get("units")


def speaks(r):
    return any(x is not None and x != 0 for x in said(r))


def true_to(part, whole):
    """Every line of the short board is on the complete one of the same moment, and what is said about it is the same or nothing."""
    now = {key(r): r for r in whole["records"]}
    spoken = 0
    for r in part["records"]:
        n = now[key(r)]
        assert {k: r["offer"][k] for k in ("line", "revision", "over", "under")} == {k: n["offer"][k] for k in ("line", "revision", "over", "under")}
        assert r["event"]["start_utc"] == n["event"]["start_utc"]
        if speaks(r):
            spoken += 1
            assert said(r) == said(n), (r["player"]["name"], r["market"]["stat"], key(r))
        else:
            assert not r["scout"].get("units") and not r["slip_ok"]
    return spoken


@pytest.fixture
def evening(monkeypatch, request):
    sport = getattr(request, "param", "nhl")
    for name in ("SCOUT_LEAGUE_CUT_1231", "SCOUT_LEAGUES_READY", "SCOUT_BOARD_GRACE", "SCOUT_LEAGUES_READY_WARM", "SCOUT_BOARD_HANDOFF",
                 "SCOUT_NS_RESEARCH_SYNC_1228", "SCOUT_NS_CLOCK_1228", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv(wn.switch_name(sport), "1")
    monkeypatch.setattr(prizepicks, "_direct", lambda *a, **k: (_ for _ in ()).throw(ConnectionError()))
    monkeypatch.setattr(api, "pools_due", lambda *a, **k: None)
    monkeypatch.setattr(lr, "_first_page", lambda *a: None)
    monkeypatch.setattr(self_audit, "enabled", lambda: True)
    monkeypatch.setattr(self_audit, "_STATE", {"loaded": True, "gen": 1, "holds": {}})
    monkeypatch.setattr(self_audit, "_CACHE", {})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(ge, "_OUT", {})
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setattr(lr, "_LOCKS", {s: threading.Lock() for s in lr.SPORTS})
    monkeypatch.setattr(bh, "_RETRIES", {})
    monkeypatch.setattr(bh, "_WAITING_FOR", {})
    monkeypatch.setattr(bh, "_KEPT", {})
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .5)
    monkeypatch.setattr(league_cut, "MORE_S", 0., raising=False)
    monkeypatch.setattr(bh, "_NOTED", {})
    monkeypatch.setattr(server, "_RESULTS", {})
    lr.reset()
    wn.reset()
    e = Evening(monkeypatch, sport).fill()
    yield e
    for run in list(lr._RUNS.values()):
        assert run.wait(30)
    lr.reset()
    wn.reset()


def opened(e):
    """A member has read the complete board."""
    e.publish()
    doc = e.complete()
    assert sum(map(speaks, doc["records"])) > 10
    return doc


def slow(e):
    """The next complete board takes longer than a reader waits."""
    e.seconds = 1.5


# --------------------------------------------------------------------------------------------------------------- the three live refusals

@pytest.mark.parametrize("age", [96, 111])
def test_first_refusal_of_1856_while_the_next_board_is_made(evening, age):
    """The kept board was 96 s old. The one of 19:34 was 131 s old: past 110 s nothing is sent, as before."""
    e = evening
    opened(e)
    e.jump += age
    e.lines.pop(("prizepicks", 1, "points"))
    e.lines["underdog", 2, "goals"] = dict(rev="r2", line=2.5)
    e.publish()
    slow(e)
    status, doc = e.read()
    if age > wr.BOARD_S:
        assert (status, doc) == STARTING
        return
    assert status == 200 and doc["partial"] == 1 and not bh._RETRIES
    gone = {e.id("prizepicks", 1, "points"), e.id("underdog", 2, "goals")}
    assert gone.isdisjoint(map(key, doc["records"])) and len(doc["records"]) == 2 * 12 * 4 - 2
    assert true_to(doc, e.complete()) > 10


def test_second_refusals_a_finished_repair_is_overtaken_by_another_document(evening, monkeypatch):
    e = evening
    opened(e)
    e.lines["prizepicks", 0, "points"] = dict(rev="r2", line=2.5)
    e.publish()
    n = [2]

    def another():
        n[0] += 1
        e.jump += 3
        e.lines["prizepicks", 0, "points"] = dict(rev=f"r{n[0]}", line=n[0] + .5)
        e.publish()
    e.grade = another
    status, doc = e.read()
    e.grade = None
    assert status == 200 and doc["partial"] == 1 and n[0] >= 3
    assert e.id("prizepicks", 0, "points") not in set(map(key, doc["records"])) and len(doc["records"]) == 95
    # The overtaken repair is never sent itself, not even when its own document is the current one again.
    made = lr._READY["nhl"]
    assert made["nhl_retired"]
    import league_cut
    slot = wn._SNAP["nhl"]
    monkeypatch.setitem(wn._SNAP, "nhl", dict(slot, pub=made["pub"], hold_rev=made["hold_rev"]))
    assert league_cut.serve(server, "nhl", (made,)) is None
    monkeypatch.setitem(wn._SNAP, "nhl", slot)
    assert true_to(doc, e.complete()) > 10


@pytest.mark.parametrize("evening", ["cbb", "valorant"], indirect=True)
def test_a_line_withdrawn_while_the_board_of_another_league_is_graded(evening):
    """Before: 200 with the withdrawn line on it, because nobody looked again after the grading."""
    e = evening
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()

    def during():
        e.grade = None
        e.lines.pop(("prizepicks", 2, "points"))
        e.publish()
    e.grade, bh.FIRST_WAIT_S = during, 20.
    status, doc = e.read()
    assert status == 200 and e.id("prizepicks", 2, "points") not in set(map(key, doc["records"])) and doc["partial"] == 1
    assert true_to(doc, e.complete()) > 10


def test_refusal_of_1944_a_line_ends_while_its_board_is_graded(evening):
    e = evening
    opened(e)
    e.lines["prizepicks", 3, "points"] = dict(rev="r2", ends=time.time() + 1.2)
    e.publish()
    bh.FIRST_WAIT_S, e.seconds = 4., 1.5
    status, doc = e.read()
    assert status == 200 and doc["partial"] == 1
    assert e.id("prizepicks", 3, "points") not in set(map(key, doc["records"]))
    assert not any(speaks(r) for r in doc["records"] if (r["player"]["name"], r["market"]["stat"]) == ("Player N3 Last3", "points"))
    e.lines.pop(("prizepicks", 3, "points"))
    e.publish()
    assert true_to(doc, e.complete()) > 10


# ---------------------------------------------------------------------------------------------------------------- what may never be shown

def partial(e, change, fresh=True):
    """A finished board, then `change`: the reader gets the short board (the positive leg of every refusal below)."""
    if fresh:
        opened(e)
    change()
    e.publish()
    slow(e)
    status, doc = e.read()
    assert status == 200 and doc["partial"] == 1
    return doc


def drop_one(e):
    return lambda: e.lines.pop(("prizepicks", 1, "points"))


@pytest.mark.parametrize("what", ["hold", "switch", "source", "off", "flags"])
def test_a_hold_or_a_switch_counts_at_once(evening, monkeypatch, what):
    e, inputs = evening, [((), (("dabble", 1, (1,)),), None, None, ())]
    monkeypatch.setattr(sq, "_inputs", lambda *a: inputs[0])
    partial(e, drop_one(e))
    if what == "hold":
        self_audit._STATE.update(gen=2, holds={"nhl": {e.id("prizepicks", 5, "points"): {}}})
    elif what == "switch":
        monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "other")
    elif what == "source":
        inputs[0] = ((), (), None, None, ())
    elif what == "flags":
        monkeypatch.setattr(wn, "_price_flags", lambda sport: ("other",))
    else:
        monkeypatch.setattr(wn, "enabled", lambda *a: ())
    assert e.read()[0] == 503


def test_a_hold_that_arrives_while_the_copy_is_made(evening, monkeypatch):
    e, compress = evening, server.compress_br
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    slow(e)
    seen = []

    def during(body, ctype):
        if b'"partial":1' in bytes(body[:20]):
            seen.append(1)
            self_audit._STATE.update(gen=self_audit._STATE["gen"] + 1)
        return compress(body, ctype)
    monkeypatch.setattr(server, "compress_br", during)
    assert e.read() == STARTING and seen == [1]


def test_a_withdrawn_line_and_a_line_put_on_hold_leave_and_stay_out(evening):
    e = evening
    e.lines["underdog", 4, "points"] = dict(over=.72, stake=True)
    whole = opened(e)
    held, gone = e.id("underdog", 4, "points"), e.id("prizepicks", 1, "points")
    assert next(r for r in whole["records"] if key(r) == held)["slip_ok"]
    kept = lr._READY["nhl"]
    doc = partial(e, lambda: (e.lines.pop(("prizepicks", 1, "points")), e.lines["underdog", 4, "points"].update(stake=False)), fresh=False)
    assert {gone, held}.isdisjoint(map(key, doc["records"]))
    e.lines["prizepicks", 1, "points"] = {}                  # the app lists the very same line again
    e.publish()
    import league_cut
    again = league_cut.serve(server, "nhl", (kept,))
    assert gone not in set(map(key, json.loads(lr._text(server, again))["records"]))
    assert gone in set(map(key, e.complete()["records"]))


def test_a_line_that_moved_twice_does_not_bring_its_first_number_back(evening):
    e = evening
    opened(e)
    for line, rev in ((2.5, "r2"), (1.5, "r1")):              # away and back to the very first offer
        e.lines["prizepicks", 1, "points"] = dict(rev=rev, line=line)
        e.publish()
    slow(e)
    status, doc = e.read()
    assert status == 200 and doc["partial"] == 1
    assert e.id("prizepicks", 1, "points") not in set(map(key, doc["records"]))
    assert true_to(doc, e.complete()) > 10


@pytest.mark.parametrize("what", ["start", "ends"])
def test_a_started_game_and_an_ended_price_leave_at_their_time(evening, what):
    e = evening
    at = time.time() + 60
    for stat in stats("nhl"):
        e.lines["prizepicks", 6, stat] = {what: at}
    late = {e.id("prizepicks", 6, stat) for stat in stats("nhl")}
    assert late <= set(map(key, partial(e, drop_one(e))["records"]))
    for run in list(lr._RUNS.values()):
        assert run.wait(30)                                  # the complete board with these lines is finished now
    assert lr._READY["nhl"]["hold_rev"] == 2 and lr._READY["nhl"]["hard"] == pytest.approx(at, abs=1)
    e.jump += 61
    status, doc = e.read()
    assert status == 200 and doc["partial"] == 1 and late.isdisjoint(map(key, doc["records"]))
    assert not any(speaks(r) for r in doc["records"] if r["player"]["name"] == "Player N6 Last6")


def test_an_answer_whose_clock_no_line_explains_is_not_sent(evening):
    e = evening
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    slow(e)
    kept = lr._READY["nhl"]
    kept["ends"] = (*kept["ends"], time.time() - 1)            # a failed grade asks to be made again at that time
    assert e.read() == STARTING


def test_a_new_line_of_a_player_closes_his_other_lines(evening, monkeypatch):
    """The rule of a league that is not in NARROW. narrow-1231 (test_league_narrow_1231): only the lines of that stat."""
    e = evening
    monkeypatch.setenv("SCOUT_LEAGUE_NARROW_1231", "0")
    for s in stats("nhl"):
        del e.lines["prizepicks", 7, s]
        e.lines["underdog", 7, s] = dict(games=False)
    e.lines["underdog", 8, "points"] = dict(over=.7)
    doc = partial(e, lambda: e.lines.update({("prizepicks", 8, "blocks"): dict(over=.3)}))
    assert not any(speaks(r) for r in doc["records"] if r["player"]["name"] == "Player N8 Last8")
    assert any(speaks(r) for r in doc["records"] if r["player"]["name"] == "Player N9 Last9")
    assert true_to(doc, e.complete()) > 10


def test_both_players_of_a_pair_close_it_and_it_does_not_tie_them(evening, monkeypatch):
    e = evening
    monkeypatch.setenv("SCOUT_LEAGUE_NARROW_1231", "0")
    e.lines["prizepicks", 50, "points"] = dict(name="Player N1 Last1 + Player N2 Last2", over=.7)
    doc = partial(e, drop_one(e))
    of = {}
    for r in doc["records"]:
        of.setdefault(r["player"]["name"], []).append(speaks(r))
    assert not any(of["Player N1 Last1"]) and not any(of["Player N1 Last1 + Player N2 Last2"])
    assert any(of["Player N2 Last2"])


def test_a_feed_that_failed_is_not_shown_as_read(evening):
    e = evening
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish(feeds={"underdog": dict(state="failed", at=iso(time.time() - 5))})
    slow(e)
    status, doc = e.read()
    assert status == 200 and doc["feeds"]["underdog"]["state"] == "failed" and doc["feeds"]["prizepicks"]["state"] == "ok"
    assert doc["coverage"]["current_offers"] == len(doc["records"]) == 95


# ------------------------------------------------------------------------------------------- line by line against the complete board

@pytest.mark.parametrize("evening", ["nhl", "cbb", "wnba", "cfb"], indirect=True)
@pytest.mark.parametrize("seed", range(3))
def test_nothing_on_the_short_board_differs_from_the_complete_one(evening, seed):
    e, r, kept = evening, random.Random(seed), 0
    e.fill(40)
    chances = [None, None, .36, .42, .58, .66, .73]
    for (a, p, s), v in e.lines.items():
        v.update(games=r.random() < .7, over=r.choice(chances))
        v.update(stake=v["over"] in (.36, .66, .73) and r.random() < .5, **({"name": "Twin Name"} if p in (3, 4) else {}))
    for step in range(3):
        opened(e)
        for _ in range(r.randint(1, 3)):                     # one to three documents behind
            for k in r.sample(sorted(e.lines), 4):
                e.lines.pop(k)
            for k in r.sample(sorted(e.lines), 12):
                e.lines[k].update(rev=f"r{r.randrange(10**6)}", line=r.choice((.5, 1.5, 2.5)))
            for k in r.sample(sorted(e.lines), 12):
                e.lines[k].update(games=r.random() < .5)
            for k in r.sample(sorted(e.lines), 5):
                e.lines[k].update(over=r.choice(chances), stake=False)
            for _ in range(4):
                e.lines[r.choice(APPS), r.randrange(60), r.choice(stats(e.sport))] = dict(over=r.choice(chances))
            e.publish()
        slow(e)
        status, doc = e.read()
        assert status == 200 and doc["partial"] == 1
        kept += true_to(doc, e.complete())
    assert kept > 60


# --------------------------------------------------------------------------------------------------------------------- under load, failing

@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
def test_700_readers_beside_a_busy_thread_share_one_copy(evening, monkeypatch):
    e, copies, compress = evening.fill(60), [], server.compress_br
    monkeypatch.setattr(server, "compress_br", lambda body, ctype: (bytes(body[:12]) == b'{"partial":1' and copies.append(1), compress(body, ctype))[1])
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    busy = threading.Event()
    e.grade = lambda: busy.wait(30)                          # the complete board is not ready before the last reader has his answer

    def work():
        while not busy.is_set():
            sum(i * i for i in range(20000))
    threading.Thread(target=work, daemon=True).start()

    def one(_):
        t = time.monotonic()
        entry = lr.answer(server, e.sport, api._ready_board)
        return id(entry), time.monotonic() - t
    try:
        with ThreadPoolExecutor(700) as pool:
            got = list(pool.map(one, range(700)))
    finally:
        busy.set()
    print("slowest reader", round(max(t for _, t in got), 2))
    assert len({x for x, _ in got}) == 1 and copies == [1]
    assert max(t for _, t in got) < 6                        # with the live 9 s of waiting: under the 15 s a page waits


def test_a_build_that_keeps_failing_ends_at_the_age_limit(evening, monkeypatch):
    e = evening
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()

    def broken(*a):
        raise ValueError("no grade")
    monkeypatch.setattr(api, "_assemble_ready_board", broken)
    for _ in range(3):
        status, doc = e.read()
        assert status == 200 and doc["partial"] == 1 and len(doc["records"]) == 95
        e.jump += 3
    e.jump += 102
    e.publish()
    assert e.read()[0] == 503


def test_memory_the_copy_is_counted_and_one_is_kept(evening, monkeypatch):
    from contextlib import nullcontext
    e = evening
    opened(e)
    kept = lr._READY["nhl"]
    alone = lr._weight(kept)
    for p in range(16):
        e.lines.pop(("prizepicks", p % 12, stats("nhl")[p // 12]))
        e.publish()
        if p == 3:
            slow(e)
            assert e.read()[1]["partial"] == 1
            assert lr._weight(kept) == alone + len(kept["cut"]["br"] or kept["cut"]["raw"])
    log = wn._SNAP["nhl"]["log"]
    assert len(log) == 12 and all(len(x[2][0]) == 1 for x in log)       # offers and names of what changed, no lines
    for run in list(lr._RUNS.values()):
        run.wait(30)
    opened(e)
    e.lines.pop(("underdog", 1, "points"))
    e.publish()
    slow(e)
    monkeypatch.setattr(membudget, "optional_turn", lambda mb=350: nullcontext(False))
    assert e.read() == STARTING and "cut" not in lr._READY["nhl"]


def test_more_publications_than_the_notes_hold_are_refused(evening):
    e, done = evening, threading.Event()
    opened(e)
    e.grade = lambda: done.wait(30)
    for p in range(13):
        e.lines.pop(("prizepicks", p % 12, stats("nhl")[p // 12]))
        e.publish()
        if p == 11:
            assert e.read()[1]["partial"] == 1
    try:
        assert e.read() == STARTING
    finally:
        done.set()


def test_price_rows_follow_their_player_and_their_own_clock(evening):
    """The rows of the other books stand behind the lines. They leave with a change of their player, and all of them when the first ends."""
    import league_cut
    e = evening
    e.lines["prizepicks", 9, "points"] = dict(name="Tim St\u00fctzle", over=.7)
    whole = opened(e)
    kept, now = lr._READY["nhl"], time.time()
    of = {n: next(r for r in whole["records"] if r["player"]["name"] == n) for n in ("Player N1 Last1", "Player N2 Last2", "Tim St\u00fctzle")}
    price = [dict(r, offer=dict(r["offer"], platform="novig", offer_id=f"q{i}")) for i, r in enumerate(of.values())]
    body = lr._text(server, kept)[:-1] + b',"novig_rows":' + json.dumps(price, separators=(",", ":")).encode() + b"}"
    changed = frozenset({key(of["Player N1 Last1"])}), frozenset({league_cut._who(of["Player N1 Last1"])}), frozenset()
    out, until, removed, closed, rows = league_cut._cut("nhl", body, dict(kept, tail_until=now + 60), changed, {}, now)
    doc = json.loads(out)
    assert doc["novig_rows"] == price[1:] and rows == 1 and removed == 1 and closed == 7 and until <= now + 60
    assert b"St\\u00fctzle" in out and speaks(next(r for r in doc["records"] if key(r) == key(of["Tim St\u00fctzle"])))
    out, *_ = league_cut._cut("nhl", body, dict(kept, tail_until=now + 3), changed, {}, now)
    assert "novig_rows" not in json.loads(out) and len(json.loads(out)["records"]) == 95


def test_switched_off_everything_is_as_before(evening, monkeypatch):
    e = evening
    partial(e, drop_one(e))
    for run in list(lr._RUNS.values()):
        run.wait(30)
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    e.lines["underdog", 3, "goals"] = dict(rev="r2", line=2.5)
    opened(e)
    e.lines.pop(("prizepicks", 2, "points"))
    e.publish()
    assert not {"pub", "log"} & set(wn._SNAP["nhl"]) and "pub" not in lr._READY["nhl"]
    slow(e)
    assert e.read() == STARTING and bh._RETRIES == {"nhl": {"switch or hold changed": 1}}


def test_the_short_board_has_its_own_etag_and_travels_compressed(evening):
    e = evening
    opened(e)
    whole = lr._READY["nhl"]
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    slow(e)
    got = lr.answer(server, "nhl", api._ready_board)
    assert got["etag"] != whole["etag"] and json.loads(lr._text(server, got))["partial"] == 1

    def sent(tag=None):
        out = {}
        h = SimpleNamespace(headers={"Accept-Encoding": "gzip, br", **({"If-None-Match": tag} if tag else {})}, _br_body=lambda: True,
                            send=lambda code, body, ctype, head: out.update(code=code, body=body, head=head))
        lr.send(h, server, got)
        return out
    first = sent()
    assert first["code"] == 200 and first["head"]["Content-Encoding"] in ("br", "gzip")
    assert sent(first["head"]["ETag"])["code"] == 304 and sent(whole["etag"])["code"] == 200


# ------------------------------------------------------------------------------------------------ the second review (December 31, evening)

@pytest.fixture
def live_waits(evening, monkeypatch):
    """The waits of the live site."""
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 9.)
    monkeypatch.setattr(league_cut, "MORE_S", 4., raising=False)
    return evening


def aged(e, seconds):
    """The kept board is exactly this old now."""
    e.jump += seconds - (time.time() - lr._READY[e.sport]["snap_at"])


def timed(e):
    t = time.monotonic()
    status, doc = e.read()
    return status, doc, time.monotonic() - t


@pytest.mark.parametrize("age", [96, 103, 105, 109])
def test_a_reader_gets_the_short_board_before_the_kept_one_is_too_old(live_waits, age):
    """18:56:34: the board was 96 to 105 s old when the reader came, and past its 110 s when the 9 s of waiting were over."""
    e = live_waits
    opened(e)
    aged(e, age)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    aged(e, age)
    snap_at, e.seconds = lr._READY["nhl"]["snap_at"], 12
    status, doc, took = timed(e)
    assert status == 200 and doc["partial"] == 1 and took < 10 and time.time() - snap_at < wr.BOARD_S + 1
    assert e.id("prizepicks", 1, "points") not in set(map(key, doc["records"]))


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
def test_where_nothing_can_be_cut_a_reader_waits_for_the_next_board_as_long_as_the_page_does(live_waits):
    """A kept board of 120 s and a build of 11 s: the page gives up at 15 s, so 9 s is no reason to refuse."""
    e = live_waits
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    aged(e, 120)
    e.publish()
    e.seconds = 11
    status, doc, took = timed(e)
    assert status == 200 and "partial" not in doc and took < 14
    e.seconds = 30
    aged(e, 120)
    e.lines.pop(("prizepicks", 2, "points"))
    e.publish()
    status, doc, took = timed(e)
    e.seconds = 0
    assert (status, doc) == STARTING and 12 < took < 14.5


def test_a_slow_copy_is_ready_for_everybody_who_waits(live_waits, monkeypatch):
    """Two busy processors: one copy took 4 to 6 s, and those who waited 4 s for it were refused."""
    e, compress = live_waits, server.compress_br
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    e.seconds = 20
    monkeypatch.setattr(server, "compress_br", lambda body, ctype: (bytes(body[:12]) == b'{"partial":1' and time.sleep(5.5), compress(body, ctype))[1])
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: timed(e), range(8)))
    e.seconds = 0
    assert all(status == 200 and doc["partial"] == 1 and took < 13.5 for status, doc, took in got)


@pytest.mark.parametrize("evening", ["cbb", "valorant"], indirect=True)
@pytest.mark.parametrize("age", [85, 120, 150])
def test_the_sports_service_starts_again(evening, age):
    """bugfix-1216: the last good document is read until it is 180 s old. hockey keeps its own, shorter limit."""
    e = evening
    opened(e)
    e.down, bh.FIRST_WAIT_S, builds = True, 9., e.builds
    aged(e, age)
    e.seconds = .5
    lr._READY[e.sport]["until"] = 0                   # no grace for the kept answer: this reader has to wait for a new one
    with ThreadPoolExecutor(30) as pool:
        got = list(pool.map(lambda _: e.read(), range(30)))
    assert all(status == 200 and "partial" not in doc and len(doc["records"]) == 96 for status, doc in got)
    assert e.builds == builds + 1
    aged(e, 182)
    assert e.read()[0] == 503


@pytest.mark.parametrize("evening", ["cbb"], indirect=True)
@pytest.mark.parametrize("what", ["hold", "switch", "source"])
def test_an_old_board_with_a_new_hold_is_not_delivered(evening, monkeypatch, what):
    e, inputs = evening, [((), (("dabble", 1, (1,)),), None, None, ())]
    monkeypatch.setattr(sq, "_inputs", lambda *a: inputs[0])
    opened(e)
    e.down, bh.FIRST_WAIT_S = True, 9.
    aged(e, 130)

    def during():
        if what == "hold":
            self_audit._STATE.update(gen=self_audit._STATE["gen"] + 1)
        elif what == "switch":
            monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "other")
        else:
            inputs[0] = ((), (), None, None, ())
    e.grade = during
    assert e.read()[0] == 503


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
def test_a_fresh_board_of_which_only_a_price_row_ended_is_sent_without_it(evening, monkeypatch):
    e = evening
    opened(e)

    def attach(sport, snap, body, ahead=0.):
        rec = json.loads(body)["records"][0]
        rec.update(comparison_only=True, slip_ok=False, offer=dict(rec["offer"], platform="fanduel", offer_id="q1", expires_at=iso(time.time() + 30)))
        return body[:-1] + b',"comparison_rows":' + json.dumps([rec], separators=(",", ":")).encode() + b"}"
    monkeypatch.setattr(api, "_with_comparison", attach)
    monkeypatch.setattr(ge, "tail_body", lambda sport, body, attached, **k: attached)
    monkeypatch.setattr(lr, "_first_page", lambda *a: time.sleep(2.3))                  # a busy machine after the board was made
    bh.FIRST_WAIT_S = 9.
    e.lines["underdog", 13, "points"] = {}                                              # only the new board has this line
    e.publish()
    status, doc = e.read()
    assert status == 200 and "comparison_rows" not in doc and e.id("underdog", 13, "points") in set(map(key, doc["records"]))


OFFICIAL = {"nhl": "nhl", "cbb": "espn"}


class Priced(Evening):
    """Eight games with their own clubs and official ids: rows of other books find their player."""
    clubs = {}

    def row(self, app, p, stat, **kw):
        r = json.loads(json.dumps(super().row(app, p, stat, **kw)).replace(":off:", f":{OFFICIAL[self.sport]}:"))
        o = r["offer"]
        o["team"], o["opponent"] = self.clubs.get((app, p), f"AT{p % 8}"), f"BT{p % 8}"
        o["match"] = o["team"] + " @ " + o["opponent"]
        return r


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
@pytest.mark.parametrize("what", ["start", "club", "new line"])
def test_the_price_rows_of_a_game_leave_when_its_lines_disagree(evening, monkeypatch, what):
    """The comparison step takes no price for a game with two starts or two clubs, also not for a player nothing happened to."""
    e, stat = evening, stats(evening.sport)[1]
    e.__class__, e.clubs = Priced, {}
    e.fill(16)
    for s in stats(e.sport):
        del e.lines["prizepicks", 9, s]                       # game 1: player 9 only on Underdog
    now = time.time()
    quotes = [dict(sport=e.sport, book="novig", kind="ask", source_id=f"novig{p}", seen=now, start=e.start, expires=now + 250, line=1.5,
                   period="full_game", stat=stat, over=.62, under=.42, player=f"Player N{p} Last{p}", teams=[f"AT{p % 8}", f"BT{p % 8}"],
                   team=f"AT{p % 8}") for p in range(16)]
    monkeypatch.setattr(sq.attach, "__defaults__", (lambda: time.time(), 0.0))
    monkeypatch.setattr(sq, "_other", lambda sport, t: [dict(q) for q in quotes])

    def priced(doc):
        return {r["player"]["name"] for f in league_cut.TAIL for r in doc.get(f, ())}
    assert {"Player N9 Last9", "Player N2 Last2"} <= priced(opened(e))
    if what == "start":
        for (a, p, s), v in e.lines.items():
            if a == "prizepicks" and p % 8 == 1:
                v["start"] = e.start + 3600
    elif what == "club":
        e.clubs = {("prizepicks", 1): "CCC"}
    else:
        e.lines["underdog", 17, stat] = dict(start=e.start + 3600)
    e.publish()
    slow(e)
    status, doc = e.read()
    whole = e.complete()
    assert status == 200 and doc["partial"] == 1
    # college basketball finds its players a second way (prop_lines_all.People), so the complete board may keep the price of player 9
    assert ("Player N9 Last9" in priced(whole)) <= (e.sport == "cbb")
    assert "Player N2 Last2" in priced(doc) <= priced(whole)
    assert {key(r) for r in doc["records"] if r["player"]["name"] == "Player N9 Last9"} == {e.id("underdog", 9, s) for s in stats(e.sport)}


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
@pytest.mark.parametrize("what", ["same", "withdrawn", "short board", "hold", "off", "same off"])
def test_a_retired_board_is_not_handed_to_the_next_process(evening, monkeypatch, tmp_path, what):
    e = evening
    for p in range(12, 24):                                  # large enough to travel compressed
        e.lines["underdog", p, "points"] = {}
    opened(e)
    gone = e.id("prizepicks", 1, "points")
    if what in ("off", "same off"):
        monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    if what == "hold":
        self_audit._STATE.update(gen=2, holds={e.sport: {gone: {}}})
    elif what not in ("same", "same off"):
        e.lines.pop(("prizepicks", 1, "points"))
        e.publish()
    if what == "short board":
        slow(e)
        assert e.read()[1]["partial"] == 1
    saved = bh.save(server, tmp_path)
    # Disabling short copies still carries an unchanged answer. NHL also
    # checks the original publication independently on the legacy path.
    whole = what in ("same", "same off") or (what == "off" and e.sport != "nhl")
    assert [r["sport"] for r in saved] == ([e.sport] if whole or what == "short board" else [])
    bh.load(tmp_path)
    got = bh.first(e.sport)
    if whole:
        assert gone in set(map(key, json.loads(got["body"])["records"]))
    elif what == "short board":
        doc = json.loads(got["body"])
        assert doc["partial"] == 1 and gone not in set(map(key, doc["records"]))
    else:
        assert got is None

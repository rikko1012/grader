"""cut-1231 on the live version: never a refusal where the site answered before, never an error to a member, never a line that left.
The made-up evening (documents, clock, readers) is the one of test_league_cut_1231."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff as bh
import grade_every as ge
import league_cut
import league_ready as lr
import self_audit
import server
import workspace_api as api
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_cut_1231 import STARTING, aged, drop_one, key, live_waits, opened, partial, said, slow, speaks, stats, timed, true_to  # noqa: F401
from tests.test_league_cut_1231 import evening as evening     # noqa: F401 - the fixture

OTHERS = ["cfb", "cbb", "wnba", "mlb", "valorant", "cod"]


@pytest.fixture(autouse=True)
def fresh():
    league_cut.reset()
    yield
    league_cut.reset()


def boom(*a, **k):
    raise ValueError("nobody thought of it")


def finish():
    for run in list(lr._RUNS.values()):
        assert run.wait(40)


# ------------------------------------------------------------------------------------------------------------------ the two load faults

@pytest.mark.parametrize("evening", OTHERS, indirect=True)
@pytest.mark.parametrize("age", [111, 145, 178])
def test_sports_service_down_every_other_league_answers_up_to_180_s(evening, age):
    e = evening
    opened(e)
    e.down, bh.FIRST_WAIT_S, builds, e.seconds = True, 9., e.builds, .3
    aged(e, age)
    with ThreadPoolExecutor(40) as pool:
        got = list(pool.map(lambda _: e.read(), range(40)))
    assert {status for status, _ in got} == {200} and all("partial" not in doc and len(doc["records"]) == len(e.lines) for _, doc in got)
    assert e.builds == builds + 1                                   # one build for all of them
    aged(e, 181)
    assert e.read()[0] == 503


@pytest.mark.parametrize("age", [100, 104, 106])
def test_a_late_hockey_reader_gets_the_short_board(live_waits, age):  # noqa: F811
    """One reader starts the next board, another comes seconds later: both before the kept board is 110 s old."""
    e = live_waits
    opened(e)
    e.lines.pop(("prizepicks", 1, "points"))
    aged(e, age)
    e.publish()
    aged(e, age)
    e.seconds = 14
    with ThreadPoolExecutor(3) as pool:
        got = list(pool.map(lambda s: (time.sleep(s), timed(e))[1], (0, .7, 1.4)))
    e.seconds = 0
    for status, doc, took in got:
        assert status == 200 and doc["partial"] == 1 and took < 13.5
        assert e.id("prizepicks", 1, "points") not in set(map(key, doc["records"]))


# ------------------------------------------------------------------------------------------------------------------------------ the truth

@pytest.mark.parametrize("evening", ["nhl", *OTHERS], indirect=True)
@pytest.mark.parametrize("what", ["left", "moved", "other price", "started", "stake held"])
def test_what_happened_to_a_line_leaves_it_without_a_word(evening, what):
    e = evening
    k = ("underdog", 1, "points" if "points" in stats(e.sport) else stats(e.sport)[0])
    e.lines[k] = dict(over=.72, stake=True)
    whole = opened(e)
    was = next(r for r in whole["records"] if key(r) == e.id(*k))
    assert speaks(was)

    def change():
        if what == "left":
            e.lines.pop(k)
        elif what == "moved":
            e.lines[k].update(line=2.5, rev="r2")
        elif what == "other price":
            e.lines[k].update(rev="r2")
        elif what == "started":
            e.lines[k].update(start=time.time() + 1, rev="r2")
        else:
            e.lines[k].update(stake=False)
    doc = partial(e, change, fresh=False)
    assert e.id(*k) not in set(map(key, doc["records"]))
    if what == "started":
        e.lines.pop(k)
        time.sleep(1.1)
        e.publish()
    assert true_to(doc, e.complete()) > 5


def leaves(x, name=""):
    """Every single value in a record with the name it stands under."""
    if isinstance(x, (dict, list)):
        for k, v in x.items() if isinstance(x, dict) else ((name, v) for v in x):
            yield from leaves(v, str(k))
    else:
        yield name, x


@pytest.mark.parametrize("evening", ["nhl", *OTHERS], indirect=True)
def test_a_hold_of_the_self_audit_ends_the_short_board_too(evening):
    """Grading runs after the self-audit's hold by design: a held line may carry its own form reading (a Lean without stake), and nothing
    of what the model said about it: no letter, no chance of either side, no stake, in no field of the record."""
    e = evening
    s0 = stats(e.sport)[0]
    e.lines["underdog", 1, s0] = dict(over=.72, stake=True)
    held = e.id("underdog", 1, s0)
    before, = [r["scout"] for r in opened(e)["records"] if key(r) == held]
    assert before["units"] > 0                                      # it was a pick
    model = {.72, .28} | {before[k] for k in ("p_side", "p_over", "p_under") if before.get(k)}
    partial(e, lambda: e.lines.pop(("prizepicks", 3, s0)), fresh=False)
    self_audit._STATE.update(gen=2, holds={e.sport: {held: {}}})
    status, doc = e.read()
    whole = e.complete()                                            # with that hold: whatever goes out says the same or nothing
    assert status == 503 or true_to(doc, whole) >= 0
    row, = [r for r in whole["records"] if key(r) == held]
    s = row["scout"]
    assert not s.get("units") and row["slip_ok"] is False
    if speaks(row):
        assert (s["grade"], s["source_hold"], s["ap"]) == ("Lean", "chance_withheld", "form")
        assert min(abs(s["p_side"] - x) for x in model) > .01       # the two can be told apart
    for name, x in leaves(row):
        number = isinstance(x, (int, float)) and not isinstance(x, bool)
        assert not number or min(abs(x - v) for v in model) > 1e-4, (name, x)
        if "grade" in name or "letter" in name:
            assert x in (None, False, True, "Lean"), (name, x)
        if "unit" in name or "stake" in name:
            assert not number or x == 0, (name, x)


# ------------------------------------------------------------------------------------------- a line nobody can read, and any other error

BAD = [{"offer": None}, {"event": 5}, {"player": {"name": ["x"]}}, {"scout": 7}, {"market": None}]


@pytest.mark.parametrize("evening", ["nhl", "cbb", "wnba"], indirect=True)
@pytest.mark.parametrize("odd", BAD)
@pytest.mark.parametrize("where", ["a line of the board", "a new line"])
def test_one_line_that_cannot_be_read_leaves_and_the_rest_stays(evening, monkeypatch, odd, where):
    e = evening
    opened(e)
    k = e.id("prizepicks", 3, stats(e.sport)[0]) if where == "a line of the board" else ("prizepicks", "n-new")
    before, one = wn._SNAP[e.sport]["index"], e.id("prizepicks", 3, stats(e.sport)[0])
    after = dict(before)
    after[k] = {**before[one], "rec": {**before[one]["rec"], **odd}}
    out, people, games = league_cut._changes(before, after, e.sport)
    assert (k in out) == (k in before) and len(out) <= 1 and league_cut.STATS["unreadable"] <= 1 and league_cut.on(e.sport)
    kept, now = lr._READY[e.sport], time.time()
    body, *_ = league_cut._cut(e.sport, lr._text(server, kept), kept, (out, people, games), {}, now)
    left = {key(r) for r in json.loads(body)["records"]}
    assert len(left) == 96 - len(out) and k not in left


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
@pytest.mark.parametrize("odd", [x for x in BAD if "player" not in x])
def test_a_printed_line_that_cannot_be_read_is_taken_out(evening, odd):
    e = evening
    opened(e)
    kept, now = lr._READY[e.sport], time.time()
    doc = json.loads(lr._text(server, kept))
    gone = key(doc["records"][4])
    doc["records"][4].update(odd)
    gone2 = key(doc["records"][9])
    body, *_ = league_cut._cut(e.sport, json.dumps(doc, separators=(",", ":")).encode(), kept,
                               (frozenset({gone2}), frozenset(), frozenset()), {}, now)
    left = {key(r) for r in json.loads(body)["records"]}
    assert len(left) == 94 and not {gone, gone2} & left and league_cut.STATS["unreadable"] >= 1 and league_cut.on(e.sport)


def test_many_unreadable_lines_give_the_league_up(evening):
    e = evening
    opened(e)
    snap = wn._SNAP["nhl"]
    league_cut.note("nhl", dict(snap, index={k: {**x, "rec": {"offer": None}} for k, x in snap["index"].items()}), dict(snap, body=b"{}"))
    e.lines.pop(("prizepicks", 1, "points"))
    e.publish()
    assert not league_cut.on("nhl") and league_cut.on() and league_cut.state()["given_up"] == ["nhl"]
    slow(e)
    assert e.read() == STARTING                                     # what the site said before


@pytest.mark.parametrize("evening", ["nhl", "cbb", "wnba"], indirect=True)
@pytest.mark.parametrize("where", ["_against", "_changes", "_cut", "_since", "_Lines", "compress"])
def test_an_error_never_reaches_a_member_and_the_old_rules_answer(evening, monkeypatch, where):
    """The next board takes .3 s: every reader gets it whole, as before, whatever fails here."""
    e = evening
    opened(e)
    bh.FIRST_WAIT_S = 9.
    compress = server.compress_br
    if where == "compress":
        monkeypatch.setattr(server, "compress_br", lambda body, ctype: boom() if bytes(body[:12]) == b'{"partial":1' else compress(body, ctype))
    else:
        monkeypatch.setattr(league_cut, where, boom)
    gone = e.id("prizepicks", 1, stats(e.sport)[0])
    e.lines.pop(("prizepicks", 1, stats(e.sport)[0]))
    e.publish()
    e.seconds = .3
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: e.read(), range(8)))
    assert {status for status, _ in got} == {200}
    assert all(gone not in set(map(key, doc["records"])) for _, doc in got)


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
@pytest.mark.parametrize("where", ["_against", "_cut", "_since", "_Lines"])
def test_an_error_while_the_next_board_is_slow_is_the_old_answer(evening, monkeypatch, where):
    e = evening
    opened(e)
    e.lines.pop(("prizepicks", 1, stats(e.sport)[0]))
    e.publish()
    monkeypatch.setattr(league_cut, where, boom)
    e.seconds = 1.5                                                 # a reader waits .5 s here
    status, doc = e.read()
    assert not league_cut.on(e.sport)
    if e.sport == "nhl":
        assert (status, doc) == STARTING
    else:                                                           # the others waited for the build itself before cut-1231
        assert status == 200 and "partial" not in doc and len(doc["records"]) == 95


@pytest.mark.parametrize("evening", ["cbb", "wnba"], indirect=True)
def test_an_error_in_the_last_check_of_an_old_board_is_the_old_answer(evening, monkeypatch):
    e = evening
    opened(e)
    e.down, bh.FIRST_WAIT_S, e.seconds = True, 9., .3
    aged(e, 130)
    monkeypatch.setattr(wn, "_price_flags", boom)
    status, doc = e.read()
    assert status == 200 and len(doc["records"]) == 96 and not league_cut.on(e.sport)


def test_after_ten_minutes_it_is_tried_again(evening, monkeypatch):
    e = evening
    opened(e)
    league_cut.failed("nhl")
    assert not league_cut.on("nhl") and league_cut.on("cbb") and league_cut.on()
    monkeypatch.setitem(league_cut._OFF, "nhl", time.monotonic() - 1)
    opened(e)
    assert partial(e, drop_one(e), fresh=False)


# ------------------------------------------------------------------------------------------------------------------------------- a restart

def restart():
    """Another process: nothing is known, only what bh.load() brings."""
    finish()
    lr.reset()
    wn.reset()
    ge._OUT.clear()
    server._RESULTS.clear()
    bh._KEPT.clear()
    bh._NOTED.clear()


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
@pytest.mark.parametrize("what", ["a line left", "a hold"])
def test_the_first_board_after_a_start_was_overtaken(live_waits, what):  # noqa: F811
    """Hockey said board_starting as soon as its first board was made and something had changed meanwhile. Now: that board without the line,
    or, when nothing of it may go out, the next one within the same wait."""
    e = live_waits
    e.publish()
    restart()
    gone = e.id("prizepicks", 1, stats(e.sport)[0])

    def during():
        e.grade = None
        if what == "a hold":
            self_audit._STATE.update(gen=self_audit._STATE["gen"] + 1)
        else:
            e.lines.pop(("prizepicks", 1, stats(e.sport)[0]))
            e.publish()
    e.grade, e.seconds = during, .5
    status, doc, took = timed(e)
    assert status == 200 and took < 9
    if what == "a line left":
        assert gone not in set(map(key, doc["records"])) and doc["partial"] == 1 and e.sport in lr._RUNS     # the complete one is being made
        status, doc, took = timed(e)
        assert status == 200 and took < 1.5 and "partial" not in doc and gone not in set(map(key, doc["records"]))
    else:
        assert "partial" not in doc


def test_a_start_that_changes_all_the_time_ends_before_the_page_gives_up(live_waits):  # noqa: F811
    e = live_waits
    e.publish()
    restart()
    e.grade, e.seconds = lambda: self_audit._STATE.update(gen=self_audit._STATE["gen"] + 1), 4
    status, doc, took = timed(e)
    e.grade, e.seconds = None, 0
    assert (status, doc) == STARTING and took < 14.5


@pytest.mark.parametrize("evening", ["nhl", "cbb"], indirect=True)
def test_a_board_handed_over_answers_at_once_after_a_start(live_waits, tmp_path):  # noqa: F811
    e = live_waits
    for p in range(12, 24):
        e.lines["underdog", p, stats(e.sport)[0]] = {}
    opened(e)
    assert [r["sport"] for r in bh.save(server, tmp_path)] == [e.sport]
    restart()
    bh.load(tmp_path)
    e.seconds = 3
    status, doc, took = timed(e)
    e.seconds = 0
    assert status == 200 and len(doc["records"]) == len(e.lines) and took < 2


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_soccer_and_tennis_are_handed_over_as_before(evening, monkeypatch, sport):
    opened(evening)
    monkeypatch.setitem(lr._READY, sport, dict(lr._READY["nhl"], br=b"x"))
    monkeypatch.setattr(lr, "withdrawn", lambda s, e, now: True)
    assert [s for s, _ in bh._answers(server, time.time())] == [sport]


@pytest.mark.parametrize("evening", ["nhl"], indirect=True)
def test_an_error_about_one_league_does_not_keep_the_others_from_the_next_process(evening, monkeypatch, tmp_path):
    e = evening
    for p in range(12, 24):
        e.lines["underdog", p, "points"] = {}
    opened(e)
    monkeypatch.setitem(wr._READY, "nba", dict(lr._READY["nhl"], body=lr._text(server, lr._READY["nhl"]), gen=1))
    monkeypatch.setattr(lr, "withdrawn", boom)
    assert [r["sport"] for r in bh.save(server, tmp_path)] == ["nba"]
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")               # off = nothing of it is asked
    assert [r["sport"] for r in bh.save(server, tmp_path)] == ["nba", "nhl"]

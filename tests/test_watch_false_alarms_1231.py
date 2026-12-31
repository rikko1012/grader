"""Dec 31: five alarms of our own watch that were no fault, each beside a real fault of the same kind that has to go on alarming.
Every case also runs with its switch off, where the watch answers as it did before."""
from copy import deepcopy
import json

import pytest

import grade_every as g
import member_coverage as mc
import publication_watch as pw
import self_audit as sa
import site_watch as sw
import site_watch_page
from tests.test_grade_every_1223 import NOW as GRADED, hist, row
from tests.test_lag_evidence_1226 import OLD, add, db, health      # noqa: F401
from tests.test_major_inventory_watch_1226 import NOW, read as inventory, sample as slate
from tests.test_member_watch_1226 import NOW as SEEN, sample, summary
from tests.test_self_audit_1221 import board, rec
from tests.test_site_watch_1223 import alone, watch                # noqa: F401

M, H = sw.M, sw.H


# ------------------------------------------------------------------------------------------------------- 1. a letter at 0U on purpose

@pytest.fixture
def grader(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setattr(g.time, "time", lambda: GRADED)
    g.reset()
    yield
    g.reset()


def one_side(**scout):
    s = dict(p_over=.1, p_under=.9, p_push=0., projection=.1, model_version="nhl-first-1", forecast_at="2026-12-01T12:00:00Z", read_rev="proj-1",
             units=0., units_model=0., no_stake="model_zero", hold={"short": "Model estimate", "reason": "x"},
             offer_fact={"actionable": False, "kind": "model_side_not_offered", "model_side": "under", "text": "Only Over offered"})
    return row(sport="nhl", under=None, line=.5, stat="first_goal_scorer", scout=dict(s, **scout), history=hist(2, 18, .1), slip_ok=False)


def alarms(source, shown):
    pack = lambda r: json.dumps({"sport": "nhl", "records": [r], "feeds": {}}).encode()      # noqa: E731
    n = mc.measure("nhl", pack(source), pack(shown))["counts"]
    return {k for k in mc.HARD if n.get(k)}


def test_a_letter_shown_at_zero_on_purpose_is_no_alarm(grader, monkeypatch):
    source = one_side()
    shown = g.view(source)
    assert shown["scout"]["grade"] == "D" and shown["scout"]["units"] == 0 and shown["slip_ok"] is False
    assert alarms(source, shown) == set()
    monkeypatch.setenv("SCOUT_WATCH_SOLD_AGAINST", "0")
    assert alarms(source, shown) == {"unavailable_pick"}


@pytest.mark.parametrize("fault", ["slip", "no slip answer", "units", "model units", "no units", "other side", "both sides", "featured"])
def test_the_same_line_as_a_pick_still_alarms(grader, fault):
    source = one_side()
    shown = g.view(source)
    s, o = shown["scout"], shown["offer"]
    if fault == "slip": shown["slip_ok"] = True                    # noqa: E701
    if fault == "no slip answer": del shown["slip_ok"]             # noqa: E701
    if fault == "units": s["units"] = .5                           # noqa: E701
    if fault == "model units": s["units_model"] = .5               # noqa: E701
    if fault == "no units": s["units"] = None                      # noqa: E701
    if fault == "other side": s["side"] = "under"                  # noqa: E701
    if fault == "both sides": o["under"] = dict(o["over"])         # noqa: E701
    if fault == "featured": s["featured"] = True                   # noqa: E701
    assert "unavailable_pick" in alarms(source, shown)


@pytest.mark.parametrize("change", [dict(model_version="ns-base-3"), dict(chance_withheld=True), dict(no_stake=None),
                                    dict(offer_fact={"actionable": False, "kind": "side_not_offered"})])
def test_any_other_line_nobody_can_take_still_alarms_with_a_letter(grader, change):
    shown = g.view(one_side())
    assert "unavailable_pick" in alarms(one_side(**change), shown)


# --------------------------------------------------------------------------------------------------------- 2. one line with a later start

def one_missing(now=NOW, observations=None, **changes):
    d = slate(now, state="partial", **{**dict(missing=1, same=3, published=3), **changes})
    r = d["major_inventory"][0]
    r["last_gap"] = dict(at=r["at"], missing=r["missing"], observations=observations or {"quote_later": 1})
    return d


def test_one_line_with_a_later_start_time_is_not_a_missing_board(monkeypatch):
    seen = inventory(one_missing())
    assert seen.level == "good" and "1 line left out" in seen.note
    monkeypatch.setenv("SCOUT_WATCH_QUOTE_LATER", "0")
    seen = inventory(one_missing())
    assert seen.level == "wrong" and "missing 1" in seen.note


@pytest.mark.parametrize("fault", ["another reason", "two of them", "one more missing", "a changed line too", "an older proof", "no proof",
                                   "the board is old"])
def test_real_gaps_beside_it_still_alarm(fault):
    d = one_missing()
    r = d["major_inventory"][0]
    if fault == "another reason":
        d = one_missing(observations={"standard": 1})
    if fault == "two of them":
        d = one_missing(observations={"quote_later": 2}, missing=2, same=2, published=2)
    if fault == "one more missing":
        d = one_missing(observations={"quote_later": 1, "standard": 1}, missing=2, same=2, published=2)
    if fault == "a changed line too":
        r.update(same=2, changed=1)
    if fault == "an older proof":
        r["last_gap"]["at"] -= 1
    if fault == "no proof":
        del r["last_gap"]
    if fault == "the board is old":
        d["board_builds"]["nba"]["freshness"]["source"]["prizepicks"]["age_s"] = 2 * H
    assert inventory(d).level == "wrong"


def test_a_line_left_out_at_every_read_for_a_day_alarms():
    mem = {}
    assert inventory(one_missing(), mem).level == "good"
    assert inventory(one_missing(NOW + 23 * H), mem, NOW + 23 * H).level == "good"
    assert inventory(one_missing(NOW + 24 * H), mem, NOW + 24 * H).level == "wrong"
    assert inventory(slate(NOW + 25 * H), mem, NOW + 25 * H).level == "good"
    assert inventory(one_missing(NOW + 26 * H), mem, NOW + 26 * H).level == "good", "a clean read starts the day anew"


# ------------------------------------------------------------------------------------------------- 3. the card check goes on where it was

@pytest.fixture
def audit(monkeypatch, tmp_path):
    """run(cards, limit): one audit of a made-up NBA board. Every card is held, so a chance on its ladder is a leak."""
    import workspace_sports
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "1")
    monkeypatch.setattr(sa, "PAUSE_S", 0)
    monkeypatch.setattr(sa, "SPORTS", ("nba",))
    monkeypatch.setattr(sa, "service_checks", lambda ops, now: [])
    check, now, calls = sa.card_checks, [GRADED], []
    sa.reset()

    def run(n=10, limit=6, broken=(), leaky=(), restart=False):
        rows = [rec(f"r{i}", player=f"made up {i}", withheld=True) for i in range(n)]
        by_id = {r["offer"]["offer_id"]: r for r in rows}

        def card(srv, sport, book, rid, *, snap):
            calls[-1].append(int(rid[1:]))
            if int(rid[1:]) in broken:
                return 404, {}
            return 200, {"record": by_id[rid], "sports_card": {"detail": {"ladder": [{"line": 1.5, "p_over": .5 if int(rid[1:]) in leaky else None}]}}}
        monkeypatch.setattr(workspace_sports, "line_doc", card)
        monkeypatch.setattr(sa, "snapshot_of", lambda srv, sport: (board(*rows), None))
        monkeypatch.setattr(sa, "card_checks", lambda *a, **kw: check(*a, **kw, limit=limit))
        if restart:
            sa.reset()
        calls.append([])
        now[0] += 3 * H
        entry = sa.run_once(None, now=now[0])
        return entry["cards"]["nba"], sw.read_audit(json.loads(json.dumps(sw._audit())), now[0] + 60, {})
    run.calls = calls
    yield run
    sa.reset()


@pytest.mark.parametrize("restart", [False, True])
def test_two_runs_together_read_every_card(audit, monkeypatch, restart):
    cards, seen = audit()
    assert (cards["read"], cards["left"]) == (6, 4) and seen.level == "look" and seen.still, "unfinished is no fault and not green"
    cards, seen = audit(restart=restart)
    assert cards["left"] == 0 and seen.level == "good"
    assert audit.calls[0] == [0, 1, 2, 3, 4, 5] and audit.calls[1][:4] == [6, 7, 8, 9]
    for _ in range(6):
        assert audit()[1].level == "good"
    assert all(set(a) | set(b) == set(range(10)) for a, b in zip(audit.calls[1:], audit.calls[2:])), "no card waits longer than two runs"
    monkeypatch.setenv("SCOUT_AUDIT_ROUNDS", "0")
    for _ in range(5):
        cards, seen = audit()
        assert "left" not in cards and seen.level == "look" and seen.still and audit.calls[-1] == [0, 1, 2, 3, 4, 5]


def test_a_round_that_never_ends_alarms(audit):
    assert [audit(n=100)[1].level for _ in range(5)] == ["look"] * 3 + ["wrong"] * 2
    seen = audit(n=100, restart=True)[1]
    assert seen.level == "wrong" and "NBA" in seen.note and "cards not verified" in seen.note, "a restart does not start the count again"
    assert audit(n=5)[1].level == "good"


def test_new_cards_at_every_run_cannot_keep_it_quiet(audit, monkeypatch):
    one = sa._card_id
    levels = []
    for n in range(4):                                  # another board each time, always more cards than one run can read
        monkeypatch.setattr(sa, "_card_id", lambda *what: one(n, *what))
        levels.append(audit(n=10)[1].level)
    assert levels == ["look", "look", "look", "wrong"]


def test_a_card_that_cannot_be_read_is_tried_first_and_alarms_in_the_end(audit):
    out = [audit(broken={3}) for _ in range(6)]
    assert all(seen.level != "good" for _, seen in out) and out[-1][1].level == "wrong"
    assert all(3 in c for c in audit.calls[1:])
    assert audit()[1].level == "good"


def test_a_leak_stays_an_alarm_until_that_card_is_read_clean(audit):
    cards, seen = audit(leaky={4})
    assert cards["ladder_leak"] == 1 and seen.level == "wrong"
    cards, seen = audit(limit=0)                        # a run that reads nothing does not take it back
    assert cards["ladder_leak"] == 1 and seen.level == "wrong"
    cards, seen = audit(leaky={4}, restart=True)
    assert audit.calls[-1][0] == 4 and seen.level == "wrong"
    audit()
    assert audit.calls[-1][0] == 4 and audit()[1].level == "good"


def test_a_leak_on_the_cards_past_the_old_limit_is_found(audit, monkeypatch):
    audit(leaky={9})
    assert audit(leaky={9})[1].level == "wrong"
    monkeypatch.setenv("SCOUT_AUDIT_ROUNDS", "0")
    assert [audit(leaky={9})[1].level for _ in range(3)] == ["look"] * 3, "without rounds nobody ever read that card"


def test_a_failed_card_check_is_no_finished_round(audit, monkeypatch):
    audit(), audit()
    monkeypatch.setattr(sa, "card_checks", lambda *a, **kw: 1 / 0)
    levels = []
    for _ in range(4):
        sa.run_once(None, now=GRADED + 40 * H)
        levels.append(sw.read_audit(sw._audit(), GRADED + 40 * H, {}).level)
    assert levels == ["look"] * 3 + ["wrong"]


# ------------------------------------------------------------------------------------------------------------- 4. old picks nobody waits for

def lag(member=0, board_=0, held=0, own_held=0, unheld=0, **kw):
    n = member + board_
    return dict(state="warn" if n else "ok", open_after_8h=n + held, unresolved=n + held, rule_pending=held, needs_attention=n, unresolved_unheld=unheld,
                attention_member=member, attention_board=board_, held_member=own_held, **kw)


def old_picks(doc, mem=None):
    return sw.read_checks({"at": NOW, "checks": {"settlement_lag": doc}}, {} if mem is None else mem, NOW, 8 * H)["old_picks"]


def test_old_board_lines_of_nobody_let_the_alarm_close(monkeypatch):
    seen = old_picks(lag(board_=2, held=84))
    assert seen.level == "look" and not seen.still and "86 open" in seen.note and "0 of them members' own" in seen.note
    assert old_picks(lag(held=84)).level == "good"
    monkeypatch.setenv("SCOUT_WATCH_OLD_BOARD", "0")
    assert old_picks(lag(board_=2, held=84)).still


@pytest.mark.parametrize("doc,level", [(lag(member=1, held=84), "look"), (lag(member=1, board_=1, unheld=1), "wrong"), (lag(member=10), "wrong"),
                                       (lag(held=84, own_held=1), "look"), (lag(board_=10), "wrong"), (lag(board_=10, unheld=10), "wrong")])
def test_a_members_own_pick_or_a_whole_match_keeps_it_open(doc, level):
    seen = old_picks(doc)
    assert seen.level == level and seen.still


def test_a_split_that_cannot_say_whose_picks_they_are_is_read_as_before():
    for key in ("attention_member", "attention_board", "held_member"):
        doc = lag(board_=2, held=84)
        del doc[key]
        assert old_picks(doc).still
    assert old_picks(dict(lag(board_=2, held=84), attention_board=1)).still
    mem = {}
    old_picks(lag(member=1), mem)
    assert old_picks(dict(state="warn", open_after_8h=1, unresolved=1), mem).still, "a member waited, and this read cannot say more"


def test_an_open_alarm_closes_without_a_member_and_opens_with_one():
    state, t = sw.fresh_state(), [NOW]

    def looks(doc, n):
        out = []
        for _ in range(n):
            t[0] += 5 * M
            out += sw.update(state, {"old_picks": old_picks(doc)}, t[0])
        return out
    real = lag(member=2, unheld=2)
    assert looks(real, 6) == [("wrong", "old_picks")]
    assert looks(lag(member=1), 30) == [] and "old_picks" in state["open"]
    assert looks(lag(held=84, own_held=1), 30) == [] and "old_picks" in state["open"]
    assert looks(lag(board_=2, held=84), 30) == [("over", "old_picks")]
    assert looks(lag(board_=2, held=84, unheld=2), 30) == []
    assert looks(real, 6) == [("wrong", "old_picks")]


def test_the_real_split_counts_members_among_the_forfeits(db, monkeypatch):       # noqa: F811
    add(db, 3, start=OLD, stage="forfeit_in_scope", match="a")
    add(db, 2)
    doc = health(monkeypatch)
    assert doc["held_member"] == 0 and not old_picks(doc).still
    add(db, 1, start=OLD, stage="forfeit_outside_scope", match="b", test=0)
    doc = health(monkeypatch)
    assert doc["held_member"] == 1 and doc["attention_member"] == 0 and old_picks(doc).still


# ------------------------------------------------------------------------------------------------------------ 5. the small gaps get a name

def soccer(n=20, **kw):
    return [sample("soccer", rid=f"private-{i}", **kw) for i in range(n)]


def unlink(r):
    r["player"]["id"] = "soccer:prizepicks:1"
    r.update(view_only=True, history={}, scout={"units": 0, "read_rev": "history-only"}, slip_ok=False)


def looks(*boards):
    mem, out = {}, None
    for i, rows in enumerate(boards):
        doc = dict(summary(*rows, sport=rows[0]["sport"], at=SEEN + 60 * i), build=i)
        out = mc.assess(rows[0]["sport"], doc, mem, SEEN + 60 * i, 3600)
        mem = json.loads(json.dumps(mem))
    return out, mem


def test_lost_lines_are_named_by_market_app_and_reason(monkeypatch):
    good, bad = soccer(), soccer()
    for r in bad[:3]:
        unlink(r)
    seen, mem = looks(good, bad, bad)
    (event,) = mem["lost_lines"]
    assert event["rows"] == [["prizepicks", "points", "game", "linked history",
                              "no past results, no projection, player not linked, view only, past results only", 3]]
    assert event["lines"] == 3 and event["first"] == SEEN + 60 and event["last"] == SEEN + 120 and event["board_at"] == SEEN + 60
    assert "private" not in json.dumps(mem["lost_lines"])
    monkeypatch.setenv("SCOUT_COVERAGE_NAMES", "0")
    plain, mem = looks(good, bad, bad)
    assert plain == seen and "lost_lines" not in mem, "the names change nothing about the alarm"


def test_a_whole_market_and_a_partial_loss_are_named(monkeypatch):
    good, bad = [sample("nfl", rid=str(i)) for i in range(20)], [sample("nfl", rid=str(i)) for i in range(20)]
    for r in bad:
        r["market"]["stat"] = "interceptions"
        r["history"] = {}
    for r in good:
        r["market"]["stat"] = "interceptions"
    seen, mem = looks(good, bad)
    assert seen[0] == "wrong" and "History disappeared for 1 markets" in seen[1]
    assert mem["lost_lines"][0]["rows"] == [["prizepicks", "interceptions", "game", "history", "no past results", 20]]
    for r in bad[1:]:
        r["history"] = good[0]["history"]
    seen, mem = looks(good, bad)
    assert "Lost history 1" in seen[1] and mem["lost_lines"][0]["rows"][0][-1] == 1


def test_nothing_lost_leaves_no_name_and_old_names_go():
    assert "lost_lines" not in looks(soccer(), soccer())[1]
    _, mem = looks(soccer(), [*soccer(17), *[r for r in soccer()[17:] if not unlink(r)]])
    assert mem["lost_lines"]
    mc._remember(mem, SEEN + 2 * mc.LOST_S, "board", None, SEEN + 2 * mc.LOST_S, SEEN, [])
    assert "lost_lines" not in mem
    for i in range(50):
        mc._remember(mem, SEEN + i * H, "board", None, SEEN + i * H, SEEN, [["a", f"m{k}", "p", "history", "x", k + 1] for k in range(40)])
    assert len(mem["lost_lines"]) == mc.LOST_KEEP and all(len(e["rows"]) == mc.LOST_ROWS for e in mem["lost_lines"])


def cycle(prev, t, *rows):
    return {"built_at": t, "publication_watch": pw.advance(prev, iter(rows), t)}


def published(i, project=True, played=8):
    r = sample("soccer", rid=f"private-{i}")
    r["history"] = {"l10": {"n": played}} if played else {}
    r["scout"] = {"forecast_at": "x", "model_version": "m", "projection": 2.} if project else {"hold": {"short": "private words"}}
    return r


def test_a_gap_between_two_looks_is_named_too(monkeypatch):
    good, bad = [published(i) for i in range(5)], [published(i, False, 0) for i in range(2)] + [published(i) for i in range(2, 5)]
    a = cycle(None, SEEN, *good)
    b = cycle(a, SEEN + 30, *bad)
    c = cycle(b, SEEN + 50, *bad)
    d = cycle(c, SEEN + 90, *good)
    names = [["prizepicks", "points", "game", "history and forecast", "no past results, no projection, held", 2]]
    assert pw.summary(b)["lost_lines"] == [(SEEN + 30, SEEN + 30, SEEN + 30, names)]
    assert pw.summary(c)["lost_lines"] == [(SEEN + 30, SEEN + 50, SEEN + 50, names)]
    late = pw.summary(d)
    assert late["active"] == 0 and late["lost_lines"][0][3] == names, "the gap is over, its name is still there"
    st = sw.fresh_state()
    for dt in (100, 400):                               # both looks came after the gap
        sw._coverage({"coverage": {"soccer": {"state": "waiting", "publication": late}}}, st["mem"], 3600, SEEN + dt)
    (event,) = st["mem"]["member_boards"]["soccer"]["lost_lines"]
    assert event["last"] == SEEN + 50 and event["rows"] == names and event["source"] == "publication"
    assert "private" not in json.dumps(event)
    monkeypatch.setenv("SCOUT_COVERAGE_NAMES", "0")
    x = cycle(cycle(None, SEEN, *good), SEEN + 30, *bad)
    old, new = pw.summary(x), pw.summary(b)
    assert "lost_lines" not in old and old == {k: v for k, v in new.items() if k != "lost_lines"}


def test_a_failure_to_name_never_changes_the_check(monkeypatch):
    good, bad = [published(0)], [published(0, False, 0)]
    a = cycle(None, SEEN, *good)
    monkeypatch.setattr(pw, "why", lambda rec: 1 / 0)
    out = pw.summary(cycle(a, SEEN + 30, *bad))
    assert out["active"] == 1 and not out["unread"] and "lost_lines" not in out
    monkeypatch.undo()
    for broken in ({"history": "x"}, {"history": {"l10": {"n": []}}}, {"scout": 5}, {"player": 7, "history": {}}):
        assert pw.why({**sample(), **broken}) == "unreadable line"


def test_a_failure_to_name_never_changes_the_board_check(monkeypatch):
    good, bad = soccer(), [r for r in soccer() if not unlink(r)]
    seen, _ = looks(good, bad)
    monkeypatch.setattr(mc, "_named", lambda *a: 1 / 0)
    again, mem = looks(good, bad)
    assert again == seen and seen[0] == "wrong" and "lost_lines" not in mem


def test_a_market_that_is_no_plain_word_is_not_repeated():
    good, bad = published(0), published(0, False, 0)
    for r in (good, bad):
        r["market"]["stat"] = "Made Up Name scores"
    out = pw.summary(cycle(cycle(None, SEEN, good), SEEN + 30, bad))
    assert out["lost_lines"][0][3][0][1] == "other" and "Made Up" not in json.dumps(out)


def test_the_owner_sees_the_names_and_nobody_else(watch):          # noqa: F811
    watch.look()
    _, mem = looks(soccer(), [r for r in soccer() if not unlink(r)])
    sw.state()["mem"]["member_boards"]["soccer"]["lost_lines"] = [dict(e, last=watch.now, first=watch.now - 60) for e in mem["lost_lines"]]
    doc = sw.status(now=watch.now)
    assert doc["lost_lines"]["soccer"][0]["rows"][0][-1] == 20
    html = site_watch_page.page(doc, watch.now).decode()
    assert "Lines that lost their data" in html and "player not linked" in html and "20 lines" in html
    assert "lost_lines" not in json.dumps(sw.public(now=watch.now)) and "not linked" not in json.dumps(sw.public(now=watch.now))


def test_reasons_line_by_line_stay_out_of_the_owners_record(monkeypatch):
    rows = soccer()
    unlink(rows[0])
    data = summary(*rows, sport="soccer")
    before = deepcopy(data)
    monkeypatch.setattr(mc, "_LAST", {"at": 1, "sports": {"soccer": data, "nba": {"state": "waiting"}}})
    (market,) = mc.status()["sports"]["soccer"]["markets"].values()
    assert "form_why" not in market and market["gaps"] and data == before

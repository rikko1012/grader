"""Audit 2026-11-28, Auto-build correctness. Each test reproduces one defect found on origin/main ef3b2cd2 and pins the fix.
No network and no production data: records are built in memory, the sports service is a stub."""
import itertools
import json
import random
import time
from datetime import datetime, timedelta, timezone

import pytest

import slip_quality as sq
import workspace_expansion as wexp

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ Underdog 'balanced' line type

def _ud_offer(variant="balanced", platform="underdog"):
    start = (NOW + timedelta(hours=3)).isoformat()
    return {"sport": "tennis", "platform": platform, "offer_id": "ud-1", "revision": "r1", "player_id": "p1", "event_id": "e1",
            "player": "A Player", "team": "", "opponent": "B Player", "role": "", "match": "A vs B", "stat": "aces", "label": "Aces",
            "scope": "full_game", "variant": variant, "line": 4.5, "start": start, "observed_at": NOW.isoformat(),
            "sides": {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}}


def _research():
    return {"identity": {"event_id": "tennis:e1", "player_id": "tennis:p1", "competition": "atp"}, "scope": "full_game",
            "games": [{"value": 3, "date": "2026-11-01", "source": "espn"}] * 6, "stats": [], "context": {}}


def _forecast():
    return {"id": "fc1", "side": "over", "p_side": 0.7, "p_over": 0.7, "p_under": 0.3, "p_push": 0.0, "projection": 6.0,
            "range80": [2, 9], "grade": "A", "model_version": "t-1", "made_at": NOW.isoformat(), "sample": 6, "units": 0.0}


def test_underdog_balanced_expansion_line_is_a_standard_line(monkeypatch):
    monkeypatch.delenv("EXPANSION_UD_BALANCED_STANDARD", raising=False)
    rec = wexp._record(_ud_offer(), _research(), _forecast())
    assert rec["market"]["line_type"] == "standard"
    leg = sq.make_leg(dict(rec, slip_ok=True), None)
    assert sq.line_ok(leg, "standard")                  # "No goblins or demons" and the EV slips keep Underdog soccer / tennis legs
    # a PrizePicks standard line and other variants are unchanged
    assert wexp._record(_ud_offer("standard", "prizepicks"), _research(), _forecast())["market"]["line_type"] == "standard"
    assert wexp._record(_ud_offer("goblin", "prizepicks"), _research(), _forecast())["market"]["line_type"] == "goblin"


def test_underdog_balanced_rollback_restores_raw_variant(monkeypatch):
    monkeypatch.setenv("EXPANSION_UD_BALANCED_STANDARD", "0")
    assert wexp._record(_ud_offer(), _research(), _forecast())["market"]["line_type"] == "balanced"


# ------------------------------------------------------------------------------------------------ shared record maker

def rec(sport="nba", book="prizepicks", rid="r1", event="e1", player="p1", team="T1", stat="points", side="under", p=0.62,
        grade=None, line=20.5, line_type="standard", start_h=3, p_push=0.0, period="full_game", units=None, now=NOW):
    """One member board record (dr-1 shape) that passes slip_quality.exclusion for its sport."""
    grade = grade or ("A" if sport in sq.RESEARCH_SPORTS and sport not in sq.EXPANSION_SPORTS else "A-")
    po, pu = (p, 1 - p - p_push) if side == "over" else (1 - p - p_push, p)
    r = {"sport": sport, "key": f"{sport}.{event}.{player}.{stat}.{line}",
         "event": {"id": event, "label": f"{event} game", "start_utc": (now + timedelta(hours=start_h)).isoformat(), "lock_utc": None, "status": "scheduled"},
         "player": {"id": player, "key": player, "name": player.title(), "team": team},
         "market": {"stat": stat, "stat_label": stat.title(), "period": period, "period_label": period, "line_type": line_type},
         "offer": {"platform": book, "offer_id": rid, "revision": "rv", "line": line,
                   "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
         "scout": {"side": side, "p_over": po, "p_under": pu, "p_push": p_push, "projection": line + (2 if side == "over" else -2),
                   "grade": grade, "units": (1.0 if units is None else units) if sport == "cs2" else 0, "stake_reason": None,
                   "validation": {"kind": "live" if sport == "cs2" else "research"}, "model_version": "m-1"},
         "state": {"kind": "ok"}}
    if sport in sq.EXPANSION_SPORTS:
        r["slip_ok"] = True
    return r


# ------------------------------------------------------------------------------------------------ untrackable NBA / NFL legs

class _Srv:
    pass


def _nba_snap(entries, age=0.0):
    """entries: [(record, fid, g)] -> a workspace_sports-shaped snapshot built `age` seconds ago."""
    index = {}
    for r, fid, g in entries:
        index[(r["offer"]["platform"], r["offer"]["offer_id"])] = {"rec": json.dumps(r).encode(), "fid": fid, "g": g}
    return {"body": object(), "index": index, "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}, "at": time.time() - age}


def test_nba_line_read_and_ungradable_quotes_are_not_pool_legs(monkeypatch):
    import workspace_api
    monkeypatch.delenv("AUTOBUILD_UNTRACKABLE_OUT", raising=False)
    now = datetime.now(timezone.utc)
    good = rec("nba", rid="good", event="e1", player="a", now=now)
    line_read = rec("nba", rid="lr", event="e2", player="b", now=now)          # graded from another line's forecast: no fid
    ungradable = rec("nba", rid="ng", event="e3", player="c", now=now)         # Sports cannot settle it (g false)
    snap = _nba_snap([(good, "fid-1", True), (line_read, None, True), (ungradable, "fid-3", False)])
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap)
    workspace_api._SLIP_POOL.clear()
    legs, why = workspace_api._slip_pool(_Srv(), "nba", None)
    assert [l["row_id"] for l in legs] == ["good"]
    assert why.get("no_forecast") == 1 and why.get("settle") == 1


def test_untrackable_rollback_keeps_old_pool(monkeypatch):
    import workspace_api
    monkeypatch.setenv("AUTOBUILD_UNTRACKABLE_OUT", "0")
    now = datetime.now(timezone.utc)
    snap = _nba_snap([(rec("nba", rid="lr", now=now), None, True)])
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap)
    workspace_api._SLIP_POOL.clear()
    legs, why = workspace_api._slip_pool(_Srv(), "nba", None)
    assert [l["row_id"] for l in legs] == ["lr"]


# ------------------------------------------------------------------------------------------------ frozen NBA / NFL feed

def test_nba_pool_hides_lines_of_a_snapshot_that_check_leg_would_refuse(monkeypatch):
    """Sports API down: workspace_sports.snapshot keeps the last good build (feeds frozen 'ok'). The pool must apply check_leg's
    own age rule (older than 120 s = board_failed), so no pre-outage line is offered for a new slip."""
    import workspace_api
    monkeypatch.delenv("AUTOBUILD_POOL_AGE", raising=False)
    now = datetime.now(timezone.utc)
    snap = _nba_snap([(rec("nba", rid="a", now=now), "f1", True), (rec("nba", rid="b", event="e2", player="q", now=now), "f2", True)], age=600)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap)
    workspace_api._SLIP_POOL.clear()
    legs, why = workspace_api._slip_pool(_Srv(), "nba", None)
    assert legs == [] and why.get("feed") == 2
    snap["at"] = time.time()                                    # the API answers again: the same cached pool is served
    legs, why = workspace_api._slip_pool(_Srv(), "nba", None)
    assert sorted(l["row_id"] for l in legs) == ["a", "b"] and not why.get("feed")
    monkeypatch.setenv("AUTOBUILD_POOL_AGE", "0")               # rollback
    snap["at"] = time.time() - 600
    assert len(workspace_api._slip_pool(_Srv(), "nba", None)[0]) == 2


# ------------------------------------------------------------------------------------------------ Results outage keeps the bands

class _SharedSrv:
    """srv.shared with the real server's keep rule (a third tuple element shortens the reuse time)."""
    def __init__(self):
        self.cache, self.t = {}, 1000.0

    def shared(self, key, compute, ttl=60):
        hit = self.cache.get(key)
        if hit and self.t - hit[0] < hit[1]:
            return hit[2]
        out = compute()
        self.cache[key] = (self.t, out[2] if len(out) > 2 and out[2] else ttl, out[:2])
        return out[:2]

    def _p1_export(self):
        return {}


def test_results_outage_keeps_last_good_bands_and_retries_soon(monkeypatch):
    import workspace_api
    monkeypatch.delenv("AUTOBUILD_BANDS_KEEP", raising=False)
    workspace_api.reset()
    doc = {"groups": {"chance": [{"name": "65%+", "wins": 587, "losses": 413, "printed": 0.72}]}}
    state = {"down": False}

    class Mod:
        @staticmethod
        def results(srv, lg):
            if state["down"]:
                raise RuntimeError("results down")
            return doc

        record = results
    monkeypatch.setattr(workspace_api, "_adapter", lambda lg: Mod)
    monkeypatch.setattr(workspace_api, "_lol_settled", lambda srv: [])
    srv = _SharedSrv()
    good = workspace_api._slip_table(srv)
    assert good["sport_bands"]["nba"][0]["n"] == 1000
    srv.t += workspace_api.CAL_TTL + 1                         # the 15-minute table expires during an outage
    state["down"] = True
    out = workspace_api._slip_table(srv)
    assert out["sport_bands"].get("nba") == good["sport_bands"]["nba"]     # last good bands, never the pre-sb-1 order
    q_out = sq.ranked_chance("nba", "points", "under", 0.85, 0, True, out)[0]
    q_good = sq.ranked_chance("nba", "points", "under", 0.85, 0, True, good)[0]
    assert q_out == q_good and q_out < 0.6
    state["down"] = False
    srv.t += workspace_api.BANDS_RETRY_S + 1                   # a failed read is retried within a minute, not 15
    assert workspace_api._slip_table(srv) is not out
    workspace_api.reset()


# ------------------------------------------------------------------------------------------------ fulfilment property test

def _leg(i, sport, event, player, team, side, p, book, stat):
    return {"key": sq.leg_key(book, f"r{i}", side), "sport": sport, "book": book, "row_id": f"r{i}", "side": side, "line": 10.5,
            "line_type": "standard", "event": event, "event_label": event, "start": (NOW + timedelta(hours=3)).isoformat(),
            "player": player, "pkey": player, "team": team, "stat": stat, "stat_label": stat, "period": "full_game",
            "period_label": "Full game", "p": p, "p_push": 0.0, "rank_p": p, "band": None, "research": True, "grade": "A",
            "multiplier": 1.0, "model_version": "m", "prop": (sport, event, player, stat, "full_game"), "awper_hs": False}


def _random_case(rng):
    platform = rng.choice(["prizepicks", "underdog"])
    sports = rng.choice([["nba"], ["nba", "nfl"], ["cs2", "nba"]])
    n, nev = rng.randint(3, 10), rng.randint(1, 5)
    legs = []
    for i in range(n):
        sp = rng.choice(sports)
        ev = f"{sp}-e{rng.randint(1, nev)}"
        team = f"{ev}-t{rng.randint(1, 2)}"
        pl = f"{team}-p{rng.randint(1, 3)}"
        side = rng.choice(["over", "under"]) if rng.random() < 0.5 else "under"     # over / under / mixed pools
        legs.append(_leg(i, sp, ev, pl, team, side, round(rng.uniform(0.52, 0.8), 3), platform, rng.choice(["points", "rebounds"])))
    legs.sort(key=lambda l: (-l["rank_p"], -l["p"], l["key"]))
    for i, l in enumerate(legs):
        l["rank"] = i + 1
    o = {"platform": platform, "entry_type": "power" if platform == "prizepicks" else "standard", "size": rng.randint(2, min(6, n)),
         "count": rng.randint(1, 8), "mix": rng.choice(["any", "any", "single"] + (["mixed"] if platform == "prizepicks" else [])),
         "same_match": platform == "underdog" and rng.random() < 0.3, "no_repeat": rng.random() < 0.4, "lines": "all"}
    return legs, o


def _valid(combo, o):
    if o["mix"] == "mixed" and len({l["sport"] for l in combo}) < 2:
        return False
    if o["mix"] == "single" and len({l["sport"] for l in combo}) > 1:
        return False
    if len({sq._rule_leg(l)["team"] for l in combo}) < 2:
        return False
    return not sq.problems(list(combo), o["platform"], o["entry_type"], o["same_match"])


def _oracle(legs, o):
    """Brute force, independent of the search: (most slips a batch can hold, every valid slip)."""
    valid = list(dict.fromkeys(frozenset(l["key"] for l in c) for c in itertools.combinations(legs, o["size"]) if _valid(c, o)))
    if not o["no_repeat"]:
        return min(o["count"], len(valid)), valid
    by = {l["key"]: l for l in legs}
    props = [frozenset(by[k]["prop"] for k in v) for v in valid]
    best = [0]

    def rec(i, used, k):
        best[0] = max(best[0], k)
        for j in range(i, len(valid)):
            if best[0] >= o["count"]:
                return
            if not props[j] & used:
                rec(j + 1, used | props[j], k + 1)
    rec(0, frozenset(), 0)
    return min(o["count"], best[0]), valid


def test_batch_returns_every_slip_the_pool_allows_and_names_the_binding_constraint(monkeypatch):
    for k in ("SLIP_NO_REPEAT_PACK", "SLIP_SHORTAGE_TEXT"):
        monkeypatch.delenv(k, raising=False)
    rng = random.Random(20261128)
    short_cases = 0
    for _ in range(1500):
        legs, o = _random_case(rng)
        want, valid = _oracle(legs, o)
        b = sq.build(legs, o)
        got = len(b["slips"])
        assert got == want, (o, want, got, b["shortage"])
        keys = [frozenset(l["key"] for l in s["legs"]) for s in b["slips"]]
        assert len(set(keys)) == got and all(k in valid for k in keys)              # distinct, each one valid
        if o["no_repeat"]:
            used = [l["prop"] for s in b["slips"] for l in s["legs"]]
            assert len(used) == len(set(used))
        if got == o["count"]:
            assert b["shortage"] is None
            continue
        short_cases += 1
        text = b["shortage"]
        matches = {(l["sport"], l["event"]) for l in legs}
        per_sport = max(len({l["event"] for l in legs if l["sport"] == s}) for s in {l["sport"] for l in legs})
        one_sport = o["platform"] == "underdog" or o["mix"] == "single"
        if len(legs) < o["size"]:
            assert text.startswith("Only "), text
        elif (per_sport if one_sport else len(matches)) < o["size"] and not o["same_match"]:
            assert "different matches" in text, text
        elif o["mix"] == "mixed" and (len({l["sport"] for l in legs}) < 2 or not got):
            assert "Mixed" in text or "mixed-sport" in text, text
        elif not valid:
            assert text.startswith("No valid"), text
        elif o["no_repeat"]:
            assert text.startswith("No props were repeated"), text                  # the oracle proved the packing is the most
        else:
            assert text.startswith("Every other valid combination"), text and len(valid) == got
    assert short_cases > 100


def test_a_batch_that_meets_the_count_is_unchanged_by_the_packing_search(monkeypatch):
    rng = random.Random(7)
    seen = 0
    for _ in range(400):
        legs, o = _random_case(rng)
        o["no_repeat"] = True
        monkeypatch.setenv("SLIP_NO_REPEAT_PACK", "0")
        old = sq.build([dict(l) for l in legs], o)
        monkeypatch.delenv("SLIP_NO_REPEAT_PACK")
        new = sq.build([dict(l) for l in legs], o)
        if len(old["slips"]) == o["count"]:
            seen += 1
            assert [[l["key"] for l in s["legs"]] for s in new["slips"]] == [[l["key"] for l in s["legs"]] for s in old["slips"]]
            assert [s["why"] for s in new["slips"]] == [s["why"] for s in old["slips"]] and new["search"] == old["search"]
    assert seen > 20


def test_shortage_names_the_members_side_filter():
    legs = [_leg(i, "nba", f"e{i}", f"p{i}", f"t{i}", "under", 0.6, "prizepicks", "points") for i in range(2)]
    for i, l in enumerate(legs):
        l["rank"] = i + 1
    o = {"platform": "prizepicks", "entry_type": "power", "size": 3, "count": 2, "mix": "any", "side": "under",
         "filtered": {"side": 5}, "lines": "all"}
    assert sq.build(legs, o)["shortage"] == "Only 2 eligible legs on PrizePicks with Unders only right now."
    o["filtered"] = {}
    assert sq.build(legs, o)["shortage"] == "Only 2 eligible legs on PrizePicks right now."


def test_shortage_says_the_search_stopped_when_it_hit_the_node_limit(monkeypatch):
    legs = [_leg(i, "nba", f"e{i}", f"p{i}", f"t{i}", "under", 0.7 - i * 0.01, "prizepicks", "points") for i in range(8)]
    for i, l in enumerate(legs):
        l["rank"] = i + 1
    o = {"platform": "prizepicks", "entry_type": "power", "size": 3, "count": 12, "mix": "any", "lines": "all"}
    monkeypatch.setattr(sq, "NODE_LIMIT", 3)
    b = sq.build(legs, o)
    assert not b["search"]["exact"] and len(b["slips"]) < 12
    assert b["shortage"] == "Grader's search reached its limit before it found more slips with these settings."


# ------------------------------------------------------------------------------------------------ autobuild_log / slip_audit

def _slip(sport="nba", rows=("a", "b"), et="power"):
    legs = [dict(_leg(i, sport, f"e{i}", f"p{i}", f"t{i}", "under", 0.6, "prizepicks", "points"), row_id=r,
                 key=sq.leg_key("prizepicks", r, "under")) for i, r in enumerate(rows)]
    return {"platform": "prizepicks", "entry_type": et, "legs": legs, "all_hit": 0.36}


def test_autobuild_log_does_not_rewrite_slips_after_a_restart(tmp_path):
    import importlib
    import autobuild_log
    path = tmp_path / "autobuild_log.jsonl"
    assert autobuild_log.record(path, "t1", {}, [_slip()]) == 1
    importlib.reload(autobuild_log)                             # a restart: the process forgets what it wrote
    assert autobuild_log.record(path, "t2", {}, [_slip()]) == 0
    assert autobuild_log.record(path, "t2", {}, [_slip(et="flex")]) == 1      # another entry type is another slip
    assert len(path.read_text().splitlines()) == 2


def _write_log(path, lines):
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))


def _log_line(legs, at="2026-11-28T10:00:00+00:00", et="power"):
    return {"v": "abl-1", "at": at, "platform": "prizepicks", "entry_type": et, "n": len(legs), "legs": legs}


def test_slip_audit_counts_a_repeated_slip_once(tmp_path):
    import slip_audit
    legs = [{"sport": "nba", "book": "prizepicks", "row_id": r, "side": "under", "line": 10.5, "player": r, "stat": "points",
             "period": "full_game", "event": "e" + r} for r in ("a", "b")]
    path = tmp_path / "ab.jsonl"
    _write_log(path, [_log_line(legs), _log_line(legs, at="2026-11-28T11:00:00+00:00"), _log_line(legs, et="flex")])
    got = slip_audit.page("autobuild", n=2, paths={"autobuild": path})
    assert len(got["slips"]) == 2 and {s["entry_type"] for s in got["slips"]} == {"power", "flex"}


def test_slip_audit_settles_non_cs2_legs_from_their_sports_reader(tmp_path):
    import slip_audit
    ref = lambda r: {"key": f"nba|prizepicks|{r}|under|10.5", "start": "2026-11-28T01:00:00+00:00",
                     "ref": {"league": "nba", "platform": "prizepicks", "offer_id": r, "side": "under", "line": 10.5}}
    legs = [{"sport": "nba", "book": "prizepicks", "row_id": r, "side": "under", "line": 10.5, "player": r, "stat": "points",
             "period": "full_game", "event": "e" + r, "settle": ref(r)} for r in ("a", "b")]
    old = [dict(l, row_id="o" + l["row_id"]) for l in legs]
    for l in old:
        l.pop("settle")
    path = tmp_path / "ab.jsonl"
    _write_log(path, [_log_line(legs), _log_line(old)])
    asked = []

    def nba(rows):
        asked.append(rows)
        return {w["settle_key"]: {"result": "hit", "actual": 8} for w in rows}
    got = slip_audit.page("autobuild", n=2, paths={"autobuild": path}, settlers={"nba": nba})
    new, before = got["slips"]
    assert new["result"] == "won" and [l["result"] for l in new["legs"]] == ["hit", "hit"]
    assert all("_settle" not in l for s in got["slips"] for l in s["legs"])
    assert before["result"] == "pending" and all(l["settle_note"] == "no settle ref logged" for l in before["legs"])
    assert len(asked) == 1 and len(asked[0]) == 2

    def down(rows):
        raise RuntimeError("sports API down")
    got = slip_audit.page("autobuild", n=2, paths={"autobuild": path}, settlers={"nba": down})
    assert got["slips"][0]["result"] == "pending"                # an outage is pending, never lost


def test_generated_nba_leg_logs_the_settle_ref_a_tracked_receipt_gets(monkeypatch):
    import workspace_api
    import workspace_sports as ws
    x = {"r": "rec-77", "p": "prizepicks", "l": 22.5, "m": [None, None], "team": "BOS", "start": "2026-11-28T23:00:00Z", "fid": "f1"}
    monkeypatch.setitem(ws._SNAP, "nba", dict(ws._SNAP.get("nba") or {}, index={("prizepicks", "s-abc"): x}))
    got = workspace_api._settle_of({"sport": "nba", "book": "prizepicks", "row_id": "s-abc", "side": "under"})
    oid = ws.offer_id("rec-77", "prizepicks")
    assert got["key"] == f"nba|prizepicks|{oid}|under|22.5" and ws.settle_key_offer(got["key"]) == ("nba", "prizepicks", oid)
    assert got["ref"] == {"league": "nba", "platform": "prizepicks", "offer_id": oid, "side": "under", "line": 22.5, "team": "BOS", "multiplier": None}
    assert workspace_api._settle_of({"sport": "nba", "book": "prizepicks", "row_id": "gone", "side": "under"}) is None


# ------------------------------------------------------------------------------------------------ stake rule per sport (pinned)

def test_stake_rule_is_explicit_per_sport_and_capped_cs2_stays_out():
    """CS2 legs need a stake, including after the same-match cap; every other sport publishes its letters at 0U, so the letter is
    the gate. Pinned so a change is a visible owner decision; no sport is dropped."""
    assert sq.STAKE_RULE == {"cs2": "staked", "lol": "letter", "nba": "letter", "nfl": "letter", "soccer": "letter", "tennis": "letter",
        "dota": "letter"}  # dota-grades-on-1211 (owner "Turn on grades", "Wire into it")
    assert set(sq.STAKE_RULE) == set(sq.SPORTS)
    now = datetime.now(timezone.utc)
    assert sq.exclusion(rec("cs2", units=0.0, now=now), now) == "stake"
    capped = rec("cs2", units=0.0, now=now)
    capped["scout"]["stake_reason"] = "same-match cap"
    assert sq.exclusion(capped, now) == "stake"
    assert sq.exclusion(rec("cs2", units=1.0, now=now), now) is None
    for sport in ("lol", "nba", "nfl", "soccer", "tennis"):
        assert sq.exclusion(rec(sport, now=now), now, research_ok=True) is None, sport       # letter at 0U is a leg


# ------------------------------------------------------------------------------------------------ sp-1 NBA / NFL push (default OFF)

def test_nba_push_chance_is_taken_off_by_default_and_the_rollback_restores_it(monkeypatch):
    """sp-1 default ON since unpark-1220; SLIP_RESEARCH_PUSH=0 is the rollback (the push is ignored as before)."""
    now = datetime.now(timezone.utc)
    r = rec("nba", side="under", p=0.6, p_push=0.15, line=3.0, now=now)
    monkeypatch.setenv("SLIP_RESEARCH_PUSH", "0")
    off = sq.make_leg(r, None)
    assert off["rank_p"] == sq.ranked_chance("nba", "points", "under", 0.6, 0.15, True, None)[0]      # rollback: push ignored
    monkeypatch.delenv("SLIP_RESEARCH_PUSH", raising=False)
    on = sq.make_leg(r, None)                                                                         # default
    assert sq.research_push_on()
    assert abs(on["rank_p"] - off["rank_p"] * 0.85) < 1e-12
    assert sq.all_hit([on]) < sq.all_hit([off])
    assert on["p"] == off["p"] == 0.6                                                                 # the printed chance never moves
    for v in ("1", "on"):
        monkeypatch.setenv("SLIP_RESEARCH_PUSH", v)
        assert sq.make_leg(r, None) == on
    for v in ("false", "off"):
        monkeypatch.setenv("SLIP_RESEARCH_PUSH", v)
        assert sq.make_leg(r, None) == off


def test_a_league_that_never_answered_keeps_the_15_minute_table(monkeypatch):
    import workspace_api
    workspace_api.reset()

    class Mod:
        @staticmethod
        def results(srv, lg):
            raise RuntimeError("no league yet")
        record = results
    monkeypatch.setattr(workspace_api, "_adapter", lambda lg: Mod)
    monkeypatch.setattr(workspace_api, "_lol_settled", lambda srv: [])
    srv = _SharedSrv()
    first = workspace_api._slip_table(srv)
    srv.t += workspace_api.BANDS_RETRY_S + 1
    assert workspace_api._slip_table(srv) is first             # no rebuild every minute for a record that does not exist
    workspace_api.reset()

"""boardfix-1130 defect 1: the NBA member board kept the first MAX_RECORDS quotes in feed order, so on a busy slate (6,524 current
quotes, 2026-11-30 19:24Z) 66 PrizePicks and 63 Underdog lines at the tail of the 'more' part never reached the board, the cards or
Auto-build. Now every PrizePicks / Underdog line is kept, the least useful sportsbook / exchange rows leave first, the choice never
depends on feed order, what is left out is counted on the board, and a board under the cap is built exactly as before."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

import workspace_sports as ws


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime.now(timezone.utc)
STARTS = [_iso(NOW + timedelta(hours=h)) for h in (2, 3, 4, 5)]


def _events(started=()):
    ev = {}
    for i, s in enumerate(STARTS):
        ev[f"nba:espn:{i}"] = {"start_utc": s, "status": "scheduled", "started": i in started, "locked": False,
                               "home": {"team_id": f"nba:team:espn:{i}h", "abbr": f"H{i}", "name": f"Home {i}"},
                               "away": {"team_id": f"nba:team:espn:{i}a", "abbr": f"A{i}", "name": f"Away {i}"}}
    return ev


def _q(p, line, n, v="main"):
    return {"r": f"offer:{p}:{n}:r1:{abs(hash((p, n, line))) % 10 ** 10:010d}", "p": p, "l": line, "v": v, "o": [1, 1], "t": _iso(NOW), "g": 1}


def _market(e, pid, st, quotes):
    return {"k": f"nba:espn:{e}|nba:player:espn:{pid}|{st}|full_game", "e": f"nba:espn:{e}", "pid": f"nba:player:espn:{pid}",
            "n": f"Player {pid}", "tm": f"H{e}", "tid": f"nba:team:espn:{e}h", "st": st, "q": quotes}


def _docs(n_props=400, ladder=14, started=()):
    """Primary: per prop, a FanDuel main line at the pick'em line, a Polymarket line 1 away and a Bovada ladder of `ladder` rungs.
    More: the PrizePicks and Underdog line of every prop, placed LAST in feed order (as on 2026-11-30)."""
    head = {"version": "v1", "league": "nba", "as_of": _iso(NOW), "built_at": _iso(NOW), "events": _events(started), "stats": {}, "markets": []}
    more = {"version": "v1", "league": "nba", "as_of": _iso(NOW), "built_at": _iso(NOW), "part": "more", "markets": []}
    for i in range(n_props):
        e, pid, st, line = i % 4, i, ("points", "rebounds", "assists")[i % 3], 10.5 + i % 7
        qs = [_q("fanduel", line, i), _q("polymarket", line + 1, i)]
        qs += [_q("bovada", line - ladder // 2 + k, f"{i}-{k}", "ladder_rung") for k in range(ladder) if line - ladder // 2 + k != line]
        head["markets"].append(_market(e, pid, st, qs))
        more["markets"].append(_market(e, pid, st, [_q("prizepicks", line, i, "standard"), _q("underdog", line, i, "balanced")]))
    return head, more


def _build(monkeypatch, head, more, cap=None):
    blobs = {"primary": json.dumps(head), "more": json.dumps(more), "view": json.dumps({"rows": {}})}
    monkeypatch.setattr(ws, "call", lambda srv, path, query=None, etag=None, timeout=None: (json.loads(blobs[query["part"]]), "e-" + query["part"]))
    if cap is not None:
        monkeypatch.setattr(ws, "MAX_RECORDS", cap)
    ws.reset()
    st, body = ws._build(None, "nba")
    assert st == 200
    return json.loads(body), ws._SNAP["nba"]


def _upstream(head, more):
    return [(q["p"], m["pid"], m["st"], q["l"]) for d in (head, more) for m in d["markets"] for q in m["q"]]


@pytest.fixture(autouse=True)
def _clean():
    ws.reset()
    yield
    ws.reset()


def test_over_the_cap_every_pickem_line_is_kept(monkeypatch):
    head, more = _docs()                                    # 400 x (2 + 13 + 2) = 6,800 quotes, pick'em last in feed order
    assert len(_upstream(head, more)) > 6000
    doc, snap = _build(monkeypatch, head, more, cap=6000)
    recs = doc["records"]
    assert len(recs) == 6000
    plat = [r["offer"]["platform"] for r in recs]
    assert plat.count("prizepicks") == 400 and plat.count("underdog") == 400
    assert sum(1 for k in snap["index"] if k[0] in ws.PICKEM) == 800      # cards, checks and Auto-build read the index
    # the book lines at the pick'em line and the nearest Polymarket line are kept; only far Bovada rungs leave
    assert plat.count("fanduel") == 400 and plat.count("polymarket") == 400
    om = doc["omitted"]
    assert om == snap["omitted"] and om["records"] == len(_upstream(head, more)) - 6000 and set(om["by_platform"]) == {"bovada"}
    assert om["limit"] == 6000
    kept_bovada = [r for r in recs if r["offer"]["platform"] == "bovada"]
    # each prop keeps its nearest rungs first: no kept rung is further from the pick'em line than a left-out rung of that prop
    by_prop = {}
    for r in kept_bovada:
        by_prop.setdefault((r["player"]["id"], r["market"]["stat"]), []).append(r["offer"]["line"])
    for m in more["markets"]:
        pick = m["q"][0]["l"]
        kept = by_prop.get((m["pid"], m["st"]), [])
        allr = [q["l"] for h in head["markets"] if h["pid"] == m["pid"] for q in h["q"] if q["p"] == "bovada"]
        left = sorted(set(allr) - set(kept), key=lambda l: abs(l - pick))
        if kept and left:
            assert max(abs(l - pick) for l in kept) <= min(abs(l - pick) for l in left)


def test_records_keep_feed_order_and_the_choice_never_depends_on_it(monkeypatch):
    head, more = _docs()
    doc, _ = _build(monkeypatch, head, more, cap=6000)
    order = {(q["p"], q["r"]): n for n, (d, m, q) in enumerate((d, m, q) for d in (head, more) for m in d["markets"] for q in m["q"])}
    ids = [(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc["records"]]
    rng = random.Random(1130)
    for _ in range(3):
        h2, m2 = json.loads(json.dumps(head)), json.loads(json.dumps(more))
        rng.shuffle(h2["markets"])
        rng.shuffle(m2["markets"])
        for m in h2["markets"] + m2["markets"]:
            rng.shuffle(m["q"])
        doc2, _ = _build(monkeypatch, h2, m2, cap=6000)
        assert {(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc2["records"]} == set(ids)
        assert doc2["omitted"] == doc["omitted"]
    # within one build the kept records come out in the feed's own order
    rid = {}
    for d in (head, more):
        for m in d["markets"]:
            for q in m["q"]:
                rid["s-" + __import__("hashlib").sha256(f"{q['p']}|{ws.offer_id(q['r'], q['p'])}".encode()).hexdigest()[:24]] = order[(q["p"], q["r"])]
    pos = [rid[i] for _, i in ids]
    assert pos == sorted(pos)


def test_under_the_cap_nothing_changes(monkeypatch):
    head, more = _docs(n_props=60)
    n = len(_upstream(head, more))
    doc, snap = _build(monkeypatch, head, more, cap=6000)
    assert "omitted" not in doc and snap["omitted"] is None and len(doc["records"]) == n
    body_a = snap["body"]
    _, snap_b = _build(monkeypatch, head, more, cap=n)             # exactly at the cap: still every row, same bytes
    assert snap_b["body"] == body_a and ws._select([None] * n) == (None, None)


def test_started_games_lose_their_book_rows_first(monkeypatch):
    head, more = _docs(started=(0,))                                 # event 0 started: its book rows go before any other book row
    doc, _ = _build(monkeypatch, head, more, cap=6000)
    recs = doc["records"]
    gone = sum(1 for m in head["markets"] for q in m["q"] if m["e"] == "nba:espn:0") - sum(
        1 for r in recs if r["event"]["id"] == "nba:espn:0" and r["offer"]["platform"] not in ws.PICKEM)
    assert gone == min(doc["omitted"]["records"], sum(1 for m in head["markets"] for q in m["q"] if m["e"] == "nba:espn:0"))
    assert sum(1 for r in recs if r["event"]["id"] == "nba:espn:0" and r["offer"]["platform"] in ws.PICKEM) == 200


def test_a_kept_line_of_a_two_line_market_is_never_read_as_moved(monkeypatch):
    """Polymarket lists several 'main' lines per prop. The cap may keep one of them; the opening-line note must still see two."""
    def docs(pm_lines):
        head, more = _docs()
        m0 = head["markets"][0]
        m0["q"] = [q for q in m0["q"] if q["p"] != "polymarket"] + [_q("polymarket", l, f"pm{l}") for l in pm_lines]
        return head, more
    pick = _docs()[1]["markets"][0]["q"][0]["l"]
    h1, m1 = docs([pick, pick + 9])
    _build(monkeypatch, h1, m1, cap=6000)
    h2, m2 = docs([pick + 1, pick + 9])
    blobs = {"primary": json.dumps(h2), "more": json.dumps(m2), "view": json.dumps({"rows": {}})}
    monkeypatch.setattr(ws, "call", lambda srv, path, query=None, etag=None, timeout=None: (json.loads(blobs[query["part"]]), "x-" + query["part"]))
    ws._SNAP["nba"]["at"] = 0
    st, body = ws._build(None, "nba")                               # same process: the first build's opening lines are known
    recs = [r for r in json.loads(body)["records"] if r["offer"]["platform"] == "polymarket" and r["player"]["id"] == h2["markets"][0]["pid"]]
    assert recs and all(r["offer"]["moved_from"] is None for r in recs)


def test_pickem_bound_drops_latest_starts_only_past_pickem_max(monkeypatch):
    head, more = _docs(n_props=40)
    monkeypatch.setattr(ws, "PICKEM_MAX", 60)
    doc, _ = _build(monkeypatch, head, more, cap=50)
    recs = doc["records"]
    assert len(recs) == 60 and all(r["offer"]["platform"] in ws.PICKEM for r in recs)
    kept_starts = sorted(r["event"]["start_utc"] for r in recs)
    all_starts = sorted(STARTS[int(m["e"].rsplit(":", 1)[1])] for m in more["markets"] for _ in m["q"])
    assert kept_starts == all_starts[:60]                            # the soonest games' lines stay
    assert doc["omitted"]["by_platform"].get("prizepicks", 0) + doc["omitted"]["by_platform"].get("underdog", 0) == 20


def test_default_cap_over_the_limit(monkeypatch):
    """The shipped MAX_RECORDS with a slate above it: every pick'em line on the board, the total at the limit."""
    n = ws.MAX_RECORDS // 17 + 40
    head, more = _docs(n_props=n)
    assert len(_upstream(head, more)) > ws.MAX_RECORDS
    doc, _ = _build(monkeypatch, head, more)
    plat = [r["offer"]["platform"] for r in doc["records"]]
    assert len(plat) == ws.MAX_RECORDS and plat.count("prizepicks") == n and plat.count("underdog") == n
    assert doc["omitted"]["records"] == len(_upstream(head, more)) - ws.MAX_RECORDS


def test_limits():
    assert ws.MAX_RECORDS == 7000 and ws.PICKEM_MAX >= ws.MAX_RECORDS and ws.MOVES_MAX == 4 * ws.MAX_RECORDS


def _graded(q, side, grade):
    """A quote the Grader reads: a line read (lr) and the cf-2 server signal with its side and letter (None: side only)."""
    q["lr"] = {"po": 0.4, "pu": 0.6} if side == "under" else {"po": 0.6, "pu": 0.4}
    q["x"] = {"v": "cf-2", "ln": side, **({"gr": grade} if grade else {})}
    return q


def _sided_docs():
    """The far Bovada rungs (the first to leave over the cap) of every 5th prop carry a side; of those, letters A / B / C / Lean
    and side-only in turn - the review's case (2026-11-30: lettered Bovada alternates left out while unsided rows stayed)."""
    head, more = _docs()
    marks = {}
    cycle = ("A", "B", "C", "Lean", None)
    for i, m in enumerate(head["markets"]):
        if i % 5:
            continue
        pick = more["markets"][i]["q"][0]["l"]
        far = sorted((q for q in m["q"] if q["p"] == "bovada"), key=lambda q: -abs(q["l"] - pick))[:3]
        for n, q in enumerate(far):
            _graded(q, ("under", "over")[n % 2], cycle[(i // 5 + n) % len(cycle)])
            marks[q["r"]] = q["x"].get("gr")
    return head, more, marks


def test_over_the_cap_rows_the_grader_reads_stay_before_unsided_rows(monkeypatch):
    head, more, marks = _sided_docs()
    doc, snap = _build(monkeypatch, head, more, cap=6000)
    kept = {(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc["records"]}
    rid = lambda q: ("bovada", "s-" + __import__("hashlib").sha256(f"bovada|{ws.offer_id(q['r'], 'bovada')}".encode()).hexdigest()[:24])
    sided = [q for m in head["markets"] for q in m["q"] if q["r"] in marks]
    assert len(sided) == 240 and all(rid(q) in kept for q in sided)       # every sided row stays
    assert doc["omitted"]["records"] > 0 and set(doc["omitted"]["by_platform"]) == {"bovada"}
    plat = [r["offer"]["platform"] for r in doc["records"]]
    assert plat.count("prizepicks") == 400 and plat.count("underdog") == 400
    graded = [r for r in doc["records"] if r["scout"]["grade"]]
    assert {r["scout"]["grade"] for r in graded} == {"A", "B", "C", "Lean"}


def test_a_tight_cap_drops_side_only_rows_before_lean_and_lean_before_letters(monkeypatch):
    head, more, marks = _sided_docs()
    n_letters = sum(1 for g in marks.values() if g in ("A", "B", "C"))
    n_lean = sum(1 for g in marks.values() if g == "Lean")
    # room for the pick'em lines + every unstarted book row with a letter + half the Lean ones: nothing else
    doc, _ = _build(monkeypatch, head, more, cap=800 + n_letters + n_lean // 2)
    books = [r for r in doc["records"] if r["offer"]["platform"] not in ws.PICKEM]
    assert sum(1 for r in books if r["scout"]["grade"] in ("A", "B", "C")) == n_letters
    assert sum(1 for r in books if r["scout"]["grade"] == "Lean") == n_lean // 2
    assert all(r["scout"]["grade"] for r in books)


def test_the_cap_ranks_by_the_same_read_the_board_shows(monkeypatch):
    head, more, _ = _sided_docs()
    cands, _ = ws._candidates(head, more)
    for d, m, q in cands:
        rec, _ = ws.record_of("nba", d, m, q, {})
        want = 0 if rec["scout"]["grade"] in ("A", "B", "C") else 1 if rec["scout"]["grade"] == "Lean" else 2 if rec["scout"]["side"] else 3
        assert ws._sided_rank(d, m, q) == want


def test_sided_rank_keeps_the_kept_set_independent_of_feed_order(monkeypatch):
    head, more, _ = _sided_docs()
    doc, _ = _build(monkeypatch, head, more, cap=5000)
    ids = {(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc["records"]}
    h2, m2 = json.loads(json.dumps(head)), json.loads(json.dumps(more))
    rng = random.Random(7)
    rng.shuffle(h2["markets"])
    for m in h2["markets"]:
        rng.shuffle(m["q"])
    doc2, _ = _build(monkeypatch, h2, m2, cap=5000)
    assert {(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc2["records"]} == ids and doc2["omitted"] == doc["omitted"]

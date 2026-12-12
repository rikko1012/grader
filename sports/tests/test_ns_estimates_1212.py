"""ns-estimates-1212 (owner 2026-12-12: "we should have all lines for all sports", "make sure their grading logic is connected for
model estimates"). Live 08:30Z: CBB 7 estimates of 2,000 rows (2,168 current lines clipped to 2,000), CFB 0 / 198, NHL 4 / 1,355,
Underdog Valorant 10 of 10 lines dropped as unsupported_market_period. Each test below fails on da8ba3ca.

No model change: forecast.py / research.MARKETS (both hashed into ARTIFACT_SHA256) are untouched; the golden checksums of
test_new_sports_forecast_ns3_1211.py stay byte-identical.
"""
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from sports.new_sports import coverage_audit, forecast as fc, member, settle, shadow, underdog
from sports.tests import test_new_sports_member_1211 as M
from sports.tests.test_new_sports_shadow_1211 import NOW, ON, START, build, iso, offer, receipts

FIX = Path(__file__).parent / "fixtures" / "new_sports_shadow_1211"


def _offers(n, at, prefix="o"):
    # one player, n distinct lines (distinct quotes); observed one minute before each run (fresh quote)
    return [offer(f"{prefix}{i:02d}", 10.5 + i, observed_at=iso(at - timedelta(minutes=1))) for i in range(n)]


def _attempts(root):
    with sqlite3.connect(root / shadow.LEDGER) as con:
        return {k.split("|")[2]: t for k, t in con.execute("SELECT offer_key, last_attempt FROM capture_attempts")}


# ---------------------------------------------------------------- shadow: every offer gets a forecast and stays confirmed

def test_every_current_offer_is_forecast_across_runs_and_stays_confirmed(tmp_path):
    """18 offers, 4 forecasts per run, a run every 20 min (12 per hour < 18 offers). Old code: candidates by start alone and
    every attempt eligible again after RECAPTURE_MIN_S, so o00-o03 took the slots back at 60 min and o12-o17 were never
    forecast (no estimate ever). Need order: never-attempted quotes first, then the oldest confirmations."""
    seen_by = {}
    for k in range(10):                                            # 0, 20, ..., 180 min
        at = NOW + timedelta(minutes=20 * k)
        build(tmp_path, _offers(18, at), at=at, history=k == 0)
        out = shadow.run(tmp_path, env=ON, now=iso(at), max_offers=4, rss=lambda: 50.0)
        assert out["forecasts_attempted"] == 4
        for r in receipts(tmp_path):
            seen_by.setdefault(r["offer_id"], k)
    assert set(seen_by) == {f"o{i:02d}" for i in range(18)}                       # every offer has a forecast ...
    assert max(seen_by.values()) <= 4                                             # ... within the first 80 minutes
    assert all(r["status"] == "ok" for r in receipts(tmp_path))
    last = _attempts(tmp_path)
    end = NOW + timedelta(minutes=180)
    # and every one is still confirmed inside the member's forecast age (the board drops it after FORECAST_MAX_AGE_S)
    assert len(last) == 18 and all((end - member._instant(t)).total_seconds() <= member.FORECAST_MAX_AGE_S for t in last.values())


def test_need_order_never_attempted_then_oldest_confirmation_then_refusals():
    s1, s2 = "2026-09-01T20:00:00+00:00", "2026-09-02T20:00:00+00:00"
    keys = {"new_late": shadow.need_key(s2, "k1", None, None), "new_soon": shadow.need_key(s1, "k2", None, None),
            "ok_old": shadow.need_key(s1, "k3", "2026-08-31T09:00:00+00:00", "ok"),
            "ok_new": shadow.need_key(s1, "k4", "2026-08-31T10:00:00+00:00", "ok"),
            "legacy": shadow.need_key(s1, "k5", "2026-08-31T09:30:00+00:00", None),      # attempt written before outcomes
            "refused": shadow.need_key(s1, "k6", "2026-08-31T08:00:00+00:00", "insufficient_history")}
    assert sorted(keys, key=keys.get) == ["new_soon", "new_late", "ok_old", "legacy", "ok_new", "refused"]


def test_each_sport_gets_its_share_of_the_capture_time(tmp_path, monkeypatch):
    """A big first sport no longer spends the whole capture budget: old code processed wnba's 100 forecasts until the budget
    (70 s of 100) and cbb got not_attempted_budget 5 / no receipt. Now wnba gets half of the time left, cbb the rest."""
    t = [0.0]
    real = fc.forecast_from_history

    def slow(*a, **k):
        t[0] += 1.0                                                # each forecast costs one second of the fake clock
        return real(*a, **k)
    monkeypatch.setattr(fc, "forecast_from_history", slow)
    build(tmp_path, [offer(f"w{i:03d}", 10.5 + i) for i in range(100)])
    late = START + timedelta(days=1)
    build(tmp_path, [offer(f"c{i}", 12.5 + i, sport="cbb", start=late) for i in range(5)], sport="cbb", start=late)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), budget_s=100, clock=lambda: t[0], rss=lambda: 50.0,
                     sports=("wnba", "cbb"))
    assert sum(1 for r in receipts(tmp_path) if r["sport"] == "cbb") == 5       # the later sport is served in this run
    by = out["capture_by_sport"]
    assert by["cbb"] == {"inserted:insufficient_history": 5}
    assert 30 <= by["wnba"]["inserted:ok"] <= 40 and by["wnba"]["not_attempted_budget"] == 100 - by["wnba"]["inserted:ok"]
    assert out["capture"]["not_attempted_budget"] == by["wnba"]["not_attempted_budget"]


def test_outcomes_ledger_is_added_beside_an_existing_ledger(tmp_path):
    """A ledger written by the old runner (3-column capture_attempts, no outcomes table) keeps working: its rows read as
    re-confirmations, member.confirmed_at still reads capture_attempts, and the runner records each attempt's outcome."""
    path = tmp_path / shadow.LEDGER
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE capture_attempts(offer_key TEXT NOT NULL, quote_hash TEXT NOT NULL, last_attempt TEXT NOT NULL,"
                    " PRIMARY KEY(offer_key, quote_hash))")
        con.execute("INSERT INTO capture_attempts VALUES('wnba|prizepicks|old|1.5','h',?)", (iso(NOW - timedelta(days=1)),))
    build(tmp_path, [offer("o1")])
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50.0)
    assert out["capture"] == {"inserted:ok": 1}
    with sqlite3.connect(path) as con:
        assert [c[1] for c in con.execute("PRAGMA table_info(capture_attempts)")] == ["offer_key", "quote_hash", "last_attempt"]
        assert con.execute("SELECT COUNT(*) FROM capture_attempts").fetchone()[0] == 2
        assert con.execute("SELECT offer_key, status FROM capture_outcomes").fetchall() == [("wnba|prizepicks|o1|14.5", "ok")]


# ---------------------------------------------------------------- member board: no current line clipped by the row / byte caps

def test_member_board_keeps_every_current_line_past_2000(tmp_path):
    """Live CBB: PrizePicks 944 + Underdog 1,224 = 2,168 current lines; the snapshot held exactly 2,000 (over_row_cap)."""
    M.clock()
    offers = [M.offer("cbb", oid=f"c{i}", line=10.5 + i % 9, start=M.START + timedelta(minutes=i % 300)) for i in range(2168)]
    M.offers_file(tmp_path, "cbb", offers)
    doc = member.build(tmp_path, "cbb", env={})
    assert len(doc["rows"]) == 2168 and "over_row_cap" not in doc["counts"] and "over_byte_cap" not in doc["counts"]


def test_fully_joined_large_board_fits_the_byte_bound(tmp_path):
    """Every CBB line WITH an estimate (20-game history each, ~4.9 KB a row): the old 8 MiB bound dropped ~550 of 2,168
    (over_byte_cap); 12 MiB keeps all of them and stays under the web's 16 MiB response bound."""
    import workspace_sports
    M.clock()
    offers = [M.offer("cbb", oid=f"j{i}", line=10.5 + i % 9, start=M.START + timedelta(minutes=i % 300)) for i in range(2168)]
    M.offers_file(tmp_path, "cbb", offers)
    con = fc._connect(tmp_path / fc.DB_NAME)
    with con:
        for o in offers:
            r = M.receipt(o, inputs_hash="h-" + o["offer_id"])
            r["inputs"] = [{"event_id": f"cbb:espn:H{i}-{o['offer_id']}", "scope": "full_game",
                            "start": iso(M.NOW - timedelta(days=i + 1)), "known_at": iso(M.NOW - timedelta(days=i)),
                            "value": 10 + i, "exposure": 30, "used_for": ["rate"], "mode": None} for i in range(20)]
            con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("nsf-" + f"{len(o['offer_id']):02d}{o['offer_id']}".ljust(32, "0")[:32], r["version"], r["sport"],
                         r["platform"], r["offer_id"], r["event_id"], r["player_id"], r["market"], r["period"], r["line"],
                         r["forecast_at"], r["start_at"], r["inputs_hash"], r["status"], json.dumps(r, sort_keys=True)))
    con.close()
    doc = member.build(tmp_path, "cbb", env={})
    size = len(member._canon(doc).encode())
    assert len(M.joined(doc)) == 2168 and "over_byte_cap" not in doc["counts"]
    assert 8 * 1024 * 1024 < size <= member.MAX_BYTES < workspace_sports.RESP_MAX


def test_web_row_bound_follows_the_member_bound():
    import workspace_newsports as wn
    import workspace_sports
    assert wn.MAX_ROWS == member.MAX_ROWS == workspace_sports.MAX_RECORDS


# ---------------------------------------------------------------- Underdog Valorant: Kills on Maps 1+2+3 is the exact maps1_3 stat

def test_underdog_valorant_kills_on_maps_1_2_3_maps_to_the_modelled_maps1_3_period():
    """Live 2026-12-12: all 10 UD Valorant lines were kills_on_maps_1_2_3|Game|Game -> unsupported_market_period, 0 rows. Same
    exact stat / period as PrizePicks 'MAPS 1-3 Kills' (offers.period): modelled per map over maps 1-3, conditional on every
    scoped map played; Underdog voids a pick whose stated map is not played."""
    import workspace_newsports as wn
    body = json.loads((FIX / "ud_val_real_1211.json").read_text(encoding="utf-8"))
    body["over_under_lines"][0]["over_under"]["appearance_stat"]["stat"] = "kills_on_maps_1_2_3"
    out = underdog.parse(body, "valorant", "2026-12-11T10:00:00+00:00")
    (row,) = out["offers"]
    assert (row["stat"], row["scope"]) == ("kills", "maps1_3") and not out["excluded"]
    assert settle.positions("maps1_3") == (1, 2, 3) and member.coverage("valorant", "kills", "maps1_3") == "no_forecast"
    assert fc.exposure_field("valorant", "kills") == ("rounds", "rounds") and wn.period_label("maps1_3") == "Maps 1-3"
    assert settle.RULES["underdog"]["scoped_map_not_played"]["outcome"] == settle.VOID
    # the made-up name stays unsupported (no near match)
    body["over_under_lines"][0]["over_under"]["appearance_stat"]["stat"] = "kills_on_maps_1_3"
    assert not underdog.parse(body, "valorant", "2026-12-11T10:00:00+00:00")["offers"]


# ---------------------------------------------------------------- the read-only reason table

def test_coverage_audit_buckets_every_current_offer(tmp_path):
    M.clock()
    j = M.offer("wnba", oid="j1")                                              # joins
    r = M.offer("wnba", oid="r1")                                              # refused: too little history
    q = M.offer("wnba", oid="q1", line=15.5)                                   # receipt only for an older line
    x = M.offer("wnba", oid="x1", stat="fantasy_score")                        # stat the model has no exact form for
    u = M.offer("wnba", oid="u1")                                              # no receipt, no identity proof
    M.offers_file(tmp_path, "wnba", [j, r, q, x, u])
    M.put(tmp_path, M.receipt(j))
    M.put(tmp_path, M.receipt(r, status="insufficient_history", outcome_probs=None, projection=None))
    M.put(tmp_path, M.receipt(dict(q, line=14.5, revision="older")))
    def files():                 # a WAL reader's -shm / -wal side files are SQLite's own, every other byte must stay the same
        return {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and not p.name.endswith(("-shm", "-wal"))}
    before = files()
    out = coverage_audit.audit(tmp_path, "wnba")
    assert out["offers"] == 5 and out["buckets"] == {
        "joined": 1, "refused:insufficient_history": 1, "join_failed:older_quote_only": 1,
        "refused:stat_not_modelled": 1, "refused:identity:unverified_player_event_team": 1}
    assert files() == before                                                   # read only: nothing created or changed

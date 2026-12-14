"""nop-1 (sports/model/nop1.py): NFL opportunity research control, protocol nfl-opportunity-nop1-1214-v1.

Fixtures only: the packaged ds-1 history, a small pgn-1 file built here, stub offers. The fixture game (Nov 2 2026) is
before the Dec 14 registration, so the recorder tests run with a TEST registration time; the real constants and the
pre-registration refusal are tested with the real values. No forecast_league world is built (kept fast)."""
import gzip
import hashlib
import inspect
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from sports.model import fwdrec, nop1, rvs2

ROOT = Path(__file__).resolve().parents[2]
ART = Path(nop1.__file__).parent / "artifacts"
EV, GAME, START = "nfl:espn:401873036", "2026_08_CHI_SEA", "2026-11-03T01:15:00Z"
AT, CLOCK, SEEN = "2026-11-02T20:00:00Z", "2026-11-02T20:00:07Z", "2026-11-02T18:00:00Z"
SWIFT, MONANGAI, WILLIAMS, BURDEN, ODUNZE = "4259545", "4608686", "4431611", "4685278", "4431299"
TEST_REG = "2026-01-01T00:00:00Z"
OUT = {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-11-08", "espn_date": "2026-11-02T19:00Z"}
SIDES = (SimpleNamespace(side="over", offered=True, price=None, price_format=None, multiplier=None),
         SimpleNamespace(side="under", offered=True, price=None, price_format=None, multiplier=None))
OFFERS = ((BURDEN, "targets", 5.5), (ODUNZE, "targets", 6.5), (WILLIAMS, "pass_att", 32.5), (WILLIAMS, "pass_cmp", 20.5),
          (WILLIAMS, "pass_td", 1.5), (WILLIAMS, "pass_int", 0.5), (WILLIAMS, "pass_rush_yds", 255.5),
          (MONANGAI, "rush_rec_yds", 55.5), (BURDEN, "rush_rec_yds", 60.5), (BURDEN, "rec", 4.5))


@pytest.fixture(scope="module")
def hist(tmp_path_factory):
    gz = ART / "history_ds1_2026-10-23.db.gz"
    if not gz.exists():
        pytest.skip("packaged history not present")
    db = tmp_path_factory.mktemp("nop1_hist") / "h.db"
    with gzip.open(gz, "rb") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return db


def _ro(db):
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)


@pytest.fixture(scope="module")
def world(hist):
    con = _ro(hist)
    inp = nop1.Inputs(con, "2025-09-01T00:00:00Z")
    gsis = {str(e): g for g, e in con.execute("SELECT gsis_id, espn_id FROM nfl_ids WHERE espn_id IS NOT NULL")}
    con.close()
    art = nop1.load()
    return inp, gsis, art


def _news(path, rows, reads):
    import pregame_news as pgn
    con = pgn.connect(path)
    for eid, at, payload in rows:
        con.execute("INSERT INTO news (sport, league, kind, scope, subject, event, observed_at, start_at, source, "
                    "content_hash, payload, version) VALUES ('sports','nfl','injury','league:nfl',?,'',?,NULL,'test',"
                    "'h',?,'pgn-1')", (f"nfl:player:espn:{eid}", at, json.dumps(payload)))
    for at in reads:
        con.execute("INSERT OR REPLACE INTO current VALUES ('sports','injury','league:nfl',?, '', 'h', 0, ?, ?)",
                    (f"read:{at}", at, at))
    con.commit()
    con.close()
    return path


@pytest.fixture(scope="module")
def news(tmp_path_factory):
    return _news(tmp_path_factory.mktemp("nop1_news") / "pgn.db", [(ODUNZE, "2026-11-02T19:30:00Z", OUT)],
                 ("2026-11-02T19:00:00Z",))


@pytest.fixture(scope="module")
def stale(tmp_path_factory):                              # the only report read is 3 days old
    return _news(tmp_path_factory.mktemp("nop1_stale") / "pgn.db", [(ODUNZE, "2026-10-30T19:30:00Z", OUT)],
                 ("2026-10-30T19:00:00Z",))


def _fc(world, who, market, news_db=None, at=AT, line=None, inp=None):
    base, gsis, art = world
    inp = inp or base
    inp.memo.clear()
    ncon = sqlite3.connect(news_db) if news_db else None
    try:
        fn = (lambda ids: fwdrec.read_availability(ncon, "nfl", at, EV, START, ids)) if ncon is not None else None
        return nop1.forecast(inp, art["_rvs2"]["params"], art["params"],
                             {"team": "CHI", "opp": "SEA", "home": 0, "player_id": gsis.get(who, who),
                              "start_utc": START}, at, market, line, fn)
    finally:
        if ncon is not None:
            ncon.close()


# ================================================================================================ protocol / artifact
def test_protocol_constant_is_the_file_hash_and_is_not_the_codex_series(tmp_path):
    p = json.loads(nop1.PROTOCOL_FILE.read_text(encoding="utf-8"))
    canon = json.dumps(p, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canon).hexdigest() == nop1.PROTOCOL == nop1.protocol_hash()
    assert p["series"] == nop1.PROTOCOL_ID == "nfl-opportunity-nop1-1214-v1" and p["release"] is False
    assert p["registered"] == nop1.REGISTRATION and sorted(p["markets"]) == sorted(nop1.MARKETS)
    assert p["research_control_rule"]["kind"] == nop1.KIND == "research_control"
    assert nop1.PROTOCOL != rvs2.PROTOCOL and nop1.PROTOCOL_ID != rvs2.PROTOCOL_ID
    for m in nop1.MARKETS:
        assert nop1.Recorder.protocol(m) == (nop1.PROTOCOL, nop1.REGISTRATION)
    assert nop1.protocol_ok() and nop1.Recorder.PREFIX == "nop1" and "nop1" not in fwdrec.COHORTS
    p["release"] = True
    bad = tmp_path / "p.json"
    bad.write_text(json.dumps(p), encoding="utf-8")
    assert not nop1.protocol_ok(bad) and not nop1.protocol_ok(tmp_path / "missing.json")
    # no nop-1 market has a published sm-1 forecast, and the sm-1 stats are not nop-1 markets
    assert nop1.sm1_markets() == {"pass_yds", "rush_yds", "rec_yds", "rush_att", "rec"}
    assert not set(nop1.MARKETS) & nop1.sm1_markets()


def test_artifact_is_frozen_fitted_after_registration_and_tamper_refuses(tmp_path):
    a = nop1.load()
    raw = json.loads(nop1.ARTIFACT.read_text(encoding="utf-8"))
    assert a["sha"] == raw["sha"] == nop1._sha(raw["params"])[:16] == "ba956117a98c7786"
    assert raw["cutoff"] == "2026-10-23T00:00:00Z" and raw["protocol"] == nop1.PROTOCOL
    assert raw["fitted_at"] > nop1.REGISTRATION and raw["requires"]["rvs2"] == rvs2.load()["sha"]
    assert "prop line and every market chance are never an input" in raw["source"]

    def variant(name, fn):
        b = json.loads(json.dumps(raw))
        fn(b)
        p = tmp_path / name
        p.write_text(json.dumps(b), encoding="utf-8")
        return nop1.load(p)
    assert variant("ok.json", lambda b: None)["sha"] == a["sha"]
    assert variant("lvl.json", lambda b: b["params"]["level"].update(targets=1.2)) is None
    assert variant("td.json", lambda b: b["params"]["td"].update(rz=0.5)) is None
    assert variant("early.json", lambda b: b.update(fitted_at="2026-12-14T16:00:00Z")) is None
    assert variant("proto.json", lambda b: b.update(protocol=rvs2.PROTOCOL)) is None
    assert variant("req.json", lambda b: b["requires"].update(rvs2="0" * 16)) is None
    assert nop1.load(tmp_path / "missing.json") is None
    r = json.loads(rvs2.ARTIFACT.read_text(encoding="utf-8"))
    r["params"]["level"]["rec"] += 0.01
    (tmp_path / "rvs2.json").write_text(json.dumps(r), encoding="utf-8")
    assert nop1.load(rvs2_path=tmp_path / "rvs2.json") is None          # the rvs-2 it was fitted on must verify


_PROBE = r"""
import hashlib, json, sqlite3, sys
from pathlib import Path
hist, with_nop = sys.argv[1], sys.argv[2] == "1"
if with_nop:
    from sports.model import nop1
from sports.model import rvs1, rvs2, fwdrec, dists
con = sqlite3.connect(Path(hist).resolve().as_uri() + "?mode=ro", uri=True)
gsis = {str(e): g for g, e in con.execute("SELECT gsis_id, espn_id FROM nfl_ids WHERE espn_id IS NOT NULL")}
if with_nop:
    inp = nop1.Inputs(con, "2026-08-01T00:00:00Z")
    a = nop1.load()
    for who, m in (("4685278", "targets"), ("4431611", "pass_td"), ("4608686", "rush_rec_yds")):
        nop1.forecast(inp, a["_rvs2"]["params"], a["params"], {"team": "CHI", "opp": "SEA", "home": 0,
                      "player_id": gsis[who], "start_utc": "2026-11-03T01:15:00Z"}, "2026-11-02T20:00:00Z", m)
bx = rvs2.Boxes(con, "2026-08-01T00:00:00Z")
rp = rvs2.load()["params"]
out = {}
for who, m in (("4685278", "rec"), ("4685278", "rec_yds"), ("4431611", "pass_yds"), ("4608686", "rush_att")):
    r = rvs2.forecast(bx, rp, {"team": "CHI", "opp": "SEA", "home": 0, "player_id": gsis[who],
                               "start_utc": "2026-11-03T01:15:00Z"}, "2026-11-02T20:00:00Z", m)
    out[who + m] = [r["ok"], r.get("mean"), [float(x) for x in r["pmf"]], r["flags"], r["components"]]
r1 = rvs1.load()
out["rvs1"] = [r1["sha"], rvs1.allocate({"a": .5, "b": .3}, .9, "a", {"b"}, r1["params"]),
               [float(x) for x in rvs1.pmf_of(14.2, r1["params"]["alpha"])[0]]]
art = Path(rvs2.__file__).parent / "artifacts"
out["files"] = {n: hashlib.sha256((art / n).read_bytes()).hexdigest() for n in ("sm1_nfl.json", "rvs1_nfl.json",
                                                                                "rvs2_nfl.json")}
out["shared"] = [sorted(dists.SUPPORT.items()), sorted(fwdrec.COHORTS.items()), list(rvs2.MARKETS),
                 list(rvs2.Recorder.MARKETS), fwdrec.MAX_ROWS_PER_RUN, rvs2.Recorder.PROTOCOLS, rvs1.PROTOCOL]
sm1 = [k for k in sys.modules if k in ("sports.model.forward", "sports.model.model", "sports.model.featurize",
                                       "sports.model.study", "sports.model.market", "sports.model.cal",
                                       "sports.model.chance_cal", "sports.store", "sports.snapshots")]
print(json.dumps({"digest": hashlib.sha256(json.dumps(out, sort_keys=True, default=float).encode()).hexdigest(),
                  "sm1_modules": sm1}))
"""


def test_importing_and_running_nop1_leaves_sm1_rvs1_rvs2_outputs_byte_identical(hist):
    got = []
    for flag in ("0", "1"):
        r = subprocess.run([sys.executable, "-c", _PROBE, str(hist), flag], cwd=ROOT, capture_output=True, text=True,
                           env={**__import__("os").environ, "PYTHONHASHSEED": "0"})
        assert r.returncode == 0, r.stderr[-2000:]
        got.append(json.loads(r.stdout.strip().splitlines()[-1]))
    assert got[0]["digest"] == got[1]["digest"]              # rvs-1 / rvs-2 forecasts, artifacts, shared constants
    assert got[1]["sm1_modules"] == []                       # nop-1 never loads the sm-1 / store / board modules
    src = inspect.getsource(nop1)
    for bad in ("rvs1", "import forward", "from . import market", "import cal", "chance_cal", "import store",
                "fwd_pending VALUES", "fwd_results VALUES", "dists.SUPPORT["):
        assert bad not in src, bad
    for fn in (nop1.forecast, nop1._targets, nop1._qb, nop1._combo, nop1.Recorder._candidate):
        assert not {"o", "offer", "quote", "quotes", "prop_line", "base"} & set(inspect.signature(fn).parameters)


# ======================================================================================================== forecasts
def test_every_market_gives_a_proper_distribution_on_rvs2_parts(world):
    inp, gsis, art = world
    for who, m in ((BURDEN, "targets"), (WILLIAMS, "pass_att"), (WILLIAMS, "pass_cmp"), (WILLIAMS, "pass_td"),
                   (WILLIAMS, "pass_int"), (MONANGAI, "rush_rec_yds"), (WILLIAMS, "pass_rush_yds")):
        r = _fc(world, who, m)
        assert r["ok"], (m, r.get("reason"))
        lo, hi = nop1.SUPPORT[m]
        assert len(r["pmf"]) == hi - lo + 1 and abs(r["pmf"].sum() - 1) < 1e-9 and (r["pmf"] >= 0).all()
        assert r["lo"] == lo and r["mean"] == pytest.approx(r["model_mean"], rel=0.03, abs=0.05)
        assert "availability_unknown" in r["flags"] and "line_missing" in r["flags"]
        assert r["box_known_at"] <= AT
    inp.memo.clear()
    rp = art["_rvs2"]["params"]
    row = {"team": "CHI", "opp": "SEA", "home": 0, "player_id": gsis[BURDEN], "start_utc": START}
    rec = rvs2.forecast(inp.bx, rp, row, AT, "rec")
    t = _fc(world, BURDEN, "targets")
    assert t["raw"] == pytest.approx(rec["components"]["efficiency"]["expected_targets"])     # rvs-2's own targets
    qrow = dict(row, player_id=gsis[WILLIAMS])
    py = rvs2.forecast(inp.bx, rp, qrow, AT, "pass_yds")
    a = py["components"]["efficiency"]["team_pass_att"]
    att, cmp_, td = (_fc(world, WILLIAMS, m) for m in ("pass_att", "pass_cmp", "pass_td"))
    assert att["raw"] == pytest.approx(a) and 0.5 * a < cmp_["raw"] < 0.8 * a
    rz = td["components"]["red_zone"]
    assert rz["expected_rz_targets"] + rz["expected_other_attempts"] == pytest.approx(a)
    assert td["raw"] == pytest.approx(rz["expected_rz_targets"] * rz["td_per_rz_target"]
                                      + rz["expected_other_attempts"] * rz["td_per_other_attempt"])
    assert rz["td_per_rz_target"] > 10 * rz["td_per_other_attempt"] > 0
    combo = _fc(world, MONANGAI, "rush_rec_yds")
    parts = combo["components"]["sum"]["parts"]
    ry = rvs2.forecast(inp.bx, rp, dict(row, player_id=gsis[MONANGAI]), AT, "rec_yds")
    assert parts[0] == pytest.approx(ry["model_mean"]) and combo["raw"] == pytest.approx(sum(parts)) and parts[1] > 0
    d = art["params"]["dispersion"]["rush_rec_yds"]
    assert d["family"] == "normal" and d["sd0"] > 0        # sd fitted on the residual of the sum
    # game script only from a game line; a favourite throws less
    fav = _fc(world, WILLIAMS, "pass_att", line={"team_spread": -7.0, "implied_total": 27.0})
    dog = _fc(world, WILLIAMS, "pass_att", line={"team_spread": 7.0, "implied_total": 17.0})
    assert "line_missing" not in fav["flags"] and fav["model_mean"] != dog["model_mean"]


def test_availability_counts_only_rows_observed_at_or_before_the_forecast(world, news):
    before = _fc(world, BURDEN, "targets", news, "2026-11-02T19:29:59Z")
    after = _fc(world, BURDEN, "targets", news)
    sb, sa = before["components"]["share"], after["components"]["share"]
    assert sb["basis"] == sa["basis"] == "rotation_state_known" and sb["teammates_out"] == []
    assert [o["name"] for o in sa["teammates_out"]] == ["Rome Odunze"]
    assert sa["teammates_out"][0]["observed_at"] == "2026-11-02T19:30:00Z" <= AT
    assert after["model_mean"] > before["model_mean"] and "availability_unknown" not in after["flags"]
    assert after["components"]["mean"]["teammate_component"] > 0 == before["components"]["mean"]["teammate_component"]
    assert after["availability_observed_at"] == "2026-11-02T19:30:00Z"
    assert _fc(world, ODUNZE, "targets", news)["reason"] == "target_ruled_out"
    assert _fc(world, ODUNZE, "targets", news, "2026-11-02T19:29:59Z")["ok"]


def test_unknown_or_stale_report_is_never_read_as_healthy(world, news, stale):
    none = _fc(world, BURDEN, "targets")
    old = _fc(world, BURDEN, "targets", stale)
    known = _fc(world, BURDEN, "targets", news, "2026-11-02T19:29:59Z")
    for r in (none, old):
        s = r["components"]["share"]
        assert "availability_unknown" in r["flags"] and s["availability"]["state"] == "unknown"
        assert s["basis"] == "own_appearances_unconditional" and s["redistribution"] is None and s["teammates_out"] == []
    assert old["components"]["share"]["availability"]["why"] == "report_stale"
    assert none["components"]["share"]["availability"]["why"] == "no_availability_source"
    assert "availability_unknown" not in known["flags"]
    assert known["components"]["share"]["basis"] == "rotation_state_known"     # only a fresh read is a known state
    # the stale Out row neither redistributes nor rules the target out as if it were current knowledge
    assert old["model_mean"] == pytest.approx(none["model_mean"])
    q = _fc(world, WILLIAMS, "pass_att", stale)
    assert q["ok"] and "availability_unknown" in q["flags"]


def test_redistribution_conserves_team_targets(world, news):
    inp, gsis, art = world
    before = _fc(world, BURDEN, "targets", news, "2026-11-02T19:29:59Z")
    after = _fc(world, BURDEN, "targets", news)
    tv_b, tv_a = before["components"]["team_volume"], after["components"]["team_volume"]
    assert tv_a["targets"] == pytest.approx(tv_b["targets"]) and tv_a["pass_att"] == pytest.approx(tv_b["pass_att"])
    rd = after["components"]["share"]["redistribution"]
    T = tv_a["targets"]
    assert rd["vacated"] > 0
    assert sum(rd["remaining_after"].values()) + rd["unassigned"] == pytest.approx(rd["budget"])
    assert T * sum(rd["remaining_after"].values()) + T * rd["unassigned"] == pytest.approx(T * rd["budget"])
    assert after["raw"] == pytest.approx(T * rd["remaining_after"][gsis[BURDEN]])      # nop-1 adds no targets
    assert sum(rd["remaining_after"].values()) <= rd["budget"] + 1e-9 and gsis[ODUNZE] not in rd["remaining_after"]
    # every remaining rotation receiver's nop-1 targets is its rvs-2 share of the same team total
    seen = 0.0
    for pid, share in rd["remaining_after"].items():
        r = _fc(world, pid, "targets", news)
        if r["ok"]:
            assert r["raw"] == pytest.approx(T * share)
            seen += r["raw"]
    assert seen <= T * rd["budget"] + 1e-6


def test_abstentions_carry_a_reason_and_never_a_value(world, news, monkeypatch):
    inp, gsis, art = world
    cases = {(WILLIAMS, "targets"): "not_a_receiver", (BURDEN, "pass_att"): "not_a_quarterback",
             (BURDEN, "pass_td"): "not_a_quarterback", (BURDEN, "rush_rec_yds"): "rush_component:not_a_rusher",
             ("00-0000000", "targets"): "player_history_short", ("00-0000000", "pass_rush_yds"):
             "pass_yds_component:player_history_short"}
    for (who, m), why in cases.items():
        r = _fc(world, who, m)
        assert r["ok"] is False and r["reason"] == why and "pmf" not in r and "mean" not in r, (who, m, r["reason"])
    assert _fc(world, ODUNZE, "targets", news)["reason"] == "target_ruled_out"
    assert _fc(world, BURDEN, "targets", at="2025-09-01T00:00:00Z")["reason"] in ("player_history_short",
                                                                                   "team_history_short")
    assert _fc(world, WILLIAMS, "nope")["reason"] == "market_not_covered"
    # a missing red-zone count or passing column is unknown, never zero
    wid = gsis[WILLIAMS]
    last = inp.bx.prior("CHI", fwdrec._ts(START), fwdrec._ts(AT), 1, 400)[0]["game_id"]
    monkeypatch.setitem(inp.rz, (last, "CHI"), None)
    assert _fc(world, WILLIAMS, "pass_td")["reason"] == "red_zone_history_missing"
    assert _fc(world, WILLIAMS, "pass_att")["ok"]
    monkeypatch.setitem(inp.qb, (last, wid), (None, None, None))
    assert _fc(world, WILLIAMS, "pass_cmp")["reason"] == "passing_history_missing"
    assert _fc(world, WILLIAMS, "pass_int")["reason"] == "passing_history_missing"
    # a backup quarterback is not the confirmed starter
    backup = next((p["player_id"] for g in inp.bx.team["CHI"] for p in inp.bx.players.get((g["game_id"], "CHI"), ())
                   if p["pos"] == "QB" and p["player_id"] != wid and p["appeared"]), None)
    if backup:
        assert _fc(world, backup, "pass_att")["reason"] in ("qb_starter_unconfirmed", "player_history_short")


# ========================================================================================================= recorder
class _Guard:
    """An offer whose line / sides may not be read while a candidate is being computed."""
    active = False

    def __init__(self, i, pid, stat, line, platform):
        self.platform, self.event_id, self.player_id = platform, EV, f"nfl:player:espn:{pid}"
        self.offer_id, self.stat, self.scope = f"{platform}:{i}", stat, "full_game"
        self._line, self.variant, self.promotional = line, "standard", False
        self.source_stat, self.source_updated_at = stat, None

    @property
    def line(self):
        assert not _Guard.active, "the prop line was read inside the candidate"
        return self._line

    @property
    def sides(self):
        assert not _Guard.active, "the quote was read inside the candidate"
        return SIDES


def _call(tmp_path, monkeypatch, world, hist, news, clock=CLOCK, reg=TEST_REG, offers=OFFERS, on="1", at=AT):
    """Calls nop1.record exactly as the hook plan does: (scon, hcon, forecast_at, offers, up, idmap, events, log)."""
    _, gsis, _ = world
    monkeypatch.setenv("SPORTS_SHADOW_NOP1", on)
    monkeypatch.setenv("SPORTS_NEWS_DB", str(news))
    monkeypatch.setattr(fwdrec, "_now", lambda: clock)
    if reg:
        monkeypatch.setattr(nop1.Recorder, "PROTOCOLS", {"*": {"id": nop1.PROTOCOL_ID, "hash": nop1.PROTOCOL,
                                                                "registration": reg}})
    real = nop1.Recorder._candidate

    def guarded(self, market, urow, start, event_id):
        _Guard.active = True
        try:
            return real(self, market, urow, start, event_id)
        finally:
            _Guard.active = False
    monkeypatch.setattr(nop1.Recorder, "_candidate", guarded)
    scon = sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT PRIMARY KEY, revision INTEGER, observed_at TEXT)")
    items, up, idmap = [], {}, {}
    for i, (pid, stat, line) in enumerate(offers):
        o = _Guard(i, pid, stat, line, "prizepicks" if i % 2 else "underdog")
        scon.execute("INSERT INTO records VALUES (?,?,?)", (f"offer:{i}", 1, SEEN))
        items.append((f"offer:{i}", o))
        if pid in gsis:
            idmap[(EV, o.player_id)] = gsis[pid]
            up[gsis[pid]] = {"game_id": GAME, "player_id": gsis[pid], "team": "CHI", "opp": "SEA", "home": 0,
                             "start_utc": START, "position": ""}
    hcon, logs = _ro(hist), []
    try:
        out = nop1.record(scon, hcon, at, items, list(up.values()), idmap, {EV: SimpleNamespace(start_utc=START)},
                          log=logs.append, path=tmp_path / "shadow.db")
    finally:
        hcon.close()
        scon.close()
    return out, logs, tmp_path / "shadow.db"


def _rows(db):
    con = sqlite3.connect(db)
    rows = [(json.loads(a), json.loads(b)) for a, b in con.execute(
        "SELECT r.row_json, d.detail_json FROM nop1_rows r JOIN nop1_detail d ON d.detail_sha = r.detail_sha "
        "ORDER BY r.issued, r.batch_id, r.seq")]
    seals = con.execute("SELECT batch_id, protocol, registered, sealed, digest, n, stat, version FROM nop1_seals "
                        "ORDER BY sealed, batch_id").fetchall()
    other = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("fwd_pending", "fwd_results",
                                                                               "nop1_pending")}
    tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    con.close()
    return rows, seals, other, tables


def test_the_hook_entry_point_records_research_control_rows_without_a_baseline_or_receipt_shape(
        tmp_path, monkeypatch, world, hist, news):
    out, logs, db = _call(tmp_path, monkeypatch, world, hist, news)
    assert "error" not in out and out["errors"] == 0, out
    assert out["kind"] == "research_control" and out["model_version"] == "nop-1"
    # 9 nop-1 offers (the sm-1 stat `rec` is not a nop-1 market and is ignored): 7 forecasts, 2 abstentions
    assert out["written"] == 7 and out["abstained"] == {"target_ruled_out": 1, "rush_component:not_a_rusher": 1}
    assert out["baseline_published"] == 0 and out["unmapped_player"] == 0 and out["pre_registration"] == 0
    assert set(out["steps_s"]) == {"prepare_s", "forecast_s", "read_s", "write_s"}
    rows, seals, other, tables = _rows(db)
    assert len(rows) == 9 and {r["stat"] for r, _ in rows} == set(nop1.MARKETS)
    assert other == {"fwd_pending": 0, "fwd_results": 0, "nop1_pending": 9}      # never the shared settlement queue
    assert not [t for t in tables if t.startswith(("rvs", "nmr"))]
    for row, detail in rows:
        assert row["kind"] == "research_control" and row["sm1_forecast_published"] is False
        assert row["comparison"] == "candidate_vs_offered_line"
        assert not set(row) & set(nop1.NO_BASELINE_KEYS)                         # absent, not null
        assert not [k for k in row if "baseline" in k or "display" in k or "shown" in k or "grade" in k
                    or "stake" in k or "unit" in k]
        assert row["protocol"] == nop1.PROTOCOL and row["protocol_id"] == nop1.PROTOCOL_ID
        assert row["protocol"] != rvs2.PROTOCOL and row["registration"] == TEST_REG
        assert row["issued"] == CLOCK and row["known"] <= row["issued"] < row["start"] == row["lock"] == START
        assert row["candidate_version"].startswith(f"nop-1:{nop1.load()['sha']}+rvs-2:{rvs2.load()['sha']}")
        assert "non_production" in row["flags"] and row["environment"] == "non_production"
        assert row["sides_offered"] == ["over", "under"] and row["first_observation"] is True
        if row["candidate"] is None:
            assert row["missing"] and "raw_candidate_over" not in row and "pmf" not in detail
        else:
            assert 0 <= row["raw_candidate_over"] <= 1 and "missing" not in row
            assert abs(sum(detail["pmf"]) - 1) < 1e-6
            assert (row["stat"] in nop1.COMBOS) == ("nry-1@" in row["candidate_version"])
    # the contract's required receipt fields are missing, and the kit's review export does not know the cohort
    for need in ("baseline", "baseline_at", "version"):
        assert all(need not in r for r, _ in rows)
    with pytest.raises(ValueError):
        fwdrec.export("nop1", TEST_REG, path=db, for_review=True)
    with pytest.raises(ValueError):
        fwdrec.export_results("nop1", TEST_REG, path=db)
    # seals: one batch per market, digest recomputable, marked research_control, one log line without identities
    assert len(seals) == 7 and all(s[1] == nop1.PROTOCOL and s[7] == "research_control" for s in seals)
    by = {}
    for r, _ in rows:
        by.setdefault(r["stat"], []).append(r)
    for b, proto, registered, sealed, dg, n, st, _ in seals:
        assert dg == fwdrec.digest({"kind": "research_control", "registered": registered, "sealed": sealed,
                                    "forecasts": by[st]}) and n == len(by[st])
    assert sorted(x["nop1_seal"] for x in logs) == sorted(s[0] for s in seals)
    assert all("player" not in json.dumps(x) and x["kind"] == "research_control" for x in logs)
    ex = nop1.export("2026-01-01T00:00:00Z", path=db)
    assert ex["batches"] == [] and ex["contract_receipt"] is False and ex["member_result"] is False   # test reg != real
    # a second identical run stores nothing new
    out2, _, _ = _call(tmp_path, monkeypatch, world, hist, news, clock="2026-11-02T20:30:07Z")
    assert out2["written"] == 0 and out2["unchanged"] == 9 and len(_rows(db)[0]) == 9
    con = sqlite3.connect(db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE nop1_rows SET line = 1")
    con.close()


def test_switch_off_registration_and_baseline_refusals(tmp_path, monkeypatch, world, hist, news):
    monkeypatch.delenv("SPORTS_SHADOW_NOP1", raising=False)
    assert nop1.enabled() is False and nop1.Recorder.enabled() is False
    off, _, db = _call(tmp_path / "off", monkeypatch, world, hist, news, on="0")
    assert off is None and not db.exists()
    monkeypatch.undo()
    # the real constants: the fixture clock (Nov 2) is before the Dec 14 registration -> every row refused
    real, _, db = _call(tmp_path / "real", monkeypatch, world, hist, news, reg=None)
    assert real["pre_registration"] == 9 and real["written"] == 0 and real["sealed_batches"] == 0, real
    assert not real["abstained"] and _rows(db)[0] == []
    # an unregistered protocol never writes either
    monkeypatch.setattr(nop1.Recorder, "PROTOCOLS", {"*": {"id": "x", "hash": None, "registration": None}})
    unreg, _, db = _call(tmp_path / "unreg", monkeypatch, world, hist, news, reg=None)
    assert unreg["pre_registration"] == 9 and _rows(db)[0] == []
    # a changed protocol file or artifact: nothing recorded
    monkeypatch.setattr(nop1, "PROTOCOL_FILE", tmp_path / "missing.json")
    assert _call(tmp_path / "pf", monkeypatch, world, hist, news)[0]["error"] == "protocol_file_mismatch"
    monkeypatch.undo()
    monkeypatch.setattr(nop1, "ARTIFACT", tmp_path / "missing.json")
    assert _call(tmp_path / "af", monkeypatch, world, hist, news)[0]["error"] == "artifact_unverified"
    monkeypatch.undo()
    # a market with a published sm-1 forecast is refused, never recorded as a research control
    monkeypatch.setattr(nop1, "sm1_markets", lambda path=None: frozenset({"rec", "targets"}))
    pub, _, db = _call(tmp_path / "pub", monkeypatch, world, hist, news)
    assert pub["baseline_published"] == 2 and "targets" not in {r["stat"] for r, _ in _rows(db)[0]}
    monkeypatch.undo()
    monkeypatch.setattr(nop1, "sm1_markets", lambda path=None: None)
    assert _call(tmp_path / "nob", monkeypatch, world, hist, news)[0]["error"] == "baseline_check_unavailable"
    monkeypatch.undo()
    # a started game, an unmapped player, a disabled nry-1, and an error in a candidate
    late, _, db = _call(tmp_path / "late", monkeypatch, world, hist, news, clock="2026-11-03T01:15:00Z")
    assert late["not_pregame"] == 9 and _rows(db)[0] == []
    un, _, _ = _call(tmp_path / "un", monkeypatch, world, hist, news, offers=(("999999999", "targets", 4.5),))
    assert un["unmapped_player"] == 1 and un["written"] == 0
    monkeypatch.setattr(_Guard, "availability", "suspended", raising=False)
    sus, _, _ = _call(tmp_path / "sus", monkeypatch, world, hist, news)
    assert sus["offer_not_open"] == 9 and sus["written"] == 0 and sus["sealed_batches"] == 0
    monkeypatch.undo()
    monkeypatch.setenv("SPORTS_SHADOW_NRY1", "0")
    ny, _, _ = _call(tmp_path / "ny", monkeypatch, world, hist, news)
    assert ny["abstained"]["rush_efficiency_disabled"] == 3 and ny["written"] == 5
    monkeypatch.undo()
    monkeypatch.setattr(nop1, "forecast", lambda *a, **k: 1 / 0)
    boom, _, _ = _call(tmp_path / "boom", monkeypatch, world, hist, news)
    assert boom["written"] == 0 and boom["abstained"] == {"error:ZeroDivisionError": 9} and boom["errors"] == 9


def test_caps(tmp_path, monkeypatch, world, hist, news):
    monkeypatch.setattr(fwdrec, "MAX_ROWS_PER_RUN", 1)
    many = ((BURDEN, "targets", 4.5), (BURDEN, "targets", 5.5), (BURDEN, "targets", 6.5))
    out, _, db = _call(tmp_path / "run", monkeypatch, world, hist, news, offers=many)
    assert out["run_capped"] == 2 and out["written"] == 1 and len(_rows(db)[0]) == 1
    monkeypatch.undo()
    monkeypatch.setenv("SPORTS_NOP1_MAX_ROWS", "2")
    out, _, db = _call(tmp_path / "rows", monkeypatch, world, hist, news, offers=many)
    assert out["cap_skipped"] == 3 and out["written"] == 0 and _rows(db)[0] == []
    monkeypatch.setenv("SPORTS_NOP1_MAX_ROWS", "3")
    monkeypatch.setenv("SPORTS_NOP1_MAX_MB", "0")
    out, _, db = _call(tmp_path / "mb", monkeypatch, world, hist, news, offers=many)
    assert out["cap_skipped"] == 3 and _rows(db)[0] == []
    assert nop1.MAX_ROWS == 200000 and nop1.MAX_MB == 200
    # a locked / unreadable file never raises
    bad = tmp_path / "dir.db"
    bad.mkdir()
    monkeypatch.setenv("SPORTS_SHADOW_NOP1", "1")
    rec = nop1.Recorder(None, None, AT, path=bad, art=nop1.load())
    assert rec.con is None and rec.market("targets", [("x", None, {}, None, None)], {}) == 0
    assert rec.close()["errors"] == 1


def test_settlement_goes_to_its_own_table_and_is_never_a_member_result(tmp_path, monkeypatch, world, hist, news):
    out, _, db = _call(tmp_path, monkeypatch, world, hist, news)
    assert out["written"] == 7
    facts = {"status": "final", "start_utc": START, "final_at": "2026-11-03T04:30:00Z",
             "not_started": {"seen_at": "2026-11-02T20:10:00Z", "record_id": "ev1", "observed_at": SEEN,
                             "status": "scheduled", "start_utc": START},
             "first_live": {"observed_at": "2026-11-03T01:20:00Z", "record_id": "ev2", "status": "in_progress"}}
    actual = {"targets": 6.0, "pass_att": 30.0, "pass_cmp": 21.0, "pass_td": 2.0, "pass_int": 0.0,
              "rush_rec_yds": 60.5, "pass_rush_yds": 240.0}
    monkeypatch.setattr(fwdrec, "_event_facts", lambda scon, event: facts)
    monkeypatch.setattr(fwdrec, "_stat_result", lambda scon, sport, event, player, stat: (
        ("void", None, "2026-11-03T05:00:00Z", [], "did_not_play") if player.endswith(ODUNZE) else
        ("played", actual[stat], "2026-11-03T05:00:00Z", [{"record_id": "s"}], None)))
    early = nop1.settle(None, now="2026-11-03T01:00:00Z", path=db)
    assert early["events"] == 0 and early["played"] == 0
    s = nop1.settle(None, now="2026-11-03T06:00:00Z", path=db)
    assert s["errors"] == 0 and s["played"] == 8 and s["void"] == 1 and s["timing_unresolved"] == 0, s
    rows, _, other, _ = _rows(db)
    assert other == {"fwd_pending": 0, "fwd_results": 0, "nop1_pending": 0}
    res = nop1.export_results("2026-11-03T00:00:00Z", path=db)
    assert res["kind"] == "research_control" and res["member_result"] is False and len(res["results"]) == 9
    for r in res["results"]:
        assert r["kind"] == "research_control" and not set(r) & set(nop1.NO_BASELINE_KEYS)
        assert not [k for k in r if "baseline" in k or "shown" in k or "unit" in k or "grade" in k]
        if r["status"] == "played":
            assert r["line_side_result"] == ("over" if r["actual"] > r["line"] else "under" if r["actual"] < r["line"]
                                             else "push")
    assert {r["line_side_result"] for r in res["results"] if r["stat"] == "rush_rec_yds"} == {"over", "push"}
    con = sqlite3.connect(db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM nop1_results")
    con.close()
    assert nop1.settle(None, now="2026-11-03T07:00:00Z", path=db)["events"] == 0
    assert len(_rows(db)[0]) == len(rows) == 9                                  # forecast rows never rewritten
    # an unverified kickoff is counted and left out of the default result export
    facts["not_started"]["seen_at"] = "2026-11-02T19:00:00Z"
    out2, _, db2 = _call(tmp_path / "t2", monkeypatch, world, hist, news)
    s2 = nop1.settle(None, now="2026-11-03T06:00:00Z", path=db2)
    assert s2["timing_unresolved"] == 9
    assert nop1.export_results("2026-11-03T00:00:00Z", path=db2)["results"] == []
    monkeypatch.setenv("SPORTS_SHADOW_NOP1", "0")
    assert nop1.settle(None, now="2026-11-03T08:00:00Z", path=db2)["enabled"] is False
    st = nop1.status(path=db2)
    assert st["kind"] == "research_control" and st["rows"] == 9 and st["display"] == "never" and st["protocol_ok"]

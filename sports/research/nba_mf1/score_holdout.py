"""Prospective holdout scorer for the NBA minutes-first track (PROTOCOL.md in this folder). Read-only.

It scores ONLY games that START AFTER REGISTERED_AT and no later than END_AT (REGISTERED_AT + 45 days), with inputs
captured PREGAME by nic-1 (SPORTS_NBA_INPUT_CAPTURE, sports/model/nba_capture.py). It refuses to run while
REGISTERED_AT is None and refuses any row whose game started at or before it.

Subcommands
  pull    --out DIR        read-only paged GET of /api/sports/admin/model/nba-capture (links, run markers, meta; 500
                           rows a page) and /api/sports/history?league=nba&id=<player> for every captured PROP player
                           (st1 bearer minted like snap_1128/nba/pull.py; never printed). A 404 is recorded per id;
                           timeouts / 5xx get 3 bounded attempts and are then recorded as errors. Never unbounded.
  seal    --data DIR --out FILE
                           freeze a pull into ONE deterministic gzip bundle; prints its sha256. Every later step reads
                           only a sealed bundle.
  freeze  --bundle FILE --fit-end ISO
                           fit MF-1's captured-input coefficients on games that started BEFORE fit-end (fixed rule,
                           PROTOCOL section 4) -> frozen_params.json beside the bundle; prints its sha256.
  status  --bundle FILE    capture health and COUNTS ONLY (never an outcome metric); works before registration.
  score   --bundle FILE --final [--rerun]
                           the ONE scoring look. The data cutoff is derived (PROTOCOL section 5), never chosen: the
                           first scheduled check (REGISTERED_AT + 7, 14, ... days, and END_AT) at which both minimums
                           are met, else END_AT. Refuses until that check + SETTLE_H has passed on the real clock and in
                           the bundle. Writes holdout_result.json and a receipt (bundle sha, scorer sha, result sha) to
                           RECEIPT_DIR. A second --final refuses unless --rerun with the SAME bundle, and then must
                           reproduce the receipt's result byte for byte.
  selftest                 the refusal rules (no network, no data).

Chances come from the FROZEN sm-1 PMF family (artifact 5ec8adf73a6dad18, vendored with sha256 checks) evaluated at each
model's mean; cal-mi-1 / N4 are not replayed; units are SIMULATED.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True

# ------------------------------------------------------------------------------------------- registration constants
REGISTERED_AT = None            # ISO UTC, set by the main session at registration (capture must be live first)
FROZEN_PARAMS_SHA = None        # sha256 of frozen_params.json written by `freeze`, set together with REGISTERED_AT
# ------------------------------------------------------------------------------------------- fixed before registration
CAPTURE_VERSION = "nic-1"
ARTIFACT_SHA = "5ec8adf73a6dad18"
B0_MODEL_VERSION, B0_ARTIFACT = "sm-1", "sm-1:" + ARTIFACT_SHA
HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"        # dists.py + sm1_nba.json copied from main d0f71c0d (git blobs, LF)
VENDOR_SHA = {"dists.py": "74f7ebe26cfed4270b23bd2036d4dd6a1d877a8f7e3ff30aa0f245f578572ddb",
              "sm1_nba.json": "b9453a65016eb653042337f6ac1f712b816ceaa75b8b7dc5ac3c2bd0847f4bc8"}
RECEIPT_DIR = "C:/Users/tikic/cs2_scout_ops/logs/model_1203/nba"   # one receipt for the one scoring look
ADMIN_TOKEN_FILE = "C:/Users/tikic/cs2_scout_ops/.admin_token"
API, SCOUT = "https://scout-sports-api.onrender.com", "https://cs2-scout.onrender.com"

# frozen from the DEVELOPMENT fit (s3_dev_candidate.json, FIT = games before 2026-11-16); never refit on the holdout
DEV_PARAMS = {
    "points":   {"h_m": 2, "h_r": 10, "k": 0,   "g_b2b": 1.0189, "f2": 0.9721, "pop_rate": 0.51857, "d_shift_C1b": 0.07338},
    "rebounds": {"h_m": 2, "h_r": 20, "k": 0,   "g_b2b": 1.0214, "f2": 0.9924, "pop_rate": 0.18504, "d_shift_C1b": 0.10259},
    "assists":  {"h_m": 2, "h_r": 40, "k": 100, "g_b2b": 1.0104, "f2": 0.9852, "pop_rate": 0.13652, "d_shift_C1b": 0.01912},
    "threes":   {"h_m": 2, "h_r": 10, "k": 0,   "g_b2b": 1.0231, "f2": 1.0139, "pop_rate": 0.0613,  "d_shift_C1b": 0.11443},
}
STATS = tuple(DEV_PARAMS)
COL = {"points": "pts", "rebounds": "reb", "assists": "ast", "threes": "fg3m"}
PLATFORMS = ("prizepicks", "underdog")
STANDARD_VARIANTS = ("standard", "balanced", "main")   # PrizePicks standard / Underdog balanced = the ordinary line
ELIG = 5
KNOWN_AFTER_H = 4
PSTAR = (0.5345, 0.5774)
MIN_GAMES, MIN_PROP_ROWS, MAX_DAYS = 150, 8000, 45
CHECK_EVERY_DAYS = 7            # scheduled checks: REGISTERED_AT + 7, 14, 21, 28, 35, 42 days, then END_AT (45 d)
SETTLE_H = 48                   # a check's games are final once 48 h have passed (box scores, corrections)
MAX_RUN_GAP_H = 3.0             # the last capture run before tip must be <= 3 h before it, with no error / budget stop
MIN_FIT_DAYS, MIN_FIT_GAMES = 7, 50
B = 1000
STATUS_CATS = ("none", "probable", "questionable", "doubtful")       # "out" rows are excluded and counted
MIN_CAT_N, MIN_SLOPE_N = 30, 200


class Refused(RuntimeError):
    pass


def ts(s):
    return datetime.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def _sha_text_file(p):
    """sha256 of a text file with line endings normalised (a Windows checkout may turn LF into CRLF)."""
    return _sha_bytes(Path(p).read_bytes().replace(b"\r\n", b"\n"))


def scorer_sha():
    return _sha_text_file(__file__)


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _bump(d, k, n=1):
    d[k] = d.get(k, 0) + n


# ------------------------------------------------------------------------------------------- frozen sm-1 PMF family
def _load_family():
    for f, want in VENDOR_SHA.items():
        got = _sha_text_file(VENDOR / f)
        if got != want:
            raise Refused(f"vendored {f} sha {got} != registered {want}")
    spec = importlib.util.spec_from_file_location("nba_mf1_dists", VENDOR / "dists.py")
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    art = json.loads((VENDOR / "sm1_nba.json").read_text(encoding="utf-8"))
    if art["sha"] != ARTIFACT_SHA:
        raise Refused(f"artifact sha {art['sha']} != registered {ARTIFACT_SHA}")
    return d, art


_FAM, _GRID = None, {}


def family():
    global _FAM
    if _FAM is None:
        _FAM = _load_family()
    return _FAM


def b0_calibration_version(st):
    """The calibration_version sm-1 stamps on a forecast of this stat (forward.py: f"cal-1:{c:g},{s:g}")."""
    c, s = family()[1]["markets"][st]["cal"]
    return f"cal-1:{c:g},{s:g}"


def p_over_cond(st, mu, line):
    """P(Over | no push) at `line` of the frozen sm-1 calibrated PMF with pre-calibration mean `mu` (0.01 grid)."""
    dists, art = family()
    if st not in _GRID:
        am = art["markets"][st]
        lo, ks = dists.grid(st)
        hi = {"points": 60.0, "rebounds": 25.0, "assists": 20.0, "threes": 10.0}[st]
        mus = np.round(np.arange(0.05, hi, 0.01), 4)
        if am["family"] == "negbin":
            P = dists.negbin(mus, am["family_params"]["alpha"], lo, ks)
        else:
            par = am["family_params"]["ratio"]
            q = np.digitize(mus, np.asarray(par["edges"]))
            P = dists.ratio(mus, [np.asarray(par["ratios"][j]) for j in q], lo, ks)
        c, s = am["cal"]
        _GRID[st] = (mus, dists.transform(P, lo, ks, mus, c, s), ks)
    mus, P, ks = _GRID[st]
    i = int(np.clip(np.searchsorted(mus, max(mu, 0.05)), 0, len(mus) - 1))
    over, under = P[i, ks > line + 1e-9].sum(), P[i, ks < line - 1e-9].sum()
    return float(over / max(over + under, 1e-12))


# ------------------------------------------------------------------------------------------- sealed bundle
def seal(data, out):
    """One deterministic gzip JSON bundle of a pull (sorted, gzip mtime 0) -> sha256. The bundle is the frozen data
    file: freeze, status and score read nothing else."""
    data = Path(data)
    cap = [json.loads(x) for x in open(data / "capture.jsonl", encoding="utf-8") if x.strip()]
    runs = [json.loads(x) for x in open(data / "runs.jsonl", encoding="utf-8") if x.strip()] \
        if (data / "runs.jsonl").exists() else []
    hist = {}
    for f in sorted((data / "hist").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        hist[d["player_id"]] = d
    pm = json.loads((data / "pull_meta.json").read_text(encoding="utf-8"))
    bundle = {"capture": sorted({r["id"]: r for r in cap}.values(), key=lambda r: r["id"]),
              "runs": sorted({r["id"]: r for r in runs}.values(), key=lambda r: r["id"]),
              "hist": hist, "hist_status": pm.get("hist_status", {}), "meta": pm.get("meta", {}),
              "pulled_at": pm["pulled_at"], "capture_version": CAPTURE_VERSION}
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as g:
        g.write(_canon(bundle).encode("utf-8"))
    Path(out).write_bytes(buf.getvalue())
    sha = _sha_bytes(buf.getvalue())
    print(json.dumps({"bundle": str(out), "bundle_sha256": sha, "links": len(bundle["capture"]),
                      "runs": len(bundle["runs"]), "players_with_history": len(hist), "pulled_at": bundle["pulled_at"]}))
    return sha


def load_bundle(path):
    raw = Path(path).read_bytes()
    b = json.loads(gzip.decompress(raw).decode("utf-8"))
    b["_sha"] = _sha_bytes(raw)
    b["capture"] = [r for r in b["capture"] if r.get("version") == CAPTURE_VERSION]
    H = {}
    for pid, d in b["hist"].items():
        H[pid] = sorted(d.get("games") or [], key=lambda g: g["start_utc"])
    b["H"] = H
    return b


# ------------------------------------------------------------------------------------------- inputs
def prior_played(H, pid, at, event_id):
    """Played games of `pid` known at `at` (start + 4 h <= at), oldest first - never the scored game."""
    cut = ts(at)
    return [g for g in H.get(pid, ()) if g.get("participation") == "played" and (g.get("parts") or {}).get("min")
            and ts(g["start_utc"]) + timedelta(hours=KNOWN_AFTER_H) <= cut and g["event_id"] != event_id]


def ew(vals, hl):
    lam = 0.5 ** (1.0 / hl)
    s = w = 0.0
    for v in vals:
        s, w = s * lam + v, w * lam + 1.0
    return s, w


def actual(H, pid, event_id, stat):
    """-> (state, value, minutes): state 'played' | 'dnp' (in the box, did not play: pick'em void) | 'pending' (the
    game is not in the player's pulled history yet)."""
    for g in H.get(pid, ()):
        if g["event_id"] == event_id:
            if g.get("participation") != "played" or not (g.get("parts") or {}).get("min"):
                return "dnp", None, None
            return "played", (g.get("values") or {}).get(stat), g["parts"]["min"]
    return "pending", None, None


def own_cat(own):
    """Own-status category from nic-1 own_json. None = no fresh report ('unknown'); listed but ESPN 'active' /
    present 'no' = not injured ('none'); a status ESPN's adapter could not map = 'listed_unknown' (coefficient 1)."""
    if own is None:
        return "unknown"
    if not own.get("listed"):
        return "none"
    s = (own.get("status") or "").lower()
    if s == "active" or own.get("present") == "no":
        return "none"
    if s in ("out", "injured_reserve", "suspended"):
        return "out"
    if s == "doubtful":
        return "doubtful"
    if s in ("questionable", "day_to_day"):
        return "questionable"
    if s == "probable":
        return "probable"
    return "listed_unknown"


def variant_class(v):
    if v is None:
        return "variant_missing"
    return "standard" if v in STANDARD_VARIANTS else f"variant_{v}"


def last_pregame_links(links, after=None, until=None):
    """One link per (event, player, stat, platform): the LAST one logged before the game started. Rows not pregame,
    non-standard, other scope / platform are dropped and counted. after / until: keep games starting in (after, until]."""
    drop, keep = {}, {}
    for r in links:
        if r.get("platform") not in PLATFORMS or r.get("stat") not in STATS:
            _bump(drop, "platform_or_stat"); continue
        if r.get("scope") != "full_game":
            _bump(drop, "not_full_game"); continue
        vc = variant_class(r.get("variant"))
        if vc != "standard":
            _bump(drop, vc); continue
        if not r.get("start_utc") or ts(r["logged_at"]) >= ts(r["start_utc"]) or \
                ts(r["run_forecast_at"]) >= ts(r["start_utc"]):
            _bump(drop, "not_pregame"); continue
        if after is not None and ts(r["start_utc"]) <= ts(after):
            _bump(drop, "game_not_after_registration"); continue
        if until is not None and ts(r["start_utc"]) > ts(until):
            _bump(drop, "game_after_end"); continue
        k = (r["event_id"], r["player_id"], r["stat"], r["platform"])
        if k not in keep or r["id"] > keep[k]["id"]:
            keep[k] = r
    return sorted(keep.values(), key=lambda r: r["id"]), drop


def b0_pin(r):
    """None when the row's comparator is exactly the registered B0, else the reason. B0 = sm-1, artifact
    5ec8adf73a6dad18 with no tw-1 layer, its own calibration version, and the pre-calibration model mean captured."""
    sm = r.get("sm1_json") or {}
    if sm.get("model_version") != B0_MODEL_VERSION:
        return "b0_model_version"
    if sm.get("artifact") != B0_ARTIFACT or "tw-1" in (sm.get("codes") or ()):
        return "b0_artifact"
    if sm.get("calibration_version") != b0_calibration_version(r["stat"]):
        return "b0_calibration_version"
    if sm.get("model_mean") is None or sm.get("p_over") is None or sm.get("p_under") is None:
        return "b0_mean_or_chance_missing"
    return None


def run_check(runs_sorted, r):
    """None when the last capture run before the game's start confirms the link, else the reason. The capture is
    change-only, so an unchanged link is current only if a later run, close to tip, ran cleanly."""
    st = ts(r["start_utc"])
    last = None
    for u in runs_sorted:                                  # sorted by run_forecast_at
        if ts(u["run_forecast_at"]) < st and ts(u["logged_at"]) < st:
            last = u
        elif ts(u["run_forecast_at"]) >= st:
            break
    if last is None or ts(last["run_forecast_at"]) < ts(r["run_forecast_at"]):
        return "no_run_marker_before_start"
    if (st - ts(last["run_forecast_at"])).total_seconds() > MAX_RUN_GAP_H * 3600:
        return "last_run_gap_over_3h"
    if (last.get("errors") or 0) > 0:
        return "last_run_errors"
    if (last.get("budget_skipped") or 0) > 0:
        return "last_run_budget_skipped"
    return None


def features(H, r):
    pid = r["player_id"]
    pr = prior_played(H, pid, r["run_forecast_at"], r["event_id"])
    if len(pr) < ELIG:
        return None
    st, q = r["stat"], DEV_PARAMS[r["stat"]]
    mins = [g["parts"]["min"] for g in pr]
    vals = [(g.get("parts") or {}).get(COL[st]) or 0.0 for g in pr]
    s, w = ew(mins, q["h_m"])
    gap = (ts(r["run_forecast_at"]) - ts(pr[-1]["start_utc"])).total_seconds() / 86400
    sv, _ = ew(vals, q["h_r"])
    sm, _ = ew(mins, q["h_r"])
    row = r.get("row_json") or {}
    t = row.get("absent_share")
    return {"em": s / w * (q["g_b2b"] if gap <= 1.5 else 1.0),
            "rate": (sv + q["k"] * q["pop_rate"]) / (sm + q["k"]) if sm + q["k"] > 0 else None,
            "cat": own_cat(r.get("own_json")),
            # teammate-Out input: the captured pregame sm-1 share (rotation players listed Out, EW minutes / 240)
            "tout": None if t is None else float(t),
            "n_team_out_ids": None if r.get("team_out") is None else len(r["team_out"])}


def mf_means(f, st, fp):
    """(MF-0, MF-1) means. MF-0 = the dev-frozen minutes-first (S3 C2). MF-1 adds the captured inputs."""
    q = DEV_PARAMS[st]
    mf0 = f["em"] * f["rate"] * q["f2"]
    m_stat = fp["m_status"].get(f["cat"], 1.0)
    t = f["tout"] or 0.0
    mf1 = f["em"] * m_stat * (1 + fp["a_min"] * t) * f["rate"] * (1 + fp["b_rate"][st] * t) * q["f2"]
    return mf0, mf1


def build_rows(b, after=None, until=None, fp=None):
    """Scorable rows (with outcomes) + drop counts, from a sealed bundle. Shared by freeze, status and score."""
    H, hs = b["H"], b.get("hist_status") or {}
    runs = sorted(b.get("runs") or [], key=lambda u: (u["run_forecast_at"], u["id"]))
    links, drop = last_pregame_links(b["capture"], after, until)
    rows = []
    for r in links:
        why = b0_pin(r)
        if why:
            _bump(drop, why); continue
        why = run_check(runs, r)
        if why:
            _bump(drop, why); continue
        pst = hs.get(r["player_id"])                     # this pull's status wins over a file from an earlier pull
        if pst == "error" or pst == 404 or r["player_id"] not in H:
            _bump(drop, "history_not_found_404" if pst == 404 else
                  ("history_pull_error" if pst == "error" else "history_missing")); continue
        f = features(H, r)
        if f is None or not f["rate"]:
            _bump(drop, "mf_not_scorable"); continue
        if f["cat"] == "out":
            _bump(drop, "own_status_out"); continue
        state, v, mn = actual(H, r["player_id"], r["event_id"], r["stat"])
        if state != "played" or v is None:
            _bump(drop, "pending" if state == "pending" else "dnp_void"); continue
        sm = r["sm1_json"]
        ln = float(r["line"])
        row = {"event": r["event_id"], "player": r["player_id"], "stat": r["stat"], "platform": r["platform"],
               "line": ln, "actual": float(v), "minutes": float(mn), "id": r["id"], "start": r["start_utc"],
               "outcome": "push" if v == ln else ("over" if v > ln else "under"), "f": f,
               "b0_mean": float(sm["model_mean"]),
               "b0_p": sm["p_over"] / max(sm["p_over"] + sm["p_under"], 1e-12),
               "proj_mean_pmf": "proj_mean:pmf" in (sm.get("codes") or ())}
        rows.append(row)
    return rows, drop


# ------------------------------------------------------------------------------------------- freeze
def freeze(bundle, fit_end, out_dir=None):
    if REGISTERED_AT is not None and ts(fit_end) > ts(REGISTERED_AT):
        raise Refused("fit-end after REGISTERED_AT: the coefficients must be fitted on pre-registration games only")
    b = load_bundle(bundle)
    if ts(b["pulled_at"]) < ts(fit_end) + timedelta(hours=SETTLE_H):
        raise Refused(f"bundle pulled at {b['pulled_at']}: games before fit-end are not settled ({SETTLE_H} h)")
    runs = sorted(ts(u["run_forecast_at"]) for u in b.get("runs") or [])
    span = (ts(fit_end) - runs[0]).total_seconds() / 86400 if runs else 0.0
    rows, drop = build_rows(b, until=iso(ts(fit_end) - timedelta(seconds=1)))
    games = {r["event"] for r in rows}
    if span < MIN_FIT_DAYS or len(games) < MIN_FIT_GAMES:
        raise Refused(f"fit window too thin: {span:.1f} days of capture runs (min {MIN_FIT_DAYS}), {len(games)} games "
                      f"with a played actual (min {MIN_FIT_GAMES}); PROTOCOL section 4")
    # minutes terms on distinct (event, player); rate terms on distinct (event, player, stat)
    R, seen = [], set()
    for r in rows:
        k = (r["event"], r["player"])
        if k not in seen:
            seen.add(k)
            R.append(r)
    none_em = sum(r["f"]["em"] for r in R if r["f"]["cat"] == "none")
    base = (sum(r["minutes"] for r in R if r["f"]["cat"] == "none") / none_em) if none_em > 0 else None
    m_status, n_cat = {}, {}
    for c in STATUS_CATS + ("listed_unknown", "unknown"):
        g = [r for r in R if r["f"]["cat"] == c]
        n_cat[c] = len(g)
        m_status[c] = round((sum(r["minutes"] for r in g) / sum(r["f"]["em"] for r in g)) / base, 4) \
            if base and len(g) >= MIN_CAT_N and c in ("probable", "questionable", "doubtful") else 1.0
    T = [(r["f"]["tout"], r["minutes"] / (r["f"]["em"] * m_status.get(r["f"]["cat"], 1.0)) / base - 1)
         for r in R if r["f"]["tout"] is not None] if base else []
    a_min = round(float(np.polyfit([t for t, _ in T], [y for _, y in T], 1)[0]), 4) \
        if len(T) >= MIN_SLOPE_N and np.std([t for t, _ in T]) > 0 else 0.0
    b_rate, n_b = {}, {}
    for st in STATS:
        D, Z = set(), []
        for r in rows:
            k = (r["event"], r["player"], r["stat"])
            if r["stat"] != st or k in D or r["f"]["tout"] is None:
                continue
            D.add(k)
            Z.append((r["f"]["tout"], (r["actual"] / r["minutes"]) / r["f"]["rate"] - 1))
        n_b[st] = len(Z)
        b_rate[st] = round(float(np.polyfit([t for t, _ in Z], [y for _, y in Z], 1)[0]), 4) \
            if len(Z) >= MIN_SLOPE_N and np.std([t for t, _ in Z]) > 0 else 0.0
    links_before = [r for r in b["capture"] if r.get("start_utc") and ts(r["start_utc"]) < ts(fit_end)]
    fp = {"fit_end": fit_end, "capture_version": CAPTURE_VERSION, "bundle_sha256": b["_sha"],
          "m_status": m_status, "n_status": n_cat, "base_none_ratio": None if base is None else round(base, 4),
          "a_min": a_min, "n_a": len(T), "b_rate": b_rate, "n_b": n_b, "rows_distinct_event_player": len(R),
          "games": len(games), "capture_span_days": round(span, 2), "dropped": drop,
          "join_coverage": {"links_before_fit_end": len(links_before), "scored_rows": len(rows)},
          "rule": "m_status = (actual/E[min] in cat) / (same for 'none'), n >= 30 else 1; a_min, b_rate = OLS "
                  "slopes on the captured teammate-Out share, n >= 200 else 0; games before fit_end only; "
                  "minutes on distinct (event, player), rates on distinct (event, player, stat)"}
    raw = json.dumps(fp, sort_keys=True, indent=1)
    out = Path(out_dir or Path(bundle).parent) / "frozen_params.json"
    out.write_text(raw, encoding="utf-8", newline="\n")
    sha = _sha_bytes(raw.encode("utf-8"))
    print(json.dumps({"frozen_params_sha256": sha, **fp}, indent=1))
    return sha


# ------------------------------------------------------------------------------------------- stopping rule
def end_at():
    return ts(REGISTERED_AT) + timedelta(days=MAX_DAYS)


def checks():
    r0, e = ts(REGISTERED_AT), end_at()
    out, k = [], 1
    while r0 + timedelta(days=CHECK_EVERY_DAYS * k) < e:
        out.append(r0 + timedelta(days=CHECK_EVERY_DAYS * k))
        k += 1
    return out + [e]


def counts(rows, cutoff=None):
    sel = [r for r in rows if cutoff is None or ts(r["start"]) <= cutoff]
    settled = [r for r in sel if r["outcome"] in ("over", "under")]
    return {"games": len({r["event"] for r in sel}), "settled_prop_rows": len(settled),
            "pushes": sum(r["outcome"] == "push" for r in sel), "rows": len(sel)}


def stop_point(rows, pulled_at, now):
    """-> (cutoff or None, per-check counts, underpowered). The cutoff is the FIRST scheduled check whose games all
    settled (check + SETTLE_H <= pulled_at and <= now) and at which both minimums are met; else END_AT once it settled."""
    table = []
    for c in checks():
        ready = c + timedelta(hours=SETTLE_H) <= min(ts(pulled_at), now)
        n = counts(rows, c)
        table.append({"check": iso(c), "settled_in_bundle": ready, **(n if ready else {})})
        if not ready:
            return None, table, None
        if n["games"] >= MIN_GAMES and n["settled_prop_rows"] >= MIN_PROP_ROWS:
            return c, table, False
    return end_at(), table, True


# ------------------------------------------------------------------------------------------- scoring
def groups_of(keys):
    d = {}
    for i, k in enumerate(keys):
        d.setdefault(k, []).append(i)
    return [np.array(v) for v in d.values()]


def cboot(groups, fn, seed=1203):
    rng = np.random.default_rng(seed)
    G, vals = len(groups), []
    for _ in range(B):
        idx = np.concatenate([groups[g] for g in rng.integers(0, G, G)])
        try:
            v = fn(idx)
        except Exception:                                  # noqa: BLE001
            continue
        if v == v:
            vals.append(v)
    return [round(float(np.quantile(vals, .025)), 4), round(float(np.quantile(vals, .975)), 4)] if vals else None


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def cal_slope(p, y):
    X = np.column_stack([np.ones(len(y)), logit(p)])
    th = np.zeros(2)
    for _ in range(50):
        z = np.clip(X @ th, -30, 30)
        q = 1 / (1 + np.exp(-z))
        H_ = (X * (q * (1 - q))[:, None]).T @ X + 1e-6 * np.eye(2)
        step = np.linalg.solve(H_, X.T @ (y - q))
        th += step
        if np.max(np.abs(step)) < 1e-9:
            break
    return float(th[1])


MODELS = ("B0", "MF0", "MF1", "B1")


def _metrics(rows, fp):
    for r in rows:
        mf0, mf1 = mf_means(r["f"], r["stat"], fp)
        b1 = r["b0_mean"] * fp["m_status"].get(r["f"]["cat"], 1.0)
        r["mean"] = {"B0": r["b0_mean"], "MF0": mf0, "MF1": mf1, "B1": b1}
        st, ln = r["stat"], r["line"]
        r["p"] = {"B0": r["b0_p"], "MF0": p_over_cond(st, mf0, ln), "MF1": p_over_cond(st, mf1, ln),
                  "B0r": p_over_cond(st, r["b0_mean"], ln), "B1": p_over_cond(st, b1, ln),
                  "C1b": float(1 / (1 + math.exp(-(float(logit(np.array([r["b0_p"]]))[0]) + DEV_PARAMS[st]["d_shift_C1b"]))))}
    settled = [r for r in rows if r["outcome"] in ("over", "under")]
    dd = {}
    for r in sorted(rows, key=lambda x: x["id"]):
        dd.setdefault((r["event"], r["player"], r["stat"]), r)
    dl = list(dd.values())
    res = {}
    for st in STATS + ("all",):
        P_ = [r for r in dl if st == "all" or r["stat"] == st]
        S_ = [r for r in settled if st == "all" or r["stat"] == st]
        if not P_:
            continue
        y = np.array([r["actual"] for r in P_]); ln = np.array([r["line"] for r in P_])
        gr = groups_of([r["event"] for r in P_])
        pj = {"n_distinct": len(P_), "games": len(gr), "mae_line": round(float(np.mean(np.abs(ln - y))), 4)}
        M = {k: np.array([r["mean"][k] for r in P_]) for k in MODELS}
        for k, m in M.items():
            e = m - y
            pj[k] = {"mae": round(float(np.mean(np.abs(e))), 4), "bias": round(float(e.mean()), 4),
                     "bias_ci": cboot(gr, lambda ix: float(e[ix].mean())),
                     "mae_minus_line": round(float(np.mean(np.abs(e)) - np.mean(np.abs(ln - y))), 4),
                     "mae_minus_line_ci": cboot(gr, lambda ix: float(np.mean(np.abs(e[ix])) - np.mean(np.abs(ln[ix] - y[ix]))))}
        for k in ("MF1", "MF0", "B1"):
            dm = np.abs(M[k] - y) - np.abs(M["B0"] - y)
            pj[f"{k}_minus_B0_mae"] = round(float(dm.mean()), 4)
            pj[f"{k}_minus_B0_mae_ci"] = cboot(gr, lambda ix: float(dm[ix].mean()))
        dmm = np.abs(M["MF1"] - y) - np.abs(M["MF0"] - y)
        pj["MF1_minus_MF0_mae_descriptive"] = round(float(dmm.mean()), 4)
        pj["MF1_minus_MF0_mae_ci_descriptive"] = cboot(gr, lambda ix: float(dmm[ix].mean()))
        sd = {"pushes_excluded": sum(1 for r in [x for x in rows if st == "all" or x["stat"] == st]
                                     if r["outcome"] == "push")}
        if S_:
            yo = np.array([1.0 if r["outcome"] == "over" else 0.0 for r in S_])
            gs = groups_of([r["event"] for r in S_])
            sd.update({"n_props": len(S_), "games": len(gs), "actual_over_rate": round(float(yo.mean()), 4),
                       "by_platform": {p: sum(r["platform"] == p for r in S_) for p in PLATFORMS}})
            PP = {k: np.array([r["p"][k] for r in S_]) for k in ("B0", "B0r", "MF0", "MF1", "B1", "C1b")}
            sd["B0r_same_side_as_B0"] = round(float(np.mean((PP["B0r"] > .5) == (PP["B0"] > .5))), 4)
            hitd = {}
            for k, po in PP.items():
                hit = np.where(po > .5, yo, 1 - yo)
                hitd[k] = hit
                d = {"hit": round(float(hit.mean()), 4), "hit_ci": cboot(gs, lambda ix: float(hit[ix].mean())),
                     "over_gap": round(float(po.mean() - yo.mean()), 4),
                     "over_gap_ci": cboot(gs, lambda ix: float(po[ix].mean() - yo[ix].mean())),
                     "cal_slope": round(cal_slope(po, yo), 4),
                     "cal_slope_ci": cboot(gs, lambda ix: cal_slope(po[ix], yo[ix])),
                     "log_loss": round(float(-np.mean(yo * np.log(np.clip(po, 1e-6, 1)) + (1 - yo) * np.log(np.clip(1 - po, 1e-6, 1)))), 5)}
                for ps in PSTAR:
                    u = np.where(hit == 1, 1 / ps - 1, -1.0)
                    d[f"sim_units_per_prop_p{ps}"] = round(float(u.mean()), 4)
                    d[f"sim_units_per_prop_p{ps}_ci"] = cboot(gs, lambda ix: float(u[ix].mean()))
                sd[k] = d
            for k, ref in (("MF1", "B0"), ("MF0", "B0"), ("C1b", "B0"), ("B1", "B0r")):
                dh = hitd[k] - hitd[ref]
                sd[f"{k}_minus_{ref}_hit"] = round(float(dh.mean()), 4)
                sd[f"{k}_minus_{ref}_hit_ci"] = cboot(gs, lambda ix: float(dh[ix].mean()))
                lk = -(yo * np.log(np.clip(PP[k], 1e-6, 1)) + (1 - yo) * np.log(np.clip(1 - PP[k], 1e-6, 1)))
                l0 = -(yo * np.log(np.clip(PP[ref], 1e-6, 1)) + (1 - yo) * np.log(np.clip(1 - PP[ref], 1e-6, 1)))
                sd[f"{k}_minus_{ref}_logloss"] = round(float((lk - l0).mean()), 5)
                sd[f"{k}_minus_{ref}_logloss_ci"] = cboot(gs, lambda ix: float((lk[ix] - l0[ix]).mean()))
        res[st] = {"projection": pj, "side_calibration_payout": sd}
    return res


def _verdict(res, model, hit_ref, underpowered):
    a = res.get("all", {})
    pj, sd = a.get("projection", {}), a.get("side_calibration_payout", {})
    mae_ci = pj.get(f"{model}_minus_B0_mae_ci")
    hit_ci = sd.get(f"{model}_minus_{hit_ref}_hit_ci")
    stat_worse = [st for st in STATS if ((res.get(st, {}).get("projection", {}).get(f"{model}_minus_B0_mae_ci") or [0, 0])[0] > 0)]
    v = {"projection_pass": bool(mae_ci and mae_ci[1] < 0 and not stat_worse), "stats_worse": stat_worse,
         "side_pass": bool(hit_ci and hit_ci[0] > 0), "side_non_inferior": bool(hit_ci and hit_ci[0] > -0.01)}
    ok = v["projection_pass"] and v["side_non_inferior"] and not underpowered
    v["verdict"] = ("demonstrated incremental projection value in this tested sample" if ok
                    else "no demonstrated incremental value in this tested sample")
    if underpowered:
        v["verdict"] += f" (stopped at {MAX_DAYS} days below the minimum sample: underpowered)"
    return v


def _receipt_path(receipt_dir):
    return Path(receipt_dir or RECEIPT_DIR) / "holdout_receipt.json"


def score(bundle, final=False, rerun=False, now=None, receipt_dir=None, out_dir=None):
    """now: tests only (the CLI always uses the real clock)."""
    if REGISTERED_AT is None:
        raise Refused("REGISTERED_AT is None: the protocol is not registered; nothing is scored")
    real = datetime.now(timezone.utc)
    now_t = ts(now) if now else real
    if now_t > real + timedelta(minutes=5):
        raise Refused("now is later than the real clock")
    fpp = Path(out_dir or Path(bundle).parent) / "frozen_params.json"
    raw = fpp.read_bytes()
    if FROZEN_PARAMS_SHA is None or _sha_bytes(raw) != FROZEN_PARAMS_SHA:
        raise Refused("frozen_params.json does not match FROZEN_PARAMS_SHA")
    fp = json.loads(raw)
    if ts(fp["fit_end"]) > ts(REGISTERED_AT):
        raise Refused("frozen params were fitted on games after REGISTERED_AT")
    b = load_bundle(bundle)
    rows, drop = build_rows(b, after=REGISTERED_AT, until=iso(end_at()))
    for r in rows:
        if ts(r["start"]) <= ts(REGISTERED_AT):          # belt and braces: never score an earlier game
            raise Refused(f"row {r['id']} starts before REGISTERED_AT")
    cutoff, table, underpowered = stop_point(rows, b["pulled_at"], now_t)
    out = {"label": "HOLDOUT (prospective): games starting after REGISTERED_AT, inputs captured pregame by nic-1",
           "registered_at": REGISTERED_AT, "end_at": iso(end_at()), "frozen_params_sha": FROZEN_PARAMS_SHA,
           "bundle_sha256": b["_sha"], "scorer_sha256": scorer_sha(), "dropped": drop, "checks": table,
           "budget_meta": b.get("meta") or {},
           "stopping": {"min_games": MIN_GAMES, "min_prop_rows": MIN_PROP_ROWS, "max_days": MAX_DAYS,
                        "check_every_days": CHECK_EVERY_DAYS, "settle_h": SETTLE_H}}
    if cutoff is None or not final:
        out["state"] = ("collecting: counts only, no metrics before the stopping rule (no peeking)" if cutoff is None
                        else "stopping rule met: run `score --final` once (counts only here)")
        return out
    rp = _receipt_path(receipt_dir)
    if rp.exists():
        rec = json.loads(rp.read_text(encoding="utf-8"))
        if not rerun:
            raise Refused(f"one scoring look already taken ({rp}); a re-run needs --rerun and the same bundle")
        if rec["bundle_sha256"] != b["_sha"]:
            raise Refused("re-run refused: a different bundle than the one the scoring look used")
    rows, drop = build_rows(b, after=REGISTERED_AT, until=iso(cutoff))   # coverage counted on the scored window only
    out["cutoff"], out["underpowered"] = iso(cutoff), underpowered
    out["final_counts"] = counts(rows)
    out["dropped"] = drop
    out["b0_rows_with_proj_mean_pmf_code"] = sum(r["proj_mean_pmf"] for r in rows)
    out["out_share_unknown_rows"] = sum(r["f"]["tout"] is None for r in rows)
    res = _metrics(rows, fp)
    out["results"] = res
    out["verdict_primary_MF1_vs_B0"] = _verdict(res, "MF1", "B0", underpowered)
    out["verdict_secondary_B1_vs_B0"] = _verdict(res, "B1", "B0r", underpowered)
    out["notes"] = {"MF1_vs_MF0": "descriptive only (comparison 3): no pass rule",
                    "C1b": "judged on over_gap and log loss only (a confidence / calibration change, not picking)",
                    "units": "simulated even-money-style units at p*; not returns"}
    text = json.dumps(out, indent=1, sort_keys=True)
    rsha = _sha_bytes(text.encode("utf-8"))
    if rp.exists():
        rec = json.loads(rp.read_text(encoding="utf-8"))
        if rec["result_sha256"] != rsha:
            raise Refused(f"re-run produced a different result ({rsha} != {rec['result_sha256']})")
        return out
    (Path(out_dir or Path(bundle).parent) / "holdout_result.json").write_text(text, encoding="utf-8", newline="\n")
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"bundle_sha256": b["_sha"], "scorer_sha256": scorer_sha(), "result_sha256": rsha,
                              "frozen_params_sha": FROZEN_PARAMS_SHA, "registered_at": REGISTERED_AT,
                              "cutoff": iso(cutoff), "scored_at": iso(real)}, indent=1), encoding="utf-8")
    return out


def status(bundle, now=None):
    """Capture health + counts only. Never an outcome metric (no hit rate, no MAE, no over rate)."""
    b = load_bundle(bundle)
    runs = sorted(b.get("runs") or [], key=lambda u: u["run_forecast_at"])
    rows, drop = build_rows(b, after=REGISTERED_AT, until=iso(end_at()) if REGISTERED_AT else None)
    out = {"bundle_sha256": b["_sha"], "pulled_at": b["pulled_at"], "links": len(b["capture"]), "runs": len(runs),
           "first_run": runs[0]["run_forecast_at"] if runs else None, "last_run": runs[-1]["run_forecast_at"] if runs else None,
           "runs_with_errors": sum(1 for u in runs if (u.get("errors") or 0) > 0),
           "runs_with_budget_skips": sum(1 for u in runs if (u.get("budget_skipped") or 0) > 0),
           "meta": b.get("meta") or {}, "hist_status_counts": {}, "dropped": drop, "counts": counts(rows)}
    for v in (b.get("hist_status") or {}).values():
        _bump(out["hist_status_counts"], str(v))
    if REGISTERED_AT is not None:
        out["checks"] = stop_point(rows, b["pulled_at"], ts(now) if now else datetime.now(timezone.utc))[1]
    return out


# ------------------------------------------------------------------------------------------- pull (read-only, paged)
_TOK = {"t": None, "at": 0.0}
ATTEMPTS, BACKOFF_S = 3, 2.0


class NotFound(Exception):
    pass


def _http(url, headers):
    import urllib.request
    req = urllib.request.Request(url, headers=dict(headers, **{"Accept-Encoding": "gzip"}))
    with urllib.request.urlopen(req, timeout=180) as r:
        b = r.read()
        return json.loads(gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b)


def _get_once(path):
    """Read-only GET on the sports API with a short-lived st1 bearer minted from cs2-scout /api/sports/token (same
    method as data/snap_1128/nba/pull.py). The admin token and the bearer are never printed or written."""
    import time
    if _TOK["t"] is None or time.time() - _TOK["at"] > 600:
        T = open(ADMIN_TOKEN_FILE).read().strip()
        _TOK["t"] = _http(SCOUT + "/api/sports/token", {"X-Admin-Token": T, "X-Load-Test": T}).get("token")
        _TOK["at"] = time.time()
        if not (isinstance(_TOK["t"], str) and _TOK["t"].startswith("st1.")):
            raise Refused("could not mint an st1 token")
    time.sleep(0.35)
    return _http(API + "/" + path.lstrip("/"), {"Authorization": "Bearer " + _TOK["t"]})


def _get(path, sleep=None):
    """_get_once with bounded retries: 404 -> NotFound at once (never retried, never cached as data); timeouts, URL
    errors and 5xx get ATTEMPTS tries with backoff, then raise. 4xx other than 404 raise at once."""
    import time
    import urllib.error
    sleep = sleep or time.sleep
    for i in range(ATTEMPTS):
        try:
            return _get_once(path)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotFound(path) from None
            if e.code < 500 or i == ATTEMPTS - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if i == ATTEMPTS - 1:
                raise
        sleep(BACKOFF_S * 2 ** i)
    raise RuntimeError("unreachable")


def _paged(fh, kind, after):
    n = 0
    while True:
        page = _get(f"api/sports/admin/model/nba-capture?kind={kind}&after={after}&limit=500")
        rows = page.get("rows") or []
        for r in rows:
            fh.write(json.dumps(r) + "\n")
        n += len(rows)
        meta = page.get("meta") or {}
        if not page.get("next_after"):
            return n, meta
        after = page["next_after"]


def pull(out):
    """Incremental: appends new links / runs; re-reads every prop player's history (actuals fill in later)."""
    out = Path(out)
    (out / "hist").mkdir(parents=True, exist_ok=True)
    cap, runs = out / "capture.jsonl", out / "runs.jsonl"

    def last_id(p):
        return max((json.loads(x)["id"] for x in open(p, encoding="utf-8") if x.strip()), default=0) if p.exists() else 0
    with open(cap, "a", encoding="utf-8") as fh:
        n_links, meta = _paged(fh, "links", last_id(cap))
    with open(runs, "a", encoding="utf-8") as fh:
        n_runs, meta2 = _paged(fh, "runs", last_id(runs))
    players = sorted({json.loads(x)["player_id"] for x in open(cap, encoding="utf-8") if x.strip()})
    hs = {}
    for pid in players:                                  # prop players only: teammate-Out uses the captured share
        try:
            d = _get(f"api/sports/history?league=nba&id={pid}")
        except NotFound:
            hs[pid] = 404
            continue
        except Exception:                                # noqa: BLE001 - counted, never silently treated as data
            hs[pid] = "error"
            continue
        if isinstance(d, dict) and d.get("games") is not None:
            (out / "hist" / (pid.replace(":", "_") + ".json")).write_text(json.dumps(d), encoding="utf-8")
            hs[pid] = 200
        else:
            hs[pid] = "error"
    pm = {"pulled_at": iso(datetime.now(timezone.utc)), "meta": meta2 or meta, "hist_status": hs,
          "new_links": n_links, "new_runs": n_runs}
    (out / "pull_meta.json").write_text(json.dumps(pm, indent=1), encoding="utf-8")
    summary = {"new_links": n_links, "new_runs": n_runs, "players": len(players),
               "history": {str(k): sum(1 for v in hs.values() if v == k) for k in (200, 404, "error")}}
    print(json.dumps(summary))
    return summary


# ------------------------------------------------------------------------------------------- selftest
def selftest():
    global REGISTERED_AT, FROZEN_PARAMS_SHA
    ok = []
    try:
        score("nonexistent.json.gz")
    except Refused as e:
        ok.append(("refuses_unregistered", "REGISTERED_AT is None" in str(e)))
    base = {"platform": "prizepicks", "stat": "points", "scope": "full_game", "variant": "standard", "event_id": "e",
            "player_id": "p", "line": 20.5}
    rows = [dict(base, id=1, start_utc="2026-12-10T00:00:00Z", logged_at="2026-12-09T20:00:00Z",
                 run_forecast_at="2026-12-09T20:00:00Z"),
            dict(base, id=2, event_id="e2", start_utc="2026-12-20T00:00:00Z", logged_at="2026-12-20T00:10:00Z",
                 run_forecast_at="2026-12-19T23:00:00Z"),
            dict(base, id=3, event_id="e3", start_utc="2026-12-20T00:00:00Z", logged_at="2026-12-19T23:00:00Z",
                 run_forecast_at="2026-12-19T23:00:00Z"),
            dict(base, id=4, event_id="e3", start_utc="2026-12-20T00:00:00Z", logged_at="2026-12-19T23:30:00Z",
                 run_forecast_at="2026-12-19T23:30:00Z", line=21.5),
            dict(base, id=5, event_id="e4", variant="goblin", start_utc="2026-12-20T00:00:00Z",
                 logged_at="2026-12-19T23:00:00Z", run_forecast_at="2026-12-19T23:00:00Z"),
            dict(base, id=6, event_id="e3", platform="underdog", variant="balanced", start_utc="2026-12-20T00:00:00Z",
                 logged_at="2026-12-19T23:00:00Z", run_forecast_at="2026-12-19T23:00:00Z"),
            dict(base, id=7, event_id="e3", platform="underdog", variant="one_sided", start_utc="2026-12-20T00:00:00Z",
                 logged_at="2026-12-19T23:00:00Z", run_forecast_at="2026-12-19T23:00:00Z")]
    kept, drop = last_pregame_links(rows, after="2026-12-15T00:00:00Z")
    ok.append(("drops_pre_registration_games", drop.get("game_not_after_registration") == 1))
    ok.append(("drops_post_start_capture", drop.get("not_pregame") == 1))
    ok.append(("drops_goblin_and_one_sided", drop.get("variant_goblin") == 1 and drop.get("variant_one_sided") == 1))
    ok.append(("keeps_last_pregame_link_and_underdog_balanced", [r["id"] for r in kept] == [4, 6]))
    ok.append(("own_cat_active_is_none", own_cat({"listed": True, "status": "active", "present": "no"}) == "none"))
    ok.append(("vendored_family_sha", family()[1]["sha"] == ARTIFACT_SHA))
    REGISTERED_AT = "2026-12-15T00:00:00Z"
    try:
        score("nonexistent.json.gz")
    except (Refused, FileNotFoundError):
        ok.append(("refuses_without_frozen_params", True))
    REGISTERED_AT = FROZEN_PARAMS_SHA = None
    print(json.dumps(dict(ok), indent=1))
    return all(v for _, v in ok)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull"); p.add_argument("--out", required=True)
    s0 = sub.add_parser("seal"); s0.add_argument("--data", required=True); s0.add_argument("--out", required=True)
    f = sub.add_parser("freeze"); f.add_argument("--bundle", required=True); f.add_argument("--fit-end", required=True)
    st = sub.add_parser("status"); st.add_argument("--bundle", required=True)
    s = sub.add_parser("score"); s.add_argument("--bundle", required=True)
    s.add_argument("--final", action="store_true"); s.add_argument("--rerun", action="store_true")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "pull":
        pull(a.out)
    elif a.cmd == "seal":
        seal(a.data, a.out)
    elif a.cmd == "freeze":
        freeze(a.bundle, a.fit_end)
    elif a.cmd == "status":
        print(json.dumps(status(a.bundle), indent=1))
    elif a.cmd == "score":
        print(json.dumps(score(a.bundle, final=a.final, rerun=a.rerun), indent=1, sort_keys=True)[:6000])
    else:
        sys.exit(0 if selftest() else 1)


if __name__ == "__main__":
    main()

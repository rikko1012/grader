"""Forward (prospective) forecasting: the frozen sm-1 artifact, research forecasts for stored offers, saved inputs and
replay. Worker only (python -m sports.worker train fit | forecast). Writes Forecast records through sports.store (the
foundation contract: immutable, content-hashed ids, versions, unconditional probabilities).

Artifact = the tune-chosen configuration (half-lives, kept features, family, cal-1) REFIT on every eligible ds-1 row
known at fit time (REGISTER.md 9). Its sha256 prefix is artifact_version on every forecast.

Saved inputs (model/forecasts.db, table inputs): the forecast's complete feature row + artifact sha + market inputs.
replay(forecast_id) rebuilds the PMF and the Forecast from those saved inputs alone and must be identical.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .. import capabilities, config, identity, started_games, store
from ..contracts import ContractError, Forecast, now_utc, parse_utc
from . import (GRADE_POLICY_VERSION, MARKET_INFORMED_VERSION, MODEL_VERSION, STAKE_POLICY_VERSION, datasets, dists,
               featurize, grade_policy, market, model, nflfix, study)
from .frame import Frame

ART_DIR = Path(__file__).resolve().parent / "artifacts"
TARGETS = ("prizepicks", "underdog")
SPORT_MARKETS = {"nba": list(featurize.NBA_MARKETS), "nfl": list(featurize.NFL_MARKETS)}
PROJ_MEAN_CODE = "proj_mean:pmf"


def fix_proj_mean_on():
    """SPORTS_FIX_PROJ_MEAN (bug sweep 2026-11-06 #10, default ON since unpark-2 2026-12-20 - the shown projection must
    match the shown chance; chances unchanged; =0 rolls back): the
    sm-1 forecast's projection_mean is the mean of the calibrated PMF its chances come from (what gradecheck and the
    tw-1 / mi-1 paths use), not the pre-calibration model mean. Off: unchanged. Forecasts written with it carry
    the reason code proj_mean:pmf so replay recomputes the same mean."""
    return os.environ.get("SPORTS_FIX_PROJ_MEAN", "").strip().lower() not in ("0", "false", "no", "off")


def shown_projection_mean(pmf, ks, model_mean, tw=False):
    """-> (projection_mean stored on the sm-1 forecast, extra reason code or None). Flag off (default) / tw-1 (whose
    mean is already the PMF mean): the model mean, unchanged. SPORTS_FIX_PROJ_MEAN=1: the calibrated PMF's mean."""
    if tw or not fix_proj_mean_on():
        return model_mean, None
    return float(dists.mean_of(np.asarray(pmf, float)[None, :], ks)[0]), PROJ_MEAN_CODE


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=float).encode("utf-8")).hexdigest()


def art_path(sport):
    return ART_DIR / f"sm1_{sport}.json"


# ------------------------------------------------------------------------------------------------------------- fit
def fit(sport, hcon, as_of=None, out_path=None):
    """Refit the frozen configuration on all eligible rows known at as_of -> artifact dict (written to out_path)."""
    cfg = json.loads((ART_DIR / f"model_config_{sport}.json").read_text(encoding="utf-8"))
    as_of = as_of or now_utc()
    arts = {}
    cur_hl, df = None, None
    for mk in _ordered(sport, cfg["markets"]):
        c = cfg["markets"][mk]
        hl = tuple(c["half_lives"])
        if hl != cur_hl:
            df = None                                            # release the previous frame first
            df = _frame_asof(sport, hcon, hl, as_of)
            df = study._nfl_fill(df) if sport == "nfl" else df
            cur_hl = hl
        el = model.eligible(df, mk)
        tr = df[el & np.isfinite(df.f(f"y_{mk}"))]
        f = study.Fitted(mk, hl)
        study.mean_model(f, tr, tr, mk, sport, list(c["features"]))
        study.fit_family_params(f, tr, mk, sport)
        f.family = c["family"]
        f.cal = tuple(c["cal"])                                   # cal-1 stays the tune-fitted one (frozen)
        conf = f.config()
        conf.pop("mi_hist", None)
        conf["fit_rows"] = int(len(tr))
        conf["fit_games"] = int(len(np.unique(tr["game_id"])))
        arts[mk] = conf
    art = {"model_version": MODEL_VERSION, "sport": sport, "fitted_at": now_utc(), "data_as_of": as_of,
           "config_sha": _sha(cfg)[:16], "dataset": datasets.coverage(hcon).get(sport if sport == "nfl" else "nba"),
           "markets": arts}
    art["sha"] = _sha(art["markets"])[:16]
    p = Path(out_path) if out_path else art_path(sport)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(art, indent=1, sort_keys=True, default=float), encoding="utf-8")
    return art


def _frame_asof(sport, hcon, hl, as_of, upcoming=None, absences=None):
    if sport == "nba":
        return featurize.nba_frame(hcon, h_min=hl[0], h_rate=hl[1], upcoming=upcoming, as_of=as_of,
                                   absences=absences, with_lags=False)
    return featurize.nfl_frame(hcon, h_opp=hl[0], upcoming=upcoming, as_of=as_of, with_lags=False)


def _ordered(sport, cfg_markets):
    """Markets grouped by half-life so only ONE feature frame is held at a time (memory bound)."""
    return sorted(SPORT_MARKETS[sport], key=lambda mk: tuple(cfg_markets[mk]["half_lives"]))


def load_artifact(sport):
    p = art_path(sport)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


# ------------------------------------------------------------------------------------------------- saved inputs db
def inputs_db():
    p = config.DATA_DIR / "model" / "forecasts.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS inputs (forecast_id TEXT PRIMARY KEY, model_version TEXT, league TEXT, "
                "market TEXT, offer_record_id TEXT, artifact_sha TEXT, forecast_at TEXT, row_json TEXT, "
                "market_json TEXT, pmf_lo INTEGER, pmf_json TEXT, policy_json TEXT, created_at TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS inputs_offer ON inputs (offer_record_id)")
    return con


# ---------------------------------------------------------------------------------------------- upcoming rows
def _teams(con, league):
    return {store._rec(r).team_id: store._rec(r).abbr for r in store._latest_rows(con, "team", "league = ?", [league],
                                                                                    None, 1000)}


def _current_team(con, league):
    rows = con.execute("SELECT r.payload FROM records r JOIN (SELECT source, source_key, MAX(revision) rv FROM records "
                       "WHERE late = 0 AND kind='membership' AND player_id LIKE ? GROUP BY source, source_key) z ON "
                       "r.source=z.source AND r.source_key=z.source_key AND r.revision=z.rv WHERE r.kind='membership'",
                       (f"{league}:%",)).fetchall()
    out = {}
    for row in rows:
        m = store._rec(row)
        if m.valid_to is None:
            out[m.player_id] = m.team_id
    return out


def fix_pos_order_on():
    """SPORTS_FIX_POS_ORDER (audit 2026-11-28, default ON since unpark-2 2026-12-20 - pure correctness, 0 of 863
    forecasts change; =0 rolls back): the upcoming row's position is the player's MOST RECENT listing (games.start_utc, then
    game_id) in both leagues. Off: the original query without ORDER BY - SQLite returns nfl_pg / nba_pg in rowid order,
    and nfl_build re-inserts the season's zero-participation snap rows AFTER its stat rows, so an older listing can be
    the last one returned."""
    return os.environ.get("SPORTS_FIX_POS_ORDER", "").strip().lower() not in ("0", "false", "no", "off")


def upcoming_positions(hcon, league):
    """{ds-1 player id: raw position} for the upcoming rows (last row returned wins)."""
    pos = {}
    tbl = "nba_pg" if league == "nba" else "nfl_pg"
    # SCOUT_NFL_TWO_WAY on (sanity 2026-11-05): most recent listing wins - the old query has no ORDER BY, so a player
    # listed under two positions (FB/TE, RB/FB, ...) gets whichever row SQLite returns last; nfl_frame then replaces it
    # with the most frequent mapped position over the player's last NFL_RECENT_POS rows. Off: unchanged.
    # SPORTS_FIX_POS_ORDER on: the same most-recent ordering for both leagues, without the two-way position rule.
    sql = f"SELECT player_id, position FROM {tbl} WHERE position IS NOT NULL AND position != ''"
    if (league == "nfl" and featurize.nfl_two_way_on()) or fix_pos_order_on():
        sql = (f"SELECT p.player_id, p.position FROM {tbl} p LEFT JOIN games g ON g.league = '{league}' AND "
               "g.game_id = p.game_id WHERE p.position IS NOT NULL AND p.position != '' "
               "ORDER BY COALESCE(g.start_utc, ''), p.game_id")
    for r in hcon.execute(sql):
        pos[r["player_id"]] = r["position"]
    return pos


def upcoming_rows(scon, hcon, league, now, *, window=None, research=None):
    """(event, player) pairs of gradable target offers whose event has not started -> ds-1-shaped upcoming rows.
    -> (rows, {(event_id, player_id): ds1 player id}, skipped reasons)."""
    events = {e.event_id: e for _, e in store.events(scon, league)}
    abbr = _teams(scon, league)
    team_of = _current_team(scon, league)
    nfl_games, gsis = {}, {}
    if league == "nfl":
        for r in hcon.execute("SELECT game_id, espn_id, home, away, season, week, season_type FROM games "
                              "WHERE league='nfl' AND espn_id IS NOT NULL"):
            nfl_games[f"nfl:espn:{r['espn_id']}"] = dict(r)
        for r in hcon.execute("SELECT gsis_id, espn_id FROM nfl_ids WHERE espn_id IS NOT NULL AND espn_id != ''"):
            gsis.setdefault(str(r["espn_id"]), []).append(r["gsis_id"])
    pos = upcoming_positions(hcon, league)
    # rs-1204: newest STARTED game per team (in progress / final not yet in the history) -> rest of the next game
    last_started = started_games.last_started_by_team(events.values(), now) if started_games.on() else None
    public = ({}, {}, {})
    # Historical offers cannot create an upcoming player row. Read the current
    # revision for upcoming events, without a history-size-dependent row cap.
    slate_ids = [eid for eid, event in events.items() if event.start_utc and event.start_utc > now]
    for rid, o in _slate_offers(scon, league, slate_ids, platforms=TARGETS, window=window):
        if o.platform not in TARGETS:
            continue
        ok, why = capabilities.gate(o)
        ev = events.get(o.event_id)
        if ev is None or not ev.start_utc or ev.start_utc <= now or capabilities.pickem_locked(o, now):
            continue
        if ok:
            rows, idmap, skipped = public
        elif (research is not None and league == "nfl" and o.stat in research["markets"]
              and o.player_id and o.scope == "full_game" and o.availability == "open"
              and o.offered_sides() and ev.status not in ("live", "in_progress", "final", "cancelled")):
            # Use the same event, team and single-GSIS checks on players who
            # ONLY have research markets. Do not add them to any live model.
            if len(research["offers"]) >= 2500:
                research["limit"] += 1
                continue
            research["offers"].append((rid, o))
            research["events"][o.event_id] = ev
            rows, idmap, skipped = research["maps"]
        else:
            continue
        key = (o.event_id, o.player_id)
        if key in idmap or key in skipped:
            continue
        team_id = team_of.get(o.player_id)
        if team_id not in (ev.home_team_id, ev.away_team_id):
            skipped[key] = "player's current ESPN team is not in this event"
            continue
        home = 1 if team_id == ev.home_team_id else 0
        opp_id = ev.away_team_id if home else ev.home_team_id
        if league == "nba":
            pid = o.player_id
            gid, team, opp = o.event_id, abbr.get(team_id), abbr.get(opp_id)
            extra = {"season": ev.season, "season_type": ev.season_type}
        else:
            g = nfl_games.get(o.event_id)
            ids = gsis.get(o.player_id.split(":")[-1], [])
            if not g or len(ids) != 1:
                skipped[key] = "no nflverse game for this ESPN event" if not g else "ESPN id not mapped to one gsis id"
                continue
            pid, gid = ids[0], g["game_id"]
            team, opp = (g["home"], g["away"]) if home else (g["away"], g["home"])
            extra = {"season": g["season"], "week": g["week"], "season_type": g["season_type"]}
        if not team or not opp:
            skipped[key] = "team abbreviation unknown"
            continue
        rows[key] = {"game_id": gid, "player_id": pid, "team": team, "opp": opp, "home": home,
                     "start_utc": ev.start_utc, "position": pos.get(pid, ""), **extra}
        if last_started is not None:                   # rs-1204 (keys absent with SPORTS_REST_STARTED_1204=0)
            rows[key]["prev_started_utc"] = last_started.get(team_id)
            rows[key]["opp_prev_started_utc"] = last_started.get(opp_id)
        idmap[key] = pid
    return list(public[0].values()), public[1], public[2]


REPORT_MAX_AGE_H = 24


def listed_injuries(scon, league, at):
    """{player id: injury record} of the ESPN report entries in the NEWEST report read known at `at` (sports/availability
    current(): judged by each record's newest sighting last_seen_at, never the first-observed time in its payload - an
    unchanged Out entry stays listed for as long as ESPN lists it; one ESPN dropped leaves at the next read). {} when
    the newest read is older than REPORT_MAX_AGE_H."""
    from .. import availability
    recs = []
    for r in store._latest_rows(scon, "context", "league = ?", [league], at, 20000):
        if (r["source_key"] or "").split("|", 1)[0] != "injury":
            continue
        try:
            ls = r["last_seen_at"]
        except (KeyError, IndexError):
            ls = None
        recs.append((store._rec(r), ls))
    return availability.current(recs, at)[1]


def injury_absences(scon, league, rows, forecast_at):
    """{(game_id, team): [ds-1 player ids listed Out]} from the ESPN injury report in the store: the entries in the
    newest report read (listed_injuries), read within REPORT_MAX_AGE_H; a team without a fresh report -> None (unknown)."""
    if league != "nba":
        return {}
    fresh = list(listed_injuries(scon, league, forecast_at).values())
    team_of = _current_team(scon, league)
    abbr = _teams(scon, league)
    seen_report = bool(fresh)                     # ESPN publishes one league-wide report: a fresh read covers every team
    out_by_team = {}
    for c in fresh:
        if c.status == "out" and c.present == "yes":
            t = abbr.get(team_of.get(c.subject_id))
            if t:
                out_by_team.setdefault(t, []).append(c.subject_id)
    res = {}
    for r in rows:
        for team in (r["team"], r["opp"]):
            res[(r["game_id"], team)] = out_by_team.get(team, []) if seen_report else None
    return res


# ---------------------------------------------------------------------------------------------- forecasting
def _row_dict(df, i):
    out = {}
    for c, v in df.cols.items():
        x = v[i]
        out[c] = None if (isinstance(x, float) and x != x) else (x.item() if hasattr(x, "item") else x)
    return out


def pmf_from_row(art_m, row, market_key, sport, fitted=None):
    """The calibrated PMF for one saved row (replay path: no dataset needed)."""
    f = fitted if fitted is not None else study.from_config(art_m)
    one = Frame({k: np.array([np.nan if v is None else v], dtype=float) if isinstance(v, (int, float)) or v is None
                 else np.array([v], dtype=object) for k, v in row.items()})
    p, mu = study.pmf_for(f, one, market_key, sport)
    return p[0], float(mu[0])


def _validation_state(model_version, market_key):
    reg = registry()
    return (reg.get("versions", {}).get(model_version, {}).get("validation", {}) or {}).get(market_key,
                                                                                             "unvalidated")


def registry():
    p = ART_DIR / "registry.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def build_forecast(o, rid, forecast_at, model_version, artifact_version, pmf, lo, mean, input_ids, codes,
                   data_version, calibration_version, extra_dist=(), vstate=None):
    ks = np.arange(lo, lo + len(pmf))
    po, pu, pp = dists.line_probs(pmf, lo, o.line)
    sides = o.offered_sides()
    pol = grade_policy.apply(po, pu, sides, vstate or _validation_state(model_version, o.stat), mean=mean, line=o.line)
    dec = 1 - pp
    med = float(dists.quantile(pmf[None, :], ks.astype(float), 0.5)[0])
    fc = Forecast.build(
        offers={rid: o},
        forecast_at=forecast_at, league=o.league, event_id=o.event_id, player_id=o.player_id,
        player_key=o.player_key, stat=o.stat, scope=o.scope, line=o.line, offer_snapshot_ids=(rid,),
        input_snapshot_ids=tuple(input_ids), model_version=model_version, artifact_version=artifact_version,
        data_version=data_version, calibration_version=calibration_version, grade_policy_version=GRADE_POLICY_VERSION,
        projection_mean=round(float(mean), 6), projection_median=med,
        distribution=(("family", "pmf"), ("pmf_lo", int(lo)), ("pmf_sha", _sha([round(float(x), 15) for x in pmf])[:16]))
        + tuple(extra_dist),
        p_over=po, p_under=pu, p_push=pp, p_over_given_no_push=min(1.0, po / dec) if dec > 0 else None,
        p_under_given_no_push=min(1.0, pu / dec) if dec > 0 else None, sides_available=sides,
        chosen_side=pol["chosen_side"], grade=pol["grade"], stake_units=pol["stake_units"],
        stake_policy_version=STAKE_POLICY_VERSION, reason_codes=tuple(codes) + (f"gp:{pol['validation_state']}",
                                                                              f"gp_band:{pol['band']}"),
        seed=0, research_only=True, observed_at=forecast_at, known_at=forecast_at)
    return fc, pol


def _slate_offers(scon, league, event_ids, *, window=None, **filters):
    """Read current offers only for the forecast slate, not historical events.

    Use the board's current hot-slate reader: resolve each identity's latest
    revision before checking its event, so a corrected link cannot resurrect an
    old line. Archived historical offers are not new forecast candidates.
    """
    from ..snapshots import _slate_offers as read_slate
    from . import astra
    ids = set(event_ids)
    cut = now_utc()
    check = astra.runtime.enabled()
    if window is None:
        rows = read_slate(scon, league, ids, cut)
    else:
        if window.db is not scon or window.league != league:
            raise ValueError("cross-league or cross-connection slate")
        rows = ((rid, offer, None) for rid, offer in window.read(ids, cut))
    for rid, offer, meta in rows:
        if offer.event_id not in ids:
            continue
        if filters.get("stat") is not None and offer.stat != filters["stat"]:
            continue
        if filters.get("platforms") is not None and offer.platform not in filters["platforms"]:
            continue
        if offer.platform in (filters.get("exclude_platforms") or ()):
            continue
        if check and astra.price_limit(offer.platform) is not None:
            seen = window.times(rid)[0] if window is not None else meta.get("last_seen_at")
            if astra.overdue(offer.platform, seen or offer.observed_at, cut):
                continue
        yield rid, offer



def _target_slate_by_market(scon, league, event_ids, markets, *, window=None):
    """Read the current target slate once; release each market after consumption.

    Keep the canonical latest-revision reader and its order. Materializing before
    writes also avoids retaining a WAL read snapshot across forecast inserts.
    """
    grouped = {mk: [] for mk in markets}
    if grouped:
        for rid, offer in _slate_offers(scon, league, event_ids, platforms=TARGETS, window=window):
            if offer.stat in grouped:
                grouped[offer.stat].append((rid, offer))
    return grouped


# fwd-speed-1212 (model-forward 829.9 / 900.0 / 900.1 s against its 900 s kill on 2026-12-12; live stamps of the 21:18Z
# run: NBA done +257 s, NFL +671 s, killed in the post-league tail before the snapshot was published). Profile on a
# live-shaped fixture (6.8k PP + 1.4k UD NBA targets, 8k + 4.4k NFL, ~45k book quotes; steady-state 30-min run): store.put
# 105 s of 300 s - one BEGIN IMMEDIATE + COMMIT (a WAL sync) per forecast, 7 forecasts per target offer, re-confirmed
# ("unchanged") ones included - and mi-1's golden-section fit 70 s, run again for every target whose sm-1 PMF and market
# sources equal an earlier target's (PrizePicks and Underdog at one line). Both cuts below leave every stored byte as it
# was: the same puts in the same order (only the commit points move) and mi-1 reused only for EXACTLY equal inputs.
# Fixture, same machine: steady-state run 302.1 -> 186.2 s (put 106 -> 26 s, mi-1 fits 6,246 -> 3,275 / 71 -> 35 s,
# row_meta 123,906 -> 49,453 reads), peak RSS 458 -> 457 MB; every stored row and snapshot file identical (PYTHONHASHSEED
# pinned: featurize._team_absence sums a set-ordered list, so two processes differ in the last bit with or without this).
PUT_BATCH = 200             # forecasts per write transaction (SPORTS_FORECAST_PUT_BATCH; <= 1 = one commit per forecast)
PUT_BATCH_S = 2.0           # ... and never a write lock held longer than this (SPORTS_FORECAST_PUT_BATCH_S)


def _env_num(name, default, cast=float):
    try:
        return cast(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default


class _PutBatch:
    """store.put for one league's forecasts, committed every PUT_BATCH puts / PUT_BATCH_S seconds instead of after each
    one. Same _put calls in the same order, so the same rows; a ContractError is raised by store.put before _put writes
    anything, so the open transaction keeps only whole forecasts. Any other error leaves forecast_league with the batch
    open and fwd.run's connection close rolls it back (made again by the next run; the scheduler's kill drops an open
    batch the same way - at most one batch, never a half-written forecast). The books job
    (beside_exclusive) waits at most PUT_BATCH_S for the write lock (its busy timeout is 30 s)."""

    def __init__(self, con, size=None, max_s=None, after_commit=None, known=None):
        import time
        self._time = time.monotonic
        self.con = con
        self.known = known                  # sports-fast-1223: forward_known.Known, or None
        self.after_commit = after_commit    # audit-1215 #0: the saved inputs of forecasts just committed
        self.size = int(_env_num("SPORTS_FORECAST_PUT_BATCH", PUT_BATCH, int) if size is None else size)
        self.max_s = float(_env_num("SPORTS_FORECAST_PUT_BATCH_S", PUT_BATCH_S) if max_s is None else max_s)
        self.n, self.t0, self.commits = 0, None, 0

    def put(self, rec):
        if self.size <= 1:
            self.commits += 1
            res = store.put(self.con, rec)
            if self.after_commit is not None:
                self.after_commit()
            return res
        if self.t0 is None:
            self.t0 = self._time()
        res = self.known.again(self.con, rec) if self.known is not None else None
        if res is None:
            res = store.put(self.con, rec, commit=False)
            if self.known is not None:
                self.known.made(res)
        self.n += 1
        if self.n >= self.size or self._time() - self.t0 >= self.max_s:
            self.commit()
        return res

    def commit(self):
        if self.con.in_transaction:
            self.con.commit()
            self.commits += 1
            if self.after_commit is not None:
                self.after_commit()
        self.n, self.t0 = 0, None


def inputs_heal_on():
    """SPORTS_AUDIT1215_INPUTS_HEAL (audit-1215 #0 follow-up, default ON since unpark-2 2026-12-20 - data correctness;
    =0 rolls back): a healed saved-inputs row gives its forecast
    a PMF, which moves the chances / letters of sibling line-read pick'em lines (snapshots with_pmf_for -> scout_line_reads
    -> guard_row). Off: no heal read or write - base behaviour."""
    return os.environ.get("SPORTS_AUDIT1215_INPUTS_HEAL", "").strip().lower() not in ("0", "false", "no", "off")


def _missing_inputs_at(scon, icon, res, known=None):
    """audit-1215 #0: a forecast made again from unchanged inputs ('unchanged') whose saved inputs row is missing (a run
    killed between its forecast commit and its inputs commit) -> the STORED forecast's forecast_at, so the row is written
    once, as it would have been; else None. Same input key = same row / PMF / policy; nothing else is read or written.
    Only with SPORTS_AUDIT1215_INPUTS_HEAL on (inputs_heal_on); off -> None, nothing read."""
    if not inputs_heal_on() or res.get("status") != "unchanged" or (known is not None and known.inputs_seen(res)):
        return None
    if icon.execute("SELECT 1 FROM inputs WHERE forecast_id = ?", (res["record_id"],)).fetchone():
        if known is not None:
            known.inputs_seen(res, True)
        return None
    return getattr(store.get(scon, res["record_id"]), "forecast_at", None)


def _assert_known(scon, ids, forecast_at, known):
    """store.assert_known_before with each record's known_at read once per run (`known`: rid -> known_at). A stored
    revision's known_at never changes (a re-sighting updates last_seen_at / seen_count only; archiving moves the row
    as is), and a rid that failed is never cached, so the same ids raise the same LeakageError as before."""
    bad, seen = [], {}
    for rid in ids:                                     # store.assert_known_before's loop and messages, read once
        if rid in known:
            continue
        m = store.row_meta(scon, rid)
        if m is None:
            bad.append(f"{rid}: unknown record")
        elif m["known_at"] > forecast_at:
            bad.append(f"{rid}: known_at {m['known_at']} > forecast_at {forecast_at}")
        else:
            seen[rid] = m["known_at"]
    if bad:
        raise store.LeakageError("; ".join(bad[:5]))
    known.update(seen)
    return True


def _mi_memo(memo, pmf, lo, mean, per_c):
    """market.market_informed for exactly these inputs, computed once per league run: the key is the PMF's bytes, its
    support start, the mean and every (source, line, p) in per_c's own order (the loss sums in that order)."""
    key = (pmf.dtype.str, pmf.shape, pmf.tobytes(), int(lo), float(mean),
           tuple((s, v[1], v[2]) for s, v in per_c.items()))
    if key not in memo:
        memo[key] = market.market_informed(pmf, lo, mean, per_c)
    hit = memo[key]
    return None if hit is None else (hit[0].copy(), hit[1])


@contextmanager
def _scoped_prices(view):
    """The runner alone owns the bridge to the optional comparison writer."""
    from . import fwdrec
    if view is not None:
        from gradecore import volume_prices
    token = fwdrec._price_writer.set(volume_prices.begin if view is not None else None)
    try:
        if view is None:
            yield
        else:
            with volume_prices.current(view):
                yield
    finally:
        fwdrec._price_writer.reset(token)


def _extra_nfl(league, markets, out):
    if league == "nfl":
        try:
            from . import nop1
            if nop1.enabled():
                return dict(markets=set(nop1.MARKETS) - set(markets), maps=({}, {}, {}), offers=[], events={}, limit=0)
        except Exception as exc:
            out["shadow_nop1"] = {"error": type(exc).__name__}
    return None


def _finish_extra(scon, hcon, forecast_at, extra, out, log):
    if not extra or not extra["offers"]:
        return
    try:
        from . import nop1
        rows, ids, skipped = extra["maps"]
        events = extra["events"]
        with _scoped_prices(extra.get("price_view")):
            report = nop1.record(scon, hcon, forecast_at, extra["offers"], list(rows.values()), ids, events, log=log)
        if report is not None:
            out["shadow_nop1"] = dict(report, unmapped_pairs=len(skipped), limit=extra["limit"])
    except Exception as exc:
        out["shadow_nop1"] = {"error": type(exc).__name__}


def forecast_league(scon, hcon, league, forecast_at=None, log=print):
    """sm-1 + mi-1 + mc-1 + single-source market forecasts for every gradable target offer of `league`."""
    forecast_at = forecast_at or now_utc()
    art = load_artifact(league)
    if art is None:
        return {"error": f"no artifact for {league}: run `train fit` first"}
    from . import forward_frames, forward_known, forward_read, forward_slate
    from time import perf_counter
    step_start = perf_counter()
    spent = {}

    def step(name):
        nonlocal step_start
        t = perf_counter()
        spent[name] = spent.get(name, 0.) + (t-step_start)
        step_start = t

    window = forward_slate.open_window(scon, league)
    out = {"league": league, "forecast_at": forecast_at, "artifact": art["sha"],
           "skipped": {}, "written": {}, "unchanged": {}, "no_forecast": {}}
    extra = _extra_nfl(league, art["markets"], out)
    up, idmap, skipped = upcoming_rows(scon, hcon, league, forecast_at, window=window, research=extra)
    price_view = None
    try:
        from gradecore import volume_prices
        price_view = volume_prices.collect(window, forecast_at)
        if price_view:
            out["volume_prices"] = dict(targets=len(price_view.targets), markets=len(price_view.sources))
        if extra is not None:
            extra["price_view"] = price_view
    except Exception as exc:
        out["volume_prices"] = {"error": type(exc).__name__}
    if getattr(window, "report", None):                  # sports-fast-1223: did the kept slate answer, and why not
        out["slate_read"] = dict(window.report)
        if window.why:
            out["slate_read_why"] = window.why
    step("slate")
    out["upcoming_rows"] = len(up)
    for why in skipped.values():
        out["skipped"][why] = out["skipped"].get(why, 0) + 1
    # per (event|player[|stat]) reason no Scout forecast was made - read by the UI snapshot (sports/forecast_detail)
    out["why_none"] = {f"{k[0]}|{k[1]}": why for k, why in skipped.items()}
    if not up:
        del window
        _finish_extra(scon, hcon, forecast_at, extra, out, log)
        return out
    events = {e.event_id: e for _, e in store.events(scon, league)}
    quotes = {}
    # market quotes are the non-target offers: read just those (same rows, same order - store.iter_offers)
    # AU reference feeds are deliberately not model inputs. Exclude them in SQL
    # so adding display coverage cannot accumulate unused quotes in this worker.
    for rid, q in _slate_offers(scon, league, (key[0] for key in idmap),
                                   window=window, exclude_platforms=TARGETS + ("unibet_au", "pointsbet_au", "hardrockbet")):
        if (q.event_id, q.player_id) not in idmap or q.stat not in SPORT_MARKETS[league]:
            continue
        if window is not None:
            observed, updated = window.times(rid)
        else:
            meta = store.row_meta(scon, rid)
            observed, updated = meta.get("last_seen_at"), meta.get("last_source_updated_at")
        quotes.setdefault((q.event_id, q.player_id, q.stat), []).append((rid, q, observed, updated))
    step("books")
    absences = injury_absences(scon, league, up, forecast_at)
    out["injury_report"] = "fresh ESPN report" if any(v is not None for v in absences.values()) else         ("no fresh report: same-game absence unknown" if league == "nba" else "not used")
    mcfg = market_config()
    dnp = mcfg.get("dnp_share", {}).get(league, 0.0)
    icon = inputs_db()
    rec = _shadow_recorder(scon, hcon, league, forecast_at, absences, up)      # sm-2 SHADOW (REGISTER A5 7), never shown
    rec2 = _nflv2_recorder(scon, hcon, league, forecast_at, up, rec)           # sm-nfl-2 SHADOW (REGISTER A6 6)
    rec3 = _sn1_recorder(league, forecast_at)                                  # sn-1 SHADOW (REGISTER A11 2)
    rec4 = _nrm1_recorder(league, forecast_at)                                 # nrm-1 SHADOW (REGISTER A12 2)
    rec5 = _ro1_recorder(hcon, league, forecast_at, art["sha"], len(art["markets"]))   # ro-1 CAPTURE (proposed A15)
    rec6 = _rvs1_recorder(scon, hcon, league, forecast_at, log)                # rvs-1 SHADOW (REGISTER A16)
    rec7 = _fwd_recorder(scon, hcon, league, forecast_at, log, events=events)   # nmr-1 / rvs-2 SHADOW
    rotation_rows = None
    if league == "nba" and (os.getenv("RENDER_SERVICE_ID") or os.getenv("SPORTS_NBA_ROTATION") == "1"):
        from .. import nba_rotation
        if nba_rotation.enabled():
            rotation_rows = {}
    if rec7 is not None:
        try:
            from gradecore import market_rivals
            rec7.rivals = market_rivals.begin(rec7, quotes, (eid for eid, _ in idmap))
        except Exception as exc:
            out["rivals_unavailable"] = type(exc).__name__
        if getattr(rec7, "rivals", None) is not None:
            try:
                from forecast_feedback import market_recheck
                out["market_recheck"] = market_recheck.capture(rec7, window, events)
            except Exception as exc:
                out["market_recheck"] = {"error": type(exc).__name__}
    tw = _tw1(league, art["sha"])                                             # tw-1 per-market layer (REGISTER A7 8)
    f12 = (nflfix.F12Recorder(forecast_at) if league == "nfl" and (nflfix.f12_on() or nflfix.rush1_on())
           else None)                                                         # F12 / rush-1 SHADOW log (both off)
    cap = league == "nfl" and nflfix.cap_on()                    # pc-cap (audit_1121 r2, default OFF)
    if tw is not None:
        out["tw1"] = {"sha": tw["sha"], "markets": sorted(tw["markets"])}
    targets = _target_slate_by_market(scon, league, (key[0] for key in idmap), art["markets"], window=window)
    late = None                                  # fwd-read-1217: only the NBA shadow pass reads the slate again
    if league == "nba" and window is not None and forward_read.delta_on() and capabilities.nba_stats8_shadow_on():
        late = window
        late.only(TARGETS)                       # its two apps' rows; the books' rows are released here as before
    del window
    step("preparation")
    cur_hl, df = None, None
    # fwd-speed-1212: same rows, fewer commits / reads / fits. An error that leaves this function also leaves its batch
    # open: fwd.run's store.opened() closes the connection, which rolls the open batch back.
    # audit-1215 #0: saved inputs committed with each forecast batch only with SPORTS_AUDIT1215_INPUTS_HEAL on; off = the
    # per-market icon.commit() below stays the only inputs commit (what survives a mid-market kill is unchanged)
    heal = inputs_heal_on()
    stored = forward_known.Known(league) if forward_known.on() else None    # what the last run found stored already
    batch, known, mi_memo = _PutBatch(scon, after_commit=icon.commit if heal else None, known=stored), {}, {}
    up_idx = {}
    for r in up:
        up_idx.setdefault((r["player_id"], r["start_utc"]), r)
    frames = forward_frames.Frames(league, hcon, forecast_at, up, absences,
                                   (art["markets"][mk]["half_lives"] for mk in _ordered(league, art["markets"])))
    for mk in _ordered(league, art["markets"]):
        sh_items, sm1_probs, ro1_items = [], {}, []
        rvs1_items = []
        fwd_items = []
        am = art["markets"][mk]
        hl = tuple(am["half_lives"])
        if hl != cur_hl:
            df = None
            df = frames.get(hl)
            df = study._nfl_fill(df) if league == "nfl" else df
            cur_hl = hl
        upi = np.flatnonzero(df["is_up"] == 1)
        el = model.eligible(df, mk)
        rowpos = {(df["game_id"][i], df["player_id"][i]): i for i in upi}
        f = study.from_config(am)
        lo, ks = dists.grid(mk)
        # each forecast's PMF is computed from its OWN saved row (pmf_from_row) - exactly the replay path, so a
        # replay is bit-identical (a batched matrix product rounds the last bit differently from a one-row one)
        pmf_of, base_of = {}, {}
        tw_m = (tw or {}).get("markets", {}).get(mk)
        step("features")
        for i in upi:
            pmf_i, mu_i = pmf_from_row(am, _row_dict(df, i), mk, league, fitted=f)
            gk_i = (df["game_id"][i], df["player_id"][i])
            base_of[gk_i] = pmf_i                                  # frozen sm-1 (the shadows compare with this)
            if tw_m:
                pmf_i, _ = _tw1_layer(tw, mk, pmf_i, lo)
                mu_i = float(dists.mean_of(pmf_i[None, :], ks)[0])
            pmf_of[gk_i] = (pmf_i, mu_i, bool(el[i]))
        step("distribution")
        # list(): read the offers BEFORE writing (2026-11-08). The streaming cursor held one WAL read snapshot across
        # the store.put calls below; once the books job (beside_exclusive since 2026-11-06) committed, that stale
        # snapshot could not become a write transaction -> "database is locked" (SQLITE_BUSY_SNAPSHOT, no busy wait)
        # and model-forward exited 1. Same query, same rows, same order: forecasts unchanged.
        for rid, o in targets.pop(mk, ()):
            if o.platform not in TARGETS or (o.event_id, o.player_id) not in idmap:
                continue
            ok, _ = capabilities.gate(o)
            ev = events.get(o.event_id)
            if not ok or ev is None or ev.start_utc <= forecast_at or capabilities.pickem_locked(o, forecast_at):
                continue
            urow = up_idx.get((idmap[(o.event_id, o.player_id)], ev.start_utc))
            gk = (urow["game_id"], urow["player_id"]) if urow else None
            if gk not in pmf_of:
                out["why_none"][f"{o.event_id}|{o.player_id}|{mk}"] = (
                    "player not in this run's upcoming rows" if urow is None else
                    "no player-history row for this player and game (history missing or unmapped)")
                continue
            pmf, mean, eligible = pmf_of[gk]
            row = _row_dict(df, rowpos[gk])
            codes = ["statistical_only", "deterministic_quadrature"]
            if not eligible:
                codes.append("outside_validated_population")
            dq = row.get("prior_n") or 0
            if (league == "nba" and dq < 10) or (league == "nfl" and dq < 6):
                codes.append("thin_history")
            if league == "nba" and row.get("absent_share") is None:
                codes.append("teammate_absence_unknown")
            data_version = "ds-1:" + _sha(row)[:16]
            written = []
            av, cv = f"sm-1:{art['sha']}", f"cal-1:{am['cal'][0]:g},{am['cal'][1]:g}"
            if tw_m:                                     # tw-1 switched market (A7 8): exact version in the record
                av, cv = f"{av}+tw-1:{tw['sha']}", _tw1_layer(tw, mk, base_of[gk], lo)[1]["calibration_version"]
                codes.append("tw-1")
            pmf_o = pmf                                  # pc-cap repairs only this offer's sm-1 PMF (mi-1 keeps pmf)
            if cap:
                try:
                    pmf_o, w_cap = nflfix.cap_repair(pmf, lo, o.line)
                except Exception:                       # noqa: BLE001 - a repair failure keeps the raw PMF
                    pmf_o, w_cap = pmf, 0.0
                if w_cap > 0:
                    codes.append(nflfix.CAP_CODE)
            shown_mean, code = shown_projection_mean(pmf_o, ks, mean, bool(tw_m))
            if code:
                codes.append(code)
            fc, pol = build_forecast(o, rid, forecast_at, MODEL_VERSION, av, pmf_o, lo, shown_mean, (rid,),
                                     codes, data_version, cv, (("family_fit", am["family"]),))
            written.append(("sm-1", fc, pol, pmf_o, {"row": row}))
            if f12 is not None:
                f12.add(fc, o, row, pmf, lo)
            sh_items.append((rid, o, gk, pol.get("chosen_p")))
            sm1_probs[rid] = (fc.p_over, fc.p_under, fc.p_push) if not tw_m else dists.line_probs(base_of[gk], lo,
                                                                                                    o.line)
            step("target")
            # market candidates on the same offer
            per, reasons = market.eligible_quotes(o, quotes.get((o.event_id, o.player_id, o.stat), []), events,
                                                  forecast_at, dnp)
            # mi-1 and mc-1 combine exactly the registered sources (section 10); a direct book feed (amendment A4) is
            # only ever its own single-source candidate mkt-<book>. With no direct-book quote per_c == per: unchanged
            per_c = market.consensus_sources(per)
            qids = tuple(v[0] for v in per_c.values())
            if per:
                mi = _mi_memo(mi_memo, pmf, lo, mean, per_c) if per_c else None
                if mi is not None:
                    pmf_mi, cfac = mi
                    fc2, pol2 = build_forecast(o, rid, forecast_at, MARKET_INFORMED_VERSION, av,
                                               pmf_mi, lo, float(dists.mean_of(pmf_mi[None, :], ks)[0]),
                                               (rid,) + qids, ["market_informed", "sources:" + "+".join(sorted(per_c))],
                                               data_version, f"mi-1:c={cfac:.6f}")
                    written.append(("mi-1", fc2, pol2, pmf_mi, {"row": row, "sources": per_c}))
                for name, srcs in ([(market.VERSION_CONSENSUS, None)] if per_c else []) + \
                        [(f"mkt-{s}", [s]) for s in sorted(per)]:
                    res = market.consensus(o, per_c if name == market.VERSION_CONSENSUS else per, srcs)
                    if res is None:
                        continue
                    po, pu, pp, used = res
                    fc3 = _market_forecast(o, rid, forecast_at, name, po, pu, pp, (rid,) + tuple(per[s][0] for s in used),
                                           used, mcfg)
                    pol3 = grade_policy.apply(po, pu, o.offered_sides(), _validation_state(name, o.stat))
                    written.append((name, fc3, pol3, None, {"sources": {s: per[s] for s in used}}))
            else:
                out["no_forecast"]["market: " + (reasons[0].split(": ", 1)[-1] if reasons else "no quote")] = \
                    out["no_forecast"].get("market: " + (reasons[0].split(": ", 1)[-1] if reasons else "no quote"), 0) + 1
            step("market_fit")
            for name, fcx, polx, pmfx, inp in written:
                _assert_known(scon, fcx.input_snapshot_ids, forecast_at, known)
                try:
                    res = batch.put(fcx)
                except ContractError as e:          # one invalid record never stops the whole run: skip, count, log
                    k = f"{name}|{mk}"
                    out.setdefault("contract_errors", {})[k] = out.get("contract_errors", {}).get(k, 0) + 1
                    log({"league": league, "market": mk, "model": name, "offer": rid, "contract_error": str(e)[:300]})
                    continue
                if name == 'sm-1' and os.getenv('SCOUT_GRADECORE_SHADOW', '0') == '1':
                    from gradecore.capture import capture
                    # the mc-1 consensus written in this same run is the saved market quote of the shadow (flag on only)
                    mc = next((w[1] for w in written if w[0] == market.VERSION_CONSENSUS), None)
                    capture(scon, 'sports', fcx, o, events[o.event_id].start_utc if o.event_id in events else None, mc)
                if name == "sm-1" and rec5 is not None:   # ro-1 capture: the exact live revision (read-only link)
                    ro1_items.append((rid, o, gk, urow["team"], res["record_id"], res["status"], fcx))
                if name == "sm-1" and rec6 is not None and mk == "rush_att":   # rvs-1: the stored sm-1 revision
                    rvs1_items.append((rid, o, urow, res["record_id"], fcx))
                if name == "sm-1" and rec7 is not None and mk in rec7.MARKETS:   # nmr-1 / rvs-2: the stored revision
                    fwd_items.append((rid, o, urow, res["record_id"], fcx))
                healed_at = _missing_inputs_at(scon, icon, res, stored if batch.size > 1 else None)
                if res["status"] == "inserted" or healed_at:
                    icon.execute("INSERT OR IGNORE INTO inputs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (res["record_id"] if healed_at else fcx.forecast_id, name, league, mk, rid,
                                  art["sha"], healed_at or forecast_at,
                                  json.dumps(inp.get("row"), default=str),
                                  json.dumps(inp.get("sources"), default=str), lo if pmfx is not None else None,
                                  json.dumps([float(x) for x in pmfx]) if pmfx is not None else None,
                                  json.dumps(polx, default=str), now_utc()))
                    if heal and batch.n == 0:       # this put just committed its batch: its own inputs row goes with it
                        icon.commit()
                out["written"][name] = out["written"].get(name, 0) + (1 if res["status"] == "inserted" else 0)
                if res["status"] == "unchanged":
                    out["unchanged"][name] = out["unchanged"].get(name, 0) + 1
                if fcx.grade is not None or (fcx.stake_units or 0) > 0:     # sports-gp-1: withheld until gate F
                    out["graded_or_staked"] = out.get("graded_or_staked", 0) + 1
            step("storage")
        batch.commit()                                  # the market's forecasts before its saved inputs / recorders
        icon.commit()
        step("commits")
        if rec is not None:
            rec.market(mk, df, hl, rowpos, sh_items, events)
        if rec2 is not None:
            rec2.market(mk, df, hl, rowpos, sh_items, events, sm1_probs)
        if rec3 is not None:
            rec3.market(mk, df, hl, rowpos, sh_items, events, base_of, pmf_of)
        if rec4 is not None:
            rec4.market(mk, df, hl, rowpos, sh_items, events, base_of, pmf_of)
        if rec5 is not None:
            rec5.market(scon, mk, ro1_items, events, icon)   # icon read only: is the revision still the served one
        if rec6 is not None:
            rec6.market(mk, rvs1_items, events)             # writes rvs1_* tables of shadow.db only; never raises
        if rec7 is not None:
            # Reuse the independent distributions and the actual prices from this pass.
            # Let go of them before the next market. No new reads or long-lived cache.
            if hasattr(rec7, "_law_inputs"):
                rec7._law_inputs = (quotes, pmf_of, lo)
            try:
                rec7.market(mk, fwd_items, events)
            finally:
                if hasattr(rec7, "_law_inputs"):
                    rec7._law_inputs = None
            if rotation_rows is not None:
                try:
                    nba_rotation.collect(rotation_rows, rec7, mk, fwd_items, events)
                except Exception as exc:
                    out.setdefault("rotation_errors", {})[mk] = type(exc).__name__
        log({"league": league, "market": mk, "written": out["written"]})
        step("recorders")
    out["put_commits"] = batch.commits
    if stored is not None:
        stored.save(scon)
        out["known_forecasts"] = stored.hits
    if league == "nba" and capabilities.nba_stats8_markets():
        try:                                     # NBA_STATS8=1 only: nba8-1 for the passed stats; never breaks sm-1
            _nba8_league(scon, hcon, forecast_at, up, idmap, events, out, icon, log)
        except Exception as e:                   # noqa: BLE001
            out["nba8_error"] = str(e)[:300]
            log({"league": league, "nba8_error": str(e)[:300]})
    if league == "nba" and capabilities.nba_stats8_shadow_on():
        try:                                     # nba8-1 SHADOW (shadow.db only, never shown); never breaks sm-1
            rechecked = [] if rec7 is not None and _nba8_recheck_on() else None
            out["shadow_nba8"] = _nba8_shadow(scon, hcon, forecast_at, idmap, events, rechecked=rechecked, window=late)
            if rec7 is not None and (rechecked or out["shadow_nba8"].get("written", 0)):
                try:
                    from . import n8r1
                    with _scoped_prices(price_view):
                        joint_report = n8r1.run(rec7, up, rechecked=rechecked)
                    if joint_report:
                        out["shadow_n8r1"] = joint_report
                except Exception as exc:
                    out["shadow_n8r1"] = {"error": type(exc).__name__}
        except Exception as e:                   # noqa: BLE001
            out["shadow_nba8"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    icon.close()
    if f12 is not None:
        out["shadow_f12"] = f12.close()
    if rec is not None:
        out["shadow"] = rec.close()
    if rec2 is not None:
        out["shadow_nflv2"] = rec2.close()
    if rec3 is not None:
        out["shadow_sn1"] = rec3.close()
    if rec4 is not None:
        out["shadow_nrm1"] = rec4.close()
    if rec5 is not None:
        out["shadow_ro1"] = rec5.close()
    if rec6 is not None:
        out["shadow_rvs1"] = rec6.close()
    if rec7 is not None:
        out["shadow_" + rec7.PREFIX] = rec7.close()
    _finish_extra(scon, hcon, forecast_at, extra, out, log)
    if rotation_rows is not None:
        try:
            out["rotation"] = nba_rotation.publish(rotation_rows, forecast_at)
        except Exception as exc:
            out["rotation"] = {"error": type(exc).__name__}
    step("additional")
    out["phase_seconds"] = {k:round(v, 3) for k,v in spent.items()}
    return out


NBA8_COLS = ("min", "pts", "reb", "ast", "stl", "blk", "tov")


def nba8_logs(hcon, player_id, before):
    """nba8-1 inputs for one player: ds-1 PLAYED games (min > 0) that started before `before`, oldest -> newest, and
    the player's latest listed position. Same rows the real-line walk-forward read (round2/nba-stats/score_wf.py)."""
    logs, pos = [], None
    for r in hcon.execute("SELECT p.position, p.played, p.min, p.pts, p.reb, p.ast, p.stl, p.blk, p.tov, g.start_utc "
                          "FROM nba_pg p JOIN games g ON g.league = 'nba' AND g.game_id = p.game_id "
                          "WHERE p.player_id = ? AND g.status = 'final' AND g.start_utc < ? "
                          "ORDER BY g.start_utc", (player_id, before)):
        if r["position"]:
            pos = r["position"]
        if r["played"] == 1 and (r["min"] or 0) > 0:
            logs.append({"start": r["start_utc"], **{c: float(r[c] or 0.0) for c in NBA8_COLS}})
    return logs, pos


def nba8_pmf_from_row(art, market, row):
    """nba8-1 PMF (lo = 0) from one saved input row - the forecast and the replay path."""
    from . import nba8
    mus = {c: [row["mu"][c]] for c in nba8.MARKETS[market]}
    return nba8.pmf(art, market, mus, row["pos_g"])[0]


def _nba8_league(scon, hcon, forecast_at, up, idmap, events, out, icon, log):
    """nba8-1 forecasts for every gradable NBA target offer of a NBA_STATS8 stat (round2 nba-stats PREREG.md).
    model_version nba8-1, research_only, sports-gp-1 policy with the registry's nba8-1 validation state (stakes stay
    0U, sports-sp-1). Saved inputs = the per-component calibrated means + position group, so replay rebuilds the
    identical PMF."""
    from . import nba8
    art = nba8.load()
    if art is None:
        out["nba8_error"] = "no nba8 artifact"
        return
    live = capabilities.nba_stats8_markets()
    av = f"{nba8.VERSION}:{art['sha']}"
    cv = "nba8-cal:" + ",".join(f"{c}={art['components'][c]['cal']:.4f}" for c in nba8.COMPONENTS)
    feats = {}
    w = out.setdefault("written", {})
    targets = _target_slate_by_market(scon, "nba", (key[0] for key in idmap), live)
    for mk in sorted(live):
        for rid, o in targets.pop(mk, ()):
            if o.platform not in TARGETS or (o.event_id, o.player_id) not in idmap:
                continue
            ok, _ = capabilities.gate(o)
            ev = events.get(o.event_id)
            # round-2 review: only the walk-forward population gets a canonical (letterable) forecast
            if (not ok or not capabilities.nba8_tested(o) or ev is None or ev.start_utc <= forecast_at
                    or capabilities.pickem_locked(o, forecast_at)):
                continue
            row = _nba8_row(hcon, art, feats, idmap[(o.event_id, o.player_id)], ev.start_utc)
            if row is None or not (row["ew_min"] == row["ew_min"]):
                out["why_none"][f"{o.event_id}|{o.player_id}|{mk}"] = "no played games in the player history"
                continue
            pmf = nba8_pmf_from_row(art, mk, row)
            mean = float(dists.mean_of(pmf[None, :], np.arange(len(pmf), dtype=float))[0])
            codes = ["statistical_only", "joint_minutes_mixture", "nba_stats8"]
            if not row["in_pop"]:
                codes.append("outside_validated_population")
            if row["prior_n"] < 10:
                codes.append("thin_history")
            data_version = "ds-1:" + _sha(row)[:16]
            fc, pol = build_forecast(o, rid, forecast_at, nba8.VERSION, av, pmf, 0, mean, (rid,), codes, data_version,
                                     cv, (("family_fit", "nb-joint-minutes"),), capabilities.NBA_STATS8_STATE)
            store.assert_known_before(scon, fc.input_snapshot_ids, forecast_at)
            try:
                res = store.put(scon, fc)
            except ContractError as e:
                k = f"nba8-1|{mk}"
                out.setdefault("contract_errors", {})[k] = out.get("contract_errors", {}).get(k, 0) + 1
                log({"league": "nba", "market": mk, "model": "nba8-1", "offer": rid, "contract_error": str(e)[:300]})
                continue
            healed_at = _missing_inputs_at(scon, icon, res)
            if res["status"] == "inserted" or healed_at:
                icon.execute("INSERT OR IGNORE INTO inputs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (res["record_id"] if healed_at else fc.forecast_id, nba8.VERSION, "nba", mk, rid,
                              art["sha"], healed_at or forecast_at,
                              json.dumps(row), None, 0, json.dumps([float(x) for x in pmf]),
                              json.dumps(pol, default=str), now_utc()))
            w["nba8-1"] = w.get("nba8-1", 0) + (1 if res["status"] == "inserted" else 0)
            if res["status"] == "unchanged":
                out["unchanged"]["nba8-1"] = out["unchanged"].get("nba8-1", 0) + 1
        icon.commit()
        log({"league": "nba", "market": mk, "model": "nba8-1", "written": w.get("nba8-1", 0)})


def _nba8_row(hcon, art, feats, pid, start):
    """nba8-1 saved input row for one player before one tip (cached per (player, start) in `feats`), or None."""
    from . import nba8
    fk = (pid, start)
    if fk not in feats:
        lg, pos = nba8_logs(hcon, pid, start)
        if not lg:
            feats[fk] = None
        else:
            f = nba8.features(lg, art)
            pg = nba8.pos_group(pos or "G")
            feats[fk] = {"mu": {c: float(v) for c, v in nba8.component_means(art, f, pg).items()},
                         "pos_g": pg, "prior_n": int(f["prior_n"]), "l10_min": float(f["l10_min"]),
                         "ew_min": float(f["ew_min"]), "in_pop": bool(nba8.in_population(f))}
    return feats[fk]


def _nba8_recheck_on():
    return os.getenv("SPORTS_NBA8_RECHECK", "1").strip().lower() in ("true", "on", "1", "yes")


def _nba8_shadow(scon, hcon, forecast_at, idmap, events, path=None, *, rechecked=None, window=None):
    """nba8-1 FORWARD SHADOW (round-2 review 2026-11-21): every nba8-1 market that is not live (all 8 while NBA_STATS8
    is off) on the walk-forward population (capabilities.nba8_tested: PrizePicks standard / Underdog balanced, both
    sides offered, full game, not promotional), games not started. Written to model/shadow.db shadow_forecasts ONLY -
    never the canonical store, never a board / slip / record / member route; shadow.settle (learning.on_settled) scores
    each row under model_version nba8-1 with its own line and side. Policy 'unvalidated' (no letter is ever shown).
    One row per (offer record, line, input row): the same inputs on a later run are not written again (shadow_id has no
    forecast_at), so 8 stats x every run never bloats the db. Platform + sides kept for the PrizePicks-standard split."""
    import time
    from . import nba8, shadow
    t0 = time.time()
    art = nba8.load()
    if art is None:
        return {"model_version": nba8.VERSION, "error": "no nba8 artifact"}
    live = capabilities.nba_stats8_markets()
    mks = [m for m in capabilities.NBA_STATS8_ALL if m not in live]
    feats, pmfs, n, seen, known, why = {}, {}, 0, 0, 0, {}
    from . import forward_read
    # A new window after all writes, or the run's own one, which first adds every row written since (fwd-read-1217).
    # This retains latest-revision checks but uses the covering index when available.
    targets = _target_slate_by_market(scon, "nba", (key[0] for key in idmap), mks,
                                      window=window or forward_read.open_window(scon, "nba"))
    revisit = rechecked is not None and _nba8_recheck_on()
    con = shadow.db(path)
    try:
        for mk in mks:
            # the in-population offers first (a small list), so the store cursor is closed before any model work
            todo = []
            for rid, o in targets.pop(mk, ()):
                ev = events.get(o.event_id)
                if (ev is None or ev.start_utc <= forecast_at or not capabilities.nba8_tested(o)
                        or capabilities.pickem_locked(o, forecast_at)):
                    continue
                if (o.event_id, o.player_id) not in idmap:
                    why["no_history_id"] = why.get("no_history_id", 0) + 1
                    continue
                todo.append((rid, o, ev))
            for rid, o, ev in todo:
                seen += 1
                pid = idmap[(o.event_id, o.player_id)]
                row = _nba8_row(hcon, art, feats, pid, ev.start_utc)
                if row is None or not (row["ew_min"] == row["ew_min"]):
                    why["no_played_games"] = why.get("no_played_games", 0) + 1
                    continue
                sid = _sha([nba8.VERSION, art["sha"], rid, float(o.line), _sha(row)])[:24]
                if con.execute("SELECT 1 FROM shadow_forecasts WHERE shadow_id = ?", (sid,)).fetchone():
                    known += 1
                    # No new nba8 storage. Give the joint comparison this exact
                    # freshly read identity and input to recompute independently.
                    if revisit:
                        rechecked.append((sid, rid, forecast_at, row))
                    continue
                pk = (pid, ev.start_utc, mk)
                if pk not in pmfs:                   # one PMF per player-game-stat (every line reads the same one)
                    pmf = nba8_pmf_from_row(art, mk, row)
                    pmfs[pk] = (pmf, float(dists.mean_of(pmf[None, :], np.arange(len(pmf), dtype=float))[0]))
                pmf, mean = pmfs[pk]
                po, pu, pp = dists.line_probs(pmf, 0, o.line)
                sides = o.offered_sides()
                pol = grade_policy.apply(po, pu, sides, "unvalidated")
                fac = {"pos_g": row["pos_g"], "prior_n": row["prior_n"], "l10_min": row["l10_min"],
                       "ew_min": row["ew_min"], "in_pop": row["in_pop"], "mu": row["mu"],
                       "variant": capabilities.variant_of(o)}
                n += con.execute("INSERT OR IGNORE INTO shadow_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                                 "?,?,?,?,?,?)",
                                 (sid, nba8.VERSION, art["sha"], "nba", mk, o.event_id, o.player_id, rid, o.platform,
                                  o.line, forecast_at, ev.start_utc, mean, po, pu, pp, ",".join(sides),
                                  pol["chosen_side"], pol.get("chosen_p"), pol["band"], json.dumps(fac, default=float),
                                  0, json.dumps([round(float(x), 12) for x in pmf], separators=(",", ":")),
                                  None)).rowcount
            con.commit()
    finally:
        con.close()
    return {"model_version": nba8.VERSION, "artifact": art["sha"], "display": "never (shadow only)", "markets": mks,
            "offers_in_population": seen, "written": n, "already_recorded": known, "skipped": why, "seconds": round(time.time() - t0, 2)}


def _nba8_replay(r, row, orig, offer, vstate):
    from . import nba8
    art = nba8.load()
    if art is None or art["sha"] != r["artifact_sha"]:
        raise RuntimeError("nba8 artifact changed since this forecast (replay needs the saved artifact version)")
    pmf = nba8_pmf_from_row(art, r["market"], row)
    mean = float(dists.mean_of(pmf[None, :], np.arange(len(pmf), dtype=float))[0])
    codes = [c for c in orig.reason_codes if not c.startswith("gp:") and not c.startswith("gp_band:")]
    fc, _ = build_forecast(offer, r["offer_record_id"], r["forecast_at"], nba8.VERSION, orig.artifact_version, pmf, 0,
                           mean, orig.input_snapshot_ids, codes, orig.data_version, orig.calibration_version,
                           (("family_fit", "nb-joint-minutes"),), vstate)
    return fc


def _tw1(league, sm1_sha):
    """The verified tw-1 artifact for this league built for this sm-1 artifact, or None (no artifact / hash mismatch /
    SPORTS_TUNE_TW1=0 / any error - sm-1 is then exactly as before)."""
    try:
        from . import tune
        a = tune.load(league, sm1_sha)
        return a if a and a.get("markets") else None
    except Exception:                                    # noqa: BLE001
        return None


def _tw1_layer(tw, market, pmf, lo):
    from . import tune
    return tune.layer(tw, market, pmf, lo)


def _nflv2_recorder(scon, hcon, league, forecast_at, up, rec=None):
    """The sm-nfl-2 shadow recorder for NFL, or None (other league / no verified artifact / SPORTS_SHADOW_NFLV2=0 /
    any error - sm-1 is never affected). NFL teammates Out: the sm-2 recorder's report when it runs, else read here
    with the same freshness rule (shadow._report)."""
    if league != "nfl":
        return None
    try:
        from . import nflv2, shadow
        if not nflv2.enabled():
            return None
        art = nflv2.load()
        if art is None:
            return None
        absences = rec.absences if rec is not None else shadow._report(scon, hcon, league, forecast_at, up)[1]
        return nflv2.Recorder(hcon, forecast_at, absences=absences, context=getattr(rec, "context", None), art=art)
    except Exception:                                    # noqa: BLE001
        return None


def _sn1_recorder(league, forecast_at):
    """The sn-1 shadow recorder for NFL, or None (other league / no verified artifact paired with this sm-1 /
    SPORTS_SHADOW_SN1=0 / any error - sm-1 is never affected)."""
    if league != "nfl":
        return None
    try:
        from . import sn1
        if not sn1.enabled():
            return None
        art = sn1.load()
        return sn1.Recorder(forecast_at, art=art) if art is not None else None
    except Exception:                                    # noqa: BLE001
        return None


def _nrm1_recorder(league, forecast_at):
    """The nrm-1 shadow recorder for NFL rush_att / rec, or None (other league / no verified artifact paired with this
    sm-1 / SPORTS_SHADOW_NRM1=0 / any error - sm-1 is never affected)."""
    if league != "nfl":
        return None
    try:
        from . import nrm1
        if not nrm1.enabled():
            return None
        art = nrm1.load()
        return nrm1.Recorder(forecast_at, art=art) if art is not None else None
    except Exception:                                    # noqa: BLE001
        return None


class _Ro1Failed:
    """ro-1 could not start this run (shadow.db lock / permissions / pgn-1 open ...): captures nothing, but close() reports
    the error so fwd's ro1_capture shows 'failing' apart from 'switched off' (combined-1204 review). sm-1 is unaffected."""

    def __init__(self, error):
        self.error = error

    def market(self, *a, **k):
        return 0

    def close(self):
        return {"model_version": "ro-1", "enabled": True, "error": self.error, "errors": 1}


def _ro1_recorder(hcon, league, forecast_at, sm1_sha, n_markets=None):
    """The ro-1 pregame-input CAPTURE recorder for NBA / NFL (sports/model/ro1.py); None for another league or with
    SPORTS_SHADOW_RO1=0; on a start-up error a _Ro1Failed stub that captures nothing and reports the error at close (sm-1 is
    never affected). Writes ro1_* tables of shadow.db only."""
    if league not in ("nba", "nfl"):
        return None
    try:
        from . import ro1
        if not ro1.enabled():
            return None
        return ro1.Recorder(league, hcon, forecast_at, sm1_sha, n_markets=n_markets)
    except Exception as e:                               # noqa: BLE001
        return _Ro1Failed(f"{type(e).__name__}: {str(e)[:160]}")


def _rvs1_recorder(scon, hcon, league, forecast_at, log=None):
    """The rvs-1 prospective recorder for NFL rush attempts (sports/model/rvs1.py, REGISTER A16); None for another
    league, with SPORTS_SHADOW_RVS1=0, without a verified artifact, or when it cannot start (sm-1 is never affected)."""
    if league != "nfl":
        return None
    try:
        from . import rvs1
        if not rvs1.enabled():
            return None
        art = rvs1.load()
        return rvs1.Recorder(scon, hcon, forecast_at, art=art, log=log) if art is not None else None
    except Exception:                            # noqa: BLE001 - shadow never breaks sm-1
        return None


def _fwd_recorder(scon, hcon, league, forecast_at, log=None, *, events=None):
    """The opportunity-1214-v1 prospective recorder of the league: nmr-1 for NBA (sports/model/nmr1.py, REGISTER A17),
    rvs-2 for NFL (sports/model/rvs2.py, A18); None for another league, with its switch off (SPORTS_SHADOW_NMR1=0 /
    SPORTS_SHADOW_RVS2=0), without a verified artifact, or when it cannot start (sm-1 is never affected)."""
    try:
        if league == "nba":
            from . import nmr1 as mod
        elif league == "nfl":
            from . import rvs2 as mod
        else:
            return None
        if not mod.enabled():
            return None
        art = mod.load()
        if art is not None and league == "nba" and events is not None:
            from . import nba_starters
            if nba_starters.active(forecast_at):
                return nba_starters.Recorder(scon, hcon, forecast_at, art=art, log=log, events=events)
        return mod.Recorder(scon, hcon, forecast_at, art=art, log=log) if art is not None else None
    except Exception:                            # noqa: BLE001 - shadow never breaks sm-1
        return None


def _shadow_recorder(scon, hcon, league, forecast_at, absences, up):
    """The sm-2 shadow recorder, or None (no artifact / SPORTS_SHADOW=0 / any error - sm-1 is never affected)."""
    try:
        from . import shadow
        if not shadow.enabled() or shadow.load(league) is None:
            return None
        return shadow.Recorder.for_league(scon, hcon, league, forecast_at, absences, up)
    except Exception:                                    # noqa: BLE001
        return None


def _market_forecast(o, rid, forecast_at, name, po, pu, pp, input_ids, used, mcfg):
    dec = 1 - pp
    sides = o.offered_sides()
    chosen = max(sides, key=lambda s: po if s == "over" else pu) if sides else None
    return Forecast.build(
        offers={rid: o},
        forecast_at=forecast_at, league=o.league, event_id=o.event_id, player_id=o.player_id, player_key=o.player_key,
        stat=o.stat, scope=o.scope, line=o.line, offer_snapshot_ids=(rid,), input_snapshot_ids=tuple(input_ids),
        model_version=name, artifact_version=f"mc-1:{mcfg.get('sha')}", data_version="quotes",
        calibration_version=None, grade_policy_version=GRADE_POLICY_VERSION, projection_mean=None,
        projection_median=None, distribution=(("family", "dispersion.json shape"), ("sources", "+".join(used))),
        p_over=po, p_under=pu, p_push=pp, p_over_given_no_push=min(1.0, po / dec) if dec > 0 else None,
        p_under_given_no_push=min(1.0, pu / dec) if dec > 0 else None, sides_available=sides, chosen_side=chosen, grade=None,
        stake_units=0.0, stake_policy_version=STAKE_POLICY_VERSION,
        reason_codes=("market_only", "consensus" if len(used) > 1 else "single_source", "gp:unvalidated"),
        seed=0, research_only=True, observed_at=forecast_at, known_at=forecast_at)


def market_config():
    p = ART_DIR / "market_mc1.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"dnp_share": {"nba": 0.0, "nfl": 0.0}}


# --------------------------------------------------------------------------------------------------------- replay
def replay(forecast_id, scon=None):
    """Recompute a saved sm-1 / mi-1 forecast from its saved inputs + artifact. -> (original, replayed)."""
    icon = inputs_db()
    r = icon.execute("SELECT * FROM inputs WHERE forecast_id = ?", (forecast_id,)).fetchone()
    icon.close()
    if r is None:
        raise KeyError(forecast_id)
    cols = ["forecast_id", "model_version", "league", "market", "offer_record_id", "artifact_sha", "forecast_at",
            "row_json", "market_json", "pmf_lo", "pmf_json", "policy_json", "created_at"]
    r = dict(zip(cols, r))
    # nba8-1 checks its own artifact in _nba8_replay
    art = load_artifact(r["league"]) if r["model_version"] != "nba8-1" else {"sha": r["artifact_sha"]}
    if art is None or art["sha"] != r["artifact_sha"]:
        raise RuntimeError("artifact changed since this forecast (replay needs the saved artifact version)")
    own = scon is None
    scon = scon or store.connect(read_only=True)
    try:
        orig = store.get(scon, forecast_id)
        offer = store.get(scon, r["offer_record_id"])
    finally:
        if own:
            scon.close()
    row = json.loads(r["row_json"])
    vstate = json.loads(r["policy_json"]).get("validation_state")
    if r["model_version"] == "nba8-1":
        return orig, _nba8_replay(r, row, orig, offer, vstate)
    pmf, mean = pmf_from_row(art["markets"][r["market"]], row, r["market"], r["league"])
    am = art["markets"][r["market"]]
    lo, ks = dists.grid(r["market"])
    av, cv = f"sm-1:{art['sha']}", f"cal-1:{am['cal'][0]:g},{am['cal'][1]:g}"
    if "+tw-1:" in (orig.artifact_version or ""):                  # tw-1 switched market (REGISTER A7 8)
        from . import tune
        tw = tune.load(r["league"], art["sha"])
        if tw is None or tw["sha"] != orig.artifact_version.split("+tw-1:")[1] or r["market"] not in tw["markets"]:
            raise RuntimeError("tw-1 artifact changed since this forecast (replay needs the saved version)")
        pmf, meta = tune.layer(tw, r["market"], pmf, lo)
        mean = float(dists.mean_of(pmf[None, :], ks)[0])
        av, cv = f"{av}+tw-1:{tw['sha']}", meta["calibration_version"]
    if r["model_version"] == MODEL_VERSION:
        if nflfix.CAP_CODE in (orig.reason_codes or ()):             # pc-cap repaired this offer (audit_1121 r2)
            pmf, _ = nflfix.cap_repair(pmf, lo, offer.line)
        shown_mean = mean
        if PROJ_MEAN_CODE in (orig.reason_codes or ()) and "+tw-1:" not in (orig.artifact_version or ""):
            shown_mean = float(dists.mean_of(pmf[None, :], ks)[0])      # written under SPORTS_FIX_PROJ_MEAN (#10)
        fc, _ = build_forecast(offer, r["offer_record_id"], r["forecast_at"], MODEL_VERSION, av, pmf,
                               lo, shown_mean,(r["offer_record_id"],), list(_codes(orig)), "ds-1:" + _sha(row)[:16],
                               cv, (("family_fit", am["family"]),), vstate)
    else:
        per = {k: tuple(v) for k, v in json.loads(r["market_json"]).items()}
        pmf_mi, cfac = market.market_informed(pmf, lo, mean, per)
        fc, _ = build_forecast(offer, r["offer_record_id"], r["forecast_at"], MARKET_INFORMED_VERSION,
                               av, pmf_mi, lo, float(dists.mean_of(pmf_mi[None, :], ks)[0]),
                               (r["offer_record_id"],) + tuple(v[0] for v in per.values()),
                               ["market_informed", "sources:" + "+".join(sorted(per))], "ds-1:" + _sha(row)[:16],
                               f"mi-1:c={cfac:.6f}", (), vstate)
    return orig, fc


def _codes(fc):
    return tuple(c for c in fc.reason_codes if not c.startswith("gp"))

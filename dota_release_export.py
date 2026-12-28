"""Rows for the DOTA-REL-1 release check (gradecore.dota_release). Sport side; offline; never a member request.

python -m dota_release_export --out rows.jsonl [--forecast-dir DIR] [--journal DOTA_CANDIDATE_JOURNAL] [--export-dir DIR | --db]

Reads, never writes:
  * the capture-first journal the forecast worker writes (dota_forecast_worker / dota_capture; DATA_DIR/dota/forecast, or
    DOTA_FORECAST_DIR, or --forecast-dir): frozen forecasts from forecasts.db `forecasts`, and every captured PrizePicks and
    Underdog offer revision from lines.db (`offer_states` + `reads`: when each revision was listed, and every successful board
    read, so an absent line in the final hour is a real withdrawal). Opened read-only (sqlite mode=ro, query_only);
  * the research journal (SQLite; DOTA_CANDIDATE_JOURNAL), when given: frozen forecasts in dota_candidates (the body
    dota_projection_candidate.project() saves) and, when present, the capture lane's offer / board / refusal tables (the
    contract assumed here is listed in CAPTURE_TABLES; a missing table gives zero rows, never an error);
  * PrizePicks line history and stored DLTV results from schema dota: from a frozen export folder (preferred) or a
    read-only Postgres session (default_transaction_read_only=on, statement_timeout=60000; DOTA_READ_DSN or hltv.dsn()).
Writes one JSONL file in gradecore.dota_release's row contract. No metric is computed here.

Identity: a prop is (platform, platform event id, platform player id, stat, scope). PrizePicks ids are the partner API's
game and new_player relationship ids ("pp-<id>", as workspace_dota builds them; the snapshot's raw JSON carries the same
relationship ids). Underdog ids are the capture's "ud-<uuid>" ids. Stat = dota_projection_candidate.stat_key; scope =
"maps_<n>[_<m>]" from dota_history.scope_numbers. A forecast's DLTV series / player are the ones it was made from
(source_series_id / source_player_id); without both the leg is "unknown", never guessed.
"""
import argparse
import csv
import gzip
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from dota_history import scope_numbers
from dota_projection_candidate import series_length, stat_key
from history_point import ud_esports

# Capture-lane tables (claude/dota-capture-1203), as assumed: each (observed_at TEXT, body TEXT JSON).
CAPTURE_TABLES = {
    "dota_offer_captures": "observation",    # body: platform, offer_id, revision, event_id, player_id, stat, scope, line,
                                             #       offered_sides, start_at, variant
    "dota_board_captures": "capture",        # body: platform (a full board read happened at observed_at)
    "dota_forecast_refusals": "refusal",     # body: platform, event_id, player_id, stat, scope, reason
}
RO_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=60000"
STATS_COLUMNS = {"kills": ("kills",), "assists": ("assists",), "deaths": ("deaths",), "kills_assists": ("kills", "assists")}


def iso(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        d = v
    else:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00").replace(" ", "T", 1))
        if d.tzinfo is None:
            raise ValueError("timestamp without timezone")
    return d.astimezone(timezone.utc).isoformat()


def scope_key(label):
    maps = scope_numbers(label or "")
    return None if not maps else "maps_" + "_".join(map(str, maps))


def stat_of(label):
    return stat_key(label or "") or ("fantasy_points" if "fantasy" in (label or "").casefold() else None)


def platform_of(identity):
    if identity.get("platform"):
        return identity["platform"]
    pid = str(identity.get("player_id") or "")
    return "underdog" if pid.startswith("ud-") else "prizepicks" if pid.startswith("pp-") else "unknown"


# ------------------------------------------------------------------------------------------------- journal
def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def journal_rows(path):
    """Forecast rows (+ capture-lane rows when those tables exist). Read-only; a missing file gives nothing."""
    out, info = [], {"journal": str(path) if path else None, "forecasts": 0, "tables": []}
    if not path or not Path(path).is_file():
        info["missing"] = True
        return out, info
    with sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as con:
        con.execute("PRAGMA query_only=ON")
        tables = _tables(con)
        info["tables"] = sorted(tables)
        if "dota_candidates" in tables:
            for (body,) in con.execute("SELECT body FROM dota_candidates ORDER BY made_at"):
                row = forecast_row(json.loads(body))
                if row:
                    out.append(row)
                    info["forecasts"] += 1
        for table, kind in CAPTURE_TABLES.items():
            if table not in tables:
                continue
            n = 0
            for observed_at, body in con.execute(f"SELECT observed_at, body FROM {table} ORDER BY observed_at"):
                b = json.loads(body)
                r = {"kind": kind, "observed_at": iso(observed_at), **{k: v for k, v in b.items() if k != "kind"}}
                if kind in ("observation", "refusal"):
                    r["stat"], r["scope"] = stat_of(b.get("stat")), scope_key(b.get("scope"))
                    if kind == "observation":
                        r["start_at"] = iso(b.get("start_at"))
                out.append(r)
                n += 1
            info[table] = n
    return out, info


def forecast_row(body):
    """A saved dota_projection_candidate.project() body -> the gradecore forecast row (frozen values only)."""
    ident = body.get("identity") or {}
    stat, scope = stat_key(ident.get("stat") or ""), scope_key(ident.get("scope"))
    maps = scope_numbers(ident.get("scope") or "") or []
    if stat is None or scope is None:
        return None
    values = (body.get("facts") or {}).get("values") or {}
    cols = STATS_COLUMNS[stat]
    recent = [values.get("recent_" + c) for c in cols]
    c1 = sum(recent) * len(maps) if all(isinstance(x, (int, float)) for x in recent) else None
    team = ((body.get("facts") or {}).get("team_layer") or {}).get("forecast")
    as_of = (body.get("facts") or {}).get("as_of")
    made = body.get("made_at")
    seen = body.get("offer_observed_at")
    inputs_ok, why = True, None
    if not as_of or not made or iso(as_of) > iso(made):
        inputs_ok, why = False, "facts as_of after made_at"
    elif seen and iso(seen) > iso(made):
        inputs_ok, why = False, "offer observed after made_at"
    version = ident.get("model_version") or body.get("model_cohort")
    sides = ident.get("sides") or []
    return {"kind": "forecast", "forecast_id": body["id"], "platform": platform_of(ident),
            "cohort": version or f"{body.get('model_version')}+unregistered",
            "cohort_registered": bool(version), "model_version": version or f"{body.get('model_version')}+unregistered",
            "artifact_id": body.get("artifact_id"), "offer_id": ident.get("offer_id"), "revision": ident.get("revision"),
            "event_id": ident.get("event_id"), "player_id": ident.get("player_id"), "stat": stat, "scope": scope,
            "line": ident.get("line"), "offered_sides": [s for s in ("over", "under") if s in sides],
            "made_at": iso(made), "start_at": iso(ident.get("start_utc") or body.get("start_utc") or body.get("event_start")),
            "offer_observed_at": iso(seen), "series_start_at": None, "series_id": body.get("source_series_id"),
            "dltv_player_id": body.get("source_player_id"), "identity_tier": ident.get("identity_tier"),
            "inputs_ok": inputs_ok, "inputs_reason": why,
            "p_over": body.get("p_over"), "p_under": body.get("p_under"), "p_push": body.get("p_push"),
            "p_void": body.get("p_void"), "c1_mean": c1, "maps": len(maps),
            "team": {k: team[k] for k in ("p_over", "p_under", "p_push")} if isinstance(team, dict) and "p_over" in team else None}


# ------------------------------------------------------------------------------------- capture-first journal (worker)
def _ro(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=ON")
    return con


def worker_forecast_row(body, made_col=None):
    """A dota_forecast_worker.compact() body (forecasts.db) -> the gradecore forecast row. Frozen values only: offered sides from
    the body, the DLTV series / player the identity chain proved, the C1 basis the worker froze (recent_* per map; a slim body
    has none: c1_mean None), input availability from the worker's provenance (all_inputs_before_made_at) and the listing time."""
    ident = body.get("identity") or {}
    stat, scope = stat_key(ident.get("stat") or ""), scope_key(ident.get("scope"))
    maps = scope_numbers(ident.get("scope") or "") or []
    if stat is None or scope is None:
        return None
    inputs = body.get("inputs") or {}
    basis = inputs.get("c1_basis") or {}
    cols = STATS_COLUMNS[stat]
    recent = [basis.get("recent_" + c) for c in cols]
    c1 = sum(recent) * len(maps) if inputs and all(isinstance(x, (int, float)) for x in recent) else None
    team = ((inputs.get("team_layer") or {}).get("forecast"))
    prov = body.get("provenance") or {}
    made = body.get("made_at") or made_col
    seen = (prov.get("offer") or {}).get("listed_at")
    inputs_ok, why = True, None
    if prov.get("all_inputs_before_made_at") is not True:
        inputs_ok, why = False, "worker provenance: an input after made_at"
    elif not made or not seen or iso(seen) > iso(made):
        inputs_ok, why = False, "offer listed after made_at"
    version = ident.get("model_version")
    dltv = body.get("dltv") or {}
    return {"kind": "forecast", "source": "forecasts.db", "forecast_id": body["id"], "platform": ident.get("platform") or platform_of(ident),
            "cohort": version or "unregistered", "cohort_registered": bool(version), "model_version": version or "unregistered",
            "artifact_id": ident.get("artifact_id"), "offer_id": ident.get("offer_id"), "revision": ident.get("revision"),
            "event_id": ident.get("event_id"), "player_id": ident.get("player_id"), "stat": stat, "scope": scope,
            "line": ident.get("line"), "offered_sides": [s for s in ("over", "under") if s in (body.get("offered_sides") or [])],
            "made_at": iso(made), "start_at": iso(body.get("start_utc")), "offer_observed_at": iso(seen),
            "series_start_at": None, "series_id": dltv.get("series_id"), "dltv_player_id": dltv.get("player_id"),
            "identity_tier": dltv.get("tier"), "inputs_ok": inputs_ok, "inputs_reason": why,
            "p_over": body.get("p_over"), "p_under": body.get("p_under"), "p_push": body.get("p_push"),
            "p_void": body.get("p_void"), "c1_mean": c1, "maps": len(maps), "slim": not inputs,
            "team": {k: team[k] for k in ("p_over", "p_under", "p_push")} if isinstance(team, dict) and "p_over" in team else None,
            # amendment A1: the Underdog line's captured graded_by, frozen in c2 bodies only (cohort-1 rows never carry it)
            **({"graded_by": body["graded_by"]} if "graded_by" in body else {})}


def _state_obs(sid, st, observed_at):
    return {"kind": "observation", "source": "lines.db", "state_id": sid, "platform": st["platform"],
            "offer_id": str(st["offer_id"]), "revision": st.get("revision"), "observed_at": iso(observed_at),
            "start_at": iso(st.get("start_utc")), "event_id": st.get("event_id"), "player_id": st.get("player_id"),
            "stat": stat_of(st.get("stat")), "scope": scope_key(st.get("scope")), "line": float(st["line"]),
            "offered_sides": [s for s in ("over", "under") if ((st.get("sides") or {}).get(s) or {}).get("offered")],
            "variant": st.get("variant") or "standard"}


def capture_rows(lines_path):
    """lines.db -> observation + capture rows. Each successful read lists a set of offer states (stored in full only when it
    changed; a digest-only read refers back to the full set with that digest). Emitted: an observation when a state starts
    being listed (so 'the line listed at made_at' is the latest observation at or before made_at), the LAST read listing each
    state inside its final hour (the withdrawn rule), and one capture row per successful read (an absent line was really
    absent). Failed and 'suspect' reads are outages, never withdrawals: they are not captures."""
    out, info = [], {"lines": str(lines_path), "reads_ok": 0, "states": 0}
    if not lines_path or not Path(lines_path).is_file():
        info["missing"] = True
        return out, info
    con = _ro(lines_path)
    try:
        if not {"offer_states", "reads"} <= _tables(con):
            info["missing_tables"] = True
            return out, info
        states = {sid: json.loads(body) for sid, body in con.execute("SELECT id, body FROM offer_states")}
        info["states"] = len(states)
        current, by_digest, last_in_window = {}, {}, {}
        for platform, observed_at, state, sd, listed in con.execute(
                "SELECT platform, observed_at, state, set_digest, listed FROM reads ORDER BY id"):
            if state != "ok":
                continue
            info["reads_ok"] += 1
            if listed is not None:
                ids = set(json.loads(listed))
                by_digest[(platform, sd)] = ids
            else:
                ids = by_digest.get((platform, sd))
                if ids is None:
                    info["unresolved_reads"] = info.get("unresolved_reads", 0) + 1
                    continue
            at = iso(observed_at)
            out.append({"kind": "capture", "source": "lines.db", "platform": platform, "observed_at": at})
            prev = current.get(platform, set())
            t = datetime.fromisoformat(at)
            for sid in ids:
                st = states.get(sid)
                if st is None:
                    continue
                if sid not in prev:
                    out.append(_state_obs(sid, st, at))
                try:
                    start = datetime.fromisoformat(iso(st.get("start_utc")))
                except (TypeError, ValueError):
                    continue
                if start.timestamp() - 3600 <= t.timestamp() < start.timestamp():
                    last_in_window[sid] = at
            current[platform] = ids
        for sid, at in last_in_window.items():
            out.append(_state_obs(sid, states[sid], at))
    finally:
        con.close()
    info["observations"] = sum(r["kind"] == "observation" for r in out)
    return out, info


def worker_rows(forecast_dir):
    """Forecast rows from forecasts.db and observation / capture rows from lines.db (both read-only; missing = none)."""
    d = Path(forecast_dir) if forecast_dir else None
    info = {"forecast_dir": str(d) if d else None, "worker_forecasts": 0, "slim_bodies": 0}
    out = []
    fpath = d / "forecasts.db" if d else None
    if fpath and fpath.is_file():
        con = _ro(fpath)
        try:
            if "forecasts" in _tables(con):
                for made, body in con.execute("SELECT made_at, body FROM forecasts ORDER BY made_at"):
                    row = worker_forecast_row(json.loads(body), made)
                    if row:
                        out.append(row)
                        info["worker_forecasts"] += 1
                        info["slim_bodies"] += bool(row["slim"])
        finally:
            con.close()
    else:
        info["forecasts_missing"] = True
    c2 = d / "forecasts_c2.db" if d else None
    if c2 and c2.is_file():
        # cohort c2 (dota_cohort2, SCOUT_DOTA_FORECAST_C2): its own journal; rows carry the c2 model version as their cohort
        con = _ro(c2)
        try:
            if "forecasts" in _tables(con):
                for made, body in con.execute("SELECT made_at, body FROM forecasts ORDER BY made_at"):
                    row = worker_forecast_row(json.loads(body), made)
                    if row:
                        out.append(row)
                        info["c2_forecasts"] = info.get("c2_forecasts", 0) + 1
        finally:
            con.close()
    caps, cinfo = capture_rows(d / "lines.db" if d else None)
    out += caps
    info["capture"] = cinfo
    return out, info


def offer_seen_row(f):
    """The listing the forecast was made from, as an observation at its own observed time."""
    return {"kind": "observation", "source": "forecast_offer", "platform": f["platform"], "offer_id": f["offer_id"],
            "revision": f["revision"], "observed_at": f["offer_observed_at"] or f["made_at"], "start_at": f["start_at"],
            "event_id": f["event_id"], "player_id": f["player_id"], "stat": f["stat"], "scope": f["scope"],
            "line": f["line"], "offered_sides": f["offered_sides"], "variant": "standard"}


# ------------------------------------------------------------------------------------- collector (read-only)
class ExportSource:
    """The frozen read-only export (gzip CSV + MANIFEST.json)."""
    def __init__(self, folder):
        self.folder = Path(folder)

    def table(self, name):
        p = self.folder / f"{name}.csv.gz"
        if not p.exists():
            return []
        csv.field_size_limit(10 ** 9)
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))


class DbSource:
    """A read-only Postgres session on schema dota (the grader never writes it)."""
    QUERIES = {
        "prop_line_snapshots": "SELECT projection_id,observed_at,pp_player_id,player_name,stat_type,period,line,odds_type,"
                               "start_time,game_id,status,raw FROM dota.prop_line_snapshots ORDER BY observed_at LIMIT 200001",
        "series": "SELECT series_id,status,started_at,ended_at,best_of,score1,score2 FROM dota.series WHERE series_id = ANY(%s)",
        "games": "SELECT map_id,series_id,number,winner_team_id FROM dota.games WHERE series_id = ANY(%s)",
        "game_players": "SELECT p.map_id,p.player_id,p.kills,p.assists,p.deaths,p.last_hits FROM dota.game_players p "
                        "JOIN dota.games g USING(map_id) WHERE g.series_id = ANY(%s)",
    }

    def __init__(self, dsn=None):
        import psycopg2
        from psycopg2.extras import RealDictCursor
        if not dsn:
            dsn = os.environ.get("DOTA_READ_DSN")
            if not dsn:
                import hltv
                dsn = hltv.dsn()
        self.con = psycopg2.connect(dsn, connect_timeout=5, options=RO_OPTIONS)
        self.con.set_session(readonly=True)
        self.cursor = RealDictCursor
        self.series_ids = []

    def table(self, name):
        with self.con.cursor(cursor_factory=self.cursor) as cur:
            if name == "prop_line_snapshots":
                cur.execute("SELECT to_regclass('dota.prop_line_snapshots') IS NOT NULL AS ok")
                if not cur.fetchone()["ok"]:
                    return []
                cur.execute(self.QUERIES[name])
            else:
                cur.execute(self.QUERIES[name], ([int(x) for x in self.series_ids],))
            rows = cur.fetchall()
        if len(rows) > 200000:
            raise ValueError("row budget exceeded")
        return [{k: (json.dumps(v) if k == "raw" and not isinstance(v, str) else v) for k, v in r.items()} for r in rows]

    def close(self):
        self.con.close()


def snapshot_rows(source):
    """PrizePicks dota.prop_line_snapshots -> observations (standard lines list both sides: owner rule, Oct 18 / Dec 1)."""
    out = []
    for r in source.table("prop_line_snapshots"):
        try:
            raw = json.loads(r.get("raw") or "{}")
        except ValueError:
            raw = {}
        rel = raw.get("relationships") or {}
        game = ((rel.get("game") or {}).get("data") or {}).get("id")
        player = r.get("pp_player_id") or ((rel.get("new_player") or {}).get("data") or {}).get("id")
        if not game or not player or r.get("line") in (None, ""):
            continue
        # A standard line lists both sides (prizepicks.directions; owner rule Oct 18 / Dec 1). An adjusted-odds or goblin /
        # demon line's sides are not in the snapshot: unknown (None), compared on the line only.
        attrs = raw.get("attributes") or {}
        standard = (r.get("odds_type") or "standard") == "standard" and not attrs.get("adjusted_odds")
        out.append({"kind": "observation", "source": "dota.prop_line_snapshots", "platform": "prizepicks",
                    "offer_id": str(r.get("projection_id")), "revision": None, "observed_at": iso(r.get("observed_at")),
                    "start_at": iso(r.get("start_time")), "event_id": "pp-" + str(game), "player_id": "pp-" + str(player),
                    "stat": stat_of(r.get("stat_type")), "scope": scope_key(r.get("period")), "line": float(r["line"]),
                    "offered_sides": ["over", "under"] if standard else None, "variant": r.get("odds_type") or "standard"})
    return out


def _int(v):
    return int(v) if v not in (None, "") else None


def result_rows(source, legs):
    """Stored DLTV outcome per (series, player, stat, scope) a forecast refers to. Research outcome only: not a claim about
    either platform's settlement (EVAL_PROTOCOL section 2)."""
    wanted = {(str(f["series_id"]), str(f["dltv_player_id"]), f["stat"], f["scope"]) for f in legs
              if f.get("series_id") not in (None, "") and f.get("dltv_player_id") not in (None, "")}
    sids = sorted({k[0] for k in wanted})
    if isinstance(source, DbSource):
        source.series_ids = sids
    series = {str(r["series_id"]): r for r in source.table("series") if str(r["series_id"]) in sids}
    games = [g for g in source.table("games") if str(g["series_id"]) in sids]
    gmap = {str(g["map_id"]): g for g in games}
    players, duplicates = {}, set()
    for p in source.table("game_players"):
        g = gmap.get(str(p["map_id"]))
        if g:
            key = str(g["series_id"]), _int(g["number"])
            group = players.setdefault(key, {})
            if str(p["player_id"]) in group or p["player_id"] in (None, ""):
                duplicates.add(key)
            group[str(p["player_id"])] = p
    starts = {}
    out = []
    for sid, pid, stat, scope in sorted(wanted):
        s = series.get(sid)
        if s:
            starts[sid] = iso(s.get("started_at"))
        maps = [int(x) for x in scope.split("_")[1:]]
        row = {"kind": "result", "series_id": sid, "dltv_player_id": pid, "stat": stat, "scope": scope,
               "state": "unknown", "actual": None, "scoped_maps": len(maps), "absent_maps": None}
        if not s:
            out.append(row)
            continue
        if s.get("status") != "finished":
            out.append({**row, "state": "pending"})
            continue
        sg = [{"number": _int(g["number"]), "maps_played": (_int(s.get("score1")) or 0) + (_int(s.get("score2")) or 0)
               if s.get("score1") not in (None, "") and s.get("score2") not in (None, "") else None,
               "best_of": _int(s.get("best_of")), "winner_team_id": g.get("winner_team_id") or None}
              for g in games if str(g["series_id"]) == sid]
        present = {g["number"] for g in sg}
        fantasy = stat in (ud_esports.DOTA, ud_esports.DOTA3)
        if fantasy and (ud_esports.DOTA_SCOPES.get(scope, (None,))[0] != stat or len(present) != len(sg) or None in present
                        or any(not g["winner_team_id"] for g in sg if g["number"] in maps)
                        or any((sid, m) in duplicates for m in maps)
                        or not starts.get(sid)):
            out.append(row)
            continue
        # amendment A1 (PrizePicks maps_outside_scope assumption): the highest DLTV map number of the series. Read by
        # gradecore.dota_release_a1 only.
        row["maps_in_series"] = max((n for n in present if n is not None), default=None)
        if not all(m in present for m in maps):
            length = series_length(sg)
            out.append({**row, "state": "void_map_not_played" if length is not None and max(maps) > length else "unknown"})
            continue
        total = 0
        state = "observed"
        # amendment A1 (per-platform settlement): on how many scoped maps with a complete ten-player scoreboard the player is
        # absent (all of them = did not play at all). Read by gradecore.dota_release_a1 only.
        row["absent_maps"] = sum(1 for m in maps if len(players.get((sid, m), {})) >= 10 and pid not in players.get((sid, m), {}))
        for m in maps:
            on_map = players.get((sid, m), {})
            p = on_map.get(pid)
            if p is None:
                # absent from a complete ten-player map = did not play; a map without its full player rows is a collector /
                # backfill gap: unknown, never a void (owner rule f: unverified stays unknown)
                state = "dnp_or_standin" if len(on_map) >= 10 else "unknown"
                break
            if fantasy:
                vals = [p.get(c) for c in ("kills", "deaths", "assists", "last_hits")]
                cents = ud_esports.cents(*(int(v) if isinstance(v, str) and v.isdigit() else v for v in vals))
                if cents is None:
                    state = "unknown"
                    break
                total += cents
                continue
            vals = [_int(p.get(c)) for c in STATS_COLUMNS[stat]]
            if any(v is None or v < 0 for v in vals):
                state = "unknown"
                break
            total += sum(vals)
        if fantasy:
            total /= 100
        out.append({**row, "state": state, "actual": total if state == "observed" else None})
    return out, starts


def build(journal, source, forecast_dir=None):
    rows, info = journal_rows(journal)
    wrows, winfo = worker_rows(forecast_dir)
    rows += wrows
    info["worker"] = winfo
    info["forecasts"] += winfo["worker_forecasts"]
    rows += snapshot_rows(source)
    forecasts = [r for r in rows if r["kind"] == "forecast"]
    results, starts = result_rows(source, forecasts)
    seen = {}
    for r in rows:
        if r["kind"] == "observation" and r.get("start_at"):
            seen.setdefault((r["platform"], str(r["event_id"]), str(r["player_id"]), r["stat"], r["scope"]), []).append(r)
    t = lambda v: datetime.fromisoformat(v)
    for f in forecasts:
        f["series_start_at"] = starts.get(str(f.get("series_id")))
        if not f.get("start_at"):
            # project() bodies before the capture lane carry no scheduled start: take the platform's listed start from the
            # latest capture of the same prop at or before made_at; never the DLTV start (that is a separate check).
            prior = [o for o in seen.get((f["platform"], str(f["event_id"]), str(f["player_id"]), f["stat"], f["scope"]), [])
                     if o.get("observed_at") and f.get("made_at") and t(o["observed_at"]) <= t(f["made_at"])]
            if prior:
                f["start_at"] = max(prior, key=lambda o: t(o["observed_at"]))["start_at"]
                f["start_source"] = "latest capture before made_at"
    # A forecast with no provable scheduled start cannot be placed before it: left out of the rows and counted.
    dropped = {id(f) for f in forecasts if not f.get("start_at")}
    rows = [r for r in rows if id(r) not in dropped]
    rows += [offer_seen_row(f) for f in forecasts if id(f) not in dropped]
    info["forecasts_without_start"] = len(dropped)
    rows += results
    info.update(observations=sum(r["kind"] == "observation" for r in rows), results=len(results),
                generated_at=datetime.now(timezone.utc).isoformat())
    return rows, info


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m dota_release_export", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--journal", default=os.environ.get("DOTA_CANDIDATE_JOURNAL"))
    ap.add_argument("--forecast-dir", default=None, help="the worker's journal folder (default: dota_capture.journal_dir())")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--export-dir")
    g.add_argument("--db", action="store_true", help="read-only Postgres session (DOTA_READ_DSN or hltv.dsn())")
    a = ap.parse_args(argv)
    source = ExportSource(a.export_dir) if a.export_dir else DbSource()
    try:
        fdir = a.forecast_dir
        if fdir is None:
            import dota_capture
            fdir = dota_capture.journal_dir()
        rows, info = build(a.journal, source, fdir)
    finally:
        if isinstance(source, DbSource):
            source.close()
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, allow_nan=False, default=str) + "\n")
    print(json.dumps({**info, "rows": len(rows), "out": a.out}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

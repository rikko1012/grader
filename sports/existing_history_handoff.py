"""GitHub -> Render additive history handoff for the EXISTING sports (NBA, NFL, soccer, tennis). OFF by default.

Flag SCOUT_EXISTING_HISTORY_IMPORT=1 (server: route + scheduler jobs) and repository variable
EXISTING_HISTORY_RELAY=1 (GitHub sender step). Both unset = nothing here runs, no table or file is created, the
scheduler job table and the route table are unchanged. Separate from the seven-sport relay (sports/new_sports/handoff,
SCOUT_NEW_SPORTS_IMPORT): own route, own spool directory, own jobs, own canonical schemas; the same collector credential
pattern (X-Sport-History-Token), the same packet bounds (60,000 encoded bytes, 1 MB raw: service.py refuses a POST over
64 KB), the same content-addressed packet id (sha256 of the raw packet) and durable receipts.

INVENTORY (base 0fd9b2c9, artifacts of sport-history-backfill.yml run 48742877770, 2026-12-11)
  GitHub artifact history-<sport> = the isolated runner's SPORTS_DATA_DIR (integrity.json lists sha256 per file):
    nba / nfl   games.db (+ empty -wal/-shm), backfill-report.json, integrity.json. games.db = the game store schema
                (sports/games/store.py): sports_game_games / teams / players / plays_z / derived filled; plays (row
                table), market_lines, prop_lines 0 rows; snapshots + line_state (pickcenter / injuries context),
                fetches, settings (collector bookkeeping incl. backfill:* season marks), athletes.
                nba 1,671 games / 43,944 player rows; nfl 480 games / 31,071 player rows; all completed, state post.
    soccer      expansion/soccer/<competition>/canonical.db (82 competitions) + matches.json per competition,
                expansion/soccer/{current-matches,history-state,...}.json, football-data/fd.db, markets.db,
                expansion/request-holds.db. canonical.db = the canonical store schema level 9 (sports/store.py),
                kinds event / stat (espn, fotmob) / context (espn) / player / team (canonical); 354,459 records,
                0 archived rows, 0 late rows, schema sc-1.
    tennis      expansion/tennis/{atp,wta,atp_challenger,wta125}/canonical.db + formats/matches JSON, markets.db,
                state JSON; kinds event / stat (espn, 365scores) / player (canonical); 148,995 records.
  Render serving read paths (scout-sports-api, SPORTS_DATA_DIR=/sports-data):
    nba / nfl   <DATA_DIR>/games.db (sports/games/store.connect; PostgreSQL only if SPORTS_DB_DSN, which the sports
                service does not set - refused here). Readers: games/factors.LeagueData (result used only once
                ended_at < as_of), player_context (LeagueData), line_vs_usual.GameStore player_rows / played / game
                (start < before, completed = 1), game_books.refresh / recent_matchup (fetched_at vs quote time),
                collect expected-points trained_through. Each also drops games imported after its as_of.
                NOT this path: model/fwd/history.db (frozen packaged ds-1 copy, refresh_nba / refresh_nfl) and the
                NBA/NFL canonical.db (`snapshots history` job) - neither is in a GitHub artifact.
    soccer /    <DATA_DIR>/expansion/<sport>/<competition>/canonical.db via expansion.isolated_database;
    tennis      expansion_history._history -> store._latest_rows(kind='stat', known_at <= before) and store._any_event
                (known_at <= before); records_all spans hot + archived rows (expansion_compact archives stat/context).
                Identity linking reads the service's own current-matches.json (not handed off).
  Handed off: completed NBA/NFL games (games, teams, players, plays_z / plays, derived) and canonical history records
  of kinds event / stat / context / player / team. NOT handed off (never): game snapshots, line_state, market / prop
  lines, fetches, settings (backfill marks would change the live backfill job), athletes (current roster, not
  history), soccer/tennis JSON state and catalogs, fd.db, markets.db, request-holds.db, any offer / forecast /
  settlement record.

RULES (Codex + owner, 2026-12-11)
  Append only: an INSERT of rows production does not hold; never UPDATE / DELETE / replace a production row or file,
  never store.put (its duplicate path updates production sighting columns), never games.store.save_game (deletes).
  Availability: an imported row is eligible only from its import time - canonical: the records.known_at column (the
  cutoff every reader compares) = imported_at, the original known_at / stored_at kept in history_handoff_records (and
  the payload byte for byte); games: every source column is stored verbatim (start / ended_at / fetched_at keep their
  meaning) and availability is history_handoff_games.imported_at, applied by EVERY as-of reader of the game store
  through sports/games/imported.py (factors.LeagueData, player_context via LeagueData, line_vs_usual.GameStore
  player_rows / played / game, game_books.refresh / recent_matchup, collect's expected-points trained_through).
  Publication is pending -> activation (sports/publication.py): the verified packet is first committed to a staging
  table of the target file (durable, read by no reader), then a second transaction samples the availability AFTER that
  commit returned, re-checks production, copies the rows with it and deletes the staged packet. A retry resumes a
  staged packet's activation. Game start / fetched_at / ended_at must be the store's own UTC form (readers compare
  them as text). Times are compared as parsed UTC instants. Scope: games.db for cards / factors only;
  model/fwd/history.db and the canonical NBA/NFL stores are separate and NOT refreshed by this handoff.
  Verification before any write: packet sha256, exact wire schema, bounded decompression, per row re-derivation
  (canonical: from_dict + validate, identity(), content_hash(), record_id, index columns, competition / event prefix,
  kind + source allowlists; games: column sets, league, completed final, child-row identity, packed plays decode),
  timestamps timezone-aware and not in the future. Parameterised SQL only; table / column names are constants.
  Conflict (per identity; one conflict holds the WHOLE packet, nothing written, explicit report):
    canonical  every identity travels as its complete chain (revisions 1..k). Production chain (hot + archived,
               records_all) empty -> insert the chain; production chain == the first revisions of the incoming chain
               (same revision numbers and content hashes) -> append only the later revisions; every incoming content
               already held by production (an older snapshot) -> present, nothing written; anything else -> conflict.
    games      game absent -> insert the whole game; same content (fetched_at / ended_at excluded) -> present;
               production read it later than the artifact (fetched_at) -> superseded (no-op: an older snapshot never
               regresses a newer production correction); otherwise -> conflict.
  Ledger tables live in the target SQLite file and are written in the same transaction as the rows: a kill mid-packet
  leaves nothing; a packet id already in the ledger is never applied twice.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zlib
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

FLAG = "SCOUT_EXISTING_HISTORY_IMPORT"
ROUTE = "/api/sports/admin/history/existing"
FAMILIES = ("games", "soccer", "tennis")
SPORT_FAMILY = {"nba": "games", "nfl": "games", "soccer": "soccer", "tennis": "tennis"}
MAX_PACKED = 60000                    # service.py refuses a POST body over 64 KB
MAX_RAW = 1024 * 1024
MAX_BLOB_RAW = 256 * 1024             # one canonical payload, decompressed
MAX_PLAYS_RAW = 4 * 1024 * 1024       # one game's packed plays, decompressed
MAX_ROWS = 400                        # canonical rows per packet
MAX_GAMES = 8                         # games per packet
MAX_PENDING = 400
MAX_TEXT = 65536
SKEW = timedelta(minutes=5)
HEADROOM = 0.9                        # imports stop at 90 % of the soccer / tennis history budget

CANON_WIRE = ("kind", "record_id", "source", "source_key", "revision", "content_hash", "schema_version", "league",
              "event_id", "player_id", "stat", "platform", "line", "observed_at", "known_at", "stored_at", "payload",
              "last_seen_at", "seen_count", "late", "source_updated_at", "last_source_updated_at", "origin")
CANON_INDEX = ("league", "event_id", "player_id", "stat", "platform", "line", "observed_at")
HISTORY_KINDS = {"soccer": frozenset({"event", "stat", "context", "player", "team"}),
                 "tennis": frozenset({"event", "stat", "context", "player", "team"})}
EXCLUDED_KINDS = frozenset({"offer", "forecast", "settlement"})   # never history, never sent
SOURCES = {"soccer": frozenset({"espn", "fotmob", "canonical"}),
           "tennis": frozenset({"espn", "365scores", "canonical"})}
GAME_SOURCES = frozenset({"full", "none"})
DERIVED_COLS = ("league", "event_id", "level", "entity_id", "team_id", "stats", "version")
_ID = re.compile(r"[0-9A-Za-z_.-]{1,40}")
_PACKET_ID = re.compile(r"[0-9a-f]{64}")
_ZTIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")    # the game store's own format (store.iso), all 2,151 real games


def on():
    return os.environ.get(FLAG, "0") == "1"


def _cols():
    from .games import store as gstore
    return gstore.GAME_COLS, gstore.TEAM_COLS, gstore.PLAYER_COLS, gstore.PLAY_COLS, gstore.PLAY_PACK_COLS


class Capacity(RuntimeError):
    """Budget / disk reserve reached: the packet stays queued, nothing written."""


# ----------------------------------------------------------------------------------------------- shared checks
def _utc(value, now, required=True):
    if value is None:
        if required:
            raise ValueError("missing timestamp")
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid timestamp")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timestamp without timezone")
    if t > now + SKEW:
        raise ValueError("future timestamp")
    return t


def _instant(value):
    """A stored or incoming timestamp as a UTC instant (offsets compared as instants, never as text); None when it is
    missing, unparseable or has no offset (the caller then fails closed)."""
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone(timezone.utc) if t.tzinfo is not None else None


def _scalar(v):
    if v is None or (isinstance(v, int) and not isinstance(v, bool)):
        return v
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("non-finite number")
        return v
    if isinstance(v, str):
        if len(v) > MAX_TEXT:
            raise ValueError("oversized text value")
        return v
    raise ValueError("invalid value type")


def _inflate(data, limit):
    dec = zlib.decompressobj()
    raw = dec.decompress(data, limit + 1)
    if len(raw) > limit or not dec.eof or dec.unused_data:
        raise ValueError("invalid compressed bounds")
    return raw


def _canon_json(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False)


# ------------------------------------------------------------------------------------------- canonical records
def competition(sport, comp):
    from .expansion import COMPETITIONS
    if not isinstance(comp, str) or comp not in COMPETITIONS or COMPETITIONS[comp][0] != sport:
        raise ValueError("unknown competition for sport")
    league = COMPETITIONS[comp][1]
    source = "365scores" if comp in ("atp_challenger", "wta125") else "espn"
    return league, f"{league}:{source}:{comp}:"


def check_canonical(record, sport, comp, now):
    """One wire row -> (column dict with payload bytes, record). Raises ValueError on anything not exactly right."""
    from .contracts import from_dict
    from . import store
    if not isinstance(record, list) or len(record) != len(CANON_WIRE):
        raise ValueError("invalid canonical row shape")
    r = dict(zip(CANON_WIRE, (_scalar(v) for v in record)))
    for k in ("kind", "record_id", "source", "source_key", "content_hash", "schema_version", "known_at",
              "stored_at", "payload"):
        if not isinstance(r[k], str) or not r[k]:
            raise ValueError("missing canonical field")
    if r["kind"] not in HISTORY_KINDS[sport] or r["source"] not in SOURCES[sport]:
        raise ValueError("kind or source not allowed")
    if not isinstance(r["revision"], int) or r["revision"] < 1 or not isinstance(r["seen_count"], int) or \
            r["seen_count"] < 1 or r["late"] not in (0, 1):
        raise ValueError("invalid revision bookkeeping")
    if r["line"] is not None and not isinstance(r["line"], (int, float)):
        raise ValueError("invalid line")
    league, prefix = competition(sport, comp)
    try:
        blob = base64.b64decode(r["payload"], validate=True)
        d = json.loads(_inflate(blob, MAX_BLOB_RAW))
    except (zlib.error, ValueError, UnicodeError) as exc:
        raise ValueError("invalid canonical payload") from exc
    if not isinstance(d, dict):
        raise ValueError("invalid canonical payload")
    rec = from_dict(d)
    rec.validate_or_raise()
    if rec.KIND != r["kind"] or rec.identity() != (r["source"], r["source_key"]):
        raise ValueError("payload identity differs from row identity")
    h = rec.content_hash()
    base, sep, tag = r["content_hash"].partition("~")
    if base != h or (sep and tag != f"r{r['revision']}"):
        raise ValueError("content hash mismatch")
    if r["record_id"] != f"{r['kind']}:{r['source']}:{r['source_key']}:r{r['revision']}:{h[:10]}":
        raise ValueError("record id mismatch")
    if rec.schema_version != r["schema_version"]:
        raise ValueError("schema version mismatch")
    cols = store._cols(rec)
    if any(cols[k] != r[k] for k in CANON_INDEX):
        raise ValueError("index columns differ from payload")
    if r["league"] is not None and r["league"] != league:
        raise ValueError("record of another league")
    if r["event_id"] is not None and not r["event_id"].startswith(prefix):
        raise ValueError("record of another competition")
    for k in ("known_at", "stored_at"):
        _utc(r[k], now)
    for k in ("observed_at", "last_seen_at", "source_updated_at", "last_source_updated_at"):
        _utc(r[k], now, required=False)
    r["payload"] = blob
    return r, rec


def canonical_wire(row):
    """A stored canonical row (sqlite3.Row or dict) -> wire list (payload bytes as base64)."""
    blob = row["payload"]
    if not isinstance(blob, (bytes, bytearray)):
        raise ValueError("canonical payload is not compressed bytes")
    out = [row[k] for k in CANON_WIRE]
    out[CANON_WIRE.index("payload")] = base64.b64encode(bytes(blob)).decode("ascii")
    return out


# ---------------------------------------------------------------------------------------------- game bundles
def game_bundle(con, league, event_id):
    """One stored game -> wire bundle (verbatim rows). con: sqlite3 connection with row_factory sqlite3.Row."""
    GAME, TEAM, PLAYER, PLAY, PACK = _cols()

    def rows(sql, cols):
        return [[r[c] for c in cols] for r in con.execute(sql, (league, event_id))]
    game = con.execute("SELECT * FROM sports_game_games WHERE league = ? AND event_id = ?", (league, event_id)).fetchone()
    if game is None:
        return None
    z = con.execute("SELECT n, cols, data FROM sports_game_plays_z WHERE league = ? AND event_id = ?",
                    (league, event_id)).fetchone()
    return {"game": [game[c] for c in GAME],
            "teams": rows("SELECT * FROM sports_game_teams WHERE league = ? AND event_id = ? ORDER BY team_id", TEAM),
            "players": rows("SELECT * FROM sports_game_players WHERE league = ? AND event_id = ? ORDER BY athlete_id",
                            PLAYER),
            "plays": rows("SELECT * FROM sports_game_plays WHERE league = ? AND event_id = ? ORDER BY seq", PLAY),
            "plays_z": [z["n"], z["cols"], z["data"]] if z else None,
            "derived": rows("SELECT * FROM sports_game_derived WHERE league = ? AND event_id = ? ORDER BY level, "
                            "entity_id", DERIVED_COLS)}


def _plays(bundle):
    """Decoded play rows (lists in PLAY_PACK_COLS order) of a bundle, from plays_z or the row table."""
    GAME, TEAM, PLAYER, PLAY, PACK = _cols()
    if bundle["plays_z"] is not None:
        n, cols, data = bundle["plays_z"]
        if cols != ",".join(PACK) or not isinstance(data, str) or len(data) > MAX_RAW or not isinstance(n, int):
            raise ValueError("invalid packed plays")
        try:
            plays = json.loads(_inflate(base64.b64decode(data, validate=True), MAX_PLAYS_RAW))
        except (zlib.error, ValueError, UnicodeError) as exc:
            raise ValueError("invalid packed plays") from exc
        if not isinstance(plays, list) or len(plays) != n or any(
                not isinstance(p, list) or len(p) != len(PACK) for p in plays):
            raise ValueError("packed plays shape mismatch")
        return [[_scalar(v) for v in p] for p in plays]
    return [p[2:] for p in bundle["plays"]]


def game_digest(bundle):
    """Content of a game for identity / conflict comparison: everything except fetched_at / ended_at (collector
    bookkeeping and the availability column) and derived rows (re-derivable, versioned)."""
    GAME, *_ = _cols()
    game = {c: v for c, v in zip(GAME, bundle["game"]) if c not in ("fetched_at", "ended_at")}
    body = {"game": game, "teams": sorted(bundle["teams"], key=lambda r: str(r[2])),
            "players": sorted(bundle["players"], key=lambda r: str(r[2])), "plays": _plays(bundle)}
    return hashlib.sha256(_canon_json(body).encode()).hexdigest()


def check_game(bundle, league, now):
    """Verify one wire bundle completely -> (game dict, digest)."""
    GAME, TEAM, PLAYER, PLAY, PACK = _cols()
    if not isinstance(bundle, dict) or set(bundle) != {"game", "teams", "players", "plays", "plays_z", "derived"}:
        raise ValueError("invalid game bundle keys")
    g = bundle["game"]
    if not isinstance(g, list) or len(g) != len(GAME):
        raise ValueError("invalid game row")
    game = dict(zip(GAME, (_scalar(v) for v in g)))
    ev = game["event_id"]
    if game["league"] != league or not isinstance(ev, str) or not ev.isdigit() or len(ev) > 15:
        raise ValueError("invalid game identity")
    if game["completed"] != 1 or game["state"] != "post":
        raise ValueError("only completed games are history")
    if game["box_source"] not in GAME_SOURCES or game["pbp_source"] not in GAME_SOURCES:
        raise ValueError("unknown game source")
    for k in ("home_id", "away_id"):
        if not isinstance(game[k], str) or not _ID.fullmatch(game[k]):
            raise ValueError("invalid team id")
    _utc(game["start"], now)
    _utc(game["fetched_at"], now)
    _utc(game["ended_at"], now, required=False)
    for k in ("start", "fetched_at", "ended_at"):
        # readers compare these columns as text: only the store's exact UTC form keeps text order = time order
        if game[k] is not None and not _ZTIME.fullmatch(game[k]):
            raise ValueError("game timestamp not in the store's UTC form")
    for name, cols, key in (("teams", TEAM, (2,)), ("players", PLAYER, (2,)), ("plays", PLAY, (2,)),
                            ("derived", DERIVED_COLS, (2, 3))):
        rows = bundle[name]
        if not isinstance(rows, list) or len(rows) > 5000:
            raise ValueError("invalid child rows")
        seen = set()
        for row in rows:
            if not isinstance(row, list) or len(row) != len(cols):
                raise ValueError("invalid child row shape")
            for v in row:
                _scalar(v)
            if row[0] != league or row[1] != ev:
                raise ValueError("child row of another game")
            k = tuple(row[i] for i in key)
            if k in seen:
                raise ValueError("duplicate child row")
            seen.add(k)
    teams = {t[2] for t in bundle["teams"]}
    if not teams <= {game["home_id"], game["away_id"]}:
        raise ValueError("team outside the game")
    for p in bundle["players"]:
        if not isinstance(p[2], str) or not _ID.fullmatch(p[2]) or (p[5] is not None and p[5] not in teams):
            raise ValueError("invalid player row")
    for d in bundle["derived"]:
        if d[2] not in ("player", "team") or not isinstance(d[3], str):
            raise ValueError("invalid derived row")
    if bundle["plays_z"] is not None and bundle["plays"]:
        raise ValueError("plays in both tables")
    if bundle["plays_z"] is not None and (not isinstance(bundle["plays_z"], list) or len(bundle["plays_z"]) != 3):
        raise ValueError("invalid packed plays")
    seqs = [p[0] for p in _plays(bundle)]
    if any(not isinstance(s, int) for s in seqs) or seqs != sorted(set(seqs)):
        raise ValueError("invalid play order")
    return game, game_digest(bundle)


# ------------------------------------------------------------------------------------------------- transport
def pack(family, sport, store_name, records):
    if family not in FAMILIES or SPORT_FAMILY.get(sport) != family:
        raise ValueError("invalid family")
    raw = json.dumps({"version": 1, "family": family, "sport": sport, "store": store_name, "records": records},
                     separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_RAW:
        raise ValueError("history packet too large")
    encoded = base64.b64encode(zlib.compress(raw, 9)).decode()
    if len(encoded) > MAX_PACKED:
        raise ValueError("compressed history packet too large")
    return {"packet": encoded, "id": hashlib.sha256(raw).hexdigest()}


def decode(body, now=None):
    """Body -> verified packet. Every row is fully verified (identity, schema, checksum) before anything is queued."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not _PACKET_ID.fullmatch(body["id"]):
        raise ValueError("invalid packet id")
    encoded = body.get("packet")
    if not isinstance(encoded, str) or len(encoded) > MAX_PACKED:
        raise ValueError("invalid packet length")
    try:
        raw = _inflate(base64.b64decode(encoded, validate=True), MAX_RAW)
        if hashlib.sha256(raw).hexdigest() != body["id"]:
            raise ValueError("packet checksum mismatch")
        packet = json.loads(raw)
    except (zlib.error, UnicodeError) as exc:
        raise ValueError("invalid history packet") from exc
    if not isinstance(packet, dict) or set(packet) != {"version", "family", "sport", "store", "records"} or \
            packet["version"] != 1 or packet["family"] not in FAMILIES or \
            SPORT_FAMILY.get(packet["sport"]) != packet["family"]:
        raise ValueError("invalid packet header")
    rows = packet["records"]
    if packet["family"] == "games":
        if packet["store"] != packet["sport"] or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_GAMES:
            raise ValueError("invalid games packet")
        events = set()
        for bundle in rows:
            game, _ = check_game(bundle, packet["sport"], now)
            if game["event_id"] in events:
                raise ValueError("duplicate game in packet")
            events.add(game["event_id"])
    else:
        competition(packet["sport"], packet["store"])
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError("invalid row count")
        chains = {}
        for record in rows:
            r, _ = check_canonical(record, packet["sport"], packet["store"], now)
            chains.setdefault((r["kind"], r["source"], r["source_key"]), []).append(r["revision"])
        for revs in chains.values():
            # every identity travels as its COMPLETE chain 1..k: the comparison with production never relies on rows
            # of an earlier packet (one of which may have been held)
            if sorted(revs) != list(range(1, len(revs) + 1)):
                raise ValueError("incomplete or duplicate identity chain")
    return packet


def root(family):
    if family not in FAMILIES:
        raise ValueError("invalid family")
    from .config import DATA_DIR
    return Path(DATA_DIR) / "existing_history_handoff" / family


def status(packet_id, family, directory=None):
    if not isinstance(packet_id, str) or not _PACKET_ID.fullmatch(packet_id):
        raise ValueError("invalid packet id")
    directory = Path(directory) if directory is not None else root(family)
    receipt = directory / "receipts" / (packet_id + ".json")
    if receipt.is_file():
        return json.loads(receipt.read_text(encoding="utf-8"))
    state = "queued" if (directory / "pending" / (packet_id + ".json")).is_file() else "not_received"
    return {"id": packet_id, "state": state}


def _atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix="packet-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _reserve_bytes():
    try:
        return max(256, int(os.environ.get("SCOUT_EXISTING_HISTORY_RESERVE_MB", "1024"))) * 1024 ** 2
    except ValueError:
        return 1024 ** 3


def flush(body, directory=None):
    """Writer-thread only: spool one verified packet. A receipt is issued only by the worker after its commit."""
    packet = decode(body)
    directory = Path(directory) if directory is not None else root(packet["family"])
    current = status(body["id"], packet["family"], directory)
    if current["state"] != "not_received":
        return
    pending = directory / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in pending.glob("*.json")) >= MAX_PENDING:
        raise Capacity("history queue capacity reached")
    if shutil.disk_usage(pending).free < _reserve_bytes():
        raise Capacity("history queue disk reserve reached")
    _atomic(pending / (body["id"] + ".json"), {"packet": body["packet"], "id": body["id"]})


_QUEUE = queue.Queue(maxsize=32)
_LOCK = threading.Lock()
_WRITER = [None]
_STATS = {"written": 0, "errors": 0}


def enqueue(body):
    try:
        _QUEUE.put_nowait(body)
    except queue.Full:
        return False
    with _LOCK:
        if _WRITER[0] is None or not _WRITER[0].is_alive():
            _WRITER[0] = threading.Thread(target=_write, name="existing-history-spool", daemon=True)
            _WRITER[0].start()
    return True


def _write():
    while True:
        body = _QUEUE.get()
        try:
            flush(body)
            with _LOCK:
                _STATS["written"] += 1
        except Exception:                               # noqa: BLE001 - never log text (could carry credentials)
            with _LOCK:
                _STATS["errors"] += 1
        finally:
            _QUEUE.task_done()


# ------------------------------------------------------------------------------------------------- apply: shared
LEDGER_PACKETS = ("CREATE TABLE IF NOT EXISTS history_handoff_packets (packet_id TEXT PRIMARY KEY, "
                  "imported_at TEXT NOT NULL, rows INTEGER NOT NULL, added INTEGER NOT NULL, "
                  "present INTEGER NOT NULL, superseded INTEGER NOT NULL)")
LEDGER_RECORDS = ("CREATE TABLE IF NOT EXISTS history_handoff_records (record_id TEXT PRIMARY KEY, "
                  "packet_id TEXT NOT NULL, source_known_at TEXT NOT NULL, source_stored_at TEXT NOT NULL, "
                  "imported_at TEXT NOT NULL)")
LEDGER_GAMES = ("CREATE TABLE IF NOT EXISTS history_handoff_games (league TEXT NOT NULL, event_id TEXT NOT NULL, "
                "packet_id TEXT NOT NULL, digest TEXT NOT NULL, source_fetched_at TEXT, source_ended_at TEXT, "
                "imported_at TEXT NOT NULL, PRIMARY KEY (league, event_id))")


LEDGER_STAGED = ("CREATE TABLE IF NOT EXISTS history_handoff_staged (packet_id TEXT PRIMARY KEY, packet TEXT NOT NULL, "
                 "digest TEXT NOT NULL, staged_at TEXT NOT NULL)")


def _after_insert(n):
    """Test / rehearsal hook (interruption mid-activation); no-op in production."""


def _step(name):
    """Test hook between the two transactions ('staged' = the STAGE COMMIT returned); no-op in production."""


def _imported_at(now):
    return now.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# Publication: sports/publication.py (pending -> activation, shared with the new-seven importer). Transaction 1 stages
# the verified packet in the target file (durable, read by no reader); transaction 2 (activation) samples the
# availability AFTER the stage commit returned, checks production, copies the rows with that availability, deletes the
# staged packet and writes the ledgers. A retry of a staged-but-not-activated packet resumes activation.
def _clock():
    from . import publication
    return publication.clock()


def _commit(con):
    """COMMIT (a hook so tests can time it / fail it)."""
    con.commit()


def _stage(con, packet, packet_id, ledgers):
    """STAGE transaction. -> False when the packet was already activated (nothing staged), else True."""
    con.execute("BEGIN IMMEDIATE")
    try:
        for ddl in (LEDGER_PACKETS, LEDGER_STAGED) + tuple(ledgers):
            con.execute(ddl)
        if con.execute("SELECT 1 FROM history_handoff_packets WHERE packet_id = ?", (packet_id,)).fetchone():
            con.rollback()
            return False
        text = json.dumps(packet, separators=(",", ":"), allow_nan=False)
        con.execute("INSERT OR IGNORE INTO history_handoff_staged (packet_id, packet, digest, staged_at) VALUES (?,?,?,?)",
                    (packet_id, text, hashlib.sha256(text.encode()).hexdigest(), _imported_at(_clock())))
        _commit(con)
    except BaseException:
        if con.in_transaction:
            con.rollback()
        raise
    _step("staged")
    return True


def _begin_activation(con, packet_id, fixed):
    """ACTIVATE transaction start. -> (provisional stamp, staged packet or None when already activated). The real
    availability is sampled by _finish_activation, after every check and insert."""
    con.execute("BEGIN IMMEDIATE")
    stamp = _imported_at(fixed if fixed is not None else _clock())
    r = con.execute("SELECT packet, digest FROM history_handoff_staged WHERE packet_id = ?", (packet_id,)).fetchone()
    if r is None:
        return stamp, None
    if hashlib.sha256(r[0].encode()).hexdigest() != r[1]:
        raise ValueError("staged packet corrupted")
    return stamp, json.loads(r[0])


def _set_stamp(con, family, packet_id, stamp):
    """Every row this packet inserted (found by its ledger rows) gets availability `stamp`."""
    if family != "games":
        con.execute("UPDATE records SET known_at = ?, stored_at = ? WHERE record_id IN (SELECT record_id FROM "
                    "history_handoff_records WHERE packet_id = ?)", (stamp, stamp, packet_id))
        con.execute("UPDATE history_handoff_records SET imported_at = ? WHERE packet_id = ?", (stamp, packet_id))
    else:
        con.execute("UPDATE history_handoff_games SET imported_at = ? WHERE packet_id = ?", (stamp, packet_id))
    con.execute("UPDATE history_handoff_packets SET imported_at = ? WHERE packet_id = ?", (stamp, packet_id))


def _finish_activation(con, family, packet_id, fixed):
    """Last step of ACTIVATE: availability sampled NOW (after conflict checks, capacity and every insert), the
    packet's rows re-stamped to it, the staged packet deleted, COMMIT. -> availability text."""
    from . import publication
    _step("activated_rows")
    stamp = _imported_at(fixed if fixed is not None else publication.activation_stamp(_clock()))
    _set_stamp(con, family, packet_id, stamp)
    _unstage(con, packet_id)
    _commit(con)
    return stamp


def _done(con, packet_id):
    done = con.execute("SELECT rows, added, present, superseded, imported_at FROM history_handoff_packets "
                       "WHERE packet_id = ?", (packet_id,)).fetchone()
    if done is None:
        return None
    return {"id": packet_id, "state": "applied", "rows": done[0], "added": done[1], "present": done[2],
            "superseded": done[3], "available_from": done[4], "replayed": True}


def _unstage(con, packet_id):
    con.execute("DELETE FROM history_handoff_staged WHERE packet_id = ?", (packet_id,))


# ------------------------------------------------------------------------------------------- apply: canonical
def _expansion_root():
    from . import expansion_board
    return expansion_board.root("soccer").parent


_TARGETS = {}      # one isolated_database check (a scan of the store) per store per worker process


def canonical_target(sport, comp, expansion_root=None):
    from .expansion import isolated_database
    competition(sport, comp)
    base = Path(expansion_root) if expansion_root else _expansion_root()
    key = (str(base), comp)
    if key not in _TARGETS or not _TARGETS[key].exists():
        _TARGETS[key] = isolated_database(base, comp)
    return _TARGETS[key]


def _canonical_capacity(path, sport, adds):
    from .expansion_history import stored_size, storage_budget_mb
    used = stored_size(path.parent.parent)
    need = sum(len(r["payload"]) + 900 for r in adds) * 2
    if adds and used + need > storage_budget_mb() * 1024 ** 2 * HEADROOM:
        raise Capacity("history budget reached; packet kept queued")
    if adds and shutil.disk_usage(path.parent).free < _reserve_bytes() + need:
        raise Capacity("disk reserve reached; packet kept queued")


def _split(content_hash):
    return str(content_hash).split("~", 1)[0]


def apply_canonical(packet, packet_id, expansion_root=None, now=None):
    """STAGE then ACTIVATE (sports/publication.py) -> receipt dict (state applied | held). Raises Capacity / sqlite3
    errors before activation commits (the packet stays queued; staged rows stay pending and are resumed)."""
    from . import store
    fixed, now = now, now or datetime.now(timezone.utc)
    sport, comp = packet["sport"], packet["store"]
    for r in packet["records"]:
        check_canonical(r, sport, comp, now)
    path = canonical_target(sport, comp, expansion_root)
    with closing(store.connect(path)) as con:
        if not _stage(con, packet, packet_id, (LEDGER_RECORDS, "CREATE INDEX IF NOT EXISTS "
                                               "history_handoff_records_packet ON history_handoff_records (packet_id)")):
            return _done(con, packet_id)
        imported_at, staged = _begin_activation(con, packet_id, fixed)
        try:
            if staged is None:
                con.rollback()
                done = _done(con, packet_id)
                if done is None:
                    raise RuntimeError("staged packet vanished before activation")
                return done
            rows = [check_canonical(r, sport, comp, now)[0] for r in staged["records"]]
            groups = {}
            for r in rows:
                groups.setdefault((r["kind"], r["source"], r["source_key"]), []).append(r)
            for g in groups.values():
                g.sort(key=lambda r: r["revision"])
            adds, present, conflicts = [], 0, []
            for ident, incoming in groups.items():
                # incoming = the identity's complete chain 1..k (decode enforces it); production = every stored
                # revision, hot or archived (records_all), as of THIS activation (it may have moved since staging)
                prod = con.execute("SELECT revision, content_hash FROM records_all WHERE kind = ? AND "
                                   "source = ? AND source_key = ? ORDER BY revision", ident).fetchall()
                if not prod:
                    adds.extend(incoming)
                    continue
                top = prod[-1][0]
                chain = [(p[0], p[1]) for p in prod]
                if chain == [(r["revision"], r["content_hash"]) for r in incoming[:len(chain)]]:
                    # production's chain is a prefix of the artifact's: the rest are later revisions of the same
                    # lineage (appended with their own numbers top+1.., available from activation)
                    present += len(chain)
                    adds.extend(incoming[len(chain):])
                    continue
                if {_split(r["content_hash"]) for r in incoming} <= {_split(p[1]) for p in prod}:
                    present += len(incoming)   # stale snapshot: production already holds all of it (and more)
                    continue
                conflicts.append({"identity": list(ident), "reason": "production_differs", "production_top": top,
                                  "production": [[p[0], _split(p[1])] for p in prod],
                                  "incoming": [[r["revision"], _split(r["content_hash"])] for r in incoming]})
            if conflicts:
                _unstage(con, packet_id)            # held: nothing published, the staged copy goes (the spool keeps it)
                _commit(con)
                return {"id": packet_id, "state": "held", "rows": len(rows), "added": 0, "present": present,
                        "conflicts": conflicts[:200], "conflict_count": len(conflicts),
                        "store": f"{sport}/{comp}"}
            _canonical_capacity(path, sport, adds)
            for i, r in enumerate(adds):
                con.execute("INSERT INTO records (kind, record_id, source, source_key, revision, content_hash, "
                            "schema_version, league, event_id, player_id, stat, platform, line, observed_at, known_at, "
                            "stored_at, payload, last_seen_at, seen_count, late, source_updated_at, "
                            "last_source_updated_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (r["kind"], r["record_id"], r["source"], r["source_key"], r["revision"],
                             r["content_hash"], r["schema_version"], r["league"], r["event_id"], r["player_id"],
                             r["stat"], r["platform"], r["line"], r["observed_at"], imported_at, imported_at,
                             r["payload"], r["last_seen_at"], r["seen_count"], r["late"], r["source_updated_at"],
                             r["last_source_updated_at"], r["origin"]))
                con.execute("INSERT INTO history_handoff_records (record_id, packet_id, source_known_at, "
                            "source_stored_at, imported_at) VALUES (?,?,?,?,?)",
                            (r["record_id"], packet_id, r["known_at"], r["stored_at"], imported_at))
                _after_insert(i + 1)
            con.execute("INSERT INTO history_handoff_packets (packet_id, imported_at, rows, added, present, superseded) "
                        "VALUES (?,?,?,?,?,0)", (packet_id, imported_at, len(rows), len(adds), present))
            imported_at = _finish_activation(con, sport, packet_id, fixed)
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {"id": packet_id, "state": "applied", "rows": len(rows), "added": len(adds), "present": present,
            "superseded": 0, "available_from": imported_at}


# ----------------------------------------------------------------------------------------------- apply: games
def games_target():
    from .config import DATA_DIR
    if os.environ.get("SPORTS_DB_DSN"):
        raise RuntimeError("games handoff supports the SQLite game store only")
    return Path(DATA_DIR) / "games.db"


def _check_game_schema(con):
    GAME, TEAM, PLAYER, PLAY, PACK = _cols()
    for table, cols in (("sports_game_games", GAME), ("sports_game_teams", TEAM), ("sports_game_players", PLAYER),
                        ("sports_game_plays", PLAY), ("sports_game_derived", DERIVED_COLS),
                        ("sports_game_plays_z", ("league", "event_id", "n", "cols", "data"))):
        have = tuple(r[1] for r in con.execute(f"PRAGMA table_info({table})"))
        if have != tuple(cols):
            raise RuntimeError("game store schema differs; refusing to write")


def apply_games(packet, packet_id, path=None, now=None):
    """STAGE then ACTIVATE (sports/publication.py) -> receipt dict (state applied | held)."""
    GAME, TEAM, PLAYER, PLAY, PACK = _cols()
    fixed, now = now, now or datetime.now(timezone.utc)
    league = packet["sport"]
    for b in packet["records"]:
        check_game(b, league, now)
    path = Path(path) if path else games_target()
    if not path.is_file():
        raise RuntimeError("game store missing; refusing to create one")
    with closing(sqlite3.connect(path, timeout=30)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=30000")
        _check_game_schema(con)
        if not _stage(con, packet, packet_id, (LEDGER_GAMES, "CREATE INDEX IF NOT EXISTS history_handoff_games_packet "
                                               "ON history_handoff_games (packet_id)")):
            return _done(con, packet_id)
        imported_at, staged = _begin_activation(con, packet_id, fixed)
        try:
            if staged is None:
                con.rollback()
                done = _done(con, packet_id)
                if done is None:
                    raise RuntimeError("staged packet vanished before activation")
                return done
            bundles = []
            for b in staged["records"]:
                game, digest = check_game(b, league, now)
                bundles.append((b, game, digest))
            adds, present, superseded, conflicts = [], 0, 0, []
            for b, game, digest in bundles:
                ev = game["event_id"]
                prod = game_bundle(con, league, ev)
                if prod is None:
                    orphan = any(con.execute(f"SELECT 1 FROM {t} WHERE league = ? AND event_id = ? LIMIT 1",
                                             (league, ev)).fetchone()
                                 for t in ("sports_game_teams", "sports_game_players", "sports_game_plays",
                                           "sports_game_plays_z", "sports_game_derived"))
                    if orphan:
                        conflicts.append({"league": league, "event_id": ev, "reason": "orphan_rows_in_production"})
                    else:
                        adds.append((b, game, digest))
                    continue
                prod_digest = game_digest(prod)
                if prod_digest == digest:
                    present += 1
                    continue
                prod_fetched = dict(zip(GAME, prod["game"]))["fetched_at"]
                pt, it = _instant(prod_fetched), _instant(game["fetched_at"])
                if pt is not None and it is not None and pt >= it:
                    superseded += 1            # production holds a later read: never regressed by an older snapshot
                    continue
                conflicts.append({"league": league, "event_id": ev, "reason": "production_differs",
                                  "production_digest": prod_digest, "incoming_digest": digest,
                                  "production_fetched_at": prod_fetched, "incoming_fetched_at": game["fetched_at"]})
            if conflicts:
                _unstage(con, packet_id)
                _commit(con)
                return {"id": packet_id, "state": "held", "rows": len(bundles), "added": 0, "present": present,
                        "superseded": superseded, "conflicts": conflicts, "conflict_count": len(conflicts),
                        "store": league}
            need = sum(len(_canon_json(b)) for b, _, _ in adds) * 2
            if adds and shutil.disk_usage(path.parent).free < _reserve_bytes() + need:
                raise Capacity("disk reserve reached; packet kept queued")
            cap = int(os.environ.get("SCOUT_EXISTING_HISTORY_GAMES_MAX_MB", "4096")) * 1024 ** 2
            size = sum(p.stat().st_size for p in (path, Path(str(path) + "-wal")) if p.exists())
            if adds and size + need > cap:
                raise Capacity("game store cap reached; packet kept queued")
            n = 0
            for b, game, digest in adds:
                # every source column verbatim (start / ended_at / fetched_at keep their meaning); availability is
                # the ledger's imported_at, which every as-of reader applies (sports/games/imported.py)
                con.execute("INSERT INTO sports_game_games (%s) VALUES (%s)" % (", ".join(GAME), ",".join("?" * len(GAME))),
                            [game[c] for c in GAME])
                for table, cols, key in (("sports_game_teams", TEAM, "teams"), ("sports_game_players", PLAYER, "players"),
                                         ("sports_game_plays", PLAY, "plays"),
                                         ("sports_game_derived", DERIVED_COLS, "derived")):
                    if b[key]:
                        con.executemany("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(cols),
                                                                            ",".join("?" * len(cols))), b[key])
                if b["plays_z"] is not None:
                    con.execute("INSERT INTO sports_game_plays_z (league, event_id, n, cols, data) VALUES (?,?,?,?,?)",
                                (league, game["event_id"], *b["plays_z"]))
                con.execute("INSERT INTO history_handoff_games (league, event_id, packet_id, digest, source_fetched_at, "
                            "source_ended_at, imported_at) VALUES (?,?,?,?,?,?,?)",
                            (league, game["event_id"], packet_id, digest, game["fetched_at"], game["ended_at"],
                             imported_at))
                n += 1
                _after_insert(n)
            con.execute("INSERT INTO history_handoff_packets (packet_id, imported_at, rows, added, present, superseded) "
                        "VALUES (?,?,?,?,?,?)", (packet_id, imported_at, len(bundles), len(adds), present, superseded))
            imported_at = _finish_activation(con, "games", packet_id, fixed)
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {"id": packet_id, "state": "applied", "rows": len(bundles), "added": len(adds), "present": present,
            "superseded": superseded, "available_from": imported_at}


# -------------------------------------------------------------------------------------------------- worker
def apply(packet, packet_id, games_path=None, expansion_root=None, now=None):
    if packet["family"] == "games":
        return apply_games(packet, packet_id, games_path, now)
    return apply_canonical(packet, packet_id, expansion_root, now)


def _queue_key(p):
    """Oldest first; a file removed after the glob sorts last (audit-1215 #74 follow-up) and is skipped at its read."""
    try:
        return (0, p.stat().st_mtime_ns, p.name)
    except FileNotFoundError:
        return (1, 0, p.name)


def drain(family, directory=None, seconds=20, games_path=None, expansion_root=None, now=None):
    """Apply queued packets oldest first, each in one transaction. Applied / held -> durable receipt (a held packet
    and its conflict report are kept under held/); capacity, busy or I/O errors leave the packet queued."""
    if family not in FAMILIES:
        raise ValueError("invalid family")
    if not 0 < seconds <= 60:
        raise ValueError("invalid worker time budget")
    directory = Path(directory) if directory is not None else root(family)
    deadline = time.monotonic() + seconds
    out = {"applied": 0, "added": 0, "present": 0, "superseded": 0, "held": 0, "rejected": 0, "errors": 0}
    pending = sorted((directory / "pending").glob("*.json"), key=_queue_key)
    for path in pending:
        if time.monotonic() >= deadline:
            break
        try:                    # audit-1215 #74: an I/O error reading the spool is not the packet's content - it
            size = path.stat().st_size                 # stays queued (resumed next run), never a terminal 'rejected'
            raw = path.read_bytes() if size <= MAX_PACKED + 256 else None
        except FileNotFoundError:                      # removed between the glob and the read: nothing to apply here,
            continue                                   # the rest of the queue still drains
        except OSError as exc:
            out["errors"] += 1
            out["last_error_type"] = type(exc).__name__
            break
        try:
            if raw is None:
                raise ValueError("queued packet too large")
            body = json.loads(raw.decode("utf-8"))
            if path.stem != body.get("id"):
                raise ValueError("packet path mismatch")
            packet = decode(body, now)
            if packet["family"] != family:
                raise ValueError("packet of another family")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            # a corrupted spool file is never applied; it is kept under rejected/ and the sender sees 'rejected'
            (directory / "rejected").mkdir(parents=True, exist_ok=True)
            os.replace(path, directory / "rejected" / path.name)
            if _PACKET_ID.fullmatch(path.stem):
                _atomic(directory / "receipts" / (path.stem + ".json"),
                        {"id": path.stem, "state": "rejected", "error": type(exc).__name__})
            out["rejected"] += 1
            continue
        try:
            receipt = apply(packet, body["id"], games_path, expansion_root, now)
        except (Capacity, OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            # stop the run on any failure: a packet may already be staged (pending, durable); staging the rest of the
            # queue behind it would grow the target unboundedly. The packet stays queued and is resumed next run.
            out["errors"] += 1
            out["last_error_type"] = type(exc).__name__
            if isinstance(exc, Capacity):
                out["capacity"] = True
            break
        if receipt["state"] == "held":
            (directory / "held").mkdir(parents=True, exist_ok=True)
            _atomic(directory / "reports" / (body["id"] + ".json"), receipt)
            os.replace(path, directory / "held" / path.name)
            receipt = {k: v for k, v in receipt.items() if k != "conflicts"}
            out["held"] += 1
        else:
            out["applied"] += 1
            for k in ("added", "present", "superseded"):
                out[k] += receipt.get(k, 0)
        _atomic(directory / "receipts" / (body["id"] + ".json"), receipt)
        if path.exists():
            path.unlink()
    out["pruned_receipts"] = prune_receipts(directory)
    return out


RECEIPT_DAYS = 14


def prune_receipts(directory, limit=500):
    """Bounded spool: applied receipts older than RECEIPT_DAYS go (the target's ledger table still refuses a replay);
    held / rejected receipts and every conflict report stay."""
    cutoff = time.time() - RECEIPT_DAYS * 86400
    n = 0
    for p in (Path(directory) / "receipts").glob("*.json"):
        if n >= limit:
            break
        try:
            if p.stat().st_mtime < cutoff and json.loads(p.read_text(encoding="utf-8")).get("state") == "applied":
                p.unlink()
                n += 1
        except (OSError, ValueError):
            continue
    return n


def requeue_held(family, directory=None):
    """Operator action after a conflict is resolved: held packets go back to the queue (re-verified, re-checked)."""
    directory = Path(directory) if directory is not None else root(family)
    n = 0
    for path in sorted((directory / "held").glob("*.json")):
        receipt = directory / "receipts" / path.name
        if receipt.exists():
            receipt.unlink()
        (directory / "pending").mkdir(parents=True, exist_ok=True)
        os.replace(path, directory / "pending" / path.name)
        n += 1
    return n


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python -m sports.existing_history_handoff")
    p.add_argument("family", choices=FAMILIES)
    p.add_argument("--requeue-held", action="store_true")
    a = p.parse_args(argv)
    if not on():
        print(json.dumps({"state": "disabled"}))
        return 0
    if a.requeue_held:
        print(json.dumps({"requeued": requeue_held(a.family)}))
        return 0
    result = drain(a.family, seconds=10 if a.family == "games" else 20)
    print(json.dumps(result, sort_keys=True))
    return 1 if result["errors"] or result["rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

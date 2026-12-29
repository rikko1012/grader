"""Official CBB game facts for current quotes whose model receipt has gone stale.

The worker withholds stale and repriced forecasts. The inventory reader still
lists those offers. Prove their players again on this build's calendar, roster
and history snapshot. A previous receipt can veto an identity, never supply a
game, price, probability, projection, grade or stake.
"""
import re
import time
from time import process_time

from . import identity, member, research

_ESPN = re.compile(r"cbb:espn:[1-9][0-9]*")
_PLAYERS = {
    "underdog": re.compile(r"cbb:underdog:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"),
    "prizepicks": re.compile(r"cbb:prizepicks:[1-9][0-9]*"),
}
_ID = ("event_id", "player_id", "team_id", "opponent_id", "role")
_BAD = (TypeError, KeyError, ValueError, IndexError, AttributeError, OverflowError)


class Pending:
    def __init__(self, now, proofs=None):
        self.now = now
        self.wait = {}
        self.proofs = proofs
        self.joined = {}
        self.exact = set()
        self.done = []

    def stage(self, rid, offer, receipt, *, joined=False):
        queue = self.joined if joined else self.wait
        if len(queue) >= 384:
            return
        try:
            old, proof = receipt["shadow"]["offer"], receipt["identity"]
            platform = offer["platform"]
            if (platform not in _PLAYERS or offer["variant"] != "standard"
                    or offer["scope"] != "full_game" or offer["stat"] not in research.MARKETS["cbb"]
                    or offer.get("pair") or not member._num(offer["line"])
                    or not member._offer_ok("cbb", platform, offer, self.now, {})
                    or rid != member.row_id("cbb", platform, offer["offer_id"])
                    or not _PLAYERS[platform].fullmatch(offer["player_id"])
                    or not re.fullmatch("cbb:" + platform + ":[1-9][0-9]*", offer["event_id"])
                    or any(offer[k] != old[k] for k in ("sport", "platform", "offer_id", "event_id", "player_id",
                                                       "player", "team", "opponent", "start", "stat", "scope", "variant"))
                    or not offer["team"] or not offer["opponent"] or offer["team"] == offer["opponent"]
                    or len(offer["teams"]) != 2 or set(offer["teams"]) != {offer["team"], offer["opponent"]}
                    or proof["source"] != "espn" or proof["team_id"] == proof["opponent_id"]
                    or not _ESPN.fullmatch(proof["event_id"]) or not _ESPN.fullmatch(proof["player_id"])
                    or offer.get("role") not in ("C", "G", "F", "G-F", "F-C") or proof["role"] != offer["role"]
                    or identity.instant(proof["source_start"]) != identity.instant(offer["start"])
                    or not identity.instant(receipt["forecast_at"]) <= identity.instant(receipt["captured_at"])
                       <= identity.instant(offer["observed_at"]) <= self.now
                    or receipt["quote"].get("fresh") is not True or member.join_problem(old, receipt, self.now)
                    or proof["proof"].get("roster_basis") or "cbb_number" in proof["proof"]):
                return
            if self.proofs is not None and platform == "prizepicks" and member.quote_matches(offer, receipt):
                self.exact.add(rid)
            if not joined or rid in self.exact:
                queue[rid] = (offer, tuple(proof[k] for k in _ID))
        except _BAD:
            return

    def collect(self, events, players, at, memo, prior_games, end, *, metrics=None):
        # Existing offers and optional research go first. Share the worker's
        # reader and its original cutoff, including all corrections and DNPs.
        # A cold first page can take the entire 750 ms without doing much
        # CPU work. Only current missing logs may use spare wall time inside
        # this pass. Neither a renewal nor a later worker gets a longer clock.
        started, cpu = time.monotonic(), process_time()
        stop = started + .75
        waiting = len(self.wait)

        def expired(i):
            tick = time.monotonic()
            if tick < end and (tick < stop or i < waiting and process_time() - cpu < .75):
                return False
            if i < waiting and metrics is not None:
                metrics["cbb_pending_time_deferred"] = waiting - i
            return True

        if expired(0):
            return
        roster = {(p["id"], p["team_id"]): p for p in players}
        # Never spend an existing pending row's time on a future renewal.
        by_player = lambda item: item[1][1][1]  # noqa: E731
        queue = sorted(self.wait.items(), key=by_player) + sorted(self.joined.items(), key=by_player)
        for i, (rid, (o, expected)) in enumerate(queue):
            if expired(i):
                break
            try:
                proof = identity.resolve(o, events, players, now=at, memo=memo)
                if (not proof["resolved"] or proof["source"] != "espn"
                        or tuple(proof[k] for k in _ID) != expected
                        or identity.instant(proof["source_start"]) != identity.instant(o["start"])
                        or proof["proof"].get("roster_basis") or "cbb_number" in proof["proof"]
                        or any(not 0 <= (self.now - identity.instant(proof["proof"][k])).total_seconds()
                               < member.SOURCE_MAX_AGE_S - member.SNAPSHOT_MAX_AGE_S
                               for k in ("event_observed_at", "player_observed_at"))):
                    continue
                pid, eid = proof["player_id"], proof["event_id"]
                player = roster[pid, proof["team_id"]]
                status = (player.get("context") or {}).get("status")
                if status is not None and status.get("type") != "active":
                    continue
                if expired(i):
                    break
                boxes = prior_games(pid)
                if expired(i):
                    break
                if not boxes or any(b["source"] != "espn" or b["player_id"] != pid for b in boxes):
                    continue
                card = research.card(boxes, "cbb", pid, o["stat"], o["line"], before=at, known_by=at,
                                     context_filter={"completed": True}, game_limit=20)
                games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in card["games"]]
                if not games or any(not _ESPN.fullmatch(key) or key == eid or not member._num(value)
                                    or value < 0 or int(value) != value for key, _, _, value in games):
                    continue
                pending = member._bare_row("cbb", rid, o, self.now, pending=True)
                pending["research_log"] = dict(event_id=eid, player_id=pid, stat=o["stat"], scope=o["scope"],
                                               games=games, history_at=at)
                if expired(i):
                    break
                if rid not in self.joined:
                    self.done.append(pending)
                    if metrics is not None and time.monotonic() >= stop:
                        metrics["cbb_pending_wait_logs"] = metrics.get("cbb_pending_wait_logs", 0) + 1
                if rid in self.exact:
                    self.proofs.observe(pending, proof, at)
            except _BAD:
                continue

    def publish(self, doc, max_rows, max_bytes):
        # No recovered log may displace a quote, earlier lock or original log.
        rows, counts = doc["rows"], doc["counts"]
        free = max_bytes - len(member._canon(doc).encode()) - 512
        seen = {r["row_id"] for r in rows}
        locked = {(r["offer"]["platform"], r["offer"]["event_id"]) for r in rows if r.get("source_lock")}
        for row in self.done:
            if len(rows) >= max_rows or free < 256:
                break
            o = row["offer"]
            if row["row_id"] in seen or (o["platform"], o["event_id"]) in locked:
                continue
            size = len(member._canon(row).encode()) + 1
            if size <= free:
                free -= size
                rows.append(row)
                seen.add(row["row_id"])
                counts["rows"] = len(rows)
                for key in ("cbb_pending_logs", "research_logs", "prices_" + o["platform"] + "_expected",
                            "awaiting_analysis"):
                    counts[key] = counts.get(key, 0) + 1

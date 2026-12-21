"""Tennis record corrections (Codex F, 2026-12-03): appended, never deleted, read by expansion_settle.record.

Two defects made one real prop count twice in the settled chance bands (cs2_scout_ops/logs/repairs_1203/tennis-identity):
- offer_relink: one platform offer (same platform + offer id = the same quote) was graded under two identities. 88 PrizePicks
  offers moved from a 365Scores WTA 125 event to the ESPN WTA event of the same match mid-life; 24 then entered the bands
  twice (extra 17 W / 7 L). The correction names the identity the offer was graded under last (kept) and the earlier ones
  (superseded); the record keys the offer's superseded forecasts to the kept identity, so the offer counts once - its
  newest reviewed forecast - and never zero times (an offer settled only under its old identity still counts).
- identity_link: one real WTA 125 / Challenger match is listed by the tour store (ESPN 'wta' / 'atp') AND the lower-level
  store (365Scores 'wta125' / 'atp_challenger'). PrizePicks offers resolve to the tour store, Underdog offers to the 365Scores
  store (expansion_history.resolve), so the same player's prop sat under two (event, player) keys. The correction maps the
  365Scores (event, player) to the tour store's (event, player) - the identity resolve itself prefers when it sees both.
  Neither platform's quote is a duplicate of the other: the link only says both are the same real (event, player).

Exact evidence only (never names alone) - the expansion_history.resolve two-store rule plus a tournament check:
  1. same tour family: {'wta', 'wta125'} or {'atp', 'atp_challenger'}; singles events only;
  2. starts at most TWO_STORE_GAP_S (30 min) apart in the stores' own catalogs (matches.json);
  3. the exact same player PAIR: each participant of one event equals exactly one participant of the other by
     expansion_history.player_names (normalized full name, the source's long name, checked book labels) and the cross
     pairing does not hold - both players, never one;
  4. one answer: the low event has exactly one such tour event and the tour event exactly one such low event (over the whole
     catalogs, not only offered events);
  5. tournament consistency: the two stores name tournaments differently ('LP Open' vs 'WTA 125K Colina'), so name
     equality cannot be the test. Instead every exact pair found by 1-4 between the tour store's tournament (event id
     segment, e.g. ESPN '867-2026') and the low store's tournament (365Scores competition id, e.g. '7786') must pair those
     two tournaments only: a tournament paired with two different tournaments of the other store links nothing.
     This is a one-to-one CONSISTENCY check built from the rule 1-4 pairs, not an independent tournament source: when
     the two tournaments share a single exact pair it adds nothing beyond rules 1-4. The evidence records how many exact
     pairs support the tournament pairing ('tournament_pairs'), so a link resting on one pair is visible.
Outcomes (actuals, set scores) are never evidence. A failed or missing catalog read writes nothing and revokes nothing
(transient-failure rule). A link that later meets a positive contradiction (rule 4 or 5 now fails with both events still in
the catalogs) gets an appended identity_unlink; the record applies the newest correction of each link.

Worker only (expansion_learning.cycle, tennis): never a member request. At most one run per RUN_EVERY_S.
"""
from __future__ import annotations

import json
import os
import time
import shutil
import zlib
from contextlib import closing

from . import expansion_board as boards
from .contracts import now_utc, parse_utc
from .expansion import COMPETITIONS

TABLE = 'record_corrections'
RUN_EVERY_S = 1800
CATALOG_MAX_BYTES = 5_000_000            # the history job's own limit for matches.json
FAMILIES = (('wta', 'wta125'), ('atp', 'atp_challenger'))     # (tour store, lower-level store)
VERSION = 'rc-1'


def dedupe_on():
    """expansion_settle.record applies the appended corrections. Rollback SOCCER_TENNIS_RECORD_DEDUPE=0 (read per record
    computation): the bands count every (event, player) key as stored again. The corrections table stays as written."""
    return os.environ.get('SOCCER_TENNIS_RECORD_DEDUPE', '1') != '0'


def _digest(x):
    from .expansion_forecasts import digest
    return digest(x)


def ensure(c):
    c.execute(f'CREATE TABLE IF NOT EXISTS {TABLE}(id TEXT PRIMARY KEY, kind TEXT, made_at TEXT, payload TEXT)')
    c.execute(f'CREATE TABLE IF NOT EXISTS {TABLE}_runs(k TEXT PRIMARY KEY, at TEXT)')


def _append(c, kind, key, payload, now):
    rid = _digest([kind, VERSION, key])
    return c.execute(f'INSERT OR IGNORE INTO {TABLE} VALUES (?,?,?,?)',
                     (rid, kind, now, json.dumps({**payload, 'kind': kind, 'version': VERSION, 'made_at': now},
                                                 sort_keys=True, separators=(',', ':')))).rowcount


# ------------------------------------------------------------------------------------------------ offer relinks
def relinks(rows):
    """rows: (platform, offer_id, event_id, player_id, made_at, stat, scope). -> {(platform, offer_id): correction payload}
    for each offer graded under 2+ identities: kept = the identity of its newest forecast."""
    by = {}
    for platform, oid, ev, pl, made, stat, scope in rows:
        if not platform or not oid or not ev:
            continue
        ids = by.setdefault((platform, str(oid)), {})
        k = (ev, pl)
        prev = ids.get(k)
        if prev is None or (made or '') > prev[0]:
            ids[k] = (made or '', stat, scope)
    out = {}
    for (platform, oid), ids in by.items():
        if len(ids) < 2:
            continue
        kept = max(ids, key=lambda k: (ids[k][0], k))
        sup = sorted(k for k in ids if k != kept)
        out[(platform, oid)] = {
            'platform': platform, 'offer_id': oid, 'stat': ids[kept][1], 'scope': ids[kept][2],
            'kept': {'event_id': kept[0], 'player_id': kept[1], 'last_made': ids[kept][0]},
            'superseded': [{'event_id': e, 'player_id': p, 'last_made': ids[(e, p)][0]} for e, p in sup],
            'reason': ('Same platform offer id graded under more than one identity (the offer was relinked to another event '
                       'listing): one quote, counted once under the identity it was graded under last.')}
    return out


def _relink_sig(p):
    """(kept (ev, pl), superseded ((ev, pl), ...)) of an offer_relink payload - its identities without the times."""
    return ((p['kept']['event_id'], p['kept']['player_id']),
            tuple(sorted((x['event_id'], x['player_id']) for x in p['superseded'])))


# ------------------------------------------------------------------------------------------------ identity links
def _names(p):
    from .expansion_history import player_names
    return player_names(p) if isinstance(p, dict) else set()


def _participants(m):
    """The event's participant dicts, or [] when the list is malformed (the event is skipped: nothing linked from it)."""
    ps = m.get('participants')
    return ps if isinstance(ps, list) and all(isinstance(p, dict) for p in ps) else []


def _pairing(low, tour):
    """[(low participant, tour participant)] when the two events hold the exact same player pair, else None. Each low
    participant must equal exactly one tour participant and the two pairings must not both hold (no ambiguity)."""
    a, b = _participants(low), _participants(tour)
    if len(a) != 2 or len(b) != 2 or not all(p.get('id') for p in a + b):
        return None
    na, nb = [_names(p) for p in a], [_names(p) for p in b]
    if not all(na) or not all(nb):
        return None
    hit = [[bool(na[i] & nb[j]) for j in (0, 1)] for i in (0, 1)]
    if any(all(row) for row in hit) or any(hit[0][j] and hit[1][j] for j in (0, 1)):
        return None                                      # one name on both sides: not an exact pair
    if hit[0][0] and hit[1][1]:
        return [(a[0], b[0]), (a[1], b[1])]
    if hit[0][1] and hit[1][0]:
        return [(a[0], b[1]), (a[1], b[0])]
    return None


def _tournament(event_id):
    parts = str(event_id).split(':')
    return parts[3] if len(parts) >= 5 else None


def match_pairs(low_cat, tour_cat, gap_s=None):
    """Every exact (low event, tour event) pair over two catalogs ({event_id: match}) by rules 1-5 of the module note.
    -> ({low_id: (tour_id, pairing, evidence)}, {low_id: refusal reason}) - refusals only for low events with a candidate."""
    from .expansion_history import TWO_STORE_GAP_S
    gap = TWO_STORE_GAP_S if gap_s is None else gap_s

    def singles(cat):
        out = {}
        for eid, m in cat.items():
            if not isinstance(m, dict) or '_doubles' in str(eid) or not m.get('start') or not _participants(m):
                continue
            try:
                out[eid] = (m, parse_utc(m['start']))
            except (TypeError, ValueError):
                continue
        return out
    lows, tours = singles(low_cat), singles(tour_cat)
    index = {}
    for tid, (m, _) in tours.items():
        for p in _participants(m):
            for n in _names(p):
                index.setdefault(n, set()).add(tid)
    cand = {}
    for lid, (m, t0) in lows.items():
        names = set()
        for p in _participants(m):
            names |= _names(p)
        seen = set()
        for n in names:
            seen |= index.get(n, set())
        for tid in seen:
            tm, t1 = tours[tid]
            if abs((t0 - t1).total_seconds()) > gap:
                continue
            pairing = _pairing(m, tm)
            if pairing:
                cand.setdefault(lid, []).append((tid, pairing, abs((t0 - t1).total_seconds())))
    per_tour = {}
    for lid, cs in cand.items():
        for tid, _, _ in cs:
            per_tour.setdefault(tid, set()).add(lid)
    unique = {lid: cs[0] for lid, cs in cand.items() if len(cs) == 1 and len(per_tour[cs[0][0]]) == 1}
    refused = {lid: 'more than one listing of the other store has this exact pair inside the start window'
               for lid in cand if lid not in unique}
    t_low, t_tour = {}, {}
    for lid, (tid, _, _) in unique.items():
        t_low.setdefault(_tournament(lid), set()).add(_tournament(tid))
        t_tour.setdefault(_tournament(tid), set()).add(_tournament(lid))
    pair_count = {}
    for lid, (tid, _, _) in unique.items():
        pair_count[(_tournament(lid), _tournament(tid))] = pair_count.get((_tournament(lid), _tournament(tid)), 0) + 1
    out = {}
    for lid, (tid, pairing, gap_seen) in unique.items():
        tl, tt = _tournament(lid), _tournament(tid)
        if tl is None or tt is None or len(t_low[tl]) != 1 or len(t_tour[tt]) != 1:
            refused[lid] = 'tournament pairing is not one-to-one across the two stores'
            continue
        lm, tm = lows[lid][0], tours[tid][0]
        out[lid] = (tid, pairing, {
            'low_start': lm['start'], 'tour_start': tm['start'], 'start_gap_s': int(gap_seen), 'max_gap_s': gap,
            'low_tournament': {'key': tl, 'name': lm.get('name')}, 'tour_tournament': {'key': tt, 'name': tm.get('name')},
            'pair': [{'low': {'id': a.get('id'), 'name': a.get('name')}, 'tour': {'id': b.get('id'), 'name': b.get('name')},
                      'matched_on': sorted(_names(a) & _names(b))} for a, b in pairing],
            'unique_pair': True, 'tournament_one_to_one': True, 'tournament_pairs': pair_count[(tl, tt)]})
    return out, refused


def _catalog(sport, comp, shared=None):
    """matches.json of one tennis competition, or None (missing / unreadable / over the limit: nothing written).
    shared: expansion_history.load_catalog's dict - identical player dicts across the catalogs become one object (the
    history job's own memory bound for these files)."""
    from .expansion_history import load_catalog
    # the directory of expansion.isolated_database(root, comp) - without its canonical.db inspection scan (a catalog read)
    path = boards.root(sport).parent.resolve() / COMPETITIONS[comp][0] / comp / 'matches.json'
    try:
        if path.stat().st_size > CATALOG_MAX_BYTES:
            return None
        cat = load_catalog(path.read_text(encoding='utf-8'), {} if shared is None else shared)
    except (OSError, ValueError):
        return None
    return cat if isinstance(cat, dict) else None


def identity_links(cats, offered):
    """cats: {comp: catalog or None}; offered: {event_id: {player ids with a forecast}}.
    -> (links [(alias (ev, pl), canonical (ev, pl), evidence)], refusals {low_id: reason}) for offered low events whose
    tour event is offered too."""
    links, refusals = [], {}
    for tour, low in FAMILIES:
        if cats.get(tour) is None or cats.get(low) is None:
            continue                                     # a failed read: nothing written, nothing revoked
        pairs, refused = match_pairs(cats[low], cats[tour])
        for lid, why in refused.items():
            if lid in offered:
                refusals[lid] = why
        for lid, (tid, pairing, ev) in pairs.items():
            if lid not in offered or tid not in offered:
                continue
            for a, b in pairing:
                if a['id'] in offered[lid]:              # a low-store player with forecasts: the key that would split
                    links.append(((lid, a['id']), (tid, b['id']), ev))
    return links, refusals


# ------------------------------------------------------------------------------------------------ worker step
PAGE_SIZE = 256
PAGE_LIMIT = 16 * 1048576
_FIELDS = """json_extract(payload,'$.platform'), json_extract(payload,'$.offer_id'),
             json_extract(payload,'$.identity.event_id'), json_extract(payload,'$.identity.player_id'),
             json_extract(payload,'$.made_at'), json_extract(payload,'$.stat'), json_extract(payload,'$.scope')"""


def _correction_rows(c, sport, deadline):
    """Resume on a complete page, never infer identity from a partial scan.

    The seven fields are in SLIM_REQUIRED, immutable even after archive/repack.
    Forecast rowids are stable (also required by settlement exports). Store only
    compressed pages of these keys in the same DB so backups travel together.
    No reviews, outcomes or catalog evidence are cached. Recompute the exact
    ordered relinks and re-check the full catalogs on every successful pass.
    """
    from . import expansion_archive as xa, expansion_forecasts as fc
    target = c.execute('SELECT coalesce(max(rowid),0) FROM forecasts').fetchone()[0]
    def raw():
        return c.execute(f'SELECT {_FIELDS} FROM forecasts WHERE rowid<=? ORDER BY rowid', (target,)).fetchall(), 0, target
    if target < PAGE_SIZE or os.environ.get('SPORTS_RECORD_PAGES_1221', '1') == '0':
        return raw()

    path = boards.root(sport) / 'forecasts.db'
    # The original read-only scan remains available when a derived index would
    # compete with captures for disk. Neither guard changes the capture caps.
    reserve = 2 * PAGE_LIMIT
    if (shutil.disk_usage(path.parent).free < xa.DISK_FLOOR_MB * 1048576 + reserve
            or xa.live_bytes(path) + reserve >= fc.HARD_BYTES):
        return raw()
    c.execute('CREATE TABLE IF NOT EXISTS record_inputs_v1(lo INTEGER PRIMARY KEY, hi INTEGER, data BLOB)')
    cursor, used = c.execute('SELECT coalesce(max(hi),0), coalesce(sum(length(data)),0) FROM record_inputs_v1').fetchone()
    if cursor > target or used >= PAGE_LIMIT:
        return raw()
    tail = []
    while cursor < target:
        if time.monotonic() >= deadline:
            return None, cursor, target
        page = c.execute(f'SELECT rowid, {_FIELDS} FROM forecasts WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?',
                         (cursor, target, PAGE_SIZE)).fetchall()
        if not page:
            return raw()
        tail = [r[1:] for r in page]
        if len(tail) < PAGE_SIZE:
            break
        blob = zlib.compress(json.dumps(tail, separators=(',', ':')).encode(), 1)
        used += len(blob)
        if used > PAGE_LIMIT:
            return raw()
        stop = page[-1][0]
        c.execute('INSERT OR IGNORE INTO record_inputs_v1 VALUES (?,?,?)', (cursor, stop, blob))
        c.commit()
        cursor, tail = stop, []

    if time.monotonic() >= deadline:
        return None, cursor, target
    rows, expected = [], 0
    for lo, hi, data in c.execute('SELECT lo, hi, data FROM record_inputs_v1 WHERE hi<=? ORDER BY lo', (cursor,)):
        if lo != expected or hi <= lo:
            return raw()
        try:
            rows.extend(json.loads(zlib.decompress(data)))
        except (ValueError, zlib.error):
            return raw()
        expected = hi
    if expected != cursor:
        return raw()
    rows.extend(tail)
    return rows, cursor, target


def append_corrections(sport, now=None, budget_s=3, force=False):
    """Append the corrections the evidence supports now. Tennis only; at most one run per RUN_EVERY_S."""
    if sport != 'tennis':
        return {'state': 'not_tennis'}
    from .expansion_forecasts import connect
    now = now or now_utc()
    deadline = time.monotonic() + budget_s
    with closing(connect(sport)) as c:
        ensure(c)
        last = c.execute(f'SELECT at FROM {TABLE}_runs WHERE k=?', ('run',)).fetchone()
        if not force and last and last[0]:
            try:
                if (parse_utc(now) - parse_utc(last[0])).total_seconds() < RUN_EVERY_S:
                    return {'state': 'not_due', 'last_run': last[0]}
            except (TypeError, ValueError):
                pass
        added = {'offer_relink': 0, 'identity_link': 0, 'identity_unlink': 0}
        rows, through, target = _correction_rows(c, sport, deadline)
        if rows is None:
            return {'state': 'budget', 'through_rowid': through, 'target_rowid': target, 'added': added}
        # one row per CHANGE of an offer's identities (review of 00794510: last_made in the key appended a row each run
        # while the offer reprinted). A new row only when the kept / superseded identities differ from the offer's newest
        # correction; the per-offer sequence keeps an offer moved back (A -> B -> A) a new record, never an ignored one.
        current = {}
        for (p,) in c.execute(f"SELECT payload FROM {TABLE} WHERE kind='offer_relink' ORDER BY rowid"):
            d = json.loads(p)
            k = (d['platform'], str(d['offer_id']))
            current[k] = (_relink_sig(d), current.get(k, (None, 0))[1] + 1)
        for key, payload in sorted(relinks(rows).items()):
            sig = _relink_sig(payload)
            prev, seq = current.get(key, (None, 0))
            if sig == prev:
                continue
            added['offer_relink'] += _append(c, 'offer_relink', [list(key), list(sig[0]), [list(x) for x in sig[1]], seq],
                                             payload, now)
        offered = {}
        for _, _, ev, pl, _, _, _ in rows:
            if ev:
                offered.setdefault(ev, set()).add(pl)
        result = {'state': 'ok', 'forecasts': len(rows)}
        cats = None
        if through or time.monotonic() < deadline:
            # With compressed inputs this check is made immediately before
            # decoding the complete index, not after: a slow final merge must
            # not leave an already indexed store in an endless retry loop.
            # The budget is checked before the load only. Once loaded, the pairing is finished: a cut after the load
            # would never stamp a run whose load alone outlasts the budget, reloading every cycle and never linking.
            # The load is bounded by CATALOG_MAX_BYTES (4 files; at the limit 0.6 s + 1.1 s pairing on the desktop,
            # ~59 MB traced peak - cs2_scout_ops/logs/repairs_1203b/tennis/catalog_load_5mb*.json) and reported.
            shared = {}
            t0 = time.monotonic()
            cats = {comp: _catalog(sport, comp, shared) for fam in FAMILIES for comp in fam}
            result['catalog_load_s'] = round(time.monotonic() - t0, 3)
        if cats is not None:
            result['catalogs'] = {k: (len(v) if v is not None else None) for k, v in cats.items()}
            links, refusals = identity_links(cats, offered)
            unlinked = {}
            for (p,) in c.execute(f"SELECT payload FROM {TABLE} WHERE kind='identity_unlink'"):
                a = json.loads(p)['alias']
                unlinked[(a['event_id'], a['player_id'])] = unlinked.get((a['event_id'], a['player_id']), 0) + 1
            for alias, canon, ev in links:
                payload = {'alias': {'event_id': alias[0], 'player_id': alias[1]},
                           'canonical': {'event_id': canon[0], 'player_id': canon[1]}, 'evidence': ev,
                           'reason': ('One real match listed by the tour store and the lower-level store (exact same player '
                                      'pair, starts within the window, one answer each way, one-to-one tournament pairing): '
                                      'the same (event, player), keyed by the tour store identity.')}
                # a link withdrawn before and proven again is a new appended record (the key counts the withdrawals)
                added['identity_link'] += _append(c, 'identity_link', [list(alias), list(canon), unlinked.get(alias, 0)],
                                                  payload, now)
            live = _current_links(c)
            for (lid, lpl), (canon, rowid) in live.items():
                why = refusals.get(lid)
                if why:                                   # positive contradiction only (both events still listed)
                    added['identity_unlink'] += _append(
                        c, 'identity_unlink', [[lid, lpl], list(canon), rowid],
                        {'alias': {'event_id': lid, 'player_id': lpl},
                         'canonical': {'event_id': canon[0], 'player_id': canon[1]},
                         'reason': f'Link withdrawn: {why}.'}, now)
            result['refused_low_events'] = len(refusals)
            c.execute(f'INSERT OR REPLACE INTO {TABLE}_runs VALUES (?,?)', ('run', now))
        else:
            result['state'] = 'budget'                   # not stamped: the identity links run again next cycle
        c.commit()
    result['added'] = added
    return result


def _current_links(c):
    """{(alias ev, alias pl): ((canonical ev, canonical pl), rowid)} after applying every link / unlink in rowid order."""
    out = {}
    for rowid, kind, payload in c.execute(f"SELECT rowid, kind, payload FROM {TABLE} WHERE kind IN "
                                          "('identity_link','identity_unlink') ORDER BY rowid"):
        p = json.loads(payload)
        a = (p['alias']['event_id'], p['alias']['player_id'])
        if kind == 'identity_link':
            out[a] = ((p['canonical']['event_id'], p['canonical']['player_id']), rowid)
        else:
            out.pop(a, None)
    return out


def load(c):
    """For expansion_settle.record (its own read-only connection): (links {(ev, pl): (ev, pl)},
    relinked {(platform, offer_id): ({superseded (ev, pl)}, kept (ev, pl))}, counts). Empty when the table does not exist."""
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone() is None:
        return {}, {}, {'identity_links': 0, 'offer_relinks': 0}
    links, relinked = {}, {}
    for kind, payload in c.execute(f'SELECT kind, payload FROM {TABLE} ORDER BY rowid'):
        p = json.loads(payload)
        if kind == 'identity_link':
            links[(p['alias']['event_id'], p['alias']['player_id'])] = (p['canonical']['event_id'], p['canonical']['player_id'])
        elif kind == 'identity_unlink':
            links.pop((p['alias']['event_id'], p['alias']['player_id']), None)
        elif kind == 'offer_relink':      # the newest correction of an offer wins (an offer moved back names a new kept identity)
            relinked[(p['platform'], str(p['offer_id']))] = ({(s['event_id'], s['player_id']) for s in p['superseded']},
                                                             (p['kept']['event_id'], p['kept']['player_id']))
    return links, relinked, {'identity_links': len(links), 'offer_relinks': len(relinked)}

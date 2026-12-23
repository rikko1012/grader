"""Optional lossless storage of repeated population evidence in a NEW forecast segment.

Ordinary SQLite readers see the original seg_rows columns via a view, including exact
payload text. Only identical slices share storage. No JSON re-encoding, hash-based
identity, custom codec, live schema change, or second file. Old readers work unchanged.
"""
import hashlib
import sqlite3
from collections import Counter


def _span(payload):
    # A split is only a storage hint. The first prior alone can contain 25 references.
    if not isinstance(payload, str):
        return None
    start = payload.find(',"population_fingerprint":')
    if start >= 0:
        end = payload.find(',"rate":', start, start + 8192)
        if end - start >= 1024:
            return start, end
    return None


def _dictionary(rows):
    # Only the first 48 rows. At most 48 x 8192 characters, even for a huge segment.
    samples = Counter()
    total = 0
    for row in rows:
        payload = row[-1]
        total += len(payload)
        span = _span(payload)
        if span:
            samples[payload[slice(*span)]] += 1
    saved = sum(len(k) * (n - 1) for k, n in samples.items())
    return {k: i for i, (k, n) in enumerate(samples.items()) if n > 1} if saved > total // 7 else {}


def _write(seg, rows, columns, spec, dictionary, row_hash):
    seg.execute("CREATE TABLE evidence(k INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    seg.executemany("INSERT INTO evidence VALUES (?,?)", ((v, k) for k, v in dictionary.items()))
    seg.execute(f"CREATE TABLE packed(_rowid INTEGER PRIMARY KEY,{','.join(columns)},tail,ref)")
    seg.execute(f"""CREATE VIEW seg_rows AS SELECT _rowid,{','.join(columns[:-1])},
        CASE WHEN ref IS NULL THEN payload ELSE
        payload || (SELECT body FROM evidence WHERE k=packed.ref) || tail END AS payload FROM packed""")
    sql = f"INSERT INTO packed VALUES({','.join('?' * (len(columns) + 3))})"
    ti = columns.index(spec["time"]) + 1
    hashes, lo, hi, payload_chars = [], None, None, 0
    for row in rows:
        payload = row[-1]
        payload_chars += len(payload)
        span = _span(payload)
        ref = dictionary.get(payload[slice(*span)]) if span else None
        if ref is None:
            seg.execute(sql, (*row, None, None))
        else:
            seg.execute(sql, (*row[:-1], payload[:span[0]], payload[span[1]:], ref))
        hashes.append(row_hash(row))
        lo = row[ti] if lo is None or row[ti] < lo else lo
        hi = row[ti] if hi is None or row[ti] > hi else hi
    for i, cols in enumerate(spec["indexes"]):
        seg.execute(f"CREATE INDEX rows_i{i} ON packed({', '.join(cols)})")
    return (hashes, lo, hi), payload_chars


# storage-room-1222: a receipt repeats far more than its population evidence. Every line and platform of one player's stat
# carries the same past games, the same probability list and the same prior, so a segment wrote each of them once per quote.
# The cut points below are where those parts start and end in the stored text (keys are saved in sorted order). They are only a
# storage hint, like _span: a part found at the wrong place still joins back to the same text, and a text without them stays
# whole. SHARED parts are stored once per segment; the rest stays in the row. Same view, same plain SQLite, no codec.
CUTS = (',"inputs":[', ',"inputs_hash":', ',"pmf":[', ',"prior":[', ',"population_fingerprint":', ',"projection":')
SHARED = (1, 3, 4, 5)                     # past games | probability list + player | prior | population evidence + prior rates


def _parts(payload):
    """The text cut at CUTS, or None when a cut point is missing or out of order. ''.join(parts) == payload always."""
    if not isinstance(payload, str):
        return None
    at, last = [], 0
    for mark in CUTS:
        i = payload.find(mark, last)
        if i < 0:
            return None
        at.append(i)
        last = i + 1
    return [payload[a:b] for a, b in zip([0, *at], [*at, len(payload)])]


def _write_shared(seg, rows, columns, spec, row_hash):
    n = len(CUTS) + 1
    own = [i for i in range(1, n) if i not in SHARED]                       # part 0 stays in the payload column
    seg.execute("CREATE TABLE evidence(k INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    seg.execute(f"CREATE TABLE packed(_rowid INTEGER PRIMARY KEY,{','.join(columns)},"
                f"{','.join(f'p{i}' for i in range(1, n))})")
    joined = " || ".join(f"(SELECT body FROM evidence WHERE k=packed.p{i})" if i in SHARED else f"p{i}" for i in range(1, n))
    seg.execute(f"""CREATE VIEW seg_rows AS SELECT _rowid,{','.join(columns[:-1])},
        CASE WHEN p1 IS NULL THEN payload ELSE payload || {joined} END AS payload FROM packed""")
    sql = f"INSERT INTO packed VALUES({','.join('?' * (len(columns) + n))})"
    ti = columns.index(spec["time"]) + 1
    keys, hashes, lo, hi, payload_chars = {}, [], None, None, 0
    for row in rows:
        payload_chars += len(row[-1])
        parts = _parts(row[-1])
        if parts is None:
            seg.execute(sql, (*row, *[None] * (n - 1)))
        else:
            held = [None] * n
            for i in own:
                held[i] = parts[i]
            for i in SHARED:
                # 16 bytes a part in memory, never its text. Every row is read back and compared before a segment is accepted.
                digest = hashlib.sha256(parts[i].encode("utf-8")).digest()[:16]
                k = keys.get(digest)
                if k is None:
                    k = keys[digest] = len(keys)
                    seg.execute("INSERT INTO evidence VALUES (?,?)", (k, parts[i]))
                held[i] = k
            seg.execute(sql, (*row[:-1], parts[0], *held[1:]))
        hashes.append(row_hash(row))
        lo = row[ti] if lo is None or row[ti] < lo else lo
        hi = row[ti] if hi is None or row[ti] > hi else hi
    for i, cols in enumerate(spec["indexes"]):
        seg.execute(f"CREATE INDEX rows_i{i} ON packed({', '.join(cols)})")
    return (hashes, lo, hi), payload_chars


def attempt_shared(seg, read, columns, ids, spec, row_hash):
    """Take the shared layout only when every row reads back identical and the whole file is under 80% of the payload text alone;
    otherwise nothing is left behind and the caller goes on with the older layouts."""
    try:
        page = seg.execute("PRAGMA page_size").fetchone()[0]
        seg.execute("BEGIN")
        packed, chars = _write_shared(seg, read(ids), columns, spec, row_hash)
        size = seg.execute("PRAGMA page_count").fetchone()[0] * page
        if (size * 100 <= chars * 80 and len(packed[0]) == len(ids)
                and all(a == row_hash(r) for a, r in zip(packed[0], seg.execute("SELECT * FROM seg_rows ORDER BY _rowid"),
                                                         strict=True))):
            return packed
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        pass
    seg.rollback()
    return None


def attempt(seg, read, columns, ids, spec, est, row_hash):
    """Use the smaller layout only if its complete size, indexes included, is at least
    4% below the original payload text alone. _candidates counts SQLite length(payload)
    plus 512 per row, so subtracting 512 leaves a conservative UTF-8 byte lower bound.
    A failed trial rolls back the entire schema before the ordinary writer takes over.
    """
    original = None
    try:
        page = seg.execute("PRAGMA page_size").fetchone()[0]
        limit = (est - 512 * len(ids)) * 96 // (100 * page)
        if limit < 16:
            return None
        dictionary = _dictionary(read(ids[:48]))
        if not dictionary:
            return None
        original = seg.execute("PRAGMA max_page_count").fetchone()[0]
        if seg.execute(f"PRAGMA max_page_count={limit}").fetchone()[0] != limit:
            return None
        seg.execute("BEGIN")
        packed, chars = _write(seg, read(ids), columns, spec, dictionary, row_hash)
        size = seg.execute("PRAGMA page_count").fetchone()[0] * page
        # Check reconstruction before accepting. Normal post-fsync verification,
        # manifest checks and rechecking the live data are still mandatory.
        if (size * 100 <= chars * 96 and len(packed[0]) == len(ids)
                and packed[0] == [row_hash(r) for r in seg.execute("SELECT * FROM seg_rows ORDER BY _rowid")]):
            return packed
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        pass
    finally:
        if original is not None:
            seg.execute(f"PRAGMA max_page_count={original}")
    seg.rollback()
    return None

"""Batch metadata lookup must preserve the scalar archived-offer link exactly."""
import sqlite3

import pytest

from sports import archive


def world(n=600, v2=True):
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    for ddl in archive.SCHEMA + (archive.SCHEMA2 if v2 else []):
        con.execute(ddl)
    dims = {}
    def dim(value):
        if value not in dims:
            dims[value] = len(dims) + 1
            con.execute('INSERT INTO archive_dims VALUES (?,?)', (dims[value], value))
        return dims[value]
    ids = []
    for i in range(n):
        kind = 'offer' if i % 7 else 'forecast'
        source = ('prizepicks', 'oddsapi:fanduel', 'one:two:three')[i % 3]
        if i == 4:
            source = 'x:' * 120 + 'last'
        key = f'player:offer:{i}'
        rid = i + 1
        rev, hashnum = i % 19 + 1, i + 123456
        hashtext = f'{hashnum:010x}'
        explicit = f'legacy-{i}' if i % 17 == 0 else None
        record_id = explicit or f'{kind}:{source}:{key}:r{rev}:{hashtext}'
        ids.append(record_id)
        k, s = dim(kind), dim(source)
        if v2 and i % 2:
            con.execute('INSERT INTO arch_segs(id,kind,source,source_key,file,min_rev,max_rev) VALUES(?,?,?,?,1,?,?)',
                        (rid, k, s, key, rev, rev))
            con.execute('INSERT INTO arch_revs(rid,seg,revision,h,known,ln) VALUES(?,?,?,?,0,0)',
                        (rid, rid, rev, hashnum))
            if explicit:
                con.execute('INSERT INTO arch_text VALUES(?,?,NULL)', (rid, explicit))
        else:
            con.execute('INSERT INTO archive_rows(rid,kind,source,source_key,revision,h10,rid_text,known_at,'
                        'seen_count,file,ln) VALUES(?,?,?,?,?,?,?,\'2026-01-01\',1,1,0)',
                        (rid, k, s, key, rev, hashtext, explicit))
    view = ('SELECT a.rid,dk.v AS kind,ds.v AS source,a.source_key FROM archive_rows a '
            'JOIN archive_dims dk ON dk.id=a.kind JOIN archive_dims ds ON ds.id=a.source')
    if v2:
        view += (' UNION ALL SELECT r.rid,dk.v,ds.v,g.source_key FROM arch_revs r '
                 'JOIN arch_segs g ON g.id=r.seg JOIN archive_dims dk ON dk.id=g.kind '
                 'JOIN archive_dims ds ON ds.id=g.source')
    con.execute('CREATE TEMP VIEW records_meta_all AS ' + view)
    return con, ids


@pytest.mark.parametrize('v2', [False, True])
def test_batched_exact_parity_and_fewer_queries(v2):
    con, ids = world(v2=v2)
    try:
        ids += [ids[0], None, '', 'missing', 'offer:prizepicks:missing:r1:badhex']
        statements = []
        con.set_trace_callback(statements.append)
        expected = {}
        for rid in ids:
            row = archive.identity_by_record_id(con, rid)
            if row:
                expected[rid] = dict(row)
        scalar_queries = len(statements)
        before = con.total_changes
        statements.clear()
        actual = archive.identities_by_record_id(con, ids)
        assert actual == expected
        assert len(statements) < scalar_queries / 20
        assert con.total_changes == before
    finally:
        con.close()


def test_missing_archive_and_empty_input():
    con = sqlite3.connect(':memory:')
    assert archive.identities_by_record_id(con, ['missing']) == {}
    con.close()
    con, _ = world(0)
    assert archive.identities_by_record_id(con, []) == {}
    con.close()


def test_wrong_hash_or_revision_never_infers_identity():
    con, ids = world(10)
    try:
        for rid in ids[1:4]:
            head, rev, h = rid.rsplit(':', 2)
            assert archive.identities_by_record_id(con, [head + ':' + rev + ':0000000000']) == {}
            assert archive.identities_by_record_id(con, [head + ':r999:' + h]) == {}
    finally:
        con.close()


def test_ambiguous_colons_keep_v1_before_v2_precedence():
    con, ids = world(10)
    try:
        # Normal v1 matching a later split must beat v2 matching an earlier one.
        con.executemany('INSERT INTO archive_dims VALUES(?,?)', [(500, 'a'), (501, 'a:b')])
        kind = con.execute("SELECT id FROM archive_dims WHERE v='offer'").fetchone()[0]
        con.execute("INSERT INTO archive_rows(rid,kind,source,source_key,revision,h10,known_at,seen_count,file,ln) "
                    "VALUES(500,?,501,'c',1,'0000000001','2026-01-01',1,1,0)", (kind,))
        con.execute("INSERT INTO arch_segs(id,kind,source,source_key,file,min_rev,max_rev) "
                    "VALUES(501,?,500,'b:c',1,1,1)", (kind,))
        con.execute('INSERT INTO arch_revs(rid,seg,revision,h,known,ln) VALUES(501,501,1,1,0,0)')
        rid = 'offer:a:b:c:r1:0000000001'
        assert archive.identities_by_record_id(con, [rid])[rid] == dict(archive.identity_by_record_id(con, rid))
        assert archive.identities_by_record_id(con, [rid])[rid]['source'] == 'a:b'
    finally:
        con.close()

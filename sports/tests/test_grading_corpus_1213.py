"""PG-05C: never silently score a partial or corrupt denominator."""

from collections import Counter
import gzip
import hashlib
import json
import lzma
import sqlite3
from zipfile import ZipFile
import pytest
from scripts import grading_corpus as corpus
from sports.contracts import from_dict


def _page(p, i, **overrides):
    data = dict(
        sport="soccer",
        version="expansion-pairs-1",
        through="2-7",
        rows=[dict(pos=i + 1, sport="soccer")],
        next=1 if not i else None,
    )
    (p / f"{i:05d}.json.gz").write_bytes(gzip.compress(json.dumps({**data, **overrides}).encode()))


def test_both_pages_and_empty_board(tmp_path):
    _page(tmp_path, 0, through="0-0", rows=[], next=None)
    assert list(corpus.paired_pages(tmp_path, "soccer"))[0]["rows"] == []
    _page(tmp_path, 0)
    _page(tmp_path, 1)
    assert [row["pos"] for d in corpus.paired_pages(tmp_path, "soccer") for row in d["rows"]] == [1, 2]


@pytest.mark.parametrize(
    "i,change",
    [
        (1, {}),
        (2, {}),
        (1, dict(sport="tennis")),
        (1, dict(through="2-9")),
        (1, dict(next=2)),
        (1, dict(rows=[dict(sport="soccer", pos=1)])),
        (1, dict(rows=[])),
        (1, dict(rows=[dict(sport="tennis", pos=2)])),
        (0, dict(next=None)),
        (0, dict(next=True)),
        (0, dict(rows=[dict(sport="soccer", pos=True)])),
        (1, dict(version="expansion-pairs-2")),
        (1, dict(padding="x" * 1800001)),
    ],
)
def test_pagination_loss(tmp_path, i, change):
    _page(tmp_path, 0)
    if i != 1 or change:
        if i == 0:
            _page(tmp_path, 1)
        _page(tmp_path, i, **change)
    with pytest.raises(ValueError):
        list(corpus.paired_pages(tmp_path, "soccer"))


def _row(rid, kind="starter", late=0):
    t = "2026-12-02T18:00:00Z"
    payload = dict(
        kind="context",
        league="soccer",
        event_id="soccer:espn:eng.1:471:471",
        subject_id="soccer:player:espn:555",
        status="source_listed",
        present="yes",
        source="espn",
        known_at=t,
        observed_at=t,
        context_kind=kind,
    )
    e = from_dict(payload)
    src, key = e.identity()
    return dict(
        rid=rid,
        kind="context",
        event_id=payload["event_id"],
        source=src,
        source_key=key,
        known_at=t,
        content_hash=e.content_hash(),
        revision=1,
        late=late,
        payload=json.dumps(payload),
    )


def _fixture(tmp_path, change=""):
    main = tmp_path / "copy.db"
    path = tmp_path / "history.zip"
    row = _row(31, late=int(change == "late"))
    if change == "altered":
        row["payload"] = row["payload"].replace("yes", "no")
    if change == "foreign":
        row["event_id"] = "soccer:espn:esp.1:471:471"
    if change == "origin":
        row["source_key"] += "x"
    raw = (json.dumps(row) + "\n").encode()
    blob = lzma.compress(raw, preset=2)
    sha = hashlib.sha256(raw).hexdigest()
    leaf = "f.jsonl.xz"
    with ZipFile(path, "w") as z:
        z.writestr(f"expansion/soccer/eng.1/archive/records/{leaf}", blob)
    db = sqlite3.connect(main)
    try:
        db.executescript("""
        CREATE TABLE records(rid INTEGER,kind,event_id,source,source_key,known_at,content_hash,revision,late,payload);
        CREATE TABLE archive_rows(rid);
        CREATE TABLE archive_files(id,kind,league,rows,file,bytes,sha256);
        CREATE TABLE arch_segs(id,file);
        CREATE TABLE arch_revs(seg,ln,rid,revision,late);
        INSERT INTO arch_segs VALUES(8,1);
        """)
        db.execute(
            "INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?)",
            tuple(_row(31 if change == "overlap" else 32, "role").values()),
        )
        if change != "orphan":
            db.execute(
                "INSERT INTO archive_files VALUES(1,'result','eng.1',1,?,?,?)",
                (
                    leaf if change != "missing" else "g.jsonl.xz",
                    len(blob),
                    sha if change != "digest" else "x",
                ),
            )
        db.execute(
            "INSERT INTO arch_revs VALUES(8,0,31,?,?)", (1 if change != "revision" else 2, row["late"])
        )
        if change == "legacy":
            db.execute("INSERT INTO archive_rows VALUES(1)")
        db.commit()
    finally:
        db.close()
    return main, path, "soccer", "eng.1"


@pytest.mark.parametrize("change", ["", "late"])
def test_original_provenance_and_late_filter(tmp_path, change):
    audit = Counter()
    args = _fixture(tmp_path, change)
    before = args[0].read_bytes()
    rows = list(corpus.records(*args, audit))
    assert [r[2] for r in rows] == ([32] if change else [31, 32])
    assert before == args[0].read_bytes()
    assert audit["online"] == audit["cold"] == audit["complete"] == 1
    assert audit["late"] == int(bool(change))
    with pytest.raises(ValueError):
        list(corpus.records(*args, audit))


@pytest.mark.parametrize(
    "change", "altered foreign origin orphan revision missing legacy digest overlap".split()
)
def test_corruption_never_reported_complete(tmp_path, change):
    audit = Counter()
    with pytest.raises(ValueError):
        list(corpus.records(*_fixture(tmp_path, change), audit))
    assert not audit["complete"]

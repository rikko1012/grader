"""Storage telemetry only. One metadata pass, no database or payload reads."""
import os
import stat

# Fixed aliases only. Root books.db and the pacing ledger in books/ share
# an area. The trends below distinguish them without double counting space.
_DATABASES = {
    "canonical.db": "canonical",
    "books.db": "books_quotes",
    "books/ledger.db": "books_ledger",
    "model/forecasts.db": "model_inputs",
    "model/shadow.db": "model_shadow",
    "model/learning.db": "model_learning",
    "new_sports/forecast-receipts.db": "new_forecasts",
    "new_sports/settlement-receipts.db": "new_settlements",
    "new_sports/shadow-ledger.db": "new_ledger",
}
_FILES = {**_DATABASES, **{p + "-wal": n + "_wal" for p, n in _DATABASES.items()}}
_AREAS = frozenset((
    "canonical", "books", "model", "new_sports", "archive", "expansion", "games",
    "line_usual", "snapshots", "hardrock_spool", "results_public_cache", "ledger_cache",
    "cache", "sports", "assistant", "book_heads", "picks", "lab", "pregame_news",
))


def _link(info):
    # Includes directory junctions on Windows.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0)
                                             & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def sample(root):
    """Decimal MB, like the worker. Missing children can be concurrent
    checkpoint/rename races. Never publish partial totals for other errors.
    """
    info = os.lstat(root)
    if _link(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError("invalid data root")
    pending = [(root, "")]
    areas, writers = {}, {}
    largest, name, canonical = 0, None, 0
    while pending:
        directory, prefix = pending.pop()
        try:
            scan = os.scandir(directory)
        except FileNotFoundError:
            if not prefix:
                raise
            continue
        with scan:
            for entry in scan:
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if _link(info):
                    continue
                rel = prefix + entry.name
                if stat.S_ISDIR(info.st_mode):
                    pending.append((entry.path, rel + "/"))
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                size = info.st_size
                area = prefix.partition("/")[0] if prefix else entry.name.partition(".")[0]
                if area not in _AREAS:
                    area = "other"
                areas[area] = areas.get(area, 0) + size
                if not prefix and rel.startswith("canonical.db"):
                    canonical += size
                if size > largest:
                    largest, name = size, rel if rel in _FILES else "other"
                writer = _FILES.get(rel)
                if rel.startswith("new_sports/archive/shadow-receipts/"):
                    writer = "new_archive"
                if writer:
                    writers[writer] = writers.get(writer, 0) + size
    # Distinguish a closed WAL from an absent database.
    for alias in _DATABASES.values():
        if alias in writers:
            writers.setdefault(alias + "_wal", 0)
    return {
        "store_mb": round(canonical / 1e6, 1),
        "data_mb": {k: round(v / 1e6, 1) for k, v in sorted(areas.items(), key=lambda item: -item[1])},
        "largest_file": {"file": name, "mb": round(largest / 1e6, 1)},
        "writer_mb": {k: round(v / 1e6, 3) for k, v in writers.items()},
    }

"""Read-only SQLite opens through a properly escaped file URI (finding E, 2026-11-30).

`sqlite3.connect("file:<path>?mode=ro", uri=True)` with the raw path pasted in is not a file URI: a '#' in the path starts the URI fragment (SQLite then
opens the path cut at '#' WITHOUT ?mode=ro, read-write-create, and an empty database file appears there) and a literal '%XX'
is percent-decoded. pathlib's as_uri() escapes ' ', '#', '%' and '?', so the path SQLite opens is exactly the one given and the
connection stays read-only (a write raises sqlite3.OperationalError 'attempt to write a readonly database')."""
import sqlite3
from pathlib import Path


def ro_uri(path):
    """The escaped read-only file URI of `path` (made absolute first: as_uri() needs an absolute path)."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def ro_connect(path, **kwargs):
    """sqlite3.connect(path) read-only. A path that cannot become a URI (None, empty) raises sqlite3.Error like a missing file,
    so callers that catch sqlite3.Error keep catching every open failure."""
    try:
        if path is None or str(path) == "":
            raise ValueError("no database path")
        uri = ro_uri(path)
    except (TypeError, ValueError, OSError) as e:
        raise sqlite3.OperationalError(f"unable to open database file ({type(e).__name__})") from e
    return sqlite3.connect(uri, uri=True, **kwargs)

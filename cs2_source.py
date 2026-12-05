"""cs2_source.py - which data client the CS2 grader, settlement, search and preload read.

CS2_SOURCE=hltv (default since 2026-12-05, owner: "get rid of all bo3.gg"): hltv_source.HLTVSource - the owner's own HLTV
database only; no request to api.bo3.gg is ever made (no BO3.gg client or HTTP session is constructed; the bo3 module is
still imported elsewhere for its disk-cache helpers DATA_DIR / prune / storage_report).
CS2_SOURCE=bo3: the old BO3.gg client (bo3.BO3) - rollback only.
"""
import os

DEFAULT = "hltv"


def name():
    v = (os.environ.get("CS2_SOURCE") or DEFAULT).strip().lower()
    return "bo3" if v == "bo3" else "hltv"


def is_hltv():
    return name() == "hltv"


def label():
    """The data source as members read it ('HLTV' / 'BO3.gg')."""
    return "HLTV" if is_hltv() else "BO3.gg"


def client(ttl_hours=12, background=False):
    """A CS2 data client for one look-up (close() it when done)."""
    if is_hltv():
        import hltv_source
        return hltv_source.HLTVSource(ttl_hours=ttl_hours, background=background)
    import bo3
    return bo3.BO3(ttl_hours=ttl_hours, background=background)

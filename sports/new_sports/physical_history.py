"""As-of SQL used by the CFB, MLB and WNBA pregame population models."""


def imported_by(con, cutoff):
    """Filter inside the revision window, before ROW_NUMBER picks a correction.

    Legacy stores have no imports. For stores with imported history, an early
    observation clock alone does not make a result available at forecast time.
    Match store.history's eligibility for the same cutoff.
    """
    if not cutoff or not con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'"
    ).fetchone():
        return "", ()
    return (" AND NOT EXISTS (SELECT 1 FROM import_availability i "
            "WHERE i.revision=observations.revision AND i.imported_at>?)", (cutoff,))

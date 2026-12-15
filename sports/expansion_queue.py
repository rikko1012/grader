"""Read the soccer/tennis work queues using only the narrow, existing SQLite indexes."""

import os


def capture_first():
    return os.environ.get("SPORTS_EARLY_CAPTURE_1213", "1") != "0"


def enabled():
    return os.environ.get("SPORTS_QUEUE_READ_1213", "1") != "0"


def covered(c):
    # Old / imported stores may not have the implicit forecasts(id)
    # primary-key index. These stores keep their existing join.
    if not enabled():
        return False
    if [r[2] for r in c.execute("PRAGMA index_info('sqlite_autoindex_forecasts_1')")] != ["id"]:
        return False
    from . import soccer_pass_recovery

    soccer_pass_recovery.register(c)
    return True


# Get the same set of reviewed events including *later* start revisions,
# just like the original unrestricted join. No latest-only or date filter.
# Separately, take the earliest past start before reading the rotation clock.
REVIEWED = """SELECT DISTINCT f.competition||'|'||f.event_id
FROM forecasts AS f INDEXED BY forecast_events
WHERE f.rowid IN (
    SELECT k.rowid FROM forecasts AS k INDEXED BY sqlite_autoindex_forecasts_1
    WHERE k.id IN (SELECT forecast_id FROM reviews INDEXED BY reviews_forecast)
)"""

STARTED = """WITH grouped AS (
    SELECT competition,event_id,MIN(start) AS start FROM forecasts INDEXED BY forecast_events
    WHERE start < ? GROUP BY competition,event_id
)
SELECT f.competition,f.event_id,f.start,
    CASE WHEN f.competition='aus.1' AND soccer_pass_due(f.event_id,k.at,?1)
         THEN NULL ELSE k.at END AS at FROM grouped AS f
LEFT JOIN checked k ON k.event_key=f.competition||'|'||f.event_id
ORDER BY f.competition,f.event_id"""

# The learning database has the two field pairs on different indexes.
# The rowid links them inside a single statement / read snapshot, never
# across writes. Preserve the table-scan tie break for equal event IDs.
REVIEWS = """WITH grouped AS (
    SELECT p.competition,p.event_id, MIN(p.rowid) AS first_record
    FROM predictions AS p INDEXED BY prediction_event
    WHERE p.rowid IN (SELECT rowid FROM predictions INDEXED BY prediction_cohort WHERE start_at<?)
    GROUP BY p.competition,p.event_id
)
SELECT p.competition,p.event_id,coalesce(g.checked_at,'') AS last_check
FROM grouped AS p LEFT JOIN progress g ON g.event_key=p.competition||'|'||p.event_id
ORDER BY last_check,p.event_id,first_record LIMIT 100"""

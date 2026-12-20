"""soccer-subvoid-1220: a soccer substitute who came on (confirmed 11-starter lineup) settles as void on the platforms
whose published rule requires a START. Used by the production settler (expansion_review_worker._stat_review).
Kept out of sports/expansion_forecasts.py, which is frozen with the sealed tennis trial (tests/test_offer_sides_1201.py,
tests/test_tennis_schedule_freeze_1213.py). Kill switch: SOCCER_SUBVOID_1220=0."""
import json


# soccer-subvoid-1220: platforms whose published soccer rule voids a player who did not START (a substitute who came on
# included). Rule pages read 2026-12-20 (quotes in expansion_soccer.SUB_STAT's note):
#   prizepicks  help-center/dnps-reboots-and-ties: soccer requires players to start the game to be considered active
#   underdog    articles 11006231 (Pick'em Scoring - Soccer/FIFA), 8923389, 10982402: not starting voids, even if the player
#               enters later as a substitute
# Soccer forecasts are saved for these two platforms only (the Sleeper / Dabble / Splash / EPICK boards are never settled
# here). Any other platform keeps the old rule (graded at his stats). Underdog's 2H clause ("plays one second in the second
# half ... 2H projections will grade") is a second-half exception: a second_half scope is never sub-voided.
SUBVOID_PLATFORMS = frozenset({'prizepicks', 'underdog'})
SUB_RULE = 'soccer_sub_not_started'


def sub_marks(f, by_key):
    """The event's SUB_STAT marker rows for this forecast's player (a substitute who came on, confirmed lineup), only when
    every one is final and typed did_not_play; [] otherwise. Ignores the kill switch and the platform (see sub_void)."""
    from .expansion_soccer import SUB_STAT
    pid = f['identity']['player_id']
    # keyed lookups only (parse_summary writes the marker at the match's scope): never a scan of the event per forecast
    marks = [ro for scope in ('regulation', 'full_game') for ro in by_key.get((pid, SUB_STAT, scope), ())]
    if not marks or not all(o.final and o.participation == 'did_not_play' for _, o in marks):
        return []
    return marks


def sub_void(f, by_key):
    """soccer-subvoid-1220: the marker rows that void this leg (the player came on as a substitute and the forecast's
    platform requires a start), or [] = settle as before. SOCCER_SUBVOID_1220=0: always []."""
    from .expansion_soccer import subvoid_on
    if not subvoid_on() or f.get('platform') not in SUBVOID_PLATFORMS or f.get('scope') == 'second_half':
        return []
    return sub_marks(f, by_key)


def sub_flip(c, f, by_key, actual, result_ids, sub):
    """(skip, previous) for a review about to be written for a used substitute. The review id is digest([forecast,
    result_ids]), so after a verdict flip (kill switch turned off, then on again) the earlier review's id would already
    exist and INSERT OR IGNORE would leave the other verdict latest for ever. When the latest review's sub-void verdict
    differs from this one -> previous = its id (the caller keys the new review on it, and records 'supersedes'). When
    the latest review already says exactly this -> skip. Players with no marker rows: (False, None), the old path."""
    if not sub_marks(f, by_key):
        return False, None
    last = c.execute('SELECT id, payload FROM reviews WHERE forecast_id=? ORDER BY rowid DESC LIMIT 1',
                     (f['id'],)).fetchone()
    if last is None:
        return False, None
    rv = json.loads(last[1])
    was = rv.get('void_rule') == SUB_RULE
    if was != sub:
        return False, last[0]
    if rv.get('result_ids') == result_ids and rv.get('actual') == actual:
        return True, None
    return False, None

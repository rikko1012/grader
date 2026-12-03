"""Per-platform settlement rules for Dota player props (PrizePicks, Underdog), with their sources.

Used by the DOTA-REL-1 amendment A1 evaluation (gradecore.dota_release_a1) to turn a stored DLTV outcome into the status the
PLATFORM would give the leg. Every rule names its source, the date it was read, and how it was read:
  official          the platform's own help-centre page, opened directly (HTTP 200) and quoted below
  derived_official  follows from an official sentence by plain logic (the reasoning is stated)
  unknown           no official page states it; never assumed. A leg whose outcome depends on an unknown rule is
                    'unknown_rule': counted and reported, never a win, loss or push.
gradecore.book_rules.PICKEM (search-summary sourced, 2026-11-12) is NOT upgraded by this file; this file covers Dota only.

Read 2026-12-03 (UTC). Pages:
  UD_ESPORTS  https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports   (page date February 25, 2026;
              the help.underdogfantasy.com URL 301-redirects here)
  UD_DELAYS   https://help.underdogsports.com/en/articles/10982174-esports-start-times      (page date September 9, 2026)
  UD_TIES     https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks      ("Updated over a week ago")
  UD_VOIDS    https://help.underdogsports.com/en/articles/10982402-what-happens-in-the-event-of-a-tie-voided-selection
              (page date August 26, 2026)
  PP_DNP      https://www.prizepicks.com/help-center/dnps-reboots-and-ties                 (Last updated October 19, 2026)
  PP_SCORING  https://www.prizepicks.com/help-center/official-scoring-providers            (Last updated October 19, 2026)
PrizePicks publishes no esports or Dota page on its web help centre (index and sitemap checked 2026-12-03); its DNP page
defers to "the scoring chart for the league in question", which is not on the web. Every esports-specific PrizePicks rule is
therefore unknown here.
"""

READ_AT = "2026-12-03"
UD_ESPORTS = "https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports"
UD_DELAYS = "https://help.underdogsports.com/en/articles/10982174-esports-start-times"
UD_TIES = "https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks"
UD_VOIDS = "https://help.underdogsports.com/en/articles/10982402-what-happens-in-the-event-of-a-tie-voided-selection"
PP_DNP = "https://www.prizepicks.com/help-center/dnps-reboots-and-ties"
PP_SCORING = "https://www.prizepicks.com/help-center/official-scoring-providers"

OFFICIAL, DERIVED, UNKNOWN = "official", "derived_official", "unknown"
GRADE, VOID = "grade", "void"
RESCHEDULE_VOID_H = 36          # Underdog: a new start more than 36 h after the original voids every pick
RESCHEDULE_H = 12               # registered (amendment A1): a series starting more than 12 h after the listed start counts as
                                # rescheduled; a shorter delay is a late start (Dota series often follow a previous one)


def _r(outcome, basis, url=None, quote=None, why=None):
    return {"outcome": outcome, "basis": basis, "url": url, "quote": quote, "why": why, "read_at": READ_AT}


RULES = {
    "underdog": {
        "line_sides": "Over only on Dota (live feed, 2026-12-03); an Under is never scored or required.",
        "tie_on_line": _r(VOID, OFFICIAL, UD_TIES, "In the event of a tied projection, that projection will be voided."),
        "player_missed_a_scoped_map": _r(VOID, OFFICIAL, UD_ESPORTS,
                                         "A player must play in all games/maps stated in their projection to be considered active.",
                                         "UD_VOIDS: voided selections include a player 'deemed inactive by our rules'."),
        "player_played_every_scoped_map": _r(GRADE, OFFICIAL, UD_ESPORTS,
                                             "A player must play in all games/maps stated in their projection to be considered active.",
                                             "A stand-in who plays every scoped map is active and graded."),
        "scoped_map_not_played": _r(VOID, DERIVED, UD_ESPORTS,
                                    "A player must play in all games/maps stated in their projection to be considered active.",
                                    "A scoped map that is never played cannot have been played by the player: inactive, void."),
        "maps_outside_scope": _r(GRADE, OFFICIAL, UD_ESPORTS,
                                 "Projections are only for the maps listed. In a Maps 1-2 projection, Map 3 does not count for example."),
        "later_maps_delayed": _r(GRADE, OFFICIAL, UD_DELAYS,
                                 "If an individual map or partial series is played for individual map projections or partial "
                                 "series projections, the picks will grade regardless of whether later maps in that series are "
                                 "suspended or delayed to any time."),
        "forfeit_in_scope": _r(VOID, OFFICIAL, UD_ESPORTS,
                               "For all esports, if there is a forfeit during the time specified in the player pick, all picks "
                               "for that match will result in a void."),
        "rescheduled_within_36h": _r(GRADE, OFFICIAL, UD_DELAYS,
                                     "... but the newly scheduled start time is within 36 hours of the original scheduled start "
                                     "time - the picks will grade."),
        "rescheduled_over_36h": _r(VOID, OFFICIAL, UD_DELAYS,
                                   "If the newly scheduled start time is 36 hours after the original scheduled start time, all "
                                   "picks will void."),
        "overtime": _r(GRADE, OFFICIAL, UD_ESPORTS, "For LoL, Dota, and CoD, there is no overtime."),
        "graded_by_high_score": _r(None, UNKNOWN, None, None,
                                   "The Underdog feed's graded_by 'high_score' field is not described on any help-centre page "
                                   "found (searched 2026-12-03). Not captured for Dota lines; never assumed."),
    },
    "prizepicks": {
        "line_sides": "Two-sided standard lines (prizepicks_board_v1, 2026-12-03).",
        "tie_on_line": _r(VOID, OFFICIAL, PP_DNP,
                          "If an athlete in your lineup perfectly matches their stat projection down to the decimal, this is "
                          "considered a Tied Projection.",
                          "Tied Projections do not count as a correct pick or an incorrect pick (removed, payout lowered)."),
        "player_did_not_play_at_all": _r(VOID, OFFICIAL, PP_DNP,
                                         "If a player in your lineup does not participate in a single second/snap for any reason, "
                                         "they will be DNPd."),
        "player_missed_a_scoped_map": _r(None, UNKNOWN, PP_DNP, None,
                                         "PP_DNP: 'Different PrizePicks markets have specific rules regarding what qualifies as a "
                                         "DNP.' No esports / Dota rule is published on the web."),
        "player_played_every_scoped_map": _r(GRADE, DERIVED, PP_DNP, None,
                                             "Participation in every scoped map is not a DNP under any published rule."),
        "scoped_map_not_played": _r(None, UNKNOWN, PP_DNP, None, "No esports page; the DNP page defers to a league chart."),
        "maps_outside_scope": _r(None, UNKNOWN, None, None, "No esports scoring page on the web."),
        "later_maps_delayed": _r(None, UNKNOWN, None, None, "No esports page."),
        "forfeit_in_scope": _r(None, UNKNOWN, None, None, "No esports page."),
        "rescheduled_within_36h": _r(None, UNKNOWN, PP_DNP,
                                     "Depending on the sport, picks may be DNPd when a game is canceled or postponed to a new day.",
                                     "The Dota rule is in the league scoring chart, which is not on the web."),
        "rescheduled_over_36h": _r(None, UNKNOWN, PP_DNP,
                                   "Depending on the sport, picks may be DNPd when a game is canceled or postponed to a new day.",
                                   "The Dota rule is in the league scoring chart, which is not on the web."),
        "overtime": _r(None, UNKNOWN, None, None, "Dota has no overtime in play; no PrizePicks esports page."),
        "graded_by_high_score": _r(None, UNKNOWN, None, None, "Not a PrizePicks field."),
        "official_stats": _r(GRADE, OFFICIAL, PP_SCORING,
                             "Our official scoring partners include: SportRadar, Genius, Stats Perform, and Grid.",
                             "PrizePicks settles on its providers' stats; the grader uses stored DLTV results (research "
                             "outcome, not a claim about the platform's settlement)."),
    },
}


def rule(platform, event):
    return (RULES.get(platform) or {}).get(event) or _r(None, UNKNOWN, None, None, "no rule recorded")


def _hours(a, b):
    return (b - a).total_seconds() / 3600.0


def status(platform, *, state, actual=None, line=None, side=None, scheduled_start=None, actual_start=None,
           absent_maps=None, scoped_maps=None):
    """The platform's settlement of one leg from a stored outcome -> (status, event, rule).

    state: the release export's DLTV state (observed | void_map_not_played | dnp_or_standin | pending | unknown).
    absent_maps / scoped_maps: how many scoped maps the player was absent from / how many maps are in scope (for
    dnp_or_standin: all absent = did not play at all). scheduled_start / actual_start: datetimes (the offer's listed start, the
    DLTV series start) for the reschedule rule. status: win | loss | void | unknown_rule | pending | unknown."""
    if state == "pending":
        return "pending", None, None
    if state not in ("observed", "void_map_not_played", "dnp_or_standin"):
        return "unknown", None, None
    if scheduled_start is not None and actual_start is not None:
        h = _hours(scheduled_start, actual_start)
        if h > RESCHEDULE_VOID_H:
            r = rule(platform, "rescheduled_over_36h")
            return (r["outcome"] if r["outcome"] else "unknown_rule"), "rescheduled_over_36h", r
        if h > RESCHEDULE_H:
            r = rule(platform, "rescheduled_within_36h")
            if r["outcome"] != GRADE:
                return (r["outcome"] if r["outcome"] else "unknown_rule"), "rescheduled_within_36h", r
    if state == "void_map_not_played":
        r = rule(platform, "scoped_map_not_played")
        return (r["outcome"] if r["outcome"] else "unknown_rule"), "scoped_map_not_played", r
    if state == "dnp_or_standin":
        all_absent = absent_maps is not None and scoped_maps is not None and absent_maps >= scoped_maps
        event = "player_did_not_play_at_all" if all_absent and platform == "prizepicks" else "player_missed_a_scoped_map"
        r = rule(platform, event)
        return (r["outcome"] if r["outcome"] else "unknown_rule"), event, r
    if not isinstance(actual, (int, float)) or side not in ("over", "under") or line is None:
        return "unknown", None, None
    if float(actual) == float(line):
        r = rule(platform, "tie_on_line")
        return (r["outcome"] if r["outcome"] else "unknown_rule"), "tie_on_line", r
    hit_over = float(actual) > float(line)
    return ("win" if hit_over == (side == "over") else "loss"), None, None


def table():
    """Owner-readable rule table: platform -> event -> {outcome, basis, url, read_at}."""
    return {p: {e: ({k: v for k, v in r.items() if k in ("outcome", "basis", "url", "read_at")} if isinstance(r, dict) else r)
                for e, r in rules.items()} for p, rules in RULES.items()}

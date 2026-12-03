"""Per-platform settlement rules for Dota player props (PrizePicks, Underdog), with their sources.

Used by the DOTA-REL-1 amendment A1 evaluation (gradecore.dota_release_a1) to turn a stored DLTV outcome into the status the
PLATFORM would give the leg. Every rule names its source, the date it was read, and how it was read:
  official               the platform's own help-centre page, opened directly (HTTP 200) and quoted below
  derived_official       follows from an official sentence by plain logic (the reasoning is stated)
  registered_assumption  NOT an official rule: a reading registered in amendment A1 before any c2 result, applied so a leg
                         can be graded at all. Every leg decided under one is counted per cell and per assumption in the A1
                         report ('assumption:<event>'), so its share is visible; it is never presented as the platform's rule.
  unknown                no official page states it and none is registered; never assumed. A leg whose outcome depends on
                         an unknown rule is 'unknown_rule': counted and reported, never a win, loss or push.
gradecore.book_rules.PICKEM (search-summary sourced, 2026-11-12) is NOT upgraded by this file; this file covers Dota only.

Read 2026-12-03 (UTC). How: WebFetch returns HTTP 403 for every help.underdogsports.com page; curl with a browser user agent
returns HTTP 200 (UD_DELAYS: 301 to a renamed slug, then 200; the final URL is recorded). Dates are each page's
schema.org dateModified.
  UD_ESPORTS  https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports   (dateModified 2026-02-25;
              the help.underdogfantasy.com URL 301-redirects here)
  UD_DELAYS   https://help.underdogsports.com/en/articles/10982174-esports-delays-postponements-when-picks-grade-vs-void
              (dateModified 2026-09-09T18:21:01Z; .../10982174-esports-start-times 301-redirects here). The quoted
              sentence reads "regardless of whether later maps" in the page text of 2026-12-03 (re-checked; the words
              "regardless of if" do not occur on the page).
  UD_TIES     https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks      (dateModified 2026-11-25T22:22:26Z;
              the page itself shows "Updated over a week ago")
  UD_VOIDS    https://help.underdogsports.com/en/articles/10982402-what-happens-in-the-event-of-a-tie-voided-selection
              (dateModified 2026-08-26)
  PP_DNP      https://www.prizepicks.com/help-center/dnps-reboots-and-ties                 (Last updated October 19, 2026)
  PP_SCORING  https://www.prizepicks.com/help-center/official-scoring-providers            (Last updated October 19, 2026)
PrizePicks publishes no esports or Dota page on its web help centre (index and sitemap checked 2026-12-03); its DNP page
defers to "the scoring chart for the league in question", which is not on the web. Every esports-specific PrizePicks rule is
therefore unknown here, except the two registered assumptions below (maps outside the scope, a start delayed <= 12 h).

Forfeits are not detected as such: the release export knows only DLTV games. A forfeited scoped map has no DLTV game, so the
leg reaches this module as state 'void_map_not_played' (Underdog: void - the same outcome as its official forfeit rule;
PrizePicks: unknown_rule). A forfeit recorded by DLTV as a played game cannot be told apart and is graded as played.

Underdog's feed carries appearance_stat.graded_by on every line. The captured value is 'high_score' on 212 of 212 Dota lines
(saved feed 2026-12-02, logs/dota_ud_1203) and on every LoL / CS2 fixture line; no help page explains the field. Amendment A1
registers 'high_score' as the ordinary higher/lower grading (registered_assumption); any other value, or a line whose
graded_by was not captured (states stored before dota_capture recorded it), is unknown_rule.
"""

READ_AT = "2026-12-03"
UD_ESPORTS = "https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports"
UD_DELAYS = "https://help.underdogsports.com/en/articles/10982174-esports-delays-postponements-when-picks-grade-vs-void"
UD_TIES = "https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks"
UD_VOIDS = "https://help.underdogsports.com/en/articles/10982402-what-happens-in-the-event-of-a-tie-voided-selection"
PP_DNP = "https://www.prizepicks.com/help-center/dnps-reboots-and-ties"
PP_SCORING = "https://www.prizepicks.com/help-center/official-scoring-providers"

OFFICIAL, DERIVED, ASSUMED, UNKNOWN = "official", "derived_official", "registered_assumption", "unknown"
UD_GRADED_BY_BASELINE = "high_score"   # registered (amendment A1): the only graded_by value graded as an ordinary Over/Under
GRADE, VOID = "grade", "void"
RESCHEDULE_VOID_H = 36          # Underdog: a new start more than 36 h after the original voids every pick
RESCHEDULE_H = 12               # registered (amendment A1): a series starting more than 12 h after the listed start counts as
                                # rescheduled; a shorter delay is a late start (Dota series often follow a previous one).
                                # On PrizePicks a late start is graded only as the registered assumption 'late_start_within_12h'.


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
        "graded_by_baseline": _r(GRADE, ASSUMED, None, None,
                                 "graded_by 'high_score' is on 212/212 captured Dota lines and every LoL/CS2 fixture line; no "
                                 "help page describes it. Registered (A1) as ordinary higher/lower grading; counted per leg."),
        "graded_by_other": _r(None, UNKNOWN, None, None,
                              "Any graded_by other than 'high_score', or not captured: not described on any help page "
                              "(searched 2026-12-03); never graded as an ordinary Over."),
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
        "maps_outside_scope": _r(GRADE, ASSUMED, None, None,
                                 "No esports scoring page on the web. Registered (A1): a scoped prop ('MAPS 1-2 Kills', "
                                 "'MAP 3 Kills') counts its named maps only; legs of series with a map beyond the scope are "
                                 "counted per cell as resting on this assumption."),
        "late_start_within_12h": _r(GRADE, ASSUMED, PP_DNP,
                                    "Depending on the sport, picks may be DNPd when a game is canceled or postponed to a new day.",
                                    "The Dota rule is in the league chart, not on the web. Registered (A1): a series starting "
                                    "after its listed start but within 12 h is graded; counted per cell as an assumption."),
        "later_maps_delayed": _r(None, UNKNOWN, None, None, "No esports page."),
        "forfeit_in_scope": _r(None, UNKNOWN, None, None, "No esports page."),
        "rescheduled_within_36h": _r(None, UNKNOWN, PP_DNP,
                                     "Depending on the sport, picks may be DNPd when a game is canceled or postponed to a new day.",
                                     "The Dota rule is in the league scoring chart, which is not on the web."),
        "rescheduled_over_36h": _r(None, UNKNOWN, PP_DNP,
                                   "Depending on the sport, picks may be DNPd when a game is canceled or postponed to a new day.",
                                   "The Dota rule is in the league scoring chart, which is not on the web."),
        "overtime": _r(None, UNKNOWN, None, None, "Dota has no overtime in play; no PrizePicks esports page."),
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
           absent_maps=None, scoped_maps=None, graded_by=None):
    """The platform's settlement of one leg from a stored outcome -> (status, event, rule).

    state: the release export's DLTV state (observed | void_map_not_played | dnp_or_standin | pending | unknown).
    absent_maps / scoped_maps: how many scoped maps the player was absent from / how many maps are in scope (for
    dnp_or_standin: all absent = did not play at all). scheduled_start / actual_start: datetimes (the offer's listed start, the
    DLTV series start) for the reschedule rule. graded_by: the Underdog line's captured graded_by (None = not captured).
    status: win | loss | void | unknown_rule | pending | unknown. Registered assumptions behind a decided leg: assumptions()."""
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
    if platform == "underdog" and graded_by != UD_GRADED_BY_BASELINE:
        r = rule(platform, "graded_by_other")
        return "unknown_rule", "graded_by_other", r
    if not isinstance(actual, (int, float)) or side not in ("over", "under") or line is None:
        return "unknown", None, None
    if float(actual) == float(line):
        r = rule(platform, "tie_on_line")
        return (r["outcome"] if r["outcome"] else "unknown_rule"), "tie_on_line", r
    hit_over = float(actual) > float(line)
    return ("win" if hit_over == (side == "over") else "loss"), None, None


def assumptions(platform, *, state, scheduled_start=None, actual_start=None, maps_beyond_scope=None, graded_by=None):
    """The registered assumptions (basis registered_assumption) an observed leg's grading rests on -> sorted event names.
    maps_beyond_scope: True when the series played a map after the last scoped map (None = not known)."""
    if state != "observed":
        return []
    out = []
    if platform == "underdog" and graded_by == UD_GRADED_BY_BASELINE:
        out.append("graded_by_baseline")
    if platform == "prizepicks":
        if maps_beyond_scope:
            out.append("maps_outside_scope")
        if scheduled_start is not None and actual_start is not None and 0 < _hours(scheduled_start, actual_start) <= RESCHEDULE_H:
            out.append("late_start_within_12h")
    return sorted(e for e in out if rule(platform, e)["basis"] == ASSUMED)


def table():
    """Owner-readable rule table: platform -> event -> {outcome, basis, url, read_at}."""
    return {p: {e: ({k: v for k, v in r.items() if k in ("outcome", "basis", "url", "read_at")} if isinstance(r, dict) else r)
                for e, r in rules.items()} for p, rules in RULES.items()}

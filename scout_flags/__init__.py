"""The one list of the switches that are ON by default, for both Render services.

cs2-scout runs `python server.py` (WEB); scout-sports-api runs `python -m sports.service` (SPORTS). Each one sets its own rows of
SWITCHES at start, and its child processes inherit them. A value set in Render always wins: "0" there turns that switch off on that
service. Nothing is set on import, so tests and scripts keep each reader's own default.

To add a switch: one row, naming every service that must have it. tests/test_scout_flags.py fails when a row names a service whose
code never reads the switch. A package, not a root module, because sports/ may not import root modules (test_sports_isolation.py).
Standard library only.
"""
import os
from typing import NamedTuple

WEB, SPORTS = "web", "sports"
PROCESSES = (WEB, SPORTS)
START, RENDER = "start", "render"       # set at every start / only when Render runs the process (RENDER=true)
_ON = ("1", "true", "yes", "on")
_OFF = ("0", "false", "off", "no")


class Switch(NamedTuple):
    name: str
    used_by: tuple                      # the services that set it
    what: str                           # one plain line
    when: str = START
    group: str = ""
    value: str = "1"
    also: tuple = ()                    # other values that mean on, for a part of what it does


_W, _S, _BOTH = (WEB,), (SPORTS,), (WEB, SPORTS)

SWITCHES = (
    # ---- member board, cards, slips and record (cs2-scout)
    Switch("SCOUT_BOARD_H2H", _BOTH, "Head-to-head and season columns on the boards; the sports sheets job fills them."),
    Switch("SCOUT_GENIE", _W, "The Genie question box."),
    Switch("SCOUT_GENIE_AI", _W, "Google's Gemini sorts the Genie questions of members who allowed it (needs GEMINI_API_KEY); off = the keyword rules alone."),
    Switch("SCOUT_SLIP_HEADER", _W, "Payout, chance that every leg hits and expected return on a slip."),
    Switch("SCOUT_DRAFT_TERMS", _W, "Verify a saved pick against the current offer before displaying its stake and pick multiplier."),
    Switch("SCOUT_PUBLIC_RECORD", _W, "The public record of settled picks."),
    Switch("SCOUT_PUBLIC_RECORD_SLIPS", _W, "Slips on the public record."),
    Switch("SCOUT_RECORD_RELIABILITY", _W, "Ranges and printed chance against results on the record."),
    Switch("SCOUT_RECORD_STATUS", _W, "The record says whether each sport's letters are live."),
    Switch("SCOUT_CLOSING_LINES", _W, "Saves each line's last value before the match."),
    Switch("SCOUT_ALERT_DEEPLINK", _W, "Alerts open the exact prop."),
    Switch("SCOUT_POST_FILTER", _W, "Refuses slurs, sexual insults, threats, links and phone numbers in what members publish; 0 = nothing is checked."),
    Switch("SCOUT_DELETE_ACCOUNT", _BOTH, "A member can delete the account data; 0 on both services takes it away."),
    Switch("SCOUT_APPLE_LISTED", _W, "App: the plan step shows Apple's known prices at once, Apple always first; 0 = it waits for the App Store's answer."),
    Switch("SCOUT_APPLE_BACK", _W, "App: whoever signed out of an Apple subscription opens on Welcome back, one tap from the board; 0 = the opening screen."),
    Switch("SCOUT_APPLE_DIRECT", _W, "App: the plan step leads straight to Apple's payment sheet in an app that can; 0 = the app's own purchase sheet first."),
    # ---- other apps and sportsbooks that need no key. Not here: SCOUT_BOOK_POINTSBET_AU and SCOUT_BOOK_HARDROCK (both feeds answer
    # 403), SCOUT_BOOK_ODDSAPI (paid). Hard Rock returns with SCOUT_BOOK_HARDROCK=1 on cs2-scout + SPORTS_HARDROCK=1 on the sports service.
    Switch("SCOUT_BOOK_SLEEPER", _W, "Reads Sleeper lines."),
    Switch("SCOUT_BOOK_DABBLE", _W, "Reads Dabble lines."),
    Switch("SCOUT_PICKEM_EXTRA", _W, "Shows the extra pick'em apps beside PrizePicks and Underdog."),
    Switch("SCOUT_BOOK_FANDUEL", _W, "Reads FanDuel prices."),
    Switch("SCOUT_BOOK_BETRIVERS", _W, "Reads BetRivers prices."),
    Switch("SCOUT_MARKET_TOOLS", _W, "Price check: the EV and arbitrage sheet."),
    Switch("SCOUT_BOOK_DRAFTKINGS", _W, "Reads DraftKings prices as ESPN reports them."),
    Switch("SCOUT_BOOK_UNIBET_AU", _W, "Reads Unibet Australia prices."),
    Switch("SCOUT_BOOK_BOVADA", _W, "Reads Bovada prices."),
    Switch("SCOUT_GENIE_PERSONA", _W, "Genie's own voice in its answers."),
    Switch("SCOUT_ADMIN_COVERAGE", _W, "The admin page with the health of every source."),
    Switch("SCOUT_WB_ONETIME", _W, "The one-time purchase room."),
    # ---- graded boards of the other pick'em apps: the reader above AND the board switch are both needed
    Switch("SCOUT_DFS_SLEEPER", _W, "Graded Sleeper board tab; off = view-only rows."),
    Switch("SCOUT_DFS_DABBLE", _W, "Graded Dabble board tab; off = view-only rows."),
    Switch("SCOUT_BOOK_SPLASH", _W, "Reads Splash lines."),
    Switch("SCOUT_DFS_SPLASH", _W, "Graded Splash board tab."),
    Switch("SCOUT_BOOK_EPICK", _W, "Reads EPICK lines."),
    Switch("SCOUT_DFS_EPICK", _W, "Graded EPICK board tab."),
    Switch("SCOUT_BOOK_HOTSTREAK", _W, "Reads HotStreak lines."),
    Switch("SCOUT_BOOK_KALSHI_PROPS", _W, "Reads Kalshi public player prop markets."),
    Switch("SCOUT_DFS_KALSHI_PROPS", _W, "Graded Kalshi player prop board tab."),
    Switch("SPORTS_KALSHI_FEED", _BOTH, "Kalshi's live price stream for player props; does nothing until the sports service has Kalshi's read only key."),
    Switch("SCOUT_DFS_HOTSTREAK", _W, "Graded HotStreak board tab."),
    Switch("SCOUT_BOOK_THUNDERPICK", _W, "Thunderpick's Map 1 kill lines on the CS2 board."),
    # ---- display (never a grade input)
    Switch("SCOUT_PARITY_EDGE", _W, "Edge against break-even column on the boards."),
    Switch("SCOUT_PARITY_EV_BAND", _W, "Expected-value band on the boards."),
    Switch("SCOUT_PARITY_HIT_SAMPLES", _W, "Hit rates show their sample, such as 6/10."),
    Switch("SCOUT_PARITY_HIT_SORT", _W, "Sorts by hit rate against break-even."),
    Switch("SCOUT_PARITY_PLAYS", _W, "How many lines each app has, on the app chips."),
    Switch("SCOUT_PARITY_PREFS", _W, "Kelly sizing as a percent of bankroll, display only."),
    Switch("SCOUT_PARITY_REPORT", _W, "Report a problem button."),
    Switch("SCOUT_LINE_HISTORY", _W, "Line history chart on a prop."),
    Switch("SCOUT_PICKEM_EV", _W, "The +EV board for pick'em apps."),
    Switch("SCOUT_SLIP_HEADER_V2", _W, "Slip header for every entry type of the app at once."),
    Switch("SCOUT_MARKET_EDGE", _W, "Market edge column, best line per side and line-difference chip."),
    Switch("SCOUT_LINE_MOVE_NOTES", _W, "Settled rows say when the line moved; needs SCOUT_CLOSING_LINES."),
    Switch("SCOUT_LINE_USUAL", _W, "CS2 card: this line against the player's usual line, and why."),
    Switch("SCOUT_TWO_MAP_HISTORY", _W, "CS2 card: results on the two maps you pick."),
    Switch("SCOUT_CS2_UD_BALANCED", _W, "CS2 shows the main Underdog line when its sides have different payouts."),
    Switch("SCOUT_CS2_QUOTE_PRIORITY", _W, "Keep fresh CS2 offers ahead of periodic data maintenance."),
    Switch("SCOUT_CS2_UD_ACTIVE", _W, "Refresh active CS2 lines once per minute when the shared Underdog budget permits."),
    Switch("SCOUT_POTD", _W, "Pick of the Day tab."),
    Switch("SCOUT_TOOLS_NEW", _W, "Sheets, Compare and player pages open inside the board's page; 0 = the old pages."),
    Switch("SCOUT_SEO", _W, "Search engine tags, sitemap and public sport pages."),
    Switch("SCOUT_JEMALLOC", _W, "The web process gives memory it no longer needs back within seconds (read by web_allocator.py before anything else)."),
    Switch("SCOUT_JEMALLOC_REST", _W, "After a crash with that memory library the next starts leave it alone for a day; 0 = they use it all the same."),
    Switch("SCOUT_AUTOBUILD_WARM", _W, "Prepares Auto-build in the background so the first build is quick."),
    Switch("SCOUT_REVIEW_ASK", _W, "Asks a member whose slip won for a review."),
    Switch("SCOUT_LANDING_MULTI", _W, "Landing page names every sport and app."),
    Switch("SCOUT_LANDING_MULTI2", _W, "Landing page, Dec 12 version; off = the version before."),
    Switch("SCOUT_LANDING_MULTI3", _W, "Landing page, Dec 17 version; off = the Dec 12 version."),
    Switch("CAL_TIER_1220", _BOTH, "Shown chance per grade tier where its test passed (NBA); CAL_TIER_1220_<SPORT>=0 for one sport."),
    Switch("SCOUT_WB_POLISH", _W, "Bell, What's new, page tours and Share to Discord."),
    Switch("SCOUT_WB_ALERTS", _W, "New-board notices in the bell."),
    Switch("SCOUT_NOTIFY", _W, "Notifications a member switches on: new lines, starred players, picks, saved filters, Pick of the Day (notify.py); 0 = saved filters only, as before."),
    # ---- grading
    Switch("SCOUT_ROLE_WEEK", _W, "CS2: this week's HLTV weapon page can change a player's role between AWPer and rifler (rr-1205)."),
    Switch("SCOUT_GRADE_EVERY", _BOTH, "Every line on the board carries a grade and a stake (ap-1); off = the models' own letters only. On the sports "
           "service it only lets std-1 mark the classic NBA / NFL pages' quotes (sports/std_lines.py)."),
    Switch("SCOUT_SELECTION_PRICE", _W, "Recheck the exact offer, side and eligibility in Auto-build and the daily pick."),
    Switch("SCOUT_GRADE_VALUE", _W, "Require a verified price and a qualifying allocation for every funded grade, including independent board stakes."),
    Switch("SCOUT_ENTRY_CHECK", _W, "Check a quoted payout locally for a verified slip without changing its grades or tracking."),
    Switch("SCOUT_NBA_AGREE", _W, "NBA: a line graded from book prices and our model has a letter only where our model is on the same side."),
    Switch("LOL_LPF3", _W, "LoL assists: newer model file (lpf-3); off = lpf-2 and its file."),
    Switch("NBA_ASSISTS_CAL2", _BOTH, "NBA assists: shown chance pulled toward 50% (ac-2)."),
    Switch("SCOUT_TENNIS_SIDES", _S, "Tennis singles: the side and chance are the average of the live model and the joint model "
           "(tennis-sides-1); shadow or 0 = the live model alone.", value="c6"),
    Switch("SOCCER_HOME_SIDE", _S, "Soccer shots: the projection counts playing at home or away (soccer-home-1)."),
    Switch("SPORTS_CFB_ROLE", _S, "College football: passing and rushing come from the games a player started (cfb-role-1)."),
    Switch("SPORTS_CFB_ROLE_CDF", _S, "CFB whole lines use the same calibrated win probabilities as adjacent half lines."),
    Switch("SOCCER_GA_PRIOR", _BOTH, "Soccer goals and assists start from the usual rate for the position.", group="soccer"),
    Switch("TENNIS_POP_SHRINK", _W, "Tennis: chances pulled toward the tour's usual scores (tp-shrink-1). Off for sports: its letters won less on settled props."),
    Switch("TENNIS_THIN_LEAN_CAP", _BOTH, "Tennis: a player with under 5 past matches at a stat is a Lean at most (tt-cap-1)."),
    Switch("SPORTS_BOOK_AGREES_1222", _S, "NBA assists, rebounds, threes on Underdog keep their letter when the books agree (ba-1)."),
    Switch("SCOUT_GEN_ALL_SPORTS", _W, "The slip generator takes every sport on the board and standard lines only; off = the seven sports and the goblin rule."),
    Switch("SCOUT_GEN_SOURCE_HOLDS", _W, "Auto-build respects source holds and checks a board estimate against its line."),
    Switch("SCOUT_AB_LETTERS_0101", _W, "Auto-build builds from the board's letters: a standard line with a B or better on an offered side is a pick whether or not a stake above 0 is printed; every hold stays. Exactly 0 = the offered-price rules of Dec 28."),
    Switch("SCOUT_GEN_BOARD_LETTERS", _W, "The slip generator also uses the letters the board shows in CS2, LoL, NBA, NFL, soccer, tennis and Dota 2; off = each sport's own live letters only."),
    Switch("SLIP_QUALITY_V2", _W, "Auto-build leg rules, second version: off turns the next four off together."),
    Switch("SLIP_DROP_C", _W, "Auto-build leaves out NBA and NFL C letters unless a batch would be empty."),
    Switch("SLIP_SKIP_MARKETS", _W, "Auto-build leaves out the markets whose letters settled near a coin flip."),
    Switch("SLIP_BOOK_CHECK", _W, "Auto-build leaves out a side the sportsbooks price against."),
    Switch("SLIP_FILL_EMPTY", _W, "An Auto-build that would be empty (with SCOUT_GEN_BOARD_LETTERS: or short) uses C letters, Leans and picks with a closer sportsbook price, and says so."),
    Switch("SLIP_RANK_C1", _W, "Auto-build never ranks a higher chance under a lower one."),
    Switch("SPORTS_SM3_RESIDUAL", _S, "NBA assists and points chances also read rest days, the line and recent form."),
    # ---- protection
    Switch("SCOUT_AI_SHIELD", _W, "Slows down and blocks automated attacks."),
    Switch("SCOUT_HSTS", _W, "Tells browsers to use https only."),
    Switch("SCOUT_SITE_WATCH", _W, "Watches both services and every feed and tells the owner when something members see stays wrong."),
    Switch("SCOUT_SITE_WATCH_REPAIR", _W, "Lets the watch end a hung LoL or Dota worker and ask again for a missed settling run."),
    Switch("SCOUT_ORDERLY_STOP", _W, "A restart that Render asked for while the site was answering (a saved setting, a restart by hand) is no alarm."),
    # ---- set before the CS2 modules load (live_offer_controls.py)
    Switch("SCOUT_AUDIT1215_DOTAPLAT", _W, "Dota: each app's lines go stale on their own clock.", RENDER, "offers"),
    Switch("SCOUT_AUDIT1215_LOLCONFIRM", _W, "LoL: a line is shown only while its app still lists it.", RENDER, "offers"),
    Switch("SCOUT_AUDIT1215_POOLMATCH", _W, "Auto-build adds legs from more matches when its pool is too narrow.", RENDER, "offers"),
    # ---- NBA, NFL, soccer and tennis (scout-sports-api)
    Switch("SPORTS_NFL_RUSH_RECEIPTS_1226", _S, "Verify NFL fumble yards from the official play and repair missing fantasy histories. Existing forecasts and payouts stay intact."),
    Switch("SPORTS_STOP_ASK", _S, "The service asks itself for its health answer; one that was too slow before a restart makes that restart an alarm."),
    Switch("SPORTS_CONTEXT_RECONCILE", _S, "Same-game injury reports are matched between sources, display only."),
    Switch("SPORTS_MARKET_FALLBACK", _S, "The books' own reading at this line when no market chance passed, display only."),
    Switch("SOCCER_FM_ZERO_FILL", _S, "Soccer: a stat FotMob leaves out counts as 0, in history and settlement.", group="soccer"),
    Switch("SOCCER_FM_LINK_1203", _S, "Soccer: links FotMob's Joshua King to ESPN's Josh King; cs2-scout reads it as on when unset.",
           group="soccer"),
    Switch("SOCCER_HALF_THIN_GUARD", _S, "Soccer: no forecast on a half line under 5 past halves.", group="soccer"),
    Switch("SPORTS_BOOK_ARCHIVE_1222", _S, "Sportsbook prices of finished games move into compressed, checked blocks inside books.db."),
    Switch("SPORTS_DISK_ROOM_1222", _S, "Store limits follow the free disk space instead of small fixed sizes."),
    Switch("NS_PACK_FORECAST_SHARED_1222", _S, "Archived forecast receipts keep each repeated part once; off = the Dec 21 layout."),
    Switch("SPORTS_CANONICAL_ROOM_1222", _S, "The archive of old lines goes on where it stopped and moves more per run; a rejected line read again is counted, not stored again."),
    # sports-fast-1223: work that did not change is not repeated (each 0 = as before it)
    Switch("SPORTS_FORWARD_SLATE_KEEP", _S, "Forecast run: each league's current offers are kept between runs, only new rows are read."),
    Switch("SPORTS_FORWARD_KNOWN", _S, "Forecast run: a stored forecast that did not change is confirmed at its own row, not looked up again."),
    Switch("SPORTS_FORWARD_FRAMES_ONCE", _S, "Forecast run: the NBA player history is read and prepared once per run."),
    Switch("SPORTS_SNAPSHOT_SHOWN", _S, "Forecast run: forecasts already in the last published file are taken from it."),
    Switch("SPORTS_BOARD_KEEP_1223", _S, "NBA / NFL board build: keeps which offers are current and each player's past games between builds."),
    Switch("SPORTS_BOARD_NEWEST_1223", _S, "NBA / NFL board build: starts again once when a newer PrizePicks or Underdog read came in meanwhile."),
    Switch("SPORTS_OFFERS_ONE_TX_1223", _S, "New lines and the lines the same read withdrew are stored in one step."),
    Switch("SPORTS_PREBUILT_ON_DEMAND", _S, "The slip pool of the old /sports page is built only while something asks for it."),
    Switch("SPORTS_EVENT_MARKS", _S, "Results and ledger: counts per settled game are kept, only new rows are read."),
    Switch("SPORTS_RESULTS_FPS_NEW", _S, "Results: only newly shown grades are read, not every one."),
    Switch("SPORTS_PROJ_PERIOD_1227", _BOTH, "NFL and NBA quarter and half lines: a projection from the player's full-game forecast. Stake 0U. nba or nfl = that league alone.",
           also=("nba", "nfl")),
    Switch("SPORTS_PROJ_TD_1227", _BOTH, "NFL anytime touchdown lines, full game and first half: a projection from the player's workload forecast. Stake 0U."),
    Switch("SPORTS_RESULTS_KEEP", _S, "Results: the public file stays while nothing it is made of changed (at most 3 hours)."),
    Switch("SPORTS_WITHOUT_KEPT", _S, "Sheets: who played and who was on which team is kept between builds, only new rows are read."),
    Switch("SPORTS_SCHED_TABLE", _S, "Jobs keep their due times over a restart instead of all starting again."),
    Switch("SPORTS_REPORT_TURN_0101", _S, "The model report gets its turn before it is three hours old."),
    Switch("SPORTS_VERIFY_RESUME_0101", _S, "The daily soccer and tennis archive check goes on where the last run stopped."),
    Switch("SPORTS_RESEARCH_TURNS_1231", _S, "Matchup files and role averages take turns in the import job, the longest waiting sport first; a failed build says why."),
    Switch("SPORTS_RESEARCH_STEPS_1231", _S, "Matchup files of college football, college basketball, hockey, baseball and Valorant are read over several passes and published only when complete."),
    Switch("SPORTS_AUDIT1215_ROSTER", _S, "A team whose roster read failed keeps its last saved roster.", RENDER, "offers"),
    Switch("SPORTS_AUDIT1215_PP_COMPLETE", _S, "PrizePicks lines are removed only after a complete read.", RENDER, "offers"),
    Switch("SPORTS_UD_COMPLETE_1215", _S, "Underdog lines are removed only after a complete read.", RENDER, "offers"),
    Switch("SPORTS_AUDIT1215_FOTMOB_PENDING", _S, "Soccer: retries FotMob games that are not ready yet.", RENDER, "offers"),
    Switch("SPORTS_AUDIT1215_QUOTE_SEEN", _S, "A price seen again after a forecast is judged by when it was first seen.", RENDER, "offers"),
)

# Switches that are OFF until the owner sets them to exactly "1" in Render. No service sets them at start (rows, names and apply never see
# them), so tests that turn every default on leave them off. Listed here so that the admin read shows whether they are on.
OWNER_ONLY = (
    Switch("SCOUT_APPLE_TESTERS", _W, "Purchases of Apple's test store (App Review, TestFlight) open the live product; needs SCOUT_APPLE_IAP=1 "
           "(apple_purchase.py).", value=""),
    Switch("SCOUT_KALSHI_STD_1230", _W, "A Kalshi contract at a number no other app or sportsbook uses shows its chance without a letter: letters change.", value=""),
    Switch("SCOUT_KALSHI_NEWEST_1230", _W, "Kalshi contracts are checked strictly and boards and cards show their newest reading: letters on cards can change.", value=""),
    Switch("SPORTS_KALSHI_FEED_GRADES", _S, "Kalshi's live prices also enter the prices behind NBA and NFL letters: letters can change.", value=""),
)


def rows(process=None, when=None, group=None):
    if process is not None and process not in PROCESSES:
        raise ValueError(process)
    return [s for s in SWITCHES if (process is None or process in s.used_by) and (when is None or s.when == when)
            and (group is None or s.group == group)]


def names(process=None, when=None, group=None):
    return tuple(s.name for s in rows(process, when, group))


def apply(process, env=None, when=None, group=None):
    """Set this service's defaults on env. A value already there always wins."""
    env = os.environ if env is None else env
    on_render = env.get("RENDER", "").strip().lower() == "true"
    for s in rows(process, when, group):
        if s.when == START or on_render:
            env.setdefault(s.name, s.value)


def unless_off(name, env=None):
    """For a switch whose code default is ON: only 0, false, off or no turns it off. One rule for every reader, on both services."""
    env = os.environ if env is None else env
    return (env.get(name) or "").strip().lower() not in _OFF


# Read-only diagnostics. These switches are deliberately absent from SWITCHES
# so apply() can never enable a candidate or edit an operator's setting.
ASTRA_OPT_IN = (
    "SPORTS_CHANCE_CAP", "SPORTS_ESPN_FEATURES", "SPORTS_SOCCER_FIT", "SPORTS_TENNIS_SIM",
    "SPORTS_GAMEDAY_DISPERSION", "SPORTS_MARKET_BIAS_LOG", "SPORTS_AUTO_PIPELINE",
    "SPORTS_UNLOCK_ALL_PROPS", "SPORTS_EDGE_SIGNALS", "SPORTS_CORRELATION_ENGINE",
    "SPORTS_UNIVERSAL_PROJECTOR",
)


def effective(process, env=None):
    """The admin read: this service's switches as on / off. Never the text of a value."""
    env = os.environ if env is None else env
    return {"service": process, "commit": env.get("RENDER_GIT_COMMIT", "")[:40],
            **({"astra": {n: env.get(n, "").strip().lower() in _ON for n in ASTRA_OPT_IN}}
               if process == SPORTS else {}),
            "switches": [{"name": s.name, "on": env.get(s.name, "").strip().lower() in (*_ON, s.value, *s.also), "what": s.what} for s in rows(process)]
            + [{"name": s.name, "on": env.get(s.name) == "1", "what": s.what} for s in OWNER_ONLY if process in s.used_by]}

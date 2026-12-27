"""SCOUT_GENIE: payload-grounded questions about one research line, behind its own flag (default off, owner switches it on).

The drawer's "Ask the Genie" tab sends one question about the line it shows. The answer is composed only from that line's /line
payload (the same shared, single-flight copy the drawer reads): saved projection, saved chance, grade and stake reason, L10 tally,
head-to-head, other books, market prices, line move, saved stats and start time. Every sentence is this module's own fixed code: nothing
here calls a model (genie_ai.py can only tell workspace_api.post_genie which of TOPICS a question is about), nothing is a new prediction
and nothing is written to any forecast or grade. No sentence is said twice in one answer. Every number in an answer is then checked against the numbers in the payload; a sentence carrying a
number the payload does not hold is removed before the answer leaves the server (`removed_numbers` counts them).

Daily cap: the sports assistant's quota pattern (sports/api_assist.py + sports/assistant/runs.py _reserve), copied here because
CS2 never imports sports: one SQLite row per (member, UTC day), reserved with one conditional UPDATE so two presses cannot both take
the last question. Only an answered question counts; an unmatched question or a refused request costs nothing.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

QUESTION_MAX = 300
DAILY_DEFAULT = 25
PER_MIN = 10
KEEP_DAYS = 7

_NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
_DB = {"path": None, "con": None, "pruned": None}
_DB_LOCK = threading.Lock()


def enabled():
    return os.environ.get("SCOUT_GENIE") == "1"


def daily_limit():
    try:
        v = int(os.environ.get("SCOUT_GENIE_DAILY") or DAILY_DEFAULT)
    except ValueError:
        v = DAILY_DEFAULT
    return max(1, min(v, 500))


def utc_day(now=None):
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


# ------------------------------------------------------------------------------------------------------------------ quota

def _con(data_dir):
    p = str(Path(data_dir) / "genie.db")
    if _DB["con"] is None or _DB["path"] != p:
        if _DB["con"] is not None:
            _DB["con"].close()
        con = sqlite3.connect(p, timeout=2.0, check_same_thread=False, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS quota (member TEXT NOT NULL, day TEXT NOT NULL, questions INTEGER NOT NULL DEFAULT 0, "
                    "PRIMARY KEY (member, day))")
        _DB.update(path=p, con=con, pruned=None)
    return _DB["con"]


def reset():
    with _DB_LOCK:
        if _DB["con"] is not None:
            _DB["con"].close()
        _DB.update(path=None, con=None, pruned=None)


def _doc(used, limit, day):
    return {"day": day, "questions_used": used, "questions_limit": limit, "remaining_questions": max(0, limit - used)}


def quota(data_dir, member, day=None):
    day, lim = day or utc_day(), daily_limit()
    with _DB_LOCK:
        r = _con(data_dir).execute("SELECT questions FROM quota WHERE member=? AND day=?", (member, day)).fetchone()
    return _doc(r[0] if r else 0, lim, day)


def reserve(data_dir, member, day=None):
    """(True, quota) when one question was taken from today's allowance, (False, quota) when none is left."""
    day, lim = day or utc_day(), daily_limit()
    with _DB_LOCK:
        con = _con(data_dir)
        if _DB["pruned"] != day:                     # old days are not needed: one bounded delete a day
            cut = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
            con.execute("DELETE FROM quota WHERE day < ?", (cut,))
            _DB["pruned"] = day
        con.execute("INSERT OR IGNORE INTO quota (member, day) VALUES (?, ?)", (member, day))
        ok = con.execute("UPDATE quota SET questions = questions + 1 WHERE member=? AND day=? AND questions < ?",
                         (member, day, lim)).rowcount == 1
        used = con.execute("SELECT questions FROM quota WHERE member=? AND day=?", (member, day)).fetchone()[0]
    return ok, _doc(used, lim, day)


# --------------------------------------------------------------------------------------------------------- number check

def _canon(v):
    return round(float(v), 4)


def allowed_numbers(doc):
    """Every number the payload holds, in the forms the drawer prints: as saved, to one decimal, and a chance as a percent."""
    out, stack = set(), [doc]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, (list, tuple)):
            stack.extend(x)
        elif isinstance(x, bool) or x is None:
            continue
        elif isinstance(x, (int, float)):
            out.add(_canon(x))
            out.add(_canon(abs(x)))                  # "-0.3" in a sentence is read as 0.3: _NUM_RE knows no signs
            out.add(_canon(abs(round(x, 1))))
            out.add(_canon(round(x, 1)))
            if 0 <= x <= 1:
                out.add(_canon(round(x * 100, 1)))
        elif isinstance(x, str):
            out.update(_canon(t) for t in _NUM_RE.findall(x))
    return out


def verify(sentences, allowed):
    """(kept sentences, removed count): a sentence goes when any number in it is not in the payload."""
    kept, removed = [], 0
    for s in sentences:
        if all(_canon(t) in allowed for t in _NUM_RE.findall(s)):
            kept.append(s)
        else:
            removed += 1
    return kept, removed


def once(sentences, where=""):
    """Each sentence said once in one answer. Two topics can end in the same reason, or name the same read with (`where`) and without the line."""
    out, seen = [], set()
    for s in sentences:
        parts = []
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])", s):
            k = part.replace(where or " on this line", "").replace(" on this line", "")
            if k not in seen:
                seen.add(k)
                parts.append(part)
        if parts:
            out.append(" ".join(parts))
    return out


# -------------------------------------------------------------------------------------------------------------- answers

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _pct(p):
    return f"{p * 100:.1f}%"


def _tenth(v):
    r = round(v, 1)
    return str(int(r)) if r == int(r) else str(r)


def _line(v):
    """A line as its app offers it: 2.25 stays 2.25, 3.0 is 3."""
    if not _num(v):
        return str(v)
    r = round(float(v), 4)
    return str(int(r)) if r == int(r) else str(r)


def _cap(s):
    return s[:1].upper() + s[1:] if s else s


def _sold(s):
    """The letter of a line sold only on the side Grader's model is against (grade_every.sold_letter; upgrade.js soldLetter): no pick."""
    return (s.get("offer_fact") or {}).get("actionable") is False and s.get("grade") == "D" and s.get("units") == 0 and s.get("side") in ("over", "under")


def _verdict(rec, side):
    """upgrade.js verdictText, word for word, so the Genie and the drawer name a pick the same way."""
    s = rec.get("scout") or {}
    sd = side or s.get("side")
    if s.get("reliability") and s.get("chance_withheld"):
        return "No pick · History only"
    f = s.get("offer_fact") or {}
    if _sold(s) and sd == s["side"]:             # os-l1: the letter of the only side offered (upgrade.js verdictText, the same words)
        return f"{s['grade']} {_cap(sd)}"
    if f.get("actionable") is False:             # os-3: no pick on this line (upgrade.js verdictText, the same words)
        return f.get("label") or f.get("text")
    if not sd:
        return "No lean"
    if s.get("side") and sd != s.get("side"):
        return f"Grader side is {_cap(s['side'])}"
    if s.get("chance_withheld") and s.get("grade"):
        # ecw-1 (soccer / tennis held line, PREREG_ADDENDUM_4 section 5): its Lean and the hold, never "Research estimate"
        h = (s.get("hold") or {}).get("short")
        return f"{s['grade']} {_cap(sd)}" + (f" · {h}" if h else "")
    if s.get("std") and s.get("hold"):           # std-1: "Graded at 6.5 · C" (upgrade.js verdictText, the same words)
        return s["hold"]["short"]
    if s.get("hold"):
        return f"Model estimate {_cap(sd)}"
    if s.get("line_chance"):                     # another book's line, read from the saved distribution: no letter
        return f"Grader's chance at this line: {_cap(sd)}"
    if s.get("grade"):
        return f"{s['grade']} {_cap(sd)}"
    return f"Lean {_cap(sd)}"


def _why(s):
    """The saved reason a line is held, as one sentence; "" when there is none. NFL / NBA reasons already end in "."."""
    h = s.get("hold")
    why = str(h.get("reason") or "").strip().rstrip(".").rstrip() if isinstance(h, dict) else ""
    return f"{why}." if why else ""


def _read(rec, side, where=""):
    """One sentence naming Grader's read. Asked about the other side: Grader's own side, said plainly."""
    s = rec.get("scout") or {}
    f = s.get("offer_fact") or {}
    if s.get("reliability") and s.get("chance_withheld"):
        return f"Grader has no pick{where}. " + (s.get("hold") or {}).get("reason", "")
    if _sold(s):                                 # os-l1: its letter first, then the same fact
        return f"Grader's read{where} is {s['grade']} {_cap(s['side'])}. {f.get('label') or f.get('text')}."
    if f.get("actionable") is False:             # os-3: a fact, never a pick ("Model: Under 88.2% · only Over offered")
        return f"Grader has no pick{where}: {f.get('label') or f.get('text')}."
    if s.get("side") and side and side != s.get("side"):
        return f"Grader's side{where} is {_cap(s['side'])}, not {_cap(side)}."
    if s.get("std") and s.get("hold") and side:
        return s["hold"]["reason"]
    if not s.get("side"):                        # never the side that was asked about, said back as Grader's
        return f"Grader has no side{where or ' on this line'}. {_why(s)}".rstrip()
    return f"Grader's read{where} is {_verdict(rec, side)}."


def _where(offer):
    return f" on {offer.get('platform_label') or offer.get('platform') or 'this book'} {_line(offer.get('line'))}"


def _offers(row, side):
    """Does this row's app offer this side of its line? None when the row does not say. A board row says {"offered": ...}, a sportsbook row
    has a price for each side it takes."""
    if side not in row:
        return None
    v = row[side]
    if isinstance(v, dict):
        return (v.get("offered") is True and v.get("status") in (None, "active", "open")
                and not any(v.get(k) for k in ("locked", "closed", "suspended", "stale")))
    return v not in (None, False)


def prior_only(scout):
    """A price-only or league baseline is not evidence for this player's forecast."""
    if (scout.get("ga") != "ga-1" or scout.get("model_version") != "ap-3" or
            scout.get("forecast_at") or scout.get("chance_withheld") or scout.get("hold")):
        return ""
    return {"payout": "The estimate comes from payout terms alone.",
            "usual": "The estimate uses the usual rate across lines in this sport."}.get(scout.get("ap"), "")


def _chance(rec, side):
    """The chance every surface prints: without the pushes on a record that says so (workspace_sports pb-2, upgrade.js printedChanceOf)."""
    s = rec.get("scout") or {}
    d = s.get("shown") or {}
    if d.get("basis") == "excl_push" and _num(d.get("p_push")):
        s = d
    return s.get("p_under") if side == "under" else s.get("p_over") if side == "over" else None


TOPICS = (
    ("pick", ("should", "take", "pick", "side", "lean", "play", "which way", "over or under")),
    ("projection", ("project", "expect", "predict", "forecast", "how many")),
    ("chance", ("chance", "probab", "likely", "percent", "%")),
    ("grade", ("grade", "stake", "unit", "why", "reason", "rating of the pick")),
    ("history", ("hit", "last 10", "l10", "history", "recent", "average", "avg", "past", "results", "form")),
    ("h2h", ("h2h", "head to head", "head-to-head", "against", "opponent", "meet", "matchup")),
    ("books", ("book", "elsewhere", "better line", "other line", "compare", "underdog", "prizepicks", "platform", "sources", "else offer", "else has", "pays")),
    ("market", ("market", "price", "implied", "odds", "vig", "margin")),
    ("move", ("move", "moved", "open", "bump", "changed")),
    ("stats", ("kpr", "rating", "adr", "kast", "headshot rate", "stat", "per round", "per map", "maps played", "context", "input")),
    ("start", ("when", "start", "time", "kick", "begin", "lock")),
    ("team", ()), ("match", ()), ("player_props", ()), ("board_top", ()),      # whole questions, never a word in one: _others
)
HELP = ("I answer from Grader's saved data: this line's projection, chance, grade, last 10 results, head-to-head, other books, "
        "market prices, line move, saved stats, start time, teammates, this match, this player's other props, or top board picks.")
SUGGESTIONS = ("What is the projection?", "How often did this line hit?", "Who's the best player on this team?", "Best props on the board?")


_BOARD_TOPIC_NAMES = frozenset(("team", "match", "player_props", "board_top"))

# ---- questions about other players, this game or a whole board. Each needs a word for the others or for "the best"; "in this game" alone
# is still about this line.
_BY_US = re.compile(r"\b(?:his|her|their|our|my) (team(?:mates?)?|own team)\b")
_NOT_HELD = re.compile(r"\b(?:injur\w*|hurt|line-?ups?|starting|worst|bench(?:ed)?|(?<!stand )(?<!stands )out(?! there)|inactive|questionable|who starts)\b")
_OTHERS = re.compile(r"\b(?:who|which|any|anyone|players?|teammates?|roster|team)\b")
_LINE_ASK = re.compile(r"\b(?:better|best|easier|higher|lower) (?:(?:over|under|prop|main) )?(?:lines?|price|odds|number|app|book|sportsbook|place|time|way|side)\b|\blines? for (?:this|it)\b|\bpays?\b|\boffers? (?:this|it)\b|\b(?:has|have|got) it\b|^should i (?:take|bet|play) (?:the )?(?:best )?(?:over|under)\b|\b(?:here|which (?:side|way)|this (?:line|prop|player|card|one|pick))\b")
# the highest line, or the app with the best over: this prop's, unless somebody else, a game or a board is named beside it
_WHERE = re.compile(r"\b(?:highest|lowest|top) (?:(?:over|under|prop|main) )?(?:lines?|price|odds)\b|\b(?:highest|lowest) (?:over|under)$|\bit (?:lower|higher)\b"
                    r"|\b(?:which|what) (?:book|app|site|sportsbook|platform)s? (?:has|have|gives|got|offers?|is)\b|^where (?:can|do|should|could) i (?:get|find|take|bet|play)\b(?=.*\b(?:over|under|line|this|it)\b)")
_WIDER = re.compile(r"\b(?:boards?|props|picks|plays|bets|players?|teammates?|scorers?|team|game|match|match-?up)\b|\bwho has the\b")
_THIS_ONE = re.compile(r"^(?:is|are|was|will|does|do|did|should|can|could|would) (?:this|it|that|he|she|they|(?:the )?(?:over|under))\b|\b(?:over or (?:the )?under|under or (?:the )?over)\b|^which (?:one )?is\b|\b(?:he|she|him|his|her)\b|\b(?:this|it) (?:is )?(?:a|the|one of)\b")
_SOMEBODY = re.compile(r"\b(?:who(?:'s)?|teammates?|else|besides)\b")
_NOUN = r"(?:props?|picks?|plays?|bets?|overs?|unders?|graded)"
_BEST = r"(?:best|top|highest|strongest|better|leading|safest)"
_RANKED = re.compile(rf"\b{_BEST}\b(?: [\w'+/-]+){{0,6}}? (?:{_NOUN}|players?|performers?|scorers?|fraggers?|rebounders?|projections?|projected|grades?|chances?)\b"
                     rf"|\b(?:who(?:'s)?|which|what)\b.*\b(?:{_BEST}|leads?|most|star)\b|\b(?:highest|lowest|top) lines?\b|\belse\b|\bother (?:players?|props?|picks?)\b|\b(?:best|top) (?:on|in|from)\b|\bstar\b|\bteammates?\b")
_TOP = re.compile(rf"\b{_BEST}\b(?: (?!to\b|place\b|on\b)[\w'+/&-]+){{0,6}}? {_NOUN}\b")
_WIDE = r"(?:on (?:the|all) boards?|across the board|all (?:the )?sports|every sport|overall|tonight|today|right now|slate|in the league)"
_TOP_WIDE = re.compile(rf"\b{_BEST}\b.*\b(?:grades?|chances?|players?|projections?|other)\b.*\b{_WIDE}\b|\b(?:best|top) {_WIDE}\b")
_OWN_TEAM = re.compile(r"\b(?:this|the|same) (?:team|roster|squad)\b|\bteammates?\b")
_OTHER_TEAM = re.compile(r"\b(?:other|opposing|opponents?'?s?|opposite|enemy|rival) (?:team|side|roster|squad)\b|\bopponent'?s?\b")
_GAME = re.compile(r"\b(?:this|the|tonight's|today's) (?:game|match|match-?up)\b|\bboth teams\b")
_MORE_PROPS = re.compile(r"\b(?:other|more|another|all|every)(?: of)?(?: (?:his|her|their|the|open))* (?:props?|stats|lines? for)\b|\bwhat else does\b|\b(?:his|her|this player'?s) (?:best|top) (?:props?|picks?)\b")


def _where_ask(q):
    return bool(_WHERE.search(q)) and not _WIDER.search(q)


_CHANCE_LIST = re.compile(r"\b(?:(?:best|top|highest|strongest|greatest|largest|better) (?:displayed |projected |model |win )?(?:chances?|probabilit(?:y|ies)|likelihood)|most likely (?:to (?:hit|clear|go|cash|win)|props?|picks?)|(?:rank|sort|order)(?:ed)? by (?:chance|probability))\b")
_EVIDENCE_LIST = re.compile(r"\b(?:strongest|best|most) (?:supporting )?(?:evidence|support|data)\b")
_BOARD_CUE = re.compile(r"^(?:so |and |ok |hey )?(?:who (?:do you like|would you (?:take|pick|play)|should i (?:take|play|pick))|"
                        r"what (?:do you like|would you (?:take|play|pick))|which (?:props?|picks?|plays?) (?:do you like|stand out)) "
                        r"(?:(?:on|in|for|from) )?(?:(?:this|the|that|other|opposing|opponent's) )?(?:team|roster|board|game|match|matchup|slate|today|tonight|tomorrow)(?: right now| tonight| today)?$")


def _others(question):
    """(a board topic, "own" / "other" team) of a question about more than this line; (None, None) for one about this line, and ("none", None)
    for one about players that no saved data answers (who is out, who starts)."""
    q = _BY_US.sub(r"this \1", _plain(question))
    if _NOT_HELD.search(q) and _OTHERS.search(q) and (_OWN_TEAM.search(q) or _OTHER_TEAM.search(q) or re.search(r"\b(?:who|which|any|anyone)\b", q)):
        return "none", None
    if _BOARD_CUE.fullmatch(q):
        if _OTHER_TEAM.search(q) or "other team" in q:
            return "team", "other"
        if re.search(r"\b(?:team|roster)\b", q):
            return "team", "own"
        return ("match", None) if _GAME.search(q) else ("board_top", None)
    if (_CHANCE_LIST.search(q) or _EVIDENCE_LIST.search(q)) and not _LINE_ASK.search(q) and not _names_somebody(q):
        if _OTHER_TEAM.search(q):
            return "team", "other"
        if _OWN_TEAM.search(q):
            return "team", "own"
        if _GAME.search(q) and _SOMEBODY.search(q):
            return "match", None
        if not _THIS_ONE.search(q) and re.search(r"\b(?:who|which|board|props|picks|plays|slate|tonight)\b", q):
            return "board_top", None
    more = _MORE_PROPS.search(q)
    if more and re.search(r"\b(?:he|she|they|his|her|this player'?s?)\b", q):
        return "player_props", None
    if _LINE_ASK.search(q) or _where_ask(q) or _THIS_ONE.search(q) and not _SOMEBODY.search(q):
        return None, None
    if more or _RANKED.search(q):
        if _OTHER_TEAM.search(q):
            return "team", "other"
        if _OWN_TEAM.search(q):
            return "team", "own"
        if _GAME.search(q):
            return "match", None
    if _TOP.search(q) or _TOP_WIDE.search(q) or more and re.search(rf"\b{_WIDE}\b", q) or _RANKED.search(q) and (re.search(rf"\b{_WIDE}\b", q) or _sport_of(q)):
        return ("none", None) if _names_somebody(q) else ("board_top", None)
    if more:
        return "player_props", None
    return ("none", None) if re.search(r"\bwho(?:'s)?\b.*\b(?:best|top) player\b", q) else (None, None)


# a sport by its name. "league" alone is the open card's; "football" on a soccer card is soccer
_SPORT_NAMES = (("cbb", r"(?:college|ncaa) (?:basketball|hoops)|ncaab|cbb"), ("cfb", r"(?:college|ncaa) football|ncaaf|cfb"), ("college", r"college|ncaa"),
                ("lol", r"league of legends|lol"), ("wnba", r"wnba"), ("nba", r"nba"), ("nfl", r"nfl"), ("soccer", r"soccer|premier league|epl|champions league|la liga|serie a|bundesliga|mls"),
                ("cs2", r"cs2|cs ?go|counter-? ?strike"), ("dota", r"dota(?: ?2)?"), ("tennis", r"tennis"), ("mlb", r"mlb|baseball"), ("nhl", r"nhl|hockey"),
                ("valorant", r"valorant"), ("cod", r"cod|call of duty"), ("football", r"football"), ("basketball", r"basketball|hoops"))
_SPORT_RX = tuple((code, re.compile(rf"\b(?:{rx})\b")) for code, rx in _SPORT_NAMES)
_BOTH_KINDS = {"college": (("cbb", "cfb"), {"nfl": "cfb"}, "cbb"), "football": (("soccer", "cfb"), {}, "nfl"), "basketball": (("cbb", "wnba"), {}, "nba")}
_APP_RX = tuple((pid, name, re.compile(rf"\b(?:{rx})\b")) for pid, name, rx in (
    ("prizepicks", "PrizePicks", r"prize ?picks|pp"), ("underdog", "Underdog", r"underdog|ud"), ("fanduel", "FanDuel", r"fan ?duel|fd"), ("draftkings", "DraftKings", r"draft ?kings|dk"),
    ("betmgm", "BetMGM", r"bet ?mgm|mgm"), ("caesars", "Caesars", r"caesars"), ("betrivers", "BetRivers", r"bet ?rivers"), ("bovada", "Bovada", r"bovada"), ("unibet", "Unibet", r"unibet"),
    ("polymarket", "Polymarket", r"polymarket"), ("kalshi", "Kalshi", r"kalshi"), ("novig", "Novig", r"novig"), ("sleeper", "Sleeper", r"sleeper"), ("dabble", "Dabble", r"dabble"),
    ("hotstreak", "HotStreak", r"hot ?streak"), ("splash", "Splash", r"splash(?: ?sports)?"), ("epick", "EPICK", r"epick")))
_DOER = {"rebounder": ("rebound",), "fragger": ("kill",), "passer": ("pass", "yard"), "rusher": ("rush", "yard"), "receiver": ("receive", "yard")}


def _sport_of(q, own=""):
    for code, rx in _SPORT_RX:
        if rx.search(q):
            mine, by, usual = _BOTH_KINDS.get(code, ((), {}, code))
            return own if own in mine else by.get(own, usual)
    return None


_ON_GOAL = re.compile(r"\bshots? on goals?\b")


def _named_stat(q, own=""):
    """(the stat a question names in its own words, its parts); ("", empty set) when it names none."""
    if own == "soccer":
        q = _ON_GOAL.sub("shots on target", q)
    q = re.sub(r"\b(?:3|three)[ -]point(?:ers?)?\b", "threes", re.sub(r"\b(?:all|the|both|other|across) boards\b", " ", q))
    said, parts = [], set()
    for w in _written(q).split():
        w = w.strip(",;:")
        if w in ("scorer", "scorers", "scores"):
            got = ("goal",) if own in ("soccer", "nhl") else ("point",) if own in ("nba", "wnba", "cbb") else ()
        else:
            got = _DOER.get(w) or _DOER.get(w[:-1]) or ((_STAT[w],) if w in _STAT and w != "three" else ())
        if got:
            parts.update(got)
            said.append(w if w in _STAT else " ".join({"point": "points", "goal": "goals", "rebound": "rebounds", "kill": "kills", "yard": "yards", "pass": "passing", "rush": "rushing", "receive": "receiving"}[x] for x in got))
    return " ".join({"fieldgoals": "field goals", "extrapoints": "extra points", "powerplaypoints": "power play points", "sog": "shots", "goalscorer": "goals", "goalscorers": "goals", "plusminus": "plus/minus"}.get(w, w) for w in dict.fromkeys(said)).replace("shots target", "shots on target"), frozenset(parts)


_PERIODS = ((re.compile(r"\b(?:(?:1st|first)[ -]half|1h)\b"), "first half"), (re.compile(r"\b(?:(?:2nd|second)[ -]half|2h)\b"), "second half"),
            (re.compile(r"\b(?:(?:1st|first)[ -]quarter|1q|q1)\b"), "first quarter"), (re.compile(r"\b(?:(?:2nd|second)[ -]quarter|2q|q2)\b"), "second quarter"),
            (re.compile(r"\b(?:(?:3rd|third)[ -]quarter|3q|q3)\b"), "third quarter"), (re.compile(r"\b(?:(?:4th|fourth)[ -]quarter|4q|q4)\b"), "fourth quarter"),
            (re.compile(r"\b(?:maps? )?1 ?[-+&] ?2\b|\bfirst two maps\b"), "maps 1-2"), (re.compile(r"\bmaps? 1 ?[-+&] ?3\b"), "maps 1-3"),
            (re.compile(r"\bmap 1\b|\b(?:first|1st) map\b"), "map 1"), (re.compile(r"\bmap 2\b|\b(?:second|2nd) map\b"), "map 2"), (re.compile(r"\bmap 3\b|\b(?:third|3rd) map\b"), "map 3"))
_WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def period_of(text):
    """The part of a game a question or a board's own words name ("1st half", "Maps 1-2"), one way of writing each; None = none named."""
    return next((name for rx, name in _PERIODS if rx.search((text or "").lower())), None)


def names_stat(parts, label):
    """Is `label` (a stat as a board prints it) the stat a question named? The whole stat, never a part of a combined one."""
    label = re.sub(r"\b(?:(?:on|in) )?maps? \d.*$|\bsolo\b", "", label.lower())          # "Kills on Maps 1+2" is Kills
    label = re.sub(r"\bdefensive (?=int)|(?<=ints) thrown|(?<=interceptions) thrown", "", label)
    own = {_STAT.get(w, w) for w in re.split(r"[^a-z0-9-]+", _written(label.replace("goalscorer", "goals")))
           if w and w not in ("made", "total", "player", "goalie", "outfield", "pitcher", "anytime", "attempted", "on", "to", "record", "a", "combo", "1h", "2h", "1q", "2q", "3q", "4q")}
    how = {"rush", "receive", "pass"}
    if parts and parts <= how | {"kick"}:           # "rushing props": every rushing stat
        return parts <= own
    return bool(parts) and parts <= own and own - parts <= (set() if parts & how else how)


def board_ask(question, sport=""):
    """What a question about a board, a game or a team names: {"sport", "all", "team", "stat", "parts", "side", "app", "tonight", "player"}."""
    q = _plain(question)
    q = re.sub(r"\b(?:best|highest) shot (?:at|of) (?:hitting|going|clearing)\b", "highest chance of hitting", q)
    rest, app = q, None
    for pid, name, rx in _APP_RX:
        if rx.search(rest) and not (sport == "nhl" and rx.search(rest).group() == "pp"):       # a power play
            rest, app = rx.sub(" ", rest), (pid, name)
            break
    side = {w[:-1] if w.endswith("s") else w for w in re.findall(r"\b(overs?|unders?)\b(?! (?:the|\d))", rest)}
    stat, parts = _named_stat(rest, sport)
    return {"sport": _sport_of(q, sport), "all": bool(re.search(r"\ball (?:the )?sports\b|\bevery sport\b|\bacross (?:the board|(?:all )?(?:the )?(?:sports|boards))\b|\ball boards\b", q)),
            "team": _others(question)[1] or "own", "stat": stat, "parts": parts, "side": _cap(side.pop()) if len(side) == 1 else None, "app": app,
            "period": period_of(rest),
            "tonight": bool(re.search(r"\b(?:tonight(?:'s)?|today(?:'s)?)\b", q)), "tomorrow": bool(re.search(r"\btomorrow(?:'s)?\b", q)), "weekday": next((i for i, d in enumerate(_WEEK) if d in q), None), "player": _wants_best_player(question)}


def _by_words(q):
    q = q.replace("anytime", "any")                  # a touchdown scorer, no start time
    return [name for name, words in TOPICS if any(w in q for w in words)]


def topics_of(question):
    q = " ".join(question.lower().replace("?", " ").split())
    if _PLAYER_QUALITY.fullmatch(_plain(question)):
        return ["stats", "history"]
    other, _ = _others(question)
    if other == "none":
        return []
    if not other:
        found = _by_words(q)
        return (["books"] + [t for t in found if t != "books"] if _where_ask(_plain(question)) and not set(found) & {"projection", "chance", "history", "h2h"} else found)[:3]
    # what else is asked ("the projection, and who is the best on this team"): the parts that are not about the others
    found = []
    for part in re.split(r"\band\b|[,;.](?= |$)", q):
        if not re.search(rf"\b(?:{_BEST}|{_NOUN}|who(?:'s)?|leads?|most|teammates?|board|team|game|match|other)\b", part) and not _named_stat(part)[0]:
            found += [t for t in _by_words(part) if t not in found]
    return found[:2] + [other]


# A plain question is known without help: precise patterns only, so what they do not know still goes the long way (genie_ai, then TOPICS).
# Every word of the question must be one of these: one word more ("if Smith is out", "not", "at home", "with", "team") may change what is asked.
_PLAIN = frozenset("""a an the this that it its it's is are was does do did has have had will would can what whats what's which how who when should
i me you he she they we him her them his their hes he's shes she's they're be been so ok hey please tell show give about for of on in to from
player prop pick play bet line lines number over under more less many much times time ever usually typically often
recent recently lately streak form LAST LINE VS ELSEWHERE
clear cleared clears hit hits cash cashed cashes cover covered covers went gone go going gonna get gets make makes take taking worth good safe
better best book app sportsbook there odds STAT price chance chances probability likely likelihood percent percentage percentages average averages averaged averaging avg
project projected projection projections forecast predict prediction predicted expected expect tonight today
grade graded grades letter stake unit units put side start starts begin tipoff tip-off kickoff kick-off h2h
move moved movement change changed opened since""".split())
_STAT = {w: root for root, ws in {"point": "points point pts", "rebound": "rebounds rebound rebs reb boards", "assist": "assists assist asts ast",
                                  "3": "threes three triples 3s 3pt 3-pt 3pm 3-pointers 3-pointer", "steal": "steals steal stls stl", "block": "blocks block blks blk", "turnover": "turnovers turnover",
                                  "kill": "kills kill", "headshot": "headshots headshot", "death": "deaths death", "reception": "receptions reception catches catch rec",
                                  "yard": "yards yard yds", "rush": "rushing rush", "receive": "receiving", "pass": "passing pass passes", "longest": "longest", "clearance": "clearances clearance", "dribble": "dribbles dribble",
                                  "fieldgoal": "fieldgoals", "extrapoint": "extrapoints", "powerplaypoint": "powerplaypoints", "kick": "kicking kicker kickers", "touchdown": "touchdowns touchdown tds td",
                                  "shot": "shots shot sog", "save": "saves save", "goal": "goals goal goalscorer goalscorers", "plusminus": "plusminus", "ace": "aces ace", "fantasy": "fantasy", "tackle": "tackles tackle", "target": "targets target", "attempt": "attempts attempt",
                                  "completion": "completions completion", "sack": "sacks sack", "strikeout": "strikeouts strikeout", "foul": "fouls foul",
                                  "interception": "interceptions interception ints int"}.items() for w in ws.split()}
# one name for the ways a stat is written, in a question and on the card alike
_WRITTEN = tuple((re.compile(rx), to) for rx, to in (
    (r"\b(?:field goals?|fgs?)\b", "fieldgoals"), (r"\b(?:extra points?|xps?|pats?(?= made))\b", "extrapoints"), (r"\b(?:power play(?: points?)?|ppp)\b", "powerplaypoints"),
    (r"\bplus[ /-]?minus\b", "plusminus"), (r"\bshots? on goals?\b", "shots"), (r"\bcarries\b", "rushing attempts"), (r"(?<=[a-z]) ?[+/&] ?(?=[a-z])", " "), (r"\bblocked shots?\b", "blocks"), (r"\bpra\b", "points rebounds assists"), (r"\bfantasy (?:score|points?|pts)\b", "fantasy"),
    (r"(?<![\w.])(?:3[ -]?ptm?|3pm|3[ -]?pointers?|threes|3s)(?: made)?(?![\w-])", "threes"), (r"\brec (?=(?:yards?|yds?|tds?|touchdowns?|targets?)\b)", "receiving ")))
_COUNT = {"five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100, "a hundred": 100, "one hundred": 100}
# "go past 60" and "past 60 yards" are about an amount, not about sixty games
_PAST = "".join(rf"(?<!\b{w} )" for w in ("go", "goes", "went", "gone", "going", "get", "gets", "got", "getting")) + rf"past(?! \d+ (?:{'|'.join(map(re.escape, _STAT))})\b)"
_LAST = re.compile(rf"\b(?:over |in |for |from )?(?:(?:the|his|her|their) )?(?:(?:last|{_PAST}) (few|\d+|{'|'.join(_COUNT)})(?: (?:games?|maps?|match(?:es)?|results?))?|l(\d+)|(?:recent|past) (?:games|maps|matches|results|form)|hit history|over time)(?= |$)")
_ELSE = re.compile(r"\b(?:elsewhere|anywhere else|(?:on |at |from )?(?:any )?other (?:books?|sportsbooks?|lines?|apps?))\b")
_VS = re.compile(r"\b(?:against|vs|versus|faced) (them|(?:the )?[a-z0-9][a-z0-9'.-]*(?: [a-z0-9][a-z0-9'.-]*){0,3})$")
_H2H = re.compile(r"\b(?:h2h|head[ -]to[ -]head|match-?up)\b")
_SURE = tuple((name, re.compile(rx)) for name, rx in (
    ("h2h", r"\bVS\b"),
    ("chance", r"\b(chances?|probability|likely|likelihood|percent(age)?)\b|\b(will|gonna|going to|can)\b.*\b(hit|clear|cash|cover|go (over|under|LINE))\b"),
    ("projection", r"\b(project(ion|ions|ed)?|forecast|predict(ion|ed)?|expect(ed)?)\b|\bhow many\b.*\b(will|tonight|today)\b"),
    ("history", r"\b(clear(ed|s)?|hits?|cash(ed|es)|covered|went|gone|how often|LAST|recent(ly)?|lately|streak|average[sd]?|avg)\b"),
    ("books", r"\bELSEWHERE\b|\bbetter (line|price|odds|number)\b|\bbest (line|price|odds|book|number)\b|\bwhich (book|app)\b"),
    ("grade", r"\b(grade[ds]?|stake|units?)\b|\bhow much should\b"),
    ("move", r"\bline (move|moved|movement|change|changed)\b|\b(moved|opened) (at|from)\b"),
    ("start", r"\bwhat time\b|\bwhen (does|is|do|will) (it|the|this|he|she|they)\b.*\b(start|starts|begin|play|game|match|tip-?off|kick-?off)\b"),
    ("pick", r"\bshould i (take|bet|play|pick|go)\b|\b(good|safe) (pick|play|bet)\b|\bworth (it|taking|a)\b|\bwhich side\b|\bover or under\b"),
))


def asked_last(question):
    """The number of results a question names ("last 5", "l20", "past 60 games"), else None."""
    m = _LAST.search(_plain(question))
    n = (m.group(1) or m.group(2)) if m else None
    n = _COUNT.get(n) or (int(n) if n and n.isdigit() else None)
    return n if n and n >= 2 else None


# "what is a unit" asks for the word itself. "How many units", "why 1 unit" and "the units" are about this pick's stake.
# A "u" alone is how many people write "you" ("what do u mean"): it is a unit only after a number or an article.
_ONE = r"(?:an?|one|\d+(?:\.\d+)?) ?"
_A_UNIT = rf"(?:(?:{_ONE})?(?:bet(?:ting)? )?units?|{_ONE}u)"
_UNIT = re.compile(rf"(?:(?:so|ok|hey|please|and|can|could|you|tell me|explain|i|dont|don't|know) )*(?:what(?:'?s| is| are)? (?:exactly )?(?:meant by )?{_A_UNIT}(?: (?:bet|play|stake))?(?: (?:mean|means|worth|is|are|exactly))*"
                   rf"|what (?:does|do|did) (?:{_A_UNIT}|the (?:units?|u)) (?:mean|stand for)|what (?:does|do|did) (?:you|u|they|it|this|grader) mean by {_A_UNIT}"
                   rf"|how (?:much|big|large) is {_A_UNIT}(?: worth)?|how (?:does|do) {_A_UNIT} work|(?:explain|define) {_A_UNIT}(?: to me)?"
                   rf"|(?:the )?meaning of {_A_UNIT}|units? (?:meaning|definition))(?: (?:here|on here|in betting))?")
_PLAYER_QUALITY = re.compile(
    r"(?:(?:so|ok|hey|please|tell me) )*(?:"
    r"how good (?:is|are) (?:he|she|they|(?:this|the) player)"
    r"|(?:is (?:he|she|(?:this|the) player)|are they) (?:any )?good"
    r"|how(?:'s| is| has| have| does| do) (?:he|she|they|(?:this|the) player) (?:been )?play(?:ing)?"
    r")"
)


def _plain(question):
    return " ".join(re.sub(r"[?!.,]+(?= |$)", " ", question.lower().replace("\u2019", "'")).split())


def _written(s):
    for rx, to in _WRITTEN:
        s = rx.sub(to, s)
    return s


def _own_name(q, stat):
    """This card's own stat, named as the board prints it ("Shots On Target", "INT", "Rush Attempts"), is this card's: the word STAT."""
    parts = re.findall(r"[a-z0-9]+", stat.lower())
    if all(w in _STAT for w in re.split(r"[^a-z0-9-]+", _written(stat.lower())) if w):
        return q                                     # every word of it is known already
    if len(parts) == 1 and parts[0] in _PLAIN:       # "will this hit" on a Hits card is no stat, "the projection for hits" is
        return re.sub(rf"\b(for|of|in|on) {parts[0]}\b", r"\1 STAT", q)
    return re.sub(r"(?<![\w.])" + r"[ +/&().-]*".join(re.escape(re.sub("s$", "", w) or w) + "s?" for w in parts) + r"\)?(?![\w-])", "STAT", q)


def _of_card(words, stat):
    """Do the stats a question names belong to this card? All of a combined stat, or "yards" on Rushing Yards."""
    named = {_STAT[w] for w in words if w in _STAT}
    if not named:
        return True
    label = [w for w in re.split(r"[^a-z0-9-]+", _written(stat.lower())) if w and w not in ("made", "total", "player", "goalie", "outfield", "pitcher", "anytime")]
    own, how = {_STAT.get(w, w) for w in label}, {"rush", "receive", "pass"}
    return named <= own and own - named <= (set() if named & how else how)           # "receiving yards" is not Rush+Rec Yards


def _team_words(sport, opponent):
    names = f"{opponent or ''}"
    if sport in ("nba", "nfl"):
        import book_providers
        names += " " + " ".join(k for k, v in (book_providers.DABBLE_TEAM_CODES.get(sport) or {}).items() if v == opponent)
    return {w for w in re.split(r"[^a-z0-9'.-]+", names.lower()) if w}


# the words a plain question about others may hold beside _PLAIN, _STAT and the names of sports and apps
_PLAIN_OTHERS = frozenset("""who's scorer scorers props picks plays bets overs unders players teammate teammates team game match matchup board boards graded highest strongest top most leads other
opposing opponent all sports league right now else across well roster 2 3 4 5 10 any from three five ten tomorrow tomorrow's first second third fourth 1st 2nd 3rd 4th half quarter 1h 2h 1q 2q 3q 4q q1 q2 q3 q4 map maps anytime monday tuesday wednesday thursday friday saturday sunday""".split())
# a list of the whole board does not answer "the best prop for Luka Doncic": somebody or some team is named that no rule here looks up
_FOR_WHOM = re.compile(r"\b(?:for|on|in|from|by|of|against|vs) (?:the |a )?([a-z0-9][\w'.-]*)")
_NOBODY = frozenset(_WEEK) | {d + "'s" for d in _WEEK} | frozenset("""value beginners both grader everyone us my slate day night games all-sports sport apps app books book lineup slip parlay moment today's tonight's week weekend 1 6 flex power card far here there every each""".split())


def _names_somebody(q):
    for *_, rx in _SPORT_RX + _APP_RX:
        q = rx.sub(" the board ", q)
    return any(w not in _PLAIN and w not in _PLAIN_OTHERS and w not in _STAT and w not in _NOBODY and w not in _DOER and w[:-1] not in _DOER for w in _FOR_WHOM.findall(_written(q)))


def sure(question, stat="", line=None, sport="", opponent=""):
    """(topics, side or None) for a question these rules know in full, else None (the caller may ask Google, or use topics_of).
    stat, line, sport, opponent: this card's own; a question about another stat, number or team is not about this card.
    "Cleared the line" is always the Over; more is the Over and less the Under; "over the last ten" names no side."""
    q = _plain(question)
    if _UNIT.fullmatch(q):
        return ["unit"], None
    if _PLAYER_QUALITY.fullmatch(q):
        return ["stats", "history"], None
    other = _others(question)[0]
    if other:
        if (_BOARD_CUE.fullmatch(_BY_US.sub(r"this \1", q))
                or (_CHANCE_LIST.search(q) or _EVIDENCE_LIST.search(q)) and topics_of(question) == [other]
                and all(w in _PLAIN or w in _PLAIN_OTHERS or w in _STAT or w in
                        ("evidence", "probability", "displayed", "supporting", "support", "model", "data", "likely", "hit")
                        for w in _written(q).split())):
            return [other], None
        left = q
        for *_, rx in _SPORT_RX + _APP_RX:
            left = rx.sub(" ", left)
        known = other != "none" and topics_of(question) == [other] and all(w in _PLAIN or w in _PLAIN_OTHERS or w in _STAT for w in _written(left).split())
        return ([other], None) if known else None
    q = _written(_own_name(_ON_GOAL.sub("shots on target", q) if sport == "soccer" else q, stat))
    m = _VS.search(q)
    if m:
        if m.group(1) != "them" and not set(m.group(1).split()) - {"the"} <= _team_words(sport, opponent):
            return None
        q = _VS.sub("VS", q)
    q = _H2H.sub("VS", q)                            # after the name was checked: "h2h vs alcaraz" is not about tonight's opponent
    q = _ELSE.sub("ELSEWHERE", _LAST.sub(" LAST", q))
    if _num(line):
        q = re.sub(rf"(?<![\w.]){re.escape(_line(line))}(?![\w.])", "LINE", q)
    q = re.sub(r"\b(when|what time)\b(.*) (game|match)\b", r"\1\2", q)
    q = re.sub(r"\btip off\b", "tipoff", re.sub(r"\bkick off\b", "kickoff", q))
    words = q.split()
    words = [w for i, w in enumerate(words) if w != "and" or not (0 < i < len(words) - 1 and words[i - 1] in _STAT and words[i + 1] in _STAT)]      # "points and rebounds"
    if not words or any(w not in _PLAIN and w not in _STAT for w in words) or not _of_card(words, stat):
        return None
    if re.search(r"\b(likely|expected|expect|projected|predicted|going|gonna) (to )?(play|start|begin|get|make)\b(?!.*\b(kill|point|assist)s?\b)", q):
        return None                                  # will they play at all
    found = {name for name, rx in _SURE if rx.search(q)}
    if "how many" in q and "projection" in found and "times" not in words:                            # "how many will they hit": a number, not a chance
        found -= {"chance", "history"}
    if "they" in words and re.search(r"\bcover", q):   # a team covers
        return None
    if "when" in words and "start" not in found or "start" in found and {"line", "lines"} & set(words):
        return None
    if "h2h" in found or "chance" in found:          # "how often did it hit against them", "will it hit": not the last ten results
        if "LAST" in words:
            return None
        found.discard("history")
    if found == {"h2h", "chance"}:                   # tonight's opponent, named in a question about the chance
        found = {"chance"}
    if found == {"grade", "pick"}:
        found = {"grade"}
    if len(found) != 1 or found == {"projection"} and ({"LAST", "was", "did", "had"} & set(words)):
        return None
    said = {w for w in words if w in ("over", "under")}
    if not said:                                     # "more likely", "less often", "more units" compare; they name no side
        said = {"over" if w == "more" else "under" for w in re.findall(r"\b(more|less)\b(?! (?:likely|often|units?|on|times?)\b)", q)}
    side = said.pop() if len(said) == 1 else "over" if not said and re.search(r"\bclear(ed|s)?\b", q) else None
    return list(found), side


def _main_lines(rows, line, side):
    """One line per book: a book that lists a ladder has one main line, the one nearest to this card's among those that take the side; its
    other rungs are alternates. Of two equally near, the easier one, whatever order they came in."""
    by = {}
    for v in rows:
        key = (v[2] is False, abs(v[1] - line) if _num(line) else 0, -v[1] if side == "under" else v[1])
        if v[0] not in by or key < by[v[0]][0]:
            by[v[0]] = (key, v)
    return [v for _, v in by.values()]


def _other_books(doc):
    offer = (doc.get("record") or {}).get("offer") or {}
    mine = (offer.get("platform"), str(offer.get("offer_id")))
    mb = doc.get("market_books") or {}
    return ([b for b in (doc.get("books") or []) if (b.get("platform"), str(b.get("row_id"))) != mine]
            + [b for b in (mb.get("same") or []) + (mb.get("other") or []) if b.get("platform") != offer.get("platform")]
            + list(doc.get("extra_books") or []))


def _elsewhere(doc, side):
    """The rows this card's line is measured against. A standard line that takes the side is its own book's line: the 0.5 and 2.5 that
    Polymarket lists beside its 1.5 are other rungs, not a better line."""
    rec = doc.get("record") or {}
    offer = rec.get("offer") or {}
    kind = (rec.get("market") or {}).get("line_type") or offer.get("line_type")
    mine = kind in (None, "", "standard") and _offers(offer, side) is not False and offer.get("platform")
    return [b for b in _other_books(doc) if not mine or b.get("platform") != mine]


def _standard(rows, side):
    return [(b.get("platform_label") or b.get("platform"), b["line"], _offers(b, side)) for b in rows
            if _num(b.get("line")) and b.get("line_type") in (None, "standard") and (b.get("platform_label") or b.get("platform"))]


def _card(topic, doc, side, q):
    """The answer as the page draws it: {"big", "small", "rows": [[label, value]], "bars": [[value, "hit" = this side / "miss" / None = a push]], "when"}, or None
    = the sentences say it. The same payload and the same number check as the sentences."""
    rec = doc.get("record") or {}
    s, offer, mk = rec.get("scout") or {}, rec.get("offer") or {}, rec.get("market") or {}
    line, own, sd = offer.get("line"), s.get("side"), _cap(side or "")
    at = _line(line)
    odd = s.get("hold") or s.get("chance_withheld") or (s.get("offer_fact") or {}).get("actionable") is False
    if topic in ("pick", "grade", "chance") and (odd or not own or not s.get("grade")):
        return None
    if topic in ("pick", "grade"):
        p, rows = _chance(rec, own), []
        if _num(p):
            rows.append(["Chance", _pct(p)])
        if _num(s.get("projection")):
            rows.append(["Projection", _tenth(s["projection"])])
        if _num(s.get("units")):
            rows.append(["Stake", f"{_tenth(s['units'])}U"])
        return {"big": f"{s['grade']} {_cap(own)} {at}", "small": f"Grader’s side is the {_cap(own)}, not the {sd}" if side and side != own else "Grader’s pick", "rows": rows}
    if topic == "chance":
        p = _chance(rec, side)
        return {"big": _pct(p), "small": f"chance of {sd} {at}"} if _num(p) else None
    if topic == "projection":
        if not _num(s.get("projection")):
            return None
        return {"big": _tenth(s["projection"]), "small": f"projected {'' if (mk.get('period_label') or '').lower() == 'full game' else mk.get('period_label') or ''} {mk.get('stat_label') or ''}".replace("  ", " ").strip(), "rows": [["Line", at]]}
    if topic == "history":
        h = doc.get("history") or {}
        t = h.get("tally") or (rec.get("history") or {}).get("l10")
        if not t or not t.get("n") or not _num(line):
            return None
        out = {"big": f"{(t.get('under') if side == 'under' else t.get('over')) or 0} of {t['n']}", "small": f"latest results went {sd} {at}" + (f". {_few(t['n'], h['few'])}" if h.get("few") else ""),
               "rows": ([["Average", _tenth(h["avg"])]] if _num(h.get("avg")) else []) + ([["Pushed", str(t["push"])]] if t.get("push") else [])}
        vals = [g.get("value") for g in (h.get("series") or [])[:t["n"]] if isinstance(g, dict)]
        if len(vals) == t["n"] and all(map(_num, vals)) and sum(v > line for v in vals) == t.get("over") and sum(v < line for v in vals) == t.get("under"):
            out["bars"] = [[v, None if v == line else "hit" if (v < line if side == "under" else v > line) else "miss"] for v in reversed(vals)]     # oldest first, as the chart
        return out
    if topic == "h2h":
        hh = doc.get("h2h") or {}
        if not hh.get("opponent") or not hh.get("n"):
            return None
        return {"big": f"{(hh.get('under') if side == 'under' else hh.get('over')) or 0} of {hh['n']}", "small": f"went {sd} {at} against {hh['opponent']}",
                "rows": ([["Average", _tenth(hh["avg"])]] if _num(hh.get("avg")) else []) + ([["Pushed", str(hh["push"])]] if hh.get("push") else [])}
    if topic == "books":
        std = [v for v in _main_lines(_standard(_elsewhere(doc, side), side), line, side) if v[2]]
        if not std or not _num(line) or side not in ("over", "under"):
            return None
        std.sort(key=lambda v: v[1] if side == "over" else -v[1])
        lab, ln, _ = std[0]
        own_kind = (rec.get("market") or {}).get("line_type") or offer.get("line_type")
        if own_kind not in (None, "", "standard"):    # a goblin or demon is not measured against standard lines
            return None
        better = _offers(offer, side) is False or (ln < line if side == "over" else ln > line)
        return {"big": f"{sd} {_line(ln if better else line)}", "small": f"best {sd} line listed, on {lab}" if better else f"already the best {sd} line listed",
                "rows": [[v[0], _line(v[1])] for v in std[:5]]}
    if topic == "move" and offer.get("moved_from") is not None:
        return {"big": f"{_line(offer['moved_from'])} → {at}", "small": f"{offer.get('platform_label') or 'line'} since it opened"}
    if topic == "stats":
        rows = [[str(r["label"]), str(r["value"])] for r in _stat_rows(doc, q)]
        return {"rows": rows} if rows else None
    if topic == "start" and (rec.get("event") or {}).get("start_utc"):
        return {"when": rec["event"]["start_utc"], "small": rec["event"].get("label") or "Start time"}
    bc = _board_note(topic, doc) or doc.get("board_context") or {}
    if isinstance(bc, str):
        return None
    if topic in ("team", "match"):
        where = bc.get(topic) or ("this team" if topic == "team" else "this match")
        players, graded = bc.get(topic + "_players") or [], bc.get(topic + "_top") or []
        if _wants_best_player(q) and (players or bc.get("stat")):
            by, st = _measure(bc, topic, players), bc.get(topic + "_stat") or "this stat"
            if len(players) < 2 or not by:
                return None
            return {"big": str(players[0]["player"]), "small": f"Leads {where} in {by} {st}", "rows": [[str(r["player"]), _fmt_player_val(r)] for r in players[:5]], "ranked": True}
        if not graded:
            return None
        if bc.get("order") == "chance":
            return {"big": str(graded[0]["player"]), "small": f"Highest displayed chance among graded {_what(bc)} for {where}",
                    "rows": [[str(r["player"]), _fmt_board_val(r)] for r in graded[:4]], "ranked": True}
        return {"big": str(graded[0]["player"]), "small": f"Highest graded {_what(bc, one=True)} on {where}" if topic == "team" else f"Top graded {_what(bc, bare=True)}in {where}",
                "rows": [[str(r["player"]), _fmt_board_val(r)] for r in graded[:4]], "ranked": True}
    if topic == "player_props":
        rows = bc.get("player_other") or []
        if not rows:
            return None
        pname = (rec.get("player") or {}).get("name") or "This player"
        return {"big": pname, "small": "Other open props on the board",
                "rows": [[str(r["stat"]), _fmt_board_val(r, with_stat=False)] for r in rows[:5]]}
    if topic == "board_top":
        rows = bc.get("board_top") or []
        if not rows:
            return None
        scope = bc.get("board_scope") or "the board"
        multi = bool(bc.get("multi_sport"))
        title = f"Highest displayed chance among graded {_what(bc)} on {scope}" if bc.get("order") == "chance" else f"Top graded {_what(bc, bare=True)}on {scope}"
        return {"big": str(rows[0]["player"]), "small": title + (f" · {bc['board_day']}" if bc.get("board_day") else ""),
                "rows": [[f"{r['player']} ({r['sport']})" if multi and r.get("sport") else str(r["player"]), _fmt_board_val(r)] for r in rows[:4]], "ranked": True}
    return None


NOT_READ = "The board could not be read just now. Try again in a moment."


def _board_note(topic, doc):
    """What to say when a board topic has no answer to give: the board was not read, is not this member's, or the card has no one team."""
    if topic not in _BOARD_TOPIC_NAMES:
        return None
    bc = doc.get("board_context")
    return (bc.get("notes") or {}).get(topic) if bc else NOT_READ


def _what(bc, one=False, bare=False):
    """The props an answer lists, by what the question named: "props", "points Overs from Underdog". one: "prop"; bare: "" when nothing was named."""
    side, app = bc.get("side"), bc.get("app")
    noun = (side + ("" if one else "s")) if side else "prop" if one else "props"
    said = " ".join(x for x in (bc.get("stat"), noun, f"from {app}" if app else "") if x)
    return ("" if said == noun and not side else said + " ") if bare else said


def _measure(bc, topic, players):
    """What the players are ranked by, in words, or None: only a number every one of them has."""
    by = bc[topic + "_by"] if topic + "_by" in bc else next((k for k in ("projection", "avg") if players and all(_num(r.get(k)) for r in players)), None)
    return {"projection": "projected", "avg": "average"}.get(by)


def _wants_best_player(q):
    ql = _plain(q or "")
    if _CHANCE_LIST.search(ql) or _EVIDENCE_LIST.search(ql) or re.search(r"\b(?:props?|picks?|bets?|plays|overs?|unders?|grade[sd]?)\b", ql):
        return False
    return bool(re.search(rf"\b(?:best|top|strongest|leading) (?:[\w-]+ )?(?:players?|scorers?|performers?|\w+ers?)\b|\bstrongest\b|\bstar\b|\bleads?\b|\bmost\b|\bwho\b.*\bbest (?:on|in)\b|\b(?:highest|best|top) (?:[\w-]+ )?(?:proj\w*|average|avg)\b", ql))


def _fmt_player_val(r):
    parts = []
    if _num(r.get("projection")):
        parts.append(f"Proj {_tenth(r['projection'])}")
    if _num(r.get("avg")):
        parts.append(f"L10 {_tenth(r['avg'])}")
    if _num(r.get("line")):
        parts.append(f"Line {_line(r['line'])}")
    if r.get("grade") and r.get("side") and _num(r.get("chance")):
        parts.append(f"{r['grade']} {r['side']} {_pct(r['chance'])}")
    return " · ".join(parts)


def _fmt_board_val(r, with_stat=True):
    parts = []
    if r.get("grade"):
        parts.append(str(r["grade"]))
    side_line = " ".join(x for x in (r.get("side"), _line(r["line"]) if _num(r.get("line")) else "") if x)
    if side_line:
        parts.append(side_line)
    if with_stat and r.get("stat"):
        parts.append(str(r["stat"]))
    return " · ".join(x for x in (" ".join(parts), _pct(r["chance"]) if _num(r.get("chance")) else "", r.get("day") or "", r.get("restriction")) if x)


def _fmt_board_row(r):
    val = _fmt_board_val(r, with_stat=True)
    return f"{r['player']} ({val})" if val else str(r["player"])


def _stat_words(doc, q):
    """The saved stats the question names."""
    words = set(q.lower().replace("?", " ").split()) - {"per", "the", "of", "a", "last", "is", "on", "in", "out"}
    return [r for r in ((doc.get("context") or {}).get("rows") or []) if r.get("label") and r.get("value") is not None and words & set(str(r["label"]).lower().split())]


def _stat_rows(doc, q):
    named = _stat_words(doc, q)
    if named:
        return named[:6]
    rows = [r for r in ((doc.get("context") or {}).get("rows") or []) if r.get("label") and r.get("value") is not None]
    perf = [r for r in rows if r.get("group") not in ("Matchup", "Matchup research", "Line")]
    return (perf or rows)[:6]


def _cards(topics, doc, side, q, allowed):
    """A card for each topic, or its checked sentences where a card has nothing to add; [] when no topic has a card."""
    out = []
    for t in topics[:3]:
        c = _card(t, doc, side, q)
        if c and not verify([" ".join([str(c.get("big") or ""), str(c.get("small") or "")] + [f"{a} {b}" for a, b in c.get("rows") or []])], allowed)[1]:
            out.append(dict(c, topic=t))
        else:
            out.append({"topic": t, "say": verify(_say(t, doc, side, q), allowed)[0]})
    return out if any("say" not in c for c in out) else []


def _few(n, few):
    """Why the answer counts fewer results than the question named. Never "saved" where there are more than this answer can count."""
    if few == "latest":
        return f"Only the latest {'result is' if n == 1 else f'{n} results are'} counted in this answer."
    return f"Only {n} {'result is' if n == 1 else 'results are'} saved on this card."


def _more(h, n, most):
    """"latest" when the player may have more results than these n: the card's own count of matching games says so, or, without that count,
    the list is as long as it is ever sent (`most`). Else "all"."""
    saved = (h.get("matching") or {}).get("n")
    return "latest" if (saved > n if _num(saved) else n >= most) else "all"


def _window(doc, n):
    """The same payload with its past results cut to the newest n: "last 5" gets the last 5. With fewer on the card, all of them, and "few": the
    answer says how many it counts, and that these are all of them or the latest ones (the card is sent at most 20, the tally counts at most 10)."""
    h, line = doc.get("history") or {}, ((doc.get("record") or {}).get("offer") or {}).get("line")
    vals = [g.get("value") if isinstance(g, dict) else None for g in (h.get("series") or [])[:n or 0]]
    counted = (h.get("tally") or {}).get("n") or 0
    if not n or not vals or not all(map(_num, vals)) or not _num(line) or len(vals) < min(n, counted):      # without the results themselves the count stands as it was saved
        return dict(doc, history=dict(h, few=_more(h, counted, 10))) if n and 0 < counted < n else doc
    few, n = len(vals) < n and _more(h, len(vals), 20), len(vals)
    tally = {"n": n, "over": sum(v > line for v in vals), "under": sum(v < line for v in vals), "push": sum(v == line for v in vals)}
    return dict(doc, history=dict(h, tally=tally, avg=round(sum(vals) / n, 1), series=h["series"][:n], few=few))


# what a unit is, never how large one should be. No digits: they would have to be this line's
UNIT = ("A unit is a fixed share of the money someone has set aside for picks.",
        "Stakes are counted in units, so a stake reads the same whatever that amount is.")


def _say(topic, doc, side, q):
    rec = doc.get("record") or {}
    s, offer, mk, pl = rec.get("scout") or {}, rec.get("offer") or {}, rec.get("market") or {}, rec.get("player") or {}
    name, line, stat = pl.get("name") or "This player", offer.get("line"), f"{mk.get('period_label') or ''} {mk.get('stat_label') or ''}".strip()
    book = offer.get("platform_label") or offer.get("platform") or "this book"
    p, at = _chance(rec, side), _line(line)
    if topic == "unit":
        return list(UNIT)
    if topic == "pick":
        out = [_read(rec, side, _where(offer))]
        if _num(p):
            out.append(f"The saved chance for {_cap(side)} {at} is {_pct(p)}.")
        return out
    if topic == "projection":
        if not _num(s.get("projection")):
            return [f"No projection was saved for {name} {stat}."]
        return [f"{name} has a saved projection of {_tenth(s['projection'])} {stat} against a line of {at}."]
    if topic == "chance":
        if s.get("chance_withheld"):                   # cw-1204: the line is held and its chance is not shown
            why = _why(s)
            return ["Grader shows no chance on this line."] + ([why] if why else [])
        own = s.get("side")
        if not _num(p) and _num(_chance(rec, own)):    # CS2 saves the chance of Grader's side only
            return [f"Grader saved a chance for its own side only: {_cap(own)} {at} at {_pct(_chance(rec, own))}."]
        if not _num(p):
            return [f"No chance was saved for {_cap(side)} {at}."]
        out = [f"The saved chance for {_cap(side)} {at} is {_pct(p)}."]
        if _num(s.get("p_push")) and s["p_push"] > 0:
            shown = s.get("shown") or {}
            out.append(f"That leaves out pushes; the saved push chance is {_pct(shown['p_push'])}." if shown.get("basis") == "excl_push" and _num(shown.get("p_push"))
                       else f"The saved push chance is {_pct(s['p_push'])}; a push is not a win.")
        return out
    if topic == "grade":
        out = [_read(rec, side)]
        if _num(s.get("units")) and s.get("side") and not s.get("hold"):
            out.append(f"The stake on {_cap(s['side'])} is {_tenth(s['units'])}U.")
        if s.get("stake_reason"):
            out.append(str(s["stake_reason"]).rstrip(".") + ".")
        fc = doc.get("forecast") or {}
        if fc.get("model_version") or s.get("model_version"):
            out.append(f"Model {fc.get('model_version') or s.get('model_version')}.")
        return out
    if topic == "history":
        t = (doc.get("history") or {}).get("tally") or (rec.get("history") or {}).get("l10")
        if not t or not t.get("n"):
            return ["Past results at this line are not available."]
        hits = t.get("under") if side == "under" else t.get("over")
        out = [f"{hits} of the last {t['n']} results went {_cap(side)} {at}" + (f"; {t['push']} pushed." if t.get("push") else ".")]
        avg = (doc.get("history") or {}).get("avg")
        if _num(avg):
            out.append(f"The average over those results is {_tenth(avg)}.")
        if (doc.get("history") or {}).get("few"):
            out.append(_few(t["n"], doc["history"]["few"]))
        out.append("This is a past count, not a forecast.")
        return out
    if topic == "h2h":
        hh = doc.get("h2h")
        if not hh or not hh.get("opponent"):
            return ["No head-to-head data is saved for this line."]
        if not hh.get("n"):
            return [f"No past meetings with {hh['opponent']} are in this player's saved results."]
        out = [f"Against {hh['opponent']}: {hh.get('over')} of {hh['n']} went Over {at} and {hh.get('under')} of {hh['n']} went Under."]
        if _num(hh.get("avg")):
            out.append(f"The average in those meetings is {_tenth(hh['avg'])}.")
        return out
    if topic == "books":
        # site audit N9: every book that lists this player, stat and period - the board's books, the market books and the extra
        # books (Sleeper, Dabble; doc["extra_books"]) - each named once with its lines, then the easiest standard line for the side
        rows, by, seen = _other_books(doc), {}, set()
        for b in rows:
            lab, ln, lt = b.get("platform_label") or b.get("platform"), b.get("line"), b.get("line_type") or "standard"
            if not lab or not _num(ln) or (lab, ln, lt) in seen:
                continue
            seen.add((lab, ln, lt))
            by.setdefault(lab, []).append(_line(ln) + (f" ({lt})" if lt != "standard" else ""))
        if not by:
            return ["No other book lists this exact player, stat and period right now."]
        out = ["; ".join(f"{lab} lists {', '.join(v[:4])}" for lab, v in by.items()) + "."]
        far = _standard(_elsewhere(doc, side), side)
        std = _main_lines(far, line, side)
        if _num(line) and side in ("over", "under") and std:
            # only a line whose app takes the side asked about is named; a row that does not say which sides it has is neither named nor denied
            here = _offers(offer, side) is not False
            can = [v for v in std if v[2] and (not here or (v[1] < line if side == "over" else v[1] > line))]
            if can:
                lab, ln, _ = (min if side == "over" else max)(can, key=lambda v: v[1])
                out.append(f"The easiest {_cap(side)} line listed is {_line(ln)} on {lab}" + (f", against {at} on {book}." if here else "."))
            elif not here:
                out.append(f"{book} does not offer the {_cap(side)} on {at}.")
            elif not any(v[2] is None and (v[1] < line if side == "over" else v[1] > line) for v in std):
                rung = any(v[2] is not False and (v[1] < line if side == "over" else v[1] > line) for v in far)
                out.append(f"No other book's main line is easier for the {_cap(side)} than {at} on {book}." if rung
                           else f"No other book lists an easier {_cap(side)} line than {at} on {book}.")
        out.append("A different line or payout type is a different pick with its own forecast.")
        return out
    if topic == "market":
        m = doc.get("market") or {}
        if not m.get("available"):
            return [str(m.get("reason") or "No market prices are saved for this line.")]
        return [f"Market chance from {m.get('source')}: Over {_pct(m['p_over'])}, Under {_pct(m['p_under'])}."]
    if topic == "move":
        if offer.get("moved_from") is None:
            return [f"The {book} line has not moved from where it opened."]
        return [f"The {book} line moved from {_line(offer['moved_from'])} to {at}."]
    if topic == "stats":
        rows = _stat_rows(doc, q)
        return ["; ".join(f"{r['label']}: {r['value']}" for r in rows) + "."] if rows else ["No saved stats are on file for this line."]
    if topic == "start":
        ev = rec.get("event") or {}
        if not ev.get("start_utc"):
            return ["The start time is not saved for this line."]
        return [f"{ev.get('label') or 'The match'} starts at {ev['start_utc']} UTC."]
    bc = _board_note(topic, doc) or doc.get("board_context")
    if isinstance(bc, str):
        return [bc]
    if topic in ("team", "match"):
        where = bc.get(topic) or ("this team" if topic == "team" else "this match")
        players, rows = bc.get(topic + "_players") or [], bc.get(topic + "_top") or []
        if _wants_best_player(q) and (players or bc.get("stat")):
            st, by = bc.get(topic + "_stat") or "this stat", _measure(bc, topic, players)
            if not players:
                return [f"No open {bc['stat']} props for {where} are on the board right now."]
            one = [f"{r['player']} ({_fmt_player_val(r)})" if _fmt_player_val(r) else str(r["player"]) for r in players[:5]]
            if len(players) < 2:
                return [f"{one[0]} is the only player listed for {st} {'on' if topic == 'team' else 'in'} {where} right now."]
            if by:
                out = [f"{players[0]['player']} leads {where} in {by} {st} ({_fmt_player_val(players[0])}).", ("Teammates: " if topic == "team" else "Next: ") + "; ".join(one[1:]) + "."]
            else:
                out = [f"Listed for {st} {'on' if topic == 'team' else 'in'} {where}: " + "; ".join(one) + ".", "Not every player listed has a projection or an average, so they are not ranked."]
            if rows and rows[0].get("grade") != "D" and not (by and rows[0]["player"] == players[0]["player"]):
                out.append(f"Highest graded {_what(bc, one=True)} {'on' if topic == 'team' else 'in'} {where}: {_fmt_board_row(rows[0])}.")
            return out
        if not rows:
            return [f"No open graded {_what(bc)} for {where} are on the board right now."]
        if bc.get("order") == "chance":
            return [f"Highest displayed chance among graded {_what(bc)} for {where} goes to {_fmt_board_row(rows[0])}."]
        if topic == "team":
            return [f"Highest graded {_what(bc, one=True) + ' ' if _what(bc, bare=True) else ''}on {where} right now: {_fmt_board_row(rows[0])}."] + (
                [f"Also on {where}: " + "; ".join(_fmt_board_row(r) for r in rows[1:4]) + "."] if len(rows) > 1 else [])
        return [f"Top graded {_what(bc, bare=True)}in {where}: {_fmt_board_row(rows[0])}."] + (
            [f"Other graded {_what(bc)} in this match: " + "; ".join(_fmt_board_row(r) for r in rows[1:4]) + "."] if len(rows) > 1 else [])
    if topic == "player_props":
        rows = bc.get("player_other") or []
        if not rows:
            return [f"No other open props for {name} are on the board right now."]
        parts = [f"{r['stat']}: {_fmt_board_val(r, with_stat=False)}" for r in rows[:5]]
        return [f"Other open props for {name}: " + "; ".join(parts) + "."]
    if topic == "board_top":
        rows = bc.get("board_top") or []
        scope = bc.get("board_scope") or "the board"
        if not rows:
            return [f"No open graded {_what(bc)} are on {scope} right now."]
        day = bc.get("board_day")
        multi = bool(bc.get("multi_sport"))
        parts = [f"{r['player']} [{r['sport']}] ({_fmt_board_val(r)})" if multi and r.get("sport") else _fmt_board_row(r) for r in rows[:4]]
        return ([f"No graded {_what(bc)} on {scope} start {bc.get('board_asked') or 'tonight'}. The next games are on {day}."] if day else []) + [
            (f"Graded {_what(bc)} by displayed chance" if bc.get("order") == "chance" else f"Top graded {_what(bc)}")
            + f" on {scope}{f' for {day}' if day else ''}: " + "; ".join(parts) + "."]
    return []


# SCOUT_GENIE_PERSONA (default off): a light genie voice around the same checked sentences. Persona lines carry no numbers, so
# the number check, the payload-only rule and the daily cap are exactly as before; the answer sentences are unchanged.
PERSONA_INTRO = "🧞 Ask the Genie. I grant answers from Grader's saved board data only, never a made-up stat."
PERSONA_HELP = ("🧞 That wish is outside my lamp. I answer from Grader's saved data: this line's projection, chance, "
                "grade, recent results, head-to-head, other books, market prices, line move, saved stats, start time, "
                "teammates, this match, this player's other props, or top board picks.")
PERSONA_OPEN = {"pick": "🧞 Your wish: Grader's read on this line.", "projection": "🧞 The lamp shows the saved projection.",
                "chance": "🧞 Here is the saved chance, straight from the record.", "grade": "🧞 The grade, and why it was set.",
                "history": "🧞 I looked back through the saved results.", "h2h": "🧞 The head-to-head, from the saved meetings.",
                "books": "🧞 I checked the other books for you.", "market": "🧞 The market prices on file.",
                "move": "🧞 The line's travels so far.", "stats": "🧞 The saved stats, as recorded.",
                "start": "🧞 When the lamp says go.", "unit": "🧞 What the word means.",
                "team": "🧞 Here is who Grader rates highest on this team.",
                "match": "🧞 Here are the top graded props in this match.",
                "player_props": "🧞 Here are this player's other open props.",
                "board_top": "🧞 Here are the top graded props on the board."}


def persona_on():
    return os.environ.get("SCOUT_GENIE_PERSONA") == "1"


def answer(doc, question, side, topics=None):
    """{"sentences", "topics", "matched", "removed_numbers"}: composed from `doc` only and checked against it. `topics`: which of
    TOPICS to write about when the caller already knows (workspace_api.post_genie); None = the keyword rules, [] = the help text."""
    topics = ["unit"] if _UNIT.fullmatch(_plain(question)) else topics_of(question) if topics is None else list(topics)
    others, line = _others(question)[0], [t for t in topics if t not in _BOARD_TOPIC_NAMES]
    if others == "none" or others is None and line:      # who is out or starts is not in the saved data, and "when is this match" asks for
        topics = line                                    # no list - whoever sorted the question
    if "history" in topics:
        doc = _window(doc, asked_last(question))
    asked = topics
    if ("team" in topics or "match" in topics) and "board_top" in topics:
        ql = question.lower()
        if not any(w in ql for w in ("board", "all sports", "across", "tonight", "overall", "slate")):
            topics = [t for t in topics if t != "board_top"]
            asked = topics
    if len(topics) > 1 and "stats" in topics[1:] and not _stat_words(doc, question) and not re.search(r"\bstats?\b", question.lower()):     # trailing stats not asked for
        topics = [t for t in topics if t != "stats"]
    persona = persona_on()
    help_text = PERSONA_HELP if persona else HELP
    if not topics:
        return {"sentences": [help_text], "topics": [], "matched": False, "removed_numbers": 0, "suggestions": list(SUGGESTIONS)}
    said = []
    for t in topics:
        said.extend(_say(t, doc, side, question))
    allowed = allowed_numbers(doc)
    kept, removed = verify(said, allowed)
    kept = once(kept, _where((doc.get("record") or {}).get("offer") or {}))
    if not kept:                    # nothing survived the number check: the help text, free (no status line, no charge)
        return {"sentences": [help_text], "topics": topics, "matched": False, "removed_numbers": removed, "suggestions": list(SUGGESTIONS)}
    if all(_board_note(t, doc) for t in topics):         # nothing was read, so nothing was answered: free, and the page asks again
        return {"sentences": kept, "topics": asked, "matched": False, "removed_numbers": removed, "cards": [], "suggestions": list(SUGGESTIONS)}
    out = {"sentences": kept, "topics": asked, "matched": True, "removed_numbers": removed, "cards": _cards(topics, doc, side, question, allowed)}
    if persona:
        out["intro"] = PERSONA_OPEN.get(topics[0])
    return out

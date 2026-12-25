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


def _verdict(rec, side):
    """upgrade.js verdictText, word for word, so the Genie and the drawer name a pick the same way."""
    s = rec.get("scout") or {}
    sd = side or s.get("side")
    if s.get("reliability") and s.get("chance_withheld"):
        return "No pick · History only"
    f = s.get("offer_fact") or {}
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
    return v.get("offered") is True if isinstance(v, dict) else v not in (None, False)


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
    ("books", ("book", "elsewhere", "better line", "other line", "compare", "underdog", "prizepicks", "platform", "sources")),
    ("market", ("market", "price", "implied", "odds", "vig", "margin")),
    ("move", ("move", "moved", "open", "bump", "changed")),
    ("stats", ("kpr", "rating", "adr", "kast", "headshot rate", "stat", "per round", "per map", "maps played", "context", "input")),
    ("start", ("when", "start", "time", "kick", "begin", "lock")),
    ("team", ("best player", "top player", "on this team", "on the team", "teammate", "same team", "this roster", "other players", "who else on", "leads the team", "leads this team")),
    ("match", ("this match", "this game", "in this game", "in this match", "both teams", "who else plays")),
    ("player_props", ("other prop", "other stats", "what else does", "all props", "more props", "another prop", "other lines for")),
    ("board_top", ("best prop", "top prop", "best pick", "top pick", "best plays", "top plays", "on the board", "highest grade",
                   "best grade", "top grade", "best over", "best under", "best tonight", "across the board", "all sports")),
)
HELP = ("I answer from Grader's saved data: this line's projection, chance, grade, last 10 results, head-to-head, other books, "
        "market prices, line move, saved stats, start time, teammates, this match, this player's other props, or top board picks.")
SUGGESTIONS = ("What is the projection?", "How often did this line hit?", "Who's the best player on this team?", "Best props on the board?")


_BOARD_TOPIC_NAMES = frozenset(("team", "match", "player_props", "board_top"))
_PICK_NON_PLAY = ("should", "take", "pick", "side", "lean", "which way", "over or under")


def topics_of(question):
    q = " ".join(question.lower().replace("?", " ").split())
    found = [name for name, words in TOPICS if any(w in q for w in words)]
    # "player" / "plays" contains substring "play"; when a board-wide topic matched, drop a false "pick" hit
    if "pick" in found and (set(found) & _BOARD_TOPIC_NAMES):
        if not any(w in q for w in _PICK_NON_PLAY) and not re.search(r"\bplay\b", q):
            found = [n for n in found if n != "pick"]
    return found[:3]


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
                                  "yard": "yards yard yds", "rush": "rushing rush", "receive": "receiving", "pass": "passing pass", "touchdown": "touchdowns touchdown tds td",
                                  "shot": "shots shot", "save": "saves save", "goal": "goals goal", "ace": "aces ace", "fantasy": "fantasy", "tackle": "tackles tackle", "target": "targets target", "attempt": "attempts attempt",
                                  "completion": "completions completion", "sack": "sacks sack", "strikeout": "strikeouts strikeout", "foul": "fouls foul",
                                  "interception": "interceptions interception ints int"}.items() for w in ws.split()}
# one name for the ways a stat is written, in a question and on the card alike
_WRITTEN = tuple((re.compile(rx), to) for rx, to in (
    (r"(?<=[a-z]) ?[+/&] ?(?=[a-z])", " "), (r"\bblocked shots?\b", "blocks"), (r"\bpra\b", "points rebounds assists"), (r"\bfantasy (?:score|points?|pts)\b", "fantasy"),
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


_BOARD_SURE = (
    ("team", re.compile(r"^(?:who(?:'s| is) the )?(?:best|top|strongest) (?:player|prop|pick) on (?:the|this) team$|^(?:best|top) on (?:the|this) team$")),
    ("player_props", re.compile(r"^what (?:other|more) props? does (?:he|she|they) have$|^(?:his|her|their) other props$|^other props$")),
    ("board_top", re.compile(r"^(?:what are the )?(?:best|top) (?:props?|picks?) (?:on the board|tonight|on the board tonight)$|^(?:best|top) on the board$")),
    ("match", re.compile(r"^(?:who else plays well|best (?:play|pick|prop)) in (?:this|the) (?:match|game)$")),
)


def sure(question, stat="", line=None, sport="", opponent=""):
    """(topics, side or None) for a question these rules know in full, else None (the caller may ask Google, or use topics_of).
    stat, line, sport, opponent: this card's own; a question about another stat, number or team is not about this card.
    "Cleared the line" is always the Over; more is the Over and less the Under; "over the last ten" names no side."""
    q = _plain(question)
    if _UNIT.fullmatch(q):
        return ["unit"], None
    for b_topic, b_rx in _BOARD_SURE:
        if b_rx.fullmatch(q):
            return [b_topic], None
    q = _written(_own_name(q, stat))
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
    bc = doc.get("board_context") or {}
    if topic == "team":
        team_name = bc.get("team") or (rec.get("player") or {}).get("team") or "this team"
        players = bc.get("team_players") or []
        graded = bc.get("team_top") or []
        if _wants_best_player(q) and players:
            st = bc.get("team_stat") or ""
            metric = "projected " + st if any(_num(r.get("projection")) for r in players) else (st or "output")
            return {"big": str(players[0]["player"]), "small": f"Leads {team_name} in {metric}".strip(),
                    "rows": [[str(r["player"]), _fmt_player_val(r)] for r in players[:5]], "ranked": True}
        if not graded:
            return None
        return {"big": str(graded[0]["player"]), "small": f"Highest graded prop on {team_name}",
                "rows": [[str(r["player"]), _fmt_board_val(r)] for r in graded[:4]], "ranked": True}
    if topic == "match":
        rows = bc.get("match_top") or []
        if not rows:
            return None
        ev_name = bc.get("match") or (rec.get("event") or {}).get("label") or "this match"
        return {"big": str(rows[0]["player"]), "small": f"Top graded in {ev_name}",
                "rows": [[str(r["player"]), _fmt_board_val(r)] for r in rows[:4]], "ranked": True}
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
        return {"big": str(rows[0]["player"]), "small": f"Top graded on {scope}",
                "rows": [[f"{r['player']} ({r['sport']})" if multi and r.get("sport") else str(r["player"]), _fmt_board_val(r)] for r in rows[:4]], "ranked": True}
    return None


def _wants_best_player(q):
    ql = (q or "").lower()
    if any(w in ql for w in ("best prop", "best pick", "best bet", "highest grade", "best grade", "top grade")):
        return False
    return any(w in ql for w in ("best player", "top player", "strongest", "star", "leads ", "most ", "highest proj"))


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
    head = " ".join(parts)
    if _num(r.get("chance")):
        return f"{head} · {_pct(r['chance'])}" if head else _pct(r["chance"])
    return head


def _fmt_board_row(r):
    val = _fmt_board_val(r, with_stat=True)
    return f"{r['player']} ({val})" if val else str(r["player"])


def _stat_words(doc, q):
    """The saved stats the question names."""
    words = set(q.lower().replace("?", " ").split()) - {"per", "the", "of", "a", "last", "is", "on", "in", "out"}
    return [r for r in ((doc.get("context") or {}).get("rows") or []) if r.get("label") and r.get("value") is not None and words & set(str(r["label"]).lower().split())]


def _stat_rows(doc, q):
    return (_stat_words(doc, q) or [r for r in ((doc.get("context") or {}).get("rows") or []) if r.get("label") and r.get("value") is not None])[:6]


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
    bc = doc.get("board_context") or {}
    if topic == "team":
        team_name = bc.get("team") or pl.get("team") or "this team"
        players = bc.get("team_players") or []
        rows = bc.get("team_top") or []
        if _wants_best_player(q) and players:
            st = bc.get("team_stat") or stat or "output"
            lead = players[0]
            out = [f"{lead['player']} leads {team_name} in {st} ({_fmt_player_val(lead)})."]
            if len(players) > 1:
                out.append("Teammates: " + "; ".join(f"{r['player']} ({_fmt_player_val(r)})" for r in players[1:5]) + ".")
            if rows and rows[0]["player"] != lead["player"]:
                out.append(f"Highest graded prop on {team_name}: {_fmt_board_row(rows[0])}.")
            return out
        if not rows:
            return [f"No open graded props for {team_name} are on the board right now."]
        out = [f"Highest graded on {team_name} right now: {_fmt_board_row(rows[0])}."]
        if len(rows) > 1:
            out.append(f"Also on {team_name}: " + "; ".join(_fmt_board_row(r) for r in rows[1:4]) + ".")
        return out
    if topic == "match":
        rows = bc.get("match_top") or []
        ev_name = bc.get("match") or (rec.get("event") or {}).get("label") or "this match"
        if not rows:
            return [f"No open graded props for {ev_name} are on the board right now."]
        out = [f"Top graded in {ev_name}: {_fmt_board_row(rows[0])}."]
        if len(rows) > 1:
            out.append("Other graded props in this match: " + "; ".join(_fmt_board_row(r) for r in rows[1:4]) + ".")
        return out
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
            return [f"No open graded props are on {scope} right now."]
        multi = bool(bc.get("multi_sport"))
        parts = [f"{r['player']} [{r['sport']}] ({_fmt_board_val(r)})" if multi and r.get("sport") else _fmt_board_row(r) for r in rows[:4]]
        return [f"Top graded props on {scope}: " + "; ".join(parts) + "."]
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
    if "history" in topics:
        doc = _window(doc, asked_last(question))
    asked = topics
    if ("team" in topics or "match" in topics) and "board_top" in topics:
        ql = question.lower()
        if not any(w in ql for w in ("board", "all sports", "across", "tonight", "overall", "slate")):
            topics = [t for t in topics if t != "board_top"]
            asked = topics
    if len(topics) > 1 and "stats" in topics and not _stat_words(doc, question):     # the whole stat list was not asked for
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
    out = {"sentences": kept, "topics": asked, "matched": True, "removed_numbers": removed, "cards": _cards(topics, doc, side, question, allowed)}
    if persona:
        out["intro"] = PERSONA_OPEN.get(topics[0])
    return out

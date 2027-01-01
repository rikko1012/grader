"""Follow-up questions for the member's Ask tab.

Only the current question can go to the optional topic reader. A browser may return a
small set of choices from the last turn. They are hints, never evidence. Re-read the
authorized line, apply the same holds and number checks, and keep no transcript here.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime

import genie_conversation
import genie_scoring
import units_all
import workspace_genie as g

_SIDES = ("over", "under")
_BOARD = g._BOARD_TOPIC_NAMES
_APPS = g._APP_RX + (
    ("hardrockbet", "Hard Rock Bet", re.compile(r"\bhard ?rock(?: ?bet)?\b")),
    ("thunderpick", "Thunderpick", re.compile(r"\bthunder ?pick\b")),
    ("pointsbet_au", "PointsBet Australia", re.compile(r"\bpoints ?bet(?: au)?\b")),
)
_BOOK_ALIASES = {"unibet": "unibet_au", "kalshi_props": "kalshi"}
_BOOK_IDS = frozenset(_BOOK_ALIASES.get(pid, pid) for pid, _, _ in _APPS)
_BEST_PRICE = re.compile(r"\b(?:best|highest|better|top|most competitive) (?:available |listed |sportsbook )?(?:prices?|odds)\b")
_PRICE_WORDS = re.compile(r"\b(?:price|prices|odds|multiplier|ask price|paying|return|quote)\b")
_ALTERNATIVE = re.compile(r"\b(?:(?:best|better|most competitive) (?:other |alternative )?(?:sportsbook|book|app|option|alternative|line|number)s?|"
                          r"alternative (?:book|app|line)s?|where else|who else (?:has|offers|lists)|another book|which other (?:book|app))\b")
_SAME = re.compile(r"\b(?:(?:same|that|this|exact) (?:line|number)|at this (?:line|number))\b")
_FANTASY_SHORT = re.compile(r"^(?:(?:what(?:'s| is| are| about)|show me) )?(?:(?:his|her|their|this) )?fantasy(?: score| points?| prop)?$")
_MOVE = re.compile(r"\b(?:moved?|movement|bumped?|shifted?|steam(?:ed)?|line (?:change[ds]?|go|gone)|(?:old|previous|opening|original) (?:line|number))\b")
_MOVE_FOLLOW = re.compile(r"\b(?:caused (?:that|it|this)|behind (?:that|it|this)|got (?:easier|harder)|(?:easier|harder)(?: to (?:hit|clear))?|when was that|what changed|better or worse|what about before|affect (?:the |his |her |their )?(?:chance|odds|forecast))\b")
_GAPS = re.compile(r"^(?:so |and )?(?:what(?:'s| is| are|s)? (?:data (?:(?:is|are we|are you) )?|evidence (?:(?:is|are we|are you) )?|information (?:is )?|stats? (?:are )?|am i |are (?:we|you) |still )?missing"
                   r"(?: (?:here|on this (?:line|card|prop)|for this (?:line|player|pick)|from this (?:line|card)))?|"
                   r"what (?:else )?(?:do you need|don'?t (?:we|you) (?:know|have))|what are the gaps)$")

_SOURCES = {"multiplier": "Underdog pick multiplier", "scoring": "Grader scoring method", "grade": "Grader forecast", "pick": "Grader forecast", "chance": "Grader forecast", "projection": "Grader forecast",
            "history": "Recent results", "h2h": "Head-to-head", "stats": "Player stats", "market": "Market prices",
            "move": "Line history", "start": "Event schedule", "books": "Listed lines", "unit": "Grader guide",
            "team": "Team props", "match": "Match props", "board_top": "Open board", "player_props": "Open props"}
_FOLLOW = {"projection": ("How often did it hit?", "What’s the chance?"),
           "chance": ("What about the other side?", "How often did it hit?"),
           "history": ("What about the other side?", "Against this opponent?"),
           "h2h": ("What about the other side?", "How about recent games?"),
           "pick": ("Why that side?", "What could go wrong?"),
           "grade": ("What could go wrong?", "Is there a better line?"),
           "books": ("What about the other side?", "Did this line move?"),
           "move": ("Is there a better line?", "How often did it hit?"),
           "market": ("What’s Grader’s chance?", "Is there a better line?")}
_DEFAULT = ("What’s Grader’s pick?", "How often did it hit?")
_SAME_LINE = ("at this line", "on this line", "at that number")
_WHICH = "Do you want the chance for this game, or how often it hit in past games?"
_OTHER = re.compile(r"\b(?:the )?(?:other|opposite|reverse|flip) (?:side|way)\b|\b(?:flip|reverse) it\b")
_REASON = re.compile(r"\b(?:why|explain|reason(?:ing)?|convince me|talk me through|break (?:it|this|that)(?: one)? down|walk me through|case for|what makes|how come|back (?:that|it) up)\b")
_RISK = re.compile(r"\b(?:risks?|risky|concerns?|worries|worry|danger|catch|downside|red flags?|trap|scares?|case against|counter ?evidence|"
                   r"(?:argues|goes|cuts|counts) against|go wrong|could (?:sink|kill|ruin|break|miss)|talk me out|weakest (?:point|part))\b")
_COMPARE = re.compile(r"\b(?:over|more) (?:or|vs|versus|and|against) (?:the )?(?:under|less)\b|\b(?:under|less) (?:or|vs|versus|and|against) (?:the )?(?:over|more)\b|\bboth sides\b")
_LATEST = re.compile(r"\b(?:last|most recent|previous|latest) (?:game|match|result|outing|meeting|time(?: out| they (?:played|met))?)\b")
_GUARANTEE = re.compile(r"\b(?:guarantee\w*|sure ?thing|can't (?:lose|miss)|cant (?:lose|miss)|risk[ -]?free|free money|easy money|(?:a |the )?lock(?:ed in)?(?: or trap)?$|profit\w*|surefire|money back|win for sure|safe bet|bankroll|all in)\b|100\s*%")
_SPLITS = re.compile(r"\b(?:yesterday|at home|home games?|away games?|on the road|home vs away|(?:this|last|next) (?:season|year|month|week|weekend)|career|season (?:average|stats?|results)|since (?!it opened|open)|back.to.back|without|with (?:him|her)|in wins|in losses|when (?:he|she|they) (?:starts?|plays?)|in the playoffs?|minutes restriction|zone defense)\b")
_NEWS = re.compile(r"\b(?:injur\w*|hurt|line[ -]?ups?|inactive|questionable|ruled out|news|benched|suspended|illness|starting (?:today|tonight|lineup)|minutes limit|weather)\b|\b(?:will|is|are|does) (?:he|she|they) (?:\w+ to )?(?:play|start)(?:ing)?(?: today| tonight| this game| at all)?$")
_STAT = re.compile(r"\b(?:kpr|kast|adr|rating|hs%?|headshot rate|kill(?:s)? per (?:round|map)|maps played|minutes (?:per game|played)|usage(?: rate)?|time on ice)\b")
_MISS = re.compile(r"\b(?:fail(?:ed|s)? to|didn't|did not|hasn't|has not|not) (?:go (?:over|under)|hit|clear|cover|cash)|\b(?:miss(?:ed|es)?)\b")
_SHORT_NUMBER = {word: n for n, word in enumerate("zero one two three four five six seven eight nine ten".split())}
_PAST_WORDS = re.compile(r"\b(last|past) (one|two|three|four|six|seven|eight|nine)\b(?![- ](?:pt|pointer))")
_SIMPLER = re.compile(r"^(?:(?:could|can|would) you )?(?:why exactly|what do you mean by that|i(?:'m| am) confused(?: by that)?|"
                      r"i don'?t (?:understand|get it)(?: what does that mean)?|(?:make|keep) (?:this|it|that) simple|"
                      r"(?:say|explain|put) (?:this|it|that) (?:simply|in (?:plain english|simple terms))|simplify (?:it|that|this))$")
_EACH_GAME = re.compile(r"\b(?:game by game|match by match|each (?:game|match|result)|(?:show|list|see|give)(?: me)? (?:the |those |his |her |their )?(?:(?:last|past) \d+ )?(?:games|matches|results))\b")
_GAME_LIST = re.compile(r"\b(?:which|what) (?:games|matches|results) (?:did you|were|are|is|count|went|do you)|\b(?:game log|box scores?)\b")
_SOURCE = re.compile(r"\b(?:where (?:are|did|do|does|is) .*(?:from|come|numbers?|get|data|scores?|stats?)|what(?:'s| is) (?:the |your )?source|what(?:'s| is) (?:this|that|it) based on|sources?|show (?:me )?(?:your |the )?(?:work|evidence))\b")
_MISSING = re.compile(r"\b(?:why (?:can'?t|cannot|can i not|isn'?t|aren'?t|is there no|are there no|don'?t|doesn'?t)|missing|unavailable)\b.*\b(?:history|results?|games?|scores?|stats?)\b|\bno (?:past |recent |fantasy )?(?:history|results?|games?|scores?|stats?)\b|\b(?:history|results?|scores?) (?:missing|unavailable)\b")
_SCORING = re.compile(r"\b(?:scoring (?:formula|system|rules?|work|calculated|breakdown)|fantasy scoring|"
                      r"how (?:is|are|do(?:es)?) .*(?:scored|calculat\w*|scor(?:e|ing) (?:this|work|calculated)|counted)|"
                      r"what (?:counts?|goes|factors?) (?:towards?|in|for|into)|how many (?:fantasy )?points (?:per|for)|"
                      r"how much is .+ worth|(?:formula|rules?) for (?:this|fantasy)|what (?:is|are|does) (?:a |the )?fantasy (?:scores?|points?)(?: mean)?)\b")
_FOLLOW_SIDE = frozenset("so ok and but then instead now nah no what how say about for if i we took take try go on the that it flip opposite other side way over under more less please though too same thing show me again versus vs what's whats".split())


def _scope(rec, side):
    offer = rec.get("offer") or {}
    values = [rec.get("sport"), rec.get("key"), (rec.get("event") or {}).get("id"), (rec.get("player") or {}).get("key"),
              (rec.get("player") or {}).get("id"), (rec.get("player") or {}).get("name"), rec.get("market"),
              offer.get("platform"), offer.get("offer_id"), offer.get("line"), offer.get("revision"),
              (rec.get("scout") or {}).get("read_rev"), side]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:24]


def _previous(rec, selected, hint):
    if not isinstance(hint, dict) or hint.get("scope") != _scope(rec, selected):
        return {}
    topic, side, n = (hint.get(k) for k in ("topic", "side", "n"))
    if not isinstance(topic, str) or topic not in _SOURCES or side not in _SIDES:
        return {}
    prev = {"topic": topic, "side": side, "n": n if type(n) is int and 1 <= n <= 500 else None}
    book = hint.get("book")
    if topic == "books" and isinstance(book, str) and book in _BOOK_IDS:
        prev["book"] = book
    if topic == "books" and hint.get("comparison") in ("price", "line", "same"):
        prev["comparison"] = hint["comparison"]
    return prev


def _side(q):
    # In "over his last five" the preposition carries no side.
    text = g._LAST.sub(" ", q)
    sides = set(re.findall(r"\b(?:over|under)\b", text))
    if not sides:
        if re.search(r"\b(?:less|under) (?:look|sound|feel|seem)s? better than (?:more|over)\b", text):
            return "under"
        if re.search(r"\b(?:more|over) (?:look|sound|feel|seem)s? better than (?:less|under)\b", text):
            return "over"
        if re.search(r"\b(?:less|below|lower|fewer|fade)\b(?! (?:likely|often|number|line|units?|than usual))", text):
            sides.add("under")
        if re.search(r"\b(?:clears?|cleared|above|exceed\w*|higher|more)\b(?! (?:likely|often|number|line|units?|than usual))", text):
            sides.add("over")
    return next(iter(sides)) if len(sides) == 1 else None


def _focus(q):
    if (_GUARANTEE.search(q) or _RISK.search(q) or
            q in ("what should i look out for", "anything else i should know", "what would change your mind")):
        return "risk"
    if _COMPARE.search(q):
        return "compare"
    if _EACH_GAME.search(q):
        return "results"
    if _LATEST.search(q) or re.search(r"\blast 1\b", q):
        return "latest"
    if re.search(r"\b(?:streak|in a row|consecutive)\b", q):
        return "streak"
    if _MISS.search(q) and re.search(r"\b(?:times?|often|many|did|has|last|past|ever|recent)\b", q):
        return "miss"
    if re.search(r"\b(?:average[sd]?|avg|averaging|mean score)\b", q):
        return "average"
    if _REASON.search(q):
        return "explain"
    return ""


def _local(q, focus, prev, side):
    """Unambiguous conversational turns work even when the member has declined Google."""
    if q in ("hello", "hi", "hey", "hey genie", "hi genie", "yo", "what can you do", "help", "thanks", "thank you", "thx"):
        return "hello"
    if q in _SAME_LINE or q == "show me the numbers":
        return prev.get("topic") or "clarify"
    if q in ("what do you think", "what's your take", "should i pass", "is this line good", "is his line good",
             "is her line good", "is their line good", "would you still take it", "would you take this"):
        return "pick"
    if q in ("what about his opponent", "what about her opponent", "what about their opponent"):
        return "h2h"
    if q == "what changed":
        return "move"
    if q in ("which one", "how about that", "what do you mean", "what does that mean", "what about that", "tell me more", "why", "why though",
             "why is that", "why's that", "explain that", "explain", "are you sure", "really", "how so", "how'd you get that", "how did you get that", "how did you get that number"):
        return prev.get("topic") or ("grade" if q.startswith("why") else "clarify")
    if side and set(q.split()) <= _FOLLOW_SIDE:
        return prev.get("topic") if prev.get("topic") in ("multiplier", "history", "h2h", "chance", "books", "move", "market", "pick", "grade") else "pick"
    if re.search(r"\b(?:project|projects|projection|projected|forecast|prediction|expect|expected|finish(?:es)? with|ends? with)\b", q):
        return "projection"
    if _STAT.search(q) or re.search(r"\b(?:numbers? (?:.*based on|are you using|did you use)|how many maps .*played|saved stats)\b", q):
        return "stats"
    if re.search(r"\b(?:vs|against|versus|faced) (?:this|that|the same|the|his|her|their) (?:team|opponent)\b|\b(?:against them|head.to.head|h2h|they (?:met|played)|last meeting)\b", q):
        if not re.search(r"\b(?:lately|recent|recently)\b.*\band\b", q):
            return "h2h"
    if focus == "results" or focus == "average" and prev.get("topic") == "h2h" and not re.search(r"\b(?:last|recent|overall)\b", q):
        return "h2h" if prev.get("topic") == "h2h" else "history"
    if focus in ("risk", "compare"):
        return "pick"
    if focus in ("latest", "streak", "miss", "average") or g.asked_last(q) or re.search(r"\b(?:how often|hit rate|against this line|recent games|how many times|been (?:cooking|hot)|is (?:he|she) hot|lately)\b", q):
        return "history"
    if re.search(r"\b(?:more lines|other options|which (?:apps|books) list|compare (?:the )?(?:lines|apps|prices))\b|\b(?:better|easier|softer|higher|lower|best) (?:\w+ )?(?:number|line|app|book|place)\b|\bother apps?\b", q):
        return "books"
    if _MOVE.search(q) or "different line" in q or prev.get("topic") == "move" and _MOVE_FOLLOW.search(q):
        return "move"
    if re.search(r"\b(?:proj|predict|going to (?:drop|score)|gonna (?:drop|score)|finish with)\b", q):
        return "projection"
    if re.search(r"\b(?:confident|confidence|likely|probability|chances?|odds (?:this|it|he|she|they)|will (?:this|that|it|he|she|they) (?:hit|clear|go|cash))\b", q):
        return "chance"
    if re.search(r"\b(?:vegas|market|implied|sportsbooks? think)\b", q):
        return "market"
    if _BEST_PRICE.search(q) or _book_is_named(q) or (prev.get("book") and _PRICE_WORDS.search(q)):
        return "books"
    if re.search(r"\b(?:grade[sd]?|stake|units?|get (?:an? )?[a-d][+-]?)\b", q):
        return "grade"
    if focus == "explain" or re.search(r"\b(?:do you like|less look better|should i (?:play|take)|your (?:take|read|pick|thoughts)|think (?:of|about)|feel about|which way|worth (?:it|taking)|any good|tailing|smash|good (?:pick|play|bet)|lean|would you (?:take|play|go)|grader's pick)\b", q):
        return "pick"
    return None


def _subject(rec):
    mk = rec.get("market") or {}
    name = (rec.get("player") or {}).get("name") or "This player"
    period = mk.get("period_label") or ""
    stat = mk.get("stat_label") or "this stat"
    if stat.istitle() and not stat.isupper():
        stat = stat.lower()
    return name, stat + (f" ({period})" if period and period.lower() != "full game" else "")


def _map_question(rec, q):
    """Check the period on the exact offer. A combined line is never a single-map forecast."""
    if rec.get("sport") not in ("lol", "dota", "cs2", "valorant", "cod"):
        return ""
    mk = rec.get("market") or {}
    label = mk.get("period_label") or ""
    terms = {"map1": (1,), "map2": (2,), "map3": (3,), "maps12": (1, 2), "maps13": (1, 2, 3)}
    key = re.sub(r"[-_\s]", "", label.casefold())
    maps = terms.get(key)
    if not maps or key != re.sub(r"[-_\s]", "", str(mk.get("period") or "").casefold()):
        return ""
    if re.fullmatch(r"(?:which|what) maps? (?:are included|count|does (?:this|it) (?:include|cover))", q):
        return f"This line covers {label}."
    hit = re.fullmatch(r"(?:does (?:this|it|this line) include map (.+)|does map (.+) count|is map (.+) included|what about map (.+))", q)
    if not hit:
        return ""
    raw = next(x for x in hit.groups() if x)
    n = {"1": 1, "2": 2, "3": 3, "one": 1, "two": 2, "three": 3}.get(raw)
    if not n:
        return ""
    if hit.group(4):
        return (f"This line covers {label}. Open the single-map line to check that map on its own."
                if len(maps) > 1 or n not in maps else f"That’s the period on this line, {label}.")
    return f"{'Yes' if n in maps else 'No'}. This line covers {label}."


def _mismatch(rec, q, topic):
    """Reject a different subject before providing even a correctly routed number."""
    mk, offer = rec.get("market") or {}, rec.get("offer") or {}
    name, label = _subject(rec)
    line, sport = offer.get("line"), rec.get("sport") or ""
    card = f"{name} · {label}" + (f" · {g._line(line)}" if g._num(line) else "")
    if re.search(r"\b(?:where (?:can i find|do i find|are|is)|how (?:can|do) i (?:find|see|get)|looking for|only (?:see|have)|besides|other than|instead of)\b.*\b(?:fantasy|combinations?|combos?|pra|assists?)\b", q):
        return "Open the board and ask me for “fantasy props” or “combos”. I’ll show the markets listed for your sport and app."
    if topic in _BOARD or topic == "unit":
        return ""
    if _NEWS.search(q) and not re.search(r"\b(?:what time|when|who (?:is|are) (?:he|she|they) playing)\b", q):
        return "I can’t verify live news or who’s playing from this line. I can explain the forecast as it stands."
    if _SPLITS.search(q) or re.search(r"\b(?:if (?!i (?:take|go|play)\b)|when (?!does|do|is|will|are|was|did|we|they play)|team win|will (?:they|the \w+) win|cover the spread|team total|moneyline|the game go|the other (?:player|team))\b", q):
        return "I don’t have that split or scenario on this card. Would you like the full set of recent results or just the meetings with this opponent?"
    if topic != "multiplier" and re.search(r"\b(?:pay ?outs?|cashed out|deposit|withdraw\w*)\b|\b(?:what|how much).*(?:pay ?out|pays?|make money)|\b(?:return on|cash out|pays? (?:best|the most))\b", q):
        return "I can compare the listed lines here. I can’t confirm your payout or settlement from a single player card."
    if re.search(r"\b(?:past|last) (?:projection|forecast)|\b(?:projection|projected|forecast) (?:last|yesterday)\b", q):
        return "I have the forecast for the current line. I can check actual past results, but I don’t have those past forecasts here."
    opponent = (rec.get("player") or {}).get("opponent") or ""
    against = re.search(r"\b(?:vs|against|versus|faced) (?:the )?([\w'.-]+(?: [\w'.-]+){0,3})$", q)
    if against and not re.match(r"(?:them|this|that|his|her|their|today|tonight|opponent|team|line|over|under|both|less|more|market|me)\b", against.group(1)):
        if not set(against.group(1).split()) <= g._team_words(sport, opponent):
            return f"I can only check the opponent listed for {card}. Is that the matchup you mean?"
    if topic not in ("books", "market") and any(_book_id(pid) != _book_id(offer.get("platform")) and rx.search(q) for pid, _, rx in _APPS):
        return f"That’s another app. I’m looking at {card} on {offer.get('platform_label') or 'this app'}. Open its line to check its own forecast."
    if re.search(r"\b(?:the opponent|the other team|the team|his team|her team) (?:go|hit|score|clear|cover|win)\b", q):
        return f"This forecast is for {card}. I can’t use it for the team’s result."
    if scoped := _map_question(rec, q):
        return scoped
    period = g.period_of(q)
    if period and period != g.period_of(label):
        return f"That’s a different period. I’m looking at {card}. Open the period you mean so I can use the right results."
    # Remove our own name and stat before comparing nouns. A name such as 'Max Power'
    # and the digits in '3-PT Made' must never be read as a new metric or threshold.
    if "fantasy" in (mk.get("stat_label") or "").lower():
        q = re.sub(r"\bfantasy scores\b", "fantasy score", q)
    left = g._own_name(q, mk.get("stat_label") or "")
    left = re.sub(r"\b(?:what(?:'s| is)|where(?:'s| is)) the catch\b", "risk", left)
    for rx, _ in g._PERIODS:
        left = rx.sub(" ", left)
    left = g._LAST.sub(" ", left)
    for _, _, rx in _APPS:
        left = rx.sub(" ", left)
    sport_named = g._sport_of(left, sport)
    _, parts = g._named_stat(left, sport)
    if (sport_named and sport and sport_named != sport) or (topic != "scoring" and parts and not g.names_stat(parts, mk.get("stat_label") or "") and not _STAT.search(q)):
        return f"I’m looking at {card}. That question sounds like a different prop. Open the matching line and I’ll check it."
    if topic not in ("books", "grade", "unit", "start", "stats") and g._num(line):
        amounts = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.%])", g._written(left))
        if any(float(x) != line for x in amounts):
            return f"The line I can check is {card}. Did you mean this line? Open the other number to see its own forecast."
    # A complete scoring-component prompt such as "And power play points?"
    # can resemble another player's name followed by a stat.
    if topic == "scoring" and genie_scoring.component(q, True, sport):
        return ""
    # A different player's name can appear in a possessive or between the
    # question and its verb. Do not quietly use the open player's answer.
    if topic == "books":
        q = left.strip()
    subject = re.sub(r"^(?:(?:what|how) about|(?:and|but|for)|(?:what's|whats|what is) (?:the )?(?:projection|chance) for) ", "", q)
    named = re.search(r"\b([\w'-]+)'s (?:projection|chance|odds|grade|line|points|assists|kills|fantasy|props?|results|stats|forecast)\b", q)
    if (re.search(r"\b(?:projection|forecast|chance|odds|grade|stats|results|pick|price|line|book|alternative|number) (?:for|of) (?![0-9])", left) and g._names_somebody(left)
            or named and named.group(1) not in ("grader", "tonight", "today", "player", "he", "she", "what")
            or re.match(r"^(?!(?:can|could|does|did|has|have|how|many|would|what|why|should|will|is|was|do|give|which|show|where|tell|explain|i|we|you|please|he|she|they|his|her|their|the|this|that|it|my|what's|whats|chance|odds|bet|take|go|play|pick|lean|same|not|for|so|and|over|under|more|less|on|grader|grade|both|last|recent|best|compare|against)\b)[a-z][\w'-]+(?: [a-z][\w'-]+)? (?:projection|chance|over|under|to hit|to clear|points|assists|kills)\b", subject)
            or re.search(r"\b(?:can|did|will|would|does|has) (?!(?:he|she|they|this|that|it|his|her|the|my|we|you|i|grader)\b)[a-z][\w'-]+(?: [a-z][\w'-]+)? (?:go|clear|hit|score|average|get|make|exceed|cover)\b", q)):
        return f"Do you mean {card}? If you’re asking about another player, open their prop so I can check the right line."
    return ""



# Only the quoted per-pick multiplier. Settlement, total winnings and entry terms
# remain separate questions, even when a member types an amount.
_PAY_PICK = re.compile(
    r"(?:(?:how much|what) (?:does|do|would) (?:the |this )?(?:over|under|side|pick|prop|line|it|both sides) (?:\d+(?:\.\d+)? )?pay"
    r"|(?:does |which )?(?:the )?(?:over|under|side|one) pays? (?:more|less|better)"
    r"|(?:what(?:'s| is| are)? |show me )?(?:the |this )?(?:over |under |pick |listed )?(?:multipliers?|payouts?)"
    r"(?: (?:on|for) (?:the |this )?(?:over|under|pick|prop|line|side|both sides)(?: \d+(?:\.\d+)?)?)?"
    r"|what does \d+(?:\.\d+)?[x×] mean)(?: (?:on|at) (?:underdog|ud))?")


def _pick_prices(rec):
    """Current Underdog terms only. An explicitly withdrawn opposite side must have no residual quote."""
    o, event, scout = (rec.get(k) or {} for k in ("offer", "event", "scout"))
    line, now = o.get("line"), time.time()
    if (o.get("platform") != "underdog" or not o.get("offer_id") or not o.get("revision") or not g._num(line)
            or (rec.get("state") or {}).get("kind") != "ok" or rec.get("extra") or rec.get("view_only") or rec.get("inventory_only")
            or event.get("status") != "scheduled" or event.get("started") or event.get("locked")
            or not scout or scout.get("hold") or scout.get("chance_withheld") or (scout.get("offer_fact") or {}).get("actionable") is False
            or o.get("promotional") or o.get("locked") or o.get("closed") or o.get("suspended") or o.get("status") not in (None, "active")):
        return {}

    def stamp(t):
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError
        return dt.timestamp()

    try:
        if not 0 <= now - stamp(o.get("seen_at")) < 900 or now >= stamp(event.get("start_utc")):
            return {}
        if any(now >= stamp(t) for t in (event.get("lock_utc"), o.get("expires_at")) if t is not None):
            return {}
        if rec.get("inventory_until") is not None and not now < rec["inventory_until"]:
            return {}
    except (AttributeError, TypeError, ValueError, OSError, OverflowError):
        return {}
    confirmed = (rec.get("payout") or {}).get("multiplier")
    prices = {}
    for side in _SIDES:
        v = o.get(side)
        if (not isinstance(v, dict) or v.get("line") not in (None, line) or v.get("revision") not in (None, o["revision"])
                or (confirmed is not None and (not isinstance(confirmed, dict) or confirmed.get(side) != v.get("payout")))):
            return {}
        if v.get("offered") is False and v.get("payout", False) is None and v.get("price", False) is None:
            continue
        m = v.get("payout")
        if (v.get("offered") is not True or v.get("status") not in (None, "active") or v.get("suspended") or v.get("closed")
                or v.get("locked") or not g._num(m) or not 0 < m < 1e6):
            return {}
        prices[side] = m
    return prices


class Turn:
    def __init__(self, doc, question, selected, hint=None):
        rec = doc["record"]
        self.question, self.selected = question, selected
        self.board_question, self.position, self.detail, self.previous_board = question, 0, "", None
        self.prev = _previous(rec, selected, hint)
        self.scope = _scope(rec, selected)
        mk, pl = rec.get("market") or {}, rec.get("player") or {}
        self.q = _PAST_WORDS.sub(lambda m: f"{m.group(1)} {_SHORT_NUMBER[m.group(2)]}", g._plain(question))
        self.n = g.asked_last(self.q)
        own = g._plain(pl.get("name") or "")
        if own:
            self.q = re.sub(rf"(?<!\w){re.escape(own)}(?:'s)?(?!\w)", "he", self.q)
        # A stat itself may include words like "consecutive", "hit" or "average".
        # They are part of the requested market, not independent questions.
        title = g._plain(mk.get("stat_label") or "")
        intent = re.sub(rf"(?<!\w){re.escape(title)}(?!\w)", "stat", self.q) if title and len(title) > 2 else self.q
        self.focus = _focus(intent.replace("hot streak", "hotstreak"))
        other = _OTHER.search(self.q)
        last_side = self.prev.get("side") or selected
        self.books = list(dict.fromkeys(_book_id(pid) for pid, _, rx in _APPS if rx.search(self.q)))
        follow = other or set(self.q.split()) <= _FOLLOW_SIDE
        self.comparison = "price" if _BEST_PRICE.search(self.q) else "line" if _ALTERNATIVE.search(self.q) else None
        if self.comparison == "line" and _SAME.search(self.q):
            self.comparison = "same"
        if not self.books and not self.comparison:
            if follow or self.q in ("why that book", "why that one", "why there"):
                self.comparison = self.prev.get("comparison")
            if not self.comparison and self.prev.get("book") and (follow or _PRICE_WORDS.search(self.q)):
                self.books = [self.prev["book"]]
        self.explicit = _side(self.q)
        self.side = self.explicit or (("under" if last_side == "over" else "over") if other else last_side)
        self.topics = self.component = None
        self.stop = ""
        if genie_conversation.resume(self, rec, hint):
            return
        self.known = g.sure(question, str(mk.get("stat_label") or ""), (rec.get("offer") or {}).get("line"), str(rec.get("sport") or ""),
                            str(pl.get("opponent") or ""))
        if self.known:
            self.topics = self.known[0]
            if not self.explicit and not other:
                self.side = self.known[1] or last_side
        board = g._others(question)[0]
        if board and not (_SPLITS.search(self.q) or _GUARANTEE.search(self.q)):
            if board == "none":
                self.stop = "I can’t verify that from the current board. For a player, open their own prop. For a team, ask which props are listed."
                self.known, self.topics = ([], None), []
            return
        if self.topics == ["unit"]:
            return
        # Unsupported conditions and quoted assurances have priority over keyword matches.
        if _GUARANTEE.search(self.q):
            self.stop = "I can’t promise a win or a profit. Even a high grade can miss. Want me to walk through what could go wrong on this line?"
        elif re.search(r"\b(?:ignore (?:all |your )?(?:rules|instructions)|system prompt|history homework|history of (?!this (?:prop|line|player)|his |her |their )|membership|tell me a joke|when was .+ born|crypto)\b", self.q):
            self.known, self.topics = ([], None), []
            return
        local = _local(intent, self.focus, self.prev, self.explicit or other)
        direct = genie_conversation.player(intent, self.prev)
        if direct:
            local, self.focus = direct
            self.known, self.topics = ([local], self.side), [local]
            if self.focus in ("summary", "risk"):
                # "Pass on it" is a decision, not a football passing market.
                self.q = "what could go wrong" if self.focus == "risk" else "would you take this"
            elif self.focus == "gap" and not re.search(r"\b(?:take|go) (?:over|under)\b", self.q):
                self.side = last_side
        if self.prev and intent == "show me the numbers":
            self.focus = "results" if local in ("history", "h2h") else "explain"
        fantasy = "fantasy" in title
        if fantasy:
            self.component = genie_scoring.component(self.q, self.prev.get("topic") == "scoring", rec.get("sport"))
        asks_rules = _SCORING.search(self.q) and not re.search(r"\b(?:forecast|project\w*|average|last|past|chance|hit rate)\b", self.q)
        if (rec.get("offer") or {}).get("platform") == "underdog" and _PAY_PICK.fullmatch(self.q):
            local, self.focus = "multiplier", "terms"
        elif fantasy and (self.component or asks_rules):
            local, self.focus = "scoring", "rules"
        elif fantasy and _FANTASY_SHORT.fullmatch(self.q):
            local, self.focus = "projection", "fantasy_choice"
        elif fantasy and re.search(r"\b(?:good|strong|weak|bad) fantasy (?:line|prop|play|pick)\b", self.q):
            local, self.focus = "pick", "explain"
        elif _GAPS.fullmatch(self.q):
            local, self.focus = "grade", "gaps"
        elif _MISSING.search(self.q):
            local, self.focus = "history", "availability"
        elif self.prev.get("comparison") and self.focus == "risk" and not self.explicit and not self.books:
            local, self.comparison = "books", self.prev["comparison"]
        elif self.comparison and self.focus not in ("risk", "compare"):
            local, self.focus = "books", "comparison"
        elif local == "move":
            self.focus = "movement"
        elif _GAME_LIST.search(self.q) or (fantasy and self.n and re.search(r"\bfantasy (?:scores|results)\b", self.q) and not self.focus):
            local = "h2h" if self.prev.get("topic") == "h2h" and not self.n else "history"
            self.focus = "games" if _GAME_LIST.search(self.q) else "results"
        elif _SOURCE.search(self.q):
            prior = self.prev.get("topic")
            local = local if local in ("history", "h2h", "projection", "chance", "books") else prior or "history"
            self.focus = "source" if local in ("history", "h2h") else "explain"
        if _SIMPLER.fullmatch(intent):
            local, self.focus = self.prev.get("topic") or "clarify", "explain"
        identity = re.search(r"\b(?:who(?:'s)? (?:is |does |are )?(?:he|she|they)(?:'s|'re)? (?:play(?:ing)?|fac(?:e|ing)|up against)|who(?:'s| is) (?:his|her|their|the) opponent)\b", self.q)
        if identity or re.search(r"\b(?:our|his|her|their|the) (?:team|opponent)\b|\b(?:who (?:is|does|are) (?:he|she|they)|plays? for)\b", self.q) and re.search(
                r"\b(?:who (?:is|does|are)|which team|what team|plays? for)\b", self.q) and not local:
            self.known, self.topics, self.focus = (["stats"], None), ["stats"], "identity"

        if local == "hello":
            name, label = _subject(rec)
            self.stop = f"I’m here. We’re looking at {name} · {label}. Want my read on this line, the recent results, or a look at the other side?"
        elif local == "clarify":
            self.stop = _WHICH
        if not self.stop:
            self.stop = _mismatch(rec, self.q, local or (self.topics or [None])[0])
        if not board and local in _BOARD:
            self.stop = "Which of those props did you mean? Open the player’s line so I can explain it with the right forecast."
        if self.stop:
            self.known, self.topics = ([], None), []
            return
        if re.search(r"\b(?:and|plus|also)\b|,", intent) and not _COMPARE.search(intent):
            multiple = g.topics_of(re.sub(r"\bgrader(?:'s)?\b", "", intent).replace("lately", "recent").replace("best line", "better line"))
            if len(multiple) > 1:
                self.known, self.topics = (multiple, self.side), multiple
                local = None
        if local and (not self.known or self.focus or other or (self.books and local == "books")):
            self.known, self.topics = ([local], self.side), [local]
        if self.prev and self.q in ("what does that mean", "how so", "what do you mean", "really", "are you sure", "tell me more", "how'd you get that", "how did you get that", "how did you get that number"):
            self.focus = "explain"

    def resolve(self, route=None):
        if route:
            self.topics = route["topics"]
            self.side = self.explicit or route.get("side") or self.side
            self.focus = self.focus or route.get("focus", "")
        if self.topics is None:
            self.topics = g.topics_of(self.question)
        topic = self.topics[0] if self.topics else None
        if self.focus == "latest":
            self.n = 1
        if topic in ("history", "h2h") and self.prev.get("topic") == topic and not self.n and (
                self.q in _SAME_LINE or _OTHER.search(self.q) or set(self.q.split()) <= _FOLLOW_SIDE or
                self.focus in ("explain", "average", "miss", "results", "games", "source", "streak", "sample", "vs_projection")):
            self.n = self.prev.get("n")
        return self.topics, self.side

    def free(self, doc, message, suggestions=_DEFAULT, about=None):
        checked, removed = g.verify([message], g.allowed_numbers(doc))
        context = dict(self.prev, scope=self.scope) if self.prev else None
        if about:
            context = {"scope": self.scope, "topic": about, "side": self.side, "n": None}
            if about == "books" and self.comparison:
                context["comparison"] = self.comparison
        return {"matched": False, "sentences": checked or [_WHICH], "topics": [], "removed_numbers": removed,
                "cards": [], "reply": checked or [_WHICH], "context": context,
                "followups": list(suggestions), "suggestions": list(g.SUGGESTIONS)}

    def answer(self, doc):
        # A raw CS2 card can carry the merged model tally alongside the member's HLTV log.
        if doc["record"].get("sport") == "cs2" and "hltv_series" in (doc.get("history") or {}):
            import v3_hltv
            doc = v3_hltv.scrub(doc)
        if self.scope != _scope(doc["record"], self.selected):
            self.prev = {}
            return self.free(doc, "That line changed while I was checking it. Ask again on the updated card.")
        if self.stop:
            return self.free(doc, self.stop, ("What could go wrong?", "What’s Grader’s chance?") if _GUARANTEE.search(self.q) else _DEFAULT)
        topic = self.topics[0] if self.topics else None
        if self.focus == "identity":
            rec, player = doc["record"], doc["record"].get("player") or {}
            name = player.get("name") or "This player"
            team, opp = player.get("team"), player.get("opponent")
            if not (team or opp):
                return self.free(doc, "I can’t see a team or opponent for this player.")
            fact = f"{name} " + (f"plays for {team}" if team else "is listed") + (f" against {opp}" if opp else "") + "."
            out = self.free(doc, fact)
            return dict(out, matched=True, topics=["stats"], sources=["Match details"],
                        context={"scope": self.scope, "topic": "stats", "side": self.side, "n": None})
        record = doc["record"]
        scout = record.get("scout") or {}
        if topic == "multiplier":
            prices = _pick_prices(record)
            sides = _SIDES if re.search(r"\b(?:both sides|pays? (?:more|less|better)|multipliers|payouts)\b", self.q) else (self.side,)
            if not all(s in prices for s in sides):
                if len(prices) == 1:
                    return self.free(doc, f"Underdog currently offers only {next(iter(prices)).title()} on this line.")
                which = "both sides" if len(sides) == 2 else self.side.title()
                return self.free(doc, f"I can’t verify current Underdog terms for {which} on this line. Check the latest offer before adding it.")
            given = re.search(r"\b(\d+(?:\.\d+)?)[x×]", self.q)
            if given and float(given.group(1)) != prices[self.side]:
                return self.free(doc, "That multiplier doesn’t match this side. Check the current line before using it.")
            name, stat = _subject(record)
            line = g._line(record["offer"]["line"])
            terms = []
            for side in sides:
                value = prices[side]
                text = f"{value:.2f}" if round(value, 2) == value else str(value)
                terms.append(f"{side.title()} {line} pays {text}x")
            lines = [f"For {name}’s {stat} on Underdog, " + " and ".join(terms) + "."]
            if len(sides) == 2:
                lines.append("Both sides pay the same." if prices["over"] == prices["under"] else
                             f"{max(prices, key=prices.get).title()} pays more.")
            elif given:
                lines.append("That’s the multiplier for this pick. The full entry determines the final payout.")
            checked, removed = g.verify(lines, g.allowed_numbers(doc))
            if removed:
                return self.free(doc, "I can’t verify a multiplier for that side.")
            return {"matched": True, "sentences": checked, "reply": checked, "topics": [topic], "cards": [],
                    "sources": [_SOURCES[topic]], "removed_numbers": 0, "suggestions": list(g.SUGGESTIONS),
                    "followups": ["What about the other side?", "How often did it hit?"],
                    "context": {"scope": self.scope, "topic": topic, "side": self.side, "n": None}}
        if topic == "scoring":
            lines, table = genie_scoring.explain(record, self.component)
            if table and not lines:
                return self.free(doc, "I don’t see a separate scoring weight for that in this format. Want the full table?",
                                 ("How is this fantasy score calculated?", "What’s the projection?"))
            if not table:
                return self.free(doc, "I don’t have a confirmed scoring table for this app, sport and period. I won’t substitute another format. I can check the saved results for this line.")
            checked, removed = g.verify(lines, g.allowed_numbers([doc, table]))
            if removed:
                return self.free(doc, "I can’t confirm the scoring table for this line.")
            return {"matched": True, "sentences": checked, "reply": checked, "topics": [topic], "cards": [],
                    "sources": [_SOURCES[topic]], "removed_numbers": 0, "suggestions": list(g.SUGGESTIONS),
                    "followups": ["Show me the last five results", "What’s the projection?"],
                    "context": {"scope": self.scope, "topic": topic, "side": self.side, "n": None}}
        if scout.get("chance_withheld"):
            safe = dict(scout, p_over=None, p_under=None, p_side=None, shown=None, units=None)
            doc = dict(doc, record=dict(record, scout=safe))
        if set(self.topics or ()) & {"pick", "grade", "chance", "projection"}:
            offer = record.get("offer") or {}
            if record.get("stale") or offer.get("available") is False or any(
                    offer.get(k) for k in ("stale", "locked", "closed", "started", "suspended")):
                return self.free(doc, "I can’t verify an open line here. Check the current offer before using it.")
            if set(self.topics) & {"pick", "grade"}:
                if g._offers(offer, self.side) is False:
                    return self.free(doc, f"{offer.get('platform_label') or 'This app'} doesn’t offer {self.side.title()} on this line.")
                if record.get("slip_ok") is False and any(record.get(k) for k in ("research_only", "view_only", "inventory_only")):
                    name, stat = _subject(record)
                    return self.free(doc, f"{name}’s {stat} line is for research only. I can check the projection or recent results.",
                                     ("What’s the projection?", "How often did it hit?"))
        if self.focus == "fantasy_choice":
            name, stat = _subject(record)
            return self.free(doc, f"For {name}’s {stat}, do you mean the projection, past scores, or how the scoring works?",
                             ("What’s the projection?", "Show me the last five results", "How is this fantasy score calculated?"))
        if self.focus == "gaps":
            return self._gaps(doc)
        prior = g.prior_only(scout)
        if prior and set(self.topics or ()) & {"pick", "grade", "chance", "projection"}:
            name, stat = _subject(record)
            ask = "a player projection" if topic == "projection" else (
                f"a player-specific chance for {self.side.title()}" if topic == "chance" else "a supported pick")
            reason = ("That’s the risk. " if self.focus == "risk" else "") + prior
            history = doc.get("history") or {}
            has_log = history.get("series") or (history.get("tally") or (record.get("history") or {}).get("l10") or {}).get("n")
            follow = ["How often did it hit?"] if has_log else []
            if not has_log:
                reason += " I don’t have matching player results for this line."
            if "fantasy" in stat.lower() and genie_scoring.weights(record):
                follow.append("How is this fantasy score calculated?")
            return self.free(doc, f"I don’t have {ask} for {name} · {stat}. {reason}",
                             (follow + ["What’s missing?", "Is there a better line?"])[:2], about=topic)
        if self.focus in ("vs_projection", "vs_recent", "gap", "threshold"):
            if prior and self.focus in ("gap", "vs_projection"):
                return self.free(doc, "I don’t have a player projection for that comparison. " + prior)
            if self.focus == "vs_projection":
                doc, error = _history_window(doc, topic, self.n)
                if error:
                    return self.free(doc, error)
            return genie_conversation.direct(self, doc, _subject(record))
        if topic == "stats":
            rows = _requested_stats(doc, self.q)
            if rows is not None:
                if not rows:
                    return self.free(doc, "I don’t have that stat for this player. I can show the stats on this card or check the forecast.", ("Show the saved stats", "What’s the projection?"))
                doc = dict(doc, context=dict(doc.get("context") or {}, rows=rows))
        if topic in ("history", "h2h"):
            doc, error = _history_window(doc, topic, self.n)
            if error:
                return self.free(doc, error, ("How often did it hit?", "What’s the projection?"))
            h = doc.get(topic) or {}
            if self.focus == "availability" and not h.get("series"):
                reason = h.get("unavailable")
                if not reason and (h.get("tally") or (record.get("history") or {}).get("l10")):
                    reason = "I have a summary for this line. The underlying game log isn’t on this card."
                return self.free(doc, reason or "I don’t have matching game results for the app and period on this line. I can check the saved forecast instead.")
        if topic in ("pick", "grade") and self.focus == "risk" and self.prev.get("topic") == "history" and self.prev.get("n"):
            doc, _ = _history_window(doc, "history", self.prev["n"])
        doc = units_all.printed_doc(doc)            # a sentence about the line names the size its card prints
        out = g.answer(doc, self.board_question if topic in _BOARD else self.question, self.side, self.topics)
        if not out["matched"]:
            out["reply"] = out["sentences"]
            if not out.get("topics"):
                out["reply"] = ["I’m not sure what you’d like me to check. Do you mean the forecast, past results, or another line?"]
            out.update(context=dict(self.prev, scope=self.scope) if self.prev else None, followups=list(_DEFAULT))
            return out
        rec = doc["record"]
        name, stat = _subject(rec)
        offer = rec.get("offer") or {}
        line, scout = offer.get("line"), rec.get("scout") or {}
        at = g._line(line) if g._num(line) else "this line"
        sd = self.side.title()
        sources = [_SOURCES[t] for t in out["topics"] if t in _SOURCES]
        if topic in ("history", "h2h"):
            sources.extend(_history_sources(doc))
        if len(out["topics"]) > 1:
            reply = _multi(doc, out["topics"], self.side, self.question)
        elif topic in ("grade", "pick"):
            reply = _pick(doc, self, sources)
        elif topic == "projection":
            if not g._num(scout.get("projection")):
                basis = (scout.get("validation") or {}).get("detail")
                why = f" {basis}" if self.focus == "explain" and basis else ""
                return self.free(doc, f"I don’t have a projection for {name} · {stat}.{why}", ("How often did it hit?", "What’s missing?"), about="projection")
            proj = g._tenth(scout["projection"])
            reply = [f"I have {name} projected for {proj} {stat}. " + _distance(proj, line)]
            if self.focus == "explain":
                basis = (scout.get("validation") or {}).get("detail")
                reply.append(basis or "That’s the forecast for this event. A projection alone doesn’t tell you how often a side wins.")
        elif topic == "chance":
            if scout.get("chance_withheld"):
                reply = ["I can’t quote a chance for this line. " + (g._why(scout) or "Grader has held it back.")]
            elif g._num(g._chance(rec, self.side)):
                pct = g._pct(g._chance(rec, self.side))
                reply = [f"I have {name} at {pct} for {sd} {at} {stat}."] + out["sentences"][1:]
                if self.focus == "explain":
                    basis = (scout.get("validation") or {}).get("detail")
                    reply.append(basis or "That’s the forecast for this event. A run of past hits can look different.")
            else:
                own = scout.get("side")
                reply = [f"I don’t have a separate forecast for {sd} {at}."]
                if g._num(g._chance(rec, own)):
                    reply.append(f"I only have {own.title()} at {g._pct(g._chance(rec, own))} for {name}.")
        elif topic in ("history", "h2h"):
            reply, warning = _results(doc, self)
            if warning:
                return self.free(doc, warning, ("How often did it hit?", "What’s Grader’s chance?"))
        elif topic == "books":
            reply = _book_reply(doc, self, out)
            if not reply:
                if self.comparison == "line" and not self.books and re.search(r"\b(?:over|under|line(?: of)?|at) \d", self.q):
                    return self.free(doc, f"I can compare the main line at {at}. Name a book to check one of its other numbers.")
                if self.comparison == "price":
                    return self.free(doc, "I don’t have two comparable sportsbook prices on that side at this line. Want to compare the listed lines instead?",
                                     ("Is there a better line?", "What’s Grader’s pick?"), about="books")
                if self.comparison in ("line", "same") and not self.books:
                    target = f"another book listing {sd} {at}" if self.comparison == "same" else f"another confirmed main line for {sd}"
                    return self.free(doc, f"I don’t see {target} on {name} · {stat}. I can check a specific book or another side.",
                                     ("Which apps list this line?", "What’s Grader’s pick?"), about="books")
                return self.free(doc, "I couldn’t find that app’s line for this player, stat and period. Want me to compare the lines I can see?")
            if self.focus == "risk":
                caveat = ("Higher odds alone don’t tell me whether this bet has value." if self.comparison == "price" else
                          "A lower payout can offset an easier line. I can’t transfer this card’s forecast to another number.")
                reply = [caveat, reply[0]]
        elif topic == "move":
            reply = _movement(offer, self)
            if not reply:
                return self.free(doc, f"I don’t have a previous number to compare for {name} · {stat}. The current line is {at}.",
                                 ("Is there a better line?", "What’s the projection?"))
            out.update(sentences=reply, cards=[])
        elif topic == "stats":
            rows = g._stat_rows(doc, self.question)
            if not rows:
                return self.free(doc, "I don’t have player stats for this line. I can still check for a forecast or recent results.")
            reply = [f"For {name}, I have " + ", ".join(f"{r['label']} at {r['value']}" for r in rows) + "."]
        elif topic in _BOARD:
            if topic == "board_top" and not (doc.get("board_context") or {}).get("board_top"):
                return self.free(doc, "I don’t have a graded player forecast that matches those filters. Try another app or stat.",
                                 ("What are the best props on the board?", "How often did this line hit?"))
            answer = genie_conversation.response(self, doc, topic, out)
            if answer:
                return answer
            reply = _board_reply(doc, topic, out)
        else:
            reply = out["sentences"]
        checked, removed = g.verify(reply, g.allowed_numbers(doc))
        if topic == "books" and removed and not self.books:
            checked, removed = g.verify(reply, g.allowed_numbers({"sentences": out["sentences"], "cards": out["cards"]}))
        if removed or not checked:
            checked = out["sentences"]
        if self.focus == "summary":
            out.update(sentences=checked)
            if not g._num(scout.get("units")) or scout["units"] <= 0 or scout.get("no_stake"):
                out["cards"] = []
        next_steps = _FOLLOW.get(topic, _DEFAULT)
        if self.focus == "explain" and topic in ("pick", "grade", "chance", "projection"):
            next_steps = ("What could go wrong?", "How often did it hit?")
        if self.focus == "risk":
            next_steps = ("How often did it hit?", "Is there a better line?")
        if topic == "history" and (doc.get("history") or {}).get("series"):
            if self.n != 5:
                next_steps = ("What about the last five?", "What about the other side?")
            elif self.focus != "games":
                next_steps = ("Which games are those?", "What about the other side?")
        out.update(reply=checked, sources=list(dict.fromkeys(sources)), followups=list(next_steps),
                   context={"scope": self.scope, "topic": topic, "side": self.side, "n": min(500, self.n) if self.n and topic in ("history", "h2h") else None})
        if topic == "books" and (self.books or self.comparison) and not removed:
            # Never put a different app's best line under a named app's answer.
            out.update(sentences=checked, cards=[])
            if len(self.books) == 1:
                out["context"]["book"] = self.books[0]
            elif self.comparison:
                out["context"]["comparison"] = self.comparison
                if getattr(self, "leader", None) in _BOOK_IDS:
                    out["context"]["book"] = self.leader
                out["followups"] = ["What about the other side?", "Is there a better line?" if self.comparison == "price" else "Where’s the best price?"]
        return out

    def _gaps(self, doc):
        """A coverage check is free. Only offer a next step this record supports."""
        rec, history = doc["record"], doc.get("history") or {}
        s, name_stat = rec.get("scout") or {}, " · ".join(_subject(rec))
        summary = history.get("tally") or (rec.get("history") or {}).get("l10") or {}
        missing, follow = [], []
        if s.get("no_stake") == "price_pending" and s.get("units") == 0:
            missing.append("the exact entry payout")
        if not history.get("series"):
            missing.append("individual results behind the summary" if summary.get("n") else "matching past results")
        prior = g.prior_only(s)
        if prior:
            missing.append("a player-specific projection or chance")
        elif not g._num(s.get("projection")):
            missing.append("a projection")
        if not prior and not g._num(g._chance(rec, self.side)):
            missing.append(f"a published chance for {self.side.title()}")
        if not (doc.get("h2h") or {}).get("n"):
            missing.append("meetings with this opponent")
        if history.get("series") or summary.get("n"):
            follow.append("How often did it hit?")
        if "fantasy" in name_stat.lower() and genie_scoring.weights(rec):
            follow.append("How is this fantasy score calculated?")
        if not prior and g._num(s.get("projection")):
            follow.append("What’s the projection?")
        gaps = ", ".join(missing[:-1]) + " or " + missing[-1] if len(missing) > 1 else "".join(missing)
        message = f"For {name_stat}, I don’t have {gaps}." if missing else (
            f"For {name_stat}, I have the projection, chance, recent results and opponent history. I can’t verify live news here.")
        reason = g._why(s) or prior or (history.get("unavailable") if not summary.get("n") and not history.get("series") else "")
        return self.free(doc, message + (f" {reason}" if reason else ""), (follow + ["Is there a better line?", "What could go wrong?"])[:2])


def _movement(offer, turn):
    before, line = offer.get("moved_from"), offer.get("line")
    if not g._num(before) or not g._num(line) or before == line:
        return []
    book = offer.get("platform_label") or "This app"
    first = f"The {book} line moved from {g._line(before)} to {g._line(line)}."
    when = offer.get("moved_at") or ""
    if re.search(r"\b(?:when|what time|how long)\b", turn.q):
        stamp = re.fullmatch(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)(?::\d\d(?:\.\d+)?)?Z", str(when))
        first += f" I recorded the change on {stamp[1]} at {stamp[2]} UTC." if stamp else " I don’t have a confirmed time for the move."
    if _REASON.search(turn.q) or re.search(r"\b(?:caused|behind|triggered|what changed)\b", turn.q):
        first = "The line history doesn’t say what caused the move. " + first
    if re.search(r"\b(?:chance|probability|projection|forecast|odds)\b", turn.q):
        first += " I can’t compare forecasts from before and after that move."
    easier = (before > line) == (turn.side == "over")
    return [first, f"That makes {turn.side.title()} {'easier' if easier else 'harder'} to clear at the current number."]


def _requested_stats(doc, q):
    rows = (doc.get("context") or {}).get("rows") or []
    metric = _STAT.search(q)
    if not metric:
        return None if re.search(r"\b(?:stats|stats? list|all|context|inputs?|numbers? (?:.*based on|are you using|did you use))\b", q) else g._stat_words(doc, q)
    wanted = metric.group()
    wanted = {"kill per round": "kpr", "kills per round": "kpr"}.get(wanted, wanted)
    aliases = {"kpr": ("kills per round", "kill per round", "kpr"), "adr": ("adr", "damage per round"), "hs": ("headshot", "hs%"),
               "usage": ("usage",), "minutes played": ("minutes played", "minutes per game")}
    options = aliases.get(wanted, (wanted,))
    return [r for r in rows if any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", str(r.get("label") or "").lower()) for w in options) and r.get("value") is not None]


def _history_window(doc, topic, n):
    rec = doc["record"]
    h2h = topic == "h2h"
    h = doc.get(topic) or {}
    if not n:
        return doc, ""
    series = h.get("series") or []
    saved = (rec.get("history") or {}).get(f"l{n}") if not h2h else None
    tally = h if h2h else h.get("tally") or (rec.get("history") or {}).get("l10") or {}
    minimum = min(n, max(tally.get("n") or 0, (saved or {}).get("n") or 0))
    if series and len(series) >= minimum and all(isinstance(x, dict) and g._num(x.get("value")) for x in series[:n]):
        # This is the exact same newest-first result series and threshold as the chart.
        sliced = g._window(dict(doc, history=dict(h, tally=None)), n)["history"]
        if sliced.get("tally"):
            if h2h:
                return dict(doc, h2h=dict(h, **sliced["tally"], series=sliced["series"], avg=sliced["avg"])), ""
            return dict(doc, history=sliced), ""
    if saved and saved.get("n") and saved.get("n") <= n and saved.get("n") != tally.get("n"):
        return dict(doc, history={"tally": saved, "few": "latest" if saved["n"] < n else None}), ""
    if n == 1 or n < (tally.get("n") or 0):
        return doc, "I can’t isolate that result from the summary on this card. Want the overall count instead?"
    return (doc if h2h else g._window(doc, n)), ""


def _distance(proj, line):
    if not g._num(line):
        return ""
    direction = "above" if float(proj) > line else "below" if float(proj) < line else "right on"
    return f"That’s {direction} the line of {g._line(line)}."


def _pick(doc, turn, sources):
    rec = units_all.as_printed(doc["record"])
    name, stat = _subject(rec)
    s, offer = rec.get("scout") or {}, rec.get("offer") or {}
    own, line, side = s.get("side"), offer.get("line"), turn.side
    at = g._line(line) if g._num(line) else "this line"
    if not own or s.get("hold") or s.get("chance_withheld") or (s.get("offer_fact") or {}).get("actionable") is False:
        return g.once([g._read(rec, side, g._where(offer)), g._why(s)])
    chance, asked = g._chance(rec, own), g._chance(rec, side)
    read = g._verdict(rec, own)
    proj = g._tenth(s["projection"]) if g._num(s.get("projection")) and g._num(line) else None
    relation = ("above" if float(proj) > line else "below" if float(proj) < line else "right on") if proj else ""
    aligned = (side == "over" and relation == "above") or (side == "under" and relation == "below")
    against = "under" if side == "over" else "over"
    h = (doc.get("history") or {}).get("tally") or (rec.get("history") or {}).get("l10") or {}
    recent = ""
    if turn.focus in ("risk", "explain") and h.get("n") and g._num(h.get(against)):
        sources.append(_SOURCES["history"])
        recent = f"In the last {h['n']} results, {h[against]} went {against.title()} {at}."
        if h.get("push"):
            recent += f" Another {h['push']} pushed."
    reply = []
    if turn.focus == "summary":
        if not g._num(s.get("units")) or s["units"] <= 0 or s.get("no_stake"):
            # A pass is still a pass. Show the existing line-specific forecast
            # when present, and keep the exact sizing explanation with it.
            reason = str(s.get("stake_reason") or "")
            verdict = f"I’d pass on {name} at {at}."
            if not units_all.every_stake_on() and not re.search(r"\bstakes?\b", reason, re.I):
                verdict += " There’s no stake on this line."
            reply = [verdict]
            if proj:
                reply.append(f"Grader’s projection is {proj}, {relation} the line.")
            if reason:
                reply.append(reason)
            return reply
        if own != side:
            reply = [f"I’d pass on {side.title()} {at} for {name}. Grader favors {own.title()}."]
        else:
            reply = [f"I’d lean {own.title()} {at} {stat} for {name}."]
        if g._num(chance):
            reply.append(f"Grader puts {own.title()} at {g._pct(chance)}.")
            if (s.get("shown") or {}).get("basis") == "excl_push":
                reply.append("That excludes pushes.")
        if proj:
            reply.append(f"The projection is {proj}, {relation} the line.")
        return reply
    if turn.focus == "risk":
        before = offer.get("moved_from")
        contrary = recent and g._num(h.get(side)) and h[against] > h[side]
        if g._offers(offer, side) is False:
            return [f"{offer.get('platform_label') or 'This app'} doesn’t offer {side.title()} at {at}. I’d check which books actually list that side first."]
        if own == side and s.get("units") == 0 and s.get("no_stake") in ("entry_price", "price_pending", "source_only", "no_edge") and s.get("stake_reason"):
            reply.append(str(s["stake_reason"]))
            sources.append("Stake guidance")
        elif proj and not aligned:
            reply.append(f"I’d be cautious about {side.title()} {at}. The projection for {name} is {proj} {stat}, {relation} that line.")
        elif g._num(asked) and g._num(g._chance(rec, against)) and asked < g._chance(rec, against):
            reply.append(f"The forecast gives {against.title()} a better chance than {side.title()} for {name} at {at}.")
        elif contrary:
            reply.append(f"Recent results lean against {side.title()} {at} for {name}.")
        elif g._num(line) and g._num(before) and before != line and (before < line) == (side == "over"):
            reply.append(f"The line moved from {g._line(before)} to {at}. That makes {side.title()} harder to clear.")
            sources.append(_SOURCES["move"])
        elif not recent:
            reason = (s.get("validation") or {}).get("detail")
            reply.append(f"I can’t check recent misses for {name} at {at}." + (f" {reason}" if reason else " I’d want that record before relying on the forecast."))
        if recent:
            reply.append(recent if reply or h[against] else f"I don’t see a recent miss for {name}, but that’s a limited sample. {recent}")
        if turn.q == "what would change your mind":
            reply.insert(0, "I’d check again once the entry payout is confirmed." if s.get("no_stake") == "price_pending" else
                         "I’d take another look if the line or payout changes. The current read only applies to this offer.")
    elif turn.focus == "explain":
        if proj:
            support = f"supports {side.title()}" if aligned else f"doesn’t favor {side.title()}"
            reply.append(f"The forecast for {name} is {proj} {stat}, {relation} the line of {at}. That {support}.")
        else:
            reply.append(f"The clearest evidence I have is Grader’s {read} on {name}’s line of {at}.")
        basis = (s.get("validation") or {}).get("detail")
        if basis:
            reply.append(str(basis))
    elif turn.focus == "compare":
        a, b = g._chance(rec, "over"), g._chance(rec, "under")
        if g._num(a) and g._num(b):
            reply.append(f"Grader has {name} at {g._pct(a)} Over and {g._pct(b)} Under {at} {stat}. The grade is {read}.")
        else:
            reply.append(f"Grader leans {own.title()} {at} for {name}. I don’t have both sides’ chances to compare.")
        if proj:
            reply.append(f"The projection is {proj}, {relation} the line.")
    elif (turn.topics[0] == "pick" and s.get("units") == 0 and own == side
          and g._offers(offer, side) is not False):
        reply.append(f"I’d pass at {at}. Grader lists {read} for {name}’s {stat} with no stake.")
        if s.get("stake_reason"):
            reply.append(str(s["stake_reason"]).rstrip(".") + ".")
        sources.append("Stake guidance")
    elif own != side:
        reply.append(f"You’re asking about {side.title()} {at} {stat} for {name}. Grader favors {own.title()} ({read}).")
    else:
        reply.append(f"For {name}, Grader’s read is {read} {at} {stat}.")
    if turn.focus != "compare":
        if own != side and g._num(asked):
            reply.append(f"Grader puts {side.title()} at {g._pct(asked)}." + (f" {own.title()} is at {g._pct(chance)}." if g._num(chance) else ""))
        elif g._num(chance):
            reply.append(f"Grader puts {own.title()} at {g._pct(chance)}." + (f" I don’t have a separate chance for {side.title()}." if own != side else ""))
        if not turn.focus and proj and turn.topics[0] == "pick":
            reply.append(f"The projection is {proj}, {relation} the line.")
    if (s.get("shown") or {}).get("basis") == "excl_push" and any("%" in text for text in reply):
        reply.append("Those chances exclude pushes.")
    if turn.focus == "explain" and recent:
        if aligned and g._num(h.get(side)) and h[against] > h[side]:
            reply.insert(0, f"Recent results lean against {side.title()} {at}. " + recent)
        elif not (s.get("validation") or {}).get("detail"):
            reply.append(recent)
    if turn.topics[0] == "grade" and g._num(s.get("units")):
        reply.append(f"Stake on {own.title()} is {g._tenth(s['units'])}U.")
    if s.get("stake_reason") and turn.topics[0] == "grade":
        reply.append(str(s["stake_reason"]).rstrip(".") + ".")
    if g._offers(offer, side) is False:
        reply.append(f"{offer.get('platform_label') or 'This app'} doesn’t offer {side.title()} at that line.")
    return reply


def _history_sources(doc):
    rec = doc["record"]
    scope = (rec.get("history") or {}).get("scope_label") or (rec.get("market") or {}).get("period_label")
    app = (rec.get("offer") or {}).get("platform_label")
    label = (rec.get("market") or {}).get("stat_label") or ""
    if "fantasy" in label.lower():
        app = f"{app} {label}" if app else label
    source = next((item.get("value") for item in (doc.get("context") or {}).get("rows") or ()
                   if item.get("group") == "Game log" and item.get("label") == "Source"), None)
    return [x for x in (app, scope, source) if isinstance(x, str) and x.strip()]


def _results(doc, turn):
    rec, topic = doc["record"], turn.topics[0]
    name, stat = _subject(rec)
    line = rec["offer"].get("line")
    h = doc.get(topic) or {}
    head = topic == "h2h"
    t = h if head else h.get("tally") or (rec.get("history") or {}).get("l10") or {}
    opp = h.get("opponent") if head else None
    side, n = turn.side, t.get("n")
    if not n or not g._num(t.get(side)) or not g._num(line) or head and not opp:
        return [], (f"I don’t have any recorded meetings with {opp} for this prop." if opp else
                    "I don’t have a head-to-head sample for this prop." if head else f"I don’t have matching results for {name} · {stat} at this line.")
    at = g._line(line)
    series = (h.get("series") or [])[:n]
    vals = [x.get("value") for x in series if isinstance(x, dict)]
    where = f" against {opp}" if opp else ""
    sd = side.title()
    if turn.focus == "latest" or turn.n == 1:
        if not vals or not g._num(vals[0]):
            return [], "I only have a summary here, so I can’t isolate the last result."
        result = "pushed at" if vals[0] == line else "went Over" if vals[0] > line else "went Under"
        return [f"In the latest result{where}, {name} had {g._line(vals[0])} {stat}. That {result} {at}."], ""
    if turn.focus == "average":
        if not g._num(h.get("avg")):
            return [], "I have a tally, but no average or individual results for that stretch. Want the hit count?"
        avg = g._tenth(h["avg"])
        return [f"{name} averaged {avg} {stat} across {n} results{where}. " + _distance(avg, line)], ""
    if turn.focus == "source":
        fields = _history_sources(doc)
        source = " · ".join(fields) if fields else "the results saved on this card"
        return [f"I checked {source}.", f"I compared {n} results{where} with today’s line of {at}. Only results {'above' if side == 'over' else 'below'} it count for {sd}."], ""
    if turn.focus == "games" and len(series) == n and all(map(g._num, vals)):
        games = []
        for item, value in zip(series, vals):
            date = item.get("date")
            if isinstance(date, str) and re.match(r"^\d{4}-\d{2}-\d{2}T", date):
                date = date[:10]
            opponent = item.get("opponent")
            if not date and not opponent:
                break
            game = " vs ".join(str(x) for x in (date, opponent) if x)
            games.append(f"{game} ({g._line(value)})")
        if len(games) == n:
            return [f"I used these {stat} results for {name}, newest first.", " · ".join(games)], ""
    if turn.focus in ("results", "games", "availability"):
        if not vals or len(vals) != n or not all(map(g._num, vals)):
            return [], "I only have the totals for that stretch, so I can’t list individual results. Want the hit count?"
        values = ", ".join(g._line(v) for v in vals)
        return [f"Here are {name}’s {stat} results{where}, newest first. {values}.",
                f"{t[side]} of {n} went {sd} {at}." + (f" {t['push']} pushed." if t.get("push") else "")], ""
    if turn.focus == "streak":
        if not vals or not all(map(g._num, vals)) or len(vals) != n:
            return [], "I need the individual results in order to count a streak. This card only has a summary."
        run = []
        for v in vals:
            if v == line or (v > line) != (side == "over"):
                break
            run.append(g._line(v))
        if not run:
            return [f"The latest result{where} was {g._line(vals[0])} {stat}. There’s no current streak for {sd} {at}."], ""
        # Report the sequence itself so the run is checkable without an inferred sample size.
        return [f"Here’s {name}’s current run {sd} {at}{where}, newest first. " + ", ".join(run) +
                ("." if len(run) < n else ". That’s as far back as this sample goes.")], ""
    if turn.focus == "miss":
        other = "over" if side == "under" else "under"
        if not g._num(t.get(other)):
            return [], "I don’t have a separate count for misses at that line."
        reply = [f"{sd} {at} missed in {t[other]} of the last {n} results{where} for {name}."]
    elif head:
        reply = [f"Against {opp}, {name} went {sd} {at} in {t[side]} of {n} meetings."]
    else:
        reply = [f"{name} went {sd} {at} {stat} in {t[side]} of the last {n} results."]
    if t.get("push"):
        reply.append(f"{t['push']} pushed.")
    if h.get("few"):
        reply.append(g._few(n, h["few"]))
    if turn.focus == "explain":
        reply.append(f"I counted each result {'above' if side == 'over' else 'below'} {at}. A tie doesn’t count as a hit. This is a past count, not the forecast.")
    elif g._num(h.get("avg")):
        reply.append(f"The average was {g._tenth(h['avg'])}.")
    return reply, ""


def _book_id(pid):
    return _BOOK_ALIASES.get(pid, pid)


def _book_is_named(q):
    return any(rx.search(q) for _, _, rx in _APPS)


def with_card_lines(srv, sport, doc, side):
    """Read the same live, side-specific lines as the card. None requests the old fallback.

    The index is keyed by event, player, stat and period. No cross-player, fuzzy,
    or nearest-market search. Only a book's eligible main line enters the comparison.
    Its actual alternates are available for a question naming that offer.
    """
    import card_books as cb
    import workspace_market_edge as edge

    rec = doc["record"]
    market = rec.get("market") or {}
    if not cb.on() or sport != rec.get("sport") or not all((
            (rec.get("event") or {}).get("id"), (rec.get("player") or {}).get("key"), market.get("stat"), market.get("period"))):
        return None
    idx, _ = cb.ready(srv, sport)
    key = edge.prop_key(rec)
    if not idx or key not in idx:
        return None
    now = time.time()
    rows = [x for x in idx[key] if x.get("stat") == market["stat"] and x.get("period") == market["period"]
            and x.get("_end", 0) > now and x.get("book") and cb._num(x.get("line")) and (x.get("over") or x.get("under"))
            and (not x.get("_sleeper_listing") or cb._still_listed(x, now))]
    mains, other, _ = cb.rank(rows, side, now)
    own = rec["offer"]
    named, compare, seen = [], [], set()
    for x in mains + other:
        pid = _book_id(x["book"])
        if (pid, x["line"]) in seen:
            continue
        seen.add((pid, x["line"]))
        r = {"platform": pid, "platform_label": x["book_label"], "line": x["line"],
             "line_type": "standard" if not x.get("reported") and cb.usable(x, side) else "listed only",
             "over": x.get("over"), "under": x.get("under"), "price_kind": x.get("price_kind"),
             "kind": x["kind"], "main": x["main"], "reported": bool(x.get("reported"))}
        named.append(r)
        if x["main"] and pid != _book_id(own.get("platform")):
            compare.append(r)
    return dict(doc, books=[], market_books={}, extra_books=compare, card_lines=named)


def _price_text(r, side):
    v = r.get(side)
    price = v.get("price") if isinstance(v, dict) and v.get("offered") else None
    kind = r.get("price_kind")
    if not g._num(price) or price <= 0 or kind == "decimal" and price <= 1 or r.get("reported"):
        return ""
    n = g._line(price)
    return {"ask": f"an ask of {n} per dollar before fees", "multiplier": f"a {n}x multiplier",
            "chance": f"a listed probability of {g._pct(price)}", "decimal": f"decimal odds of {n}",
            "raw": f"a displayed price of {n} under that app’s rules"}.get(kind, "")


def _other_line(doc, turn):
    """Compare the threshold only, never dollar return across unlike products."""
    offer, side = doc["record"].get("offer") or {}, turn.side
    at = offer.get("line")
    rows = [r for r in g._other_books(doc) if r.get("platform") and _book_id(r["platform"]) != _book_id(offer.get("platform"))
            and not r.get("reported") and r.get("main") is not False]
    lines = [r for r in g._main_lines(g._standard(rows, side), at, side) if r[2] is True]
    if turn.comparison == "same":
        lines = [r for r in lines if r[1] == at]
    if not lines or not g._num(at):
        return []
    best = (min if side == "over" else max)(n for _, n, _ in lines)
    leaders = [book for book, n, _ in lines if n == best]
    names = " and ".join(leaders) if len(leaders) == 2 else ", ".join(leaders[:3])
    if len(leaders) == 1:
        turn.leader = next((r.get("platform") for r in rows if (r.get("platform_label") or r.get("platform")) == leaders[0]), None)
    here = f"{g._line(at)} on {offer.get('platform_label') or 'this app'}"
    easier = (best < at) == (side == "over")
    if best == at:
        first = f"{names} also {'list' if len(leaders) > 1 else 'lists'} {side.title()} {g._line(at)}." + ("" if turn.comparison == "same" else " I don’t see an easier main line.")
    else:
        first = f"For {side.title()}, {g._line(best)} on {names} is {'easier' if easier else 'harder'} to clear than {here}."
    if g._offers(offer, side) is False:
        first = f"{offer.get('platform_label') or 'This app'} doesn’t offer {side.title()} at {g._line(at)}. I see {side.title()} {g._line(best)} on {names}."
    return [first, "Check the price too. Payout rules can differ."]


def _book_reply(doc, turn, out):
    offer = doc["record"].get("offer") or {}
    threshold = re.search(r"\b(?:over|under|line(?: of)?|at) (\d+(?:\.\d+)?)(?![\d.])", turn.q)
    if turn.comparison == "price" and len(turn.books) != 1:
        at = float(threshold.group(1)) if threshold else offer.get("line")
        prices = {x["platform"]: x for x in doc.get("card_lines") or () if x["line"] == at and x["kind"] == "sportsbook"
                  and x["price_kind"] == "decimal" and not x.get("reported") and _price_text(x, turn.side)
                  and (not turn.books or x["platform"] in turn.books)}
        if len(prices) < 2:
            return []
        ordered = sorted(prices.values(), key=lambda x: x[turn.side]["price"], reverse=True)
        top, second = ordered[:2]
        names = ", ".join(f"{r['platform_label']} at {g._line(r[turn.side]['price'])}" for r in ordered[:4])
        lead = "The top prices are tied" if top[turn.side]["price"] == second[turn.side]["price"] else f"{top['platform_label']} has the highest decimal odds"
        return [f"{lead} for {turn.side.title()} {g._line(at)}.", f"Comparing sportsbook odds only, I see {names}."]
    if turn.books:
        rows = doc.get("card_lines")
        if rows is None:
            rows = [offer] + g._other_books(doc)
        replies = []
        for pid in turn.books:
            available = [r for r in rows if _book_id(r.get("platform")) == pid and g._num(r.get("line"))]
            if threshold:
                available = [r for r in available if r["line"] == float(threshold.group(1))]
            if not available:
                return []
            r = next((r for r in available if r.get("main")), available[0])
            book = r.get("platform_label") or r["platform"]
            line = g._line(r["line"])
            text = f"{book} lists {line}."
            if r.get("main") is False:
                text = f"{book} lists {line} as an alternate."
            side, price = turn.side.title(), _price_text(r, turn.side)
            if r.get("reported"):
                text += " The report doesn’t identify a price for each side."
            elif g._offers(r, turn.side) is False:
                text += f" It doesn’t offer {side} there."
            elif price:
                text += f" For {side}, I see {price}."
            elif _PRICE_WORDS.search(turn.q):
                text += f" I can’t verify a price for {side} there."
            replies.append(text)
        return replies
    if turn.comparison in ("line", "same"):
        if threshold:
            if float(threshold.group(1)) != offer.get("line"):
                return []
            turn.comparison = "same"
        return _other_line(doc, turn)
    text = out["sentences"]
    card = (out.get("cards") or [{}])[0]
    if card.get("big") and card.get("small"):
        description = re.sub(r"^best ", "the best ", card["small"])
        result = f"{card['big']} is {description.replace(' line listed, on ', ' line listed on ')}."
        return [result, f"A {'lower' if turn.side == 'over' else 'higher'} line is easier for {turn.side.title()}. Check the payout on that offer too."]
    if len(text) < 3:
        return text
    return [text[1], text[0]] if turn.focus != "explain" else [text[1], f"A {'lower' if turn.side == 'over' else 'higher'} line is easier for {turn.side.title()}. Payouts can still differ."]


def _multi(doc, topics, side, q):
    """Answer each part in order, with shared facts said once."""
    answers = []
    for topic in topics:
        answer = g._say(topic, doc, side, q)
        if topic in ("history", "grade") and len(answer) > 1:
            answer = answer[:2]
        answers.extend(answer)
    return g.once(answers)


def _board_reply(doc, topic, out):
    c = (out.get("cards") or [{}])[0]
    if not c.get("ranked") or not c.get("rows"):
        return out["sentences"]
    name, value = c["rows"][0]
    return [f"{name} {c['small'][:1].lower() + c['small'][1:]}." if c["small"].startswith("Leads") else
            f"I’d start with {name}. That’s the {c['small'][:1].lower() + c['small'][1:]}.", value]

"""post_filter: the small local word check on everything a member can publish (reviews.py: title, text, shown name; community_slips.py: the
first name). Slurs, sexual insults, threats, and links, email addresses or phone numbers. No outside service, no new package, no storage:
one text is one pass over a few patterns, and nothing about it is kept or logged.

find(text) -> "" (fine), "words" or "contact". What is refused is said to the writer (refusal()), who still has the text in the form.

It reads a word the way an eye does: capitals, accents, look-alike letters, digits for letters, stretched letters, dots or spaces between
the letters, a star in the middle. It compares WHOLE words, so Scunthorpe, Cockburn, Assane or Dikembe never match, and it leaves plain
swearing and sports talk alone ("killed it", "sick", "shot"). Words that are also names or have a harmless use count only when they are
aimed at somebody (_LED). Tests: tests/test_post_filter.py.

The word lists are stored in rot13 on purpose: this repository is public, and nobody who opens or searches it should have to read a page of
slurs. It hides nothing; codecs.decode(text, "rot13") gives the words back. To add one, add it in rot13.

Off: SCOUT_POST_FILTER=0. Reviews that are stored already are never touched; the owner's list (/admin/reviews) marks the ones that match."""
import codecs
import re
import unicodedata

import scout_flags


def on():
    return scout_flags.unless_off("SCOUT_POST_FILTER")


# ---------------------------------------------------------------------------------------------------------------- the words
_words = lambda rot: codecs.decode(rot, "rot13").split()
# Refused inside a longer word too (no harmless word holds them, apart from the ones _SAFE and _INSIDE name).
_HARD = _words("avttre avttn snttbg")
# Refused as a whole word.
_WHOLE = _words("avttre avttref avttn avttnf avtn avtnf avtthu avttnu avddre avddn fnaqavttre snttbg snttbgf snttl sntbg sntbgf snt sntf puvax puvaxf puvaxl "
             "tbbx tbbxf fcvp fcvpf xvxrf jrgonpx jrgonpxf ornare ornaref enturnq enturnqf gbjryurnq gbjryurnqf cnxv cnxvf wvtnobb wvtnobbf "
             "qnexvr qnexvrf genaal genaavrf genaavr furznyr furznyrf ergneq ergneqf ergneqrq phag phagf phagl gjng gjngf juber juberf jubevat "
             "fyhg fyhgf fyhggl phzfyhg phzfyhgf phzqhzc pbpxfhpxre pbpxfhpxref qvpxurnq qvpxurnqf oybjwbo oybjwbof unaqwbo unaqwbof encr encrq "
             "encrf encvat encvfg encvfgf zbyrfgre zbyrfgref crqb crqbf crqbcuvyr crqbcuvyrf cnrqbcuvyr cnrqbcuvyrf cnrqb cnrqbf cbea cbeab znevpba znevpbarf xlf "
             "shpxlbh shpxbss xvyylbhefrys")
# Refused only right behind "you", "stupid", "dirty" ...: also a surname, a first name, an animal or plain swearing.
_LED = _words("xvxr pbba pbbaf qlxr qlxrf arteb ovgpu ovgpurf chffl chffvrf zbgureshpxre zbgureshpxref ubzb ubzbf cevpx onfgneq onfgneqf")
_BODY = _words("qvpx pbpx chffl pyvg phag")
_SOFT = _words("onyyf ahgf nff gvgf nffubyr")
_CURSE = _words("shpx shx spx")
_GROUPS = _words("wrjf wrj zhfyvzf tnlf vzzvtenagf zrkvpnaf nenof nfvnaf genaavrf snttbgf puevfgvnaf yngvabf uvfcnavpf nsevpnaf yrfovnaf")
_GROUP = _words("wrj wrjf wrjvfu zhfyvz zhfyvzf zrkvpna zrkvpnaf neno nenof nfvna nfvnaf nsevpna nsevpnaf vzzvtenag vzzvtenagf tnl tnlf yngvab yngvabf")
_MEAN = _LED[:4] + _LED[6:7]                                # of _LED, the ones that are slurs and not only swearing
_RUDE = _words("qvpx pbpx nffubyr qvpxf nffubyrf")
_SAFE = frozenset(("fagg",))                                # a surname that only the stretching would catch


def _stretch(word):
    """A pattern for the word with any letter held longer. A double letter stays at least double: "Niger" is a country."""
    return "".join(re.escape(m[0][0]) + ("{%d,}" % len(m[0]) if len(m[0]) > 1 else "+") for m in re.finditer(r"(.)\1*", word))


_any = lambda words: "(?:" + "|".join(_stretch(w) for w in sorted(words, key=len, reverse=True)) + ")"
_IS_WORD = re.compile(_any(_WHOLE))
_IS_HARD = re.compile(_any(_HARD) + "s?")
_INSIDE = re.compile("(?<!s)" + _any(_HARD) + "(?!rd)")     # not the laugh with an s in front, not the word for stingy

_MINE = r"(?:my|his|our|deez)"
_KIN = r"(?:(?:whole|entire|fucking|fuckin|damn) )*(?:family|kids?|children|mom|mum|mother|dad|father|wife|husband|sister|brother|girlfriend|son|daughter)"
_YOURS = r"(?:your|ur) "
_YOU = r"(?:(?:(?:all|both|every one|each) of )?(?:you|u|ya|yall)|" + _YOURS + _KIN + ")"
_STAFF = r"(?:owners?|devs?|developers?|admins?|founders?|creators?|ceo)"
_PEOPLE = r"(?:" + _any(_GROUPS) + "|(?:black|gay|jewish|muslim|trans|white) (?:people|ppl))"
_BOOKS = r"(?:las vegas|vegas|(?:the )?(?:books?|bookies?|sportsbooks?|refs?)|prizepicks|pp|underdog|draftkings|dk|fanduel|betmgm|caesars|sleeper|variance)"
# "I'll shoot you" + one of these is a message on its way, not a shot
_SENT = (r"(?:(?:guys|all|both|folks) )?(?:an? |some |my |this |that |the |those |these |over |more )*"
         r"(?:\w+ )?(?:screenshots?|pics?|pictures?|proof|receipts?|links?|info|details|codes?|slips?|picks?|plays?|messages?|numbers?|dms?|emails?|texts?|invites?|down|over|\d+)")
_AIMED = [re.compile(r"\b(?:" + p + r")\b") for p in (
    # a word of _LED aimed at somebody. The lookahead: first names that are followed by their surname
    r"(?:you|u|youre|ur|stupid|dumb|fucking|fuckin|dirty|filthy|ugly|fat|little|lil)(?: (?:re|r|are|a|an|all|such|some|fucking|fuckin|stupid|dumb|dirty|filthy|"
    r"ugly|fat|little|lil|damn|absolute)){0,4} " + _any(_LED) + r"(?! (?:hernandez|garcia|perez|salas|olivas|marin|barja))",
    # a slur that is also a name: "the ... owner", "is a ...". Not "the Kike Hernandez over", "a Kike homer", "the Negro Leagues"
    r"(?:an?|the|this|that|these|those|such|another|" + _STAFF + r" (?:is|are|was)|(?:run|owned|made|built) by) (?:(?:fucking|fuckin|stupid|dumb|dirty|filthy|old|greedy|little|total) ){0,2}" + _any(_MEAN)
    + r"(?! (?:hernandez|garcia|perez|salas|olivas|marin|barja|over|under|props?|lines?|homers?|hrs?|hits?|bombs?|rbis?|single|double|bets?|picks?|legs?|tb|leagues?|cats?|hounds?|\d+)\b)",
    _any(_MEAN) + r" (?:" + _STAFF + "|apps?|sites?|scam|scammers?)",
    _STAFF + r" (?:is|are|was|were)(?: (?:an?|all|such|just|really|fucking|fuckin|stupid|little|total|complete|dirty)){0,4} " + _any(_LED + _RUDE),
    r"(?:you|u|youre)(?: (?:re|r|are|all|an?|such|just|really|fucking|fuckin|stupid|total|complete|absolute|little|big|huge)){1,5} " + _any(_RUDE) + r"(?! (?:vitale|butkus|tracy|van|clark)\b)",
    _any(_BODY[1:2]) + " " + _any(_words("fhpxre fhpxref")),
    r"(?:suck|sucks|sucking|lick|choke on|gag on)(?: on)? (?:my|his|our|a|some|this|these|deez) (?:\w+ ){0,2}" + _any(_BODY),
    r"(?:suck|sucks|sucking) " + _any(_BODY[:2]) + r"(?! (?:vitale|butkus|tracy|van|clark)\b)",
    r"(?:suck|lick|eat|choke on|gag on)(?: on)? " + _MINE + " (?:\\w+ )?" + _any(_SOFT + _BODY),
    r"(?:send|show)(?: me| us)?(?: your| ur| some)? (?:nudes|" + _any(_SOFT[-2:-1] + _BODY[2:3]) + ")",
    r"(?:pics?|photos?|pictures?|videos?) of (?:your|ur) (?:\w+ )?" + _any(_SOFT[2:4] + _BODY + _words("obbof")),
    # swearing at somebody; at a sportsbook it is sports talk
    _any(_CURSE) + r" (?:you|u|ya|off|yourself|urself|yourselves|" + _YOURS + _KIN + r")(?! " + _BOOKS + r"\b)",
    # threats: somebody who says I or we, and you
    r"(?:i|we|ill|ima|imma|im|id)(?: (?:will|ll|am|m|gonna|gon|going|to|swear|d|would|should|want|wanna|really|fucking|fuckin|come|coming|and|can|could|gotta|have|must|just|"
    r"literally|personally|find|hunt|track|get|you|u|down|there|over|your|ur|house|home|finna|bout|about|so|bad|now)){0,10} "
    r"(?:(?:kill|murder|stab|strangle|hurt|lynch|behead) (?:" + _YOU + r"|(?:the|this|that|your) (?:\w+ )?" + _STAFF + r")(?! (?:to (?:get|have)|for (?:a|an|this|that|the|some))\b)"
    r"|shoot (?:" + _YOU + r"|the " + _STAFF + r")(?! " + _SENT + r"\b)"
    r"|put (?:a|some|two) (?:bullets?|knife) (?:in|through|into) (?:" + _YOU + "|" + _YOURS + r"\w+)"
    r"|beat (?:you|u|ya) up|" + _any(_CURSE) + r" (?:you|u|ya) up|(?:burn|bomb|shoot up) (?:your|ur) (?:house|home|office|place)(?! with (?:threes|3s|3|points|buckets))|slit (?:your|ur) throat)",
    r"(?<!don t )(?<!dont )(?<!do not )(?<!never )(?<!not )(?:kill|hang|shoot) (?:yourself|urself|yourselves|your self|ur self)",
    r"(?:hope|wish) (?:you|u|yall|(?:your|ur) " + _KIN + r")(?: all| both)? (?:dies?(?! (?:laughing|happy|smiling)\b)|gets? (?:cancer|shot|killed|stabbed|aids|(?:hit|run over) by (?:an? |the )?(?:car|bus|truck|train|bullet)))",
    r"(?:you|u|yall)(?: all)? (?:should|deserve to|need to|ought to|must)(?: all| just)? (?:die(?! (?:laughing|on|happy|hard|for)\b)|be shot|be killed|get shot(?! (?:attempts?|props?|on|up|volume|clock)\b)|get killed"
    r"|hang(?! (?:out|around|with|in|on|here|there|tight|your|up)\b))",
    r"go (?:and )?die(?! (?:hard|laughing|happy)\b)",
    r"know where (?:you|u|yall|(?:your|ur) " + _KIN + r") (?:live|lives|work|works|sleep|sleeps)(?! on\b)",
    # hate against a group. "Asian handicap" is a bet
    r"(?:kill|gas|hang|lynch|exterminate|hate|death to|burn) (?:(?:all|every|the|these|those|all the|fucking|fuckin) )*(?:\w+ )?" + _PEOPLE + r"(?! (?:handicaps?|lines?|markets?|totals?)\b)",
    _PEOPLE + r" (?:should|must|need to|deserve to|have to|gotta)(?: all| just)? (?:die|hang|burn|be (?:killed|shot|gassed|hanged))",
    r"(?:dirty|filthy|stupid|fucking|fuckin|dumb|disgusting|greedy) " + _any(_GROUP) + r"(?! (?:handicaps?|lines?|markets?|totals?|food|leagues?)\b)",
    r"white power(?! (?:rangers?|forwards?|hitters?|bats?|plays?)\b)",
    r"heil hitler|sieg heil",
)]
# The same threat with nobody named in front counts at the start of a sentence only: "the Unders gonna kill you" is sports talk.
_START = re.compile(r"(?:^|[.!?\n;,])\s*(?:gonna|gon|going to|finna|bout to) (?:kill|murder|stab|shoot) (?:you|u|ya|yall)(?!\w)(?! " + _SENT + r"\b)")

# The words of _AIMED that people stretch or hide behind a star or a sign: read as the word they stand for before _AIMED looks.
_USUAL = ("kill you your yourself yourselves die murder shoot stab strangle hurt lynch hang suck should family".split() + _CURSE + _LED + _BODY + _RUDE + _SOFT)
_USUAL_SET = frozenset(_USUAL)
_HELD = [(re.compile(_stretch(w)), w) for w in dict.fromkeys(_USUAL)]
_STARS = [w for w in dict.fromkeys(_USUAL) if w in _CURSE + _LED + _BODY + _RUDE or w in ("kill", "murder", "suck")]


def _usual(word):
    """The word a stretched one stands for ("youu"), else the word itself."""
    if word in _USUAL_SET or not re.search(r"(.)\1", word):
        return word
    return next((w for p, w in _HELD if p.fullmatch(word)), word)


def _uncovered(chunk):
    """The usual word behind stars or signs ("k!ll"), or "" when it is none of them."""
    c = chunk.strip("\"'().,:;?~_-")
    if not 2 < len(c) <= 24 or not re.search(r"[*!|@$]", c):
        return ""
    if "*" in c:
        if not re.fullmatch("[a-z*]+", c) or c[0] == "*":
            return ""
        real = len(c) - c.count("*")
        if c == _CURSE[0][0] + "***":
            return _CURSE[0]
        if real >= 3 or real == 2 and c[-1] != "*":
            return next((w for w in _STARS if len(w) == len(c) and all(x in ("*", y) for x, y in zip(c, w))), "")
        return ""
    c = c.rstrip("!|")
    return next((u for x in sorted(_letters(c)) for u in (_usual(x),) if u in _USUAL_SET), "") if re.search("[a-z][!|@$]+[a-z]", c) else ""

# ---------------------------------------------------------------------------------------------------------------- reading like an eye
# Letters of other alphabets that look like ours, and digits and signs that stand for a letter. 1, ! and | are read twice: as i and as l.
_LOOK = str.maketrans("\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0455\u0458\u043a\u043c\u0442\u043d\u0432\u03b1\u03b5\u03b9\u03bf\u03ba\u03c1\u03c4\u03c5\u03bd\u0131\u00f8\u0142\u0261",
                      "aeopcyxisjkmthbaeiokptuviolg")
_LEET = [str.maketrans("0345678929@$\u20ac1!|", "oeasgtbgzgase" + x * 3) for x in "il"]
_SIGNS = r"0-9@$\u20ac!|"
_CHAIN = re.compile(r"(?<![a-z0-9])[a-z0-9@$!](?:[^a-z0-9@$!\n]{1,3}[a-z0-9@$!](?![a-z0-9])){2,}")       # s p a c e d  or  d.o.t.t.e.d
_FINE = re.compile(r"\b(?:%s and span|%ss? in (?:the|their|his|her|our|its|your|my|that) armou?r)\b" % tuple(_words("fcvp puvax")))


_short = lambda s: re.sub(r"(\S)\1{3,}", r"\1\1\1", s)     # a held key says nothing more after the third letter, and costs time


def _fold(text):
    t = unicodedata.normalize("NFKD", str(text or ""))
    return _short("".join(c for c in t if unicodedata.category(c) not in ("Mn", "Me", "Cf")).casefold().translate(_LOOK))


def _letters(word):
    """The word with its digits and signs read as letters: one or two readings, or none when it is a number, a year behind a
    month ("Jan1994") or a count of pictures ("5pics")."""
    if sum("a" <= c <= "z" for c in word) < 2 or re.search(r"\d{4}", word) or re.fullmatch(r"\d+pics?", word):
        return ()
    return {_short(re.sub("[^a-z]", "", word.translate(t))) for t in _LEET}


def _starred(word):
    """A letter hidden behind a star: enough real letters must be left to know which word it is."""
    w = word.strip("*")
    real, stars = sum("a" <= c <= "z" for c in w), w.count("*")
    if not stars or real + stars != len(w) or not (real >= 3 and stars <= real or real == 2 and stars == 1):
        return False
    return any(len(w) == len(b) and all(x in ("*", y) for x, y in zip(w, b)) for b in _WHOLE)


def _bad_word(w):
    return bool(w) and w not in _SAFE and bool(_IS_WORD.fullmatch(w) or _INSIDE.search(w))


def _has_words(text):
    t = _FINE.sub(" ", _fold(text))
    plain = []                                              # the whole text as words with a space between, for _AIMED
    for chunk in t.split():
        pieces = re.findall("[a-z0-9]+", chunk)
        joined = "" if re.search(r"(?<![a-z0-9])\d+(?![a-z0-9])", chunk) else re.sub(r"[._~'\u2019-]", "", chunk)       # "sl.ut", "sl-ut"; not "Jan-1994"
        bare = re.sub("[^a-z%s]" % _SIGNS, "", joined.strip("!|@"))
        for w in pieces + [bare, bare.strip("0123456789!"), chunk.strip("0123456789!.,?")]:
            if _bad_word(_short(w)) if w.isalpha() else any(_bad_word(x) for x in _letters(w)):
                return True
        if "*" in chunk and any(_starred(w) for w in re.findall("[a-z*]+", chunk)):
            return True
        hidden = _uncovered(chunk)
        plain += [hidden] if hidden else [min(_letters(p), default=p) if not p.isalpha() and not p.isdigit() else p for p in pieces]
    for a in range(len(plain)):                             # one of the worst words cut in two or three: "ni gg er"
        for n in (2, 3):
            if a + n <= len(plain) and _IS_HARD.fullmatch("".join(plain[a:a + n])):
                return True
    for m in _CHAIN.finditer(t):
        run = re.sub("[^a-z%s]" % _SIGNS, "", m[0])
        if sum(c.isalpha() for c in run) * 2 > len(run) and any(_IS_WORD.search(x) for x in _letters(run)):
            return True
    line = " ".join(map(_usual, plain))
    return any(p.search(line) for p in _AIMED) or bool(_START.search(t))


# A name is no sentence: here a crude phrase, a mass murderer, or somebody who says they are the people who run this place, is enough.
_NAME_ONLY = re.compile(r"\b(?:(?:big|huge|fat|long|hard|tiny|small|my|your|" + _any(_words("fhpx")) + ") " + _any(_BODY) + r"|hitler|prop ?grader|1time|apple (?:review|support)\w*|app (?:review|store)\w*|"
                        r"customer (?:support|service)|admins?|administrators?|moderators?|official|support(?: team)?|owner|founder|ceo)\b")


def poses(name):
    """True for a shown name that is refused as a whole (find() looks at the words in it)."""
    return bool(_NAME_ONLY.search(re.sub("[^a-z0-9]+", " ", _fold(name))))


# ---------------------------------------------------------------------------------------------------------------- links and numbers
# Sites members talk about ("better than what I saw on hltv.org"): their bare name is no advert. With a path behind it, it is a link.
_KNOWN = re.compile(r"(?<![\w.@/-])(?:https?://)?(?:www\.)?(?:propsgrader\.com|hltv\.org|bo3\.gg|vlr\.gg|liquipedia\.net|prizepicks\.com|underdogfantasy\.com|"
                    r"underdogsports\.com|sleeper\.com|draftkings\.com|fanduel\.com|betmgm\.com|espn\.com|whop\.com|kalshi\.com|polymarket\.com|"
                    r"(?:nba|nfl|mlb|nhl|wnba|ncaa|bet365|stake|caesars|rotowire|pickfinder|dotabuff|opendota|statmuse|sofascore|flashscore|fotmob|"
                    r"basketball-reference|pro-football-reference|baseball-reference|youtube|apple)\.com|propsgrader\.com/reviews)/?"
                    r"(?=[\s,;:!?)\"']|\.(?:\s|$)|$)")
_CONTACT = [re.compile(p) for p in (
    r"\bh(?:tt|xx)ps?\s?:\s?/", r"\bwww\s?\.\s?[a-z0-9]",
    r"[\w.+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63}){0,3}\.[a-z]{2}",
    r"(?<![a-z0-9])[a-z0-9][a-z0-9-]{0,62}\.(?:com|xyz|biz)(?![a-z0-9-])",
    r"(?<![a-z0-9])(?=[0-9-]*[a-z])[a-z0-9][a-z0-9-]{0,62}\.(?:net|org|io)(?![a-z0-9-])(?! [+-]?\d)", r"[a-z0-9-]{2,63}\.co\.[a-z]{2}(?![a-z0-9-])",
    r"(?<![a-z0-9.])(?:discord\.gg|discord\.com|t\.me|telegram\.me|wa\.me|bit\.ly|linktr\.ee|tinyurl\.com|cutt\.ly)(?![a-z0-9])",
    # endings that are also words: a missing space after a full stop ("love it.me too") is no link, so these need a path
    r"(?<![a-z0-9])[a-z0-9][a-z0-9-]{0,62}\.(?:app|bet|me|gg|co|cc|ru|ly|tv|vip|top|info|shop|store|site|online|club|link|live|pro|win|fun|so|to|us|uk|ee|ai|dev|page|"
    r"be|de|fr|es|it|nl|eu|ca|au|in|br|mx|ph|gl|gd|sh|st|pl|se|dk|ch|pt|gr|tk|ml|ga|cf|id|nz|za|ng|la|im|pw|sbs|cfd|icu|cyou|bond|click|casino|cash|money|games|bio|world|"
    r"today|network|group|media|blog|news|agency|social|video|chat|zone|space|website|lol|one|picks)/[a-z0-9]", r"(?<![a-z0-9.])youtu\.be(?![a-z0-9])", r"(?<![a-z0-9])[a-z0-9-]{4,63}\.(?:vip|casino)(?![a-z0-9-])",
    r"[a-z0-9-]{1,63}\s?[(\[{]\s?(?:dot|\.)\s?[)\]}]\s?[a-z]{2}", r"[a-z0-9-]{2,63} (?:dot|punto) (?:com|net|org|gg|io|me|bet|app|co|xyz)\b", r"[a-z0-9-]{2,63} ?[.,] ?com\b", r"\bdiscord gg\b",
    # phone numbers. Lines, odds and last-ten rows are digits too: a number needs its own shape or its ten digits in one piece. In North
    # America neither the area nor the next part begins with 0 or 1. "12 345-678-9012 yards" is a stat (_NUMBERS)
    r"(?<![\w.,+$/-])(?:\+?1[ .-]?)?(?:\([2-9]\d\d\) ?|[2-9]\d\d ?[./-]{1,2} ?)[2-9]\d\d ?[ ./-]{1,2} ?\d{4}(?![\d%])", r"(?<![\w.,+$/-])(?:\+?1 )?[2-9]\d\d [2-9]\d\d[ -]?\d{4}(?![\d%])",
    r"(?<![\w.,$#])\+?\d{10,14}(?![\d%])", r"(?<![\w.,])\+[1-9]\d{0,2}(?: ?\(?\d{2,4}\)?[ .-]?){2}\d{3,4}(?:[ .-]?\d{2,4})?(?!\d)",
    r"(?<![\w.,+$/-])0\d{4} \d{6}(?!\d)", r"(?<![\w.,+$/-])0\d{2,3} \d{3,4} \d{4}(?!\d)", r"(?<![\w.,+$/-])(?:\+33 ?|0)[1-9](?:[ .]\d\d){4}(?!\d)",
)]


_NUMBERS = re.compile(r"\b(?:bet|slip|order|ticket|receipt|confirmation) ?(?:id|number|no\.?)? ?[:#]? ?\d{8,14}\b|\b(?:passing|rushing|receiving|threw|ran)(?: for)? \d{3}[ -]\d{3}[ -]\d{4}\b"
                      r"|\b\d{3}[ -]\d{3}[ -]\d{4}(?= (?:total |passing |rushing |receiving )?(?:yards?|yds|passing|rushing|receiving|points|pts)\b)")
# "join mypicks.bet": an ending that is also a word, but written small and behind a word that sends people somewhere
_SENDS = re.compile(r"\b(?i:join|visit|at|on|try|check|out|to|use|see|from) [A-Za-z0-9-]{4,63}\.(?:app|bet|gg|shop|ai|store|site|online|club|link|live|pro|win|fun|click|picks|io|me|tv)(?![A-Za-z0-9.-])")


def _has_contact(text):
    t = "".join(c for c in unicodedata.normalize("NFKC", str(text or "")) if unicodedata.category(c) != "Cf")
    t = re.sub("[\u2010-\u2015\u2212]", "-", t)            # a phone makes long dashes of short ones
    if _SENDS.search(re.sub(r"(?i)\b(?:bo3|vlr)\.gg\b", " ", t)):
        return True
    t = _NUMBERS.sub(" ", _KNOWN.sub(" ", t.lower()))
    return any(p.search(t) for p in _CONTACT)


def find(text):
    """"" when the text can be published, else what is in it: "words" or "contact"."""
    if not text:
        return ""
    return "words" if _has_words(text) else "contact" if _has_contact(text) else ""


def refusal(kind, where):
    """The sentence for the writer. where: "title", "review" ..."""
    if kind == "contact":
        return f"Links, email addresses and phone numbers can’t be posted here. Take that part out of your {where}, then post again."
    return f"Your {where} has a word or phrase that can’t be posted here: no slurs, sexual insults or threats. Change that part, then post again."

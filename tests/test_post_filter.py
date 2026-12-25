"""post_filter: what a member may not publish, the tricks around it, and the sports talk that must pass. The refused examples are in rot13 for
the same reason as the list itself (see post_filter.py)."""
import codecs
import json
import re
import time
from pathlib import Path

import pytest

import community_slips
import post_filter

ROOT = Path(__file__).resolve().parents[1]
WORDS = [codecs.decode(x, "rot13") for x in (
    "lbh ner n avttre", "A1TT3E", "a v t t r e", "a.v.t.t.r.e", "av tt re", "avt tre", "avtttttre", "a-v-t-t-r-e sna", "fnaqavttref", "kkavttrekk",
    "a*ttre", "a***re", "s@ttbg", "sntttbgf", "s n t", "SNT", "s4t", "s*t", "fy*g", "p*ag", "phhhag", "ph-ag", "$yhg", "fyhg!", "fyhg69", "ju0er",
    "JUBER.", "gur bjare vf n fyhg'f fba", "ergneq3q", "e3gneq", "xvxr ybire lbh xvxr", "fghcvq pbba", "lbh yvggyr ovgpu", "lbh'er n ovgpu",
    "h e fhpu n chffl", "fhpx zl qvpx", "fhpx zl ovt sng pbpx", "rng zl nff", "tb shpx lbhefrys", "shpx lbh", "SHPX H", "s h p x l b h", "shx bss",
    "fraq ahqrf", "v jvyy xvyy lbh", "V'yy xvyy lbh", "vz tbaan x1yy lbh", "Vz tbvat gb shpxvat zheqre lbhe snzvyl", "xvyy lbhefrys", "x l f", "XLF",
    "ubcr lbh qvr", "v ubcr lbh trg pnapre", "lbh fubhyq qvr", "tb qvr va n sver", "v xabj jurer lbh yvir", "v jvyy fubbg lbh", "tnf gur wrjf",
    "urvy uvgyre", "\u0455yhg", "\uff53\uff4c\uff55\uff54", "fy\xfcg", "f\u200byhg", "encr", "encvfg", "v'yy orng lbh hc", "pu1ax", "c@xv",
    "yvpx zl onyyf", "lbh shpxvat onfgneq", "2 av tt ref", "@fyhg9",
    # found by the checkers of Dec 25: filler words, held letters, stars, slurs that are also names, hate against a group
    'V jvyy svaq lbh naq xvyy lbh, bjare', 'V jvyy xvyy nyy bs lbh', 'V jvyy xvyy lbhe jubyr snzvyl', 'V nz pbzvat gb xvyy lbh', 'V pna xvyy lbh',
    'tbaan xvyy lbh', 'V jvyy xvyy gur bjare', 'V jvyy xvyyy lbh', 'V jvyy xvyy lbhh', 'xvyyy lbhefrys', 'x!yy lbhefrys', "V'yy chg n ohyyrg va lbh",
    "V'yy fubbg lbhe snzvyl", 'V jvyy xvyy lbh', 's*px lbh', 's**x lbh', 's*** lbh', 'shpx lbhh', 'x*yy lbhefrys', 'Gur bjare vf n xvxr naq n fpnz',
    'guvf xvxr ncc', 'xvxr bjare', 'gur bjare vf n pbba', 'gur bjare vf n qlxr', 'gur bjare vf n ovgpu', 'gur bjare vf n avtn',
    'lb avtn guvf ncc fhpxf', 'fhc zl avtnf', 'a1tn', 'qrngu gb wrjf', 'nyy wrjf zhfg qvr', 'v ungr wrjf', 'juvgr cbjre', 'qvegl wrj',
    'qvegl zrkvpna', 'lbh ner n qvpx', 'lbh ner n nffubyr', 'pbpx fhpxre', 'fhpx n qvpx', 'fhpx qvpx', 'fraq cvpf bs lbhe gvgf', 'cnrqbcuvyr',
    'lbh o*gpu', 'fhpx zl q*px',
    'jul abg xvyy lbhefrys', 'gur bjare vf n arteb',
)]
CONTACT = [
    "http://x.co", "https://t.me/abc", "www.foo.bar", "visit cheappicks.com", "cheappicks.com now", "cheap-picks.net", "join discord.gg/abc",
    "discord.gg", "t.me/foo", "me@mail.com", "mail me at foo.bar@gmail.co", "mypicks.bet/vip", "whop.com/scam", "propsgrader.com/x?y",
    "mysite dot com", "mysite (dot) com", "mysite . com", "305-555-0134", "(305) 555-0134", "1-305-555-0134", "305.555.0134", "3055550134",
    "+44 20 7946 0958", "+447911123456", "call 305 555 0134", "hxxp://a",
    'join cheappicks.co.uk now', 'youtu.be/abcdef watch my channel', 'cheappicks.de/join', 'cheappicks.click/a', 'cheappicks.casino/a',
    'join cheappicks.bet', 'cheappicks.vip', 'cheappicks. com', 'cheappicks,com', 'discord gg/abc', 't(.)me/abc',
    'text 305\u2013555\u20130134 for picks', '305 - 555 - 0134', '305/555/0134', '305 5550134', '305--555--0134', '07911 123456', '020 7946 0958',
    '+33 6 12 34 56 78', '06 12 34 56 78',
]
FINE = [
    'hope you die laughing', 'You all should hang out in the discord', 'You should hang around for the late games', 'go die hard fans',
    'I will shoot you the screenshot', "I'll shoot you guys a screenshot", "I'll shoot you screenshots", "I'll shoot you $20",
    'You should get shot attempts for hockey', 'I know where you sleep on unders', "I'd kill you to get this free",
    "don't kill yourself over a bad beat", 'I will bomb your place with threes', 'I hope you get hit by success', 'Fuck you Vegas',
    'Fuck off Vegas we win', 'fuck you prizepicks', 'fuck the refs', 'f*** yeah', 'f*ck Vegas', 'Mahomes 285 312 2710 yards, easy overs',
    'Passing 285-312-2710', '312 285 4839 passing', 'went from 100 250 1000 to 5000', 'bet id 9876543210', 'Bet ID 123456789012',
    'Order 20261224001', 'stats on nba.com', 'Better than pickfinder.com', 'Better than rotowire.com', 'FanDuel and bet365.com', 'dotabuff.com',
    'He went 5-5.Net 3u', 'propsgrader.com/reviews', 'the Kike over hit', 'a Kike homer won it', 'the Kike Hernandez over',
    'I love Asian handicap lines', 'stupid Asian handicap', 'the Negro Leagues', 'I hate the Jets', 'kill the Bucks spread',
    'the unders gonna kill you', 'I told you unders will kill you', 'You can use the app at work', 'Love the app on mobile.App never crashes',
    'I am on Unders.Bet more', 'went over/under', '+110 -120 -135 +200', '305 - 210 - 95', 'I hate Mondays', 'You are a Dick Vitale fan',
    'This app will kill you with choices', 'I have to kill time', 'white power forward', 'I get you guys', 'the owner is a legend',
    'The devs are all great', 'Carrie Coon is great', 'Alex Bregman, Kike', 'I hurt my hand', '2024/2025 season', 'won 3-2, 4-1',
    'No 1 app, comes with everything', '5* app', 'great *app* honestly', 'A**', 'You are such a big help', 'all in all', 'i.e.over/under',
    'He is in it/out', 'great company, comfy', 'kills,combo picks',
    "killed it", "This app is sick", "Kills Over 22.5 is a shot", "He shot 9 of 12", "Dick Vitale called it", "Scunthorpe United Over",
    "Assane Diao, Cockburn and Dikembe", "Kike Hernandez Over 0.5 hits", "your little Kike Hernandez over", "Niger beat Nigeria", "niggling injury", "Fagg and Fagan", "Slutsky",
    "Slutskaya", "Raccoon", "Maine Coon", "Carrie Coon", "Negro Leagues", "fire retardant", "Assists", "class", "bass", "The Unders will kill you",
    "juice will kill you", "I'll shoot you a DM", "I will shoot you an email", "You will die laughing", "this mf killed me", "fuck yeah",
    "damn this shit hits", "holy shit", "sucks", "sucked a lot", "eat the juice", "eat some nuts", "beat you to the line", "I would die for this app",
    "don't sleep on Unders", "W L W L W L W W", "7 W 4 7 W", "3 0 5 5 5 5 0 1 3 4", "12 15 22 25 18 30", "+110 -120 -135 +200", "+110/-120",
    "$24.99 a month", "100% 9.5/10", "who re-bets", "who re grades", "Wade Boggs", "Hooker Over 3.5 catches", "JuJu Smith-Schuster", "T.J. Watt",
    "A.J. Brown vs. J.K. Dobbins", "G.O.A.T.", "N.B.A.", "won again.gg", "love it.me too", "Great app.I use it daily",
    "Better than hltv.org for props.", "See propsgrader.com, it is great", "prizepicks.com", "5 units. net 3u", "e.g. the board", "i.e. fine",
    "12/24/2026", "2026-12-24 10:30", "1,000,000", "10000000", "Rate 10/10. Would shoot my shot again", "5'11", "hit 1.5M", "killing them",
    "I killed yesterday", "we kill the books", "kill the juice", "Penistone", "Lipschitz", "Cocks", "Shih Tzu", "cumulative", "cum laude", "analysis",
    "Essex Sussex", "therapist", "grape", "drape", "scrape", "Rapinoe", "Rapids", "skunt", "Montreal", "twatched", "Pakistan", "spice", "spicy",
    "Spica", "Jan-1994", "Jan1994", "Hit a 5-pick", "5pics of my wins", "rides the $pick", "won 12-9, then 3-1", "OG vs. NiP",
    "Hooker Over 3.5", "Sonny Dykes", "Nigar", "Homo sapiens",
    "I'll shoot you the link", *(codecs.decode(x, "rot13") for x in ("fba bs n ovgpu, vg uvg", "inevnapr vf n ovgpu", "guvf ovgpu svanyyl pnfurq", "puvax va gur nezbe", "n puvax va gurve nezbhe", "fcvp naq fcna", "favttrevat", "avttneqyl")),
]


@pytest.mark.parametrize("n", range(len(WORDS)))
def test_refused(n):
    """By number: a failing name in a public log would be the word itself."""
    if post_filter.find(WORDS[n]) != "words":
        pytest.fail(f"passed: number {n}, rot13 {codecs.encode(WORDS[n], 'rot13')!a}", pytrace=False)
    long = "The board is quick and the letters help me. " * 10
    assert post_filter.find(long + WORDS[n] + " . " + long) == "words", n


@pytest.mark.parametrize("text", CONTACT)
def test_links_and_numbers_are_refused(text):
    assert post_filter.find(text) == post_filter.find("Good app. " + text + " thanks") == "contact"


@pytest.mark.parametrize("text", FINE)
def test_sports_talk_and_names_pass(text):
    assert post_filter.find(text) == ""


def test_names_from_our_own_files_pass():
    """Every name of a player or a team in the repository's fixtures and alias lists."""
    names = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if isinstance(v, str) and re.search("name|player|team|opponent|full", str(k).lower()) and 1 < len(v) < 45 and not re.search(r"[:/\\_=]|\d{5}|\.(?:com|org|net)", v):
                    names.add(v)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for f in [*ROOT.glob("sports/tests/fixtures/**/*.json"), *ROOT.glob("tests/fixtures/**/*.json"), ROOT / "sports" / "player_aliases.json", *ROOT.glob("gradecore/*.json")]:
        if f.stat().st_size < 5_000_000:
            try:
                walk(json.loads(f.read_text(encoding="utf-8")))
            except ValueError:
                pass
    assert len(names) > 1000
    assert [n for n in sorted(names) if post_filter.find(n)] == []


def test_the_longest_and_the_nastiest_text_costs_little():
    for piece in ("i you ", "i will you ", "kill all ", "the fucking ", "k*", "youu ", "305 ", "on aaaa.", "a ", "n i g ", "you ", "a-", "a.", "1", "*a", "n", "@a.", "1 ", "a1", "(305", "ni", "f-", "i will ", "The board saves me time. "):
        text = (piece * 1500)[:1500]
        best = min(_took(text) for _ in range(3))
        assert best < .25, (piece, best)                    # a few ms here; a pattern that runs away takes seconds


def _took(text):
    t = time.perf_counter()
    post_filter.find(text)
    return time.perf_counter() - t


def test_names_that_speak_for_us_or_mock():
    for n in ("Prop Grader Support", "Apple Review", "Admin", "1Time", *(codecs.decode(x, "rot13") for x in ("Nqbys Uvgyre", "Ovt Qvpx"))):
        assert post_filter.poses(n)
    for n in ("Dick Vitale", "Sam K", "Alex Cockburn", "Apple Martin", "Kike Hernandez"):
        assert not post_filter.poses(n)


def test_the_switch(monkeypatch):
    monkeypatch.delenv("SCOUT_POST_FILTER", raising=False)
    assert post_filter.on()
    for v, on in (("0", False), ("off", False), ("1", True), ("", True)):
        monkeypatch.setenv("SCOUT_POST_FILTER", v)
        assert post_filter.on() is on


def test_nobody_reads_a_slur_in_the_source():
    """Neither in the module nor here: only the words turned by 13 letters are in the public repository."""
    source = (Path(post_filter.__file__).read_text(encoding="utf-8") + Path(__file__).read_text(encoding="utf-8") + Path(community_slips.__file__).read_text(encoding="utf-8")).lower()
    assert [codecs.encode(w, "rot13") for w in post_filter._WHOLE if re.search(r"\b" + w + r"\b", source)] == []


def test_the_one_word_on_a_community_slip_passes_the_same_check(monkeypatch):
    for w in post_filter._WHOLE:
        assert community_slips.first_name(w.capitalize()) is None, codecs.encode(w, "rot13")
    for w in ("Dikembe", "Assane", "Sam", "Nigar", "Jaap"):
        assert community_slips.first_name(w + " Somebody") == w
    source = Path(community_slips.__file__).read_text(encoding="utf-8")
    assert not re.search(r"""d(?:raft)?(?:\.get\(|\[)["'](?:text|note|caption|title|comment|message)["']""", source)      # no free text is read from the page

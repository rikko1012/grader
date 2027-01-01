"""Bounded, isolated soccer / tennis history ingestion and exact-match research.

Nothing in this module publishes probabilities or feeds existing sport models.
Historical downloads are known when collected, never backdated to match day.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import unicodedata

from . import expansion_board as boards, net, store
from .contracts import now_utc, parse_utc
from .expansion import BASE_COMPETITIONS, COMPETITIONS, isolated_database, parse_scoreboard
from .expansion_soccer import parse_summary, parse_context
from . import soccer_final, expansion_retries as retries
from .expansion_offers import tour_label


def normalized(value):
    # A soccer board repeats team and player labels across many props.
    # Cache small strings only. Never cache a mutable fixture or its status.
    text = str(value or '')
    return _name(text) if len(text) <= 160 else _name.__wrapped__(text)


@lru_cache(maxsize=4096)
def _name(value):
    # Full names only: accent/case/punctuation equivalence, never initials,
    # substring guesses or fuzzy matching to a more famous player.
    return ' '.join(re.sub(r'[^\w\s]', ' ', ''.join(c for c in unicodedata.normalize(
        'NFKD', str(value or '')) if not unicodedata.combining(c))).casefold().split())


_STOP = {'requested': False}      # sg-stability: set by SIGTERM (deploy) - the run stops requesting and checkpoints


def stopping():
    return _STOP['requested']


def _write_catalog(f, value):
    """Keep the streaming memory bound but let the C encoder write each match.

    json.dump iterates one Python token at a time, including every player
    and team in every stored match. Never buffer a second whole catalog.
    """
    mapping = type(value) is dict and all(type(k) is str for k in value)
    if not mapping and type(value) is not list:
        json.dump(value, f, separators=(',', ':'), allow_nan=False)
        return
    encode = json.JSONEncoder(separators=(',', ':'), allow_nan=False).encode
    f.write('{' if mapping else '[')
    for i, entry in enumerate(value):
        if i:
            f.write(',')
        if mapping:
            f.write(encode(entry))
            f.write(':')
            entry = value[entry]
        f.write(encode(entry))
    f.write('}' if mapping else ']')


def _same_catalog(path, value):
    """Compare the exact on-disk JSON one game at a time, under the history lock.

    Byte equality matters here. An equality check on the decoded dictionaries
    would also accept a changed boolean, number type or field order. Never use
    this for the results clock or the publication document itself.
    """
    class Different(Exception):
        pass

    class Compare:
        def write(self, chunk):
            if source.read(len(chunk)) != chunk.encode('ascii'):
                raise Different

    try:
        with path.open('rb', buffering=65536) as source:
            _write_catalog(Compare(), value)
            return not source.read(1)
    except (OSError, Different):
        return False


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='history-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            if path.name in ('matches.json', 'current-matches.json') and os.getenv('SPORTS_CATALOG_WRITE_1228', '1') == '1':
                _write_catalog(f, value)
            else:
                json.dump(value, f, separators=(',', ':'), allow_nan=False)
            f.flush()
            os.fsync(f.fileno())            # sg-stability: a crash right after the rename never leaves an empty file
        _replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.unlink(temp)
            except PermissionError:         # prove-663: never fail a job on the leftover temp (swept as *.tmp)
                pass


REPLACE_RETRIES = (0.05, 0.1, 0.2, 0.4, 0.8)


def _replace(temp, path):
    """prove-663 (local fault injection + memory runs on Windows, 2026-11-21): a scanner holding the target or temp file
    for a moment fails os.replace with a sharing violation (WinError 32 / PermissionError) and the soccer job stopped.
    Retried for up to 1.55 s, then raised as before. On Linux (production) a rename does not fail this way."""
    for wait in REPLACE_RETRIES:
        try:
            return os.replace(temp, path)
        except PermissionError:
            time.sleep(wait)
    return os.replace(temp, path)


# League IDs verified from each ESPN scoreboard league header on 2026-11-17.
# Future fixtures often omit the league links but retain this source UID.
SOCCER_LEAGUE_IDS = {'700': 'eng.1', '740': 'esp.1', '720': 'ger.1', '730': 'ita.1', '710': 'fra.1', '770': 'usa.1', '630': 'bra.1', '745': 'arg.1', '760': 'mex.1', '725': 'ned.1', '715': 'por.1', '735': 'sco.1', '3901': 'bel.1', '3946': 'tur.1', '775': 'uefa.champions', '3922': 'fifa.friendly', '2395': 'uefa.nations', '786': 'fifa.worldq.uefa', '787': 'fifa.worldq.conmebol', '788': 'fifa.worldq.concacaf', '789': 'fifa.worldq.afc', '790': 'fifa.worldq.caf', '606': 'fifa.world', '19267': 'concacaf.nations.league'}
SOCCER_LEAGUE_IDS.update({
    # 2026-11-18: each id read from that slug's own scoreboard league header (sources_1118/probe/espn_slug_ids.json).
    # Unverified ids (NCAA, U-17 World Cup, Women's FA Cup, Taça de Portugal, play-offs) stay out - never guessed.
    '3914': 'eng.2', '3915': 'eng.3', '3916': 'eng.4', '3917': 'eng.5', '3927': 'ger.2', '3931': 'ita.2',
    '3921': 'esp.2', '3926': 'fra.2', '3933': 'ned.2', '3940': 'sco.2', '3907': 'aut.1', '3944': 'sui.1',
    '3913': 'den.1', '3960': 'nor.1', '3945': 'swe.1', '3955': 'gre.1', '3939': 'rus.1', '750': 'jpn.1',
    '3906': 'aus.1', '21231': 'ksa.1', '8376': 'chn.1', '4002': 'usa.usl.1', '8301': 'usa.nwsl',
    '776': 'uefa.europa', '20296': 'uefa.europa.conf', '3918': 'eng.fa', '3920': 'eng.league_cup',
    '3951': 'esp.copa_del_rey', '3954': 'ger.dfb_pokal', '3956': 'ita.coppa_italia', '3952': 'fra.coupe_de_france',
    '3903': 'arg.2', '3932': 'mex.2', '4007': 'bra.2', '650': 'col.1', '640': 'chi.1', '670': 'per.1',
    '680': 'uru.1', '660': 'ecu.1', '3934': 'par.1', '620': 'bol.1', '3949': 'ven.1', '8097': 'eng.w.1',
    '20956': 'esp.w.1', '19945': 'ned.w.1', '20955': 'fra.w.1', '23633': 'usa.w.usl.1', '19834': 'club.friendly',
    '19483': 'uefa.wchampions', '20381': 'esp.copa_de_la_reina', '23390': 'eng.w.league_cup', '23541': 'mex.w.1',
    '8316': 'ind.1', '18505': 'ind.2', '23284': 'bol.copa', '5699': 'concacaf.champions',
    '783': 'conmebol.libertadores', '5454': 'conmebol.sudamericana', '3902': 'afc.champions',
    '2391': 'caf.champions', '3930': 'irl.1', '3963': 'wal.1', '10750': 'isr.1', '5346': 'cyp.1', '5347': 'cze.1',
    '10747': 'rou.1', '3937': 'rsa.1', '8101': 'ger.super_cup', '8339': 'idn.1', '8344': 'tha.1', '8340': 'mys.1',
    '4005': 'crc.1', '3929': 'hon.1', '3928': 'gua.1', '3943': 'slv.1', '8347': 'jam.1', '18992': 'aus.w.1',
})


def soccer_competition(event):
    found = set()
    source_uid = re.search(r'(?:^|~)l:(\d+)(?:~|$)', event.get('uid') or '')
    if source_uid and source_uid[1] in SOCCER_LEAGUE_IDS:
        found.add(SOCCER_LEAGUE_IDS[source_uid[1]])
    for link in event.get('links') or []:
        match = re.search(r'/league/([a-z0-9.]+)(?:[/?#]|$)', link.get('href') or '')
        if match and COMPETITIONS.get(match[1], (None,))[0] == 'soccer':
            found.add(match[1])
    return next(iter(found)) if len(found) == 1 else None


def roster_identity(summary, match):
    """Match-specific roster facts, not inferred starts or historical membership."""
    competition = (summary.get('header', {}).get('league') or {}).get('slug')
    if competition != match['competition']:
        return []
    event_id = match['event_id'].split(':')[-2]
    if str(summary.get('header', {}).get('id')) != event_id:
        return []
    teams = {p['id'].split(':')[-1] for p in match['participants']}
    rows = []
    for roster in summary.get('rosters') or []:
        team = str((roster.get('team') or {}).get('id') or '')
        if team not in teams:
            continue
        for item in roster.get('roster') or []:
            p = item.get('athlete') or {}
            if p.get('id') and p.get('displayName'):
                rows.append({'id': f"soccer:player:espn:{p['id']}", 'name': p['displayName'],
                             'team_id': f'soccer:team:espn:{team}'})
    return rows


def _team_sets(offer):
    """Exact normalized names per offered team (PrizePicks: one name each; Underdog: its full / short / code
    names). -> ([set_a, set_b], own_set) or None. Exact equality only, never fuzzy."""
    teams = offer.get('teams') or []
    if len(teams) != 2 or not all(teams):
        return None
    extra = offer.get('team_aliases') or [[], []]
    if len(extra) != 2:
        return None
    sets = [({normalized(teams[i])} | {normalized(x) for x in extra[i] or []}) - {''} for i in range(2)]
    # close-1120: 'team_names' = the book's own full name of the player's team (PrizePicks team_name, set only when
    # the short label is neither side's name) - an exact equality like the rest, never a prefix
    own = {normalized(offer.get('team'))} | {normalized(x) for x in offer.get('team_names') or []}
    mine = [s for s in sets if own & s]
    return sets, (mine[0] if len(mine) == 1 else own)


# soccer-grades-1120: book team labels that are not one of ESPN's three names, each CHECKED by hand against a live
# fixture (PrizePicks tab 82, 2026-11-20 raw pulls in cs2_scout_ops/logs/soccer_grades_1120/): same kick-off, the other
# side matched exactly, one ESPN fixture at that time. Exact labels only - never a prefix, never fuzzy; a label that was
# not seen live is not listed.
BOOK_TEAM_ALIASES = {
    # Verified against production PP offers and ESPN fixtures on 2026-11-27:
    # 401892133 08:40Z, 401900870 14:20Z, 401900872 12:15Z.
    # IDs, opponent and kickoff still have to match; no prefix/fuzzy matching.
    'soccer:team:espn:11143': ('Melbourne City',),
    'soccer:team:espn:21827': ('Fayha',),
    'soccer:team:espn:21829': ('Khaleej',),
    'soccer:team:espn:22022': ('Al-Qadsiah', 'Qadsiah'),
    # Nov 25 UCL fixtures 401915293 (17:45Z) and 401915377 (20:00Z), verified in both feeds.
    'soccer:team:espn:494': ('Slavia',),
    'soccer:team:espn:132': ('FC Bayern',),
    # Verified 2026-11-24: PP Shabab/Abha at 11-26 15:05Z matches ESPN 401900443;
    # PP NEOM/Ittihad also matches ESPN's 11-27 17:30Z fixture exactly.
    'soccer:team:espn:793': ('Shabab',),
    'soccer:team:espn:2276': ('Ittihad',),
    'soccer:team:espn:5328': ('Mel Victory',),            # Melbourne Victory  (v Auckland FC, 2026-11-21 04:00Z)
    'soccer:team:espn:5322': ('Perth',),                  # Perth Glory FC     (v CC Mariners, 2026-11-21 06:00Z)
    'soccer:team:espn:5325': ('Central Coast',),          # Central Coast Mariners FC (same fixture)
    'soccer:team:espn:5327': ('Sydney',),                 # Sydney FC          (v Brisbane Roar, 2026-11-21 08:40Z)
    'soccer:team:espn:13696': ('Wanderers',),             # Western Sydney Wanderers FC (v Adelaide Utd, 2026-11-20 08:40Z)
    # close-1120 (PrizePicks Liga MX tab 536, raw pull 2026-11-20 21:18Z; ESPN mex.1 lists the club by its short name only)
    'soccer:team:espn:225': ('Santos Laguna',),           # Santos (v León exact, 2026-11-21 23:00Z, the only mex.1 fixture then)
    'soccer:team:espn:227': ('Club América',),            # América (v Tigres UANL exact, 2026-11-22 03:00Z, the only one)
    # close-1120 final e2e (PrizePicks LaLiga tab 531, raw pull 2026-11-21 01:50Z: team 'Celta', team_name 'Celta de Vigo')
    'soccer:team:espn:85': ('Celta',),                    # Celta Vigo (v Real Madrid exact, 2026-11-21 20:00Z, the only esp.1 fixture then)
    # fix-expid-1220 (sweep 2026-12-20 ST-4 / ST-10, board + ESPN scoreboard reads 02:09-02:13Z):
    # PrizePicks event 206106 "M'gladbach" v 'Schalke 04' (exact = ESPN 133) at 2026-12-20 18:30Z = ESPN ger.1 401884693,
    # the only ger.1 fixture at that time; ESPN 268 is 'Borussia Mönchengladbach' / 'Gladbach' / 'BMG'.
    'soccer:team:espn:268': ("M'gladbach",),
    # PrizePicks event 205986 'Newcastle' v 'Adelaide Utd' (exact = ESPN 5321 short name) = ESPN aus.1 401892118
    # 2026-12-20 08:00Z, the only aus.1 fixture that day; ESPN 5323 is 'Newcastle Jets' / 'Newcastle Jets' / 'NEW'.
    # Newcastle United (eng.1) is another ESPN id: this label pairs only with a fixture team 5323 plays in.
    'soccer:team:espn:5323': ('Newcastle',),
}


# soccer-grades-1120: book PLAYER labels that are not ESPN's display name, each CHECKED by hand on 2026-11-20 against
# the ESPN team roster of the matched fixture (raw roster pulls in cs2_scout_ops/logs/soccer_grades_1120/gaps_1120/):
# same team, same listed position, the only roster player with that surname. Exact labels only - never a prefix, a
# first-name rule or fuzzy matching; a label not seen live is not listed.
BOOK_PLAYER_ALIASES = {
    # 2026-11-27 PP NEOM/Ittihad, exact roster IDs of the matched fixture.
    # NEOM roster and SPL player profile agree on Al Hejji's team/position;
    # Masouras and Abdi are the provider's alternate spellings/order.
    'soccer:player:espn:239483': ('Giorgos Masouras',),
    'soccer:player:espn:357660': ('Alaa Al Hejji',),
    'soccer:player:espn:268468': ('Faris Abdi',),
    # tennis: 365Scores 'Jay Dylan Hara Friend' (short name 'Jay Dylan Friend'), Underdog 'Jay Friend' - Challenger Kobe
    # semi-final, both listed at 2026-11-21 02:00Z, the opponent 'Liam Broady' exact in both. (Meligeni Alves /
    # Pucinelli de Almeida resolve from 365Scores' own long names, no hand label.)
    'atp:player:365scores:79200': ('Jay Friend',),
    'soccer:player:espn:263224': ('Juan Purata',),          # Juanjo Purata, Atlas, Defender (v Juarez 2026-11-21 03:00Z)
    'soccer:player:espn:235122': ('Juan Vargas',),          # Juan Pablo Vargas, Puebla, Defender (v San Luis 01:00Z)
    'soccer:player:espn:350647': ('Alexander Robinson',),   # Alex Robinson, Macarthur FC, Goalkeeper (v Wellington)
    'soccer:player:espn:313058': ('José Eulogio',),         # Jose Eulogio Téllez, Pachuca, Goalkeeper (v Toluca 11-21)
    # A-League (PrizePicks tab 82 labels, 2026-11-21 fixtures; book role Attacker = ESPN Forward)
    'soccer:player:espn:251930': ('Harry Sawyer',),         # Harrison Sawyer, Melbourne Victory, Forward (v Auckland)
    'soccer:player:espn:176886': ('Luis Felipe Gallegos',),  # Felipe Gallegos, Auckland FC, Midfielder (v Mel Victory)
    'soccer:player:espn:3141853': ('Presley Ortiz',),       # Presley Lucien Ortiz, Central Coast, Forward (v Perth)
    'soccer:player:espn:3141854': ('Alexander Bolton',),    # Alexander Jesse Bolton, Central Coast, Defender (v Perth)
    'soccer:player:espn:374882': ('Joe Lacey',),            # Joseph Lacey, Sydney FC, Midfielder (v Brisbane)
    'soccer:player:espn:412224': ('Dimitri Valkanis',),     # Dimitrios Valkanis, Brisbane Roar, Defender (v Sydney)
    # close-1120 (PrizePicks Liga MX tab 536; ESPN rosters pulled 2026-11-20 in cs2_scout_ops/logs/soccer_grades_1120/close/espn_rosters)
    'soccer:player:espn:110987': ('Fran Villalba',),        # Francisco Villalba, Santos, Midfielder (v León 11-21 23:00Z)
    'soccer:player:espn:82782': ('Santiago Ramos Mingo',),  # Santiago Ramos, América, Defender (v Tigres 11-22 03:00Z)
    'soccer:player:espn:200101': ('Luis Malagón',),         # Ángel Malagón, América, Goalkeeper (same fixture)
    # close-1120 final e2e (PrizePicks Ligue 1 tab 535, raw pull 2026-11-21 01:52Z, position Goalkeeper)
    'soccer:player:espn:248699': ('Matvey Safonov',),       # Matvei Safonov, Paris Saint-Germain, Goalkeeper (v Nice 11-21 16:15Z)
    'soccer:player:espn:144720': ('Ionut Radu',),           # Andrei Radu (Ionuț Andrei Radu), Celta Vigo, Goalkeeper (v Real Madrid 11-21 20:00Z; tab 531)
}


# Exact fixture labels present on the 2026-12-13 board. ESPN 401884702
# (18:30 UTC) and 401880096 (14:00 UTC). Both club IDs, the opponent,
# the unique kickoff and a player on the offered team are still required.
_CLUB_1213 = {
    'soccer:team:espn:131': 'Bayer 04',
    'soccer:team:espn:314': 'Lincoln',
    'soccer:team:espn:381': 'Norwich',
    'soccer:team:espn:393': 'Forest',  # Nottingham Forest vs Sunderland, 401878741
}

# An ID translation is scoped to the book, spelling, league AND club. The
# ESPN roster must independently contain this exact ID and display name.
# See docs/soccer_link_check_1213.md for sources, collisions and rollback.
_PLAYER_1213 = {
    # Verified 17 Dec 2026 on the Dec 19–20 ESPN scoreboards, team rosters and
    # Underdog appearances: fixture, unique squad number, position and nation.
    # These are individual spelling translations, never a runtime jersey match.
    # Additional first-party checks on the less obvious names:
    # https://ea.atalanta.it/news/welcome-ederson/
    # https://www.levanteud.com/jugadores/dela
    # https://schalke04.de/kader-2026-2027/
    # https://www.elchecf.es/noticias/fer-nino-gol-y-trabajo-para-el-ataque-del-elche-cf
    'soccer:underdog:f8d25cb9-f527-4965-be0f-79d525743497':
        ('Alisson', 'eng.1', 'soccer:team:espn:364', 'soccer:player:espn:196876', 'Alisson Becker'),
    'soccer:underdog:9b66ea6c-2b8b-4b01-84e5-88dfebd42569':
        ('Florentino Luis', 'eng.1', 'soccer:team:espn:373', 'soccer:player:espn:256607', 'Florentino'),
    'soccer:underdog:f67e492e-cd02-45a5-b015-00a7aadff44b':
        ('Alvaro Garcia Rivera', 'esp.1', 'soccer:team:espn:101', 'soccer:player:espn:125200', '\xc1lvaro Garc\xeda'),
    'soccer:underdog:c0be6013-f6a1-4d9f-be03-1f7213c44bc8':
        ('Carlos Romero Serrano', 'esp.1', 'soccer:team:espn:102', 'soccer:player:espn:271904', 'Carlos Romero'),
    'soccer:underdog:e9b06ae1-a944-4602-8a94-12019deb07c0':
        ('Dela', 'esp.1', 'soccer:team:espn:1538', 'soccer:player:espn:276841', 'Adri\xe1n de la Fuente'),
    'soccer:underdog:dcbfb16e-fd98-400b-be5b-665f7057e7b5':
        ('Ivan Romero de Avila Araque', 'esp.1', 'soccer:team:espn:1538', 'soccer:player:espn:311054', 'Iv\xe1n Romero'),
    'soccer:underdog:bb959ffc-3d80-4269-94cc-58eb5343824c':
        ('Nacho Perez Gomez', 'esp.1', 'soccer:team:espn:1538', 'soccer:player:espn:409383', 'Nacho P\xe9rez'),
    'soccer:underdog:e5b5aa5e-8690-4303-b12a-4571eeb77b4f':
        ('Fernando Nino', 'esp.1', 'soccer:team:espn:3751', 'soccer:player:espn:301684', 'Fer Ni\xf1o'),
    'soccer:underdog:d04b3e2e-0757-43b4-af7c-76f3844cbf9a':
        ('Iker Luque Sierra', 'esp.1', 'soccer:team:espn:87', 'soccer:player:espn:417258', 'Iker Luque'),
    'soccer:underdog:bce39602-290b-480d-9e70-1eed566bdeea':
        ('Isak Bergmann Johannesson', 'ger.1', 'soccer:team:espn:122', 'soccer:player:espn:286815', '\xcdsak J\xf3hannesson'),
    'soccer:underdog:75073e79-5668-4a96-9b3b-0a23e9d27fa0':
        ('Kouakou Joane Gadou', 'ger.1', 'soccer:team:espn:124', 'soccer:player:espn:371500', 'Kouakou Gadou'),
    'soccer:underdog:c31637f8-a492-4ce5-ba79-d709af7f271c':
        ('Noel Aseko Nkili', 'ger.1', 'soccer:team:espn:125', 'soccer:player:espn:352179', 'No\xebl As\xe9ko'),
    'soccer:underdog:0845b160-2bf8-4b51-aeed-558f81a378fe':
        ('Ezequiel Fernandez Carballo', 'ger.1', 'soccer:team:espn:131', 'soccer:player:espn:364080', 'Ezequiel Fern\xe1ndez'),
    'soccer:underdog:579be9fb-cb51-484c-947e-f938d950022c':
        ('Soufiane El-Faouzi', 'ger.1', 'soccer:team:espn:133', 'soccer:player:espn:318343', 'Soufian El-Faouzi'),
    'soccer:underdog:a99a42b5-6d31-4084-9e37-c79909ff176f':
        ('Dan Zagadou', 'ger.1', 'soccer:team:espn:134', 'soccer:player:espn:258870', 'Dan-Axel Zagadou'),
    'soccer:underdog:31dc3bb8-3d7f-432b-9608-2f24c559cc2d':
        ('Abdulay Juma Bah', 'ger.1', 'soccer:team:espn:3841', 'soccer:player:espn:370703', 'Juma Bah'),
    'soccer:underdog:4c48c81b-9da2-40fd-b94e-b98285d0b463':
        ('Ederson Silva', 'ita.1', 'soccer:team:espn:105', 'soccer:player:espn:278210', '\xc9derson'),
    'soccer:underdog:bc7bcf09-4633-42a0-86b9-ef9a2bcb669c':
        ('Jose David Romero', 'ita.1', 'soccer:team:espn:115', 'soccer:player:espn:301980', 'Jos\xe9 Romero'),
    'soccer:underdog:c23d9075-2a0f-4622-a046-3d798800c8f2':
        ('Eray Coemert', 'ita.1', 'soccer:team:espn:239', 'soccer:player:espn:231697', 'Eray C\xf6mert'),
    'soccer:underdog:e6322e24-869a-47bd-8b12-1163ca80be63':
        ('Assane Diao Diaoune', 'ita.1', 'soccer:team:espn:2572', 'soccer:player:espn:364742', 'Assane Diao'),
    # Verified in the two ESPN rosters for 401884692 (Dec 19, 14:30 UTC).
    # SV Elversberg also confirms Francis Onyeka's spelling and squad no. 40.
    # https://sv07elversberg.de/francis-onyeka-kommt-auf-leihbasis-aus-leverkusen/
    # These translate identifiers only. The book and source roles stay distinct.
    'soccer:underdog:b24e3f0b-fda4-4854-9098-37c9307d6591':
        ('Francis Onyeka', 'ger.1', 'soccer:team:espn:10388', 'soccer:player:espn:379180', 'Francis-Ikechukwu Onyeka'),
    'soccer:underdog:68a26954-4281-47a4-b6e7-162d21bb55bd':
        ('Lukas Pinckert', 'ger.1', 'soccer:team:espn:10388', 'soccer:player:espn:341826', 'Lukas Finn Pinckert'),
    'soccer:underdog:7e29600a-6ff0-4121-b52d-c51a8dd476db':
        ('Albert Gronbaek', 'ger.1', 'soccer:team:espn:127', 'soccer:player:espn:297750', 'Albert Gr\xf8nbaek'),
    'soccer:underdog:786d42dd-d562-4447-a74b-1a1301b71217':
        ('David Moller Wolfe', 'ger.1', 'soccer:team:espn:127', 'soccer:player:espn:313361', 'David M\xf8ller Wolfe'),
    'soccer:underdog:94dedb2b-b4a5-4e9f-9d15-bcdf205bf42a':
        ('Alexander Rossing-Lelesiit', 'ger.1', 'soccer:team:espn:127', 'soccer:player:espn:384471',
         'Alexander R\xf8ssing-Lelesiit'),
    # Verified 14 Dec from Underdog, both ESPN rosters, the club names and DOB.
    # https://www.rcdespanyol.com/en/teams/rcd-espanyol/marcos/4104
    'soccer:underdog:7e5d9d43-c039-4492-b446-416d9aff7482':
        ('Marcos Fernandez Sanchez', 'esp.1', 'soccer:team:espn:88',
         'soccer:player:espn:354621', 'Marcos Fern\xe1ndez'),
    # https://rbleipzig.com/en/teams/maenner/romulo
    'soccer:underdog:88885f11-468f-4827-8127-1d3cfd022f22':
        ('Romulo Cardoso', 'ger.1', 'soccer:team:espn:11420', 'soccer:player:espn:324766', 'R\xf4mulo'),
    # https://theanalyst.com/players/5193/jobe-bellingham
    'soccer:underdog:6a9fac12-81dc-4322-8ea6-c7b7a9a4de14':
        ('Jobe Samuel Bellingham', 'ger.1', 'soccer:team:espn:124', 'soccer:player:espn:324820', 'Jobe Bellingham'),
    'soccer:prizepicks:274749':
        ('Rob Street', 'eng.2', 'soccer:team:espn:314', 'soccer:player:espn:312940', 'Robert Street'),
    'soccer:prizepicks:355736':
        ('Francesco Pio Esposito', 'ita.1', 'soccer:team:espn:110', 'soccer:player:espn:362674', 'Pio Esposito'),
    'soccer:underdog:049e5347-94b4-4565-a153-ca0346f0e0c2':
        ('Martin Odegaard', 'eng.1', 'soccer:team:espn:359', 'soccer:player:espn:203669', 'Martin \xd8degaard'),
    'soccer:underdog:04a5cb7d-2d54-450e-8f9c-a2478bb68e56':
        ('Abner Vinicius', 'fra.1', 'soccer:team:espn:167', 'soccer:player:espn:285088', 'Abner'),
    'soccer:underdog:0d5153df-29c2-4938-bf4a-661f0ab5809b':
        ('Nico Williams Arthuer', 'esp.1', 'soccer:team:espn:93', 'soccer:player:espn:312146', 'Nico Williams'),
    'soccer:underdog:3da316e8-ea6b-4939-a170-b6fe7dd3d938':
        ('Christian Michel Kofane', 'ger.1', 'soccer:team:espn:131', 'soccer:player:espn:398709', 'Christian Kofane'),
    'soccer:underdog:4bd900b0-425b-40e1-b0f8-4a1d618c8489':
        ('Alex Grimaldo', 'esp.1', 'soccer:team:espn:1068', 'soccer:player:espn:166396', 'Alejandro Grimaldo'),
    'soccer:underdog:4da6bcaf-fedb-4d9e-b913-7d6e0e9839d9':
        ('Lautaro Javier Martinez', 'ita.1', 'soccer:team:espn:110', 'soccer:player:espn:219713', 'Lautaro Mart\xednez'),
    'soccer:underdog:5f75a2c0-abb2-401a-9be7-7097b9e2fdf6':
        ('Romano Floriani Mussolini', 'ita.1', 'soccer:team:espn:112', 'soccer:player:espn:330041', 'Romano Floriani'),
    'soccer:underdog:64aa40c1-eaee-42ef-9425-325030d1990e':
        ('Maxima Adeagan Goffi', 'fra.1', 'soccer:team:espn:166', 'soccer:player:espn:408359', 'Maxima Goffi'),
    'soccer:underdog:76cafed1-e52d-41e7-8981-ced73297f14e':
        ('Pierre-Emile Hojbjerg', 'fra.1', 'soccer:team:espn:176', 'soccer:player:espn:159543', 'Pierre-Emile H\xf8jbjerg'),
    'soccer:underdog:79dfce5b-eb7c-42fc-8b30-3d36eabba140':
        ('Afonso Bastardo Moreira', 'ger.1', 'soccer:team:espn:131', 'soccer:player:espn:361258', 'Afonso Moreira'),
    'soccer:underdog:8e21c429-882e-44cd-bd74-c9e1e38b27b6':
        ('Javier Hernandez', 'esp.1', 'soccer:team:espn:88', 'soccer:player:espn:367946', 'Javi Hernandez'),
    'soccer:underdog:8e4d0baa-b34c-4076-87d2-2dc4e2a38f30':
        ('Rasmus Hojlund', 'ita.1', 'soccer:team:espn:114', 'soccer:player:espn:309273', 'Rasmus H\xf8jlund'),
    'soccer:underdog:94519324-de84-4c2b-a1f3-b52234fd33c0':
        ('Nordi Mukiele Mulere', 'eng.1', 'soccer:team:espn:366', 'soccer:player:espn:214188', 'Nordi Mukiele'),
    'soccer:underdog:a865e565-fa2f-4b23-a441-e274b6b2fdfd':
        ('Andres Garcia Robledo', 'esp.1', 'soccer:team:espn:2922', 'soccer:player:espn:356080', 'Andr\xe9s Garc\xeda'),
    'soccer:underdog:adedadc8-35cc-401f-8cfa-d4e09006f317':
        ('Hamed Junior Traore', 'ita.1', 'soccer:team:espn:3263', 'soccer:player:espn:257058', 'Hamed Traor\xe9'),
    'soccer:underdog:d6f4f334-fdfc-41a9-9b08-482df30f031c':
        ('Dany Mota Carvalho', 'ita.1', 'soccer:team:espn:4007', 'soccer:player:espn:235453', 'Dany Mota'),
    'soccer:underdog:e8e4a31d-9e59-4e34-b6aa-74fae2ff3ca7':
        ('Jordy Makengo Basambundu', 'ger.1', 'soccer:team:espn:126', 'soccer:player:espn:367558', 'Jordy Makengo'),
    'soccer:underdog:eb7b32db-95fb-4f01-96b7-9562fb49b84c':
        ('Ngalayel Mukau', 'fra.1', 'soccer:team:espn:166', 'soccer:player:espn:345988', "Ngal'ayel Mukau"),
    # fix-expid-1220 (sweep 2026-12-20 ST-4 / ST-5): ESPN team rosters read 2026-12-20 02:12Z. Each book label adds a
    # middle or second surname to ESPN's display name; same club, same listed position, the only roster player with
    # that surname. 'Oscar' (Malaga), Ehizibue (Udinese) and Hidalgo (Alaves) are NOT listed: ambiguous / not on ESPN.
    'soccer:underdog:32ae3ffa-f3af-4e73-8ea1-51a3c265cca5':     # Fiorentina #25, Forward, born 2005-05-14
        ('Alieu Eybi Njie', 'ita.1', 'soccer:team:espn:109', 'soccer:player:espn:367743', 'Alieu Njie'),
    'soccer:underdog:d6df4e5c-e9ce-42b1-af9b-c9e338dfbccb':     # Cagliari #4, Midfielder, born 2006-06-17
        ('Alessandro Gianni Romano', 'ita.1', 'soccer:team:espn:2925', 'soccer:player:espn:6729', 'Alessandro Romano'),
    'soccer:underdog:47d21068-df56-45aa-b93e-8c93a56cf8ec':     # Cagliari #15, Defender, born 2005-05-30
        ('Juan Rodriguez Camejo', 'ita.1', 'soccer:team:espn:2925', 'soccer:player:espn:361506', 'Juan Rodr\xedguez'),
    'soccer:underdog:5aa95393-e75b-468d-8438-ed2b5194dd45':     # Malaga #25, Defender, born 1999-02-05
        ('Juan Berrocal Gonzalez', 'esp.1', 'soccer:team:espn:99', 'soccer:player:espn:262061', 'Juan Berrocal'),
    # The PrizePicks spelling of the Schalke player already verified above for Underdog (same ESPN id and name).
    'soccer:prizepicks:366823':
        ('Soufiane El-Faouzi', 'ger.1', 'soccer:team:espn:133', 'soccer:player:espn:318343', 'Soufian El-Faouzi'),
    # Provider spellings against ESPN club rosters and schedules on 2026-12-26.
    # Club, league, position and exact kickoff are checked again at resolution.
    'soccer:underdog:60d243f6-af1a-4cf7-b0ec-eb84c1d15228':
        ('Eli Junior Kroupi', 'eng.1', 'soccer:team:espn:349', 'soccer:player:espn:361809', 'Junior Kroupi'),
    'soccer:prizepicks:319385':
        ('Vitalii Mykolenko', 'eng.1', 'soccer:team:espn:368', 'soccer:player:espn:262594', 'Vitaliy Mykolenko'),
    'soccer:prizepicks:334670':
        ('Abdul Fatawu Issahaku', 'eng.1', 'soccer:team:espn:373', 'soccer:player:espn:318680', 'Fatawu Issahaku'),
    'soccer:prizepicks:231667':
        ('Ollie Scarles', 'eng.2', 'soccer:team:espn:371', 'soccer:player:espn:350502', 'Oliver Scarles'),
    'soccer:prizepicks:185021':
        ('Ben Brereton', 'eng.2', 'soccer:team:espn:398', 'soccer:player:espn:251701', 'Ben Brereton Díaz'),
    'soccer:prizepicks:298529':
        ('Sam Szmodics', 'eng.2', 'soccer:team:espn:374', 'soccer:player:espn:223547', 'Sammie Szmodics'),
    # 29 Dec. Exact provider IDs checked against both rosters for each
    # fixture. See docs/soccer_link_check_1213.md. No global transliteration.
    'soccer:underdog:72dbed1d-278e-412b-b5de-fd60f7f545e8':
        ('Jorgen Strand Larsen', 'eng.1', 'soccer:team:espn:384', 'soccer:player:espn:252747', 'Jørgen Strand Larsen'),
    'soccer:underdog:36fd666e-37e4-46f7-940f-28da1530a571':
        ('Treymaurice Nyoni', 'eng.1', 'soccer:team:espn:364', 'soccer:player:espn:356075', 'Trey Nyoni'),
    'soccer:prizepicks:354639':
        ('Luke Mitchell', 'aus.1', 'soccer:team:espn:8352', 'soccer:player:espn:5323864', 'Luke James Mitchell'),
    'soccer:prizepicks:354637':
        ('Dylan Gardiner', 'aus.1', 'soccer:team:espn:8352', 'soccer:player:espn:5323863', 'Dylan Richard Gardiner'),
    'soccer:prizepicks:353956':
        ('Tze-Xuan Loke', 'aus.1', 'soccer:team:espn:8352', 'soccer:player:espn:388502', 'Xuan Loke'),
    'soccer:prizepicks:332933':
        ('Tom Hamer', 'eng.2', 'soccer:team:espn:314', 'soccer:player:espn:263103', 'Thomas Hamer'),
    'soccer:prizepicks:206058':
        ('Mattie Pollock', 'eng.2', 'soccer:team:espn:395', 'soccer:player:espn:281721', 'Matthew Pollock'),
    'soccer:prizepicks:331363':
        ('Aune Heggebø', 'eng.2', 'soccer:team:espn:383', 'soccer:player:espn:272749', 'Aune Heggebo'),
    'soccer:prizepicks:332942':
        ('Felix Myhre', 'eng.2', 'soccer:team:espn:383', 'soccer:player:espn:251618', 'Felix Horn Myhre'),
    'soccer:prizepicks:331173':
        ('Chris Forino', 'eng.2', 'soccer:team:espn:358', 'soccer:player:espn:326207', 'Christian Forino Joseph'),
    'soccer:prizepicks:331579':
        ('Dom Ballard', 'eng.2', 'soccer:team:espn:333', 'soccer:player:espn:328040', 'Dominic Ballard'),
    'soccer:prizepicks:331118':
        ('Rob Atkinson', 'eng.2', 'soccer:team:espn:333', 'soccer:player:espn:41966', 'Robert Atkinson'),
}

_ROSTER_ROLES = {
    'soccer:underdog:60d243f6-af1a-4cf7-b0ec-eb84c1d15228': 'Forward',
    'soccer:prizepicks:319385': 'Defender', 'soccer:prizepicks:334670': 'Attacker',
    'soccer:prizepicks:231667': 'Defender', 'soccer:prizepicks:185021': 'Attacker',
    'soccer:prizepicks:298529': 'Attacker',
    'soccer:underdog:72dbed1d-278e-412b-b5de-fd60f7f545e8': 'Forward',
    'soccer:underdog:36fd666e-37e4-46f7-940f-28da1530a571': 'Midfielder',
    'soccer:prizepicks:354639': 'Midfielder',
    'soccer:prizepicks:354637': 'Defender',
    'soccer:prizepicks:353956': 'Attacker',
    'soccer:prizepicks:332933': 'Defender',
    'soccer:prizepicks:206058': 'Defender',
    'soccer:prizepicks:331363': 'Attacker',
    'soccer:prizepicks:332942': 'Midfielder',
    'soccer:prizepicks:331173': 'Defender',
    'soccer:prizepicks:331579': 'Attacker',
    'soccer:prizepicks:331118': 'Defender',
}


def verified_roster_links():
    return os.environ.get('SOCCER_VERIFIED_LINKS_1213', '1') == '1'


def _player_1213(offer, match, team, players):
    if not verified_roster_links() or offer.get('sport') != 'soccer':
        return None
    provider = str(offer.get('player_id') or '')
    checked = _PLAYER_1213.get(provider)
    if not checked or provider.split(':')[1] != offer.get('platform'):
        return None
    label, comp, club, pid, name = checked
    labels = {normalized(label)}
    if provider in _ROSTER_ROLES:
        labels.add(normalized(name))
    if (match['competition'] != comp or normalized(offer['player']) not in labels
            or team != club or parse_utc(match['start']) != parse_utc(offer['start'])):
        return None
    # Fail on a duplicated athlete or a conflicting transfer. Never select a
    # member of the opponent even if the book assigned the wrong club.
    hits = [p for p in players if p.get('id') == pid]
    if len(hits) != 1 or hits[0].get('team_id') != club or normalized(hits[0].get('name')) != normalized(name):
        return None
    return hits[0]


def player_names(p):
    """The source's display name (and 365Scores' own long name) plus the checked book labels of that player.
    close-1120: a hyphenated source name also counts written without its hyphens ('Soon-Woo Kwon' = 'Soonwoo Kwon',
    PrizePicks + Underdog, Challenger Metz 2026-11-21) - the same letters in the same order, never a fuzzy rule."""
    names = [p.get(k) for k in ('name', 'long_name') if p.get(k)]
    return ({normalized(x) for x in names} | {normalized(x.replace('-', '')) for x in names if '-' in x} |
            {normalized(x) for x in BOOK_PLAYER_ALIASES.get(p.get('id'), ())})


# These are book spellings for an identified athlete in one lower-tour
# store. They are not generic string substitutions or cross-level aliases.
_TENNIS_NAMES_1213 = {
    'atp:player:365scores:74594': ('Karan Singh', 'Karan (IND) Singh',
        ('tennis:underdog:b1a96abf-92ec-4a09-a2da-85086eb9d8a6',)),
    'atp:player:365scores:50384': ('Alvaro Gullien Meza', 'Alvaro Guillen Meza',
        ('tennis:underdog:8f6569b0-648a-4d40-b31e-dbf936de72b7',)),
    'atp:player:365scores:79979': ('Victor Remondy Pagotto', 'Victor Hugo Remondy Pagotto',
        ('tennis:underdog:fcef8539-7615-4aaa-824a-057c1c8c9848',)),
    'atp:player:365scores:74905': ('Luis Carlos Alvarez', 'Luis Carlos Alvarez Valdes',
        ('tennis:underdog:dc836109-812d-4ef2-8826-96483bca046c',)),
    'atp:player:365scores:70030': ('Juan Manzano', 'Juan Cruz Martin Manzano',
        ('tennis:underdog:67a04ef7-1c4c-4e06-9645-52a31862a548',)),
    'atp:player:365scores:50338': ('Vadyrn Ursu', 'Vadym Ursu',
        ('tennis:underdog:cf0eae9f-d756-4fe4-9b2d-3797e720a0bf',)),
    'wta:player:365scores:75154': ('Tina Smith', 'Tina Nadine Smith',
        ('tennis:underdog:67e4d2b6-b7ef-4118-bd72-e2e09435e629',)),
    'wta:player:365scores:30026': ('Jil Belen Teichmann', 'Jil Teichmann',
        ('tennis:underdog:bdb62be6-a91a-49f1-bbba-e3141c51d336', 'tennis:prizepicks:202412')),
}


def tennis_names_1213():
    return os.environ.get('SCOUT_TENNIS_NAMES_1213', '1') == '1'


def _pair_names_1213(offer, match, player, me):
    names = player_names(player)
    # Hong is only a rival in the archived Underdog evidence. Never infer an offered
    # ID for him, and do not make whitespace changes outside this verified pair.
    if (player.get('id') == 'atp:player:365scores:25644' and tennis_names_1213()
            and match.get('competition') == 'atp_challenger'
            and match['event_id'].startswith('atp:365scores:atp_challenger:')
            and offer.get('platform') == 'underdog' and me == normalized('Tai Leonard Sach')
            and offer.get('player_id') == 'tennis:underdog:549b10dc-0e1b-45be-b6c9-a3d924909e15'
            and normalized(player['name']) == normalized('Seong Chan Hong')
            and any(p.get('id') == 'atp:player:365scores:86156' for p in match['participants'])):
        names.add(normalized('Seongchan Hong'))
    row = _TENNIS_NAMES_1213.get(player.get('id'))
    if not row or not tennis_names_1213():
        return names
    source_name, label, checked_ids = row
    prefix = 'tennis:' + str(offer.get('platform')) + ':'
    source = player['id'].split(':')[0]
    level = 'atp_challenger' if source == 'atp' else 'wta125'
    if (match.get('competition') != level or not match['event_id'].startswith(f'{source}:365scores:{level}:')
            or normalized(source_name) != normalized(player['name'])
            or not any(pid.startswith(prefix) for pid in checked_ids)):
        return names
    # The opponent has no book player id in these payloads. Require the
    # whole label for both players and keep the unique event/start check.
    if me != normalized(label) or (offer.get('player_id') in checked_ids
                                  and offer['player_id'].startswith(prefix)):
        names.add(normalized(label))
    return names


# Cross-checked both opponents and the team rosters against the 2026-12-14
# feeds (ESPN events 401875016 and 401900851). These are bookmaker labels
# for known club IDs. They must still pass _pair, ownership and player checks.
_FIXTURE_NAMES_1214 = {
    # PrizePicks Championship labels, verified on 2026-12-26. These are
    # competition and club identities, independent of the individual match.
    ('prizepicks', 'eng.2', 'soccer:team:espn:398', 'Sheffield United'): 'Sheff Utd',
    ('prizepicks', 'eng.2', 'soccer:team:espn:383', 'West Bromwich Albion'): 'West Bromwich',
    ('prizepicks', 'eng.2', 'soccer:team:espn:333', 'Bristol City'): 'Bristol C',
    # Underdog 220219 and PrizePicks 205028, ESPN 401884692 and 401932186.
    # SVE does not match ELV. Require the full bookmaker name on that side.
    ('underdog', 'ger.1', 'soccer:team:espn:10388', 'SV Elversberg'): 'SV 07 Elversberg',
    ('underdog', 'ger.1', 'soccer:team:espn:127', 'Hamburg SV'): 'Hamburger SV',
    ('prizepicks', 'eng.league_cup', 'soccer:team:espn:3891', 'Fleetwood Town'): 'Fleetwood',
    # ESPN fixtures 401882772, 401900854, 401932163. The last pair is in
    # the League Cup. It does not change the Premier League rule below.
    ('underdog', 'esp.1', 'soccer:team:espn:88', 'Espanyol'): 'Reial Club Deportiu Espanyol',
    ('underdog', 'esp.1', 'soccer:team:espn:85', 'Celta Vigo'): 'RC Celta de Vigo',
    ('prizepicks', 'ksa.1', 'soccer:team:espn:8346', 'Al Ahli'): 'Ahli',
    ('prizepicks', 'ksa.1', 'soccer:team:espn:8363', 'Al Ettifaq'): 'Ettifaq',
    ('prizepicks', 'eng.league_cup', 'soccer:team:espn:384', 'Crystal Palace'): 'Palace',
    ('underdog', 'ita.1', 'soccer:team:espn:4057', 'Frosinone'): 'Frosinone Calcio',
    ('underdog', 'ita.1', 'soccer:team:espn:112', 'Lazio'): 'SS Lazio',
    ('prizepicks', 'ksa.1', 'soccer:team:espn:21964', 'Al Hazem'): 'Hazem',
}


# Verified both editions of the ESPN fixture before the collector started
# keeping kickoff changes. The book and event IDs are part of this evidence.
_PRIOR_KICKOFFS = {
    ("prizepicks", "soccer:prizepicks:201209", "ksa.1", "soccer:espn:ksa.1:401900854:401900854",
     ("soccer:team:espn:8346", "soccer:team:espn:8363"), "2026-12-15T17:00:00Z"): "2026-12-15T17:30:00Z",
}


def _schedule_id(game):
    """One scheduled ESPN fixture, with both verified soccer teams."""
    comp, event = game.get("competition"), game.get("event_id")
    if (game.get("status") != "scheduled" or not isinstance(event, str) or
            not event.startswith(f"soccer:espn:{comp}:") or not game.get("start")):
        return None
    teams = [p.get("id") for p in game.get("participants") or [] if isinstance(p, dict)]
    if len(teams) == 2 and teams[0] != teams[1] and all(
            isinstance(t, str) and t.startswith("soccer:team:espn:") for t in teams):
        return comp, event, tuple(sorted(teams))
    return None


def _kickoff_proof(game, prior):
    ident = _schedule_id(game)
    if not ident or not isinstance(prior, str):
        return None
    try:
        delta = abs((parse_utc(game["start"]) - parse_utc(prior)).total_seconds())
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None
    if 0 < delta <= 1800:
        comp, event, teams = ident
        return dict(competition=comp, event=event, teams=list(teams), current=game["start"], previous=prior)
    return None


def merge_catalog_game(previous, game):
    """Retain just the last verified time change. Never learn it from the book."""
    result = {**previous, **game}
    if "previous_kickoff" not in result and (not previous or previous.get("start") == game.get("start")):
        return result
    result.pop("previous_kickoff", None)
    if (os.environ.get("SOCCER_CLOCK_LINKS_1215", "1") != "1" or not _schedule_id(game)
            or _schedule_id(previous) != _schedule_id(game)):
        return result
    prior = previous.get("start")
    repeated = prior == game.get("start")
    stored = previous.get("previous_kickoff")
    if repeated:
        prior = stored.get("previous") if isinstance(stored, dict) else None
    proof = _kickoff_proof(game, prior)
    if proof and (not repeated or proof == stored):
        result["previous_kickoff"] = proof
    return result


def _confirmed_time(offer, game):
    if not game.get("start") or not offer.get("start"):
        return False
    if offer["start"] == game["start"]:
        return True
    if os.environ.get("SOCCER_CLOCK_LINKS_1215", "1") != "1":
        return False
    ident = _schedule_id(game)
    if not ident or not isinstance(offer.get("event_id"), str) or not offer["event_id"]:
        return False
    proof = _kickoff_proof(game, offer["start"])
    if not proof:
        return False
    if "previous_kickoff" in game:
        return game["previous_kickoff"] == proof
    token = (offer.get("platform"), offer["event_id"], *ident, game["start"])
    return _PRIOR_KICKOFFS.get(token) == offer["start"]


# PrizePicks 187639, 2026-12-21 14:45Z. SPL rescheduled matchweek 9, match 76:
# https://www.spl.com.sa/en/news/rsl-schedule-2026-27
# https://www.espn.com/soccer/match/_/gameId/401900900/al-hilal-al-riyadh
# Both labels are shortened. Neither is a standalone alias. Reuse only
# for the same two ESPN clubs, source names, competition and exact kickoff.
_RIYADH_HILAL = {
    ('soccer:team:espn:21965', 'Al Riyadh'): 'Riyadh',
    ('soccer:team:espn:929', 'Al Hilal'): 'Hilal',
}


def _saudi_pair_label(p, offer, match):
    if (match.get('competition') != 'ksa.1' or offer.get('platform') != 'prizepicks'
            or not pinned(offer, 'ksa.1') or offer.get('start') != match.get('start')
            or not re.fullmatch(r'soccer:prizepicks:[0-9]+', str(offer.get('event_id')))
            or not re.fullmatch(r'soccer:espn:ksa\.1:[0-9]+:[0-9]+', str(match.get('event_id')))
            or not _schedule_id(match) or len(match['participants']) != 2):
        return None
    teams = offer.get('teams') or []
    if len(teams) != 2 or set(teams) != set(_RIYADH_HILAL.values()) or offer.get('team') not in teams:
        return None
    if {(t['id'], t.get('name')) for t in match['participants']} != _RIYADH_HILAL.keys():
        return None
    return _RIYADH_HILAL.get((p.get('id'), p.get('name')))


def participant_names(p, offer=None, match=None):
    """ESPN's name / abbreviation / short name plus the checked book labels of that team."""
    club = _CLUB_1213.get(p.get('id'))
    extra = {normalized(club)} if club and verified_roster_links() else set()
    if offer and match and verified_roster_links() and offer.get('sport') == 'soccer':
        alias = _FIXTURE_NAMES_1214.get((offer.get('platform'), match.get('competition'),
                                        p.get('id'), p.get('name')))
        if alias and _confirmed_time(offer, match):
            extra.add(normalized(alias))
        paired = _saudi_pair_label(p, offer, match)
        if paired:
            extra.add(normalized(paired))
    # PP 204079 alternates "Crystal Palace" and "Palace" without a new
    # game ID. This verifies a label on the GAME, never a player's unmatched
    # short team name. Keep the player's own full-name check for that case.
    if (offer and match and verified_roster_links()
            and offer.get("platform") == "prizepicks" and offer.get("competition_code") == "eng.1"
            and match.get("competition") == "eng.1" and offer.get("start") == match.get("start")
            and p.get("id") == "soccer:team:espn:384" and p.get("name") == "Crystal Palace"
            and "Palace" in (offer.get("teams") or [])):
        extra.add("palace")
    # PP EPL 207004 changed its game label from Aston Villa to Villa
    # during the lineup refresh. The other club, kickoff, exact player
    # and team assignment still have to resolve independently.
    if (offer and match and verified_roster_links()
            and offer.get("sport") == "soccer" and offer.get("platform") == "prizepicks"
            and offer.get("competition_code") == match.get("competition") == "eng.1"
            and offer.get("start") == match.get("start") and offer.get("start")
            and p.get("id") == "soccer:team:espn:362" and p.get("name") == "Aston Villa"
            and offer.get("team_aliases") == [[], []] and "Villa" in (offer.get("teams") or [])):
        extra.add("villa")
    return (extra | {normalized(p.get(k)) for k in ('name', 'abbreviation', 'short_name')} |
            {normalized(x) for x in BOOK_TEAM_ALIASES.get(p.get('id'), ())}) - {''}


def _pair(sets, aliases):
    """Both offered teams equal both participants (either order). -> [participant index per offered team] or None."""
    if len(aliases) != 2:
        return None
    if sets[0] & aliases[0] and sets[1] & aliases[1] and not (sets[0] & aliases[1] and sets[1] & aliases[0]):
        return [0, 1]
    if sets[0] & aliases[1] and sets[1] & aliases[0] and not (sets[0] & aliases[0] and sets[1] & aliases[1]):
        return [1, 0]
    return None


def pinned(offer, competition):
    """A PrizePicks per-league soccer offer (competition_code, 2026-11-19) only ever matches a fixture of exactly that
    competition. Offers without the key (tab 82, Underdog, tennis) are unaffected."""
    code = offer.get('competition_code')
    return not code or competition == code


BOOK_YEAR = re.compile(r"\s\((?:19|20)\d{2}\)(?=\s|$)")


def book_name(name):
    """A tennis book name without Underdog's birth-year disambiguator: 'Kenta (2004) Miyoshi' -> 'Kenta Miyoshi' (lc-4,
    owner 2026-11-29 item 5; 2 live lines). Only an exact ' (YYYY)' token is removed; the result is still matched by exact
    normalized equality of BOTH players of the pair, inside the 2 h start window, with one answer only - so a namesake of
    another age can only match if the store lists that namesake against the same opponent at the same time. A name without
    the token is returned unchanged."""
    return BOOK_YEAR.sub("", str(name or ""))


TWO_STORE_GAP_S = 1800   # one tennis match listed by its tour store and its 125 / Challenger store (resolve)


def kickoff_filter(matches):
    """Shortlist once per kick-off, retaining the resolver's inclusive two-hour rule.

    Only the offline soccer workers use it. Exact teams, sport, competition,
    roster and unique-player checks still run on every candidate.
    """
    timed = [(parse_utc(m['start']), m) for m in matches if m.get('start')]

    @lru_cache(maxsize=128)
    def near(start):
        when = parse_utc(start)
        return [m for stamp, m in timed if abs((stamp - when).total_seconds()) <= 7200]
    return near


def resolve(offer, matches, links=None):
    """A single matching event AND player, otherwise abstain. No name-only join.
    links (sg-squads, soccer): squad-links.json - used only when the fixture's player list has no exact-name player
    for the book's team (expansion_squads: past match rosters, or FotMob squad + shirt + birth date)."""
    if offer.get("stat") == "goalie_saves_combo":
        return None     # never turn two keepers into either individual
    answer = {}
    team_sets = _team_sets(offer) if offer.get('sport') == 'soccer' else None
    for match in matches:
        competition = match.get('competition')
        if COMPETITIONS.get(competition, (None,))[0] != offer['sport'] or not pinned(offer, competition):
            continue
        if not match.get('start') or abs((parse_utc(match['start']) - parse_utc(offer['start'])).total_seconds()) > 7200:
            continue
        if offer['sport'] == 'tennis':
            if offer.get('platform') == 'prizepicks' and offer.get('tour') is None and 'tour' in offer:
                # No tour from PrizePicks: any tennis store, still exact pair + start + unique answer.
                if not offer.get('opponent'):
                    continue
            else:
                group = tour_label(offer.get('competition'))     # lc-4: a leading season year is not part of the level
                level = ('atp_challenger' if group.startswith('ATP Challenger ') else
                         'wta125' if group.startswith('WTA 125K ') else offer.get('tour'))
                if level != competition or offer.get('tour') != COMPETITIONS[competition][1] or not offer.get('opponent'):
                    continue
            players = match['participants']
            pair = {normalized(p['name']) for p in players}
            me, rival = normalized(book_name(offer['player'])), normalized(book_name(offer['opponent']))
            if len(players) != 2 or len(pair) != 2 or not me or not rival or me == rival:
                continue
            if pair == {me, rival}:
                player = next((p for p in players if normalized(p['name']) == me), None)
            else:
                # soccer-grades-1120: checked book labels of tennis players (TENNIS_PLAYER_ALIASES): each offered name
                # equals a DIFFERENT participant's name or checked label - never a prefix or fuzzy rule
                names = [_pair_names_1213(offer, match, p, me) for p in players]
                if len(players) != 2 or not ((me in names[0] and rival in names[1]) or (me in names[1] and rival in names[0])) \
                        or (me in names[0] and me in names[1]):
                    continue
                player = players[0] if me in names[0] else players[1]
        else:
            found = team_sets if offer['sport'] == 'soccer' else _team_sets(offer)
            if not found:
                continue
            sets, own = found
            participants = match['participants']
            aliases = [participant_names(p, offer, match) for p in participants]
            if not _pair(sets, aliases):
                continue
            owners = [p['id'] for p, names in zip(participants, aliases) if own & names]
            candidates = [p for p in match.get('players', []) if p['team_id'] in owners
                          and normalized(offer['player']) in player_names(p)]
            if len(owners) != 1:
                continue
            alias = _player_1213(offer, match, owners[0], match.get('players', []))
            role = _ROSTER_ROLES.get(offer.get('player_id'))
            if role and verified_roster_links():
                # Never fall through to an unrelated namesake if this
                # registered player is missing or has changed clubs.
                if (not alias or offer.get('role') != role or not _schedule_id(match)
                        or not str(offer.get('event_id')).startswith(f"soccer:{offer.get('platform')}:")):
                    continue
            if alias and alias not in candidates:
                candidates.append(alias)
            player = candidates[0] if len(candidates) == 1 else None
            if not candidates and links and len(owners) == 1:
                from .expansion_squads import lookup
                player = lookup(links, competition, owners[0], offer['player'])
            # Never let an old squad lookup transfer an opponent's current
            # roster identity back to the club printed by the platform.
            if player and any(p.get('team_id') != owners[0] and p.get('id') == player['id']
                              for p in match.get('players', [])):
                continue
        if player:
            answer[(match['event_id'], player['id'])] = {'competition': competition,
                'event_id': match['event_id'], 'player_id': player['id']}
    if len(answer) == 2 and offer['sport'] == 'tennis':
        # soccer-grades-1120: one real match listed by the tour store (ESPN) AND its lower-level store (365Scores
        # Challenger / WTA 125) - exact same pair, same start: the tour store's identity (the graded results source).
        # PrizePicks tennis carries no tour, so it is the only path that can see both.
        # prove-663 (live 2026-11-21): the two stores list one match up to a few minutes apart (ESPN 'LP Open' 21:30Z,
        # 365Scores WTA 125 Colina 21:10Z, PrizePicks 21:10Z, Masarova v Maristany Zuleta de Reales) - the same exact
        # pair, both inside the offer's own 2 h window and at most 30 min apart, is one match; an hour apart stays refused.
        (a, b) = sorted(answer.values(), key=lambda x: x['competition'])
        same = {a['competition'], b['competition']} in ({'atp', 'atp_challenger'}, {'wta', 'wta125'})
        starts = {m['event_id']: parse_utc(m['start']) for m in matches if m.get('event_id') in (a['event_id'], b['event_id'])}
        if same and len(starts) == 2 and abs((starts[a['event_id']] - starts[b['event_id']]).total_seconds()) <= TWO_STORE_GAP_S:
            return a if a['competition'] in ('atp', 'wta') else b
    return next(iter(answer.values())) if len(answer) == 1 else None


def opponent_team(offer, match, player_id):
    """ESPN's id of the team a soccer line's player meets in the match resolve() found, or None. The card matches team facts
    by this id, never by the app's own short team name. The match's player list and the app's team have to agree."""
    try:
        sides = [p['id'] for p in match['participants']]
        if (match.get('competition') is None or COMPETITIONS.get(match['competition'], (None,))[0] != 'soccer'
                or len(set(sides)) != 2 or len(sides) != 2
                or not all(re.fullmatch(r'soccer:team:espn:[1-9][0-9]{0,19}', v) for v in sides)):
            return None
        own = {p.get('team_id') for p in match.get('players') or [] if p.get('id') == player_id}
        found = _team_sets(offer)
        if found:
            names = [participant_names(p, offer, match) for p in match['participants']]
            if _pair(found[0], names):
                own |= {side for side, said in zip(sides, names) if found[1] & said}
        return next(v for v in sides if v not in own) if len(own) == 1 and own < set(sides) else None
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        return None


LOWER_LEVELS = {'atp_challenger': 'atp', 'wta125': 'wta'}     # 365Scores lower-level store -> its ESPN tour store


def ud_tour_twin_on():
    """fix-expid-1220 (sweep 2026-12-20 ST-3): an Underdog WTA 125 / ATP Challenger line whose 365Scores identity holds
    under MIN_GAMES of the player's past matches reads the SAME match's identity in the ESPN tour store when that store
    lists the exact pair (expansion_research). Rollback SCOUT_TENNIS_UD_TOUR_TWIN=0 (read per research pass): the
    365Scores identity only, as before."""
    return os.environ.get('SCOUT_TENNIS_UD_TOUR_TWIN', '1') != '0'


def tour_twin(offer, matches, identity=None):
    """The ESPN tour-store identity of an Underdog WTA 125K / ATP Challenger offer's match, or None.

    The tour store is searched with resolve() itself (exact pair, both players, the offer's 2 h window, one answer
    only) - never a looser rule. With `identity` (the 365Scores answer resolve gave) both stores must list the match at
    most TWO_STORE_GAP_S apart (the PrizePicks two-store rule); an hour apart is two matches and nothing is returned."""
    if offer.get('sport') != 'tennis' or offer.get('platform') != 'underdog':
        return None
    group = tour_label(offer.get('competition'))
    level = ('atp_challenger' if group.startswith('ATP Challenger ') else
             'wta125' if group.startswith('WTA 125K ') else None)
    if level is None or COMPETITIONS[level][1] != offer.get('tour'):
        return None
    if identity is not None and identity.get('competition') != level:
        return None
    # No level label: resolve() reads the offer's tour (wta / atp) as the level, so only the tour store answers.
    twin = resolve({**offer, 'competition': None}, matches)
    if not twin or twin.get('competition') != LOWER_LEVELS[level]:
        return None
    if identity is not None:
        starts = {m.get('event_id'): m.get('start') for m in matches
                  if m.get('event_id') in (identity['event_id'], twin['event_id'])}
        try:
            gap = abs((parse_utc(starts[identity['event_id']]) - parse_utc(starts[twin['event_id']])).total_seconds())
        except (KeyError, TypeError, ValueError):
            return None
        if gap > TWO_STORE_GAP_S:
            return None
    return twin


def soccer_teams(offer, match):
    """Match the offered fixture before requesting roster or schedule context."""
    if (offer.get('sport') != 'soccer' or not match.get('start') or not pinned(offer, match.get('competition')) or
            abs((parse_utc(offer['start']) - parse_utc(match['start'])).total_seconds()) > 7200):
        return []
    found = _team_sets(offer)
    participants = match.get('participants') or []
    if not found or len(participants) != 2:
        return []
    sets, own = found
    aliases = [participant_names(p, offer, match) for p in participants]
    if not _pair(sets, aliases):
        return []
    return [p for p,names in zip(participants, aliases) if own & names]


def offered_team_slate(catalogs, directory, with_tabs=False, *, keeper_now=None):
    """{competition:team -> {'competition', 'team', 'matches'}} for scheduled / live matches with a board offer.
    with_tabs (soccer-grades-1120, first rosters only): also the last good standard rows of every PrizePicks league tab
    (pp-soccer-state.json), so a fixture whose tab has not reached the board in this refresh still gets its roster."""
    try:
        snapshot = directory / 'board.json'
        board = boards.read_board(snapshot) if snapshot.stat().st_size <= boards.board_limit('soccer') else {}
        offers = board.get('offers', [])
    except (OSError, ValueError):
        board, offers = {}, []
    if with_tabs:
        offers = list(offers) + tab_rows(directory, now=keeper_now)
    teams = {}
    nearby_offers = kickoff_filter(offers)
    for matches in catalogs.values():
        for match in list(matches.values()):
            if match.get('status') not in ('scheduled', 'in_progress') or not match.get('start'):
                continue
            seen_teams = set()
            for offer in nearby_offers(match['start']):
                for team in soccer_teams(offer, match):
                    key = f"{match['competition']}:{team['id']}"
                    if key in seen_teams:
                        continue
                    seen_teams.add(key)
                    teams.setdefault(key, {'competition':match['competition'], 'team':team['id'], 'matches':[]})['matches'].append(match)
    if with_tabs and keeper_now and (board.get('sources') or {}).get('prizepicks'):
        from .soccer_ladder_history import keeper_teams
        for key, item in keeper_teams(directory, board, catalogs, keeper_now).items():
            teams.setdefault(key, item)
    return teams


def tab_rows(directory, now=None):
    """The last good rows of every PrizePicks soccer league tab (pp-soccer-state.json, worker-only) that have not
    started: identity work for fixtures whose tab reaches the board late. Never a board or member input."""
    try:
        path = directory / 'pp-soccer-state.json'
        if path.stat().st_size > 8_000_000:
            return []
        per = (json.loads(path.read_text(encoding='utf-8')) or {}).get('per') or {}
    except (OSError, ValueError, AttributeError):
        return []
    now = now or datetime.now(timezone.utc)
    out = []
    for entry in per.values():
        for row in (entry or {}).get('rows') or [] if isinstance(entry, dict) else []:
            try:
                if row.get('sport') == 'soccer' and parse_utc(row['start']) > now:
                    out.append(row)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    return out


def soccer_offer_dates(directory, today, offset=0):
    """At most two rotating offered dates beyond the normal two-day horizon.
    Uses existing request/time limits; never guesses an event or league identity.
    The four normal live dates and the backfill request remain in the queue.
    """
    rows = tab_rows(directory)
    try:
        path = directory / 'board.json'
        if path.stat().st_size <= boards.board_limit('soccer'):
            rows += boards.read_board(path).get('offers', [])
    except (OSError, ValueError, AttributeError):
        pass
    days = set()
    for row in rows:
        if row.get('sport') != 'soccer':
            continue
        try:
            day = parse_utc(row['start']).date()
        except (KeyError, TypeError, ValueError):
            continue
        if today + timedelta(days=2) < day <= today + timedelta(days=7):
            days.add(day)
    days = sorted(days)
    if days:
        pivot = offset % len(days)
        days = (days[pivot:] + days[:pivot])[:2]
    return [day.strftime('%Y%m%d') for day in days]


# soccer-grades-1120: a team of an offered fixture whose roster was NEVER loaded gets a roster-only read in this pass
# (no schedule; the regular slots refresh it later), next kickoff first, at most FIRST_ROSTER_SLOTS a run, within
# FIRST_ROSTER_HOURS of kickoff, on their own FIRST_ROSTER_REQUESTS (ESPN). Live e2e 2026-11-20: Toluca - Pachuca
# (27 standard lines, 29 h out) stayed unlinked because 2 shared slots went to earlier kickoffs every run.
FIRST_ROSTER_SLOTS = 4
FIRST_ROSTER_REQUESTS = 4
FIRST_ROSTER_HOURS = 72


def first_rosters(catalogs, get, directory, slate=None, slots=FIRST_ROSTER_SLOTS, now=None):
    """Roster-only reads for never-loaded teams of offered fixtures (board offers + league-tab rows). Exact ESPN team
    ids from the matched fixture; the roster is identity only, never starts or participation. -> errors"""
    path = directory / 'team-history-state.json'
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    fixed = now
    now = now or datetime.now(timezone.utc)
    if slate is not None and 'tabs' in slate:
        teams = slate['tabs']
    else:
        teams = offered_team_slate(catalogs, directory, with_tabs=True, keeper_now=now)
        if slate is not None:
            slate['tabs'] = teams

    def kickoff(item):
        starts = []
        for m in item['matches']:
            try:
                t = parse_utc(m['start'])
            except (KeyError, TypeError, ValueError):
                continue
            if now <= t <= now + timedelta(hours=FIRST_ROSTER_HOURS):
                starts.append(t.timestamp())
        return min(starts) if starts else None

    def attach(item, players):
        for match in item['matches']:
            known = {p['id']: p for p in players}
            known.update({p['id']: p for p in match.get('players', [])})
            match['players'] = list(known.values())

    todo = [(kickoff(item), key, item) for key, item in teams.items()
            if not item.get('keeper_at') and not state.get(key, {}).get('checked_at')
            and not state.get(key, {}).get('first_attempt_at') and not retries.waiting(state.get(key, {}), now)]
    todo = sorted((row for row in todo if row[0] is not None), key=lambda row: (row[0], row[1]))
    # Keep every ordinary and tab team's turn. Only an unused first-roster
    # slot may serve an alternate. Reuse the same six-hour roster window.
    extra = []
    for key, item in teams.items():
        if not item.get('keeper_at'):
            continue
        start = kickoff(item)
        if start is None or not 0 <= (now - parse_utc(item['keeper_at'])).total_seconds() < 300:
            continue
        saved = state.get(key, {})
        age = retries._age(saved, 'checked_at', now)
        if age is not None and 0 <= age < 21600:
            players = saved.get('players') or []
            if players and all(isinstance(p, dict) and p.get('team_id') == item['team']
                               and p.get('identity_source') == 'espn_team_roster'
                               and re.fullmatch(r'soccer:player:espn:[0-9]+', str(p.get('id'))) for p in players):
                attach(item, players)
        elif not saved.get('first_attempt_at') and not retries.waiting(saved, now):
            extra.append((start, key, item))
    todo.extend(sorted(extra))
    errors = []
    try:
        for start, key, item in todo[:slots]:
            if item.get("keeper_at"):
                tick = fixed or datetime.now(timezone.utc)
                if not 0 <= (tick - parse_utc(item["keeper_at"])).total_seconds() < 300 or tick.timestamp() >= start:
                    continue
            comp, tid = item['competition'], item['team'].split(':')[-1]
            saved = state.setdefault(key, {})
            try:
                roster = get(f'https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/teams/{tid}/roster', {})
                if str((roster.get('team') or {}).get('id')) != tid:
                    raise ValueError('roster team mismatch')
                players = [{'id': f"soccer:player:espn:{p['id']}", 'name': p['displayName'], 'team_id': item['team'],
                            'identity_source': 'espn_team_roster', 'identity_known_at': now_utc()}
                           for p in roster.get('athletes') or [] if p.get('id') and p.get('displayName')]
                retries.success(saved)
                saved.update(players=players, checked_at=now_utc())
                attach(item, players)
            except (net.HttpError, ValueError, OSError, TypeError, AttributeError, KeyError) as e:
                retries.note(slate, 'first_roster', comp, tid, e)
                retries.failed(saved, now, e)
                if retries.waiting(saved, now):
                    saved['first_attempt_at'] = now.isoformat()
                errors.append(type(e).__name__)
    finally:
        atomic_json(path, retries.keep(state, now))
    return errors


def collect_soccer_teams(catalogs, get, persist, directory, group=None, slots=2, slate=None):
    """Current rosters establish identity, never starting status or participation.

    Team schedules discover recent result IDs; only match-specific summaries
    supply stat observations. This is the same cached roster/schedule/box-score
    pattern used by the existing collectors, in separate new-sport storage.

    group='base': teams of the 53dad0b competitions only, their 2 refresh slots exactly as at 53dad0b (a newer
    competition can never take one). group='new': the newer competitions, at most `slots` more; the history job runs
    this pass after the base rosters and base summaries, so it only spends what the shared budget has left.
    group=None: base then new (both passes). slate: a dict to reuse the offered-team scan between passes.
    """
    if group is None:
        slate = {} if slate is None else slate
        return (collect_soccer_teams(catalogs, get, persist, directory, 'base', slots, slate) +
                collect_soccer_teams(catalogs, get, persist, directory, 'new', slots, slate))
    path = directory / 'team-history-state.json'
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    now = datetime.now(timezone.utc)
    if slate is not None and 'teams' in slate:
        everything = slate['teams']
    else:
        everything = offered_team_slate(catalogs, directory)
        if slate is not None:
            slate['teams'] = everything
    if group != 'new':
        mark_offered(directory, {item['competition'] for item in everything.values()})
    teams = {k: v for k, v in everything.items() if (v['competition'] in BASE_COMPETITIONS) == (group == 'base')}
    errors = []
    try:
        # Reuse valid rosters every run, then refresh at most two teams so a busy
        # slate cannot consume the entire history request budget indefinitely.
        for key, item in teams.items():
            saved = state.get(key, {})
            if saved.get('checked_at') and (now-parse_utc(saved['checked_at'])).total_seconds() < 21600:
                for match in item['matches']:
                    known = {p['id']:p for p in saved.get('players', [])}
                    known.update({p['id']:p for p in match.get('players', [])})
                    match['players'] = list(known.values())
        due = [(key,item) for key,item in teams.items() if not state.get(key, {}).get('checked_at') or
               (now-parse_utc(state[key]['checked_at'])).total_seconds() >= 21600 or
               not state.get(key, {}).get('schedule_checked_at') or
               (now-parse_utc(state[key]['schedule_checked_at'])).total_seconds() >= 21600]
        # A broken team must not consume the two refresh slots every pass.
        due = [(k,v) for k,v in due if not retries.waiting(state.get(k, {}), now)]
        # soccer-grades-1120: never-loaded rosters first (as before), then by the team's NEXT offered kickoff, then the
        # oldest check. Before, never-loaded teams were taken in slate (dict) order, so a fixture hours away could wait
        # behind teams playing days later with its lines unlinked (no identity, no letter). Same slots, same requests;
        # only the order changes. (Live e2e 2026-11-20: Troyes - Le Havre stayed unlinked because its league tab reached
        # the board only in the last refresh, not because of this order - the order fix is proven by the unit test.)
        def _next_kickoff(item):
            starts = []
            for m in item['matches']:
                try:
                    if parse_utc(m['start']) >= now:
                        starts.append(parse_utc(m['start']).timestamp())
                except (KeyError, TypeError, ValueError):
                    continue
            return min(starts) if starts else float('inf')
        due.sort(key=lambda row: (bool(state.get(row[0], {}).get('checked_at')), _next_kickoff(row[1]),
                                  state.get(row[0], {}).get('checked_at') or ''))
        for key,item in due[:slots]:
            stage = 'roster'
            comp, tid = item['competition'], item['team'].split(':')[-1]
            try:
                saved = state.setdefault(key, {})
                if not saved.get('checked_at') or (now-parse_utc(saved['checked_at'])).total_seconds() >= 21600:
                    roster = get(f'https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/teams/{tid}/roster', {})
                    if str((roster.get('team') or {}).get('id')) != tid:
                        raise ValueError('roster team mismatch')
                    players = [{'id':f"soccer:player:espn:{p['id']}", 'name':p['displayName'], 'team_id':item['team'],
                                'identity_source':'espn_team_roster', 'identity_known_at':now_utc()}
                               for p in roster.get('athletes') or [] if p.get('id') and p.get('displayName')]
                    saved.update(players=players, checked_at=now_utc())
                    for match in item['matches']:
                        known = {p['id']:p for p in players}
                        known.update({p['id']:p for p in match.get('players', [])})
                        match['players'] = list(known.values())
                stage = 'schedule'
                schedule = get(f'https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/teams/{tid}/schedule', {})
                if str((schedule.get('team') or {}).get('id')) != tid:
                    raise ValueError('schedule team mismatch')
                for event in schedule.get('events') or []:
                    actual = soccer_competition(event)
                    if not actual or not event.get('date') or parse_utc(event['date']) < now-timedelta(days=100):
                        continue
                    feed = parse_scoreboard({'events':[event]}, actual, now_utc())
                    # A team schedule can contain other competitions. Keep their
                    # canonical IDs and databases distinct, never relabel them.
                    if all(any(p['id']==item['team'] for p in m['participants']) for m in feed.matches):
                        persist(feed, actual)
                saved['schedule_checked_at'] = now_utc()
                retries.success(saved)
            except (net.HttpError, ValueError, OSError, TypeError, AttributeError, KeyError, sqlite3.Error) as e:
                retries.note(slate, stage, comp, tid, e)
                retries.failed(saved, now, e)
                errors.append(type(e).__name__)
    finally:
        atomic_json(path, retries.keep(state, now))
    return errors


OFFERED_DAYS = 30


def mark_offered(directory, competitions):
    """Remember when each competition last had an offered fixture (offered-competitions.json, last 30 days)."""
    path = directory / 'offered-competitions.json'
    seen = offered(directory)
    now = now_utc()
    seen.update({c: now for c in competitions})
    if competitions:
        atomic_json(path, seen)
    return seen


def newer_summary_finals(catalogs, recent):
    """ir-1: {competition: (finals in the catalog, finals whose ESPN summary was read or attempted)} for the newer
    (non-base) competitions summarised now (an offer in the last 30 days) - the ESPN summary ramp's progress."""
    out = {}
    for rows in catalogs.values():
        for m in rows.values():
            comp = m.get('competition')
            if comp in BASE_COMPETITIONS or comp not in recent or m.get('status') != 'final':
                continue
            total, done = out.get(comp, (0, 0))
            out[comp] = (total + 1, done + bool(m.get('summary_checked_at') or m.get('summary_attempt_at')))
    return out


def offered(directory):
    """{competition: last offered at} within OFFERED_DAYS. A missing / unreadable file = nothing recent."""
    try:
        seen = json.loads((directory / 'offered-competitions.json').read_text(encoding='utf-8'))
        cutoff = datetime.now(timezone.utc) - timedelta(days=OFFERED_DAYS)
        return {c: t for c, t in seen.items() if isinstance(t, str) and parse_utc(t) >= cutoff}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def summary_due(match, recent, now):
    """Is this soccer match's ESPN summary due? Base competitions keep the 24/6 h refresh except for missing finals.
    A newer competition (2026-11-18) is summarised only while it had an offer in the last 30 days, and a final that
    already has a stored summary is re-read only inside a 48 h correction window - otherwise ~4x the events would
    never drain through 6 summaries a run."""
    checked, attempt = match.get('summary_checked_at'), match.get('summary_attempt_at')
    wait = soccer_final.cooldown(match) if summary_final_reread_on() else 1800
    if attempt and (now - parse_utc(attempt)).total_seconds() < wait:
        return False
    if match.get('competition') not in BASE_COMPETITIONS:
        if match.get('competition') not in recent:
            return False
        if checked and match.get('status') == 'final' and not match.get('summary_quarantine') and (
                not match.get('start') or (now - parse_utc(match['start'])).total_seconds() > 48 * 3600):
            return False
    if checked and match.get('status') == 'final' and _read_before_final(match, now) and summary_final_reread_on():
        return True
    return (not checked or (now - parse_utc(checked)).total_seconds() >=
            (86400 if match.get('status') == 'final' else 21600))


# audit_1128 expsettle (late results): every catalog fixture is summary-due, so a match is often read before or during play
# (no stats yet: parse_summary rejects it) and its final then waited for the 6 h / 24 h re-read interval - results reached
# history and settlement ~22 h after kickoff (p50 of 6,336 reviews). A final whose stored summary was read while the match
# was not final is due again at once and goes to the front of its queue (the 30-minute attempt guard still applies).
# 1213. On for fresh finals under the existing source and request limits. A completed match may reach a
# later forecast sooner, at the actual collection time. Never replace a saved forecast or backdate a result.
# SOCCER_SUMMARY_FINAL_REREAD=0 restores the old scheduling and summary acknowledgement.
EARLY_READ_S = 3 * 3600          # legacy catalog rows (no summary_status): read less than this after kickoff = before final
EARLY_LEGACY_DAYS = 3            # ... and only fixtures of the last 3 days (no re-read burst of old finals on deploy)


def summary_final_reread_on():
    return os.environ.get('SOCCER_SUMMARY_FINAL_REREAD', '1') == '1'


def _read_before_final(match, now):
    status = match.get('summary_status')
    if status is not None:
        return status != 'final' and soccer_final.recent(match, now)
    try:
        start, checked = parse_utc(match['start']), parse_utc(match['summary_checked_at'])
    except (KeyError, TypeError, ValueError):
        return False
    return ((checked - start).total_seconds() < EARLY_READ_S and
            (now - start).total_seconds() < EARLY_LEGACY_DAYS * 86400)


def summary_queue(pending, offered_teams, base_slots=6, new_slots=2, deficit_slots=0):
    """This run's summaries: the 53dad0b order and 6 slots for the 53dad0b competitions (unchanged), plus at most 2
    more for the newer competitions, so they never take a slot from a graded league.
    deficit_slots (sg-scope): up to that many MORE newer-competition summaries, only never-read finals of a team with
    an offered fixture (the history an offered line still lacks); each is read once (summary_due's 48 h rule)."""
    reread = summary_final_reread_on()

    def key(m):
        checked = bool(m.get('summary_checked_at'))
        if reread and checked and m.get('status') == 'final' and _read_before_final(m, datetime.now(timezone.utc)):
            checked = False                     # a final first read before it ended: as urgent as a never-read one
        return (checked, not any(p['id'] in offered_teams for p in m['participants']),
                m.get('status') != 'final', m.get('summary_checked_at') or '',
                -parse_utc(m['start']).timestamp() if m.get('start') else 0, m['event_id'])
    base = sorted((m for m in pending if m['competition'] in BASE_COMPETITIONS), key=key)
    new = sorted((m for m in pending if m['competition'] not in BASE_COMPETITIONS), key=key)
    deficit = [m for m in new[new_slots:] if not m.get('summary_checked_at') and m.get('status') == 'final'
               and any(p['id'] in offered_teams for p in m['participants'])][:max(0, deficit_slots)]
    return base[:base_slots] + new[:new_slots] + deficit


# sg-scope: extra requests per soccer history run, spent only on newer competitions' rosters and on deficit summaries
# (never-read finals of offered teams). ESPN only; at most 6 more requests per 5-minute run.
DEFICIT_SLOTS = 4
DEFICIT_REQUESTS = 6


CURRENT_MATCHES_BYTES = 2_900_000   # readers ignore a current-matches.json over 3,000,000 bytes (every identity pending)


def fit_matches(rows, recent, limit=CURRENT_MATCHES_BYTES):
    """Keep current-matches.json readable: when too large, keep offered competitions first, then the 53dad0b ones,
    then the rest, earliest start first. Under the limit nothing changes (same list, same order)."""
    sizes = [len(json.dumps(r, separators=(',', ':'))) + 1 for r in rows]
    if sum(sizes) + 2 <= limit:
        return rows
    order = sorted(range(len(rows)), key=lambda i: (rows[i].get('competition') not in recent,
                                                     rows[i].get('competition') not in BASE_COMPETITIONS,
                                                     rows[i].get('start') or '', rows[i].get('event_id') or ''))
    keep, used = set(), 2
    for i in order:
        if used + sizes[i] > limit:
            continue
        keep.add(i)
        used += sizes[i]
    return [r for i, r in enumerate(rows) if i in keep]


_SCALARS = (str, int, float, bool, type(None))


def load_catalog(text, shared):
    """json.loads of a matches.json where identical player / participant dicts (an 'id' and a 'name', scalar values
    only) become ONE object: a player appears in every summarised match of his team, so a 100-day store held ~50x
    duplicates (measured 113 MB -> 19 MB of Python heap for 13k soccer rows). Same keys, values and order, so every
    file written from it is byte-identical. Nothing in the history job mutates these leaf dicts (rows and their
    lists are never shared; new player lists are built from new dicts)."""
    def hook(d):
        if 'id' in d and 'name' in d:
            items = tuple(d.items())
            if all(isinstance(v, _SCALARS) for _, v in items):
                # The value TYPE is part of the key: 1, 1.0 and True hash equal but serialise differently.
                return shared.setdefault(tuple((k, type(v), v) for k, v in items), d)
        return d
    return json.loads(text, object_hook=hook)


def storage_budget_mb():
    """Per-sport isolated history budget. Backfill stops at it; live, summary and detail writes keep going up to
    1.5x so current results are never frozen by old-date backfill (2026-11-18: a fixed 128 MB cap raised on the
    first write of every run, exit 1 forever, nothing stored)."""
    try:
        return max(16, int(os.environ.get('SCOUT_EXPANSION_HISTORY_MB', '512')))
    except ValueError:
        return 512


# drain-1119: a write is BACKFILL when every match it carries started more than this long ago - a re-read summary, roster,
# FotMob or theScore detail of a 90-day-old match is history, not a live result. Before, those were stored as "live"
# and kept writing past the budget up to the 1.5x stop, where even today's results stop. Only matters over budget.
BACKFILL_AGE_H = 48
UPKEEP_S = 25        # store upkeep per run, at most (expansion_compact + expansion_store.tidy) ...
UPKEEP_WARN = 0.7    # ... unless the sport holds >= 70 % of its budget or has untidied stores: then upkeep may use the
                     # rest of the job's time (a 100-200 MB store's VACUUM does not fit 25 s; over the budget the run
                     # spends little on backfill anyway)
VERIFY_S = 10         # sg-stability: archive verification per run, at most (expansion_compact.verify_round)
CHECKPOINT_S = 20     # sg-stability: at most this much catalog work is lost on a kill (SIGKILL / over cap / timeout)
HISTORY_MAX_BYTES = 16_000_000   # sg-stability: ESPN answers here are <= ~2.3 MB; parsed JSON is ~5-8x its size and the
                                 # job's cap is 216 MB - a larger answer is refused (ValueError: counted, run continues)
JOB_S = 165          # the history job's own end: its scheduler timeout is 180 s (startup + exit margin)


def _request_window(sport, previous, cap):
    """Reserve publication time after an interrupted or near-timeout soccer run.

    A finished pass replaces the cursor file, so checkpoint_at without that
    replacement records an actual interruption. Recover the original window
    gradually as the job gets ahead, within the original request counts.
    """
    if sport != "soccer" or os.getenv("SPORTS_SOCCER_WINDOW_1229", "1") != "1" or cap <= 100:
        return cap
    if previous.get("checkpoint_at") or previous.get("stopped") == "sigterm":
        return 100
    elapsed = previous.get("elapsed_ms")
    prior = previous.get("request_window_s")
    if type(elapsed) not in (float, int) or type(prior) not in (float, int) or not (100 <= prior <= cap):
        return cap
    if elapsed >= 145000:
        return max(100, prior - 20)
    if elapsed < 125000:
        return min(cap, prior + 10)
    return prior


def write_phase(feed, competition, phase, catalogs, now=None):
    """The storage phase of one write: 'live' stays 'live' unless every event the feed names (its matches, or the
    event of each event-bearing record) is known to have started more than BACKFILL_AGE_H ago. Unknown start = live."""
    if phase != 'live':
        return phase
    now = now or datetime.now(timezone.utc)
    known = catalogs.get(competition) or {}
    starts = {m.get('event_id'): m.get('start') for m in getattr(feed, 'matches', None) or []}
    events = set(starts)
    for rec in getattr(feed, 'records', None) or []:
        eid = getattr(rec, 'event_id', None)
        if eid:
            events.add(eid)
    if not events:
        return phase
    for eid in events:
        start = starts.get(eid) or (known.get(eid) or {}).get('start')
        try:
            if not start or (now - parse_utc(start)).total_seconds() <= BACKFILL_AGE_H * 3600:
                return phase
        except (TypeError, ValueError):
            return phase
    return 'backfill'


def stored_size(directory):
    """What the history budget counts: every competition store (canonical.db + WAL + SHM) and its archive files."""
    total = 0
    for pattern in ('*/canonical.db*', '*/archive/records/*'):
        for p in Path(directory).glob(pattern):
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


ORPHAN_TEMP_AGE_S = 900


def sweep_orphan_temps(directory, older_than_s=ORPHAN_TEMP_AGE_S, now=None):
    """soccer-grades-1120 (fault injection): a hard kill (OOM / SIGKILL) between mkstemp and os.replace leaves the
    atomic writer's temp copy behind - 13 kills left 13 files, 6.2 MB (up to 1.2 MB each), never removed. Remove
    `history-*.tmp` / `board-*.tmp` older than 15 min under the sport directory (no writer holds one that long: quotes
    time out at 90 s, history at 180 s). Only unfinished copies: the target file of each write is untouched. Archive
    trees are skipped (their own leftovers go to unlisted/). -> number removed."""
    now = time.time() if now is None else now
    removed = 0
    for base, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d != 'archive']
        for name in files:
            if not (name.endswith('.tmp') and name.startswith(('history-', 'board-'))):
                continue
            p = os.path.join(base, name)
            try:
                if now - os.stat(p).st_mtime >= older_than_s:
                    os.unlink(p)
                    removed += 1
            except OSError:
                continue
    return removed


# th-depth-1 (audit_1128): matches.json keeps 100 days, so a past ATP / WTA match older than that lost ESPN's Grand Slam
# flag and with it the best-of the full-match forecast needs (expansion_formats.tour_rule) - that game was dropped from
# the player's history. formats.json keeps only the flag (+ start and name for the Next Gen check) for FORMAT_DAYS.
# Written always (data only); read by research only with TENNIS_HISTORY_DEPTH=1.
FORMAT_COMPETITIONS = frozenset({'atp', 'wta'})
FORMAT_DAYS = 400
FORMAT_FILE = 'formats.json'
FORMAT_READ_LIMIT = 5_000_000


HISTORY_DEPTH_VERSION = 'th-depth-1'
HISTORY_DEPTH = 60          # games read per player/stat before the full-match format filter (research only)
HISTORY_EXTRA = 20          # at most this many format-matched games beyond the displayed 20 reach the forecast


def tennis_history_depth_on():
    """th-depth-1 (audit_1128): ATP / WTA full-match tennis forecasts read the newest 20 games and THEN dropped every
    game of another / unknown best-of, so a recent Grand Slam or a match older than the catalog's 100 days cut the
    sample (export Nov 26: ATP full-match samples 20 on 6 of 49 rows vs 134 of 196 set-1 rows of the same players).
    With TENNIS_HISTORY_DEPTH=1 research reads 60, looks the best-of up in formats.json when the catalog no longer has
    the match, and hands the forecast up to 20 more format-matched games. Default OFF (grade-moving); rollback =0."""
    return os.environ.get('TENNIS_HISTORY_DEPTH', '0') == '1'


def load_formats(folder):
    """{event_id: {'start', 'major', 'name'}} from formats.json, {} when absent / unreadable / over the read limit."""
    path = Path(folder) / FORMAT_FILE
    try:
        if path.stat().st_size > FORMAT_READ_LIMIT:
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_formats(folder, matches, today):
    """Merge the catalog's Grand Slam flags into formats.json (newest wins), keep FORMAT_DAYS. Pure data, no grading."""
    cutoff = (today - timedelta(days=FORMAT_DAYS)).isoformat()
    before = load_formats(folder)
    known = dict(before)
    for eid, m in matches.items():
        if isinstance(m.get('major'), bool) and m.get('start'):
            known[eid] = {'start': m['start'], 'major': m['major'], 'name': m.get('name')}
    kept = {k: v for k, v in known.items() if isinstance(v, dict) and (v.get('start') or '') >= cutoff}
    if kept != before:
        atomic_json(Path(folder) / FORMAT_FILE, kept)
    return kept


def _deferred_relinks(prior):
    """Count only unfinished members the previous pass could actually resolve.

    An old unlinked placeholder counts as present in member_missing. Ordinary
    unresolved offers and deferred alternate lines alone do not qualify. These
    counters grant time only: every new pass must prove the identity again.
    """
    total, unlinked, deferred, found, done = (
        prior.get(k) for k in ("member_markets", "member_unlinked", "deferred_by_time",
                               "relinked_candidates", "relinked"))
    return (all(type(n) is int and n >= 0 for n in (total, unlinked, deferred, found, done))
            and deferred > 0 and found <= total and 0 < found - done <= unlinked <= total)


def _soccer_recovery_hint(state):
    """Keep the last positive queue count through a graceful worker stop.

    This can restore spare time only. Keep the original publication time,
    including across repeated stops. Never mark a market checked here.
    """
    if os.getenv("SPORTS_SOCCER_RECOVERY_1226", "1") != "1":
        return {}
    try:
        prior = state.get("research")
        if prior is None and state.get("stopped") == "sigterm":
            prior = state.get("soccer_pending")
        missing, markets, at = prior["member_missing"], prior["member_markets"], prior["at"]
        if (type(missing) is int and type(markets) is int and 0 < missing <= markets
                and isinstance(at, str) and len(at) <= 40
                and 0 <= (parse_utc(now_utc()) - parse_utc(at)).total_seconds() < 1800):
            return dict(member_missing=missing, member_markets=markets, at=at)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    return {}


def research_budget(sport, previous, remaining):
    """Briefly reuse idle time on a crowded soccer slate with outstanding
    research. Leave room for normal upkeep, serialization and scheduler exit.
    Never extend the job or request additional upstream pages.
    """
    try:
        prior = previous.get("research") or {}
        if sport == "soccer" and "research" not in previous and previous.get("stopped") == "sigterm":
            prior = _soccer_recovery_hint(previous)
        # Until the first run with explicit counters, a large gap between
        # offers and cached markets also qualifies for a recovery pass.
        if "member_missing" in prior:
            backlog = prior["member_missing"] > 0 or _deferred_relinks(prior)
        else:
            backlog = prior.get("offers", 0) - prior.get("markets", 0) >= 100
    except (AttributeError, TypeError, ValueError):
        backlog = False
    if sport == "soccer" and backlog:
        cap = 30
        # Rebuilding a large slate after a fixture change can take many runs.
        # Use only spare time in this same job, after the usual collectors.
        # Require explicit member counters. Unverified/alternate-only deficits
        # never buy extra time. Keep the full verification and upkeep reserve.
        missing, markets = prior.get("member_missing"), prior.get("member_markets")
        if (type(missing) is int and type(markets) is int and 100 <= missing <= markets
                and os.getenv("SPORTS_SOCCER_RECOVERY_1226", "1") == "1"):
            cap = 50
        return min(cap, max(15, remaining - UPKEEP_S - 10))
    return 15


def collect(sport, max_requests=16, max_seconds=150):
    """One resumable small batch; live dates first, one older date per run.

    Separate files and connections per competition/tour. Existing sports jobs
    keep their own locks/budgets. No provider request occurs on a member request.
    """
    if sport not in boards.SPORTS:
        raise ValueError('unknown sport')
    began = time.monotonic()
    directory = boards.root(sport)
    directory.mkdir(parents=True, exist_ok=True)
    state_path = directory / 'history-state.json'
    try:
        state = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    offset = int(state.get('offset', 1))
    today = datetime.now(timezone.utc).date()
    counts = {'requests': 0, 'ok_requests': 0, 'records': 0, 'matches': 0, 'errors': [], 'finished_at': None,
              'storage': 'ok', 'phases': {}}
    swept = sweep_orphan_temps(directory)
    if swept:
        counts['orphan_temps_removed'] = swept
    max_seconds = _request_window(sport, state, max_seconds)
    deadline = (began if sport == 'soccer' else time.monotonic()) + max_seconds
    if sport == 'soccer':
        counts['request_window_s'] = max_seconds
    # 2026-11-18: the ESPN / 365Scores phases stop requesting RESERVE_S early; the research sources run in that reserve
    # (expansion_collect), each with its own cap, never past the same request deadline.
    # With every research phase of this sport switched off there is no reserve: ESPN has 53dad0b's whole window.
    from .expansion_collect import RESERVE_S, graded_inline, research_on
    research = research_on(sport)
    main_deadline = deadline - min(RESERVE_S, max_seconds / 3) if research else deadline
    catalogs, shared = {}, {}
    for comp, (kind, _) in COMPETITIONS.items():
        if kind != sport:
            continue
        path = isolated_database(directory.parent, comp).parent / 'matches.json'
        try:
            if path.stat().st_size <= 5_000_000:
                catalogs[comp] = load_catalog(path.read_text(encoding='utf-8'), shared)
        except (OSError, ValueError):
            pass

    request_limit = [max_requests]
    if sport == 'soccer':
        counts['final_boxes'] = {'reread': summary_final_reread_on(), 'requested': 0, 'completed': 0,
                                 'pending': 0, 'players': 0, 'retry_due': 0, 'recovered': 0}
    slate = None    # only the six base competitions are eligible until the ESPN ramp is declared

    def get(url, params, timeout=10, page=None):
        from .expansion_sources import get_json, get_page
        if counts['requests'] >= request_limit[0] or time.monotonic() >= main_deadline or stopping():
            raise StopIteration
        counts['requests'] += 1
        if page is not None:      # R7 fm-pages-1204: FotMob public page (graded_inline, research all off) -> page(html)
            body = get_page(sport, url, page, params=params, timeout=timeout, tries=1)
        else:
            body = get_json(sport, url, params=params, timeout=timeout, tries=1, max_bytes=HISTORY_MAX_BYTES)
        counts['ok_requests'] += 1
        return body

    budget = storage_budget_mb() * 1024 * 1024
    advanced = False
    width = 7 if sport == 'tennis' else 1
    dirty, last_checkpoint = set(), [time.monotonic()]
    new_rows = [0]                                         # audit-1215 #47: rows really stored (stored_at)
    skip_identical = sport == 'soccer' and os.getenv('SPORTS_SOCCER_SAME_1229', '1') == '1'

    def save_progress(phase):
        snapshot = {**state, 'offset': next_offset(), 'checkpoint_at': now_utc()}
        if sport == 'soccer':
            # An unfinished run never replaces the last completed run's
            # requests, research summary, finished_at, or source health.
            snapshot['in_progress'] = {
                'phase': phase, 'elapsed_ms': round(1000 * (time.monotonic() - began)),
                **{k: counts[k] for k in ('catalog_write_ms', 'catalog_same', 'request_window_s',
                                           'before_research_ms', 'research_ms') if k in counts}}
        if new_rows[0]:
            snapshot['stored_at'] = counts.get('stored_at') or now_utc()
        atomic_json(state_path, snapshot)

    def stored_bytes():
        return stored_size(directory)

    def persist(feed, competition, phase=None):
        """Store one feed. Never raises for the storage budget: backfill is skipped at the budget, everything is
        skipped at 1.5x it, and the run carries on with the next source. -> True when written.
        phase None (rosters, schedules, summaries, research details): 'live' unless every match it names started
        more than BACKFILL_AGE_H ago (write_phase). The scoreboard windows pass their own phase, unchanged."""
        path = isolated_database(directory.parent, competition)
        size = stored_bytes()
        if phase is None:
            phase = write_phase(feed, competition, 'live', catalogs)
        if size > budget * 1.5 or (phase == 'backfill' and size > budget):
            counts['storage'] = 'full' if size > budget * 1.5 else 'backfill_paused'
            return False
        con = store.connect(path)
        try:
            result = store.put_many(con, feed.records)
            counts['records'] += len(result.get('record_ids', []))
            new_rows[0] += sum(result.get(k, 0) for k in ('inserted', 'revision', 'late'))
        finally:
            con.close()
        if competition not in catalogs:
            try:
                catalogs[competition] = load_catalog((path.parent / 'matches.json').read_text(encoding='utf-8'), shared)
            except (OSError, ValueError):
                catalogs[competition] = {}
        for match in feed.matches:
            previous = catalogs[competition].get(match['event_id'], {})
            for field in ('surface', 'best_of'):
                if match.get(field) is None and previous.get(field) is not None:
                    match[field] = previous[field]
            catalogs[competition][match['event_id']] = merge_catalog_game(previous, match)
        counts['matches'] += len(feed.matches)
        dirty.add(competition)
        if time.monotonic() - last_checkpoint[0] >= CHECKPOINT_S:
            checkpoint()
        return True

    def checkpoint(final=False):
        """sg-stability 2026-11-20: save what this run learned so far - every changed competition's matches.json (roster
        identities, summary_checked_at marks), current-matches.json and the cursor. Before, all of it was written once at
        the end: a deploy SIGTERM, an over-cap kill or the timeout lost it and the next runs re-read those summaries
        (request budget, 429 headroom). Stored result rows were never lost (committed per competition)."""
        checkpoint_start = time.monotonic()
        cutoff = (today - timedelta(days=100)).isoformat()
        for competition in sorted(dirty if not final else set(catalogs)):
            matches = catalogs.get(competition)
            if matches is None:
                continue
            folder = isolated_database(directory.parent, competition).parent
            if competition in FORMAT_COMPETITIONS:
                try:
                    remember_formats(folder, matches, today)   # before the 100-day prune drops the Grand Slam flag
                except (OSError, ValueError, TypeError):
                    pass                                       # data only: never blocks the catalog write below
            retained = {key: match for key, match in matches.items() if (match.get('start') or '') >= cutoff}
            target = folder / 'matches.json'
            if skip_identical and _same_catalog(target, retained):
                # The catalog's mtime is part of the published research proof.
                counts['catalog_same'] = counts.get('catalog_same', 0) + 1
            else:
                atomic_json(target, retained)
        dirty.clear()
        earliest = (datetime.now(timezone.utc)-timedelta(hours=2)).isoformat().replace('+00:00','Z')
        atomic_json(directory / 'current-matches.json',
                    fit_matches([m for matches in catalogs.values() for m in matches.values()
                                 if (m.get('start') or '') >= earliest], offered(directory)))
        last_checkpoint[0] = time.monotonic()
        counts['catalog_write_ms'] = counts.get('catalog_write_ms', 0) + round(1000 * (last_checkpoint[0] - checkpoint_start))
        if not final:
            save_progress('collect')

    def next_offset():
        return (1 if offset+width>90 else offset+width) if advanced else offset

    def persist_backfill(feed, competition):
        return persist(feed, competition, 'backfill')

    # A one-week scoreboard window also returns a tennis tournament's completed
    # rounds; the older cursor advances only after its scoreboard was fetched.
    # Live window starts yesterday (UTC): evening matches that end after midnight must reach final now, not on
    # the next 90-day backfill cycle.
    # Tennis live requests are SINGLE dates: for a date range ESPN picks tournaments by their start date, so
    # yesterday..today+2 returned no events during the ATP Finals (started three days earlier; verified
    # 2026-11-18: range 0 events, single date 30 ATP and 42 WTA matches). A single date returns every tournament
    # in progress with all its rounds. Today first; yesterday because the day after a tournament's last day no
    # longer returns it (verified: Stockholm, last day 2026-11-14, absent on 20261115); tomorrow for one about to start.
    requests = ([('live', f'{today+timedelta(days=i):%Y%m%d}') for i in range(-1, 3)]
                if sport == 'soccer' else [('live', f'{today+timedelta(days=i):%Y%m%d}') for i in (0, -1, 1)])
    if sport == 'soccer':
        requests.extend(('live', day) for day in soccer_offer_dates(directory, today, offset))
    # Tennis providers accept bounded date ranges. Seven days per request
    # avoids spending 7.5 hours walking 90 individual dates on a new store.
    width = 7 if sport == 'tennis' else 1
    requests.append(('backfill', f'{today-timedelta(days=min(90,offset+width-1)):%Y%m%d}-{today-timedelta(days=offset):%Y%m%d}'
                     if width>1 else f'{today-timedelta(days=offset):%Y%m%d}'))
    try:
        for phase, dates in requests:
            phase_ok = True
            if phase == 'backfill' and stored_bytes() > budget:
                counts['storage'] = 'full' if stored_bytes() > budget * 1.5 else 'backfill_paused'
                counts['phases']['backfill'] = 'paused'
                continue
            for comp in (('all',) if sport == 'soccer' else ('atp', 'wta')):
                try:
                    body = get(f'https://site.api.espn.com/apis/site/v2/sports/{sport}/{comp}/scoreboard',
                               {'dates': dates, 'limit': 1000})   # 200 cut busy days (Nov 21: 225 events)
                except (net.HttpError, ValueError, OSError) as e:
                    retries.note(counts, 'scoreboard', comp, dates, e)
                    counts['errors'].append(type(e).__name__)
                    phase_ok = False
                    continue
                if sport == 'tennis':
                    # doubles-1 (soccer-grades-1120 fair): the same body's doubles fixtures, own bounded file
                    try:
                        from . import expansion_doubles
                        expansion_doubles.absorb(directory, expansion_doubles.parse(body, comp, now_utc()))
                    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
                        counts['errors'].append('doubles_' + type(e).__name__)
                grouped = {}
                for event in body.get('events') or []:
                    actual = soccer_competition(event) if sport == 'soccer' else comp
                    if actual:
                        grouped.setdefault(actual, []).append(event)
                for actual, events in grouped.items():
                    # One competition's write failure never aborts the other competitions or sources.
                    try:
                        read_at = now_utc()
                        feed = parse_scoreboard({'events': events}, actual, read_at)
                        if phase != "backfill":
                            from forecast_feedback import event_clock
                            event_clock.record("expansion",directory,sport,feed.matches,read_at)
                        if not persist(feed, actual, phase):
                            phase_ok = False
                    except (ValueError, OSError, sqlite3.Error) as e:
                        retries.note(counts, 'event_write', actual, dates, e)
                        counts['errors'].append(type(e).__name__)
                        phase_ok = False
            if not phase_ok or phase not in counts['phases']:
                counts['phases'][phase] = 'ok' if phase_ok else 'partial'
            if phase == 'backfill' and phase_ok:
                advanced = True
        checkpoint()
        if sport == 'soccer':
            slate = {}
            slate['source_errors'] = counts.setdefault('source_errors', [])
            # ir-1 (expansion-elig-1204, PREREG_ADDENDUM_2 section 3): a newer competition whose summaries were never read
            # is declared an ESPN ramp BEFORE any of its summaries is persisted; a failed declaration write skips the run's
            # soccer summaries (nothing persisted without the marker)
            from . import expansion_ingest
            expansion_ingest.collector_pass(directory, newer_summary_finals(catalogs, offered(directory)), 'espn', now_utc())
            counts['errors'].extend(collect_soccer_teams(catalogs, get, persist, directory, 'base', slate=slate))

            def summaries(base_slots, new_slots, deficit_slots=0):
                # Scoreboards get their budget first. Pending summaries stay in the
                # catalog across runs, so advancing the date cannot lose a busy day.
                recent, instant = offered(directory), datetime.now(timezone.utc)
                pending = [m for matches in catalogs.values() for m in matches.values()
                           if (m.get('competition') in BASE_COMPETITIONS) == bool(base_slots)
                           and summary_due(m, recent, instant)]
                if stored_bytes() > budget:
                    # over budget: a summary of a match that started > BACKFILL_AGE_H ago would be declined - never
                    # spend a request (or a slot) on it; it stays unchecked and is read once there is room again
                    pending = [m for m in pending if not m.get('start') or
                               (instant - parse_utc(m['start'])).total_seconds() <= BACKFILL_AGE_H * 3600]
                # Check imminent offered events first, then the oldest unchecked
                # summary. Once checked, a game waits its interval and frees the queue.
                offered_teams = {p['team_id'] for rows in catalogs.values() for m in rows.values()
                                 for p in m.get('players', []) if p.get('identity_source') == 'espn_team_roster'}
                if summary_final_reread_on():
                    counts['final_boxes']['retry_due'] += sum(
                        m.get('status') == 'final' and _read_before_final(m, instant) for m in pending)
                for match in summary_queue(pending, offered_teams, base_slots, new_slots, deficit_slots):
                    actual = match['competition']
                    eid = match['event_id'].split(':')[-2]
                    try:
                        summary = get(f'https://site.api.espn.com/apis/site/v2/sports/soccer/{actual}/summary', {'event':eid})
                        match['summary_attempt_at'] = now_utc()
                        if (summary.get('header', {}).get('league') or {}).get('slug') != actual:
                            raise ValueError('summary competition mismatch')
                        box = counts['final_boxes']
                        verify = box['reread'] and match.get('status') == 'final'
                        retry = verify and _read_before_final(match, instant)
                        if verify:
                            box['requested'] += 1
                        quarantine = []
                        if verify:
                            summary, quarantine = soccer_final.exclude_unused(summary)
                        observed = now_utc()
                        records = parse_summary(summary, actual, eid, observed)
                        complete, n_players = (soccer_final.inspect(summary, match, records.records)
                                               if verify else (None, 0))
                        if complete is True:
                            from . import expansion_final_stats
                            records.records.extend(expansion_final_stats.additional(directory, summary, match, observed))
                        players = roster_identity(summary, match)
                        # An interim/one-team box cannot evict a complete saved lineup.
                        if players and complete is not False:
                            match['players'] = players
                        records.records.extend(parse_context(summary,match,now_utc()).records)
                        if persist(records, actual):    # declined at the budget: still unchecked, read again later
                            soccer_final.stamp(match, now_utc(), complete, quarantine)
                            if complete is True:
                                # Display-only evidence from this same committed final.
                                # Keep it out of every forecast and settlement store.
                                try:
                                    from . import soccer_starter_log
                                    soccer_starter_log.capture(directory / actual, summary, match, observed, records.records)
                                except Exception as exc:
                                    box['starter_log_error'] = type(exc).__name__
                                try:
                                    from . import soccer_period_results
                                    period = soccer_period_results.on_final(directory,summary,match,now_utc())
                                    if period:
                                        box.setdefault('private_halves', []).append(period)
                                except Exception as exc:
                                    # Comparison storage cannot invalidate a saved full match.
                                    box.setdefault('private_halves', []).append({'error':type(exc).__name__})
                            if verify and quarantine:
                                box.setdefault('excluded_reserves', []).append({
                                    'competition': actual, 'event': eid, 'ids': quarantine})
                            if verify:
                                box['completed' if complete else 'pending'] += 1
                                box['players'] += n_players
                                box['recovered'] += int(retry and complete)
                    except (net.HttpError, ValueError, OSError, KeyError, IndexError, TypeError, AttributeError, sqlite3.Error) as e:
                        match['summary_attempt_at'] = now_utc()
                        retries.note(counts, 'summary', actual, eid, e)
                        counts['errors'].append(type(e).__name__)
                    dirty.add(actual)
                checkpoint()
            try:
                summaries(6, 0)                             # the 53dad0b competitions: 6 slots, 53dad0b order
            except StopIteration:                           # base budget spent: base work stops exactly as before;
                if not research or stopping():              # sg-scope: the newer-competition pass still gets its
                    raise                                   # own DEFICIT_REQUESTS below (never after a SIGTERM)
            if research:
                # Newer competitions only from what the shared budget has left after the graded work: up to 2 more
                # roster refreshes, then up to 2 more summaries.
                # soccer-grades-1120: never-loaded rosters of offered fixtures (board + league-tab rows), on their own
                # FIRST_ROSTER_REQUESTS, after the graded base work and before the newer-competition pass
                used = counts['requests']
                request_limit[0] = used + FIRST_ROSTER_REQUESTS
                try:
                    counts['errors'].extend(first_rosters(catalogs, get, directory, slate))
                except StopIteration:
                    if stopping():
                        raise
                request_limit[0] = max_requests + DEFICIT_REQUESTS + (counts['requests'] - used)   # sg-scope: newer competitions only
                counts['errors'].extend(collect_soccer_teams(catalogs, get, persist, directory, 'new', slate=slate))
                summaries(0, 2, DEFICIT_SLOTS)
                try:                                        # ir-1: latch the newer competitions whose backlog is read
                    expansion_ingest.settle_pass(directory, newer_summary_finals(catalogs, offered(directory)), 'espn',
                                                 now_utc())
                except (OSError, ValueError, TypeError):
                    pass
            else:
                counts['errors'].extend(graded_inline(sport, catalogs, get, persist, directory))
        else:
            from .expansion_challenger import collect as collect_challenger
            counts['errors'].extend(collect_challenger(catalogs,get,persist,directory,persist_backfill))
            if not research:
                counts['errors'].extend(graded_inline(sport, catalogs, get, persist, directory))
    except StopIteration:
        pass
    except (net.HttpError, ValueError, OSError, sqlite3.Error) as e:
        counts['errors'].append(type(e).__name__)
    if research and not stopping():
        # FotMob (soccer) / theScore (tennis) run here, with football-data and exchange prices, in the reserve.
        from .expansion_collect import run as run_sources
        counts['sources'] = run_sources(sport, catalogs, persist, directory, deadline)
        # PG-05C. Only idle research time *after* scored and existing enrichment sources.
        if sport == 'soccer' and max_requests > 0 and not stopping() and counts['storage'] != 'full':
            from . import soccer_lineups
            try:
                counts['sources']['lineups'] = soccer_lineups.run(catalogs, slate or {}, persist, directory, deadline)
            except (ValueError, TypeError, KeyError, AttributeError, OSError, sqlite3.Error, OverflowError) as exc:
                counts['errors'].append('lineups_' + type(exc).__name__)
        for phase in counts['sources'].values():
            counts['errors'].extend(phase['errors'])
            counts['requests'] += phase['requests']
            counts['ok_requests'] += phase['ok']
    else:
        counts['sources'] = {}                               # all research off: graded collectors ran inline (53dad0b)
    checkpoint(final=True)                                   # every catalog, as before (byte-identical files)
    if sport == 'soccer':
        save_progress('stages')
        try:                                               # sg-scope: stage facts of stored finals (extra-time rule)
            from .expansion_scope import update_stages
            counts['stages'] = update_stages(directory, catalogs)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            counts['stages'] = {'error': type(e).__name__}
        from .expansion_forecasts import xcomp_on
        if xcomp_on():
            try:                                           # xc-1: which stores hold each player (exact ids)
                counts['player_competitions'] = write_player_competitions(directory, catalogs)
            except (OSError, ValueError, TypeError, AttributeError) as e:
                counts['player_competitions'] = {'error': type(e).__name__}
    catalogs.clear()                                       # publish reads its own bounded files; free the catalogs
    shared.clear()
    from .expansion_research import publish
    # When results were last really stored (not when research.json was rebuilt): the freshness members see.
    counts['stored_at'] = now_utc() if new_rows[0] else state.get('stored_at')
    if stopping():                                           # SIGTERM: save the cursor now, leave the rest to the next run
        counts['stopped'] = 'sigterm'
        counts['finished_at'] = now_utc()
        saved = {**counts, 'offset': next_offset()}
        if sport == "soccer" and (hint := _soccer_recovery_hint(state)):
            saved["soccer_pending"] = hint
        atomic_json(state_path, saved)
        return counts
    remaining = deadline - max_seconds + JOB_S - time.monotonic()
    seconds = research_budget(sport, state, remaining)
    publishing = time.monotonic()
    counts['before_research_ms'] = round(1000 * (publishing - began))
    if sport == 'soccer':
        save_progress('publish')
    counts['research'] = publish(sport, budget_s=seconds, results_at=counts['stored_at'])
    counts['research_ms'] = round(1000 * (time.monotonic() - publishing))
    if sport == 'soccer':
        save_progress('upkeep')
    # drain-1119: store upkeep in what is left of the job's 180 s, at most UPKEEP_S - lossless: cold results move to
    # verified archive files (sports/expansion_compact.py, SCOUT_EXPANSION_COMPACT=0 switches it off), then untidied
    # stores drop their unused indexes and VACUUM (sports/expansion_store.py)
    job_end = deadline - max_seconds + JOB_S
    end = min(time.monotonic() + UPKEEP_S, job_end)
    try:
        from . import expansion_store
        untidied = expansion_store.pending(directory)
        if untidied or stored_bytes() >= UPKEEP_WARN * budget:
            end = job_end
            counts['upkeep'] = 'extended'
    except (OSError, sqlite3.Error):
        untidied = []
    try:
        # sg-stability: scheduled re-read of every archive of this sport (stalest first, each at least daily) - before
        # compaction so an extended upkeep never starves it; free when nothing is due
        from . import expansion_compact
        if job_end - time.monotonic() > 3:
            counts['verify'] = expansion_compact.verify_round(directory, min(VERIFY_S, job_end - time.monotonic() - 2))
    except (OSError, sqlite3.Error, ValueError) as e:
        counts['verify'] = {'error': type(e).__name__}
    try:
        from . import expansion_compact
        if expansion_compact.enabled() and end - time.monotonic() > 2:
            counts['compact'] = expansion_compact.compact_all(directory, (end - time.monotonic()) * (0.4 if untidied else 0.6))
    except (OSError, sqlite3.Error) as e:
        counts['compact'] = {'error': type(e).__name__}
    try:
        from .expansion_store import tidy
        if untidied and end - time.monotonic() > 1:
            counts['tidy'] = tidy(directory, end - time.monotonic())
    except (OSError, sqlite3.Error) as e:
        counts['tidy'] = {'error': type(e).__name__}
    counts['finished_at'] = now_utc()
    if sport == 'soccer':
        counts['elapsed_ms'] = round(1000 * (time.monotonic() - began))
    atomic_json(state_path, {**counts, 'offset': next_offset()})
    try:
        record_storage(directory, stored_bytes(), counts['storage'])
    except (OSError, ValueError):
        pass
    return counts


STORAGE_SAMPLES_H = 48


def record_storage(directory, canonical_bytes, state, now=None):
    """storage.json (worker-written, read by ops): one (time, canonical bytes) sample per run for the last 48 h and the
    run's budget state - so ops shows size, growth and state without opening a database."""
    now = now or datetime.now(timezone.utc)
    path = Path(directory) / 'storage.json'
    try:
        old = json.loads(path.read_text(encoding='utf-8'))
        samples = [x for x in old.get('samples', []) if isinstance(x, list) and len(x) == 2 and
                   (now - parse_utc(x[0])).total_seconds() <= STORAGE_SAMPLES_H * 3600]
    except (OSError, ValueError, AttributeError, TypeError):
        samples = []
    samples.append([now.strftime('%Y-%m-%dT%H:%M:%SZ'), int(canonical_bytes)])
    atomic_json(path, {'at': samples[-1][0], 'canonical_bytes': int(canonical_bytes), 'state': state,
                       'samples': samples[-600:]})


def storage_status(sport, top=10):
    """Per-sport store sizes for ops - stat() sizes and small worker-written JSON only, never a database open.
    canonical_mb counts exactly what the history budget counts (stored_size: stores + their archive files)."""
    directory = boards.root(sport)
    budget = storage_budget_mb()
    out = {'enabled': boards.enabled(sport), 'budget_mb': budget, 'stop_mb': round(budget * 1.5, 1),
           'canonical_mb': None, 'state': None, 'pct_of_budget': None, 'mb_24h': None, 'largest': [],
           'other_mb': {}, 'quotes_mb': None, 'quotes_cap_mb': 250}
    if not directory.is_dir():
        return out
    comps, other, archived = {}, {}, 0
    for pattern in ('*/canonical.db*', '*/archive/records/*'):
        for p in directory.glob(pattern):
            try:
                comp = p.parent.name if pattern.startswith('*/canonical') else p.parent.parent.parent.name
                comps[comp] = comps.get(comp, 0) + p.stat().st_size
                if not pattern.startswith('*/canonical'):
                    archived += p.stat().st_size
            except OSError:
                pass
    out['archive_mb'] = round(archived / 1048576, 1)
    for p in directory.iterdir():
        try:
            if p.is_file():
                key = p.name.split('.db')[0] + '.db' if '.db' in p.name else p.name
                other[key] = other.get(key, 0) + p.stat().st_size
        except OSError:
            pass
    total = sum(comps.values())
    out['canonical_mb'] = round(total / 1048576, 1)
    out['pct_of_budget'] = round(100.0 * total / (budget * 1048576), 1)
    out['largest'] = [{'competition': c, 'mb': round(b / 1048576, 1)}
                      for c, b in sorted(comps.items(), key=lambda kv: -kv[1])[:top]]
    out['competitions'] = len(comps)
    out['other_mb'] = {k: round(v / 1048576, 2) for k, v in sorted(other.items(), key=lambda kv: -kv[1])[:12]}
    out['quotes_mb'] = round(other.get('quotes.db', 0) / 1048576, 1)
    try:
        from .expansion_compact import verify_status
        out['archive_verify'] = verify_status(directory)
    except Exception:                                   # noqa: BLE001 - ops never breaks on it
        out['archive_verify'] = None
    out['quotes_history'] = quotes_history_status(directory)
    out['history_run'] = history_run_status(directory)
    out['side_stores'] = side_store_status(directory)
    out['state'] = ('full' if total > budget * 1.5 * 1048576 else 'backfill_paused' if total > budget * 1048576
                    else 'warn' if total > 0.7 * budget * 1048576 else 'ok')
    try:
        path = directory / 'storage.json'
        if path.stat().st_size <= 65536:
            rec = json.loads(path.read_text(encoding='utf-8'))
            out['last_run'] = {'at': rec.get('at'), 'state': rec.get('state'),
                               'mb': round(int(rec.get('canonical_bytes') or 0) / 1048576, 1)}
            samples = rec.get('samples') or []
            now = datetime.now(timezone.utc)
            old = [x for x in samples if (now - parse_utc(x[0])).total_seconds() >= 24 * 3600]
            base = old[-1] if old else (samples[0] if samples else None)
            if base:                                    # growth since the newest sample >= 24 h old (else the
                hours = (now - parse_utc(base[0])).total_seconds() / 3600   # oldest one: a shorter window, stated)
                out['growth_mb'] = round((total - int(base[1])) / 1048576, 1)
                out['growth_window_h'] = round(hours, 1)
                if hours >= 24:
                    out['mb_24h'] = out['growth_mb']
    except (OSError, ValueError, AttributeError, TypeError, IndexError):
        pass
    return out


def history_run_status(directory):
    """Expose partial collector failures without reading databases or large files."""
    try:
        path = Path(directory) / 'history-state.json'
        if path.stat().st_size > 65536:
            return {'error': 'status_too_large'}
        rec = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rec, dict):
            return {'error': 'invalid_status'}
        fields = ('finished_at', 'stored_at', 'requests', 'ok_requests', 'records',
                  'matches', 'errors', 'storage', 'phases', 'sources', 'research', 'offset', 'stopped', 'final_boxes', 'source_errors',
                  'catalog_write_ms', 'before_research_ms', 'research_ms', 'elapsed_ms',
                  'request_window_s', 'catalog_same', 'checkpoint_at', 'in_progress')
        return {k: rec[k] for k in fields if k in rec}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {'error': 'unreadable_status'}


def quotes_history_status(directory):
    """The quotes job's own quotes-history.json (sg-stability): live MB against the cap, state, archive progress and a
    days-to-cap estimate from its 48 h samples. Small file only."""
    try:
        p = Path(directory) / 'quotes-history.json'
        if p.stat().st_size > 262144:
            return None
        q = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    out = {'at': q.get('at'), 'state': q.get('state'), 'live_mb': q.get('live_mb'), 'file_mb': q.get('file_mb'),
           'cap_mb': q.get('cap_mb'), 'error': q.get('error'),
           # soccer-board-1125: demon / goblin revisions left out of the last run because the store is past 80% of its cap
           'alt_skipped': q.get('alt_skipped'),
           'archive': {k: (q.get('archive') or {}).get(k) for k in ('rows', 'parts', 'pending', 'error', 'archived', 'cold_h')}}
    if 'underdog_portraits' in q:
        from .expansion_images import checked_counts
        if checked_counts(q['underdog_portraits']):
            out['underdog_portraits'] = q['underdog_portraits']
    samples = [s for s in q.get('samples') or [] if isinstance(s, list) and len(s) == 2]
    try:
        if len(samples) >= 2 and q.get('live_mb') is not None and q.get('cap_mb'):
            hours = (parse_utc(samples[-1][0]) - parse_utc(samples[0][0])).total_seconds() / 3600
            rate = (float(samples[-1][1]) - float(samples[0][1])) / hours if hours >= 6 else None
            out['mb_per_day'] = None if rate is None else round(rate * 24, 1)
            if rate and rate > 0:
                out['days_to_cap'] = round((float(q['cap_mb']) - float(q['live_mb'])) / rate / 24, 1)
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return out


def side_store_status(directory):
    """learning / forecasts status from the learning job's learning-status.json (its storage block)."""
    try:
        p = Path(directory) / 'learning-status.json'
        if p.stat().st_size > 65536:
            return None
        return (json.loads(p.read_text(encoding='utf-8')).get('storage') or None)
    except (OSError, ValueError, AttributeError):
        return None


def results_at(sport):
    """Last time this sport's history job really stored result rows (None when never)."""
    try:
        return json.loads((boards.root(sport) / 'history-state.json').read_text(encoding='utf-8')).get('stored_at')
    except (OSError, ValueError, AttributeError):
        return None


PLAYER_COMPETITIONS = 'player-competitions.json'   # xc-1 (expansion_forecasts.xcomp_on): written by the history job
PLAYER_COMPETITIONS_BYTES = 2_500_000


def player_competitions(catalogs):
    """xc-1: {exact ESPN athlete id: sorted competitions} for every soccer player listed on a FINAL match of a stored
    competition (the catalogs' match rosters, exact ids, never names). A cup debutant's league is listed even though
    his cup store has no game yet. Only says which stores to read: the store's own rows decide what a game is. Pure."""
    seen = {}
    for comp, matches in (catalogs or {}).items():
        if COMPETITIONS.get(comp, (None,))[0] != 'soccer':
            continue
        for m in (matches or {}).values():
            if m.get('status') != 'final':
                continue
            for p in m.get('players') or ():
                pid = p.get('id')
                if isinstance(pid, str) and pid.startswith(_ESPN_PLAYER):
                    seen.setdefault(pid, set()).add(comp)
    return {pid: sorted(c) for pid, c in sorted(seen.items())}


_ESPN_PLAYER = 'soccer:player:espn:'


def write_player_competitions(directory, catalogs):
    """History job (worker) only, soccer, SOCCER_XCOMP_HISTORY=1: player-competitions.json, compact (ESPN number ->
    competition indexes). -> players written, or None when it would pass its read limit (the previous file is kept).
    A competition whose catalog was not read this run (read error, over 5 MB, absent) keeps its previous players: the
    index never shrinks because a catalog was missing (transient-failure rule); a read catalog replaces its own part."""
    index = player_competitions(catalogs)
    read = set(catalogs or ())
    for pid, comps in load_player_competitions(directory).items():
        carried = [c for c in comps if c not in read]
        if carried:
            index[pid] = sorted(set(index.get(pid, ())) | set(carried))
    comps = sorted({c for v in index.values() for c in v})
    at = {c: i for i, c in enumerate(comps)}
    doc = {'version': 'xc-1', 'at': now_utc(), 'competitions': comps,
           'players': {pid[len(_ESPN_PLAYER):]: [at[c] for c in v] for pid, v in index.items()}}
    if len(json.dumps(doc, separators=(',', ':'))) > PLAYER_COMPETITIONS_BYTES:
        return None
    atomic_json(Path(directory) / PLAYER_COMPETITIONS, doc)
    return len(index)


def load_player_competitions(directory):
    """{exact ESPN player id: [competitions]} from player-competitions.json (bounded, never raises; {} when absent)."""
    try:
        path = Path(directory) / PLAYER_COMPETITIONS
        if path.stat().st_size > PLAYER_COMPETITIONS_BYTES:
            return {}
        doc = json.loads(path.read_text(encoding='utf-8'))
        comps, players = doc.get('competitions'), doc.get('players')
        if not isinstance(comps, list) or not isinstance(players, dict):
            return {}
        return {_ESPN_PLAYER + k: [comps[i] for i in v if isinstance(i, int) and 0 <= i < len(comps)]
                for k, v in players.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _file_signature(path):
    def stamp(p):
        try:
            info = p.stat()
        except FileNotFoundError:
            return (0, 0)
        return info.st_mtime_ns, info.st_size
    return stamp(path), stamp(Path(str(path) + '-wal'))


@lru_cache(maxsize=2)
def _matches(path, stamp, size):
    return json.loads(Path(path).read_text(encoding='utf-8'))


_EVENTS = {}          # sg-fair: (path, signature) -> {(event_id, before): event record}; same store file = same answers
_EVENTS_ON = [False]  # on only while research.publish runs (worker); member requests never fill it
_MISS = object()
_RESEARCH_READERS = {}  # bounded, read-only, worker-run lifetime; never used by member requests


# Complete player pages only, in the offline research worker. A
# StatObservation's source_key includes event, player, scope AND stat, so
# filtering its current revisions after the query is equivalent only when
# every row for this player fits. Otherwise retain the per-stat queries.
_PLAYER_ROWS = {}


def _soccer_stat_rows(con, player, before, limit):
    # Preserve the hot + archived revision selection, as-of and page limit.
    # SQLite can otherwise scan every cold stat in the league for one player.
    # Kind is common, player_id is selective. Read only what the worker uses
    # for grouping and store._rec, through the same archive views.
    if 'stat' not in store.archived_kinds(con):
        return store._latest_rows(con, 'stat', 'player_id=?', [player], before, limit)
    where = f'likelihood(kind = ?, 0.25) AND {store.CURRENT_SQL} AND player_id=? AND known_at <= ?'
    heads = store._archive_heads(con, where, ['stat', player, before], limit)
    rids = [row[0] for row in heads]
    del heads
    from . import archive
    found = {}
    for part in archive.fetch_order(con, rids):
        query = f"SELECT rid, stat, payload FROM records_all WHERE rid IN ({','.join('?' * len(part))})"
        for row in con.execute(query, part):
            found[row['rid']] = row
    return [found[rid] for rid in rids if rid in found]


def research_stats(path, signature, player, before, *, keep_previous=False):
    key = (path, signature, player, before)
    paired = keep_previous and _EVENTS_ON[0]
    if paired:
        for previous in list(_PLAYER_ROWS):
            if previous[:2] != key[:2] or previous[3] != before:
                del _PLAYER_ROWS[previous]
    if _EVENTS_ON[0] and key in _PLAYER_ROWS:
        _PLAYER_ROWS[key] = _PLAYER_ROWS.pop(key)
        return sorted(_PLAYER_ROWS[key])
    if not paired:
        _PLAYER_ROWS.clear()
    elif len(_PLAYER_ROWS) == 2:
        del _PLAYER_ROWS[next(iter(_PLAYER_ROWS))]
    # Two rotating queues share the original 2,000-row limit. If the
    # requested page may be truncated, discard both and read it alone.
    limit = 2000 - sum(len(rows) for page in _PLAYER_ROWS.values() for rows in page.values())
    con, owned = _history_reader(path, signature)
    try:
        def read(count):
            if (paired and before and isinstance(con, sqlite3.Connection)
                    and os.getenv('SPORTS_SOCCER_STAT_SEEK_1226', '1') == '1'):
                return _soccer_stat_rows(con, player, before, count)
            return store._latest_rows(con, 'stat', 'player_id=?', [player], before, count)
        rows = read(limit)
        if limit < 2000 and len(rows) >= limit:
            del rows
            _PLAYER_ROWS.clear()
            rows = read(2000)
        by_stat = {}
        for row in rows:
            by_stat.setdefault(row['stat'], []).append(row)
        if not owned and len(rows) < 2000:
            _PLAYER_ROWS[path, signature, player, before] = by_stat
        return sorted(by_stat)
    finally:
        if owned:
            con.close()


def close_research_readers():
    _PLAYER_ROWS.clear()
    for con in _RESEARCH_READERS.values():
        con.close()
    _RESEARCH_READERS.clear()


def _history_reader(path, signature):
    if not _EVENTS_ON[0]:
        return store.connect(path, read_only=True), True
    key = (path, signature)
    if key not in _RESEARCH_READERS:
        # Every stat used to reinstall archive views on a new connection. Reuse
        # only unchanged stores, with a small bound on SQLite's combined cache.
        for old in list(_RESEARCH_READERS):
            if old[0] == path:
                _RESEARCH_READERS.pop(old).close()
        if len(_RESEARCH_READERS) >= 4:
            _RESEARCH_READERS.pop(next(iter(_RESEARCH_READERS))).close()
        con = store.connect(path, read_only=True)
        con.execute('PRAGMA cache_size=-512')
        _RESEARCH_READERS[key] = con
    return _RESEARCH_READERS[key], False


_EVENT_SOURCE = object()


def _seek_event(con, cache, event_id, before):
    """Use the existing (kind,source,source_key,late,revision) index if exact.

    The old lookup scans a league for every prior match. Only a single
    proven source permits the additional equality clause. Check SQLite's
    database generation on this reader across the query. Default to the
    original cross-provider lookup if anything moves, including in WAL.
    """
    fallback = store._any_event
    if (not isinstance(con, sqlite3.Connection) or not before or
            os.getenv("SPORTS_EVENT_SEEK_1213", "1") != "1"):
        return fallback(con, event_id, before)
    def generation():
        return id(con), con.total_changes, con.execute("PRAGMA main.data_version").fetchone()[0]
    try:
        version = generation()
        if cache.get(_EVENT_SOURCE, (None,))[0] != version:
            sources = con.execute("SELECT DISTINCT source FROM records WHERE kind='event' LIMIT 2").fetchall()
            cache[_EVENT_SOURCE] = (version, sources[0][0] if len(sources) == 1 else None)
        source = cache[_EVENT_SOURCE][1]
        if source:
            row = con.execute("SELECT * FROM records WHERE kind='event' AND source=? AND source_key=? "
                              f"AND known_at <= ? AND {store.CURRENT_SQL} ORDER BY revision DESC LIMIT 1",
                              (source, event_id, before)).fetchone()
            if generation() == version:
                return store._rec(row)
    except sqlite3.Error:
        pass
    return fallback(con, event_id, before)


def _event(con, path, signature, event_id, before):
    """store._any_event, memoised per store file signature while research.publish runs. It reads up to 40 stats of one
    player and each stat looked up the same events again (tennis: ~12 ms a lookup, the 15 s budget gone after 6 offers);
    one store file's answer for (event, before) never changes, so the result is identical. research.publish clears it
    when it ends, so no process keeps it."""
    if not _EVENTS_ON[0]:
        return store._any_event(con, event_id, before)
    rows = _EVENTS.get((path, signature))
    if rows is None:
        if len(_EVENTS) >= 8:
            _EVENTS.clear()
        rows = _EVENTS[(path, signature)] = {}
    key = (event_id, before)
    event = rows.get(key, _MISS)
    if event is _MISS:
        if len(rows) >= 50_000:
            rows.clear()
        event = rows[key] = _seek_event(con, rows, event_id, before)
    return event


# fm-zero-1 (exp-proj-1121): FotMob lists accurate_crosses / dribbles_succeeded only when non-zero (verified on the
# stored FotMob raw match files: 1,251 player-matches with minutes, crosses present 539 / dribbles 573 times, never with
# a 0; tackles present 1,251 times; the audit_1121 cache: 89,931 player-games, 0 explicit zeros for either field), and
# a PrizePicks line on such a player settles at 0. History used to treat the omitted field as a MISSING game, so the
# L5/L10/L20 and the projection sat on the non-zero games only (audit_1121: dribbles Over letters 46.9% hit vs 67.5%
# printed). With the flag on, a FotMob 'minutes' game (0 < minutes <= 90, the parser's rule) without the stat row is a
# 0 game - the same rule expansion_stats already uses for the FotMob component parts. Rollback: SOCCER_FM_ZERO_FILL=0.
# unpark-3-1220: LIVE - the sports service sets SOCCER_FM_ZERO_FILL=1 at start-up unless Render sets it (sports/flags.py
# SOCCER_LIVE_1220; the code default below stays off so tests and replays opt in). Settlement follows it (fm_zero_settle_on).
FM_ZERO_STATS = frozenset({'crosses', 'attempted_dribbles'})


def fm_zero_fill_on():
    return os.environ.get('SOCCER_FM_ZERO_FILL', '0') == '1'


def fm_zero_settle_on():
    """audit_1128 expsettle: settlement (expansion_forecasts.settle) may read an omitted FotMob crosses / dribbles field as a
    0, independently of the history fill above (which moves projections and stays behind SOCCER_FM_ZERO_FILL).
    DEFAULT OFF (SOCCER_FM_ZERO_SETTLE=1 enables; unset / anything else = the origin/main rule, which is fm_zero_fill_on()).
    Platform-rule check 2026-11-28: no published PrizePicks / Underdog rule settles a stat FotMob omits at 0, and this
    path does not check starter status (a FotMob minutes row is all it reads) - by the owner rules a missing stat is not
    automatically zero. Settlement only - no projection, chance, side, letter or stake reads it. When enabled, the new 0
    reviews DO feed expansion_settle.record bands and therefore soccer Auto-build ranked_chance (slip ranking moves)."""
    return fm_zero_fill_on() or os.environ.get('SOCCER_FM_ZERO_SETTLE', '0') == '1'


def zero_fill(games, minutes, limit=20):
    """games (newest first, one stat) plus a 0 game for every FotMob minutes game without that stat - pure."""
    have = {g['event_id'] for g in games}
    extra = [{'event_id': m['event_id'], 'date': m['date'], 'value': 0.0, 'source': 'fotmob',
              'known_at': m['known_at'], 'zero_filled': True}
             for m in minutes if m.get('source') == 'fotmob' and m['event_id'] not in have
             and isinstance(m.get('value'), (int, float)) and 0 < m['value'] <= 90]
    if not extra:
        return games
    return sorted(games + extra, key=lambda r: parse_utc(r['date']), reverse=True)[:limit]


def history_games(path, signature, player, stat, scope, before, limit=20):
    """_history, with FotMob-omitted zeros filled in for FM_ZERO_STATS when SOCCER_FM_ZERO_FILL=1."""
    deep = () if limit == 20 else (limit,)            # the default call keeps its exact lru_cache key
    games = _history(path, signature, player, stat, scope, before, *deep)
    if stat in FM_ZERO_STATS and scope == 'regulation' and fm_zero_fill_on():
        games = zero_fill(games, _history(path, signature, player, 'minutes', scope, before, *deep), limit)
    return games


@lru_cache(maxsize=64)
def _history(path, signature, player, stat, scope, before, limit=20):
    con, owned = _history_reader(path, signature)
    try:
        # Bound the read by this player's stat, never all forecasts / all sports.
        batch = _PLAYER_ROWS.get((path, signature, player, before)) if _EVENTS_ON[0] else None
        rows = (batch.get(stat, ()) if batch is not None else
                store._latest_rows(con, 'stat', 'player_id=? AND stat=?', [player, stat], before, 2000))
        return _games_from_rows(con, path, signature, rows, scope, before, limit)
    finally:
        if owned:
            con.close()


def _games_from_rows(con, path, signature, rows, scope, before, limit=20):
    """Reduce the latest exact stat revisions, regardless of archive read order."""
    by_event = {}
    for row in rows:
        obs = store._rec(row)
        if obs.scope != scope:
            continue
        event = _event(con, path, signature, obs.event_id, before)
        if event and event.start_utc and parse_utc(event.start_utc) < parse_utc(before):
            by_event.setdefault(obs.event_id, []).append((obs, event))
    result = []
    for observations in by_event.values():
        # Multiple providers reporting one game are one observation. A
        # disagreement (including participation) must not inflate L5/L10/L20.
        if not all(o.final and o.participation == 'played' and o.value is not None
                   for o, _ in observations) or len({o.value for o, _ in observations}) != 1:
            continue
        obs, event = sorted(observations, key=lambda item: item[0].source)[0]
        result.append({'event_id': obs.event_id, 'date': event.start_utc, 'value': obs.value,
                       'source': obs.source,
                       'known_at': max((o.known_at for o, _ in observations), key=parse_utc)})
    return sorted(result, key=lambda r:parse_utc(r['date']), reverse=True)[:limit]


def history(req):
    status, data = boards.board(req)
    if status != 200:
        return status, data
    offer = next((r for r in data['offers'] if r['offer_id'] == req.query.get('offer_id')
                  and r['platform'] == req.query.get('platform')), None)
    if offer is None:
        return 404, {'error': 'offer_unavailable'}
    directory = boards.root(offer['sport'])
    path = directory / 'current-matches.json'
    matches = []
    try:
        info = path.stat()
        if info.st_size <= 3_000_000:
            matches = _matches(str(path), info.st_mtime_ns, info.st_size)
    except (OSError, ValueError):
        pass
    identity = resolve(offer, matches)
    # Soccer feed's Full is a book scope, not permission to substitute a
    # regulation box score until that platform's house rule is registered.
    response = {'offer_revision': offer['revision'], 'identity': identity, 'games': [],
                'scope': offer['scope'], 'stat': offer['stat'], 'line': offer['line'],
                'projection': None, 'grade': None}
    if not identity:
        return 200, {**response, 'state':'identity_pending', 'message':'This player and event are not yet linked to a verified result source.'}
    scope = 'regulation' if offer['sport'] == 'soccer' and offer['scope'] == 'full_game' else offer['scope']
    path = isolated_database(directory.parent, identity['competition'])
    from .expansion_compact import bound_service_cache
    bound_service_cache(directory.parent)          # sg-stability: archived result files get their own small cache share
    before = min(now_utc(), offer['start'])
    # Minute boundary limits cached keys; data is still restricted to information
    # known by this boundary. Newly saved facts become visible next minute.
    before = parse_utc(before).replace(second=0, microsecond=0).isoformat().replace('+00:00','Z')
    try:
        games = history_games(str(path), _file_signature(path), identity['player_id'], offer['stat'], scope, before)
    except (OSError, ValueError, sqlite3.Error):
        return 503, {'error':'history_temporarily_unavailable'}
    response.update(games=games, scope=scope, state='ready' if games else 'no_exact_stat',
                    message='Historical results at this line; not a predicted chance. Regulation time only.' if scope=='regulation'
                    else 'Historical results at this line; not a predicted chance.')
    response['windows'] = {f'l{n}': {'games':len(games[:n]), 'over':sum(g['value']>offer['line'] for g in games[:n]),
                                   'under':sum(g['value']<offer['line'] for g in games[:n]),
                                   'push':sum(g['value']==offer['line'] for g in games[:n])} for n in (5,10,20)}
    return 200, response


def install_sigterm():
    """A deploy's SIGTERM (the scheduler forwards it with a grace) stops new requests; the run checkpoints its catalog
    and cursor and exits. Without it Python died at once and lost the run's in-memory marks."""
    import signal

    def handler(signum, frame):
        _STOP['requested'] = True
    try:
        signal.signal(signal.SIGTERM, handler)
    except (ValueError, OSError, AttributeError):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sport', choices=boards.SPORTS)
    args = parser.parse_args()
    if not boards.enabled(args.sport):
        raise SystemExit('sport disabled')
    from .expansion_compact import bound_cache
    bound_cache()
    install_sigterm()
    result = collect(args.sport)
    print(json.dumps(result))
    # Failure = nothing stored while something went wrong (outage / persisted hold / every write failed / store
    # full). A run that stored results is a success; its per-source errors stay in the output and history-state.json.
    if not result['records'] and (result['errors'] or result['storage'] == 'full'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()

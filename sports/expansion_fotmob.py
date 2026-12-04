"""fm-pages-1204: FotMob documents read from its public pages (R7, 2026-12-04).

FotMob's JSON API (https://www.fotmob.com/api/data/matches | teams | matchDetails) now answers HTTP 401 with an empty
body to any unsigned request - checked 2026-12-04 from the ops machine with the collector's own headers and with browser
headers alike: every soccer history pass logged 7 bare 'HttpError's (fotmob 1 request 0 ok, squads 6 requests 0 ok).
The API now needs a client-signed request header; this module does NOT reproduce that signature. It reads the same
documents from the public, server-rendered pages instead (FotMob scraping is owner-cleared): each page embeds the
document in its Next.js data script, in the API's own shape (verified 2026-12-04 on live pages):

  match   /match/<id>               pageProps = the matchDetails body (general, header, content.playerStats);
                                     parse_detail reads it unchanged (Tottenham v Fulham 5795544: 313 stat rows)
  team    /teams/<id>/squad         pageProps.fallback['team-<id>'] = the teams body (details, squad.squad[members]
                                     with id, name, shirtNumber, dateOfBirth)
  league  /leagues/<id>/fixtures    pageProps.fixtures.allMatches = the season's fixtures, rows shaped like the old
                                     date listing's (id, home/away {id, name}, status.utcTime/finished) - one page per
                                     competition replaces the per-date listing (the API's only by-date view)

Only the slice the callers read is kept (a page is ~1.2 MB of HTML); anything missing or not matching the requested id
raises ValueError (a failed read: never cached, never a partial document). `get` is the caller's capped GET; the page is
fetched as text through `get(url, params, page=extract)` (expansion_collect / expansion_history), so the job's request
cap, deadline and shared Retry-After holds apply exactly as to the API requests it replaces.
"""
import json
import re

from . import net

BASE = 'https://www.fotmob.com'
PAGE_MAX_BYTES = 6_000_000           # the largest page seen is ~1.2 MB (a league's season of fixtures)


class Shape(ValueError):
    """A page document that is missing / not the one asked for; `code` becomes net.PageError.reason."""
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


_DATA = re.compile(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def page_props(html):
    """The page's Next.js pageProps (dict). ValueError when absent / malformed."""
    m = _DATA.search(html or '')
    if not m:
        raise Shape('no-data', 'fotmob page without data')
    props = ((json.loads(m.group(1)) or {}).get('props') or {}).get('pageProps')
    if not isinstance(props, dict):
        raise Shape('no-data', 'fotmob page without data')
    return props


def _int_id(value):
    s = str(value if value is not None else '')
    return int(s) if s.isdigit() else value


def _side(side):
    # league pages give team ids as strings ("8586"); the API listing (and TEAM_ALIASES, keyed by int) used ints
    side = dict(side or {})
    if 'id' in side:
        side['id'] = _int_id(side['id'])
    return side


def extract_match(html, match_id):
    """-> {'general', 'header', 'content': {'playerStats'}} of match `match_id` (the matchDetails shape)."""
    props = page_props(html)
    general = props.get('general') or {}
    if str(general.get('matchId')) != str(match_id):
        raise Shape('id-mismatch', 'fotmob match page identity mismatch')
    return {'general': general, 'header': props.get('header') or {},
            'content': {'playerStats': (props.get('content') or {}).get('playerStats') or {}}}


def extract_team(html, team_id):
    """-> {'details', 'squad'} of team `team_id` (the teams shape squad_member reads)."""
    doc = (page_props(html).get('fallback') or {}).get(f'team-{team_id}')
    if not isinstance(doc, dict) or str((doc.get('details') or {}).get('id')) != str(team_id):
        raise Shape('id-mismatch', 'fotmob team page identity mismatch')
    return {'details': doc.get('details') or {}, 'squad': doc.get('squad') or {}}


def extract_league(html, league_id):
    """-> {'leagues': [{'primaryId': league_id, 'matches': [...]}]} (the old date listing's shape, one league, the whole
    season the page shows)."""
    props = page_props(html)
    if str((props.get('details') or {}).get('id')) != str(league_id):
        raise Shape('id-mismatch', 'fotmob league page identity mismatch')
    rows = (props.get('fixtures') or {}).get('allMatches')
    if not isinstance(rows, list):
        raise Shape('no-fixtures', 'fotmob league page without fixtures')
    matches = [{'id': r.get('id'), 'home': _side(r.get('home')), 'away': _side(r.get('away')),
                'status': r.get('status') or {}} for r in rows if isinstance(r, dict)]
    return {'leagues': [{'primaryId': int(league_id), 'matches': matches}]}


def _read(get, url, extract):
    """get(url, page=...) where a page that answered but cannot be read raises net.PageError(url, reason) - so the ops
    record names the page class and why (a changed layout / a 200 challenge page shows as 'PageError:no-data:...'),
    not a bare 'ValueError'. Still a ValueError: every caller's existing handling (never cached) is unchanged."""
    def parse(html):
        try:
            return extract(html)
        except net.PageError:
            raise
        except Shape as e:
            raise net.PageError(url, e.code) from e
        except json.JSONDecodeError as e:
            raise net.PageError(url, 'bad-json') from e
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise net.PageError(url, 'shape') from e
    return get(url, {}, page=parse)


def match_details(get, match_id):
    return _read(get, f'{BASE}/match/{match_id}', lambda html: extract_match(html, match_id))


def team(get, team_id):
    return _read(get, f'{BASE}/teams/{team_id}/squad', lambda html: extract_team(html, team_id))


def league(get, league_id):
    return _read(get, f'{BASE}/leagues/{league_id}/fixtures', lambda html: extract_league(html, league_id))


def first_fixture_day(listing):
    """'YYYY-MM-DD' of the earliest fixture a league page lists (the start of the season it covers), else None."""
    days = [str((r.get('status') or {}).get('utcTime') or '')[:10]
            for lg in (listing or {}).get('leagues') or [] for r in lg.get('matches') or []]
    days = [d for d in days if len(d) == 10]
    return min(days) if days else None


def league_id(competition):
    """FotMob league id of an ESPN competition slug (expansion_soccer_detail.LEAGUES, one id per slug), else None."""
    from .expansion_soccer_detail import LEAGUES
    ids = [k for k, v in LEAGUES.items() if v == competition]
    return ids[0] if len(ids) == 1 else None

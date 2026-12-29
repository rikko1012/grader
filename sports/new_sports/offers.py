"""Exact new-sport platform identity and market contracts, with shared wager rules."""
import hashlib
import json
import os
import re
from datetime import datetime,timezone
from .. import markets,pp_wager
from . import college_fixture
from .history import number
from offer_contracts import pp_final, cfb_pairs

PP_LEAGUES={'mlb':2,'nhl':8,'wnba':3,'cbb':20,'cfb':15,'valorant':159,'cod':145}
PP_MARKETS={
 'wnba':dict(markets.PP['basketball']), 'cbb':dict(markets.PP['basketball']),
 'cfb':{**markets.PP['football'],'Rush TDs':'rush_td','Rec TDs':'rec_td','Longest Rush':'longest_rush',
        'Longest Reception':'longest_reception','Longest Completion':'longest_completion',
        'FG Made':'field_goals','PAT Made':'extra_points','Kicking Points':'kicking_points'},
 'nhl':{'Time On Ice':'minutes','Faceoffs Won':'faceoffs_won','Goals':'goals','Assists':'assists','Points':'points','Shots On Goal':'shots_on_goal',
        'Blocked Shots':'blocked_shots','Saves':'saves','Goalie Saves':'saves','Hits':'hits','Plus/Minus':'plus_minus',
        'Power Play Points':'power_play_points','Skater Fantasy Score':'pp_skater_fantasy','Goals Allowed':'goals_allowed'},
 'mlb':{'Hits':'hits','Total Bases':'total_bases','Home Runs':'home_runs','Runs':'runs','RBIs':'rbi',
        'Hits+Runs+RBIs':'hits_runs_rbi','Stolen Bases':'stolen_bases','Pitcher Strikeouts':'pitcher_strikeouts',
        'Pitching Outs':'pitcher_outs','Earned Runs Allowed':'earned_runs','Hits Allowed':'hits_allowed','Walks Allowed':'walks_allowed'},
 'valorant':{'Kills':'kills','Assists':'assists','Deaths':'deaths','Headshots':'headshots'},
 'cod':{'Kills':'kills','Assists':'assists','Deaths':'deaths','Damage':'damage'},
}
for (_sport, _stat), _label in pp_final.TITLES.items():
    PP_MARKETS[_sport][_label] = _stat

# Comparison prices only. Never add these to PP_MARKETS (standard inventory).
_CBB_DOUBLES = {"Double-Double": ("155", "double_double"), "Triple-Double": ("156", "triple_double")}
CBB_PRICE_ONLY = frozenset(stat for _, stat in _CBB_DOUBLES.values())


def cbb_double_prices_on():
    return os.getenv("SPORTS_CBB_PP_DOUBLES_1229", "1") == "1"


def _cbb_double(prop, inc):
    """Bind the actual over-only quote to one PP player and both native game teams."""
    try:
        a, rel = prop["attributes"], prop["relationships"]
        label = a["stat_type"]
        sid, stat = _CBB_DOUBLES[label]
        refs = {k: rel[k]["data"] for k in ("new_player", "game", "league", "projection_type", "duration", "stat_type")}
        pid, gid = (str(refs[k]["id"]) for k in ("new_player", "game"))
        person, fixture = inc["new_player", pid], inc["game", gid]
        player, game = person["attributes"], fixture["attributes"]
        event, meta = a["game_id"], game["metadata"]
        if not (prop["type"] == "projection" and all(re.fullmatch(r"[1-9][0-9]{0,19}", n)
                                                    for n in (str(prop["id"]), pid, gid))
                and all(v["type"] == k for k, v in refs.items())
                and all(str(refs[k]["id"]) == key for k, key in (
                    ("league", "20"), ("projection_type", "2"), ("duration", "11"), ("stat_type", sid)))
                and person["relationships"]["league"]["data"] == refs["league"]
                and inc["league", "20"]["attributes"]["name"] == player["league"] == meta["league_name"] == "CBB"
                and inc["projection_type", "2"]["attributes"]["name"] == a["projection_type"] == "Single Stat"
                and a["league_ppid"] == "NCAAMB" and a["event_type"] == "team"
                and a["stat_display_name"] == label and a["odds_type"] in pp_wager.ONE_SIDED
                and a["allowed_wager_types"] == "over" and a["line_score"] == 0.5
                and a["is_live"] is a["in_game"] is a["is_promo"] is False and not a.get("discount")
                and a.get("end_time") is None and game.get("end_time") is None
                and game["is_live"] is False and game["status"] == meta["status"] == "scheduled"
                and utc(a["start_time"]) == utc(game["start_time"])
                and re.fullmatch(r"NCAAMB_game_[A-Za-z0-9_-]{1,100}", event) and meta["game_id"] == event
                and a["group_key"] == f"{pid}-{sid}-{event}-11-false"
                and player["combo"] is False and pp_final.role_ok(pp_final.HOOPS, player["position"])
                and re.fullmatch(r"NCAAMB_player_[A-Za-z0-9_-]{1,100}", player["ppid"])
                and player["display_name"] == player["name"] and not re.search(r"[+/&]", player["name"])):
            return
        # Compare provider IDs and abbreviations, never fuzzy school names.
        tags = [meta["game_info"]["teams"][side]["abbreviation"] for side in ("away", "home")]
        links = [college_fixture._team_link(fixture, side + "_team_data") for side in ("away", "home")]
        teams = [inc[k]["attributes"] for k in links]
        own = tags.index(player["team"])
        if (tags[0] != tags[1] and tags[1-own] == a["description"]
                and college_fixture._team_link(person, "team_data") == links[own]
                and teams[own]["name"] == player["team_name"]
                and teams[0]["ppid"] != teams[1]["ppid"]
                and all(t["abbreviation"] == tag and re.fullmatch(r"NCAAMB_team_[A-Za-z0-9_-]{1,100}", t["ppid"])
                        for tag, t in zip(tags, teams))):
            return stat
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return


def utc(value):
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return d.astimezone(timezone.utc).isoformat() if d.tzinfo else None
    except ValueError:return None


def nhl_goalies_on():
    return os.getenv("SPORTS_NHL_GOALIES_1229", "1") == "1"


def _goalie_allowed(prop, inc, conflicts):
    """NHL full-game Goals Allowed. Separate from goalie fantasy and the period league."""
    try:
        a, rel = prop["attributes"], prop["relationships"]
        ids = {k: str(rel[k]["data"]["id"]) for k in
               ("new_player", "game", "stat_type", "duration", "league", "projection_type")}
        if any((k, v) in conflicts or rel[k]["data"]["type"] != k for k, v in ids.items()):
            return False
        player = inc["new_player", ids["new_player"]]
        p = player["attributes"]
        game = inc["game", ids["game"]]["attributes"]
        meta = game["metadata"]
        pair = [meta["game_info"]["teams"][k]["abbreviation"] for k in ("away", "home")]
        return (prop["type"] == "projection" and ids["league"] == "8" and ids["stat_type"] == "59"
                and ids["duration"] == "11" and ids["projection_type"] == "2"
                and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (str(prop["id"]), ids["new_player"], ids["game"]))
                and inc["projection_type", "2"]["attributes"]["name"] == a["projection_type"] == "Single Stat"
                and inc["league", "8"]["attributes"]["name"] == p["league"] == meta["league_name"] == a["league_ppid"] == "NHL"
                and player["relationships"]["league"]["data"] == rel["league"]["data"]
                and p["position"] == "G" and p["combo"] is False and p["name"] and p["name"] == p["display_name"]
                and re.fullmatch(r"NHL_player_[A-Za-z0-9_-]{1,100}", p["ppid"])
                and a["stat_type"] == a["stat_display_name"] == "Goals Allowed"
                and (a["odds_type"], a["allowed_wager_types"]) in (("standard", "under_or_over"), ("goblin", "over"))
                and utc(a["start_time"]) is not None and utc(a["start_time"]) == utc(game["start_time"])
                and a["group_key"] == f"{ids['new_player']}-59-{a['game_id']}-11-false"
                and a["event_type"] == "team" and re.fullmatch(r"NHL_game_[A-Za-z0-9_-]{1,100}", a["game_id"])
                and a["game_id"] == meta["game_id"] and game["status"] == meta["status"] in ("created", "scheduled")
                and all(pair) and len(set(pair)) == 2 and set(pair) == {p["team"], a["description"]}
                and a["is_live"] is a["in_game"] is a["is_promo"] is game["is_live"] is False
                and not a.get("discount") and a.get("end_time") is game.get("end_time") is None)
    except (KeyError, TypeError, AttributeError, ValueError):
        return False


def period(sport,label,duration):
    """Never use all-series results to score a Maps 1–2 or Map 1 line."""
    if sport not in ('valorant','cod'):
        if sport == "nhl" and label == "Goals Allowed" and duration == "Full" and not nhl_goalies_on():
            return None, "full_game"
        return (PP_MARKETS[sport].get(label),'full_game') if duration=='Full' else (None,None)
    if sport=="cod" and (label,duration) in (("MAP 3 K/D","MAP 3"),("Series K/D","Full")):
        return "kd_ratio","map3" if duration=="MAP 3" else "series"
    # Source variants must state scope; generic full-series kills are not Maps 1–2.
    match=re.fullmatch(r'(?:MAPS?|Maps?) (\d)(?:-(\d))? (Kills|Assists|Deaths|Damage|Headshots)',label)
    if match:
        if duration != label[:match.start(3)].strip():return None,None
        first,last=int(match[1]),int(match[2] or match[1])
        if first<1 or last<first or last>7:return None,None
        stat=PP_MARKETS[sport].get(match[3])
        return stat,(f'map{first}' if first==last else f'maps{first}_{last}')
    return None,None


def _pregame_link(sport, projection, game):
    """A created game needs exact, matching pregame evidence on both resources."""
    meta = game.get("metadata")
    if game.get("status") in ("scheduled", "pre-game"):
        if sport == "nhl" and isinstance(meta, dict) and meta.get("status") == "created":
            return False
        return not game.get("is_live")
    event = game.get("external_game_id")
    if sport == "nhl":
        if (not isinstance(event, str) or not re.fullmatch(r"NHL_game_[A-Za-z0-9_-]{1,100}", event)
                or projection.get("is_promo") is not False or projection.get("end_time") is not None
                or projection.get("projection_type") != "Single Stat" or projection.get("discount")):
            return False
        provider = "NHL"
    elif sport == "cfb":
        if not isinstance(event, str) or not event.startswith("NCAAFB_game_") or len(event) <= len("NCAAFB_game_"):
            return False
        provider = "NCAAFB"
    else:
        return False
    return (game.get("status") == "created"
            and game.get("is_live") is False and game.get("end_time") is None
            and isinstance(meta, dict) and meta.get("league_name") == sport.upper() and meta.get("status") == "created"
            and event == meta.get("game_id") == projection.get("game_id")
            and projection.get("league_ppid") == provider and projection.get("status") == "pre_game"
            and projection.get("is_live") is False and projection.get("in_game") is False
            and bool(utc(projection.get("start_time")))
            and utc(game.get("start_time")) == utc(projection.get("start_time")))


def _physical_terms(sport, prop, included, conflicts, start, *, required, duration="Full"):
    """Check typed source links before their names or lines can reach a card."""
    a, rel = prop['attributes'], prop['relationships']
    # Earlier basic feeds have just the literal full-game label. A supplied
    # relationship must always agree, including the individual game and time.
    if 'stat_type' not in rel:
        return not required
    try:
        links = {}
        for name in ('stat_type','duration','new_player','game','league'):
            ref = rel[name]['data']
            key = name, str(ref['id'])
            if ref.get('type') != name or not ref['id'] or key in conflicts:
                return False
            if name != 'league':
                links[name] = included[key]['attributes']
        game = links['game']
        if sport == "nhl" and game.get("status") == "created" and duration == "Full":
            # The 1P tab has its own typed proof in pp_period_prices.confirmed.
            kind = rel["projection_type"]["data"]
            single = ("projection_type", "2")
            player = links["new_player"]
            teams = game["metadata"]["game_info"]["teams"]
            home, away = (teams[side]["abbreviation"] for side in ("home", "away"))
            if not (prop.get("type") == "projection" and re.fullmatch(r"[1-9][0-9]{0,19}", str(prop.get("id")))
                    and (kind["type"], str(kind["id"])) == single and single not in conflicts
                    and included[single]["attributes"]["name"] == "Single Stat"
                    and str(rel["duration"]["data"]["id"]) == "11"
                    and str(rel["league"]["data"]["id"]) == str(player["league_id"]) == "8"
                    and included["league", "8"]["attributes"]["name"] == player["league"] == "NHL"
                    and a["event_type"] == "team" and player["combo"] is False
                    and isinstance(home, str) and isinstance(away, str) and home and away and home != away
                    and {home, away} == {player["team"], a["description"]}):
                return False
        return (links['stat_type']['name'] == a['stat_type'] and links['duration']['name'] == duration
                and _pregame_link(sport, a, game)
                and utc(game.get('start_time')) == start and a.get('game_id')
                and a['game_id'] == game.get('external_game_id'))
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False


def prizepicks(body,sport,observed_at,league=None,*,period_tab=False,half_labels=None):
    """league: the number the rows are listed under when PrizePicks moved this sport (pp_slate.moved); else the known one."""
    now=utc(observed_at);want=str(league or PP_LEAGUES.get(sport))
    if sport not in PP_LEAGUES or not now or not isinstance(body.get('data'),list):
        raise ValueError('invalid source index/sport/time')
    from .. import slate_envelope
    slate_envelope.check(body, len(body['data']))
    from . import pp_period_prices
    tab = pp_period_prices.TABS.get(sport)
    partial = bool(period_tab and tab and want == tab[0])
    if period_tab and not partial:
        raise ValueError("wrong period league")
    inc, conflicts = {}, set()
    for x in body.get('included',[]):
        key = x.get('type'), str(x.get('id'))
        if key in inc and inc[key] != x:
            conflicts.add(key)
        inc[key] = x
    unique = college_fixture.unique_resources(sport, body.get("included", []))
    rows=[];extras=[];duos=[];comparisons=[];excluded={}
    from .source_counts import Capture
    audit=Capture()
    def skip(why):
        excluded[why]=excluded.get(why,0)+1
        audit.reject(why)
    # ns-refusals-1212: each game's teams as the provider itself labels them (abbreviation -> market + nickname, e.g.
    # IND -> 'Indiana Hoosiers'), read from the players it lists in that same game. Exact provider labels, identity only;
    # an abbreviation with two different labels in one game names nobody.
    labels={}
    for p in body['data']:
        r=((p.get('relationships') or {}).get('new_player') or {}).get('data') or {}
        g=((p.get('relationships') or {}).get('game') or {}).get('data') or {}
        pl=(inc.get((r.get('type'),str(r.get('id')))) or {}).get('attributes') or {}
        if g.get('id') and pl.get('team') and pl.get('market') and pl.get('team_name') and not pl.get('combo'):
            labels.setdefault((str(g['id']),pl['team']),set()).add(f"{pl['market']} {pl['team_name']}".strip())
    for p in body['data']:
        a=p.get('attributes') or {};rel=p.get('relationships') or {}
        def ref(k):return (rel.get(k) or {}).get('data') or {}
        def item(k):
            r=ref(k);return (inc.get((r.get('type'),str(r.get('id')))) or {}).get('attributes') or {}
        player=item('new_player');game=item('game');duration=item('duration').get('name')
        if str(ref('league').get('id'))!=want or str(player.get('league_id'))!=want:
            audit.observe(None,None,a.get('stat_type'),duration,identity=(p.get('id'),a.get('line_score')))
            skip('league_mismatch');continue
        if partial:
            verified = pp_period_prices.confirmed(sport,p,inc,conflicts) if pp_period_prices.enabled() else None
            if not verified:
                audit.observe(None,None,a.get('stat_type'),duration,identity=(p.get('id'),a.get('line_score')))
                skip('unverified_period_price');continue
            scope, period_opp = verified
            stat = PP_MARKETS[sport].get(a.get('stat_type'))
        else:
            stat,scope=period(sport,a.get('stat_type',''),duration)
        comparison = sport == "cbb" and a.get("stat_type") in _CBB_DOUBLES
        if comparison:
            stat = _cbb_double(p, inc) if duration == "Full" and cbb_double_prices_on() else None
        combo=(sport=='cod' and player.get('combo') is True and a.get('stat_type')=='MAPS 1-2 Kills (Combo)'
               and duration=='MAPS 1-2' and len(str(player.get('display_name') or player.get('name') or '').split(' + '))==2)
        if combo:stat,scope='combo_kills','maps1_2'
        duo=(sport=="cfb" and player.get("combo") is True and duration=="Full"
             and a.get("stat_type") in cfb_pairs.BY_LABEL)
        if duo:stat,scope=cfb_pairs.BY_LABEL[a["stat_type"]],"full_game"
        audit.observe(stat,scope,a.get('stat_type'),duration,identity=(p.get('id'),a.get('line_score')))
        if not stat:skip('unsupported_market_period');continue
        if sport == "nhl" and stat == "goals_allowed" and (partial or not _goalie_allowed(p, inc, conflicts)):
            skip('unverified_goalie');continue
        if stat in pp_final.ALL and not pp_final.role_ok(stat, player.get('position')):
            skip('unverified_position');continue
        if (sport=='nhl' and stat in ('pp_skater_fantasy','power_play_points')
                and player.get('position') not in ('F','D')):
            skip('unverified_skater');continue
        start=utc(a.get('start_time') or game.get('start_time'));line=number(a.get('line_score'))
        if not start or start<=now or line is None:skip('invalid_or_started');continue
        if sport not in ('valorant','cod') and not _physical_terms(
                sport,p,inc,conflicts,start,duration=tab[3] if partial else "Full",
                required=partial or duo or comparison or stat in pp_final.ALL or stat in ('pp_skater_fantasy','power_play_points')
                or (sport=='nhl' and game.get('status')=='created')):
            skip('conflicting_market_link');continue
        if a.get('status')!='pre_game' or a.get('is_live') or a.get('in_game') or a.get('is_promo') or a.get('flash_sale_line_score') is not None or (player.get('combo') and not (combo or duo)):
            skip('not_standard_pregame');continue
        variant=a.get('odds_type')
        if variant!='standard':
            skip('alternate_line')
            if variant not in pp_wager.ONE_SIDED or combo or duo:continue
        sides=pp_wager.sides(a.get('allowed_wager_types'),variant)
        if not sides:
            if variant=='standard':skip('unknown_offered_sides')
            continue
        if not p.get('id') or not ref('game').get('id') or not ref('new_player').get('id'):
            if variant=='standard':skip('missing_identity')
            continue
        teams=((game.get('metadata') or {}).get('game_info') or {}).get('teams') or {}
        pair=[(teams.get(k) or {}).get('abbreviation') for k in ('away','home')]
        opponent=period_opp if partial else a.get('description')
        # Esports descriptions append the explicit market duration, e.g.
        # "TOR MAPS 1-2". Remove only the exact verified duration suffix;
        # never strip arbitrary trailing words from a team's identity.
        if sport in ('cod','valorant') and isinstance(opponent,str) and duration:
            suffix=' '+duration
            if opponent.endswith(suffix):opponent=opponent[:-len(suffix)].strip()
        row={'sport':sport,'platform':'prizepicks','offer_id':str(p['id']),
             'event_id':f'{sport}:prizepicks:{ref("game")["id"]}',
             'player_id':f'{sport}:prizepicks:{ref("new_player")["id"]}',
             'player':player.get('display_name') or player.get('name'),'role':player.get('position'),
             'team':player.get('team'),'team_name':player.get('team_name'),'teams':[x for x in pair if x],
             'opponent':opponent,'source_description':a.get('description'),
             'match':' @ '.join(x for x in pair if x) or a.get('description'),
             'stat':stat,'label':a['stat_type'],'scope':scope,'line':line,'variant':variant,'start':start,
             'sides':{s:{'multiplier':None} for s in sides},'observed_at':now,
             'source_updated_at':utc(a.get('updated_at')),'identity_status':'provider_only'}
        other=[x for x in pair if x and x!=player.get('team')]
        named=labels.get((str(ref('game')['id']),other[0])) if len(other)==1 and len(pair)==2 else None
        if named and len(named)==1:row['opponent_name']=next(iter(named))   # kept out of the revision (no quote re-queued)
        elif not named and unique:
            # A team can be on the schedule without a single listed player.
            # Preserve refusals when the player labels already conflict.
            label = college_fixture.opponent_label(row, ref("game"), ref("new_player"), inc, unique, utc)
            if not label and partial and sport == "cfb" and half_labels:
                label = half_labels.get((row["event_id"], row["player_id"], stat, start, row["team"], opponent))
            if label:
                row["opponent_name"] = label
        row['revision']=hashlib.sha256(json.dumps({k:v for k,v in row.items() if k not in ('observed_at','source_updated_at','opponent_name')},sort_keys=True).encode()).hexdigest()
        if comparison:
            comparisons.append(row)
        else:
            (duos if duo else rows if variant=='standard' else extras).append(row)
    if duos:
        from .cfb_pairs import bind
        verified=bind(duos,rows+extras,body)
        rows.extend(verified)
        if len(duos)>len(verified):
            excluded["unverified_combo"]=len(duos)-len(verified)
            linked={id(o) for o in verified}
            for missed in duos:
                if id(missed) not in linked:
                    audit.reject("unverified_combo",missed)
    parsed={'offers':rows,'excluded':excluded,'received':len(body['data'])}
    if extras or comparisons:
        from . import price_options
        price_options.prizepicks(parsed,extras,body,sport,now,period=partial,comparisons=comparisons)
    parsed['market_audit']=audit.report(rows,len(body['data']))
    return parsed

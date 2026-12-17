"""Direct signal at a standard two-sided offer. Inputs at the original forecast only."""
import math

# Predeclared typical level and count scale, for conditioning only.
LEVELS = {
    "nba": {"points": (16, 4.0), "assists": (4, 1.25), "rebounds": (6, 1.5), "threes": (2, 1.0)},
    "nfl": {"rec": (4, 1.3), "rec_yds": (45, 18), "rush_yds": (50, 20),
            "pass_yds": (230, 45), "rush_att": (12, 3.25)},
}


def finite(v):
    return type(v) in (float, int) and math.isfinite(v)


def cap(x, b=3.5):
    return max(-b, min(b, x))


def features(sport, stat, platform, line, mult, native, chance, f):
    if (platform not in ("underdog", "prizepicks") or not finite(line) or line < 0
            or not finite(native) or not finite(chance) or not 0 <= chance <= 1):
        raise ValueError("invalid forecast")
    level, unit = LEVELS[sport][stat]
    scale = unit * math.sqrt(1 + max(0., line/level))
    a, b = mult
    balance = all(finite(v) and 0 < v <= 10 for v in (a,b))
    ratio = cap(5*math.log(b/a)) if balance else 0.
    x = [1., float(platform=="underdog"), float(line%1==0), cap(line/level-1),
         cap(math.log((line+1)/(level+1))), float(balance), ratio]
    price = tuple(x)
    gap = cap((native-line)/scale)
    z = cap(math.log(max(.0001, chance)/max(.0001, 1-chance)))
    x.extend((gap,z,abs(gap),abs(z),gap*ratio/3))
    anchor = tuple(x)
    def num(field, center, units):
        v=f.get(field)
        x.extend((cap((v-center)/units) if finite(v) else 0.,float(not finite(v))))
    num('home',.5,.5)
    num('prior_n',30,30)
    num('rest_days',2 if sport=='nba' else 7,2)
    if sport=='nba':
        for k,m,u in [('l5_min',24,10),('l10_min',24,10),('l5_fga_pm',.4,.14),
                      ('starter_lag',.5,.5),('starter_rate10',.5,.5),
                      ('absent_share',.1,.15),('pace_l10',99,4),('opp_pace_l10',99,4)]:
            num(k,m,u)
        x.extend((float(f.get('position')=='G'),float(f.get('position')=='C')))
        r=f.get("starter_rate10")
        if not finite(r): r=.5
        x.extend((gap*(r-.5),z*(r-.5)))
    else:
        for k,m,u in [('l3_snap',.55,.3),('l6_targets',4,4),('l6_carries',5,6),
                      ('l6_pass_att',15,15),('opp_plays_l6',62,8),('dome',.5,.5)]:
            num(k,m,u)
        for p in ('QB','RB','WR','TE'):
            x.extend((float(f.get('position')==p),gap*float(f.get('position')==p)))
        snap=f.get("l3_snap")
        if not finite(snap):snap=.5
        x.extend((gap*(snap-.5),z*(snap-.5)))
    return scale, {"terms":price, "native":anchor, "opportunity":tuple(x)}


def apply(v, coef, scale, line):
    if not all(len(coef[k])==len(v)for k in ("point","prob")) or not all(finite(x)for x in v):
        raise ValueError("model mismatch")
    mu = math.fsum(x*y for x,y in zip(v,coef["point"]))
    logit = math.fsum(x*y for x,y in zip(v,coef["prob"]))
    if not finite(mu) or not finite(logit):
        raise ValueError("non-finite signal")
    return {"point": round(max(0,line+scale*cap(mu,1.)),6),
            "over": round(1./(1.+math.exp(-cap(logit,8.))),8)}

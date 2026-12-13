"""Point-level tennis match candidate with explicit opponent and format inputs.

No default player rates, guessed surface, grades or staking. The caller must fit
matchup-specific service-point probabilities using verified pregame serve/return
counts. Research-only percentage fields from theScore are NOT suitable inputs.
Retirements require a separately validated participation model/platform rule;
these distributions are conditional on completing the match.
"""
from dataclasses import dataclass
import math
import numpy as np


@dataclass(frozen=True)
class Rules:
    best_of: int
    tiebreak_at: int
    tiebreak_to: int
    final_tiebreak_at: int
    final_tiebreak_to: int
    games_to_win: int = 6
    no_ad: bool = False

    @classmethod
    def next_gen(cls):
        # 2026 Next Gen ATP Finals regulations. Never infer this from tour,
        # sex, a completed result, or best_of == 5 alone.
        return cls(5, 3, 7, 3, 7, games_to_win=4, no_ad=True)

    def validate(self):
        if (type(self.no_ad) is not bool or
                any(type(v) is not int for v in (self.games_to_win, self.best_of, self.tiebreak_at,
                    self.tiebreak_to, self.final_tiebreak_at, self.final_tiebreak_to))):
            raise ValueError('explicit scoring rules required')
        if self.games_to_win != 6 or self.no_ad:
            if self != Rules.next_gen():
                raise ValueError('unverified short set or no-ad format')
            return
        if self.best_of not in (3,5):raise ValueError('verified singles best-of required')
        if any(isinstance(v,bool) or not isinstance(v,int) or v<6 for v in
               (self.tiebreak_at,self.final_tiebreak_at)):
            raise ValueError('explicit tiebreak game threshold required')
        if self.tiebreak_to not in (7,10) or self.final_tiebreak_to not in (7,10):
            raise ValueError('verified tiebreak point target required')


@dataclass(frozen=True)
class Rates:
    serve_point_win: float
    ace_per_service_point: float
    double_fault_per_service_point: float

    def validate(self):
        values=(self.serve_point_win,self.ace_per_service_point,self.double_fault_per_service_point)
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in values):
            raise ValueError('finite fitted rates required')
        p,a,d=values
        if not 0<p<1 or not 0<=a<=p or not 0<=d<=1-p:
            raise ValueError('ace/DF rates must be compatible with serve-point outcomes')


def simulate(a, b, rules, *, draws=10000, seed=7, first_server=None, max_points=4000, capture_sets=False):
    """Return correlated per-player outcomes, reproducible with a frozen seed.

    Every point determines service opportunities, aces, faults, breaks, games and
    sets together. Unknown initial server is a 50/50 mixture, not silently A.
    A computation limit fails the batch rather than publishing truncated matches.
    """
    a.validate();b.validate();rules.validate()
    if isinstance(draws,bool) or not isinstance(draws,int) or not 100<=draws<=100000:
        raise ValueError('draws must be 100..100000')
    if isinstance(first_server, bool) or first_server not in (None,0,1):raise ValueError('server must be A, B or unknown')
    if not isinstance(max_points,int) or not 1<=max_points<=10000:raise ValueError('invalid computation bound')
    rng=np.random.default_rng(seed);N=draws
    points=np.zeros((N,2),dtype=int);games=points.copy();sets=points.copy()
    stats={k:points.copy() for k in ('aces','double_faults','games_won','service_points','service_points_won',
                                    'return_points_won','breakpoints_won','breakpoint_chances','tiebreaks_won','service_games')}
    if type(capture_sets) is not bool:
        raise ValueError("capture_sets must be boolean")
    if capture_sets:
        # Sets 1 and 2 always take place in a completed match under the supported
        # formats. Additional sets have non-participation risk and are not priced.
        for num in (1, 2):
            stats[f"set{num}:games_played"] = points.copy()
            stats[f"set{num}:games_won"] = points.copy()
    server=rng.integers(0,2,N) if first_server is None else np.full(N,first_server,dtype=int)
    tb_first=server.copy();active=np.ones(N,dtype=bool);tb=np.zeros(N,dtype=bool)
    rates=np.array([[a.serve_point_win,a.ace_per_service_point,a.double_fault_per_service_point],
                    [b.serve_point_win,b.ace_per_service_point,b.double_fault_per_service_point]])
    for _ in range(max_points):
        ix=np.flatnonzero(active)
        if not len(ix):break
        final=sets.sum(axis=1)==rules.best_of-1
        tie_at=np.where(final,rules.final_tiebreak_at,rules.tiebreak_at)
        new_tb=active & ~tb & (games[:,0]==tie_at) & (games[:,1]==tie_at)
        tb[new_tb]=True;tb_first[new_tb]=server[new_tb]
        tie_points=points.sum(axis=1)
        tie_server=(tb_first + ((tie_points+1)//2)%2)%2
        s=np.where(tb[ix],tie_server[ix],server[ix]);recv=1-s
        # A receiving game point is a break-point opportunity; tiebreaks excluded.
        returner_leads = (points[ix,recv]>points[ix,s]) | rules.no_ad
        break_point=(~tb[ix]) & (points[ix,recv]>=3) & returner_leads
        draw=rng.random(len(ix));p=rates[s,0]
        won_serve=draw<p;winner=np.where(won_serve,s,recv)
        stats['service_points'][ix,s]+=1
        stats['service_points_won'][ix,s]+=won_serve
        stats['return_points_won'][ix,recv]+=~won_serve
        stats['breakpoint_chances'][ix,recv]+=break_point
        stats['aces'][ix,s]+=(draw<rates[s,1])
        stats['double_faults'][ix,s]+=(draw>=1-rates[s,2])
        points[ix,winner]+=1
        stats['breakpoints_won'][ix,recv]+=(break_point & ~won_serve)
        target=np.where(tb[ix],np.where(final[ix],rules.final_tiebreak_to,rules.tiebreak_to),4)
        # A no-ad deciding point can end a regular game 4-3, never a tiebreak.
        margin = (points[ix,winner]-points[ix,1-winner]>=2) | ((~tb[ix]) & rules.no_ad)
        game_done=(points[ix,winner]>=target) & margin
        gi=ix[game_done];gw=winner[game_done]
        if not len(gi):continue
        ended_tb=tb[gi].copy()
        games[gi,gw]+=1;stats['games_won'][gi,gw]+=1
        stats['tiebreaks_won'][gi,gw]+=ended_tb
        stats['service_games'][gi,server[gi]]+=~ended_tb
        server[gi]=np.where(ended_tb,1-tb_first[gi],1-server[gi])
        points[gi]=0;tb[gi]=False
        set_done=ended_tb | ((games[gi,gw]>=rules.games_to_win) & (games[gi,gw]-games[gi,1-gw]>=2))
        si=gi[set_done];sw=gw[set_done]
        if capture_sets and len(si):
            number = sets[si].sum(axis=1) + 1
            for num in (1, 2):
                ix_set = si[number == num]
                stats[f"set{num}:games_won"][ix_set] = games[ix_set]
                stats[f"set{num}:games_played"][ix_set] = games[ix_set].sum(axis=1)[:, None]
        sets[si,sw]+=1;games[si]=0
        active[si]=sets[si,sw]<(rules.best_of//2+1)
    if active.any():raise RuntimeError('simulation bound reached; no incomplete forecast published')
    stats['tiebreaks_played']=np.repeat(stats['tiebreaks_won'].sum(axis=1)[:,None],2,axis=1)
    stats['sets_won']=sets
    stats['games_played']=np.repeat(stats['games_won'].sum(axis=1)[:,None],2,axis=1)
    stats['sets_played']=np.repeat(sets.sum(axis=1)[:,None],2,axis=1)
    return stats


def summarize(samples, stat, line, *, player=0):
    if player not in (0,1) or stat not in samples:raise ValueError('unsupported exact player/stat')
    if isinstance(line,bool) or not isinstance(line,(int,float)) or not math.isfinite(line):raise ValueError('finite line required')
    values=samples[stat][:,player]
    if not len(values):raise ValueError('empty simulation')
    return {'projection':float(values.mean()),'p_over':float((values>line).mean()),
            'p_under':float((values<line).mean()),'p_push':float((values==line).mean()),
            'draws':len(values),'basis':'Monte Carlo conditional on match completion',
            'grade':None,'eligible':False,'release_allowed':False}

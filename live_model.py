"""Gridiron IQ: historical conditional game-state distribution (no paid feed required)."""
import base64
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path

VERSION = 'game-state-v1'
ANCHORS = (3590, 3300, 3000, 2700, 2400, 2100, 1830, 1770, 1500, 1200, 900, 600, 420, 300, 240, 180, 120, 60, 30, 10)
MODEL_FILE = Path(__file__).resolve().parent / 'model' / 'live_samples.b64'

def canonical(team):
    return {'OAK':'LV','SD':'LAC','STL':'LA','LAR':'LA','WSH':'WAS','JAX':'JAC','WSH':'WAS'}.get(team, team)

def _number(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None

def team_prior(rows, team, day):
    """Recency-weighted pregame points for and against, strictly previous dates."""
    team=canonical(team)
    matches=[]
    for r in rows:
        if r.get('gameday','')>=day or r.get('game_type') not in ('REG','WC','DIV','CON','SB'):
            continue
        h,a=canonical(r.get('home_team')),canonical(r.get('away_team'))
        if team not in (h,a): continue
        hp,ap=_number(r.get('home_score')),_number(r.get('away_score'))
        if hp is None or ap is None: continue
        matches.append((r['gameday'],hp if h==team else ap,ap if h==team else hp))
    return prior_from_matches(matches)

def prior_from_matches(matches):
    # Four league-average pseudo-games temper noisy early-season team estimates.
    points=allowed=4*22.2
    weight=4.
    for i,(_,p,a) in enumerate(sorted(matches,reverse=True)[:16]):
        w=2**(-i/8)
        points+=w*p;allowed+=w*a;weight+=w
    return points/weight,allowed/weight

def combine_priors(home, away, neutral=False):
    hp,ha=home;ap,aa=away
    h=(hp+aa)/2+(0 if neutral else .75)
    a=(ap+ha)/2-(0 if neutral else .75)
    return h-a,h+a

def pregame_prior(history, home, away, day, neutral=False):
    if not history: return None,None
    return combine_priors(team_prior(history,home,day),team_prior(history,away,day),neutral)

def anchor_index(seconds):
    # Half boundaries remain distinct: fourth-quarter clock is not overtime.
    allowed=[i for i,x in enumerate(ANCHORS) if (x>1800)==(seconds>1800)]
    return min(allowed,key=lambda i:abs(ANCHORS[i]-seconds))

def features(seconds, home_score, away_score, prior_margin=None, prior_total=None,
             possession=None, yardline=None, down=None, distance=None):
    return (seconds, home_score-away_score, home_score+away_score, prior_margin, prior_total,
            possession, yardline, down, distance)

def scales(seconds):
    f=math.sqrt(max(seconds,30)/3600)
    return (max(25, min(180,seconds*.13)), 3.5+5*f, 7+6*f, 6.0, 7.0, .9, 32., 1.7, 9.)

def cost(sample, state, scale, bandwidth):
    v=0.
    for x,y,s in zip(sample[:9],state,scale):
        if y is None or x is None: continue
        v+=((x-y)/s)**2
    return v/(2*bandwidth*bandwidth)

def weighted_outcomes(rows, state, bandwidth):
    if not rows: return []
    sc=scales(state[0])
    costs=[cost(row,state,sc,bandwidth) for row in rows]
    lowest=min(costs)
    # Retaining the distance-to-neighborhood check (not just relative weights)
    # prevents a confident prediction in an out-of-distribution game state.
    if lowest>8: return []
    weights=[math.exp(-(c-lowest)) for c in costs]
    total=sum(weights)
    outcomes=defaultdict(float)
    for row,w in zip(rows,weights):
        outcomes[(row[9],row[10])]+=w/total
    ess=total*total/sum(w*w for w in weights)
    return list((h,a,w) for (h,a),w in outcomes.items()),ess,lowest

def summarize(outcomes, home, away):
    if not outcomes:return None
    dist,ess,nearest=outcomes
    eh=sum((home+h)*w for h,a,w in dist)
    ea=sum((away+a)*w for h,a,w in dist)
    ph=sum(w for h,a,w in dist if home+h>away+a)
    pt=sum(w for h,a,w in dist if home+h==away+a)
    # Normalize to remove harmless floating point tails.
    pa=max(0,1-ph-pt)
    def q(values,p):
        acc=0
        for v,w in sorted(values):
            acc+=w
            if acc>=p:return v
        return max(v for v,w in values)
    totals=list((home+away+h+a,w) for h,a,w in dist)
    margins=list((home-away+h-a,w) for h,a,w in dist)
    return {'home_win':round(ph,4),'away_win':round(pa,4),'tie':round(pt,4),
            'projected_home':round(eh,1),'projected_away':round(ea,1),
            'projected_total':round(eh+ea,1),'projected_margin':round(eh-ea,1),
            'total_80':[q(totals,.1),q(totals,.9)],'margin_80':[q(margins,.1),q(margins,.9)],
            'effective_sample':round(ess,1),'nearest_distance':round(nearest,2),
            'quality':'adequate sample' if ess>=50 and nearest<=4 else 'limited comparable states'}

class LiveModel:
    def __init__(self, path=MODEL_FILE):
        raw=json.loads(gzip.decompress(base64.b64decode(Path(path).read_text())))
        if raw['version']!=VERSION:raise ValueError('Unsupported live model')
        self.meta=raw['meta'];self.samples=raw['samples'];self.bandwidth=raw['bandwidth']

    def distribution(self, state):
        if not 0<state[0]<=3600:return []
        return weighted_outcomes(self.samples[anchor_index(state[0])],state,self.bandwidth)

    def predict(self, state, home, away):
        out=self.distribution(state)
        if not out:return None,out
        s=summarize(out,home,away)
        s.update(version=VERSION,training_games=self.meta['training_games'],
                 holdout=self.meta['holdout'],validation=self.meta['validation'],
                 inputs={'seconds_remaining':state[0],'pregame_margin':state[3],'pregame_total':state[4],
                         'possession':state[5],'yardline_to_goal':state[6],'down':state[7],'distance':state[8]})
        return s,out

def market_probabilities(distribution, home, away, market, side, line=None):
    """Unconditional probability of win, loss and push; spread is selection's signed line."""
    if not distribution: return None
    win=push=0.
    for h,a,w in distribution[0]:
        h+=home;a+=away
        if market=='h2h':
            result=h-a if side=='home' else a-h
        elif market=='spreads' and line is not None:
            result=(h-a if side=='home' else a-h)+line
        elif market=='totals' and line is not None:
            result=h+a-line if side=='Over' else line-h-a
        else:return None
        if result>1e-8:win+=w
        elif abs(result)<=1e-8:push+=w
    return win,max(0.,1-win-push),push

def decimal_odds(american):
    p=_number(american)
    if p is None or abs(p)<100:return None
    return 1+p/100 if p>0 else 1+100/abs(p)

def quote_metrics(probs, price, opposite_price=None):
    """EV per unit is P(win)*profit - P(loss); pushes return stake."""
    d=decimal_odds(price)
    if not probs or d is None:return None
    win,loss,push=probs
    denom=win+loss
    no_vig=None
    d2=decimal_odds(opposite_price)
    if d2 is not None:no_vig=(1/d)/(1/d+1/d2)
    return {'win_probability':round(win,4),'push_probability':round(push,4),
            'break_even':round(1/d,4),'conditional_win':round(win/denom,4) if denom else None,
            'no_vig_probability':round(no_vig,4) if no_vig is not None else None,
            'expected_value':round(win*(d-1)-loss,4)}

def seconds_remaining(quarter,clock):
    try:
        q=int(quarter);m,s=map(int,clock.split(':'))
        if q not in (1,2,3,4) or not (0<=m<=15 and 0<=s<60) or (m==15 and s):return None
        sec=(4-q)*900+m*60+s
        return sec if sec>0 else None
    except (TypeError,ValueError,AttributeError):return None

"""Reproducible historical fitting and out-of-season evaluation.
Download nflverse play_by_play_YEAR.csv.gz and schedules games.csv into --data.
2018–23 fit; 2024 select kernel bandwidth; 2018–24 refit; 2025 untouched test.
The model is an empirical conditional distribution, not a guarantee of profit.
"""
import argparse,base64,csv,gzip,json,math
from collections import defaultdict
from pathlib import Path
import numpy as np
from live_model import ANCHORS, VERSION, anchor_index, canonical, combine_priors, prior_from_matches, scales

def number(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError):return None

def schedule_info(path):
    rows=list(csv.DictReader(path.open()))
    dated=defaultdict(list)
    for r in rows:
        if r['game_type'] not in ('REG','WC','DIV','CON','SB'):continue
        h,a=number(r['home_score']),number(r['away_score'])
        if h is not None and a is not None:dated[r['gameday']].append((r,int(h),int(a)))
    hist=defaultdict(list);out={}
    for day, games in sorted(dated.items()):
        for r,h,a in games:
            ht,at=canonical(r['home_team']),canonical(r['away_team'])
            prior=combine_priors(prior_from_matches(hist[ht]),prior_from_matches(hist[at]),r['location']!='Home')
            out[r['game_id']]=(h,a,*prior,number(r.get('spread_line')),number(r.get('total_line')))
        for r,h,a in games:
            hist[canonical(r['home_team'])].append((day,h,a))
            hist[canonical(r['away_team'])].append((day,a,h))
    return out

def snapshots(year,path,schedule):
    games={}
    with gzip.open(path,'rt',encoding='utf-8') as f:
        reader=csv.DictReader(f)
        for r in reader:
            gid=r['game_id']
            if gid not in schedule or r.get('season_type') not in ('REG','POST'):continue
            if r.get('play_type') not in ('run','pass','punt','field_goal','qb_kneel','qb_spike'):continue
            sec,h,a,yd,down,dist=map(number,[r['game_seconds_remaining'],r['total_home_score'],r['total_away_score'],r['yardline_100'],r['down'],r['ydstogo']])
            if None in (sec,h,a,yd,down,dist) or not 0<sec<=3600 or r.get('qtr') not in ('1','2','3','4') or r.get('posteam_type') not in ('home','away'):continue
            fh,fa,pm,pt,spread,total=schedule[gid]
            if h>fh or a>fa:continue
            idx=anchor_index(sec)
            # One state per historical game per time neighborhood; no duplicate game weight.
            delta=abs(ANCHORS[idx]-sec)
            slots=games.setdefault(gid,{})
            if idx not in slots or delta<slots[idx][0]:
                row=[int(sec),int(h-a),int(h+a),round(pm,1),round(pt,1),1 if r['posteam_type']=='home' else -1,int(yd),int(down),int(dist),int(fh-h),int(fa-a)]
                slots[idx]=(delta,row,h,a,spread,total)
    print(year,'games',len(games),'snapshots',sum(len(v) for v in games.values()),flush=True)
    return games

def pool(games):
    buckets=[[] for _ in ANCHORS]
    for g in games.values():
        for idx,item in g.items():buckets[idx].append(item[1])
    return [np.array(x,dtype=float) for x in buckets]

def evaluate(buckets,games,bandwidth,full=True):
    metrics=defaultdict(float);n=0;win_n=0;cover_n=0;total_n=0;skip=0
    for slots in games.values():
        for idx,(_,row,h,a,spread,total) in slots.items():
            arr=buckets[idx]
            state=np.asarray(row[:9],dtype=float)
            sc=np.asarray(scales(row[0]))
            c=np.sum(((arr[:,:9]-state)/sc)**2,axis=1)/(2*bandwidth**2)
            low=np.min(c)
            if low>8:skip+=1;continue
            w=np.exp(-(c-low));w/=w.sum()
            f_h=h+arr[:,9];f_a=a+arr[:,10]
            f_m=f_h-f_a;f_t=f_h+f_a
            truth_m=h-a+row[9]-row[10];truth_t=h+a+row[9]+row[10]
            pm=float(w@f_m);pt=float(w@f_t)
            n+=1;metrics['effective_sample']+=1/np.sum(w*w)
            remaining=row[0]/3600
            baseline_m=row[1]+row[3]*remaining
            baseline_t=row[2]+row[4]*remaining
            metrics['margin_mae']+=abs(pm-truth_m);metrics['baseline_margin_mae']+=abs(baseline_m-truth_m)
            metrics['total_mae']+=abs(pt-truth_t);metrics['baseline_total_mae']+=abs(baseline_t-truth_t)
            if truth_m:
                # Moneyline excludes ties; compare equal-information clock+prior normal baseline.
                p=float(w[f_m>0].sum()/max(1e-12,w[f_m!=0].sum()))
                baseline=.5*(1+math.erf(baseline_m/(math.sqrt(2)*13.8*math.sqrt(remaining+.015))))
                y=float(truth_m>0)
                metrics['win_brier']+=(p-y)**2;metrics['baseline_win_brier']+=(baseline-y)**2
                win_n+=1
            # These are historical pregame reference lines, NOT archived live quotes.
            if spread is not None and truth_m!=spread:
                p=float(w[f_m>spread].sum()/max(1e-12,w[f_m!=spread].sum()))
                metrics['spread_brier']+=(p-float(truth_m>spread))**2;cover_n+=1
            if total is not None and truth_t!=total:
                p=float(w[f_t>total].sum()/max(1e-12,w[f_t!=total].sum()))
                metrics['total_brier']+=(p-float(truth_t>total))**2;total_n+=1
            if full:
                order=np.argsort(f_t);v=f_t[order];cw=np.cumsum(w[order]);lo,hi=v[np.searchsorted(cw,[.1,.9])]
                metrics['total_80_coverage']+=int(lo<=truth_t<=hi)
                metrics['total_80_width']+=hi-lo
    result={k:round(v/(win_n if 'win_brier' in k else cover_n if k=='spread_brier' else total_n if k=='total_brier' else n),4) for k,v in metrics.items()}
    result.update(games=len(games),snapshots=n,skipped=skip,moneyline_states=win_n,spread_states=cover_n,total_states=total_n)
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--output',type=Path,default=Path('model/live_samples.b64'));args=p.parse_args()
    schedule=schedule_info(args.data/'games.csv')
    by_year={y:snapshots(y,args.data/f'{y}.csv.gz',schedule) for y in range(2018,2026)}
    assert all(len(g)>=250 for g in by_year.values()),'Incomplete season input'
    train={g:s for y in range(2018,2024) for g,s in by_year[y].items()}
    pools=pool(train)
    results={}
    for bw in (.65,.85,1.,1.2,1.4):
        v=evaluate(pools,by_year[2024],bw,False);results[bw]=v
        print('validation',bw,v,flush=True)
    # Select only on 2024, with joint market scoring, not 2025.
    best=min(results,key=lambda b:results[b]['win_brier']+results[b]['spread_brier']+results[b]['total_brier'])
    train.update(by_year[2024]);pools=pool(train)
    holdout=evaluate(pools,by_year[2025],best)
    print('HOLDOUT',best,holdout,flush=True)
    artifact={'version':VERSION,'bandwidth':best,'samples':[x.tolist() for x in pools],
              'meta':{'training_games':len(train),'training_seasons':'2018–2024','validation_season':2024,'holdout_season':2025,
                      'holdout':holdout,'validation':results[best],'source':'nflverse play-by-play and schedules'}}
    # Compact manually rounded numbers; gzip + base64 keeps repository text transport safe.
    for bucket in artifact['samples']:
        for row in bucket:
            for i,v in enumerate(row):
                if int(v)==v:row[i]=int(v)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(base64.b64encode(gzip.compress(json.dumps(artifact,separators=(',',':')).encode(),mtime=0)).decode()+'\n')
    print('artifact bytes',args.output.stat().st_size,flush=True)
    (args.output.parent/'live_metrics.json').write_text(json.dumps(artifact['meta'],indent=2)+'\n')

if __name__=='__main__':main()

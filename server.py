import csv, io, json, os, sqlite3, threading, time, math, urllib.request, urllib.parse, sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DB=Path(os.getenv('DB_PATH',str(ROOT/'gridiron.sqlite3')))
SOURCE='https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv'
LOCK=threading.Lock()
state={'games':[],'history':[],'odds':{},'weather':{},'health':{}}
KEY=os.getenv('ODDS_API_KEY','')
def fetch(url):
 with urllib.request.urlopen(url,timeout=25) as r:return r.read()
def stamp():return datetime.now(timezone.utc).isoformat()
def health(k,ok,msg):
 print(f'FEED {k}: {ok} {msg}',flush=True)
 with LOCK:state['health'][k]={'ok':ok,'message':msg,'checked':stamp()}
def num(x):
 try:
  v=float(x);return v if math.isfinite(v) else None
 except (ValueError,TypeError):return None
def roof(g):return {'dome':'Indoor','closed':'Indoor','open':'Outdoor','outdoors':'Outdoor'}.get(g.get('roof'))
def prime(g):
 try:return int(g['gametime'].split(':')[0])>=19
 except:return None
def canon(t):return {'OAK':'LV','SD':'LAC','STL':'LA','LAR':'LA','WSH':'WAS'}.get(t,t)
def refresh_history():
 try:
  rows=list(csv.DictReader(io.StringIO(fetch(SOURCE).decode('utf-8-sig'))));assert rows and 'game_id' in rows[0]
  today=datetime.now(ZoneInfo('America/New_York')).date().isoformat()
  ordered=sorted(rows,key=lambda g:(g.get('gameday',''),g.get('gametime','')))
  upcoming=next((g for g in ordered if g.get('gameday','')>=today),None)
  week=[g for g in ordered if upcoming and (g.get('season'),g.get('week'))==(upcoming.get('season'),upcoming.get('week'))]
  with LOCK:
   state['history']=[g for g in rows if num(g.get('home_score')) is not None and num(g.get('away_score')) is not None]
   state['games']=week
  health('historical schedules',True,f'{len(rows)} records')
 except Exception as e:health('historical schedules',False,type(e).__name__)
NAMES=dict(zip('ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAC KC LA LAC LV MIA MIN NE NO NYG NYJ PHI PIT SEA SF TB TEN WAS'.split(),'Arizona Cardinals|Atlanta Falcons|Baltimore Ravens|Buffalo Bills|Carolina Panthers|Chicago Bears|Cincinnati Bengals|Cleveland Browns|Dallas Cowboys|Denver Broncos|Detroit Lions|Green Bay Packers|Houston Texans|Indianapolis Colts|Jacksonville Jaguars|Kansas City Chiefs|Los Angeles Rams|Los Angeles Chargers|Las Vegas Raiders|Miami Dolphins|Minnesota Vikings|New England Patriots|New Orleans Saints|New York Giants|New York Jets|Philadelphia Eagles|Pittsburgh Steelers|Seattle Seahawks|San Francisco 49ers|Tampa Bay Buccaneers|Tennessee Titans|Washington Commanders'.split('|')))
def refresh_odds():
 if not KEY:health('sportsbook odds',False,'Set ODDS_API_KEY');return
 try:
  url='https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds/?'+urllib.parse.urlencode({'apiKey':KEY,'regions':'us','markets':'h2h,spreads,totals','oddsFormat':'american'})
  rows=json.loads(fetch(url));assert isinstance(rows,list)
  with LOCK:state['odds']={(r['away_team'],r['home_team'],r['commence_time'][:10]):r for r in rows}
  health('sportsbook odds',True,f'{len(rows)} matchups')
 except Exception as e:health('sportsbook odds',False,('HTTP '+str(e.code)) if hasattr(e,'code') else type(e).__name__)
COORD={'BUF':(42.77,-78.79),'GB':(44.50,-88.06),'CHI':(41.86,-87.62),'PIT':(40.45,-80.02),'BAL':(39.28,-76.62),'KC':(39.05,-94.48),'DEN':(39.74,-105.02),'NE':(42.09,-71.26),'NYJ':(40.81,-74.07),'NYG':(40.81,-74.07),'PHI':(39.90,-75.17),'CLE':(41.51,-81.70),'CIN':(39.10,-84.52),'SEA':(47.60,-122.33),'SF':(37.40,-121.97),'MIA':(25.96,-80.24),'TB':(27.98,-82.50),'CAR':(35.23,-80.85),'JAC':(30.32,-81.64),'TEN':(36.17,-86.77),'WAS':(38.91,-76.86)}
def refresh_weather():
 with LOCK:games=list(state['games'])
 out={};errors=0
 for g in games:
  if num(g.get('home_score')) is not None or roof(g)!='Outdoor' or canon(g['home_team']) not in COORD or g.get('location')!='Home':continue
  try:
   lat,lon=COORD[canon(g['home_team'])];dt=g['gameday']+'T'+g['gametime'];url='https://api.open-meteo.com/v1/forecast?'+urllib.parse.urlencode({'latitude':lat,'longitude':lon,'hourly':'temperature_2m,wind_speed_10m,precipitation_probability','temperature_unit':'fahrenheit','wind_speed_unit':'mph','timezone':'America/New_York','forecast_days':7});h=json.loads(fetch(url))['hourly'];idx=h['time'].index(dt[:13]+':00');out[g['game_id']]={k:h[k][idx] for k in ['temperature_2m','wind_speed_10m','precipitation_probability']}
  except Exception:errors+=1
 with LOCK:state['weather']=out
 health('weather',bool(out),f'{len(out)} forecasts; {errors} unavailable; informational only')
def splits(team,g,history,years=5):
 rows=[];cutoff=int(g['season'])-years
 for x in history:
  if x['gameday']>=g['gameday'] or int(x['season'])<cutoff or x.get('game_type')!='REG':continue
  h,a=canon(x['home_team']),canon(x['away_team']);t=canon(team)
  if t not in (h,a):continue
  p=float(x['home_score'] if t==h else x['away_score']);q=float(x['away_score'] if t==h else x['home_score']);rows.append((x,p,q))
 def summary(rs):
  n=len(rs);return {'n':n,'scored':round(sum(p for _,p,q in rs)/n,2) if n else None,'allowed':round(sum(q for _,p,q in rs)/n,2) if n else None,'win_pct':round(100*sum((p>q)+.5*(p==q) for _,p,q in rs)/n,1) if n else None}
 groups={'overall':summary(rows),'recent':summary(sorted(rows,key=lambda x:x[0]['gameday'],reverse=True)[:8])}
 for r in ['Indoor','Outdoor']:
  for p in [True,False]:groups[r+' '+('primetime' if p else 'non-primetime')]=summary([x for x in rows if roof(x[0])==r and prime(x[0])==p])
 return groups
def predict(g):
 with LOCK:hist=list(state['history']);weather=state['weather'].get(g['game_id']);odds=dict(state['odds']);status=dict(state['health'])
 a,h=splits(g['away_team'],g,hist),splits(g['home_team'],g,hist);key=roof(g)+' '+('primetime' if prime(g) else 'non-primetime') if roof(g) and prime(g) is not None else None
 def estimate(s,k):
  base=s['overall'][k];recent=s['recent'][k];situ=s.get(key,{});n=situ.get('n',0)
  if base is None:return None
  v=.7*base+.3*(recent if recent is not None else base);return (v*20+situ[k]*n)/(20+n) if n else v
 ap,ad,hp,hd=estimate(a,'scored'),estimate(a,'allowed'),estimate(h,'scored'),estimate(h,'allowed');projection=None if None in (ap,ad,hp,hd) else {'away':round((ap+hd)/2,1),'home':round((hp+ad)/2,1)}
 event=odds.get((NAMES.get(canon(g['away_team'])),NAMES.get(canon(g['home_team'])),g['gameday'])) or {};markets=[]
 for b in event.get('bookmakers',[]):
  for m in b.get('markets',[]):
   for o in m.get('outcomes',[]):markets.append({'book':b['title'],'market':m['key'],'name':o['name'],'line':o.get('point'),'price':o.get('price'),'updated':m.get('last_update')})
 out={'game':g['game_id'],'away':g['away_team'],'home':g['home_team'],'environment':key,'projection':projection,'splits':{'away':a,'home':h},'weather':weather,'markets':markets,'health':status,'generated':stamp(),'limitations':'Untrained descriptive baseline; weather displayed only. Expert, injury, travel and player feeds not connected. No calibrated probabilities or validated picks.'}
 with sqlite3.connect(DB) as c:c.execute('insert into predictions values (?, ?, ?)',(out['generated'],g['game_id'],json.dumps(out)))
 return out
def loop():
 last_hist=last_weather=0
 while True:
  now=time.monotonic()
  if now-last_hist>3600 or not last_hist:refresh_history();last_hist=now
  refresh_odds()
  if now-last_weather>900 or not last_weather:refresh_weather();last_weather=now
  with LOCK:games=list(state['games'])
  for g in games:
   if num(g.get('home_score')) is not None:continue
   try:predict(g)
   except Exception as e:health('prediction engine',False,type(e).__name__)
  time.sleep(max(60,int(os.getenv('REFRESH_SECONDS','300'))))
LIVE_LOCK=threading.Lock()
LIVE_CACHE={'at':0,'data':None}
def live_player_stats(event):
 raw=json.loads(fetch('https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event='+urllib.parse.quote(event)))
 players=[]
 for team in raw.get('boxscore',{}).get('players',[]):
  for group in team.get('statistics',[]):
   market={'passing':'player_pass_yds','rushing':'player_rush_yds','receiving':'player_reception_yds'}.get(group.get('name'))
   labels=group.get('labels',[])
   if not market or 'YDS' not in labels:continue
   for a in group.get('athletes',[]):
    stats=a.get('stats',[]);i=labels.index('YDS')
    if len(stats)<=i or num(stats[i]) is None:continue
    players.append({'name':a['athlete']['displayName'],'team':team['team']['displayName'],'market':market,'yards':num(stats[i])})
 return players
def live_market_signals(g,players):
 if not KEY:return []
 with LOCK:events=list(state['odds'].values())
 event=next((e for e in events if e['home_team']==g['home'] and e['away_team']==g['away'] and abs((datetime.fromisoformat(e['commence_time'].replace('Z','+00:00'))-datetime.now(timezone.utc)).total_seconds())<21600),None)
 if not event:return []
 q=g['quarter']
 if q not in (2,3,4):return []
 try:m,s=map(int,g['clock'].split(':'));elapsed=(q-1)*15+15-m-s/60
 except ValueError:return []
 if elapsed<20 or elapsed>55:return []
 url='https://api.the-odds-api.com/v4/sports/americanfootball_nfl/events/'+event['id']+'/odds?'+urllib.parse.urlencode({'apiKey':KEY,'regions':'us','markets':'player_pass_yds,player_rush_yds,player_reception_yds,totals,spreads','oddsFormat':'american'})
 data=json.loads(fetch(url));signals=[]
 for b in data.get('bookmakers',[]):
  for market in b.get('markets',[]):
   updated=market.get('last_update') or b.get('last_update')
   if not updated or not 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(updated.replace('Z','+00:00'))).total_seconds()<=120:continue
   for o in market.get('outcomes',[]):
    line=num(o.get('point'));price=num(o.get('price'))
    if line is None or price is None or o.get('name') not in ('Over','Under'):continue
    p=next((p for p in players if p['name']==o.get('description') and p['market']==market['key']),None)
    if market['key']=='totals':actual=g['away_score']+g['home_score'];name='Game total';threshold=7
    elif p:actual=p['yards'];name=p['name'];threshold=25 if market['key']=='player_pass_yds' else 15
    else:continue
    projection=actual*60/elapsed;delta=projection-line
    if abs(delta)<threshold or (delta>0)!=(o['name']=='Over') or line<=actual:continue
    signals.append({'team':name,'market':market['key']+' '+o['name']+' '+str(line),'reason':f"{b['title']} {price:+g}; current {actual:g}; pace {projection:.1f}; difference {delta:+.1f}. Unvalidated paper signal.",'type':'Experimental market comparison','line':line,'price':price,'projection':round(projection,1),'book':b['title'],'updated':updated})
 return signals[:8]
LIVE_DETAIL={}
def live_games():
 with LIVE_LOCK:
  if time.monotonic()-LIVE_CACHE['at']<30 and LIVE_CACHE['data'] is not None:return LIVE_CACHE['data']
  try:
   raw=json.loads(fetch('https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard'))
   games=[]
   for e in raw.get('events',[]):
    comp=e['competitions'][0];st=comp['status'];teams={t['homeAway']:t for t in comp['competitors']}
    a,h=teams['away'],teams['home'];ap,hp=int(a.get('score',0)),int(h.get('score',0))
    q=st.get('period',0);clock=st.get('displayClock','');phase=st['type']['state'];signals=[]
    if phase=='in' and q>=2 and abs(ap-hp)>=10:
     trailing=a if ap<hp else h;leading=h if ap<hp else a
     signals.append({'team':trailing['team']['displayName'],'market':'QB passing / WR receiving','reason':'Trailing by '+str(abs(ap-hp))+' points; monitor passing volume.','type':'Unvalidated scenario watch'})
     if q>=3:signals.append({'team':leading['team']['displayName'],'market':'RB rushing','reason':'Leading by double digits in the second half; monitor rushing usage.','type':'Unvalidated scenario watch'})
    sit=comp.get('situation') or {}
    games.append({'id':e['id'],'away':a['team']['displayName'],'home':h['team']['displayName'],'away_score':ap,'home_score':hp,'quarter':q,'clock':clock,'phase':phase,'status':st['type']['detail'],'down':sit.get('downDistanceText'),'possession':sit.get('possession'),'signals':signals})
   for g in games:
    if g['phase']!='in':continue
    old=LIVE_DETAIL.get(g['id'],{})
    if time.monotonic()-old.get('at',-1000)>=120:
     try:
      players=live_player_stats(g['id']);signals=live_market_signals(g,players)
      old={'at':time.monotonic(),'players':players,'market_signals':signals};LIVE_DETAIL[g['id']]=old
     except Exception:old={};LIVE_DETAIL.pop(g['id'],None)
    g['players']=old.get('players',[]);g['signals']+=old.get('market_signals',[])
   out={'generated':stamp(),'source':'ESPN public scoreboard and box scores; The Odds API when configured','games':games,'limitations':'Pace comparisons are unvalidated; live odds require ODDS_API_KEY and supported markets. No calibrated probabilities.'}
  except Exception as e:
   return {'error':'Live scoreboard unavailable','generated':stamp(),'games':[]}
  LIVE_CACHE.update(at=time.monotonic(),data=out)
  return out
def alert_loop():
 token=os.getenv('TELEGRAM_BOT_TOKEN','');chat=os.getenv('TELEGRAM_CHAT_ID','')
 if not token or not chat:return
 sent=set()
 while True:
  try:
   x=live_games()
   for g in x.get('games',[]):
    for s in g['signals']:
     key=(g['id'],s['team'],s['market'])
     if key in sent:continue
     msg='GRIDIRON IQ | Experimental scenario watch\n'+g['away']+' '+str(g['away_score'])+' - '+g['home']+' '+str(g['home_score'])+'\n'+g['status']+'\n'+s['team']+' | '+s['market']+'\n'+s['reason']+'\nNo verified live line or calibrated edge. Paper research only.'
     req=urllib.request.Request('https://api.telegram.org/bot'+token+'/sendMessage',data=json.dumps({'chat_id':chat,'text':msg}).encode(),headers={'Content-Type':'application/json'})
     with urllib.request.urlopen(req,timeout=15) as r:result=json.load(r)
     if result.get('ok'):sent.add(key)
   health('phone alerts',True,'Telegram monitoring active')
  except Exception:health('phone alerts',False,'Telegram or scoreboard request failed')
  time.sleep(30)
PUSH_KEY=None
PUSH_PUBLIC=None
def init_push():
 global PUSH_KEY,PUSH_PUBLIC
 try:
  import base64
  from cryptography.hazmat.primitives.asymmetric import ec
  from cryptography.hazmat.primitives import serialization
  from py_vapid import Vapid
  keypath=ROOT/'push-private.pem'
  if not keypath.exists():
   k=ec.generate_private_key(ec.SECP256R1())
   keypath.write_bytes(k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
   keypath.chmod(0o600)
  PUSH_KEY=Vapid.from_file(str(keypath))
  PUSH_PUBLIC=base64.urlsafe_b64encode(PUSH_KEY.public_key.public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)).decode().rstrip('=')
  with sqlite3.connect(DB) as db:db.execute('create table if not exists push_subs (endpoint text primary key, payload text)')
 except Exception:health('web push',False,'Push initialization failed')
def push_loop():
 from pywebpush import webpush, WebPushException
 sent=set()
 while True:
  try:
   for g in live_games().get('games',[]):
    for s in g['signals']:
     if s.get('type')!='Experimental market comparison':continue
     key=(g['id'],s['team'],s['market'])
     with sqlite3.connect(DB) as db:subs=db.execute('select endpoint,payload from push_subs').fetchall()
     for endpoint,payload in subs:
      marker=(endpoint,key)
      if marker in sent:continue
      try:
       webpush(subscription_info=json.loads(payload),data=json.dumps({'title':'Gridiron IQ · Paper market signal','body':s['team']+' | '+s['market']+' | '+s['reason'],'tag':str(key)}),vapid_private_key=PUSH_KEY,vapid_claims={'sub':'https://gridiron-iq-otp0.onrender.com'},ttl=60,timeout=10)
       sent.add(marker)
      except WebPushException as e:
       if e.response is not None and e.response.status_code in (404,410):
        with sqlite3.connect(DB) as db:db.execute('delete from push_subs where endpoint=?',(endpoint,))
  except Exception:health('web push',False,'Push monitoring error')
  time.sleep(30)
class Handler(SimpleHTTPRequestHandler):
 def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT/'public'),**kw)
 def send_json(self,x,code=200):
  b=json.dumps(x).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b)
 def do_POST(self):
  if self.path!='/api/push/subscribe':return self.send_json({'error':'Not found'},404)
  if not PUSH_PUBLIC:return self.send_json({'error':'Push unavailable'},503)
  try:
   n=int(self.headers.get('Content-Length','0'))
   if not 0<n<=8192:raise ValueError()
   x=json.loads(self.rfile.read(n));u=urllib.parse.urlparse(x['endpoint'])
   if u.scheme!='https' or u.hostname!='web.push.apple.com' and not (u.hostname or '').endswith('.push.apple.com'):raise ValueError()
   if not all(isinstance(x['keys'].get(k),str) for k in ('auth','p256dh')):raise ValueError()
   with sqlite3.connect(DB) as db:db.execute('insert or replace into push_subs values (?,?)',(x['endpoint'],json.dumps(x)))
   return self.send_json({'ok':True})
  except Exception:return self.send_json({'error':'Invalid Apple push subscription'},400)
 def do_GET(self):
  u=urllib.parse.urlparse(self.path)
  if u.path=='/api/push/key':return self.send_json({'key':PUSH_PUBLIC})
  if u.path=='/api/live':return self.send_json(live_games())
  if u.path=='/api/health':return self.send_json({'status':'ok','service':'Gridiron IQ','timestamp':stamp()})
  if u.path=='/api/status':
   with LOCK:x={'health':dict(state['health']),'games':[{k:g.get(k) for k in ['game_id','away_team','home_team','gameday','gametime','week','season','home_score','away_score','roof','stadium','game_type']} for g in state['games']]}
   return self.send_json(x)
  if u.path=='/api/predict':
   gid=urllib.parse.parse_qs(u.query).get('id',[''])[0]
   with LOCK:g=next((g for g in state['games'] if g['game_id']==gid),None)
   return self.send_json(predict(g)) if g else self.send_json({'error':'Game unavailable'},404)
  if u.path=='/api/history':
   with sqlite3.connect(DB) as c:rows=c.execute('select payload from predictions order by generated desc limit 50').fetchall()
   return self.send_json([json.loads(r[0]) for r in rows])
  return super().do_GET()
def export_daily():
 refresh_history()
 if not state['health'].get('historical schedules',{}).get('ok'):raise RuntimeError('Schedule refresh failed')
 refresh_odds()
 today=datetime.now(ZoneInfo('America/New_York')).date().isoformat()
 games=[g for g in state['games'] if g['gameday']==today]
 out={'date':today,'generated':stamp(),'games':[]}
 for g in games:
  kickoff=datetime.fromisoformat(g['gameday']+'T'+g['gametime']).replace(tzinfo=ZoneInfo('America/New_York'))
  if kickoff<=datetime.now(timezone.utc) or num(g.get('home_score')) is not None:continue
  p=predict(g)
  out['games'].append({'kickoff':kickoff.isoformat(),**p})
 return out
if __name__=='__main__':
 with sqlite3.connect(DB) as c:c.execute('create table if not exists predictions (generated text, game text, payload text)')
 if '--export' in sys.argv:
  print(json.dumps(export_daily(),indent=2));sys.exit(0)
 try:
  import pywebpush
 except ImportError:
  import subprocess
  subprocess.run([sys.executable,'-m','pip','install','-r',str(ROOT/'requirements.txt')],check=False,timeout=90)
 init_push()
 if PUSH_PUBLIC:threading.Thread(target=push_loop,daemon=True).start()
 threading.Thread(target=alert_loop,daemon=True).start()
 threading.Thread(target=loop,daemon=True).start();ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8000'))),Handler).serve_forever()

"""Quota-conscious team odds snapshots. Shared by pregame and live UI."""
import datetime as dt
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

class OddsClient:
    def __init__(self,key,db):
        self.key=key;self.db=db;self.lock=threading.Lock();self.last_attempt=0
        self.cooldown=0;self.remaining=None;self.used=None;self.snapshot=[]
        self.info={'message':'No sportsbook snapshot fetched','ok':False,'remaining':None,'used':None}
        self.last_success=None;self.month=None

    def _usage(self,month,day):
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE IF NOT EXISTS odds_requests (day text primary key, cost integer)')
            month_total=c.execute('SELECT COALESCE(sum(cost),0) FROM odds_requests WHERE day LIKE ?',(month+'%',)).fetchone()[0]
            daily=c.execute('SELECT COALESCE(sum(cost),0) FROM odds_requests WHERE day=?',(day,)).fetchone()
        return month_total,daily[0] if daily else 0

    def _charge(self,day,cost):
        with sqlite3.connect(self.db) as c:
            c.execute('INSERT INTO odds_requests VALUES (?,?) ON CONFLICT(day) DO UPDATE SET cost=cost+excluded.cost',(day,cost))

    def _status(self,ok,msg):
        self.info.update(ok=ok,message=msg,remaining=self.remaining,used=self.used,updated=self.last_success)
        return self.snapshot,dict(self.info)

    def refresh(self,live=False,eligible=True):
        with self.lock:
            if not self.key:return self._status(False,'Sportsbook key not configured; model and manual quotes still work')
            if not eligible:return self._status(bool(self.snapshot),'No upcoming games; polling paused')
            now=time.time()
            day=dt.datetime.now(dt.timezone.utc).date().isoformat();month=day[:7]
            if month!=self.month:
                self.month=month;self.remaining=None;self.used=None
            if now<self.cooldown:return self._status(False,'Sportsbook requests paused after provider error')
            # 3 markets x 1 region; one shared request covers every NFL game.
            # Live scores stay on a separate 30s feed. Odds sampling is intentionally sparse.
            interval=900 if live else 21600
            if now-self.last_attempt<interval:return self.snapshot,dict(self.info)
            cost=3
            month_total,daily=self._usage(month,day)
            if month_total+cost>400 or daily+cost>24:
                return self._status(bool(self.snapshot),'Local free-tier budget reached; cached odds only')
            if self.remaining is not None and self.remaining-cost<30:
                return self._status(bool(self.snapshot),'Provider quota reserve reached; cached odds only')
            self.last_attempt=now
            # Count attempted credits conservatively even if the provider rejects a request.
            self._charge(day,cost)
            url='https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds/?'+urllib.parse.urlencode({
                 'apiKey':self.key,'regions':'us','markets':'h2h,spreads,totals','oddsFormat':'american'})
            try:
                with urllib.request.urlopen(url,timeout=12) as r:
                    data=json.load(r)
                    if not isinstance(data,list):raise ValueError('Bad odds payload')
                    for head,attr in [('x-requests-remaining','remaining'),('x-requests-used','used')]:
                        try:setattr(self,attr,int(r.headers[head]))
                        except (KeyError,TypeError,ValueError):pass
                self.snapshot=data;self.last_success=dt.datetime.now(dt.timezone.utc).isoformat()
                return self._status(True,f'{len(data)} matchups; checked {self.last_success[:16]} UTC; provider credits remaining: {self.remaining if self.remaining is not None else "unknown"}')
            except urllib.error.HTTPError as e:
                self.cooldown=now+(21600 if e.code in (401,403,429) else 900)
                return self._status(False,f'Sportsbook HTTP {e.code}; requests backed off; manual quotes available')
            except Exception as e:
                self.cooldown=now+900
                return self._status(False,'Sportsbook feed temporarily unavailable; manual quotes available')

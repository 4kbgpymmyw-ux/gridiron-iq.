import datetime, json, math, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import live_model as lm
import server
from odds_client import OddsClient

class LiveModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model=lm.LiveModel()

    def test_holdout(self):
        h=self.model.meta['holdout']
        self.assertEqual(h['games'],285)
        self.assertGreater(h['snapshots'],5000)
        self.assertLess(h['win_brier'],h['baseline_win_brier'])

    def test_distribution(self):
        pred,dist=self.model.predict(lm.features(600,24,20,3,45,1,55,2,7),24,20)
        self.assertAlmostEqual(sum(v for _,_,v in dist[0]),1)
        self.assertTrue(all(h>=0 and a>=0 for h,a,_ in dist[0]))
        self.assertAlmostEqual(pred['home_win']+pred['away_win']+pred['tie'],1,places=3)
        self.assertGreaterEqual(pred['projected_total'],44)

    def test_hypothetical(self):
        p,code=server.hypothetical_quote({'home':['24'],'away':['17'],'quarter':['4'],'clock':['8:00']})
        self.assertEqual(code,200)
        self.assertTrue(p['hypothetical'])
        self.assertEqual(server.hypothetical_quote({'home':['24'],'away':['17'],'quarter':['5'],'clock':['8:00']})[1],400)
        self.assertIsNone(lm.seconds_remaining(4,'0:00'))
        self.assertIsNone(lm.seconds_remaining(3,'15:01'))

    def test_push_and_ev(self):
        dist=([(0,0,.25),(7,0,.5),(0,7,.25)],200,0)
        self.assertEqual(lm.market_probabilities(dist,20,20,'h2h','home'),(.5,.25,.25))
        self.assertEqual(lm.market_probabilities(dist,20,20,'totals','Over',47), (0,.25,.75))
        self.assertEqual(lm.market_probabilities(dist,20,20,'spreads','home',-7), (0,.5,.5))
        v=lm.quote_metrics((.5,.25,.25),100,-110)
        self.assertEqual(v['expected_value'],.25)
        self.assertEqual(lm.decimal_odds(-110),1+100/110)

    def test_no_quota_key(self):
        with tempfile.TemporaryDirectory() as path:
            c=OddsClient('',Path(path)/'db')
            rows,info=c.refresh(True)
            self.assertFalse(info['ok'])
            self.assertFalse(rows)

    def test_priors_exclude_game_day(self):
        rows=[{'gameday':'2025-09-01','game_type':'REG','home_team':'KC','away_team':'BUF','home_score':24,'away_score':20},
              {'gameday':'2025-09-08','game_type':'REG','home_team':'KC','away_team':'BUF','home_score':80,'away_score':0}]
        self.assertEqual(lm.team_prior(rows,'KC','2025-09-08'),lm.team_prior(rows[:1],'KC','2025-09-08'))

    def test_automatic_quotes_must_be_fresh(self):
        g={'home':'Kansas City Chiefs','away':'Buffalo Bills','home_score':24,'away_score':20,
           'kickoff':'2025-09-01T20:00:00Z','model':{'quality':'adequate sample','effective_sample':200}}
        old={'home_team':g['home'],'away_team':g['away'],'commence_time':g['kickoff'],'bookmakers':[{'title':'Test book','markets':[{'key':'h2h','last_update':'2025-09-01T20:00:00Z','outcomes':[{'name':g['home'],'price':120},{'name':g['away'],'price':-130}]}]}]}
        with patch.dict(server.state,{'odds':{('a','h','d'):old}}):
            self.assertEqual(server.live_market_signals(g, ([(0,0,1)],200,0)),([],[]))

if __name__=='__main__':unittest.main()

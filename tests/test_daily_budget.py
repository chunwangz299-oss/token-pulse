import sys,unittest,json,tempfile
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import daily_budget as db
import usage_reader as ur
import reset_watch as rw
DAY=date(2026,12,28)
T=db.midnight(DAY)
N=86400

def w(points,reset=T+4*N,mins=10080):
    return dict(plan="p",minutes=mins,reset=reset,points=points)
def data(at,rows=None,errors=0):
    return dict(asof=at,daily_activity=rows or [],history=[],errors=errors)
def tok(t,sid=1):
    return [t,"m","high",sid,False,1000,240,300]

class Allowances(unittest.TestCase):
    def test_example(self):
        window=w([[T,20],[T+999,28]])
        b=db.build(window,data(T+999))
        self.assertAlmostEqual(b['limit'],20)
        self.assertAlmostEqual(b['left'],12)
        self.assertAlmostEqual(b['spent'],8)
        self.assertAlmostEqual(b['ratio'],40)
        self.assertEqual(len(b['days']),7)
        self.assertIsNone(b['tokLimit'])
    def test_saving_and_overrun(self):
        for spent in [8,25,80]:
            window=w([[T,20],[T+91,20+spent],[T+N,20+spent],[T+N+3,20+spent]])
            b=db.build(window,data(T+91))
            self.assertAlmostEqual(b['limit'],20)
            self.assertAlmostEqual(b['ratio'],5*spent)
            self.assertAlmostEqual(db.build(window,data(T+N+3))['limit'],(80-spent)/3)
            if spent>20:self.assertEqual(b['status'],'今日超支')
    def test_new_cycle(self):
        a=T+8*3600
        window=w([[a-3,0],[a+700,2]],a+7*N)
        b=db.build(window,data(a+700,[tok(a-4),tok(a-3),tok(a+1),tok(a+701)]))
        self.assertEqual(b['start'],a)
        self.assertAlmostEqual(b['limit'],100*16/(7*24))
        self.assertEqual(b['tokens'],3080)
    def test_first_and_last_partial(self):
        s=T+22*3600
        window=w([[s,0],[s+1,10],[T+N,10],[T+N+40,27]],s+18000,300)
        self.assertAlmostEqual(db.build(window,data(s+60))['limit'],40)
        b=db.build(window,data(T+N+50))
        self.assertAlmostEqual(b['limit'],90)
        self.assertEqual(b['left'],73)
        self.assertIsNone(db.build(window,data(s+18000)))
    def test_missing_date(self):
        window=w([[T+3600,33],[T+4000,42]])
        b=db.build(window,data(T+4001))
        self.assertTrue(b['partial'])
        self.assertEqual(b['spent'],9)
        self.assertAlmostEqual(b['limit'],67*23/95)
    def test_cross_midnight_unknown(self):
        window=w([[T-7*3600,25],[T+18000,35],[T+19000,37]])
        b=db.build(window,data(T+19000))
        self.assertEqual(b['limit'],75/4)
        self.assertEqual(b['uncertainty'],10)
        self.assertTrue(b['partial'])
        self.assertEqual(b['status'],'部分记录')
    def test_steady_budget(self):
        window=w([[T-30,20],[T+100,21],[T+200,22],[T+300,21],[T+500,23]])
        self.assertEqual({db.split(window,DAY,t)['limit'] for t in [T,T+100,T+300,T+500]},{20})
        self.assertEqual(db.split(window,DAY,T+500)['spent'],3)
    def test_zero(self):
        b=db.build(w([[T,100],[T+20,100]]),data(T+25))
        self.assertIsNone(b['ratio'])
        self.assertEqual(b['limit'],0)
    def test_actual_not_model_only(self):
        rows=[]
        raw=[(T,(10,0,5),(10,0,5),(10,0,5),True,None,1,'ignore')]*2
        bins=ur._minutes(raw,[],rows)
        self.assertEqual(db.token_total(rows,T,T+1),15)
        self.assertEqual(bins[0][1:],[10,0,5])
    def test_missing_quotes(self):
        b=db.build(w([[T,20],[T+80,24]]),data(T+80,[tok(T),tok(T-1),tok(T+80)]))
        self.assertEqual(b['tokens'],3080)
        self.assertIsNone(b['tokLeft'])
    def test_rate_and_overrun(self):
        with patch("daily_budget.quote",return_value=dict(rate=1530,source='s',confidence='c',n=2)):
            b=db.build(w([[T,20],[T+10,45]]),data(T+20,[tok(T+1)]))
            self.assertEqual(b['tokLimit'],30600)
            self.assertEqual(b['tokLeft'],0)
            self.assertEqual(b['tokens'],1540)
    def test_stale_or_errors(self):
        for at,errors in [(T+2000,0),(T+10,1)]:
            b=db.build(w([[T,20],[T+2,48]]),data(at,errors=errors))
            self.assertFalse(b['valid'])
            self.assertEqual(b['status'],'等待核验')
    def test_late_ignored(self):
        before=w([[T+1,10],[T+6000,30]])
        after=w([[T+3600,0],[T+6001,3]],T+3600+7*N)
        self.assertEqual(db.clip_series([after,before],T+7000)[0]['points'],[[T+1,10]])
    def test_local_budget_poll(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path=Path(tmp)/'cache.json'
            book=db.MidnightBook(path)
            window=w([[T-2000,10],[T+20,15]])
            official=dict(boundaryKey='k',checked=T-20,windows=[dict(minutes=10080,reset=T+4*N,used=15)])
            db.build(window,data(T-20),book,official)
            self.assertTrue(path.exists())
            restarted=db.MidnightBook(path)
            b=db.build(window,data(T+20),restarted,dict(official,checked=T+20))
            self.assertAlmostEqual(b['limit'],85/4)
            self.assertEqual(b['spent'],0)
            b=db.build(window,data(T+20),restarted,dict(official,checked=T+20,boundaryKey='other'))
            self.assertEqual(b['spent'],5)
            self.assertEqual(len(window['points']),2)
    def test_minutes_dont_include_idle_night(self):
        rows=[tok(T-i*N+3600*12+j*60) for i in [1,2,3,4] for j in range(50)]
        b=db.build(w([[T,20],[T+36000,25]]),data(T+36000,rows))
        self.assertIn('4 天',b['tip'])
    def test_official_only_opening_is_fixed(self):
        book=db.MidnightBook()
        answers=[]
        for seconds,used in [(60,20),(360,24),(960,26)]:
            t=T+seconds
            official=dict(boundaryKey="k",checked=t,windows=[dict(minutes=10080,reset=T+4*N,used=used)])
            answers.append(db.build(w([[t,used]]),data(t),book,official))
        self.assertEqual(len(set(a['limit'] for a in answers)),1)
        self.assertEqual(answers[-1]['spent'],6)
    def test_switch(self):
        keys=iter(['a','b'])
        mon=rw.Monitor(lambda:dict(valid=True,checked=T,account=next(keys),windows=[]))
        z=data(T,[tok(T)]);z['windows']=[]
        mon.update(z,T)
        mon.update(z,T+300)
        self.assertEqual(z['daily_activity'],[])


import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import forecast_v3 as f
import reset_watch as rw
T = 1_800_000_000

def win(begin=T, count=40, plan="p", mins=10080):
    return dict(plan=plan,minutes=mins,reset=begin+count*300+7200,
                points=[[begin+i*300,i] for i in range(count)])

class Forecast(unittest.TestCase):
    def test_baseline(self):
        w=win()
        self.assertIsNone(f.origin(w['points'],[],T+300))
        x=f.origin(w['points'],[],T+600)
        self.assertEqual(x['base'],12)
        self.assertEqual(x['base'],x['v1'])
        self.assertEqual(f.predict(x,60,[])[0],[12]*4)
    def test_limits(self):
        x=f.origin(win()['points'],[],T+600)
        for used in [0,99,100]:
            for h in f.HORIZONS:
                vals,_,_=f.predict(dict(x,used=used),h,[])
                self.assertTrue(all(0<=p<=100-used for p in vals))
    def test_labels_only_after_tolerance(self):
        r=f.roll([win()],[])[0][0]
        self.assertEqual(r["h"],15)
        for delay,n in [(0,0),(179,0),(180,1)]:
            x=dict(r,base=2,v1=3,short=2,at=r["end"]+delay)
            self.assertEqual(f.predict(x,15,[r])[2],n)
            self.assertEqual(f.predict(x,60,[r])[2],0)
    def test_no_future_features(self):
        w=win()
        rows=[[T+2900,"m","ultra",2,0,3000,0,101]]
        self.assertEqual(f.origin(w['points'],[],T+2700),f.origin(w['points'],rows,T+2700))
        first=f.roll([w],[])[0][0]
        w["points"][5][1]+=0.5
        changed=f.roll([w],[])[0][0]
        self.assertNotEqual(changed["y"],first["y"])
        self.assertEqual(changed["pred"],first["pred"])
    def test_separate_plans_and_periods(self):
        first=win()
        for other in [win(T+86400,plan="q"),win(T+86400,mins=300)]:
            alone=f.roll([other],[])[0]
            with_history=[r for r in f.roll([first,other],[])[0] if r['at']>=T+86400]
            self.assertEqual(alone,with_history)
    def test_boundary(self):
        w=win()
        w['reset']=T+3600
        self.assertTrue(all(r['at']+r['h']*60<=w['reset'] for r in f.roll([w],[])[0]))
        self.assertIsNone(f.live(w,[],[]))
    def test_live_gate(self):
        self.assertIsNone(f.live(win(count=6),[],[]))
        self.assertAlmostEqual(f.live(win(),[],[]),12)
    def test_metrics(self):
        m=f.metrics([dict(y=10,pred=[7,8,9,11],plan='p',minutes=300,period=0,n=0)])
        self.assertEqual(m['mae'],[3,2,1,1])
        self.assertEqual(m['wape'],[30,20,10,10])
        self.assertAlmostEqual(m['gain'][3],200/3)

def read(count,stamp=T,expiry=None,account='a'):
    return dict(valid=True,checked=stamp,account=account,plan='p',available=count,
                expires=expiry,windows=[dict(minutes=10080,reset=T+18000,used=30)])

def local():
    return dict(windows=[win(T-600,count=8)],history=[win(T-9000,count=4)],
                activity=[[T-60,'m','high',1,0,3,0,8]],latest={'at':T-60},active=1,agents=1)

class Watch(unittest.TestCase):
    def test_zero_vs_unavailable(self):
        for a in (0,None):
            m=rw.Monitor(lambda:read(a))
            out=m.update(local(),T)
            self.assertEqual(out['available'],a)
            self.assertEqual(out['valid'],a==0)
            self.assertFalse(out['alert'])
    def test_expire(self):
        m=rw.Monitor(lambda:read(1,expiry=T+10))
        res=m.update(local(),T)
        self.assertTrue(res['alert'] and '48' in res['headline'])
        res=m.update(local(),T+10)
        self.assertIsNone(res['available'])
        self.assertFalse(res['alert'])
    def test_rise(self):
        replies=iter([read(0),read(2,T+300)])
        m=rw.Monitor(lambda:next(replies))
        m.update(local(),T)
        res=m.update(local(),T+300)
        self.assertTrue(res['alert'] and '增至' in res['headline'])
        self.assertEqual(m.update(local(),T+305)['identity'],res['identity'])
    def test_switch_and_offline(self):
        replies=iter([read(1),read(2,T+300,account='b'),None])
        m=rw.Monitor(lambda:next(replies))
        m.update(local(),T)
        data=local()
        self.assertNotIn('增至',m.update(data,T+300)['headline'])
        self.assertIsNone(data['latest'])
        self.assertEqual(data['active']+data['agents'],0)
        data=local()
        self.assertIsNone(m.update(data,T+600)['available'])
        self.assertFalse(data['activity'] or data['history'])
        self.assertTrue(all(p[0]>=T+300 for w in data['windows'] for p in w['points']))
    def test_align_official(self):
        data=local()
        m=rw.Monitor(lambda:read(0))
        m.update(data,T)
        self.assertEqual(data['windows'][0]['reset'],T+18000)
        self.assertEqual(data['windows'][0]['points'],[[T,30]])
    def test_late_reply_from_previous_period(self):
        data=local()
        past=dict(win(T-600,3),reset=T+12000,points=[[T-600,27],[T-300,28],[T+20,28]])
        active=dict(win(),reset=T+18000,points=[[T,0],[T+10,1]])
        data.update(windows=[past],history=[active,dict(past,reset=T+21000)])
        m=rw.Monitor(lambda:read(0,T+30))
        m.update(data,T+30)
        self.assertEqual(len(data['history']),1)
        self.assertEqual(data['history'][0]['points'],[[T-600,27],[T-300,28]])
        self.assertEqual(data['windows'][0]['points'][0],[T,0])
    def test_read_error(self):
        def offline():raise OSError('test')
        m=rw.Monitor(offline)
        res=m.update(local(),T)
        self.assertFalse(res['valid'] or res['alert'])
        self.assertIsNone(res['available'])


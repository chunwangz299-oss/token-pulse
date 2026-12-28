"""Offline checks for same-window calibration, workload profiles and the latest primary."""
import math
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
import pace_model as pace
import usage_reader as reader


A, B = "gpt-6.3-astra", "gpt-6.2-sol"
START = 1_800_000_000


def row(i, model=A, effort="ultra", sid=1, child=False, scale=1):
    return [START + i*60, model, effort, sid, child, scale, scale*7, scale*2]


def fixture(n=7, base=0):
    return (dict(minutes=10080, reset=START+7*86400,
                 points=[[START+i*60, base + i//12] for i in range(12*n+1)]),
            [row(i) for i in range(1, 12*n+1)])


def result(window, rows, preferred=A):
    profiles = pace.compare(window, rows, dict(model=preferred, effort="ultra", at=START))
    return {(r["model"], r["effort"]):r for r in profiles}


class PaceModel(unittest.TestCase):
    def test_no_samples_no_rate(self):
        window,rows=fixture()
        self.assertEqual(pace.compare(dict(points=[]),rows,None),[])
        self.assertEqual(pace.compare(window,[],None),[])
        self.assertEqual(result(window, rows[:3])[A,"ultra"]["rates"],[])
        self.assertEqual(result(window,[row(-i) for i in range(50,0,-1)])[A,"ultra"]["rates"],[])

    def test_minimum_calibration_and_holdout(self):
        short,rows=fixture(4)
        self.assertEqual(result(short,rows)[A,"ultra"]["rates"],[])
        valid,rows=fixture(5)
        profile=result(valid,rows)[A,"ultra"]
        self.assertEqual(profile["calibration"],5)
        self.assertEqual(profile["delta"],5)
        self.assertIsNone(profile["check"])
        self.assertEqual(profile["rates"],[5,5,5])
        full,rows=fixture()
        profile=result(full,rows)[A,"ultra"]
        self.assertEqual(profile["check"],0)
        self.assertEqual(profile["samples"],28)
        self.assertEqual(profile["minutes"],84)
        self.assertFalse(profile["historical"])

    def test_zero_signal_does_not_manufacture_rates(self):
        window,rows=fixture()
        for point in window["points"]:
            point[1]=20
        self.assertEqual(result(window,rows)[A,"ultra"]["rates"],[])
        window,rows=fixture()
        for r in rows:
            r[6]=0
        self.assertEqual(result(window,rows)[A,"ultra"]["rates"],[])

    def test_outside_accounting_window_excluded_from_fit(self):
        window,rows=fixture()
        old=[row(i,scale=1000000) for i in range(-260,0)]
        future=[row(i,B,scale=1000000) for i in range(85,115)]
        self.assertEqual(result(window,old+rows+future),result(window,rows))
        # The left edge marks a baseline. Tokens attached to it were already spent.
        before=pace._intervals(window["points"],rows)
        after=pace._intervals(window["points"],[row(0,scale=10**8)]+rows)
        self.assertEqual(before,after)

    def test_other_model_old_profile_only_uses_explicit_proxy(self):
        window,rows=fixture()
        extra=[row(i,B,"high",2,scale=2) for i in range(-30,0)]
        profiles=result(window,extra+rows)
        proxy=profiles[B,"high"]
        self.assertTrue(proxy["historical"])
        self.assertEqual(proxy["source"],A)
        self.assertNotEqual(proxy["source"],proxy["model"])
        self.assertEqual(proxy["rates"],[10,10,10])
        self.assertEqual(profiles[A,"ultra"]["rates"],[5,5,5])
        self.assertEqual(result(window,extra[-8:]+rows)[B,"high"]["rates"],[])

    def test_second_calibrated_model_uses_own_rate(self):
        window,rows=fixture(12)
        rows=rows[:72]+[row(i,B,sid=2,scale=10) for i in range(73,145)]
        profiles=result(window,rows,preferred=B)
        self.assertEqual(next(iter(profiles)),(B,"ultra"))
        for model in (A,B):
            p=profiles[model,"ultra"]
            self.assertEqual(p["source"],model)
            self.assertEqual(p["rates"],[5,5,5])
            self.assertEqual(p["calibration"],6)

    def test_mixed_model_minute_removes_entire_billing_block(self):
        window,rows=fixture()
        rows=sorted(rows+[row(13,B,sid=2,scale=10000)])
        blocks=pace._intervals(window["points"],rows)
        self.assertNotIn(B,blocks)
        self.assertEqual(len(blocks[A]),6)
        self.assertEqual(result(window,rows)[A,"ultra"]["rates"],[5,5,5])

    def test_aggregate_calibration_but_per_primary_profile(self):
        window,rows=fixture()
        child=[row(i,A,'xhigh',sid=2,child=True) for i in range(1,85)]
        profiles=result(window,sorted(rows+child))
        self.assertNotIn((A,'xhigh'),profiles)
        self.assertEqual(profiles[A,"ultra"]["rates"],[2.5,2.5,2.5])
        other=[row(i,sid=3) for i in range(1,85)]
        parallel=result(window,sorted(rows+other))[A,"ultra"]
        self.assertEqual(parallel["samples"],56)
        self.assertEqual(parallel["rates"],[2.5,2.5,2.5])

    def test_long_gap_no_fabricated_minutes_or_billing(self):
        window,rows=fixture()
        window["points"]=[p for i,p in enumerate(window["points"]) if i<=11 or i>=73]
        self.assertEqual(result(window,rows)[A,"ultra"]["rates"],[])
        counts,samples=pace._profile_blocks([row(1),row(2),row(30),row(31)])
        self.assertEqual(counts[A,"ultra"],4)
        self.assertFalse(samples[A,"ultra"])

    def test_small_concurrent_backstep_not_counted_twice(self):
        window,rows=fixture()
        for i in (13,26,37,59):
            window["points"][i][1]-=1
        profile=result(window,rows)[A,"ultra"]
        self.assertEqual(profile["delta"],7)
        self.assertEqual(profile["rates"],[5,5,5])

    def test_spurious_large_drop_and_recovery_is_not_new_spend(self):
        window,rows=fixture(7,base=90)
        window["points"][24][1]=3
        profile=result(window,rows)[A,"ultra"]
        self.assertLessEqual(profile["delta"],7)
        if profile["rates"]:
            self.assertLess(max(profile["rates"]),7)

    def test_weighted_consumption_conservation(self):
        blocks=[((10+i,99-i,2*i+1),i%3,720) for i in range(1,10)]
        weights=pace._fit(blocks)
        self.assertTrue(all(math.isfinite(w) and w>=0 for w in weights))
        self.assertAlmostEqual(sum(pace._cost(v,weights) for v,_,_ in blocks),
                               sum(delta for _,delta,_ in blocks), places=9)

    def test_quantiles_in_order_and_lifetime_reversed(self):
        window,rows=fixture(8)
        rows=[row(i,scale=(1,2,4,8)[((i-1)//3)%4]) for i in range(1,97)]
        speeds=result(window,rows)[A,"ultra"]["rates"]
        self.assertEqual(len(speeds),3)
        self.assertTrue(0<speeds[0]<speeds[1]<speeds[2])
        lifetime=[77/s for s in speeds]
        self.assertGreater(lifetime[0],lifetime[1])
        self.assertGreater(lifetime[1],lifetime[2])


class ActivePrimary(unittest.TestCase):
    def test_long_running_active_session_wins_over_idle_newer_context(self):
        running=reader._Log(role="main",context=(START-2500,A,"ultra"))
        idle=reader._Log(role="main",context=(START-600,B,"medium"))
        activity=[row(-1,A,"ultra",running.number)]
        info=reader._model_summary([running,idle],activity,START,START-86400)
        self.assertEqual(info["active"],1)
        self.assertEqual(info["latest"],{"model":A,"effort":"ultra","at":START-60})


if __name__ == "__main__":
    unittest.main()
